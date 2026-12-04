"""Station reconciliation, coverage audit (BEFORE/AFTER by branch and observation type), figures and the offline SOURCE_ACQUISITION_REPORT.html.

Reads only staged files and ec_unified (read only). A bulletin value is a CANDIDATE anchor: it becomes a valid anchor only after coordinates, identity and
river link are verified, which none of the bulletin stations has yet. Nothing is interpolated in time; branches are never summed into one route.
Usage: python -X utf8 scripts/data_acquisition/build_acquisition_report.py   (matplotlib needed)"""
import csv
import html
import statistics
import unicodedata
import re
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
ST = ROOT / 'data/staging'
OUT = ROOT / 'outputs/data_acquisition_20261203'
OUT.mkdir(parents=True, exist_ok=True)
BRANCHES = ['Cửa Đại', 'Ba Lai', 'Hàm Luông', 'Sông Tiền', 'Cổ Chiên', 'Long Toàn', 'Sông Hậu']
# existing 10-day period-max series (NCHMF) whose station can be placed on one of these branches by name
OLD_ON_BRANCH = {'SONG_DOC': 'Hàm Luông', 'BEN_TRAI': 'Cổ Chiên', 'TRA_KHA': 'Sông Hậu', 'DAI_NGAI': 'Sông Hậu'}


def read(path):
    return list(csv.DictReader(Path(path).open(encoding='utf-8-sig')))


def write(name, rows):
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def key(name):
    s = unicodedata.normalize('NFD', name.lower())
    s = ''.join(c for c in s if not unicodedata.combining(c)).replace('đ', 'd')
    return re.sub(r'[^a-z0-9]', '', re.sub(r'^(cau|vam) (?=ba lai)', '', s))


