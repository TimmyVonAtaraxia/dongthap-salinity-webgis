"""Train and evaluate DIRECT_DAILY_V3: Coupled Temporal-ML + 3-Mouth Spatial Laplacian.

Independent versioned bundle under outputs/integration_delivery_20261204/trained_daily/<run_id>/.
Never modifies DIRECT_DAILY_V2 artifacts, locked experiments, observations, or database.

Regime A (active stations, age <= 7 days at origin):
    Decoupled RF / MLP predicting residual (y - latest) using graph-topological 3-mouth features,
    causal 3-mouth Ridge Laplacian at origin, tide dynamics, and causal <= origin Open-Meteo weather.
    Zero station one-hot IDs so the temporal model generalizes cleanly across stations and seasons.

Regime B (inactive stations without recent own history, age > 7 days or unmeasured):
    Never guesses from memorized station averages. Instead solves the exact 3-mouth Ridge Laplacian
    on the Tiền Giang canal network using active stations' target-day (t+h) predictions as boundary
    conditions (`M4b`). Stations outside the canal graph (e.g. SONDOC) or isolated remain unsupported.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import warnings

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

import global_forecast_audit as audit
import issue_research_forecast as live
from backend.domain.canal_interpolation import MAX_SALINITY, SNAP_KM, solve_schur, solve_schur_loo
from backend.services import canal_salinity, openmeteo_live, station_research as research
from scripts.etl_meteo.config import DEFAULT_STATIONS

DEST = ROOT / 'outputs/integration_delivery_20261204'
METEO_CSV = ROOT / 'data/external/openmeteo_historical_forecast_20261211/daily.csv'
TIDE_CSV = ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'
CLEANED_2H_CSV = ROOT / 'outputs/daily_research/intraday_twostage_20261212/cleaned_2h.csv'
SEEDS = (11, 23, 37, 53, 71)
EXCLUDED_SPATIAL_STATIONS = frozenset({'SONDOC'})

CORE_V3 = [
    'h', 'sin_doy', 'cos_doy',
    'latest', 'age', 'mean14', 'count14', 'd1', 'missing1', 'd3', 'missing3', 'd7', 'missing7',
    'sea_km', 'd_soai_rap', 'd_cua_tieu', 'd_cua_dai', 'graph_missing',
    'lap_mm', 'lap_missing', 'lap_diff',
    'g_sea1', 'g_sea1_missing', 'g_land1', 'g_land1_missing',
    'tide_max', 'tide_range', 'tide_delta', 'tide_missing',
]
METEO_FEATURES = [
    'meteo_wind_max', 'meteo_onshore_mean', 'meteo_onshore_3d', 'meteo_msl',
    'meteo_rain_7d', 'meteo_temp_mean', 'meteo_et0_7d', 'meteo_missing',
]
METEO_ALIASES = {'MYTHO': 'MY_THO', 'MYTHUAN': 'MY_THUAN', 'TANCHAU': 'TAN_CHAU'}
_INLAND_METEO_CELLS = {
    st.station_code: (st.lat, st.lon)
    for st in DEFAULT_STATIONS
    if st.station_code != 'CUA_TIEU_OFFSHORE'
}

SPLITS_V3 = dict(
    h07=('2025-07-01', '2026-01-01'),
    peak2=('2025-07-01', '2026-01-01'),
    morning=('2025-04-01', '2025-10-01'),
)


def sha(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_two_hourly_daily_max(
    path: Path = CLEANED_2H_CSV,
    *,
    min_date: str = '2022-01-01',
    min_samples_per_day: int = 8,
) -> pd.DataFrame:
    """Extract clean daily max salinity (g/L) from QA-filtered 2-hourly observations."""
    cols = ['station_id', 'target_type', 'date', 'value']
    if not path.is_file():
        return pd.DataFrame(columns=cols)
    df = pd.read_csv(path, usecols=['station_id', 'day', 'man', 'qa_flag'])
    df['man'] = pd.to_numeric(df['man'], errors='coerce')
    ok = df[(df['qa_flag'] == 'OK') & df['man'].notna() & (df['day'].astype(str) >= min_date)].copy()
    if ok.empty:
        return pd.DataFrame(columns=cols)
    ok['man'] = np.maximum(0.0, ok['man'].to_numpy(float))
    grp = ok.groupby(['station_id', 'day'], as_index=False).agg(value=('man', 'max'), n=('man', 'size'))
    grp = grp[grp['n'] >= int(min_samples_per_day)].copy()
    if grp.empty:
        return pd.DataFrame(columns=cols)
    out = pd.DataFrame({
        'station_id': grp['station_id'].astype(str),
        'target_type': 'peak2',
        'date': pd.to_datetime(grp['day']).dt.as_unit('ns'),
        'value': grp['value'].astype(float),
    })
    return out.reset_index(drop=True)


def build_peak2_augmented_table(
    table: pd.DataFrame,
    two_hourly_max: pd.DataFrame | None = None,
    *,
    cutoff_date: pd.Timestamp | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Assemble enriched peak2 target table without changing native test/validation targets.

    Priority per (station_id, date):
      1. Native `peak2` (2-peak daily bulletin max)
      2. `morning` (`max_to_morning`, shifted back by 1 day because morning bulletin on D reports peak of D-1)
      3. QA-cleaned 2-hourly daily max (`VAM_KENH`, `HOA_BINH`, `AN_DINH`, 2022–2023)
    """
    cutoff = pd.Timestamp(cutoff_date).as_unit('ns') if cutoff_date is not None else None

    def _prep(df: pd.DataFrame, shift_days: int = 0) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame(columns=['station_id', 'target_type', 'date', 'value'])
        sub = df[['station_id', 'date', 'value']].copy()
        sub['station_id'] = sub['station_id'].astype(str)
        sub['date'] = pd.to_datetime(sub['date']).dt.as_unit('ns')
        if shift_days:
            sub['date'] = sub['date'] + timedelta(days=int(shift_days))
        sub['value'] = pd.to_numeric(sub['value'], errors='coerce')
        sub = sub[sub['value'].notna()]
        sub = sub[~((sub['station_id'] == 'SONDOC') & (sub['date'] > pd.Timestamp('2009-12-31')))]
        if cutoff is not None:
            sub = sub[sub['date'] < cutoff]
        sub['target_type'] = 'peak2'
        return sub[['station_id', 'target_type', 'date', 'value']].drop_duplicates(['station_id', 'date'], keep='last')

    p1 = _prep(table[table['target_type'] == 'peak2'])
    seen = set(zip(p1['station_id'], p1['date']))

    p2_all = _prep(table[table['target_type'] == 'morning'], shift_days=-1)
    if not p2_all.empty:
        keep2 = [k not in seen for k in zip(p2_all['station_id'], p2_all['date'])]
        p2 = p2_all[keep2].copy()
        seen.update(zip(p2['station_id'], p2['date']))
    else:
        p2 = p2_all

    p3_all = _prep(two_hourly_max) if two_hourly_max is not None and len(two_hourly_max) else _prep(None)
    if not p3_all.empty:
        keep3 = [k not in seen for k in zip(p3_all['station_id'], p3_all['date'])]
        p3 = p3_all[keep3].copy()
    else:
        p3 = p3_all

    merged = pd.concat([p1, p2, p3], ignore_index=True)
    merged = merged.sort_values(['station_id', 'date']).reset_index(drop=True)
    stats = dict(
        native_peak2_days=int(len(p1)),
        added_shifted_morning_days=int(len(p2)),
        added_2h_max_days=int(len(p3)),
        total_days=int(len(merged)),
    )
    return merged, stats


