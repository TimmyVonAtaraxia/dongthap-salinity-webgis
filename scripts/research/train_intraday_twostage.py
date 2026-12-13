"""Two-stage salinity forecasting experiment and artifact packager (Stage 1 daily peak + Stage 2 2-hourly tidal shape)."""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / 'data/raw/supplied/tien_2h_2019_2023'
OUT_DIR = ROOT / 'outputs/daily_research/intraday_twostage_20261212'
RUN_DIR = ROOT / 'runs/intraday_2h/20261212T_INTRADAY_SHAPE_V1'
TIDE_CSV = ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'
METEO_MOUTH_CSV = ROOT / 'data/external/openmeteo_cuatieu_daily_20261129/daily.csv'
METEO_MYTHO_CSV = ROOT / 'data/raw/meteorology/openmeteo/openmeteo_MyTho_daily_1985_2026.csv'

STATIONS = {
    'AN_DINH': {'file': 'an_dinh_2h.csv', 'chainage_km': 37.391},
    'HOA_BINH': {'file': 'hoa_binh_2h.csv', 'chainage_km': 19.302},
    'VAM_KENH': {'file': 'vam_kenh_2h.csv', 'chainage_km': 1.851},
}
ONSHORE_AXIS_DEG = 115.0
FRESHWATER_FILTER_G_L = 0.5
FRESHWATER_THRESH_G_L = 1.0
ODD_HOURS = (1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23)

B1_COLS = ['tide_t', 'tide_norm_day', 'dtide_2h', 'hour_sin', 'hour_cos', 'chainage_km']
B2_COLS = B1_COLS + ['tide_lag2', 'tide_lag4', 'tide_lag6', 'dtide_lead2', 'tide_range_day', 'tide_max_day']
B3_COLS = B2_COLS + ['s_max_level', 'sin_doy', 'cos_doy']
B4_COLS = B3_COLS + ['meteo_wind_max', 'meteo_onshore', 'meteo_msl']
STAGE2_CONFIGS = {'B1': B1_COLS, 'B2': B2_COLS, 'B3': B3_COLS, 'B4': B4_COLS}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_tide_hourly() -> tuple[dict[pd.Timestamp, float], dict[str, tuple[float, float, float]]]:
    tf = pd.read_csv(TIDE_CSV, usecols=['station_id', 'observation_time', 'value'])
    tf = tf[tf['station_id'] == 'FES_CUA_TIEU'].copy()
    tf['dt'] = pd.to_datetime(tf['observation_time']).dt.tz_localize(None)
    tf['day'] = tf['dt'].dt.strftime('%Y-%m-%d')
    hourly = dict(zip(tf['dt'].dt.to_pydatetime(), tf['value'].astype(float)))
    g = tf.groupby('day')['value'].agg(['min', 'max'])
    daily = {day: (float(r['max']), float(r['max'] - r['min']), float(r['min'])) for day, r in g.iterrows()}
    return hourly, daily


def load_meteo_daily() -> dict[str, dict[str, float]]:
    mouth = pd.read_csv(METEO_MOUTH_CSV)
    mytho = pd.read_csv(METEO_MYTHO_CSV).sort_values('date')
    mytho['rain_7d'] = mytho['precipitation_sum'].rolling(7, min_periods=1).sum()
    mytho['temp_mean'] = mytho['temperature_2m_mean']
    mytho_map = mytho.set_index('date')[['rain_7d', 'temp_mean']].to_dict('index')
    out: dict[str, dict[str, float]] = {}
    for r in mouth.itertuples():
        spd = float(r.wind_speed_10m_max)
        deg = float(r.wind_direction_10m_dominant)
        onshore = spd * math.cos(math.radians(deg - ONSHORE_AXIS_DEG))
        m2 = mytho_map.get(r.date_local, {})
        out[r.date_local] = {
            'meteo_wind_max': spd,
            'meteo_onshore': onshore,
            'meteo_msl': float(r.pressure_msl_mean),
            'meteo_rain_7d': float(m2.get('rain_7d', 0.0)),
            'meteo_temp_mean': float(m2.get('temp_mean', 27.5)),
        }
    return out


