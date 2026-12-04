"""Append the round-3 sections to SOURCE_ACQUISITION_REPORT.html. Run after build_acquisition_report.py, reconcile_stations.py and the round-3 extractors."""
import csv
import html
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ST = ROOT / 'data/staging'
PAGE = ROOT / 'outputs/data_acquisition_20261203/SOURCE_ACQUISITION_REPORT.html'


def read(p):
    return list(csv.DictReader(Path(p).open(encoding='utf-8-sig')))


def table(rows):
    cols = list(rows[0])
    return '<div class="scroll"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (''.join('<th>%s</th>' % html.escape(c) for c in cols),
        ''.join('<tr>%s</tr>' % ''.join('<td>%s</td>' % html.escape(str(r[c])) for c in cols) for r in rows))


def main():
    son = json.loads((ST / 'sondoc_20261203/sondoc_profile.json').read_text(encoding='utf-8'))
    cls = Counter(r['class'] for r in read(ST / 'siwrp_20261203/classification_222.csv'))
    rec = ST / 'reconcile_20261203'
    rights = [
        {'nguồn': 'GFZ Sơn Đốc, Zenodo 20003854 (CC BY 4.0)', 'nghiên cứu nội bộ': 'được', 'dữ liệu dẫn xuất': 'được, ghi công', 'báo cáo học thuật': 'được, ghi công', 'hiển thị WebGIS': 'giấy phép cho phép; chờ chủ dự án duyệt', 'tái phân phối': 'được, ghi công'},
        {'nguồn': 'Bản tin SIWRP, Vĩnh Long, Bến Tre, QĐ 1508', 'nghiên cứu nội bộ': 'công khai để đọc; chưa có văn bản cấp quyền', 'dữ liệu dẫn xuất': 'chưa rõ', 'báo cáo học thuật': 'trích dẫn nguồn; quyền công bố bảng chưa rõ', 'hiển thị WebGIS': 'chưa duyệt', 'tái phân phối': 'chưa rõ'},
        {'nguồn': 'CTU Knowledge Hub, MD-WADS, MRC', 'nghiên cứu nội bộ': 'chỉ tham khảo', 'dữ liệu dẫn xuất': 'không / chưa rõ', 'báo cáo học thuật': 'chỉ dẫn nguồn', 'hiển thị WebGIS': 'không', 'tái phân phối': 'không'},
    ]
    son_rows = [{'chỉ tiêu': k, 'giá trị': str(son[k])} for k in ('rows', 'first', 'last', 'days_with_data', 'days_max_eligible', 'days_mean_eligible', 'months_with_data', 'samples_per_day', 'coordinates_published', 'overlap')]
    block = '''<section><h2>Đợt 3 — Đếm riêng từng loại</h2><p>Một kỳ có nhiều trạm cực đại <b>không</b> phải một ngày có nhiều neo. Con số "619 giá trị" ở báo cáo trước là gộp sai: 325 độ mặn Nam Măng Thít và 294 <i>dòng bảng</i> Vĩnh Long (273 dòng có số).</p>%s</section>
<section><h2>Đợt 3 — Mức tăng neo theo nhánh (chính sách nghiên cứu, tọa độ công bố gần đúng)</h2><p>STRICT: 0. Chiều dài miền nội suy <b>trên WebGIS tăng 0 km</b>: chưa tích hợp, chưa có chế độ theo kỳ, chưa có tuyến cho Cổ Chiên và sông Hậu.</p>%s</section>
<section><h2>Đợt 3 — Ma trận đối chiếu tọa độ</h2>%s</section>
<section><h2>Đợt 3 — Phân loại 222 tài liệu Nam Măng Thít</h2>%s<p>2016–2022 (và 2016–2018 đã xem trang): độ mặn/Cl⁻ chỉ ở biểu đồ ảnh không nhãn giá trị, không số hóa. 2023: bảng đo Cl⁻ (156 giá trị, 12 đợt). 221 tài liệu SIWRP còn lại: 218 thuộc Ô Môn – Xà No (ngoài phạm vi), 3 là dự báo/biểu đồ mực nước; không tải.</p></section>
<section><h2>Đợt 3 — Sơn Đốc (GFZ)</h2>%s<p>Giao với Hull 2016 và GTSM 2016 mới xác định theo năm (95 ngày đủ mẫu trong 2016); chưa tính giao theo từng ngày với hai chuỗi đó.</p></section>
<section><h2>Đợt 3 — Phụ lục 4, QĐ 1508 (36 trạm)</h2>%s</section>
<section><h2>Đợt 3 — Vĩnh Long, Bến Tre, Trà Vinh</h2><p>8 tệp VILO_XMAN nhưng 7 kỳ thực đo: bản 23/11/2026 chỉ nêu ranh mặn dự báo, không có bảng trạm. Chưa tìm thêm được kỳ mới ngoài 408 bài đã duyệt. Cột "cùng kỳ năm trước" được giữ nguyên dạng chữ, chưa gán ngày cho năm trước. Trà Vinh: chưa tải được tài liệu nào, chưa viết parser đoạn văn.</p></section>
<section><h2>Đợt 3 — Quyền sử dụng</h2>%s</section>''' % (table(read(rec / 'separate_counts.csv')), table(read(rec / 'anchor_gain_by_branch.csv')), table(read(rec / 'station_reconciliation_matrix.csv')),
        table([{'loại': k, 'số tài liệu': v} for k, v in cls.most_common()]), table(son_rows), table(read(ST / 'direct_20261203/qd1508_salinity_stations.csv')), table(rights))
    page = PAGE.read_text(encoding='utf-8')
    if 'Đợt 3 —' not in page:
        PAGE.write_text(page.replace('</main>', block + '</main>'), encoding='utf-8')
    print('report bytes', PAGE.stat().st_size, 'round-3 sections', PAGE.read_text(encoding='utf-8').count('Đợt 3 —'))


if __name__ == '__main__':
    main()
