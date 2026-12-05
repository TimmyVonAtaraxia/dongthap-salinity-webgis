"""Independent source -> PostgreSQL trace: for rows now in the QA staging table, re-read the ORIGINAL staged source file by the recorded
provenance (not the candidate layer) and compare the value. Read-only.  --sample N rows per dataset (seeded)."""
import argparse
import random
import sys
from pathlib import Path

import pandas as pd
import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_acceptance as ra  # noqa: E402

ROOT = HERE.parents[2]
ap = argparse.ArgumentParser()
ap.add_argument('--user', required=True)
ap.add_argument('--host', default='127.0.0.1')
ap.add_argument('--port', default='5432')
ap.add_argument('--schema', default='qa_observation_loader_20261203')
ap.add_argument('--sample', type=int, default=40)
a = ap.parse_args()
S = a.schema
conn = ra.connect(a)
rows = conn.execute(f"""select source_id, station_id, source_file, source_row_number, value::float8, aggregation_type, observation_date::text, observation_time::text, event_discriminator, parameter_family,
                       value_ec_ms_m_in_ec_unified::float8 from {S}.observation_research_staging where superseded_at is null""").fetchall()
df = pd.DataFrame(rows, columns=['ds', 'station', 'file', 'row', 'value', 'agg', 'date', 'time', 'disc', 'family', 'ec'])
random.seed(20261203)
res = []
GFZ = (ROOT / 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/2024-004_Apel_salinity_SONDOC_1996-2016.csv').read_text(encoding='utf-8-sig').splitlines()
BDJ = pd.read_csv(ROOT / 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin', sep=';')
ECU = pd.read_csv(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv')
ECU['key'] = ECU.station + '|' + ECU.observation_date.astype(str) + '|' + ECU.aggregation + '|' + ECU.source_file + '|' + ECU.source_row.astype(str)
ecu_idx = ECU.set_index('key')
DAILY = pd.read_csv(ROOT / 'data/staging/sondoc_20261203/sondoc_daily_research.csv')
for ds, g in df.groupby('ds'):
    g = g.sample(min(a.sample, len(g)), random_state=1)
    ok = bad = 0
    ex = []
    for r in g.itertuples():
        exp = None
        if ds == 'gfz_4_4_2024_004':
            t, v = GFZ[r.row - 1].split(';')
            exp = float(v)
            same_ts = t[:10] == r.date or (r.time and t[:10] == r.time[:10])
            if not same_ts:
                exp = None
        elif ds == 'gfz_4_4_2024_004_daily_derived':
            d = DAILY[DAILY.date == r.date]
            exp = float(d.max_g_L.iloc[0]) if len(d) else None
        elif ds == 'bdj_e105314_static':
            exp = float(BDJ.iloc[r.row - 2].Sal)
        elif ds in ('mrc_raw', 'mrc_inventory_20261129', 'odm_salinity_20261129', 'nchmf_salinity_20261129', 'tiengiang_dry_bulletins_20261129', 'tiengiang_dry_notices_20261129', 'new_data_search_20261029'):
            local_date = r.date or str(pd.Timestamp(r.time).tz_convert('Asia/Ho_Chi_Minh').date())
            agg = {'fixed_time_07h': 'at_07h', 'monthly_sample': 'sample'}.get(r.agg, r.agg)  # layer statistic names -> ec_unified aggregation names
            key = f'{r.station}|{local_date}|{agg}|{r.file}|{r.row}'
            hit = ecu_idx.loc[[key]] if key in ecu_idx.index else None
            if hit is not None:
                ec = float(hit.ec_mS_m.iloc[0])
                exp = ec if r.family == 'EC_MEASURED' else round(ec * 0.0064, 4)
                if abs((r.ec or ec) - ec) > 1e-9:
                    exp = None
        if exp is not None and abs(exp - r.value) <= 1e-6:
            ok += 1
        else:
            bad += 1
            ex.append((r.station, r.date, r.row, r.value, exp))
    res.append((ds, len(g), ok, bad, ex[:3]))
for x in res:
    print(x)
print('TOTAL traced', sum(x[1] for x in res), 'matching', sum(x[2] for x in res), 'mismatching', sum(x[3] for x in res))
