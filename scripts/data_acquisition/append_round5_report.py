"""Append a round 4-5 section to the existing SOURCE_ACQUISITION_REPORT.html without touching rounds 1-3.
Inserts right before </main>. Idempotent: removes a previously-inserted round5 section first, by its id.
"""
import csv
import html
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/data_acquisition_20261203'
R5 = OUT / 'round5'
REPORT = OUT / 'SOURCE_ACQUISITION_REPORT.html'
MARK_START = '<!-- ROUND5_SECTION_START -->'
MARK_END = '<!-- ROUND5_SECTION_END -->'


def read(path):
    return list(csv.DictReader(Path(path).open(encoding='utf-8-sig')))


def table(rows, cols=None, limit=None):
    if not rows:
        return '<p><i>(không có dòng)</i></p>'
    cols = cols or list(rows[0])
    body = ''.join('<tr>' + ''.join('<td>%s</td>' % html.escape(str(r.get(c, ''))) for c in cols) + '</tr>' for r in rows[:limit])
    more = '<p><i>... còn %d dòng, xem tệp CSV</i></p>' % (len(rows) - limit) if limit and len(rows) > limit else ''
    return '<div class="scroll"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s' % (''.join('<th>%s</th>' % html.escape(c) for c in cols), body, more)


def main():
    bdj_branch_days = read(R5 / 'bdj_static_branch_days.csv')
    bentre_coords = read(R5 / 'bentre_panel_coordinates.csv')
    jica46 = read(R5 / 'jica_table46_hourly.csv')
    jica46_days = len({(r['station'], r['year'], r['month'], r['day']) for r in jica46})
    jica49 = read(R5 / 'jica_table49_historic.csv')
    batri29 = read(R5 / 'worldbank_batri_table2_9.csv')
    smt_water = read(R5 / 'worldbank_southmangthit_annex2_water.csv')
    bench_metrics = read(R5 / 'benchmark_metrics.csv')
    chart_ranges = read(R5 / 'chart_only_narrative_ranges.csv')
    chart_ok = [r for r in chart_ranges if r['status'] == 'range_extracted']
    app_stations = read(R5 / 'siwrr_app_station_classification.csv')
    app_rivers = read(R5 / 'siwrr_app_rivers_category.csv')
    non_vn = [r for r in app_stations if r['country'] != 'VN']
    pilot = read(R5 / 'siwrr_app_pilot_stations.csv')
    jica_qa = read(R5 / 'jica_table46_qa.csv')
    recon = read(R5 / 'station_reconciliation_matrix.csv')
    chain = read(R5 / 'chainage_profile_by_branch_period.csv')
    owner_decisions = read(R5 / 'station_owner_decisions.csv')
    readiness = read(R5 / 'data_readiness_report.csv')
    wp3_class = read(R5 / 'temporal_data_classification_wp3.csv')
    from collections import Counter
    qa_counts = Counter(r['qa_flag'] for r in jica_qa)

    sources5 = [
        ('BDJ e105314 (Zenodo 10043286, CC0)', 'ĐÃ TẢI, ĐÃ KIỂM TOÁN', '89 trạm tĩnh, 926 dòng (2018–2019); 535 lượt kéo lưới đáy (2018–2021). SCond/TDS tính từ Cond (không độc lập); Sal khớp PSS-78 từ Cond+T.', 'CC0', '5 ngày-nhánh có ≥3 vị trí khác chainage cùng ngày, tối đa 4.'),
        ('Zenodo 23497554', 'ĐÃ TẢI, ĐÃ KIỂM TOÁN', '34 trạm có tọa độ; 33.804 dòng "observed" KHÔNG có giá trị; 21.956 dòng là mô hình điền, không phải quan trắc.', 'CC BY 4.0', 'Không dùng giá trị mô hình thay quan trắc.'),
        ('Bảng trạm–năm Bến Tre (GitHub, dữ liệu gốc restricted)', 'ĐÃ TẢI, ĐÃ KIỂM TOÁN', '19 trạm, 2005–2022, 288 năm có độ mặn.', 'Mã MIT; dữ liệu thô không mở', 'Dữ liệu đã tổng hợp của nhóm khác, không phải chuỗi gốc.'),
        ('JICA WUP-2004 (openjicareport.jica.go.jp)', 'ĐÃ TRÍCH (pdfplumber theo tọa độ chữ)', 'Table 4.6: 3 trạm (Đại Ngãi 2001, Trà Vinh 2000, Bình Đại 2000), %d dòng giờ đo, %d ngày. Table 4.9: %d dòng lịch sử 1935–1942, 20 tổ hợp nhánh×năm.' % (sum(1 for r in jica46 if r['kind'] == 'hour'), jica46_days, len(jica49)), 'Tài liệu chính phủ công khai, giấy phép không ghi rõ', '11–12/226 ngày lệch giữa cột Max/Min và giá trị giờ — lỗi nguồn, giữ nguyên.'),
        ('World Bank P153544, Ba Tri (SFG1698-V1)', 'ĐÃ TRÍCH', 'Table 2.8 (10 vị trí, tọa độ) + Table 2.9 (20 mẫu EC/độ mặn/Cl⁻, triều cao/thấp).', 'Tài liệu công khai của World Bank (Disclosed)', 'Cột kim loại nặng/thuốc trừ sâu không trích vì bảng gốc bị lệch dòng khi chuyển chữ.'),
        ('World Bank P153544, Nam Măng Thít (SFG1698-V3)', 'ĐÃ TRÍCH', 'Annex 4: 18 vị trí tọa độ (nước mặt/ngầm/thải/trầm tích/khí). Annex 2: 20 mẫu N1–N10×triều.', 'Tài liệu công khai của World Bank (Disclosed)', 'Nhãn cột EC ghi mS/cm nhưng giá trị ở quy mô µS/cm (mâu thuẫn nguồn); N8 đo lần 2 vẫn ghi "Low".'),
        ('World Bank P153544, bắc Đồng Tháp', 'ĐÃ ĐỌC', 'EC 100–378 µS/cm — nước ngọt hoàn toàn.', '—', 'Không có giá trị cho nghiên cứu xâm nhập mặn.'),
        ('LMDCZ WP1 (siwrr.org.vn/docs/afd)', 'ĐÃ ĐỌC', 'Khảo sát mặn Gò Công/U Minh 2016–2017 (CTD, JENCO-3107); chỉ có bảng tổng hợp theo kỳ triều.', 'Không ghi rõ', 'Chưa tìm được chuỗi số liệu gốc theo giờ trong tài liệu này.'),
        ('Mendeley yxbgnxpkg3', 'ĐÃ TẢI (kiểm SHA-256)', 'Chất lượng nước kênh Đồng Tháp Mười, không có EC/độ mặn.', 'CC BY 4.0', 'Không dùng được cho nghiên cứu này.'),
        ('PANGAEA 926582, IEEE DataPort Tiền–Hậu, GitHub mekong-delta-water-quality', 'ĐÃ ĐỌC METADATA', 'Không có cột EC/độ mặn phù hợp, hoặc dữ liệu thô bị restricted.', 'Khác nhau theo nguồn', 'Không trích.'),
    ]
    src5_rows = [dict(zip(['Nguồn', 'Trạng thái', 'Kết quả', 'Quyền sử dụng', 'Ghi chú'], s)) for s in sources5]

    section = '''%s
<section><h2>Đợt 4–5 (03/12/2026, sau 16:27 và sau 17:45)</h2>
<p class="warn"><b>Yêu cầu vượt xác thực/giới hạn truy cập (401, dataset Restricted) trong đợt 5 KHÔNG được thực hiện</b>: đây là quy tắc cứng của dự án, giữ nguyên dù có yêu cầu rõ ràng vì mục đích nghiên cứu phi thương mại. Mọi nguồn dưới đây là nguồn công khai, không cần đăng nhập.</p>
<h3>Nguồn, tiến độ, quyền, ghi chú</h3>%s
<h3>Kiểm toán BDJ: ngày-nhánh có nhiều vị trí khác chainage cùng ngày (%d dòng)</h3>%s
<h3>Bến Tre, tọa độ trạm trong bảng trạm–năm GitHub (%d trạm)</h3>%s
<h3>JICA Table 4.6, mặn theo giờ (xem tệp CSV đầy đủ, %d dòng)</h3>%s
<h3>JICA Table 4.9, mặn lịch sử 1935–1942 (xem tệp CSV đầy đủ, %d dòng)</h3>%s
<h3>World Bank Ba Tri, Table 2.9 (%d dòng)</h3>%s
<h3>World Bank Nam Măng Thít, Annex 2 (%d dòng)</h3>%s
<h3>Benchmark mật độ neo (protocol docs/research/anchor_density_benchmark_protocol_2026-12-03.md)</h3><p>Không chỉnh B0/B0'/B1; không chọn khoảng neo tối ưu từ đây.</p>%s
<h3>WP-F: khoảng độ mặn đọc từ CÂU CHỮ (không đọc pixel biểu đồ) trong 74 bản tin "chỉ có biểu đồ"</h3>
<p>Không tìm được cặp biểu đồ+bảng số liệu nào trong 222 tài liệu để làm pilot số hóa có sai số đối chiếu (các bảng đo đạc có kèm ảnh thì ảnh đó là biểu đồ <b>dự báo</b>, không phải biểu đồ số liệu đã đo). Thay vào đó, trích khoảng giá trị độ mặn mà văn bản đã nêu bằng lời (ví dụ "Độ mặn vùng biến thiên trong khoảng 0,1-1,57 g/L") — đây là <b>REPORTED_OBSERVATION dạng khoảng</b>, đọc từ lớp chữ PDF, không phải DIGITIZED_ESTIMATE từ pixel. Lần chạy đầu của script bắt nhầm khoảng clorua (Cl⁻, mg/L) thành khoảng độ mặn do regex không giới hạn theo câu; đã sửa và chạy lại. Kết quả: %d/%d tệp có câu khoảng độ mặn đọc được; %d tệp còn lại không thấy câu đúng mẫu (không suy đoán).</p>%s
<h3>WP-E: khảo sát 65 trạm ứng dụng Thủy Lợi ĐBSCL V2</h3>
<p>Danh sách 65 trạm khớp đúng với tệp đã lập trước; %d trạm ngoài Việt Nam (dòng chính Mê Công: Thái Lan, Lào, Campuchia, Trung Quốc). Ứng dụng tự phân loại 13 sông/nhánh trong bộ lọc tìm kiếm (không phải suy đoán của nhóm), nhưng không hiển thị tên sông ngay trên trang từng trạm nên chưa gán trạm→sông cho cả 65 trạm. Thao tác chạm lần lượt từng trạm trong danh sách cuộn (RecyclerView) không ổn định với adb/uiautomator thuần (xem ghi chú trong tài liệu .md); 3 trạm ưu tiên Vàm Kênh, Mỹ Hóa, Trà Vinh chưa xem được lịch sử vì lý do này. Đã tắt máy ảo sau khi khảo sát.</p>%s
<p><b>13 sông/nhánh theo bộ lọc của ứng dụng:</b> %s</p>
<h3>WP8: phân loại lệch Max/Min JICA Table 4.6 (không gộp một kết luận)</h3><p>%s</p>%s
<h3>WP5: Station Reconciliation Matrix (%d dòng, %d nguồn, %d nhóm tên chuẩn hóa)</h3><p>Mỗi dòng giữ nguồn/tọa độ riêng; xung đột Sơn Đốc và các trạm trùng tên XMAN/Zenodo giữ nguyên, không tự gộp.</p>%s
<h3>WP6: hồ sơ độ mặn theo chainage XMAN, 5 nhánh ưu tiên</h3>%s
<h3>WP2/WP3: pilot Appium 3 trạm ưu tiên</h3><p>Phát hiện giao diện bản đồ là WebView: page-source không đáng tin, ảnh chụp màn hình luôn đúng — quy trình đã đổi sang chạm ô tìm kiếm gốc + gõ <code>mobile: type</code> + chạm theo tọa độ ảnh chụp.</p>%s
<h3>WP0: đính chính (03/12/2026 sau 20:00)</h3><p>Ba điểm sau đã được kiểm lại và sửa trong tài liệu .md (không sửa ở đây để tránh trùng lặp, xem phần "Đóng đợt 5" trong tài liệu nghiên cứu): (1) khoảng cách Sơn Đốc GFZ↔Zenodo 23497554 là 1,32 km (không phải 6,1 km — số đó là so với một Zenodo khác, 20003854); (2) độ nhạy benchmark theo thời gian đo đã rút lại kết luận nhân quả sai; (3) nhận định "cực đại luôn giảm dần từ cửa biển" đã sửa thành số liệu chính xác (21/37 đơn điệu, 9 ngoại lệ, 17 không có điểm cửa biển, trong đó Ba Lai và Sông Hậu không kỳ nào có điểm gần biển).</p>
<h3>WP2: bảng quyết định tọa độ cần owner duyệt (%d nhóm xung đột &gt;1 km)</h3>%s
<h3>WP3: phân loại dữ liệu theo 9 nhóm A-I</h3>%s
<h3>WP10: báo cáo Data Readiness</h3>%s
<p>Tệp đầy đủ: <code>outputs/data_acquisition_20261203/round5/</code>. Đề xuất danh sách commit: <code>proposed_commit_file_list.md</code> (chưa commit).</p>
</section>
%s''' % (MARK_START, table(src5_rows), len(bdj_branch_days), table(bdj_branch_days, limit=30), len(bentre_coords), table(bentre_coords, limit=25),
         len(jica46), table(jica46, limit=25), len(jica49), table(jica49, limit=25), len(batri29), table(batri29),
         len(smt_water), table(smt_water), table(bench_metrics, limit=40),
         len(chart_ok), len(chart_ranges), len(chart_ranges) - len(chart_ok), table(chart_ranges),
         len(non_vn), table(app_stations, limit=70), ', '.join(r['river_name_as_in_app'] for r in app_rivers),
         dict(qa_counts), table(jica_qa, limit=40), len(recon), len({r['source'] for r in recon}), len({r['canonical_group'] for r in recon}), table(recon, limit=60),
         table(chain), table(pilot),
         len(owner_decisions), table(owner_decisions), table(wp3_class), table(readiness), MARK_END)

    page = REPORT.read_text(encoding='utf-8')
    if MARK_START in page:
        pre, rest = page.split(MARK_START, 1)
        _, post = rest.split(MARK_END, 1)
        page = pre + post
    page = page.replace('</main>', section + '\n</main>')
    REPORT.write_text(page, encoding='utf-8')
    print('inserted, new size', len(page))


if __name__ == '__main__':
    main()