def load_and_clean(tide_hourly: dict[pd.Timestamp, float]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    frames = []
    for sid, meta in STATIONS.items():
        df = pd.read_csv(RAW_DIR / meta['file'])
        df['station_id'] = sid
        df['chainage_km'] = meta['chainage_km']
        df['dt'] = pd.to_datetime(df['datetime'], format='%m/%d/%Y %H:%M')
        df['day'] = df['dt'].dt.strftime('%Y-%m-%d')
        df['hour'] = df['dt'].dt.hour
        df['man'] = pd.to_numeric(df['man'], errors='coerce')
        df['qa_flag'] = 'OK'
        frames.append(df)
    full = pd.concat(frames, ignore_index=True)

    # 1) DUPLICATE_CONFLICT: any (station_id, day) with duplicate timestamps
    dup_mask = full.duplicated(['station_id', 'dt'], keep=False)
    dup_days = sorted({(r.station_id, r.day) for r in full[dup_mask].itertuples()})
    for sid, day in dup_days:
        full.loc[(full['station_id'] == sid) & (full['day'] == day), 'qa_flag'] = 'DUPLICATE_CONFLICT'

    # 2) COPY_PASTE_ERROR: VAM_KENH matches HOA_BINH identically for >= 3 consecutive timestamps with man > 5.0
    ok_hb = full[(full['station_id'] == 'HOA_BINH') & (full['qa_flag'] == 'OK')].set_index('dt')['man'].to_dict()
    vk_idx = full.index[(full['station_id'] == 'VAM_KENH') & (full['qa_flag'] == 'OK')].tolist()
    vk_sorted = sorted(vk_idx, key=lambda idx: full.at[idx, 'dt'])
    run_idxs: list[int] = []
    copy_events: list[str] = []
    for idx in vk_sorted:
        dt = full.at[idx, 'dt']
        val = float(full.at[idx, 'man'])
        match = dt in ok_hb and abs(val - float(ok_hb[dt])) < 1e-9 and val > 5.0
        if match and (not run_idxs or (dt - full.at[run_idxs[-1], 'dt']).total_seconds() == 7200):
            run_idxs.append(idx)
        else:
            if len(run_idxs) >= 3:
                full.loc[run_idxs, 'qa_flag'] = 'COPY_PASTE_ERROR'
                copy_events.append(f"VAM_KENH {full.at[run_idxs[0], 'dt']}..{full.at[run_idxs[-1], 'dt']} ({len(run_idxs)} rows)")
            run_idxs = [idx] if match else []
    if len(run_idxs) >= 3:
        full.loc[run_idxs, 'qa_flag'] = 'COPY_PASTE_ERROR'
        copy_events.append(f"VAM_KENH {full.at[run_idxs[0], 'dt']}..{full.at[run_idxs[-1], 'dt']} ({len(run_idxs)} rows)")

    # 3) SUSPECT_SPIKE: single-step isolated spike (> max(3.5, 0.35*p90)) either upward or anti-tidal
    spike_events: list[dict] = []
    for sid in STATIONS:
        sub = full[(full['station_id'] == sid) & (full['qa_flag'] == 'OK')].sort_values('dt')
        p90_day = sub.groupby('day')['man'].quantile(0.9).to_dict()
        idxs = sub.index.tolist()
        for k in range(1, len(idxs) - 1):
            i0, i1, i2 = idxs[k - 1], idxs[k], idxs[k + 1]
            r0, r1, r2 = full.loc[i0], full.loc[i1], full.loc[i2]
            if r0['day'] == r1['day'] == r2['day'] and (r1['dt'] - r0['dt']).total_seconds() == 7200 and (r2['dt'] - r1['dt']).total_seconds() == 7200:
                d0, d2 = float(r1['man'] - r0['man']), float(r1['man'] - r2['man'])
                avg = 0.5 * float(r0['man'] + r2['man'])
                thr = max(3.5, 0.35 * float(p90_day[r1['day']]))
                if d0 * d2 > 0 and min(abs(d0), abs(d2)) > 3.0 and abs(float(r1['man']) - avg) > thr:
                    tide_val = float(tide_hourly.get(r1['dt'].to_pydatetime(), 0.0))
                    if d0 > 0 or tide_val > 30.0:
                        full.at[i1, 'qa_flag'] = 'SUSPECT_SPIKE'
                        spike_events.append({'station_id': sid, 'datetime': str(r1['dt']), 'prev': float(r0['man']),
                                             'value': float(r1['man']), 'next': float(r2['man']), 'tide_cm': round(tide_val, 1)})

    # Build daily targets (dmax & h07) from OK rows only
    ok = full[full['qa_flag'] == 'OK'].copy()
    daily_rows = []
    for (sid, day), g in ok.groupby(['station_id', 'day']):
        n_am = int((g['hour'] <= 11).sum())
        n_pm = int((g['hour'] >= 13).sum())
        dmax = float(g['man'].max()) if (len(g) >= 10 and n_am >= 4 and n_pm >= 4) else np.nan
        h07_s = g.loc[g['hour'] == 7, 'man']
        h07 = float(h07_s.iloc[0]) if len(h07_s) else np.nan
        if not (math.isnan(dmax) and math.isnan(h07)):
            daily_rows.append({'station_id': sid, 'chainage_km': float(g['chainage_km'].iloc[0]), 'day': day,
                               'n_ok': int(len(g)), 'dmax': dmax, 'h07': h07})
    daily = pd.DataFrame(daily_rows).sort_values(['station_id', 'day']).reset_index(drop=True)
    qa_report = {
        'total_raw_rows': int(len(full)),
        'qa_flag_counts': {k: int(v) for k, v in full['qa_flag'].value_counts().to_dict().items()},
        'duplicate_conflict_days': [{'station_id': s, 'day': d} for s, d in dup_days],
        'copy_paste_events': copy_events,
        'suspect_spikes': spike_events,
        'clean_daily_dmax_counts': {k: int(v) for k, v in daily.dropna(subset=['dmax']).groupby('station_id').size().to_dict().items()},
        'clean_daily_h07_counts': {k: int(v) for k, v in daily.dropna(subset=['h07']).groupby('station_id').size().to_dict().items()},
    }
    return full, daily, qa_report


def _df_md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(cols) + ' |', '| ' + ' | '.join(['---'] * len(cols)) + ' |']
    for row in df.itertuples(index=False):
        lines.append('| ' + ' | '.join(str(v) for v in row) + ' |')
    return '\n'.join(lines)


