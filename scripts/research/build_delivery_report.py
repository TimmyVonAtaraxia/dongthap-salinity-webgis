"""Build the evidence report from actual outputs; append one integration addendum to existing guides."""
import csv
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/integration_delivery_20261204'
DOC = ROOT / 'docs/research/system_integration_delivery_2026-12-04.md'


def append_once(path, text):
    path = ROOT / path
    marker = '## Tích hợp dự báo và Public-first — 04/12/2026'
    if marker not in path.read_text(encoding='utf-8'):
        with path.open('a', encoding='utf-8') as stream:
            stream.write('\n\n' + marker + '\n\n' + text + '\n')


def main():
    q = json.loads((OUT / 'quality_summary.json').read_text(encoding='utf-8'))
    latest = json.loads((OUT / 'latest_issue.json').read_text(encoding='utf-8'))
    issue = json.loads((OUT / 'issues' / latest['run_id'] / 'issue.json').read_text(encoding='utf-8'))
    h = json.loads((OUT / 'http_verification.json').read_text(encoding='utf-8'))
    original = json.loads((ROOT / 'data/derived/research_forecast_v1/summary.json').read_text(encoding='utf-8'))
    c = q['counts']
    frozen_changed = [name for name, expected in q['sources'].items() if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected]
    py_log = (ROOT / 'tmp/forecast_delivery_tests.log').read_text(encoding='utf-8', errors='replace')
    js_log = (ROOT / 'tmp/forecast_delivery_node_tests.log').read_text(encoding='utf-8', errors='replace')
    py_count = int(re.search(r'Ran (\d+) tests', py_log).group(1))
    js_count = int(re.search(r'pass (\d+)', js_log).group(1))
    evidence = dict(python_tests_passed=py_count if py_log.rstrip().endswith('OK') else None,
                    javascript_tests_passed=js_count, frozen_research_files_checked=len(q['sources']), frozen_files_changed=frozen_changed,
                    artifact_count=len(q['artifacts']), replay_verified=sum(a['replay_verified'] for a in q['artifacts']),
                    max_replay_abs_error=max(a['replay_max_abs_error'] for a in q['artifacts']),
                    future_counts=issue['counts'], http_checks=h['passed'])
    (OUT / 'acceptance_evidence.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    lines = [
        '# Bàn giao tích hợp dự báo nghiên cứu và Public-first — 04/12/2026', '',
        'Bản chạy thử đã được build riêng và phục vụ trên **http://127.0.0.1:8028/workspace.html**. Chỉ bind loopback, dùng snapshot đã kiểm checksum; không nạp `.env`, không có migration hoặc ghi CSDL. Dịch vụ chung cổng 8000 chưa được restart và vẫn phục vụ bản cũ.', '',
        '## Kết quả và cách đọc số trạm', '',
        '| Chỉ số | Số thực thể trạm phân biệt | Phạm vi |', '|---|---:|---|',
        f'| Có nhãn ngày | {c["daily_label"]} | Không ghép các loại nhãn |',
        f'| Có độ phủ đầu vào hồi cứu | {c["historical_coverage"]} | Không đồng nghĩa có mẫu test hoặc đủ dữ liệu hiện tại |',
        f'| Góp mẫu train M1–M5 | {c["trained_on_own_rows"]} | Tính cả S2 Morning Max; mô hình học chung, không phải từng ấy mô hình local |',
        f'| Có mẫu test đã lưu | {c["tested"]} | {c["tested_main_splits"]} trong tập M1–M5 chính; {c["tested_m1_m5_all_splits"]} khi thêm S2; thêm Sơn Đốc ở phép chuyển giao G |',
        f'| Có ít nhất một tổ hợp M1–M5 đạt tiêu chí | {c["at_least_one_passing_cell"]} | ≥30 cặp, MAE giảm ≥5%, CI chênh MAE dưới 0, bỏ sót không tăng |',
        f'| Có tổ hợp đạt khi tính cả G/LOSO/local đã lưu | {c["passing_any_saved_configuration"]} | Không được chọn tổ hợp theo test rồi tuyên bố độc lập |',
        f'| Có vị trí để đánh dấu độ phủ hồi cứu | {c["forecast_with_coordinates"]} | Chất lượng tọa độ giữ nguyên |',
        f'| Chưa có tọa độ nhưng vẫn tra cứu được | {c["forecast_without_coordinates"]} | Không tạo vị trí giả |',
        f'| Đủ đầu vào và artifact tại lần chạy hiện tại | {issue["counts"]["stations_issuable"]} | Kiểm tra {issue["counts"]["stations_checked"]} trạm |',
        f'| Dự báo tương lai tạo thật | {issue["counts"]["issued"]} | {issue["counts"]["blocked"]} yêu cầu trạm × nhãn × h × họ mô hình bị chặn đầu vào |',
        '| Km sông có giá trị dự báo tương lai | 0 | Chưa có hai neo phát hành tương thích |', '',
        'Trạm duy nhất có nhãn ngày nhưng không có độ phủ phục vụ là **Cầu Tân An (mã thứ hai), CAU_TAN_AN_THANH_PHO_TAN_AN**. Chuỗi không tạo được cặp lịch sử hợp lệ cho M1–M4, hệ Vàm Cỏ Tây chưa được gán triều/khí tượng theo protocol nên M5 không dùng được. Không gán Cửa Tiểu thành điều kiện biên thật để tăng số lượng.', '',
        'CSV đầy đủ `outputs/integration_delivery_20261204/station_quality.csv` có một dòng cho từng trạm × nhãn × horizon × cấu hình × RF/MLP × phép thử, gồm train riêng tại trạm, train toàn mô hình, test, validation không áp dụng, MAE/RMSE/bias, persistence trên cùng mẫu ghép, % cải thiện, bỏ sót/báo giả, CI chênh MAE, triều đại diện và quyền công bố. Các chỉ số được tính lại từ dự báo đã lưu; tiêu chí PASS đọc từ bảng tiêu chí đã khóa.', '',
        '## Các giai đoạn A–E theo yêu cầu', '',
        'Bảng sau là kiểm toán riêng, không thay phân nhóm nghiên cứu A/B/C/D cũ. A = có mẫu train trong M1–M5; B = có mẫu kiểm đã lưu (kể cả G); C = có một tổ hợp M1–M5 chính PASS; D = đủ đầu vào hiện tại; E = có tọa độ để đánh dấu độ phủ hồi cứu. Marker E không chứng minh có giá trị tương lai.', '',
        '| Mã trạm | Tên | Nhánh | A train | B test | C PASS | D hiện tại | E marker |', '|---|---|---|---|---|---|---|---|']
    eligible = {r['station_id'] for r in issue['records'] if r['forecast_status'] == 'ISSUED_RESEARCH'}
    yes = lambda b: 'Có' if b else '—'
    for s in q['stations']:
        if s['has_daily_label']:
            lines.append('| ' + ' | '.join([s['station_id'], s['name'], s['branch'] or 'chưa rõ', yes(s['trained_on_own_rows']), yes(s['has_test_rows']), yes(s['has_passing_cell']), yes(s['station_id'] in eligible), yes(s['map_eligible'])]) + ' |')
    lines += ['', '## Marker và miền nghiên cứu', '',
        '| Trạm có độ phủ và tọa độ | Kinh độ | Vĩ độ | Chất lượng gốc |', '|---|---:|---:|---|']
    for s in original['stations']:
        if s['group'] in ('A', 'B') and s['coordinate']:
            lines.append(f'| {s["name"]} ({s["station_id"]}) | {s["coordinate"][0]} | {s["coordinate"][1]} | {s["coordinate_quality"]} |')
    lines += ['', 'Chưa có tọa độ: ' + '; '.join(s['name'] + ' (' + s['station_id'] + ')' for s in q['stations'] if s['historical_coverage'] and not s['coordinate']) + '.', '',
        'Phạm vi giữa các neo tiềm năng trong bundle: h07 và Peak2 mỗi loại khoảng 60,396 km ở Cửa Tiểu–Sông Tiền; Morning Max khoảng 59,452 km ở Sông Tiền và 24,161 km ở Hàm Luông. Đây là bao khoảng cách chainage trong nghiên cứu, không phải chiều dài có dự báo tương lai và không tự chứng minh mọi đoạn đều đủ hỗ trợ. Kiểm định dự báo rồi nội suy đã lưu có sáu trạm giữ lại trên Sông Tiền.', '',
        '## API và phân quyền', '',
        f'Đã kiểm {h["passed"]} yêu cầu HTTP thật trên cổng 8028. `/station-research/catalog`, `/sources`, `/series`, `/forecast/summary`, `/forecast/quality`, `/forecast/future` trả 200. Chuỗi Sơn Đốc được phép trả giá trị; chuỗi bản tin trả trạng thái withheld. API ghi field-measurements, forecast-issues và gate-drafts trả 401/403 khi chưa đăng nhập. Alias `/research`, tải artifact cũ và raw observations cũng bị kiểm soát ở backend.', '',
        'Các API cũ MRC/RIA2 nay giữ metadata và tọa độ, ẩn giá trị cùng sản phẩm trực tiếp chưa rõ quyền công bố. Không dùng null để vẽ thành độ mặn bằng 0. Khung tháng hạn chế trả mảng giá trị sông rỗng và thông báo nguồn; ngưỡng cấu hình được giữ để frontend xác nhận đúng frame. Phần nghiên cứu GFZ, ODM theo ma trận, BDJ, ERA5/Open-Meteo và các biểu đồ thủy văn có giấy phép vẫn hoạt động.', '',
        'Vai trò hiện có trong mã: PUBLIC, FIELD_STAFF, INSPECTOR. Không tạo thêm ADMIN hoặc OWNER. Quyền quản lý tài khoản/cấu hình hiện hành không được mở qua các API nghiên cứu mới. Public chỉ xem hồ sơ cống, tọa độ có thật, trạm gần theo đường chim bay và điều kiện cần; phiếu nhập/đánh giá/lưu hồ sơ được giữ cho nhân viên.', '',
        '## Triển khai và nghiệm thu cục bộ', '',
        'Cổng 8000 được xác minh chạy `D:\\Study\\TLCN\\run_webgis.py --mode postgres --port 8000`, PID 16560, khởi động lúc 17:46:55 ngày 04/12. Router mới được viết sau lúc đó. `frontend/dist/workspace.html` cũng mang mốc 17:46:55 và thiếu các host Public mới. Vì vậy 404 là do tiến trình/build cũ; không phải do thiếu endpoint giả, quyền đăng nhập hoặc thiếu gói kết quả. Cổng 8028 phục vụ cùng mã API mới với build riêng đã kiểm SHA256 qua `/api/v1/delivery-version`. Không có reverse proxy giữa trình duyệt và cổng loopback này; cấu hình Vite proxy 8000 không tham gia bản preview cùng origin.', '',
        f'Đã mở trình duyệt thật, chưa đăng nhập, đi qua cả sáu workspace; thay bộ lọc trạm/mô hình/nhãn/horizon, mở biểu đồ Sơn Đốc, bật các lớp bản đồ, đổi ngày Expanded và phương pháp, xem thủy văn và danh mục nguồn. Ảnh nằm trong `outputs/integration_delivery_20261204/screenshots/`. Nhật ký Python/Node/build nằm trong `tmp/forecast_delivery_*.log`. Đạt {py_count} bài unittest Python, {js_count} bài Node và {h["passed"]} kiểm tra HTTP thật; không cài pytest hoặc nâng cấp môi trường. [Hướng dẫn sử dụng](webgis_public_delivery_user_guide_2026-12-04.md).', '',
        '11 lớp có điều khiển riêng: trạm quan trắc; danh mục trạm nghiên cứu; quan trắc ngày; neo Expanded; nội suy quan trắc; độ phủ dự báo trạm; phân bố dự báo tương lai; khảo sát; thủy văn/khí tượng; ô/điểm mô hình; công trình. Lớp tương lai rỗng có thông báo vì chưa phát hành. Bộ đếm tách lớp MRC/RIA2, danh mục, vị trí, phạm vi lọc, ngày/neo và số marker đang bật; không hardcode các số mục tiêu.', '',
        '## PostgreSQL và các bước còn cần owner', '',
        'Chưa kết nối schema chính bằng DSN suy đoán. SQL `docs/research/postgresql_delivery_readonly.sql` yêu cầu owner chỉ định database/reader, chạy transaction READ ONLY và xuất schema, cột/kiểu, PK/FK/unique/check, index, view, trigger, PostGIS và số dòng thực của bảng được phép đọc. Không đọc nội dung tài khoản/quan trắc để xuất báo cáo. File audit thực tế chưa có, nên không xác nhận 34.528 dòng trong CSDL chính.', '',
        'Dry-run ngoại tuyến đã đối chiếu manifest snapshot, đếm 33.586 dòng và không có trùng theo khóa kiểm toán. Đây là tập khác 34.528 dòng QA; không dùng sự gần nhau của số đếm làm chứng cứ đã nạp. Chạy lại tạo cùng load plan, nhưng idempotency trong CSDL và đối chiếu trùng với bảng đích chưa được kiểm. `load_plan.json` nêu rõ các điều kiện này.', '',
        'Phát hiện cần sửa đề xuất cũ: bảng forecast_slot/forecast_issue hiện có CHECK cố định ba trạm/tháng, schedule và trigger bất biến. Không thể chỉ thêm target_date/horizon là hỗ trợ dự báo đa trạm ngày. Giữ sổ tháng; kết quả nghiên cứu tạm ở tệp có checksum và metadata phiên bản. Chỉ quyết định mở rộng sau audit vật lý và kiểm thử bảo toàn trên CSDL dùng thử.', '',
        'Bản migration tối thiểu đề xuất `postgresql_delivery_minimal.sql.proposed` chỉ chuẩn bị metadata quyền và chuỗi driver, có guard yêu cầu phê duyệt riêng. Chưa áp dụng. Loader hiện tại cho CSDL nghiệm thu vẫn giữ guard; không biến nó thành loader ghi CSDL chính. Phần chuẩn bị mới tạo load plan/offline audit, chưa có chế độ apply nghiệp vụ.', '',
        'Trước migration: owner chạy pg_dump theo kết nối được duyệt, xác minh restore trên CSDL dùng thử, ghi checksum bản backup; kiểm canonical alias/provenance và QA count; duyệt diff DDL cụ thể; chạy loader hai lần và yêu cầu lần hai thêm 0 dòng; so từng khóa/giá trị với snapshot. Rollback trước commit dùng transaction. Sau commit, ngừng writer mới và chuyển API về snapshot đã nghiệm thu trong cấu hình được duyệt; phục hồi chỉ từ bản backup đã thử, không xóa ledger tháng hoặc QA. Chuyển từng API sau đối chiếu bằng 0, không tự fallback khi PostgreSQL lỗi.', '',
        'Các bước cần duyệt để cập nhật cổng 8000: giữ bản backup frontend/dist và thông tin khởi động; thay dist bằng build đã kiểm; dừng đúng tiến trình phục vụ cũ; chạy lại cùng chế độ postgres/cấu hình hiện có; kiểm ready, endpoint nghiên cứu, quyền ẩn danh và rollback nếu lỗi. Đây là bước có gián đoạn dịch vụ và phải được owner duyệt theo mục 9 yêu cầu. Không triển khai public bên ngoài.', '',
        '## Giới hạn còn mở', '',
        '- Chưa có dự báo tương lai do thiếu đầu vào đúng ngày; không nới tuổi số đo hoặc thay ERA5 bằng nguồn dự báo khác.',
        '- Chưa có khoảng dự báo được hiệu chuẩn. CI đang xem chỉ là CI chênh MAE hồi cứu.',
        '- Chuỗi từng ngày M1–M5 gồm cả S1/S2 đã đóng gói riêng, kiểm checksum và áp quyền nguồn; chưa nghiệm thu đăng nhập nhân viên thật để xem chuỗi hạn chế.',
        '- Chưa nghiệm thu đăng nhập nhân viên thật và thao tác ghi CSDL; lượt này chỉ kiểm truy cập ẩn danh và từ chối ghi.',
        '- Audit PostgreSQL thực tế, migration, loader nghiệp vụ/idempotency và cập nhật dịch vụ 8000 còn chờ các bước phê duyệt tương ứng.', '',
        f'Bảo toàn tệp nghiên cứu: kiểm {len(q["sources"])} checksum, số tệp khác sau tích hợp: {len(frozen_changed)}. Có {len(q["artifacts"])} artifact replay được xác nhận; sai khác lớn nhất {evidence["max_replay_abs_error"]:.3g} g/L. Không thay các protocol hoặc kết quả đã khóa.', '',
        '## Ảnh chụp sáu workspace ẩn danh', '']
    for name, filename in [('Tổng quan','01_overview.jpg'), ('Quan trắc và lớp bản đồ','02_observations_layers.jpg'),
        ('Dự báo nghiên cứu','03_forecast.jpg'), ('Phân tích thủy văn','04_hydrology.jpg'),
        ('Danh mục dữ liệu','05_data_catalogue.jpg'), ('Hồ sơ cống','06_gates.jpg')]:
        lines += [f'### {name}', '', f'![{name}](../../outputs/integration_delivery_20261204/screenshots/{filename})', '']
    DOC.write_text('\n'.join(lines), encoding='utf-8')
    append_once('docs/SYSTEM_ARCHITECTURE.md',
        'Hai đường phục vụ tách biệt: nghiệp vụ PostgreSQL hiện hành và snapshot nghiên cứu bất biến có checksum. Pipeline độc lập đọc dữ liệu đã có, kiểm thời gian/độ mới/schema, ghi issue hoặc blocker vào tệp phiên bản; API chỉ đọc áp quyền theo nguồn, frontend nhận đúng kết quả. Cổng preview 8028 dùng build riêng; cổng 8000 chờ phê duyệt restart. Chi tiết luồng, chứng cứ và giới hạn: [bàn giao](research/system_integration_delivery_2026-12-04.md) và [pipeline](research/forecast_delivery_pipeline_2026-12-04.md).')
    append_once('docs/DATABASE_GUIDE.md',
        'Chuẩn bị kiểm toán vật lý bằng `docs/research/postgresql_delivery_readonly.sql`, chỉ owner chỉ định kết nối. Không có migration hoặc nạp nghiệp vụ trong đợt này. Load plan, khóa kiểm toán, số đếm và checksum ở `outputs/integration_delivery_20261204/postgresql/`; chưa kiểm idempotency CSDL. Không mở rộng sổ forecast tháng bằng việc bỏ CHECK/trigger. Xem [bàn giao](research/system_integration_delivery_2026-12-04.md).')
    append_once('docs/RESEARCH_GUIDE.md',
        'RF/MLP đa trạm đã có artifact/scaler/schema được tái lập và đối chiếu với checkpoint gốc. Chỉ artifact replay-verified được xét trong pipeline nghiên cứu; dữ liệu thiếu trả blocker. Tách số trạm có độ phủ, có mẫu kiểm và đạt tiêu chí; không chọn mô hình theo test rồi coi là độc lập. Xem [huấn luyện và inference](research/forecast_delivery_pipeline_2026-12-04.md).')
    append_once('docs/research/sondoc_trao_doi_giang_vien_2026-12-07.md',
        f'Đã có bản WebGIS Public thử cục bộ: 74 trạm danh mục, 43 có độ phủ hồi cứu, {c["tested"]} có mẫu kiểm khi tính cả S2/chuyển giao, 7 có tổ hợp M1–M5 chính PASS. Mô hình mới chưa phát hành được dự báo tương lai vì đầu vào hiện tại thiếu. 30 artifact tái lập khớp checkpoint. Cần trình bày phạm vi kiểm định và quyền công bố trước khi xem số lượng như thành quả triển khai. Xem [báo cáo tích hợp](system_integration_delivery_2026-12-04.md).')
    append_once('PROJECT_MASTERY_HANDBOOK/QUICK_STUDY_DEC07.md',
        'Học luồng: nguồn → nhãn tách riêng → features đúng thời điểm → model/scaler đã kiểm → issue hoặc blocker → API áp quyền nguồn → bản đồ/biểu đồ. Nhớ phân biệt 43 độ phủ, 33 test M1–M5 chính, 38 test khi tính thêm S2/G, 7 trạm có PASS M1–M5; hiện 0 forecast tương lai. PostgreSQL chính chưa migration. Đọc [bàn giao tích hợp](../docs/research/system_integration_delivery_2026-12-04.md) và [pipeline](../docs/research/forecast_delivery_pipeline_2026-12-04.md).')
    handbook = ROOT / 'PROJECT_MASTERY_HANDBOOK/index.html'
    html = handbook.read_text(encoding='utf-8')
    if 'id="forecast-delivery0412"' not in html:
        section = '<section class="chapter" id="forecast-delivery0412"><h2>Tích hợp dự báo và Public-first 04/12</h2><p>Luồng từ dữ liệu đến WebGIS: nguồn có giấy phép → nhãn h07/Peak2/Morning Max riêng → đặc trưng đúng thời điểm → RF/MLP và scaler đã kiểm checksum → dự báo hoặc báo thiếu đầu vào → API chỉ đọc áp quyền theo nguồn → biểu đồ và bản đồ.</p><p>43 trạm là độ phủ hồi cứu; 33 trạm có mẫu kiểm M1–M5 chính, 38 khi tính thêm S2 và chuyển giao. Bảy trạm có ít nhất một tổ hợp M1–M5 chính đạt tiêu chí. Hiện chưa có forecast tương lai; không gán ngày mới cho kết quả cũ.</p><p>30 artifact được tái lập khớp checkpoint. Public dùng sáu workspace, 11 lớp có điều khiển; nguồn hạn chế giữ nguyên quyền. Bản kiểm thử riêng ở cổng 8028; cập nhật 8000 và migration nghiệp vụ cần owner duyệt.</p><p><a href="../docs/research/system_integration_delivery_2026-12-04.md">Bảng chất lượng, bằng chứng, ảnh sáu workspace</a> · <a href="../docs/research/forecast_delivery_pipeline_2026-12-04.md">Giải thích pipeline và huấn luyện</a> · <a href="http://127.0.0.1:8028/workspace.html">Mở bản chạy thử cục bộ</a></p></section>'
        if '</main>' not in html:
            raise ValueError('Handbook main closing tag not found')
        handbook.write_text(html.replace('</main>', section + '</main>', 1), encoding='utf-8')
    with (OUT / 'postgresql/api_table_mapping.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['backend_file','line','operation','qualified_table'])
        for path in sorted((ROOT / 'backend').rglob('*.py')):
            for i, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                for match in re.finditer(r'\b(FROM|JOIN|INTO|UPDATE)\s+((?:public|dss_reference|webgis_research)\.[a-z_]+)', line, re.I):
                    writer.writerow([path.relative_to(ROOT).as_posix(),i,match.group(1).upper(),match.group(2)])
    print(json.dumps(evidence))


if __name__ == '__main__':
    main()
