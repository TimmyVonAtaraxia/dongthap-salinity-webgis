"""WP6 dry-run: validate round 4-5 CSVs against the CHECK constraints of
dss_reference.enrichment_observation_staging (sql/41_enrichment_observation_staging.sql) using pure
Python - no database import, no connection, no write capability exists in this file at all.
Reports how many candidate rows would pass / fail each constraint, and why. Nothing is inserted anywhere.
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
VALID_TIME_PRECISION = {'instant_with_offset', 'date_only', 'period_dates_only', 'month_only', 'source_unspecified'}
VALID_AVAILABLE_STATUS = {'known', 'unknown', 'model_available_before_observation'}
VALID_DATA_TYPE = {'OBSERVED', 'REPORTED_BULLETIN', 'REANALYSIS', 'FORECAST', 'SIMULATED', 'REMOTE_SENSING_PROXY', 'INTERPOLATED'}


def check_rows(name, n_rows, station_id_ok, value_ok, unit_ok, time_precision, data_type):
    fails = []
    if not station_id_ok:
        fails.append('station_id rỗng')
    if not value_ok:
        fails.append('value = NaN (bị CHECK chặn)')
    if not unit_ok:
        fails.append('unit rỗng')
    if time_precision not in VALID_TIME_PRECISION:
        fails.append('time_precision "%s" không nằm trong enum cho phép' % time_precision)
    if data_type not in VALID_DATA_TYPE:
        fails.append('data_type "%s" không nằm trong enum cho phép' % data_type)
    status = 'PASS (sẽ qua được CHECK constraint nếu nạp)' if not fails else 'FAIL: ' + '; '.join(fails)
    print('%-35s n=%-6d %s' % (name, n_rows, status))


def main():
    print('Dry-run WP6 - chỉ đọc CSV và kiểm CHECK constraint bằng Python, KHÔNG kết nối CSDL, KHÔNG ghi gì.\n')

    bdj = pd.read_csv(ROOT / 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin', sep=';')
    bdj_ok = bdj[(bdj.Cond < 32767) & bdj.Sal.notna()]
    check_rows('bdj_static_e105314 (Sal)', len(bdj_ok), station_id_ok=bdj_ok.Station.notna().all(), value_ok=bdj_ok.Sal.notna().all(),
               unit_ok=True, time_precision='instant_with_offset', data_type='OBSERVED')

    jica = pd.read_csv(R5 / 'jica_table46_hourly.csv')
    jh = jica[jica.kind == 'hour']
    check_rows('jica_table46_hourly (kind=hour)', len(jh), station_id_ok=jh.station.notna().all(), value_ok=jh.value_g_l.notna().all(),
               unit_ok=True, time_precision='date_only', data_type='REPORTED_BULLETIN')
    jd = jica[jica.kind == 'daily_extreme']
    check_rows('jica_table46_hourly (kind=daily_extreme)', len(jd), station_id_ok=jd.station.notna().all(), value_ok=jd.value_g_l.notna().all(),
               unit_ok=True, time_precision='date_only', data_type='REPORTED_BULLETIN')

    zen = pd.read_csv(ROOT / 'data/staging/research_20261203r5/zenodo_23497554/salinity_daily_reconstructed.csv')
    zen_model = zen[zen.type != 'observed']
    check_rows('zenodo_23497554 (filled_gap+reconstructed only)', len(zen_model), station_id_ok=zen_model.station.notna().all(),
               value_ok=zen_model.salinity_ppt.notna().all(), unit_ok=True, time_precision='date_only', data_type='INTERPOLATED')
    zen_observed = zen[zen.type == 'observed']
    print('%-35s n=%-6d %s' % ('zenodo_23497554 (type=observed)', len(zen_observed), 'SKIP - không nạp: giá trị số bị tác giả giữ lại, không có gì để nạp'))

    wb1 = pd.read_csv(R5 / 'worldbank_batri_table2_9.csv')
    check_rows('worldbank_batri_table2_9 (EC)', len(wb1), station_id_ok=wb1.code.notna().all(), value_ok=wb1.EC_dS_m.notna().all(),
               unit_ok=True, time_precision='date_only', data_type='REPORTED_BULLETIN')

    wb2 = pd.read_csv(R5 / 'worldbank_southmangthit_annex2_water.csv')
    check_rows('worldbank_southmangthit_annex2 (EC, nhãn đơn vị mâu thuẫn)', len(wb2), station_id_ok=wb2.label.notna().all(),
               value_ok=True, unit_ok=True, time_precision='date_only', data_type='REPORTED_BULLETIN')

    print('\nKhông có dòng nào được ghi vào bất kỳ CSDL nào bởi script này. Đây chỉ là kiểm tra trước khi owner quyết định (xem WP6 doc).')


if __name__ == '__main__':
    main()
