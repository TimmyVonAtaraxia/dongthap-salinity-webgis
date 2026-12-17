"""Idempotent ETL loader populating PostgreSQL/PostGIS and dss_reference salinity warehouse tables.

Default mode is --dry-run (no database writes). Pass --apply to commit in one transaction as PGUSER.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from run_webgis import load_local_env
from backend.domain import publication
from backend.services import research_forecast, station_page, station_research as research

VN_TZ = timezone(timedelta(hours=7))
BOUNDARY_PATH = ROOT / 'data/raw/spatial/boundaries/dong_thap_boundary.geojson'
GATES_CSV_PATH = ROOT / 'data/raw/supplied/salinity_gate_compilation/03_sluice_gates_190_and_27_verified_gis.csv'
CLEANED_2H_CSV_PATH = ROOT / 'outputs/daily_research/intraday_twostage_20261212/cleaned_2h.csv'

DATA_SOURCES = (
    ('GADM_BOUNDARY_V41', 'Ranh giới Đồng Tháp (mới) GADM v4.1', 'OFFICIAL',
     'https://gadm.org/ | data/raw/spatial/boundaries/dong_thap_boundary.geojson', False),
    ('TIENGIANG_HEADWORKS_27', '27 công trình cống đầu mối Tiền Giang (verified GIS)', 'OFFICIAL',
     'data/raw/supplied/salinity_gate_compilation/03_sluice_gates_190_and_27_verified_gis.csv', False),
    ('EC_UNIFIED_20261210', 'Kho dữ liệu mặn hợp nhất & chuỗi bổ sung 2026-12-10', 'RESEARCH',
     'data/derived/station_research_canonical', False),
    ('TIENGIANG_2H_2019_2023', 'Chuỗi đo mặn 2 giờ Tiền Giang 2019–2023 (An Định, Hòa Bình, Vàm Kênh)', 'OFFICIAL',
     'outputs/daily_research/intraday_twostage_20261212/cleaned_2h.csv', False),
)

_QA_FLAG_RANK = {'VALIDATED': 3, 'SUSPECT': 2, 'INVALID': 1, 'UNVERIFIED': 0}


def _finite(val) -> float | None:
    if val in (None, ''):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _collect_sources(snap: dict, live_by_station: dict) -> dict:
    # 1. Boundary geometry (GeoJSON -> single MultiPolygon feature geometry JSON)
    bnd = json.loads(BOUNDARY_PATH.read_text(encoding='utf-8-sig'))
    bnd_geom_json = json.dumps(bnd['features'][0]['geometry'])

    # 2. 27 verified irrigation gates
    gates = []
    with GATES_CSV_PATH.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            if row.get('is_verified_27_headworks', '').lower() != 'true':
                continue
            lat, lon = _finite(row.get('lat_wgs84')), _finite(row.get('lon_wgs84'))
            if lat is None or lon is None:
                continue
            gates.append((
                row['gate_code'].strip(),
                row['gate_name'].strip(),
                (row.get('project_zone') or row.get('commune_district') or '').strip() or None,
                lon,
                lat,
            ))

    # 3. Geolocated salinity stations from canonical snapshot
    stations = []
    for sid, st in sorted(snap['stations'].items()):
        loc = st.get('location') or {}
        lat, lon = _finite(loc.get('lat')), _finite(loc.get('lon'))
        if lat is None or lon is None:
            continue
        stations.append((
            sid,
            st['name'],
            (st.get('branch') or st.get('river_system') or '').strip() or None,
            lon,
            lat,
        ))

    # 4. Cleaned 2-hourly observations (deduped by (station_code, observed_at), highest QA first)
    obs_2h_dedup: dict[tuple[str, datetime], tuple[float, str]] = {}
    if CLEANED_2H_CSV_PATH.is_file():
        with CLEANED_2H_CSV_PATH.open(encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                val = _finite(row.get('man'))
                dt_raw = (row.get('dt') or '').strip()
                sid = (row.get('station_id') or '').strip()
                if val is None or val < 0 or not dt_raw or not sid:
                    continue
                obs_dt = datetime.fromisoformat(dt_raw).replace(tzinfo=VN_TZ)
                qa_raw = (row.get('qa_flag') or '').strip()
                if qa_raw == 'OK':
                    qflag = 'VALIDATED'
                elif qa_raw in ('SUSPECT', 'SUSPECT_SPIKE'):
                    qflag = 'SUSPECT'
                else:
                    qflag = 'INVALID'
                key = (sid, obs_dt)
                prev = obs_2h_dedup.get(key)
                if prev is None or _QA_FLAG_RANK.get(qflag, 0) > _QA_FLAG_RANK.get(prev[1], 0):
                    obs_2h_dedup[key] = (round(val, 4), qflag)

    # 5. Daily/snapshot/live salinity warehouse rows (with PUBLIC vs INTERNAL RLS classification + collected_at)
    sync_now = datetime.now(timezone.utc)
    daily_obs_dedup: dict[tuple, tuple] = {}
    public_count = 0
    internal_count = 0
    for sid, rows in sorted(snap['by_unit'].items()):
        for r in rows:
            day_str = (r.get('day') or '')[:10]
            if not day_str:
                continue
            val_nat = _finite(r.get('value_native'))
            val_ec = _finite(r.get('value_ec_mS_m_in_ec_unified'))
            is_pub = publication.observation_is_public(r)
            rc = 'PUBLIC' if is_pub else 'INTERNAL'
            stat = r.get('statistic') or ''
            param = r.get('parameter') or 'salinity'
            obs_time = (r.get('observation_time_local') or '')[:16] or None
            src_ds = (r.get('source_dataset') or '')[:120]
            is_sup = bool(r.get('supplement'))
            nkey = (sid, date.fromisoformat(day_str), stat, param, obs_time, src_ds, is_sup, False)
            daily_obs_dedup[nkey] = (
                sid,
                date.fromisoformat(day_str),
                stat,
                param,
                val_nat,
                val_ec,
                (r.get('unit_native') or 'g/L')[:80],
                obs_time,
                src_ds,
                (r.get('value_note') or '') or None,
                is_sup,
                False,
                rc,
                sync_now,
            )

    for sid, rows in sorted(live_by_station.items()):
        for r in rows:
            day_str = (r.get('day') or '')[:10]
            if not day_str:
                continue
            is_pub = publication.observation_is_public(r)
            rc = 'PUBLIC' if is_pub else 'INTERNAL'
            stat = r.get('statistic') or ''
            src_ds = (r.get('source_dataset') or 'tiengiang_live_2026_27')[:120]
            raw_ret = (r.get('retrieved_at_utc') or '').strip()
            try:
                collected_dt = datetime.fromisoformat(raw_ret.replace('Z', '+00:00')) if raw_ret else sync_now
            except ValueError:
                collected_dt = sync_now
            nkey = (sid, date.fromisoformat(day_str), stat, 'salinity', None, src_ds, False, True)
            daily_obs_dedup[nkey] = (
                sid,
                date.fromisoformat(day_str),
                stat,
                'salinity',
                _finite(r.get('value_native')),
                _finite(r.get('value_ec_mS_m_in_ec_unified')),
                'g/L',
                None,
                src_ds,
                None,
                False,
                True,
                rc,
                collected_dt,
            )

    daily_obs_rows = list(daily_obs_dedup.values())
    for row in daily_obs_rows:
        if row[12] == 'PUBLIC':
            public_count += 1
        else:
            internal_count += 1

    # 6. RF daily forecasts (hindcast M1/M3 + DIRECT_DAILY_V2 historical + future D+1..D+7)
    fc_dedup: dict[tuple[str, str, str, str], tuple[int, int, float]] = {}
    for r in research_forecast.hindcast_rows():
        if r.get('model') != 'RF' or r.get('h') != '1':
            continue
        tt = r.get('target_type')
        cfg = r.get('config')
        val = _finite(r.get('pred'))
        day_str = r.get('target_date')
        sid = r.get('station_id')
        if tt not in ('h07', 'peak2') or cfg not in ('M1', 'M3') or val is None or val < 0 or not day_str or not sid:
            continue
        prio = 3 if cfg == 'M3' else 4
        tag = f'RF_{cfg}_HINDCAST'
        fc_dedup[(sid, day_str, tt, tag)] = (1, prio, round(val, 4))

    try:
        from backend.services import trained_daily
        bundle = trained_daily.bundle()
    except Exception:
        bundle = None
    if bundle:
        for (typ, fam, lead, day_str), rows in bundle['index'].items():
            if typ not in ('h07', 'peak2') or fam != 'RF' or lead != 1 or not day_str:
                continue
            for r in rows:
                sid = r.get('station_id')
                val = _finite(r.get('pred'))
                if sid and val is not None and val >= 0:
                    fc_dedup[(sid, day_str, typ, 'DIRECT_DAILY_V2_RF')] = (1, 1, round(val, 4))
        for r in bundle.get('future', {}).get('records', []):
            tt = r.get('target_type')
            if tt not in ('h07', 'peak2') or r.get('family') != 'RF':
                continue
            lead = int(r.get('h', 0) or 0)
            val = _finite(r.get('pred'))
            day_str = r.get('valid_date')
            sid = r.get('station_id')
            if sid and 1 <= lead <= 7 and val is not None and val >= 0 and day_str:
                fc_dedup[(sid, day_str, tt, f'DIRECT_DAILY_V2_RF_D+{lead}')] = (lead, 2, round(val, 4))

    forecast_rows = [
        (sid, date.fromisoformat(day_str), tt, lead, tag, prio, pred)
        for (sid, day_str, tt, tag), (lead, prio, pred) in sorted(fc_dedup.items())
    ]

    # 7. FES2022b daily tide summary
    tide_rows = []
    for pt in sorted(set(station_page.FES_POINT.values())):
        days = station_page._fes_days(pt)
        for day_str, pts in sorted(days.items()):
            vals = [v for _, v in pts if math.isfinite(v)]
            if vals:
                hi, lo = max(vals), min(vals)
                tide_rows.append((pt, date.fromisoformat(day_str), round(hi, 3), round(lo, 3), round(hi - lo, 3)))

    return {
        'boundary_geom_json': bnd_geom_json,
        'gates': gates,
        'stations': stations,
        'obs_2h': obs_2h_dedup,
        'daily_obs': daily_obs_rows,
        'daily_obs_public': public_count,
        'daily_obs_internal': internal_count,
        'forecasts': forecast_rows,
        'tides': tide_rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Commit ETL load to PostgreSQL (default is dry-run).')
    args = parser.parse_args()

    load_local_env()
    snap = research.snapshot()
    live_by_station = (
        station_page._load_live_ec(str(station_page.LIVE_EC_FILE), station_page.LIVE_EC_FILE.stat().st_mtime_ns)
        if station_page.LIVE_EC_FILE.is_file() else {}
    )
    data = _collect_sources(snap, live_by_station)

    summary = {
        'admin_boundary': 1,
        'irrigation_gate': len(data['gates']),
        'salinity_station': len(data['stations']),
        'salinity_observation_2h': len(data['obs_2h']),
        'salinity_daily_obs': len(data['daily_obs']),
        'salinity_daily_obs_public': data['daily_obs_public'],
        'salinity_daily_obs_internal': data['daily_obs_internal'],
        'salinity_daily_forecast': len(data['forecasts']),
        'tide_daily_fes': len(data['tides']),
    }
    print('SYNC_PLAN:', json.dumps(summary, ensure_ascii=False))
    if not args.apply:
        print('Dry-run only. Pass --apply to commit.')
        return

    import psycopg
    with psycopg.connect(
        host=os.getenv('PGHOST', '127.0.0.1'),
        port=os.getenv('PGPORT', '5432'),
        dbname=os.getenv('PGDATABASE', 'dongthap_gis'),
        user=os.getenv('PGUSER', 'postgres'),
        connect_timeout=5,
        application_name='webgis_salinity_sync',
        options='-c statement_timeout=60000 -c lock_timeout=5000 -c timezone=Asia/Ho_Chi_Minh',
    ) as conn:
        with conn.transaction():
            # 1. Data sources
            source_ids = {}
            for code, name, stype, ref, is_demo in DATA_SOURCES:
                conn.execute(
                    """
                    INSERT INTO public.data_source(source_code, source_name, source_type, reference, is_demo)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (source_code) DO UPDATE SET
                        source_name = EXCLUDED.source_name,
                        reference = EXCLUDED.reference
                    """,
                    (code, name, stype, ref, is_demo),
                )
            for code, sid in conn.execute("SELECT source_code, source_id FROM public.data_source WHERE NOT is_demo").fetchall():
                source_ids[code] = sid

            # 2. Admin boundary (Đồng Tháp mới)
            conn.execute(
                """
                INSERT INTO public.admin_boundary(boundary_code, boundary_name, admin_level, valid_from, source_id, is_demo, geom)
                VALUES (
                    'VN_DONGTHAP_NEW', 'Đồng Tháp (mới)', 'PROVINCE', DATE '2025-06-12', %s, false,
                    public.ST_Multi(public.ST_MakeValid(public.ST_SetSRID(public.ST_GeomFromGeoJSON(%s), 4326)))
                )
                ON CONFLICT (boundary_code, valid_from, is_demo) DO UPDATE SET
                    boundary_name = EXCLUDED.boundary_name,
                    source_id = EXCLUDED.source_id,
                    geom = EXCLUDED.geom
                """,
                (source_ids['GADM_BOUNDARY_V41'], data['boundary_geom_json']),
            )

            # 3. 27 verified irrigation gates
            gate_src_id = source_ids['TIENGIANG_HEADWORKS_27']
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO public.irrigation_gate(gate_code, gate_name, waterway_name, source_id, is_demo, is_active, geom)
                    VALUES (%s, %s, %s, %s, false, true, public.ST_SetSRID(public.ST_MakePoint(%s, %s), 4326))
                    ON CONFLICT (gate_code) DO UPDATE SET
                        gate_name = EXCLUDED.gate_name,
                        waterway_name = EXCLUDED.waterway_name,
                        source_id = EXCLUDED.source_id,
                        geom = EXCLUDED.geom
                    """,
                    [(code, name, ww, gate_src_id, lon, lat) for code, name, ww, lon, lat in data['gates']],
                )

            # 4. 125 geolocated salinity stations
            st_src_id = source_ids['EC_UNIFIED_20261210']
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO public.salinity_station(station_code, station_name, waterway_name, source_id, is_demo, is_active, geom)
                    VALUES (%s, %s, %s, %s, false, true, public.ST_SetSRID(public.ST_MakePoint(%s, %s), 4326))
                    ON CONFLICT (station_code) DO UPDATE SET
                        station_name = EXCLUDED.station_name,
                        waterway_name = EXCLUDED.waterway_name,
                        source_id = EXCLUDED.source_id,
                        geom = EXCLUDED.geom
                    """,
                    [(sid, name, ww, st_src_id, lon, lat) for sid, name, ww, lon, lat in data['stations']],
                )

            station_pk = dict(conn.execute("SELECT station_code, station_id FROM public.salinity_station WHERE NOT is_demo").fetchall())

            # 5. Cleaned 2-hourly observations (public.salinity_observation)
            obs_src_id = source_ids['TIENGIANG_2H_2019_2023']
            obs_2h_rows = [
                (station_pk[sid], obs_dt, val, qflag, obs_src_id, False)
                for (sid, obs_dt), (val, qflag) in sorted(data['obs_2h'].items())
                if sid in station_pk
            ]
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO public.salinity_observation(station_id, observed_at, salinity_ppt, quality_flag, source_id, is_demo)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (station_id, observed_at) DO UPDATE SET
                        salinity_ppt = EXCLUDED.salinity_ppt,
                        quality_flag = EXCLUDED.quality_flag,
                        source_id = EXCLUDED.source_id
                    """,
                    obs_2h_rows,
                )

            # 6. Warehouse tables in dss_reference (idempotent UPSERT for salinity_daily_obs with collected_at)
            has_upsert = conn.execute(
                """SELECT 1 FROM pg_constraint
                   WHERE conname = 'salinity_daily_obs_natural_key'
                     AND conrelid = 'dss_reference.salinity_daily_obs'::regclass"""
            ).fetchone()
            if not has_upsert:
                conn.execute((ROOT / 'sql/57_salinity_daily_obs_upsert_collected_at.sql').read_text(encoding='utf-8'))

            conn.execute(
                """CREATE TEMP TABLE _stage_salinity_daily_obs
                   (LIKE dss_reference.salinity_daily_obs INCLUDING DEFAULTS) ON COMMIT DROP;
                   ALTER TABLE _stage_salinity_daily_obs DROP COLUMN obs_id"""
            )
            with conn.cursor().copy(
                """COPY _stage_salinity_daily_obs
                (station_id, obs_date, statistic, parameter, value_native, value_ec_ms_m, unit_native,
                 observation_time_local, source_dataset, value_note, is_supplement, is_live, rights_class, collected_at)
                FROM STDIN"""
            ) as cp:
                for row in data['daily_obs']:
                    cp.write_row(row)

            conn.execute(
                """
                INSERT INTO dss_reference.salinity_daily_obs (
                    station_id, obs_date, statistic, parameter, value_native, value_ec_ms_m, unit_native,
                    observation_time_local, source_dataset, value_note, is_supplement, is_live, rights_class, collected_at
                )
                SELECT
                    station_id, obs_date, statistic, parameter, value_native, value_ec_ms_m, unit_native,
                    observation_time_local, source_dataset, value_note, is_supplement, is_live, rights_class, collected_at
                FROM _stage_salinity_daily_obs
                ON CONFLICT ON CONSTRAINT salinity_daily_obs_natural_key DO UPDATE SET
                    value_native = EXCLUDED.value_native,
                    value_ec_ms_m = EXCLUDED.value_ec_ms_m,
                    unit_native = EXCLUDED.unit_native,
                    value_note = EXCLUDED.value_note,
                    rights_class = EXCLUDED.rights_class,
                    collected_at = CASE
                        WHEN dss_reference.salinity_daily_obs.value_native IS DISTINCT FROM EXCLUDED.value_native
                          OR dss_reference.salinity_daily_obs.value_ec_ms_m IS DISTINCT FROM EXCLUDED.value_ec_ms_m
                          OR dss_reference.salinity_daily_obs.rights_class IS DISTINCT FROM EXCLUDED.rights_class
                          OR dss_reference.salinity_daily_obs.is_live
                        THEN EXCLUDED.collected_at
                        ELSE dss_reference.salinity_daily_obs.collected_at
                    END
                """
            )

            conn.execute("TRUNCATE TABLE dss_reference.salinity_daily_forecast RESTART IDENTITY")
            with conn.cursor().copy(
                """COPY dss_reference.salinity_daily_forecast
                (station_id, target_date, target_type, lead_days, model_tag, priority, pred_g_l)
                FROM STDIN"""
            ) as cp:
                for row in data['forecasts']:
                    cp.write_row(row)

            conn.execute("TRUNCATE TABLE dss_reference.tide_daily_fes")
            with conn.cursor().copy(
                """COPY dss_reference.tide_daily_fes
                (point_code, tide_date, tide_max_cm, tide_min_cm, tide_range_cm)
                FROM STDIN"""
            ) as cp:
                for row in data['tides']:
                    cp.write_row(row)

            counts = {
                'admin_boundary': conn.execute("SELECT count(*) FROM public.admin_boundary").fetchone()[0],
                'irrigation_gate': conn.execute("SELECT count(*) FROM public.irrigation_gate").fetchone()[0],
                'salinity_station': conn.execute("SELECT count(*) FROM public.salinity_station").fetchone()[0],
                'salinity_observation': conn.execute("SELECT count(*) FROM public.salinity_observation").fetchone()[0],
                'salinity_daily_obs': conn.execute("SELECT count(*) FROM dss_reference.salinity_daily_obs").fetchone()[0],
                'salinity_daily_forecast': conn.execute("SELECT count(*) FROM dss_reference.salinity_daily_forecast").fetchone()[0],
                'tide_daily_fes': conn.execute("SELECT count(*) FROM dss_reference.tide_daily_fes").fetchone()[0],
            }
    print('SYNC_COMMITTED:', json.dumps(counts, ensure_ascii=False))


if __name__ == '__main__':
    main()