def main():
    xman = read(ST / 'vinhlong_20261203/xman_period_max.csv')
    bentre = read(ST / 'bentre_archive_20261203/bentre_period_max.csv')
    nmt = read(ST / 'siwrp_20261203/nmt_observations.csv')
    unified = read(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv')
    # Ben Tre river headers are not always readable: take the river of a station from the Vinh Long lists (same station names, consistent there)
    river_of = {key(r['station_name']): r['river'] for r in xman}
    alias = {'phukhanli': 'Phú Khánh', 'caubalai1': 'Ba Lai 1'}
    for r in bentre:
        r['station_name'] = alias.get(key(r['station_name']), r['station_name'])
        r['river'] = river_of.get(key(r['station_name']), 'CHƯA GÁN (' + r['river'] + ')')

    obs = []
    for r in xman:
        if r['salinity_max_permil']:
            obs.append({'source': 'Vĩnh Long XMAN', 'period_start': r['period_start'], 'period_end': r['period_end'], 'river': r['river'], 'station': r['station_name'], 'km': r['distance_km_doc'], 'value': r['salinity_max_permil'], 'days': r['days_text']})
    for r in bentre:
        if r['salinity_max_permil']:
            obs.append({'source': 'Bến Tre (lưu trữ)', 'period_start': r['period_start'], 'period_end': r['period_end'], 'river': r['river'], 'station': r['station_name'], 'km': r['distance_km_doc'], 'value': r['salinity_max_permil'], 'days': r['days_text']})
    # one value per (station, period): a republished table is not a new observation
    uniq = {}
    for o in obs:
        uniq.setdefault((key(o['station']), o['river'], o['period_end']), o)
    obs = list(uniq.values())
    write('period_max_observations.csv', sorted(obs, key=lambda o: (o['period_end'], o['river'], float(o['km'] or 999))))

    # ---- station reconciliation
    inv = defaultdict(lambda: {'names': set(), 'km': set(), 'where': set(), 'sources': set(), 'periods': set()})
    for r in xman:
        s = inv[(key(r['station_name']), r['river'])]
        s['names'].add(r['station_name']); s['km'].add(float(r['distance_km_doc'])); s['sources'].add('VILO'); s['periods'].add(r['period_end'])
    for r in bentre:
        s = inv[(key(r['station_name']), r['river'])]
        s['names'].add(r['station_name']); s['sources'].add('BTRE'); s['periods'].add(r['period_end'])
        if r['distance_km_doc']:
            s['km'].add(float(r['distance_km_doc']))
        if r['location_text']:
            s['where'].add(r['location_text'])
    stations = []
    for (k, river), s in sorted(inv.items(), key=lambda kv: (kv[0][1], min(kv[1]['km'] or {999}))):
        km = sorted(s['km'])
        stations.append({'station': sorted(s['names'], key=len)[0], 'river': river, 'km_values_in_documents': ' / '.join('%g' % x for x in km), 'location_text': ' | '.join(sorted(s['where'])), 'sources': '+'.join(sorted(s['sources'])),
                         'periods_listed': len(s['periods']), 'coordinate_status': 'UNRESOLVED', 'identity_status': 'CONFLICT' if km and km[-1] - km[0] > 1.5 else 'PROVISIONAL', 'strict_anchor': 'false'})
    for r in read(ST / 'nammangthit_20261203/stations.csv'):
        stations.append({'station': r['station_code'] + ' ' + r['name'], 'river': 'Măng Thít' if r['position_kind'] == 'river_mang_thit' else 'nội đồng', 'km_values_in_documents': '', 'location_text': r['commune'], 'sources': 'NMT',
                         'periods_listed': len({o['observation_date'] for o in nmt}), 'coordinate_status': 'APPROXIMATE', 'identity_status': 'PROVISIONAL', 'strict_anchor': 'false'})
    write('station_inventory.csv', stations)

    # ---- coverage per branch and period (candidate anchors)
    per = defaultdict(list)
    for o in obs:
        per[(o['river'], o['period_end'], o['source'])].append(o)
    cover = []
    for (river, end, source), items in sorted(per.items()):
        km = sorted(float(o['km']) for o in items if o['km'])
        gaps = [b - a for a, b in zip(km, km[1:])]
        cover.append({'river': river, 'period_end': end, 'source': source, 'type': 'PERIOD_MAX', 'candidate_anchors': len(items), 'valid_anchors_verified_coords': 0, 'first_km': km[0] if km else '', 'last_km': km[-1] if km else '',
                      'max_gap_km': max(gaps) if gaps else '', 'median_gap_km': statistics.median(gaps) if gaps else '', 'span_km_if_verified': round(km[-1] - km[0], 1) if len(km) > 1 else 0})
    write('coverage_by_branch_period.csv', cover)

    before = defaultdict(set)
    for r in unified:
        if r['aggregation'] == 'period_max' and r['station'] in OLD_ON_BRANCH:
            before[(OLD_ON_BRANCH[r['station']], r['observation_date'])].add(r['station'])
    summary = []
    for river in BRANCHES:
        b = [len(v) for (rv, _), v in before.items() if rv == river]
        a = b + [c['candidate_anchors'] for c in cover if c['river'] == river]
        row = {'river': river}
        for label, data in (('before', b), ('after', a)):
            row[label + '_periods'] = len(data)
            row[label + '_max_anchors'] = max(data, default=0)
            for n in (3, 5, 8):
                row['%s_periods_ge_%d' % (label, n)] = sum(1 for x in data if x >= n)
        summary.append(row)
    write('before_after_by_branch.csv', summary)
    months = defaultdict(set)
    for o in obs:
        months[(o['river'], o['period_end'][:7])].add(key(o['station']))
    write('coverage_by_month.csv', [{'river': r, 'month': m, 'distinct_candidate_stations': len(v)} for (r, m), v in sorted(months.items())])

    # ---- figures
    plt.rcParams.update({'font.size': 10})
    ends = sorted({o['period_end'] for o in obs})
    grid = [[len(per.get((rv, e, 'Vĩnh Long XMAN'), [])) + len(per.get((rv, e, 'Bến Tre (lưu trữ)'), [])) for e in ends] for rv in BRANCHES]
    fig, ax = plt.subplots(figsize=(11, 4.4))
    im = ax.imshow(grid, cmap='YlGnBu', aspect='auto')
    ax.set_xticks(range(len(ends))); ax.set_xticklabels(ends, rotation=30, ha='right'); ax.set_yticks(range(len(BRANCHES))); ax.set_yticklabels(BRANCHES)
    for i, row in enumerate(grid):
        for j, v in enumerate(row):
            ax.text(j, i, v or '–', ha='center', va='center', color='w' if v >= 8 else 'k', fontsize=9)
    ax.set_title('Số neo ỨNG VIÊN (cực đại kỳ) theo nhánh và ngày kết thúc kỳ; chưa trạm nào xác minh tọa độ'); fig.colorbar(im, ax=ax); fig.tight_layout()
    fig.savefig(OUT / 'fig_heatmap_branch_period.png', dpi=180); plt.close(fig)
    fig, ax = plt.subplots(figsize=(10, 4.2))
    x = range(len(BRANCHES))
    ax.bar([i - .2 for i in x], [r['before_periods_ge_3'] for r in summary], width=.4, label='Trước: kỳ có ≥ 3 trạm', color='#9aa5ad', hatch='//')
    ax.bar([i + .2 for i in x], [r['after_periods_ge_3'] for r in summary], width=.4, label='Sau: kỳ có ≥ 3 neo ứng viên', color='#0072b2')
    ax.set_xticks(list(x)); ax.set_xticklabels(BRANCHES); ax.set_ylabel('Số kỳ'); ax.set_title('Trước / sau theo nhánh (kiểu cực đại kỳ)'); ax.legend(); fig.tight_layout()
    fig.savefig(OUT / 'fig_before_after_branch.png', dpi=180); plt.close(fig)
    fig, ax = plt.subplots(figsize=(11, 3.6))
    nd = Counter(o['observation_date'] for o in nmt)
    from datetime import date
    for code, mark, col in (('NMT_MT12', 'o', '#0072b2'), ('NMT_MT13', 's', '#d55e00'), ('NMT_MT11', '^', '#7a7a7a')):
        s = sorted((o['observation_date'], float(o['salinity_g_L'])) for o in nmt if o['station_code'] == code)
        ax.scatter([date.fromisoformat(d) for d, _ in s], [v for _, v in s], marker=mark, c=col, label=code[4:] + (' (kênh nội đồng)' if code.endswith('11') else ' (sông Măng Thít)'))
    ax.set_ylabel('Độ mặn đo (g/L)'); ax.set_title('Nam Măng Thít: %d đợt đo 2024–2026 (điểm rời, không nối)' % len(nd)); ax.legend(); ax.grid(alpha=.3); fig.tight_layout()
    fig.savefig(OUT / 'fig_nmt_series.png', dpi=180); plt.close(fig)

    # ---- inventory of URLs and the HTML report
    siwrp_log = read(ST / 'siwrp_20261203/download_log_nam_mang_thit.csv')
    vl_log = read(ST / 'vinhlong_20261203/download_log_ALL.csv')
    direct = read(ST / 'direct_20261203/download_log_ALL.csv')
    discovered = len(read(ST / 'siwrp_20261203/url_inventory.csv'))
    urls = [{'source': src, 'document_url': r['document_url'], 'title': r['title'], 'status': r['status'], 'sha256': r['sha256'], 'file': r['file']} for src, log in (('SIWRP', siwrp_log), ('Vĩnh Long', vl_log), ('URL chủ dự án', direct)) for r in log]
    urls += [{'source': 'Bến Tre (Internet Archive)', 'document_url': r['archive_url'], 'title': 'gốc: ' + r['source_url'], 'status': 'ok', 'sha256': r['sha256'], 'file': r['file']} for r in {x['file']: x for x in bentre}.values()]
    write('url_inventory.csv', urls)

    def table(rows, cols=None, limit=None):
        cols = cols or list(rows[0])
        body = ''.join('<tr>' + ''.join('<td>%s</td>' % html.escape(str(r.get(c, ''))) for c in cols) + '</tr>' for r in rows[:limit])
        return '<div class="scroll"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (''.join('<th>%s</th>' % html.escape(c) for c in cols), body)

    sources = [
        ('SIWRP – bản tin Nam Măng Thít', 'ĐÃ TẢI', '%d tài liệu phát hiện, %d bản Nam Măng Thít tải được; 25 đợt đo 2024–2026, 325 giá trị (13 điểm; 2 trên sông)' % (discovered, sum(1 for r in siwrp_log if r['status'] == 'ok')), 'Công khai, điều khoản tái sử dụng chưa rõ', '2016–2023: mẫu cũ chỉ có biểu đồ hoặc dự báo, không số hóa ước lượng. Bản 2020 nêu khoảng giá trị bằng lời.'),
        ('Vĩnh Long – danh mục Phòng chống thiên tai', 'ĐÃ TẢI', '408 bài duyệt qua phân trang, 63 bài về mặn, 24 đính kèm; 7 kỳ thực đo XMAN (12/02–28/05/2026), 294 dòng', 'Công khai, điều khoản tái phân phối chưa rõ', 'XMAN-14 chỉ có công văn; các số kỳ khác chưa thấy trong danh mục này. Bản 23/11/2026 không có bảng trạm.'),
        ('Bến Tre – Internet Archive', 'ĐÃ TẢI MỘT PHẦN', '3 bản (2017 hai kỳ, 2024 một kỳ)', 'Bản lưu công khai; quyền của cơ quan phát hành chưa rõ', 'bentre.gov.vn không kết nối được (TCP timeout). CDX nhiều lần trả 503/504.'),
        ('Trà Vinh – datafiles/travinh.gov.vn', 'BỊ CHẶN KẾT NỐI', '0', '—', 'TCP timeout cổng 443 (DNS phân giải được); Internet Archive không có bản lưu khớp. Parser đoạn văn cho báo cáo tuần chưa viết.'),
        ('QĐ 1508 Trà Vinh (danh mục trạm)', 'ĐÃ ĐỌC', 'Phụ lục 4: 36 trạm đo mặn (dựng ảnh bằng PyMuPDF, chép bằng mắt)', 'Văn bản hành chính công khai', 'Không có tọa độ, không có mã trạm.'),
        ('thuyloi_dbscl.girs.vn', 'BỊ CHẶN', '0', '—', 'Chứng chỉ TLS không khớp tên miền; không tắt kiểm tra TLS.'),
        ('SIWRR siwrr.org.vn', 'ĐÃ KHẢO SÁT', 'Mục "Dự báo mặn ĐBSCL" có 15 bản tin', 'Công khai', 'Chủ yếu là dự báo; chưa trích bảng thực đo.'),
        ('Ứng dụng Thủy Lợi ĐBSCL V2 (Android)', 'CHỜ CHỦ DỰ ÁN CHẠY SCRIPT', 'Đã viết scripts/data_acquisition/android_setup.ps1; chưa cài, chưa mở ứng dụng', 'Chưa đọc điều khoản', 'Bước chấp nhận điều khoản SDK và đăng nhập Google phải do chủ dự án làm. RAM trống lúc kiểm chỉ khoảng 2 GB.'),
        ('thuyloi.opengis.vn (Bến Tre)', 'ĐÃ KHẢO SÁT', 'Trang giới thiệu; link app org.dothanhlong.thuyloibentre', 'Chưa đọc điều khoản', 'App mô tả là cán bộ cập nhật số liệu hiện trường; xem dữ liệu có thể cần tài khoản. Chưa cài.'),
        ('CTU Knowledge Hub', 'ĐÃ KHẢO SÁT METADATA', 'WMS 1.3.0, lớp diemquantrac_giz_ngay queryable', 'All Rights Reserved', 'Phạm vi trạm khoảng 9,12–9,88°N, 104,85–106,04°E: không phủ các nhánh cần. Không lấy thuộc tính.'),
        ('MD-WADS', 'KHÔNG NHẬP', 'Đọc điều khoản (đợt trước)', 'Không cấp quyền tổng hợp lại', 'Hai tên miền tỉnh Đồng Tháp, Vĩnh Long không phân giải DNS.'),
        ('travinh.ilotusland.asia / tv.envisoft.gov.vn', 'BỊ CHẶN', '0', '—', 'Không phân giải DNS / HTTP 503.'),
        ('MRC (CKAN, API, data-services, portal)', 'BỊ CHẶN KẾT NỐI', 'Chỉ trang portal mở được: lấy mẫu giữa dòng 2 tháng/lần, tối đa 12 lần/năm', 'Có Data License & Terms, Data Fees, đăng ký tài khoản', 'ckan, api.tsmon2, data-services: TCP timeout. Chưa lấy được danh mục trạm hay mẫu mới.'),
        ('Zenodo 20003854', 'ĐỌC METADATA', 'Raster mô hình tháng 30 m 2015–2025; bài báo 10.1016/j.rsase.2026.102297', 'CC-BY-4.0', 'Là mô hình, không phải neo đo.'),
        ('GFZ Sơn Đốc', 'ĐÃ LẬP HỒ SƠ', '18.300 dòng, 1.525 ngày đủ mẫu cực đại, 116 tháng, 1996–2016', 'CC BY 4.0', 'Múi giờ không khai báo (giả định UTC+7); kết thúc 06/2016.'),
    ]
    src_rows = [dict(zip(['Nguồn', 'Trạng thái', 'Kết quả', 'Quyền sử dụng', 'Blocker / ghi chú'], s)) for s in sources]
    conflicts = [s for s in stations if s['identity_status'] == 'CONFLICT']
    page = '''<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>SOURCE ACQUISITION REPORT (nội bộ)</title>
<style>body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f4f6f7;color:#14262c}main{max-width:1250px;margin:auto;padding:24px}section{background:#fff;border:1px solid #d5dde0;border-radius:10px;padding:18px;margin:0 0 20px}
table{border-collapse:collapse;width:100%%;font-size:13px}th,td{border:1px solid #d5dde0;padding:5px 8px;text-align:left;vertical-align:top}th{background:#eef2f3;position:sticky;top:0}.scroll{overflow:auto;max-height:460px}img{max-width:100%%;border:1px solid #d5dde0;border-radius:6px}.warn{border-left:4px solid #92400e;padding:8px 12px;background:#fff7ed}</style></head><body><main>
<h1>Thu thập dữ liệu độ mặn đa trạm — 03/12/2026</h1><p class="warn">Nội bộ, không công bố. Mọi giá trị từ bản tin là <b>neo ứng viên</b>: chưa trạm nào xác minh tọa độ (0 neo STRICT mới), nên miền hỗ trợ nội suy trên WebGIS <b>chưa tăng</b>. Cực đại kỳ không phải số đo từng ngày. Chưa đưa vào ec_unified.</p>
<section><h2>Nguồn, tiến độ, quyền, blocker</h2>%s</section>
<section><h2>Trước / sau theo nhánh (cực đại kỳ)</h2>%s<p><img src="fig_before_after_branch.png" alt="Trước và sau theo nhánh"></p><p><img src="fig_heatmap_branch_period.png" alt="Heatmap neo theo nhánh và kỳ"></p></section>
<section><h2>Độ phủ theo nhánh và kỳ</h2><p>"span_km_if_verified" là chiều dài giữa neo đầu và cuối theo khoảng cách ghi trong bản tin, chỉ có ý nghĩa sau khi xác minh vị trí.</p>%s</section>
<section><h2>Nam Măng Thít</h2><p><img src="fig_nmt_series.png" alt="Chuỗi đo Nam Măng Thít"></p></section>
<section><h2>Danh mục trạm (%d)</h2><p>%d trạm có khoảng cách từ cửa sông lệch hơn 1,5 km giữa các tài liệu (CONFLICT). Chưa có bản đồ trước/sau vì bản tin không có tọa độ.</p>%s</section>
<section><h2>Giá trị trích được (%d)</h2>%s</section>
<section><h2>URL và tệp đã tải (%d)</h2>%s</section>
<section><h2>Cần chủ dự án (gom một lần)</h2><ol><li>Duyệt cài Android Studio Emulator chính thức (khoảng 8–10 GB, ổ C còn 64 GB) và tự đăng nhập Google Play trong máy ảo. Không cài khi chưa duyệt.</li><li>Duyệt cài poppler (hoặc tự mở) để đọc QĐ 1508 bản quét.</li><li>Nếu có tài khoản được cấp cho thuyloi.opengis.vn hay ứng dụng, cho biết đơn vị cấp; không dùng tài khoản của người khác.</li><li>Mở thử datafiles.travinh.gov.vn và bentre.gov.vn từ mạng khác; máy này không kết nối được.</li><li>Quyết định về quyền tái sử dụng trước khi tích hợp bất kỳ số liệu nào.</li></ol></section>
</main></body></html>''' % (table(src_rows), table(summary), table(cover), len(stations), len(conflicts), table(stations), len(obs), table(sorted(obs, key=lambda o: o['period_end'], reverse=True)), len(urls), table(urls))
    (OUT / 'SOURCE_ACQUISITION_REPORT.html').write_text(page, encoding='utf-8')
    print('observations', len(obs), 'stations', len(stations), 'conflicts', len(conflicts), 'urls', len(urls))
    for r in summary:
        print(r)
    print('conflict names', [(s['station'], s['km_values_in_documents']) for s in conflicts][:10])


if __name__ == '__main__':
    main()