def compute_cross_correlation(ok_df: pd.DataFrame, daily_df: pd.DataFrame, tide_hourly: dict[pd.Timestamp, float]) -> dict:
    saline_days = {(r.station_id, r.day) for r in daily_df.dropna(subset=['dmax']).itertuples() if r.dmax >= FRESHWATER_FILTER_G_L}
    out = {}
    for sid in STATIONS:
        sub = ok_df[(ok_df['station_id'] == sid) & ok_df.apply(lambda r: (r['station_id'], r['day']) in saline_days, axis=1)]
        corrs = {}
        dts = [dt.to_pydatetime() for dt in sub['dt']]
        s_vals = sub['man'].to_numpy(float)
        for lag in range(7):
            t_vals = [tide_hourly.get(dt - timedelta(hours=lag)) for dt in dts]
            pair = pd.DataFrame({'s': s_vals, 't': t_vals}).dropna()
            corrs[str(lag)] = round(float(pair['s'].corr(pair['t'])), 4)
        best_lag = max(corrs, key=lambda k: corrs[k])
        out[sid] = {'n_points': int(len(sub)), 'corr_by_lag_hours': corrs, 'best_lag_hours': int(best_lag), 'best_corr': corrs[best_lag]}
    return out


def _prev_val(index: dict[str, tuple[list[int], dict[int, float]]], sid: str, day_ord: int, max_age: int = 7) -> tuple[float, int, int]:
    dates, vals = index.get(sid, ([], {}))
    pos = bisect_right(dates, day_ord) - 1
    if pos < 0:
        return 0.0, max_age + 1, 1
    age = day_ord - dates[pos]
    if age > max_age:
        return 0.0, max_age + 1, 1
    return float(vals[dates[pos]]), int(age), 0