def _finite_float(val) -> float | None:
    if val is None or val == '':
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def load_tides(path: Path = TIDE_CSV) -> dict[tuple[str, str], tuple[float, float]]:
    d = pd.read_csv(path, usecols=['station_id', 'observation_time', 'value'])
    d['day'] = d.observation_time.str[:10]
    d = d.groupby(['station_id', 'day']).value.agg(['max', 'min'])
    return {(key, day): (float(r['max']), float(r['max'] - r['min'])) for (key, day), r in d.iterrows()}


def load_meteo(path: Path = METEO_CSV) -> dict:
    out = {}
    max_date = None
    with Path(path).open('r', encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            code = (row.get('station_code') or '').strip()
            day_str = (row.get('date') or '').strip()
            if not code or not day_str:
                continue
            ord_day = date.fromisoformat(day_str).toordinal()
            if max_date is None or day_str > max_date:
                max_date = day_str
            out.setdefault(code, {})[ord_day] = {
                'precip': _finite_float(row.get('precipitation_sum')),
                'temp': _finite_float(row.get('temperature_2m_mean')),
                'msl': _finite_float(row.get('pressure_msl_mean')),
                'wind_max': _finite_float(row.get('wind_speed_10m_max')),
                'onshore': _finite_float(row.get('onshore_wind_mean_ms')),
                'et0': _finite_float(row.get('et0_fao_evapotranspiration')),
            }
    out['__meta__'] = {'max_date': max_date}
    return out


def _meteo_cell_for(unit: str, stations: dict) -> str:
    canonical = METEO_ALIASES.get(unit, unit)
    if canonical in _INLAND_METEO_CELLS:
        return canonical
    loc = (stations.get(unit) or {}).get('location') or {}
    lat = _finite_float(loc.get('lat'))
    lon = _finite_float(loc.get('lon'))
    if lat is not None and lon is not None and _INLAND_METEO_CELLS:
        return min(
            _INLAND_METEO_CELLS.items(),
            key=lambda item: research._haversine((lon, lat), (item[1][1], item[1][0])),
        )[0]
    return 'MY_THO'


def series_index(table: pd.DataFrame) -> dict[str, tuple[list[int], dict[int, float]]]:
    out = {}
    for unit, g in table.groupby('station_id'):
        values = {pd.Timestamp(r.date).date().toordinal(): float(r.value) for r in g.itertuples()}
        out[unit] = (sorted(values), values)
    return out


def previous(index: dict, unit: str, day_ord: int) -> tuple[int | None, float | None]:
    dates, values = index.get(unit, ([], {}))
    i = bisect_right(dates, day_ord) - 1
    return (dates[i], values[dates[i]]) if i >= 0 else (None, None)


def build_spatial_context(stations: dict, graph=None) -> dict:
    """Snap active Tiền Giang stations onto the main canal component and build exact Schur operator."""
    if graph is None:
        graph = canal_salinity.load_graph()
    main_comp = int(np.argmax(np.bincount(graph.component)))
    snapped: dict[str, int] = {}
    for sid, meta in sorted(stations.items()):
        if sid in EXCLUDED_SPATIAL_STATIONS:
            continue
        loc = (meta or {}).get('location')
        if not loc:
            continue
        lon = _finite_float(loc.get('lon'))
        lat = _finite_float(loc.get('lat'))
        if lon is None or lat is None:
            continue
        node = graph.snap(lon, lat, SNAP_KM)
        if node is not None and int(graph.component[node]) == main_comp:
            snapped[sid] = int(node)
    op = graph.schur_operator(snapped.values())
    return dict(snapped=snapped, op=op, main_comp=main_comp)


def active_stations_at(index: dict, day_ord: int, max_age_days: int = 7) -> dict[str, tuple[float, int]]:
    out = {}
    for unit in index:
        last, val = previous(index, unit, day_ord)
        if last is not None and day_ord - last <= max_age_days:
            out[unit] = (float(val), int(day_ord - last))
    return out


def propagate_spatial_v3(
    spatial_ctx: dict,
    boundary_station_salinities: dict[str, float],
    target_stations,
    *,
    exclude_station: str | None = None,
    min_stations: int = 3,
) -> dict[str, float | None]:
    """Propagate boundary station salinities (g/L) across the 3-mouth Ridge Laplacian."""
    snapped = spatial_ctx['snapped']
    op = spatial_ctx['op']
    node_buckets: dict[int, list[float]] = {}
    for sid, val in boundary_station_salinities.items():
        if sid in EXCLUDED_SPATIAL_STATIONS or sid == exclude_station or sid not in snapped:
            continue
        if val is None or not math.isfinite(float(val)):
            continue
        node_buckets.setdefault(snapped[sid], []).append(max(0.0, float(val)))
    obs_node_val = {node: float(np.mean(vs)) for node, vs in node_buckets.items()}
    if len(obs_node_val) < min_stations:
        return {sid: None for sid in target_stations}
    solved = solve_schur(op, obs_node_val, min_stations=min_stations)
    out: dict[str, float | None] = {}
    for sid in target_stations:
        if sid in EXCLUDED_SPATIAL_STATIONS or sid not in snapped:
            out[sid] = None
            continue
        node = snapped[sid]
        out[sid] = float(solved[node]) if node in solved else None
    return out


def features_v3(
    unit: str,
    origin: pd.Timestamp,
    horizon: int,
    index: dict,
    stations: dict,
    tides: dict,
    spatial_ctx: dict,
    *,
    hide_history: bool = False,
    kind: str = 'h07',
    meteo: dict | None = None,
    active_at_origin: dict[str, tuple[float, int]] | None = None,
    spatial_cache: dict[tuple[int, str], tuple[float, int, float, int, float, int]] | None = None,
) -> dict:
    """Strictly causal (<= origin) feature row for DIRECT_DAILY_V3."""
    h_int = int(horizon)
    origin_date = origin.date() if hasattr(origin, 'date') else origin
    target_date = origin_date + timedelta(days=h_int)
    day = origin_date.toordinal()
    s = stations.get(unit) or {}
    last, value = previous(index, unit, day)
    age = day - last if last is not None else 9999
    missing = bool(hide_history or age > 7)
    own = index.get(unit, ([], {}))[1]
    recent = [v for d, v in own.items() if day - 13 <= d <= day] if not missing else []

    latest = 0.0 if missing else float(value)
    phi = 2 * math.pi * target_date.timetuple().tm_yday / 365.25
    f: dict[str, float | int] = dict(
        h=h_int,
        sin_doy=math.sin(phi),
        cos_doy=math.cos(phi),
        latest=latest,
        age=8 if missing else int(age),
        mean14=float(np.mean(recent)) if recent else 0.0,
        count14=len(recent),
        own_missing=int(missing),
    )
    for lag in (1, 3, 7):
        v = own.get(day - lag) if not missing else None
        if v is not None:
            f[f'd{lag}'] = float(latest - float(v))
            f[f'missing{lag}'] = 0
        else:
            f[f'd{lag}'] = 0.0
            f[f'missing{lag}'] = 1

    active = active_at_origin if active_at_origin is not None else active_stations_at(index, day)
    snapped = spatial_ctx['snapped']
    op = spatial_ctx['op']
    node = snapped.get(unit)
    if node is not None and node in op['node_to_ti']:
        ti = op['node_to_ti'][node]
        my_sea = float(op['sea_km'][ti])
        md3 = op['mouth_distances_km'][ti] if op.get('mouth_distances_km') is not None else None
        f['sea_km'] = my_sea
        if md3 is not None:
            f['d_soai_rap'], f['d_cua_tieu'], f['d_cua_dai'] = float(md3[0]), float(md3[1]), float(md3[2])
        else:
            f['d_soai_rap'] = f['d_cua_tieu'] = f['d_cua_dai'] = my_sea
        f['graph_missing'] = 0

        cache_key = (day, unit)
        if spatial_cache is not None and cache_key in spatial_cache:
            lap_val, lap_miss, gs1, gs1_m, gl1, gl1_m = spatial_cache[cache_key]
        else:
            obs_other_buckets: dict[int, list[float]] = {}
            for u2, (v2, _) in active.items():
                if u2 == unit or u2 in EXCLUDED_SPATIAL_STATIONS or u2 not in snapped:
                    continue
                n2 = snapped[u2]
                if n2 == node:
                    continue
                obs_other_buckets.setdefault(n2, []).append(float(v2))
            obs_other = {n2: float(np.mean(vs)) for n2, vs in obs_other_buckets.items()}
            lap_raw = solve_schur_loo(op, obs_other, node, min_stations=3)
            if math.isfinite(lap_raw):
                lap_val, lap_miss = float(lap_raw), 0
            else:
                lap_val, lap_miss = math.nan, 1

            dist_mat = op['dist_mat']
            node_to_ti = op['node_to_ti']
            sea_arr = op['sea_km']
            sea_cands: list[tuple[float, float]] = []
            land_cands: list[tuple[float, float]] = []
            for n2, v2 in obs_other.items():
                if n2 not in node_to_ti:
                    continue
                ti2 = node_to_ti[n2]
                dw = float(dist_mat[ti, ti2])
                if not math.isfinite(dw) or dw > 60.0:
                    continue
                if sea_arr[ti2] < my_sea - 1.0:
                    sea_cands.append((dw, v2))
                elif sea_arr[ti2] > my_sea + 1.0:
                    land_cands.append((dw, v2))
            sea_cands.sort()
            land_cands.sort()
            gs1 = float(sea_cands[0][1]) if sea_cands else 0.0
            gs1_m = int(not sea_cands)
            gl1 = float(land_cands[0][1]) if land_cands else 0.0
            gl1_m = int(not land_cands)
            if spatial_cache is not None:
                spatial_cache[cache_key] = (lap_val, lap_miss, gs1, gs1_m, gl1, gl1_m)

        if lap_miss == 0:
            f['lap_mm'] = lap_val
            f['lap_missing'] = 0
            f['lap_diff'] = float(lap_val - latest) if not missing else 0.0
        else:
            f['lap_mm'] = latest
            f['lap_missing'] = 1
            f['lap_diff'] = 0.0
        f['g_sea1'] = gs1
        f['g_sea1_missing'] = gs1_m
        f['g_land1'] = gl1
        f['g_land1_missing'] = gl1_m
    else:
        fallback_sea = float(s.get('chainage_km') or 0.0)
        f['sea_km'] = fallback_sea
        f['d_soai_rap'] = f['d_cua_tieu'] = f['d_cua_dai'] = fallback_sea
        f['graph_missing'] = 1
        f['lap_mm'] = latest
        f['lap_missing'] = 1
        f['lap_diff'] = 0.0
        f['g_sea1'] = 0.0
        f['g_sea1_missing'] = 1
        f['g_land1'] = 0.0
        f['g_land1_missing'] = 1

    mouth = {
        'CUA_TIEU_SONG_TIEN': 'FES_CUA_TIEU',
        'CUA_DAI': 'FES_CUA_DAI',
        'HAM_LUONG': 'FES_HAM_LUONG',
    }.get(s.get('river_system') or '', 'FES_CUA_TIEU')
    tide_date = target_date - timedelta(days=1) if kind == 'morning' else target_date
    tide = tides.get((mouth, tide_date.isoformat()))
    tide0 = tides.get((mouth, origin_date.isoformat()))
    f.update(
        tide_max=tide[0] if tide else 0.0,
        tide_range=tide[1] if tide else 0.0,
        tide_delta=(tide[0] - tide0[0]) if (tide and tide0) else 0.0,
        tide_missing=int(tide is None),
    )

    if meteo is not None:
        mouth_map = meteo.get('CUA_TIEU_OFFSHORE', {})
        local_map = meteo.get(_meteo_cell_for(unit, stations), {})
        m_day = mouth_map.get(day)
        l_day = local_map.get(day)
        if (
            m_day and l_day
            and m_day.get('wind_max') is not None
            and m_day.get('onshore') is not None
            and m_day.get('msl') is not None
            and l_day.get('temp') is not None
        ):
            onshore_vals = [
                mouth_map[d]['onshore'] for d in range(day - 2, day + 1)
                if d in mouth_map and mouth_map[d].get('onshore') is not None
            ]
            rain_vals = [
                local_map[d]['precip'] for d in range(day - 6, day + 1)
                if d in local_map and local_map[d].get('precip') is not None
            ]
            et0_vals = [
                local_map[d]['et0'] for d in range(day - 6, day + 1)
                if d in local_map and local_map[d].get('et0') is not None
            ]
            f.update(
                meteo_wind_max=float(m_day['wind_max']),
                meteo_onshore_mean=float(m_day['onshore']),
                meteo_onshore_3d=float(np.mean(onshore_vals)) if onshore_vals else float(m_day['onshore']),
                meteo_msl=float(m_day['msl']),
                meteo_rain_7d=float(sum(rain_vals)) if rain_vals else 0.0,
                meteo_temp_mean=float(l_day['temp']),
                meteo_et0_7d=float(sum(et0_vals)) if et0_vals else 0.0,
                meteo_missing=0,
            )
        else:
            f.update(
                meteo_wind_max=0.0, meteo_onshore_mean=0.0, meteo_onshore_3d=0.0, meteo_msl=0.0,
                meteo_rain_7d=0.0, meteo_temp_mean=0.0, meteo_et0_7d=0.0, meteo_missing=1,
            )
    return f


def fit_v3(family: str, train: pd.DataFrame, columns: list[str], *, n_jobs: int = 1) -> dict:
    """Fit Regime A temporal residual model strictly on own_missing == 0 (NATURAL) rows."""
    nat = train[train.own_missing == 0].copy() if 'own_missing' in train.columns else train.copy()
    x = nat[columns].to_numpy(float)
    y_res = nat.y.to_numpy(float) - nat.latest.to_numpy(float)
    sizes = nat.groupby(['station_id', 'h']).y.transform('size').to_numpy(float)
    weights = 1.0 / sizes
    weights /= weights.mean()
    if family == 'RF':
        model = RandomForestRegressor(
            n_estimators=500, max_depth=10, min_samples_leaf=5,
            max_features=1 / 3, random_state=42, n_jobs=n_jobs,
        )
        model.fit(x, y_res, sample_weight=weights)
        model.n_jobs = 1  # avoid thread-pool overhead on small per-origin predict batches
        return dict(version='DIRECT_DAILY_V3', models=[model], scaler=None, y_scaler=None, residual=True)
    scaler = StandardScaler().fit(x)
    xs = scaler.transform(x)
    ys = StandardScaler().fit(y_res.reshape(-1, 1))
    y_scaled = ys.transform(y_res.reshape(-1, 1)).ravel()
    nets = []
    for seed in SEEDS:
        ix = np.random.default_rng(seed).choice(len(xs), size=len(xs), p=weights / weights.sum())
        net = MLPRegressor(hidden_layer_sizes=(16, 8), alpha=0.01, max_iter=250, random_state=seed)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            net.fit(xs[ix], y_scaled[ix])
        print(json.dumps(dict(stage='MLP_SEED', seed=seed, iterations=net.n_iter_, warnings=len(caught))), flush=True)
        nets.append(net)
    return dict(version='DIRECT_DAILY_V3', models=nets, scaler=scaler, y_scaler=ys, residual=True)


def predict_v3(artifact: dict, frame: pd.DataFrame, columns: list[str]) -> np.ndarray:
    """Predict salinity (g/L) for active (own_missing == 0) rows."""
    if not len(frame):
        return np.array([])
    x = frame[columns].to_numpy(float)
    if artifact['scaler'] is not None:
        x = artifact['scaler'].transform(x)
    y_res = np.mean([m.predict(x) for m in artifact['models']], axis=0)
    if artifact['y_scaler'] is not None:
        y_res = artifact['y_scaler'].inverse_transform(y_res.reshape(-1, 1)).ravel()
    out = y_res + frame.latest.to_numpy(float) if artifact.get('residual') else y_res
    return np.clip(out, 0.0, MAX_SALINITY)


def restrict_cohort(frame: pd.DataFrame, with_meteo: bool, min_origin: str | None = None) -> pd.DataFrame:
    keep = np.ones(len(frame), dtype=bool)
    if with_meteo and 'meteo_missing' in frame.columns:
        keep &= frame['meteo_missing'].to_numpy() == 0
    if min_origin is not None:
        keep &= (frame['origin'] >= pd.Timestamp(min_origin)).to_numpy()
    return frame[keep].reset_index(drop=True)


def split_masks_v3(frame: pd.DataFrame, kind: str) -> tuple[pd.Series, pd.Series, pd.Series]:
    train_end, validation_end = (pd.Timestamp(d) for d in SPLITS_V3[kind])
    historical = frame.station_id == 'SONDOC'
    train = (frame.target_date < train_end) & (~historical | (frame.target_date <= '2009-12-31'))
    validation = ~historical & (frame.origin >= train_end) & (frame.target_date < validation_end)
    test = ~historical & (frame.origin >= validation_end)
    return train, validation, test


def build_natural_and_masked_targets(
    table: pd.DataFrame,
    kind: str,
    stations: dict,
    tides: dict,
    spatial_ctx: dict,
    meteo: dict | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    index = series_index(table)
    active_cache: dict[int, dict[str, tuple[float, int]]] = {}
    spatial_cache: dict[tuple[int, str], tuple[float, int, float, int, float, int]] = {}

    def _active(day_ord: int) -> dict[str, tuple[float, int]]:
        if day_ord not in active_cache:
            active_cache[day_ord] = active_stations_at(index, day_ord)
        return active_cache[day_ord]

    nat_rows = []
    mask_targets = []
    for r in table.itertuples():
        if r.station_id == 'SONDOC' and r.date > pd.Timestamp('2009-12-31'):
            continue
        for h in range(1, 8):
            origin = r.date - pd.Timedelta(days=int(h))
            act = _active(origin.date().toordinal())
            f = features_v3(
                r.station_id, origin, int(h), index, stations, tides, spatial_ctx,
                hide_history=False, kind=kind, meteo=meteo, active_at_origin=act,
                spatial_cache=spatial_cache,
            )
            if not f['own_missing']:
                nat_rows.append(dict(
                    station_id=r.station_id, origin=origin, target_date=r.date,
                    y=float(r.value), scenario='NATURAL', persistence=float(f['latest']),
                    **f,
                ))
            if r.station_id in spatial_ctx['snapped'] and (not f['own_missing'] or f.get('meteo_missing', 0) == 0):
                # Under V3, coupled spatial evaluation scores every snapped Tiền Giang station
                # assuming own history is missing (holding itself out from boundary predictions).
                mask_targets.append(dict(
                    station_id=r.station_id, origin=origin, target_date=r.date,
                    h=h, y=float(r.value), meteo_missing=int(f.get('meteo_missing', 0)),
                ))
    return pd.DataFrame(nat_rows), pd.DataFrame(mask_targets), index


def score_coupled_masked(
    mask_df: pd.DataFrame,
    artifact: dict,
    columns: list[str],
    index: dict,
    stations: dict,
    tides: dict,
    spatial_ctx: dict,
    meteo: dict | None,
    use_meteo: bool,
) -> pd.DataFrame:
    """Evaluate Regime B coupled ML -> 3-mouth Spatial Laplacian on held-out station rows (no leakage)."""
    if not len(mask_df):
        return pd.DataFrame(columns=['station_id', 'origin', 'target_date', 'h', 'scenario', 'y', 'persistence', 'pred'])

    snapped = spatial_ctx['snapped']
    active_cache: dict[int, dict[str, tuple[float, int]]] = {}
    spatial_cache: dict[tuple[int, str], tuple[float, int, float, int, float, int]] = {}
    boundary_cache: dict[tuple[pd.Timestamp, int], dict[str, float]] = {}

    def _active(day_ord: int) -> dict[str, tuple[float, int]]:
        if day_ord not in active_cache:
            active_cache[day_ord] = active_stations_at(index, day_ord)
        return active_cache[day_ord]

    # Collect unique (origin, h) feature rows once and run a single batched predict_v3 call
    origins_h = sorted({(pd.Timestamp(o), int(h)) for o, h in zip(mask_df['origin'], mask_df['h'])})
    feat_rows = []
    feat_keys = []
    fallback_preds: dict[tuple[pd.Timestamp, int], dict[str, float]] = {}
    for origin, h in origins_h:
        act = _active(origin.date().toordinal())
        fallback_preds[(origin, h)] = {}
        for u, (latest_v, _) in act.items():
            if u in EXCLUDED_SPATIAL_STATIONS or u not in snapped:
                continue
            row = features_v3(
                u, origin, h, index, stations, tides, spatial_ctx,
                hide_history=False, kind=artifact.get('kind', 'h07'), meteo=meteo,
                active_at_origin=act, spatial_cache=spatial_cache,
            )
            if use_meteo and row.get('meteo_missing', 0):
                fallback_preds[(origin, h)][u] = float(latest_v)
            else:
                feat_rows.append(row)
                feat_keys.append((origin, h, u))
    if feat_rows:
        ff = pd.DataFrame(feat_rows)
        preds = predict_v3(artifact, ff, columns)
        for (origin, h, u), p in zip(feat_keys, preds):
            fallback_preds[(origin, h)][u] = float(p)
    boundary_cache.update(fallback_preds)

    out_rows = []
    for (origin, h), grp in mask_df.groupby(['origin', 'h'], sort=False):
        bmap = boundary_cache[(pd.Timestamp(origin), int(h))]
        for r in grp.itertuples():
            res = propagate_spatial_v3(
                spatial_ctx, bmap, [r.station_id], exclude_station=r.station_id, min_stations=3,
            )
            val = res.get(r.station_id)
            if val is None or not math.isfinite(val):
                continue
            out_rows.append(dict(
                station_id=r.station_id, origin=r.origin, target_date=r.target_date,
                h=int(r.h), scenario='MASKED_HISTORY', y=float(r.y),
                persistence=np.nan, pred=float(val),
            ))
    return pd.DataFrame(out_rows)


def metrics(frame: pd.DataFrame, pred) -> list[dict]:
    if not len(frame):
        return []
    rows = []
    f = frame.assign(pred=pred)
    for (station, h, scenario), g in f.groupby(['station_id', 'h', 'scenario']):
        error = g.pred - g.y
        have = g.persistence.notna()
        rows.append(dict(
            station_id=station, h=int(h), scenario=scenario, n=len(g),
            MAE=float(np.abs(error).mean()),
            RMSE=float(np.sqrt(np.mean(error ** 2))),
            bias=float(error.mean()),
            persistence_n=int(have.sum()),
            persistence_MAE=float((g.loc[have, 'persistence'] - g.loc[have, 'y']).abs().mean()) if have.any() else None,
            missed_4=int(((g.y >= 4) & (g.pred < 4)).sum()),
            false_4=int(((g.y < 4) & (g.pred >= 4)).sum()),
        ))
    return rows


def historical_estimates(
    own: pd.DataFrame, kind: str, family: str, evaluation: dict, columns: list[str],
    index: dict, stations: dict, tides: dict, spatial_ctx: dict, run_id: str,
    today: pd.Timestamp, meteo: dict | None = None,
) -> tuple[pd.DataFrame, int]:
    train_end = pd.Timestamp(SPLITS_V3[kind][0])
    observed = {(r.station_id, r.date): r.value for r in own.itertuples()}
    active_cache: dict[int, dict[str, tuple[float, int]]] = {}
    spatial_cache: dict[tuple[int, str], tuple[float, int, float, int, float, int]] = {}
    rows = []
    missing = 0
    for unit, g in own.groupby('station_id'):
        if unit == 'SONDOC':
            continue
        for target in pd.date_range(g.date.min(), min(g.date.max(), today)):
            target = target.as_unit('ns')
            origin = target - pd.Timedelta(days=1)
            d_ord = origin.date().toordinal()
            if d_ord not in active_cache:
                active_cache[d_ord] = active_stations_at(index, d_ord)
            f = features_v3(
                unit, origin, 1, index, stations, tides, spatial_ctx,
                kind=kind, meteo=meteo, active_at_origin=active_cache[d_ord],
                spatial_cache=spatial_cache,
            )
            if f['own_missing'] or f.get('meteo_missing'):
                missing += 1
                continue
            rows.append(dict(station_id=unit, target_date=target, origin=origin, **f, observed=observed.get((unit, target))))
    if not rows:
        return pd.DataFrame(), missing
    frame = pd.DataFrame(rows)
    frame['pred'] = predict_v3(evaluation, frame, columns)
    out = frame[['station_id', 'target_date', 'origin', 'pred', 'observed']].copy()
    out['h'] = 1
    out['target_type'] = kind
    out['family'] = family
    out['run_id'] = run_id
    out['model_phase'] = 'evaluation'
    out['in_training_period'] = frame.target_date < train_end
    out['nature'] = f'{family}_HISTORICAL_ESTIMATE'
    return out, missing


def _serving_meteo(meteo: dict | None, origin_iso: str) -> tuple[dict | None, str]:
    if meteo is None:
        return None, 'NOT_USED'
    max_date = (meteo.get('__meta__') or {}).get('max_date')
    if not max_date or origin_iso <= max_date:
        return meteo, 'ARCHIVE'
    from backend.services import trained_daily
    return trained_daily._meteo_for_origin(meteo, origin_iso)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kinds', nargs='+', default=['h07', 'peak2', 'morning'], choices=sorted(SPLITS_V3))
    parser.add_argument('--families', nargs='+', default=['RF', 'MLP'], choices=['RF', 'MLP'])
    parser.add_argument('--with-meteo', action='store_true', help='include causal <= origin Open-Meteo features')
    parser.add_argument('--n-jobs', type=int, default=1, help='worker count for RandomForest fitting')
    parser.add_argument('--min-origin', default=None)
    parser.add_argument('--no-augment-peak2', action='store_true', help='disable shifted-morning and 2h max augmentation for peak2')
    parser.add_argument('--no-publish', action='store_true', help='leave latest_trained_daily.json unchanged')
    args = parser.parse_args()

    captured = datetime.now(timezone.utc)
    today = pd.Timestamp(captured.astimezone(live.VN).date()).as_unit('ns')
    run_id = captured.strftime('%Y%m%dT%H%M%S%fZ')
    out = DEST / 'trained_daily' / run_id
    out.mkdir(parents=True, exist_ok=False)

    snapshot = research.snapshot()
    stations = snapshot['stations']
    graph = canal_salinity.load_graph()
    spatial_ctx = build_spatial_context(stations, graph)
    meteo = load_meteo() if args.with_meteo else None
    meteo_sha = sha(METEO_CSV) if args.with_meteo else None
    canal_sha = sha(canal_salinity.GRAPH / 'graph.npz')
    use_peak2_aug = not args.no_augment_peak2
    two_h_max = load_two_hourly_daily_max() if (use_peak2_aug and 'peak2' in args.kinds) else pd.DataFrame()
    cleaned_2h_sha = sha(CLEANED_2H_CSV) if (use_peak2_aug and 'peak2' in args.kinds and CLEANED_2H_CSV.is_file()) else None

    columns = list(CORE_V3) + (list(METEO_FEATURES) if args.with_meteo else [])
    settings = dict(
        version='DIRECT_DAILY_V3',
        architecture='COUPLED_TEMPORAL_ML_SPATIAL_LAP_MM3',
        created_at=captured.isoformat(),
        horizons=list(range(1, 8)),
        warehouse_version=snapshot['manifest'].get('version'),
        warehouse_observations_sha256=snapshot['manifest']['files'].get('observations.csv.gz'),
        canal_graph_sha256=canal_sha,
        meteo_source='openmeteo_historical_forecast_20261211' if args.with_meteo else None,
        meteo_sha256=meteo_sha,
        meteo_features=list(METEO_FEATURES) if args.with_meteo else [],
        inputs=(
            'Active stations (age <= 7d): residual (y - latest) using graph 3-mouth distances, causal 3-mouth Ridge '
            'Laplacian at origin, canal-network neighbors, astronomical tide levels+delta, and causal <= origin Open-Meteo '
            '(no station ID one-hot). Inactive stations: coupled 3-mouth Ridge Laplacian propagation from active stations.'
        ),
        evaluation='Chronological train/validation/test with horizon purge. Coupled spatial propagation scored on held-out masked stations.',
        meteo_missing_policy='rows whose origin lacks meteorology are dropped from fit and scoring' if args.with_meteo else None,
        min_origin=args.min_origin,
        kinds=args.kinds,
        labels={k: audit.LABELS[k] for k in args.kinds},
        train_end={k: SPLITS_V3[k][0] for k in args.kinds},
        validation_end={k: SPLITS_V3[k][1] for k in args.kinds},
        target_form='decoupled: residual (y - latest) for age <= 7d; 3-mouth Ridge Laplacian for cold/unmeasured stations',
        RF=dict(trees=500, max_depth=10, min_leaf=5, max_features=1 / 3, seed=42),
        MLP=dict(hidden=[16, 8], alpha=0.01, max_iter=250, seeds=SEEDS),
        operational_use=False,
    )
    (out / 'settings.json').write_text(json.dumps(settings, indent=2), encoding='utf-8')

    table = pd.concat([audit.targets(), live.live_targets(captured)], ignore_index=True)
    table = table[table.date <= today].drop_duplicates(['station_id', 'target_type', 'date'], keep='last')
    table = table[~((table.station_id == 'SONDOC') & (table.date > '2009-12-31'))]
    table.to_csv(out / 'input_targets.csv.gz', index=False, compression='gzip')

    tides = load_tides()
    reports, map_rows, future, artifacts = [], [], [], []
    today_iso = str(today.date())
    meteo_today, meteo_today_src = _serving_meteo(meteo, today_iso)

    for kind in args.kinds:
        own = table[table.target_type == kind].copy()
        ids = sorted(own.station_id.unique())
        print(json.dumps(dict(stage='BUILD', kind=kind, labels=len(own), stations=len(ids))), flush=True)
        nat_df, mask_df, index = build_natural_and_masked_targets(own, kind, stations, tides, spatial_ctx, meteo=meteo)
        before = len(nat_df)
        nat_df = restrict_cohort(nat_df, args.with_meteo, args.min_origin)
        mask_df = restrict_cohort(mask_df, args.with_meteo, args.min_origin)
        print(json.dumps(dict(stage='COHORT', kind=kind, nat_rows=len(nat_df), dropped=before - len(nat_df), mask_rows=len(mask_df))), flush=True)

        tr, va, te = split_masks_v3(nat_df, kind)
        train_nat, val_nat, test_nat = nat_df[tr], nat_df[va], nat_df[te]
        tr_m, va_m, te_m = split_masks_v3(mask_df, kind)
        val_mask, test_mask = mask_df[va_m], mask_df[te_m]

        nat_df.to_csv(out / f'features_{kind}.csv.gz', index=False, compression='gzip')
        print(json.dumps(dict(stage='COUNTS', kind=kind, train=len(train_nat), validation=len(val_nat), test=len(test_nat))), flush=True)
        if min(len(train_nat), len(val_nat), len(test_nat)) < 30:
            raise ValueError(f'Insufficient chronological evaluation for {kind}')

        fit_train_nat = train_nat
        fit_deploy_nat = nat_df
        if kind == 'peak2' and use_peak2_aug:
            eval_cutoff = pd.Timestamp(SPLITS_V3['peak2'][0]).as_unit('ns')
            aug_eval_tbl, aug_eval_stats = build_peak2_augmented_table(table, two_h_max, cutoff_date=eval_cutoff)
            aug_eval_nat, _, _ = build_natural_and_masked_targets(aug_eval_tbl, 'peak2', stations, tides, spatial_ctx, meteo=meteo)
            aug_eval_nat = restrict_cohort(aug_eval_nat, args.with_meteo, args.min_origin)
            fit_train_nat = aug_eval_nat[(aug_eval_nat.target_date < eval_cutoff) & (aug_eval_nat.own_missing == 0)].reset_index(drop=True)

            deploy_cutoff = (today + pd.Timedelta(days=1)).as_unit('ns')
            aug_dep_tbl, aug_dep_stats = build_peak2_augmented_table(table, two_h_max, cutoff_date=deploy_cutoff)
            aug_dep_nat, _, _ = build_natural_and_masked_targets(aug_dep_tbl, 'peak2', stations, tides, spatial_ctx, meteo=meteo)
            aug_dep_nat = restrict_cohort(aug_dep_nat, args.with_meteo, args.min_origin)
            fit_deploy_nat = aug_dep_nat[aug_dep_nat.own_missing == 0].reset_index(drop=True)

            settings['peak2_augmentation'] = dict(
                enabled=True,
                shift_days=-1,
                min_samples_per_day=8,
                cleaned_2h_sha256=cleaned_2h_sha,
                eval_table_stats=aug_eval_stats,
                deploy_table_stats=aug_dep_stats,
                eval_train_rows=int(len(fit_train_nat)),
                deploy_fit_rows=int(len(fit_deploy_nat)),
            )
            (out / 'settings.json').write_text(json.dumps(settings, indent=2), encoding='utf-8')
            print(json.dumps(dict(stage='PEAK2_AUGMENT', **settings['peak2_augmentation'])), flush=True)

        for family in args.families:
            print(json.dumps(dict(stage='FIT_EVALUATION', kind=kind, family=family)), flush=True)
            evaluation = fit_v3(family, fit_train_nat, columns, n_jobs=args.n_jobs)
            evaluation['kind'] = kind
            val_pred = predict_v3(evaluation, val_nat, columns)
            test_pred = predict_v3(evaluation, test_nat, columns)

            val_scored_mask = score_coupled_masked(val_mask, evaluation, columns, index, stations, tides, spatial_ctx, meteo, args.with_meteo)
            test_scored_mask = score_coupled_masked(test_mask, evaluation, columns, index, stations, tides, spatial_ctx, meteo, args.with_meteo)

            reports.extend(dict(kind=kind, family=family, split='validation', **m) for m in metrics(val_nat, val_pred))
            if len(val_scored_mask):
                reports.extend(dict(kind=kind, family=family, split='validation', **m) for m in metrics(val_scored_mask, val_scored_mask['pred']))
            reports.extend(dict(kind=kind, family=family, split='test', **m) for m in metrics(test_nat, test_pred))
            if len(test_scored_mask):
                reports.extend(dict(kind=kind, family=family, split='test', **m) for m in metrics(test_scored_mask, test_scored_mask['pred']))

            test_nat_out = test_nat[['station_id', 'origin', 'target_date', 'h', 'scenario', 'y', 'persistence']].copy()
            test_nat_out['pred'] = test_pred
            test_all_out = pd.concat([test_nat_out, test_scored_mask], ignore_index=True)
            test_all_out.to_csv(out / f'evaluation_{kind}_{family}.csv.gz', index=False, compression='gzip')
            joblib.dump(
                dict(**evaluation, columns=columns, station_ids=ids, meteo_features=list(METEO_FEATURES) if args.with_meteo else []),
                out / f'evaluation_{kind}_{family}.joblib',
            )

            estimates, no_input = historical_estimates(
                own, kind, family, evaluation, columns, index, stations, tides, spatial_ctx, run_id, today, meteo=meteo,
            )
            if len(estimates):
                estimates.to_csv(out / f'historical_estimates_{kind}_{family}.csv.gz', index=False, compression='gzip')
            print(json.dumps(dict(
                stage='HISTORICAL_ESTIMATES', kind=kind, family=family, rows=len(estimates), days_missing_input=no_input,
                first=str(estimates.target_date.min().date()) if len(estimates) else None,
                last=str(estimates.target_date.max().date()) if len(estimates) else None,
            )), flush=True)

            observed_keys = {(r.station_id, r.date) for r in own.itertuples()}
            gap = []
            for unit, g in own.groupby('station_id'):
                if unit == 'SONDOC':
                    continue
                start = max(g.date.min(), pd.Timestamp(settings['validation_end'][kind]) + pd.Timedelta(days=7))
                end = min(g.date.max(), today)
                for target in pd.date_range(start, end):
                    target = target.as_unit('ns')
                    h = 7
                    if (unit, target) in observed_keys:
                        continue
                    origin = target - pd.Timedelta(days=h)
                    row = features_v3(unit, origin, h, index, stations, tides, spatial_ctx, kind=kind, meteo=meteo)
                    if row['own_missing'] or row.get('meteo_missing'):
                        continue
                    gap.append(dict(station_id=unit, origin=origin, target_date=target, **row))
            if gap:
                gap_frame = pd.DataFrame(gap)
                gap_pred = predict_v3(evaluation, gap_frame, columns)
                map_rows.extend(
                    dict(
                        station_id=r.station_id, target_type=kind, target_date=str(r.target_date.date()),
                        origin=str(r.origin.date()), h=7, family=family, pred=float(p),
                        nature='HISTORICAL_GAP_ESTIMATE',
                    )
                    for r, p in zip(gap_frame.itertuples(), gap_pred)
                )
            map_rows.extend(
                dict(
                    station_id=r.station_id, target_type=kind, target_date=str(r.target_date.date()),
                    origin=str(r.origin.date()), h=int(r.h), family=family, pred=float(r.pred),
                    nature='HELD_OUT_PREDICTION',
                )
                for r in test_nat_out.itertuples()
            )

            print(json.dumps(dict(stage='FIT_DEPLOYMENT', kind=kind, family=family)), flush=True)
            deployment = fit_v3(family, fit_deploy_nat, columns, n_jobs=args.n_jobs)
            deployment['kind'] = kind
            artifact = out / f'deployment_{kind}_{family}.joblib'
            joblib.dump(
                dict(**deployment, columns=columns, station_ids=ids, meteo_features=list(METEO_FEATURES) if args.with_meteo else []),
                artifact,
            )
            artifacts.append(dict(kind=kind, family=family, file=artifact.name, sha256=sha(artifact), fit_rows=int((fit_deploy_nat.own_missing == 0).sum())))

            active_today = active_stations_at(index, today.date().toordinal())
            for h in range(1, 8):
                valid_date = str((today + pd.Timedelta(days=h)).date())
                active_rows = []
                inactive_units = []
                for unit in sorted(own.station_id.unique()):
                    if unit in active_today:
                        active_rows.append(dict(
                            station_id=unit,
                            **features_v3(
                                unit, today, h, index, stations, tides, spatial_ctx,
                                kind=kind, meteo=meteo_today, active_at_origin=active_today,
                            ),
                        ))
                    else:
                        inactive_units.append(unit)
                boundary_map: dict[str, float] = {}
                if active_rows:
                    af = pd.DataFrame(active_rows)
                    if meteo_today_src == 'MISSING':
                        preds = [float(r.latest) for r in af.itertuples()]
                    else:
                        raw_preds = predict_v3(deployment, af, columns)
                        preds = [
                            float(r.latest) if getattr(r, 'meteo_missing', 0) else float(p)
                            for r, p in zip(af.itertuples(), raw_preds)
                        ]
                    for r, p in zip(af.itertuples(), preds):
                        boundary_map[r.station_id] = float(p)
                        future.append(dict(
                            station_id=r.station_id, target_type=kind, valid_date=valid_date,
                            origin=today_iso, h=int(h), family=family, pred=float(p),
                            own_history_missing=False, history_age_days=int(r.age),
                            meteo_missing=bool(getattr(r, 'meteo_missing', 0)) or (meteo_today_src == 'MISSING'),
                            nature='DIRECT_FUTURE_FORECAST',
                        ))
                if inactive_units:
                    prop = propagate_spatial_v3(spatial_ctx, boundary_map, inactive_units)
                    for unit in inactive_units:
                        val = prop.get(unit)
                        if val is None:
                            continue
                        future.append(dict(
                            station_id=unit, target_type=kind, valid_date=valid_date,
                            origin=today_iso, h=int(h), family=family, pred=float(val),
                            own_history_missing=True, history_age_days=9999,
                            meteo_missing=(meteo_today_src == 'MISSING'),
                            nature='SPATIAL_COUPLED_FORECAST',
                        ))
            print(json.dumps(dict(stage='DONE_MODEL', kind=kind, family=family)), flush=True)
            pd.DataFrame(reports).to_csv(out / 'metrics.csv', index=False)

    pd.DataFrame(reports).to_csv(out / 'metrics.csv', index=False)
    pd.DataFrame(map_rows).to_csv(out / 'historical.csv.gz', index=False, compression='gzip')
    payload = dict(version=settings['version'], computed_at=captured.isoformat(), issue_date=today_iso, records=future, operational_use=False)
    (out / 'future.json').write_text(json.dumps(payload, allow_nan=False), encoding='utf-8')
    manifest = dict(
        version=settings['version'], run_id=run_id, settings=settings, artifacts=artifacts,
        input_sha256=sha(out / 'input_targets.csv.gz'),
        files={p.name: sha(p) for p in out.iterdir() if p.is_file()},
        counts=dict(future_predictions=len(future), historical_predictions=len(map_rows)),
        publication_status='INTERNAL',
    )
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    if not args.no_publish:
        pointer = DEST / 'latest_trained_daily.json'
        pending = pointer.with_suffix('.tmp')
        pending.write_text(json.dumps(dict(run_id=run_id, sha256=sha(out / 'manifest.json'))), encoding='utf-8')
        pending.replace(pointer)
    print(json.dumps(dict(stage='COMPLETE', folder=str(out), **manifest['counts'])), flush=True)


if __name__ == '__main__':
    main()
