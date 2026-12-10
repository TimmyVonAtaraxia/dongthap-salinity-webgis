"""Side-by-side salinity sources at one station: every (source, statistic) is its own series, never merged.

Values are g/L. EC samples (MRC, mS/m) are shown as g/L with the project factor 0.0064 and labelled as converted.
Error between two series is computed only when both have the same statistic and the same measuring time or window;
other pairs are listed for side-by-side reading with a short note.
"""
import csv
import io
import math
from collections import defaultdict

from backend.domain import publication
from backend.services import station_research as research
from backend.services.workspace import WorkspaceError

G_L_PER_MS_M = 0.0064
MAX_DAYS = 3700

# short labels for chart legends and tables; the measuring meaning stays in MEANING
SHORT = {
    'fixed_time_07h': '07h', 'tidal_peak_am': 'Đỉnh sáng', 'tidal_peak_pm': 'Đỉnh chiều', 'max_to_morning': 'Cực đại đến sáng',
    'app_daily_max': 'Cực đại ngày (app)', 'period_max': 'Cực đại kỳ', 'campaign_sample': 'Mẫu (chỉ biết ngày)',
    'app_instant': 'Số đọc tức thời', 'monthly_sample': 'Mẫu MRC', 'instantaneous_2hourly': 'Số đo 2 giờ/lần',
}
MEANING = {
    'fixed_time_07h': 'Một số đo lúc 07h.',
    'tidal_peak_am': 'Đỉnh triều buổi sáng theo bản tin.',
    'tidal_peak_pm': 'Đỉnh triều buổi chiều theo bản tin.',
    'max_to_morning': 'Cực đại bản tin ghi cho khoảng từ hôm trước đến sáng; khác ngày lịch.',
    'app_daily_max': 'Cực đại cả ngày đọc từ app ĐBSCL V2 (cảm biến liên tục); giờ đỉnh không ghi.',
    'period_max': 'Cực đại trong kỳ nhiều ngày; ngày hiển thị là cuối kỳ, khoảng đo ghi riêng.',
    'campaign_sample': 'Một mẫu đợt khảo sát, chỉ biết ngày lấy mẫu.',
    'app_instant': 'Một số đọc tức thời của app MEKONG, giữ giờ đo thực tế.',
    'monthly_sample': 'Mẫu MRC theo ngày lấy mẫu; thông số gốc là EC (mS/m), quy đổi sang g/L.',
    'instantaneous_2hourly': 'Số đo tức thời mỗi 2 giờ.',
}
SOURCE_LABELS = {
    'app_dbscl_v2_hist_20261208': 'App ĐBSCL V2', 'app_dbscl_v2_batch2_20261208': 'App ĐBSCL V2 (đọc lại)',
    'mekong_rynan_20261208': 'App MEKONG', 'mekong_rynan_batch2_20261208': 'App MEKONG (đợt 2)',
    'tiengiang_dry_bulletins_20261129': 'Bản tin Tiền Giang', 'tiengiang_dry_notices_20261129': 'Thông báo mặn Tiền Giang',
    'tiengiang_gap_notices_20261210': 'Thông báo mặn Tiền Giang (bổ sung)', 'tiengiang_gap_bulletins_20261210': 'Bản tin Tiền Giang (bổ sung)',
    'new_data_search_20261029': 'Bản tin (tìm bổ sung)', 'odm_salinity_20261129': 'ODM', 'nchmf_salinity_20261129': 'NCHMF',
    'mrc_raw': 'MRC', 'siwrp_nmt_2024_2026': 'SIWRP Nam Măng Thít', 'nammangthit_w03': 'Nam Măng Thít (W03)',
}
CSV_DAY = ['station_id', 'station_name', 'series', 'source_dataset', 'source_label', 'statistic', 'statistic_label', 'parameter',
           'date', 'time_local', 'period_start', 'period_end', 'time_precision', 'value_g_l', 'value_native', 'unit_native',
           'conversion', 'quality_flag', 'value_note', 'evidence_ref']
CSV_MONTH = ['station_id', 'station_name', 'series', 'source_dataset', 'source_label', 'statistic', 'statistic_label', 'month',
             'max_g_l', 'max_day', 'n_days', 'n_samples']