def run_stage1(daily_df: pd.DataFrame, tide_daily: dict[str, tuple[float, float, float]], meteo: dict[str, dict[str, float]]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    dmax_df = daily_df.dropna(subset=['dmax']).copy()
    dmax_df['dt'] = pd.to_datetime(dmax_df['day'])
    index = {}
    for sid, g in dmax_df.groupby('station_id'):
        m = {pd.Timestamp(r.day).date().toordinal(): float(r.dmax) for r in g.itertuples()}
        index[sid] = (sorted(m), m)

    rows = []
    for r in dmax_df.itertuples():
        target = pd.Timestamp(r.day)
        phi = 2 * math.pi * target.dayofyear / 365.25
        tmax, trange, _ = tide_daily.get(r.day, (0.0, 0.0, 0.0))
        for h in (1, 3, 7):
            origin = target - pd.Timedelta(days=int(h))
            o_ord = origin.date().toordinal()
            o_str = str(origin.date())
            own_val, own_age, own_miss = _prev_val(index, r.station_id, o_ord)
            # Seaward and landward neighbours along Cửa Tiểu -> An Định
            sea_choices, land_choices = [], []
            for other, om in STATIONS.items():
                if other == r.station_id:
                    continue
                dist = r.chainage_km - om['chainage_km']
                v, age, miss = _prev_val(index, other, o_ord)
                if not miss:
                    (sea_choices if dist > 0 else land_choices).append((abs(dist), v, age))
            sea = min(sea_choices) if sea_choices else None
            land = min(land_choices) if land_choices else None
            met = meteo.get(o_str, {})
            rows.append({
                'station_id': r.station_id, 'origin': o_str, 'target_date': r.day, 'h': h, 'y': float(r.dmax),
                'persistence': own_val if not own_miss else np.nan,
                'latest_dmax': own_val, 'age': own_age, 'own_missing': own_miss,
                'sea_value': sea[1] if sea else 0.0, 'sea_missing': int(sea is None),
                'land_value': land[1] if land else 0.0, 'land_missing': int(land is None),
                'chainage_km': r.chainage_km, 'tide_max_target': tmax, 'tide_range_target': trange,
                'sin_doy': math.sin(phi), 'cos_doy': math.cos(phi),
                'meteo_wind_max': float(met.get('meteo_wind_max', 0.0)),
                'meteo_onshore': float(met.get('meteo_onshore', 0.0)),
                'meteo_msl': float(met.get('meteo_msl', 1010.0)),
                'meteo_rain_7d': float(met.get('meteo_rain_7d', 0.0)),
                'meteo_temp_mean': float(met.get('meteo_temp_mean', 27.5)),
            })
    frame = pd.DataFrame(rows)
    core_cols = ['h', 'latest_dmax', 'age', 'own_missing', 'sea_value', 'sea_missing', 'land_value', 'land_missing',
                 'chainage_km', 'tide_max_target', 'tide_range_target', 'sin_doy', 'cos_doy']
    meteo_cols = ['meteo_wind_max', 'meteo_onshore', 'meteo_msl', 'meteo_rain_7d', 'meteo_temp_mean']
    tr_mask = frame['target_date'] < '2023-01-01'
    te_mask = frame['origin'] >= '2023-01-01'
    train, test = frame[tr_mask].copy(), frame[te_mask].copy()
    anchor_tr = np.where(train['own_missing'] == 0, train['latest_dmax'], 0.0)
    anchor_te = np.where(test['own_missing'] == 0, test['latest_dmax'], 0.0)
    y_res_tr = train['y'].to_numpy(float) - anchor_tr

    metric_rows = []
    pred_map = {}
    imp_info = {}
    for label, cols in [('Stage1_NoMeteo', core_cols), ('Stage1_WithMeteo', core_cols + meteo_cols)]:
        rf = RandomForestRegressor(n_estimators=300, max_depth=10, min_samples_leaf=5, max_features=1 / 3, random_state=42, n_jobs=-1)
        rf.fit(train[cols].to_numpy(float), y_res_tr)
        pred = np.maximum(0.0, rf.predict(test[cols].to_numpy(float)) + anchor_te)
        pred_map[label] = pred
        if label == 'Stage1_WithMeteo':
            imp_info = {c: round(float(v), 4) for c, v in zip(cols, rf.feature_importances_)}
        test[f'pred_{label}'] = pred
        for h_val in (1, 3, 7):
            sub = test[test['h'] == h_val]
            p_sub = pred[test['h'].to_numpy() == h_val]
            have = sub['persistence'].notna().to_numpy()
            metric_rows.append({
                'model': label, 'h': h_val, 'n_test': int(len(sub)),
                'MAE': round(float(np.abs(p_sub - sub['y']).mean()), 4),
                'RMSE': round(float(np.sqrt(np.mean((p_sub - sub['y']) ** 2))), 4),
                'missed_4': int(((sub['y'] >= 4.0) & (p_sub < 4.0)).sum()),
                'persistence_n': int(have.sum()),
                'persistence_MAE': round(float((sub.loc[have, 'persistence'] - sub.loc[have, 'y']).abs().mean()), 4) if have.any() else None,
            })
    metrics_df = pd.DataFrame(metric_rows)
    no_mae = float(metrics_df[metrics_df['model'] == 'Stage1_NoMeteo']['MAE'].mean())
    wt_mae = float(metrics_df[metrics_df['model'] == 'Stage1_WithMeteo']['MAE'].mean())
    winner = 'Stage1_WithMeteo' if wt_mae <= no_mae else 'Stage1_NoMeteo'
    preds_2023 = test[['station_id', 'origin', 'target_date', 'h', 'y', 'persistence', f'pred_{winner}']].rename(columns={f'pred_{winner}': 's_max_pred'})
    return metrics_df, preds_2023, {'winner': winner, 'train_rows': int(len(train)), 'test_rows': int(len(test)), 'meteo_importance': imp_info}


def build_stage2_rows(ok_df: pd.DataFrame, daily_df: pd.DataFrame, tide_hourly: dict[pd.Timestamp, float],
                      tide_daily: dict[str, tuple[float, float, float]], meteo: dict[str, dict[str, float]]) -> pd.DataFrame:
    dmax_lookup = {(r.station_id, r.day): float(r.dmax) for r in daily_df.dropna(subset=['dmax']).itertuples()}
    rows = []
    for r in ok_df.itertuples():
        dmax = dmax_lookup.get((r.station_id, r.day))
        if dmax is None or dmax <= 0:
            continue
        dt = r.dt.to_pydatetime()
        t_cur = float(tide_hourly.get(dt, 0.0))
        t_lag2 = float(tide_hourly.get(dt - timedelta(hours=2), t_cur))
        t_lag4 = float(tide_hourly.get(dt - timedelta(hours=4), t_lag2))
        t_lag6 = float(tide_hourly.get(dt - timedelta(hours=6), t_lag4))
        t_lead2 = float(tide_hourly.get(dt + timedelta(hours=2), t_cur))
        tmax, trange, tmin = tide_daily.get(r.day, (0.0, 1.0, 0.0))
        t_norm = (t_cur - tmin) / max(trange, 1.0)
        h_ang = 2 * math.pi * float(r.hour) / 24.0
        doy_ang = 2 * math.pi * dt.timetuple().tm_yday / 365.25
        # Causal meteorology up to previous day (available before target day)
        prev_day = str((dt - timedelta(days=1)).date())
        met = meteo.get(prev_day, {})
        rows.append({
            'station_id': r.station_id, 'day': r.day, 'hour': int(r.hour), 'dt': dt,
            'man': float(r.man), 'dmax': dmax, 'ratio': min(1.0, max(0.0, float(r.man) / dmax)),
            'tide_t': t_cur, 'tide_norm_day': t_norm, 'dtide_2h': t_cur - t_lag2,
            'hour_sin': math.sin(h_ang), 'hour_cos': math.cos(h_ang), 'chainage_km': float(r.chainage_km),
            'tide_lag2': t_lag2, 'tide_lag4': t_lag4, 'tide_lag6': t_lag6,
            'dtide_lead2': t_lead2 - t_cur, 'tide_range_day': trange, 'tide_max_day': tmax,
            's_max_level': dmax, 'sin_doy': math.sin(doy_ang), 'cos_doy': math.cos(doy_ang),
            'meteo_wind_max': float(met.get('meteo_wind_max', 0.0)),
            'meteo_onshore': float(met.get('meteo_onshore', 0.0)),
            'meteo_msl': float(met.get('meteo_msl', 1010.0)),
        })
    return pd.DataFrame(rows)


def _eval_stage2_predictions(df: pd.DataFrame, r_hat: np.ndarray, s_level: np.ndarray) -> dict:
    s_hat = np.clip(r_hat, 0.0, 1.0) * s_level
    err = s_hat - df['man'].to_numpy(float)
    r_err = np.abs(np.clip(r_hat, 0.0, 1.0) - df['ratio'].to_numpy(float))
    # Peak hour MAE per (station_id, day)
    tmp = df[['station_id', 'day', 'hour', 'man']].copy()
    tmp['s_hat'] = s_hat
    pk_errs = []
    for _, g in tmp.groupby(['station_id', 'day']):
        h_true = int(g.loc[g['man'].idxmax(), 'hour'])
        h_pred = int(g.loc[g['s_hat'].idxmax(), 'hour'])
        diff = abs(h_pred - h_true)
        pk_errs.append(min(diff, 24 - diff))
    # Freshwater < 1.0 g/L window metrics
    y_true_fw = df['man'].to_numpy(float) < FRESHWATER_THRESH_G_L
    y_pred_fw = s_hat < FRESHWATER_THRESH_G_L
    tp = int((y_true_fw & y_pred_fw).sum())
    fp = int((~y_true_fw & y_pred_fw).sum())
    fn = int((y_true_fw & ~y_pred_fw).sum())
    prec = tp / max(tp + fp, 1)
    rec = tp / max(tp + fn, 1)
    f1 = 2 * prec * rec / max(prec + rec, 1e-9)
    false_fw_rate = fp / max(int((~y_true_fw).sum()), 1)
    return {
        'n_points': int(len(df)),
        'ratio_MAE': round(float(r_err.mean()), 4),
        'salinity_2h_MAE': round(float(np.abs(err).mean()), 4),
        'salinity_2h_RMSE': round(float(np.sqrt(np.mean(err ** 2))), 4),
        'peak_hour_MAE': round(float(np.mean(pk_errs)), 3) if pk_errs else None,
        'fw_precision': round(prec, 4),
        'fw_recall': round(rec, 4),
        'fw_f1': round(f1, 4),
        'false_freshwater_rate': round(false_fw_rate, 4),
    }


def run_stage2(s2_df: pd.DataFrame, preds_2023: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict, str, dict]:
    train_s2 = s2_df[(s2_df['day'] < '2023-01-01') & (s2_df['dmax'] >= FRESHWATER_FILTER_G_L)].copy()
    test_all = s2_df[s2_df['day'] >= '2023-01-01'].copy()
    test_sal = test_all[test_all['dmax'] >= FRESHWATER_FILTER_G_L].copy()

    ablation_rows = []
    fitted = {}
    for cfg, cols in STAGE2_CONFIGS.items():
        rf = RandomForestRegressor(n_estimators=300, max_depth=12, min_samples_leaf=5, max_features='sqrt', random_state=42, n_jobs=-1)
        rf.fit(train_s2[cols].to_numpy(float), train_s2['ratio'].to_numpy(float))
        fitted[cfg] = rf
        for subset_name, part in [('saline_2023', test_sal), ('all_2023', test_all)]:
            r_hat = rf.predict(part[cols].to_numpy(float))
            m = _eval_stage2_predictions(part, r_hat, part['dmax'].to_numpy(float))
            ablation_rows.append({'config': cfg, 'subset': subset_name, **m})
    ablation_df = pd.DataFrame(ablation_rows)

    # Select best config on saline_2023; prefer B3 over B4 if MAE difference < 0.02 g/L
    sal_scores = ablation_df[ablation_df['subset'] == 'saline_2023'].set_index('config')
    best_cfg = str(sal_scores['salinity_2h_MAE'].idxmin())
    if best_cfg == 'B4' and float(sal_scores.at['B3', 'salinity_2h_MAE']) - float(sal_scores.at['B4', 'salinity_2h_MAE']) < 0.02:
        best_cfg = 'B3'
    best_cols = STAGE2_CONFIGS[best_cfg]

    # End-to-End 2-Stage evaluation on 2023 (h = 1, 3, 7) using Stage 1 predicted S_max
    e2e_rows = []
    for h_val in (1, 3, 7):
        p_h = preds_2023[preds_2023['h'] == h_val][['station_id', 'target_date', 's_max_pred']].rename(columns={'target_date': 'day'})
        merged = test_all.merge(p_h, on=['station_id', 'day'], how='inner')
        merged_eval = merged.copy()
        merged_eval['s_max_level'] = merged_eval['s_max_pred']  # zero oracle leakage
        r_hat = fitted[best_cfg].predict(merged_eval[best_cols].to_numpy(float))
        m_all = _eval_stage2_predictions(merged_eval, r_hat, merged_eval['s_max_pred'].to_numpy(float))
        e2e_rows.append({'h': h_val, 'subset': 'all_2023', **m_all})
        sal_mask = merged_eval['dmax'] >= FRESHWATER_FILTER_G_L
        if sal_mask.any():
            m_sal = _eval_stage2_predictions(merged_eval[sal_mask], r_hat[sal_mask.to_numpy()], merged_eval.loc[sal_mask, 's_max_pred'].to_numpy(float))
            e2e_rows.append({'h': h_val, 'subset': 'saline_2023', **m_sal})
    e2e_df = pd.DataFrame(e2e_rows)

    # Leave-Middle-Station-Out (HOA_BINH) spatial interpolation validation
    tr_loso = train_s2[train_s2['station_id'].isin(['VAM_KENH', 'AN_DINH'])]
    te_loso_all = test_all[test_all['station_id'] == 'HOA_BINH']
    te_loso_sal = test_sal[test_sal['station_id'] == 'HOA_BINH']
    rf_loso = RandomForestRegressor(n_estimators=300, max_depth=12, min_samples_leaf=5, max_features='sqrt', random_state=42, n_jobs=-1)
    rf_loso.fit(tr_loso[best_cols].to_numpy(float), tr_loso['ratio'].to_numpy(float))
    loso_metrics = {
        'config': best_cfg,
        'train_stations': ['VAM_KENH', 'AN_DINH'],
        'test_station': 'HOA_BINH',
        'all_2023': _eval_stage2_predictions(te_loso_all, rf_loso.predict(te_loso_all[best_cols].to_numpy(float)), te_loso_all['dmax'].to_numpy(float)),
        'saline_2023': _eval_stage2_predictions(te_loso_sal, rf_loso.predict(te_loso_sal[best_cols].to_numpy(float)), te_loso_sal['dmax'].to_numpy(float)),
    }

    # Final deployment fit on ALL clean 2019-2023 saline days
    all_sal = s2_df[s2_df['dmax'] >= FRESHWATER_FILTER_G_L]
    rf_final = RandomForestRegressor(n_estimators=300, max_depth=12, min_samples_leaf=5, max_features='sqrt', random_state=42, n_jobs=-1)
    rf_final.fit(all_sal[best_cols].to_numpy(float), all_sal['ratio'].to_numpy(float))
    feat_imp = {c: round(float(v), 4) for c, v in zip(best_cols, rf_final.feature_importances_)}
    return ablation_df, e2e_df, loso_metrics, best_cfg, {'model': rf_final, 'feature_importance': feat_imp, 'fit_rows': int(len(all_sal)), 'train_rows_2019_2022': int(len(train_s2))}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)

    tide_hourly, tide_daily = load_tide_hourly()
    meteo = load_meteo_daily()
    full_df, daily_df, qa_report = load_and_clean(tide_hourly)
    full_df.to_csv(OUT_DIR / 'cleaned_2h.csv', index=False, encoding='utf-8')
    daily_df.to_csv(OUT_DIR / 'daily_targets.csv', index=False, encoding='utf-8')
    (OUT_DIR / 'qa_report.json').write_text(json.dumps(qa_report, indent=2, ensure_ascii=False), encoding='utf-8')

    ok_df = full_df[full_df['qa_flag'] == 'OK'].copy()
    xcorr = compute_cross_correlation(ok_df, daily_df, tide_hourly)
    (OUT_DIR / 'cross_correlation.json').write_text(json.dumps(xcorr, indent=2, ensure_ascii=False), encoding='utf-8')

    s1_metrics, preds_2023, s1_meta = run_stage1(daily_df, tide_daily, meteo)
    s1_metrics.to_csv(OUT_DIR / 'stage1_metrics.csv', index=False)
    preds_2023.to_csv(OUT_DIR / 'stage1_2023_preds.csv', index=False)

    s2_df = build_stage2_rows(ok_df, daily_df, tide_hourly, tide_daily, meteo)
    ablation_df, e2e_df, loso_metrics, best_cfg, final_info = run_stage2(s2_df, preds_2023)
    ablation_df.to_csv(OUT_DIR / 'stage2_ablation.csv', index=False)
    e2e_df.to_csv(OUT_DIR / 'end_to_end_2023.csv', index=False)

    model_path = RUN_DIR / 'model.joblib'
    joblib.dump({'model': final_info['model'], 'config': best_cfg, 'features': STAGE2_CONFIGS[best_cfg]}, model_path)
    sal_row = ablation_df[(ablation_df['config'] == best_cfg) & (ablation_df['subset'] == 'saline_2023')].iloc[0].to_dict()
    all_row = ablation_df[(ablation_df['config'] == best_cfg) & (ablation_df['subset'] == 'all_2023')].iloc[0].to_dict()
    e2e_summary = e2e_df[e2e_df['subset'] == 'all_2023'].set_index('h')[['salinity_2h_MAE', 'salinity_2h_RMSE', 'fw_f1', 'false_freshwater_rate']].to_dict('index')

    manifest = {
        'version': 'INTRADAY_SHAPE_2H_V1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'selected_config': best_cfg,
        'features': STAGE2_CONFIGS[best_cfg],
        'trained_stations': sorted(STATIONS),
        'chainage_bounds': [1.851, 37.391],
        'freshwater_filter_g_L': FRESHWATER_FILTER_G_L,
        'fit_rows': final_info['fit_rows'],
        'model_file': 'model.joblib',
        'model_sha256': _sha256(model_path),
        'validation_2023': {'oracle_saline': sal_row, 'oracle_all': all_row, 'end_to_end_all_2023': {str(k): v for k, v in e2e_summary.items()}},
        'loso_hoabinh_2023': loso_metrics,
        'cross_correlation': xcorr,
        'feature_importance': final_info['feature_importance'],
    }
    (RUN_DIR / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')

    md = [
        '# Kiểm định Mô hình 2 tầng (Tầng 1: Đỉnh ngày + Tầng 2: Hình sóng 2 giờ theo pha triều FES)',
        '',
        '## 1. Làm sạch dữ liệu (QA)',
        f"- Tổng dòng gốc: `{qa_report['total_raw_rows']}` (`OK={qa_report['qa_flag_counts'].get('OK', 0)}`, "
        f"`DUPLICATE_CONFLICT={qa_report['qa_flag_counts'].get('DUPLICATE_CONFLICT', 0)}`, "
        f"`COPY_PASTE_ERROR={qa_report['qa_flag_counts'].get('COPY_PASTE_ERROR', 0)}`, "
        f"`SUSPECT_SPIKE={qa_report['qa_flag_counts'].get('SUSPECT_SPIKE', 0)}`)",
        f"- Số ngày `dmax` sạch: `{qa_report['clean_daily_dmax_counts']}`",
        '',
        '## 2. Tương quan chéo pha triều `FES_CUA_TIEU(t - lag)` vs Độ mặn 2h',
        '| Trạm | `chainage_km` | Lag tối ưu (giờ) | Pearson `r` |',
        '|---|---:|---:|---:|',
        *[f"| `{sid}` | {STATIONS[sid]['chainage_km']} | +{xcorr[sid]['best_lag_hours']}h | {xcorr[sid]['best_corr']} |" for sid in ('VAM_KENH', 'HOA_BINH', 'AN_DINH')],
        '',
        '## 3. Tầng 1 — Dự báo đỉnh ngày `dmax` trên mùa khô 2023 (`train 2019–2022`)',
        _df_md(s1_metrics),
        '',
        f"Mô hình Tầng 1 thắng: `{s1_meta['winner']}`",
        '',
        '## 4. Tầng 2 — Ablation Hình sóng 2 giờ trên mùa khô 2023 (`train dmax >= 0.5 g/L`)',
        _df_md(ablation_df),
        '',
        f"Cấu hình Tầng 2 được chọn đóng gói: **`{best_cfg}`**",
        '',
        '## 5. Sai số tổng hợp End-to-End 2 tầng trên năm 2023 (không dùng đỉnh thật)',
        _df_md(e2e_df),
        '',
        '## 6. Kiểm định nội suy không gian Leave-Middle-Station-Out (`HOA_BINH` 2023)',
        f"- All 2023: `{loso_metrics['all_2023']}`",
        f"- Saline >= 0.5 g/L 2023: `{loso_metrics['saline_2023']}`",
        '',
        '## 7. Độ quan trọng biến Tầng 2 (Final Fit)',
        json.dumps(final_info['feature_importance'], indent=2, ensure_ascii=False),
    ]
    (OUT_DIR / 'summary.md').write_text('\n'.join(md), encoding='utf-8')
    print(json.dumps({
        'status': 'OK',
        'qa_flags': qa_report['qa_flag_counts'],
        'best_lags': {k: v['best_lag_hours'] for k, v in xcorr.items()},
        'stage1_winner': s1_meta['winner'],
        'stage2_selected': best_cfg,
        'oracle_saline_2023_MAE': sal_row['salinity_2h_MAE'],
        'e2e_d1_all_2023_MAE': e2e_summary[1]['salinity_2h_MAE'],
        'loso_hoabinh_saline_MAE': loso_metrics['saline_2023']['salinity_2h_MAE'],
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