def _num(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def source_label(dataset):
    if dataset in SOURCE_LABELS:
        return SOURCE_LABELS[dataset]
    return dataset.split('_20')[0].replace('_', ' ')


def _value(row):
    """(g/L, conversion note) or (None, None). Salinity keeps its g/L; EC is converted and says so."""
    if row.get('parameter') == 'salinity':
        return _num(row.get('value_native')), ''
    if row.get('parameter') == 'EC':
        ec = _num(row.get('value_native'))
        return (ec * G_L_PER_MS_M, 'EC thực đo (mS/m) × 0,0064 → g/L') if ec is not None else (None, None)
    return None, None


def _precision(row):
    if row.get('time_precision'):
        return row['time_precision'].split(' (')[0]
    if row['statistic'] == 'period_max':
        return 'PERIOD'
    return 'TIME' if row.get('observation_time_local') else 'DAY'


def _points(station_id, internal, date_from, date_to):
    data = research.snapshot()
    if station_id not in data['stations']:
        raise WorkspaceError(404, 'Không có trạm này trong danh mục.')
    series, withheld = defaultdict(list), defaultdict(int)
    for row in data['by_unit'].get(station_id, []):
        if not (date_from <= row['day'] <= date_to):
            continue
        value, conversion = _value(row)
        if value is None:
            continue
        key = f"{row['source_dataset']}|{row['statistic']}"
        if not (internal or publication.observation_is_public(row)):
            withheld[key] += 1
            continue
        series[key].append(dict(
            date=row['day'], time_local=row.get('observation_time_local') or '', period_start=row.get('period_start') or '',
            period_end=row.get('period_end') or '', time_precision=_precision(row), value_g_l=round(value, 4),
            value_native=_num(row.get('value_native')), unit_native=row.get('unit_native') or '', conversion=conversion,
            quality_flag=row.get('quality_flag') or '', value_note=row.get('value_note') or '', evidence_ref=row.get('evidence_ref') or '',
            parameter=row.get('parameter')))
    for points in series.values():
        points.sort(key=lambda p: (p['date'], p['time_local']))
    return data['stations'][station_id], series, withheld


def _describe(key, points):
    dataset, statistic = key.split('|', 1)
    return dict(id=key, source_dataset=dataset, source_label=source_label(dataset), statistic=statistic,
                statistic_label=SHORT.get(statistic, statistic), meaning=MEANING.get(statistic, ''),
                label=f'{source_label(dataset)} · {SHORT.get(statistic, statistic)}', n=len(points),
                days=len({p['date'] for p in points}), first=points[0]['date'] if points else None,
                last=points[-1]['date'] if points else None)


def _month(points):
    months = defaultdict(list)
    for p in points:
        months[p['date'][:7]].append(p)
    out = []
    for month, items in sorted(months.items()):
        top = max(items, key=lambda p: p['value_g_l'])
        out.append(dict(month=month, max_g_l=top['value_g_l'], max_day=top['date'], n_days=len({p['date'] for p in items}),
                        n_samples=len(items)))
    return out


def _match_key(p):
    # same statistic must also share the measuring time (or window); day-only values match on the day
    return (p['date'], p['time_local'], p['period_start'], p['period_end'])


def _pairs(series):
    keys = sorted(series)
    out = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            stat_a, stat_b = a.split('|', 1)[1], b.split('|', 1)[1]
            if stat_a != stat_b:
                out.append(dict(a=a, b=b, comparable=False, n=0,
                                note='Khác loại số đo; chỉ xem cạnh nhau, không tính sai số.'))
                continue
            left = {_match_key(p): p['value_g_l'] for p in series[a]}
            matched = [(left[k], p['value_g_l']) for p in series[b] if (k := _match_key(p)) in left]
            if not matched:
                out.append(dict(a=a, b=b, comparable=True, n=0, note='Cùng loại số đo nhưng không có mốc thời gian trùng.'))
                continue
            diff = [y - x for x, y in matched]
            out.append(dict(a=a, b=b, comparable=True, n=len(matched), MAE=round(sum(abs(d) for d in diff) / len(diff), 4),
                            bias_b_minus_a=round(sum(diff) / len(diff), 4), exact=sum(abs(d) < 1e-9 for d in diff),
                            note='Cùng trạm, cùng loại số đo và cùng mốc/khoảng đo.'))
    return out


def compare(station_id, internal, date_from, date_to, resolution='day', series_ids=None):
    if date_from > date_to:
        raise WorkspaceError(422, 'Khoảng ngày chưa hợp lệ.')
    station, series, withheld = _points(station_id, internal, date_from, date_to)
    chosen = set(series_ids) if series_ids else set(series)
    available = [_describe(k, series[k]) for k in sorted(series)]
    picked = {k: v for k, v in series.items() if k in chosen}
    items = []
    for key in sorted(picked):
        item = _describe(key, picked[key])
        item['points'] = _month(picked[key]) if resolution == 'month' else picked[key]
        items.append(item)
    return dict(station_id=station_id, station_name=station['name'], date_from=date_from, date_to=date_to, resolution=resolution,
                unit='g/L', month_label='Lớn nhất ghi nhận trong tháng' if resolution == 'month' else None,
                available=available, series=items, pairs=_pairs(picked),
                withheld=[dict(id=k, rows=n) for k, n in sorted(withheld.items())],
                withheld_reason='Nguồn chưa có quyền công bố; chỉ nhân viên đăng nhập xem được.' if withheld else None,
                note='Mỗi nguồn và loại số đo là một chuỗi riêng; không gộp. EC thực đo được quy đổi g/L theo 0,0064 và ghi rõ.')


def compare_csv(result):
    out = io.StringIO()
    out.write(f"# Trạm {result['station_id']} · {result['date_from']} đến {result['date_to']} · {result['resolution']} · đơn vị g/L\n")
    if result['month_label']:
        out.write(f"# {result['month_label']}: giá trị lớn nhất của từng chuỗi trong tháng, kèm số ngày và số mẫu.\n")
    if result['withheld']:
        out.write('# Chuỗi bị giữ lại: ' + '; '.join(f"{w['id']} ({w['rows']} dòng)" for w in result['withheld']) + '\n')
    monthly = result['resolution'] == 'month'
    fields = CSV_MONTH if monthly else CSV_DAY
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator='\n', extrasaction='ignore')
    writer.writeheader()
    for s in result['series']:
        base = dict(station_id=result['station_id'], station_name=result['station_name'], series=s['id'], source_dataset=s['source_dataset'],
                    source_label=s['source_label'], statistic=s['statistic'], statistic_label=s['statistic_label'])
        for p in s['points']:
            writer.writerow({**base, **p})
    return out.getvalue()
