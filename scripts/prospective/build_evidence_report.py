"""Build traceable thesis evidence from versioned artifacts, without changing them."""
from pathlib import Path
import csv
import json
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.live.collect_live import read_rows


def main():
    catalog=read_rows(ROOT/'data/metadata/sources/data_catalog_20261129.csv')
    lines=['# Bằng chứng làm giàu dữ liệu và dự báo EC ngày — 29/11/2026','',
           'Dự báo tháng Mỹ Tho vẫn là luồng chính. EC đo, độ mặn báo cáo quy đổi, nội suy không gian và dự báo mô hình là các loại khác nhau. '
           'WebGIS cung cấp bối cảnh; vận hành cống cần EC và mực nước thực đo hai phía, trạng thái cơ khí và người chịu trách nhiệm.',
           '', '## Nguồn đã thu', '',
           'Bảng sau trích trực tiếp [catalog](../data/metadata/sources/data_catalog_20261129.csv). Số hàng là hàng của từng bộ, '
           'không phải số quan trắc EC độc lập; đơn vị và kiểu tổng hợp được giữ theo nguồn.', '',
           '| Bộ | Loại | Đơn vị | Khoảng thời gian | Hàng | QA / bằng chứng |','| --- | --- | --- | --- | ---: | --- |']
    for row in catalog:
        lines.append(f'| {row["dataset_id"]} | {row["data_type"]} | {row["units"]} | {row["time_start"]}–{row["time_end"]} | {row["rows"]} | [{row["qa_status"]}](../{row["manifest_path"]}) |')
    unified=json.loads((ROOT/'data/derived/ec_unified_20261129/manifest.json').read_text(encoding='utf-8'))
    lines += ['', '## EC hợp nhất và đơn vị','',
              f'[Manifest EC đông băng](../data/derived/ec_unified_20261129/manifest.json) ghi {unified["source_rows"]:,} hàng đầu vào, '
              f'{unified["normalized_rows"]:,} hàng giữ, {unified["rejected_rows"]:,} từ chối và {unified["duplicate_rows"]:,} trùng. '
              'Độ mặn g/L được quy đổi EC mS/m bằng phép chia 0,0064 theo quyết định đề tài; đây là quy đổi thực dụng, không phải máy đo EC trực tiếp. '
              'Max kỳ, đỉnh triều và mẫu giờ có trường aggregation riêng. Mặt cắt Zenodo nội suy giữ riêng theo độ sâu/khoảng cách.',
              '', 'Mẫu Mỹ Tho ngày 15/03/2020 bằng 692 mS/m giữ nguyên theo xác nhận chủ dự án; '
              '[QA checksum và kiểm cực trị](enrichment_qa_20261129.json) là bằng chứng, không gọi mẫu này là EC trung bình tháng.',
              '', '## Biên cửa sông','',
              'V2 dùng dry_factor 83,51037157622739, fit trên 6 cặp tháng max kỳ ODM Vàm Kênh, không có cặp mùa mưa; '
              'wet_factor 1,5 giữ từ quy tắc cũ. Đây là hiệu chuẩn biên và nội suy dọc sông, không phải chuỗi dự báo tại cống. '
              '[Cấu hình](../data/models/estuary_boundary_v2.json), [hiệu chuẩn](../outputs/spatial/estuary_boundary_calibration_v2_20261129/README.md).',
              '', 'Cùng bảng tháng WebGIS từ 2024, MAE mS/m của bốn phương án; '
              '[metrics](../outputs/spatial/estuary_boundary_comparison_20261129/metrics.csv), '
              '[dự đoán từng cặp](../outputs/spatial/estuary_boundary_comparison_20261129/predictions.csv).', '',
              '| Trạm | n | Current | Sơn Đốc | V2 tuyến tính | V2 log |', '| --- | ---: | ---: | ---: | ---: | ---: |']
    boundary=read_rows(ROOT/'outputs/spatial/estuary_boundary_comparison_20261129/metrics.csv')
    for station in dict.fromkeys(r['station'] for r in boundary):
        part={r['method']:r for r in boundary if r['station']==station}
        first=next(iter(part.values()))
        errors=[f'{float(part[k]["mae"]):.2f}' if part[k]['mae'] else '—' for k in ('current','son_doc','v2_linear','v2_log')]
        lines.append(f'| {station} | {first["n"]} | '+ ' | '.join(errors)+' |')
    lines += ['', 'WebGIS giữ v2 tuyến tính; lựa chọn phương án thay thế còn chờ chủ dự án. Hòa Bình không có cặp trong cohort từ 2024; '
              'bảng ODM lịch sử riêng không được gộp để tăng n của bảng này.', '', '## V1/V2 và chính sách phục vụ','',
              'V1 giữ [holdout chính](../data/holdout/daily_ec_holdout_20261129.json) và '
              '[holdout Vàm Giồng](../data/holdout/daily_ec_holdout_vam_giong_20261129.json). '
              'Rạch Mương là trạm chính nhưng không qua cổng V1; hai trạm còn lại thăm dò. '
              'V2 dùng EC mới nhất đã công bố và tuổi EC, thay EC cùng ngày/trung bình ba ngày. '
              'V2 là exploratory_after_holdout: chọn trên holdout nên chỉ số holdout lạc quan, không phải kiểm định mù.',
              '', 'Nhãn huấn luyện/kiểm là hai mùa khô 2025 và 2025–26; Vàm Kênh chỉ chia trong mùa 11–12/2025 học, 01–02/2026 kiểm. '
              'Số hàng dưới đây trích từ manifest V1/V2, [coverage V2](../outputs/daily_research/daily_ec_v2_20261129/coverage.csv) '
              'và [lựa chọn phục vụ](../outputs/daily_research/daily_ec_v2_20261129/serving_5pct_coverage.csv).', '',
              '| Trạm | h | Train đủ V1/V2 | Kiểm đủ V1/V2 | Phục vụ ea6cc43 |', '| --- | ---: | ---: | ---: | --- |']
    for row in read_rows(ROOT/'outputs/daily_research/daily_ec_v2_20261129/serving_5pct_coverage.csv'):
        station=row['station'];h=row['h']
        v1=json.loads((ROOT/f'runs/daily_ec/{station.lower()}/20261129T_DAILY_V1/manifest.json').read_text(encoding='utf-8'))['coverage'][h]
        lines.append(f'| {station} | {h} | {v1["n_train_complete"]}/{row["n_train_complete"]} | {v1["n_evaluation_complete"]}/{row["n_evaluation_complete"]} | {row["selected_model"]} |')
    lines += ['', 'Chính sách ea6cc43: chỉ chọn khác persistence khi MAE giảm ít nhất 5% và số bỏ sót EC ≥625 không tăng. '
              'EC tuổi >7 ngày bị từ chối; thiếu đặc trưng mô hình dùng persistence khi EC còn trong 7 ngày. '
              'Hiện chỉ Vàm Giồng h=7 dùng Ridge. [Registry ngày](../data/models/daily_registry.json) trỏ run phục vụ riêng; '
              'metrics/predictions V2 đã công bố giữ nguyên, không diễn giải như điểm của chính sách có giới hạn tuổi và fallback.',
              '', 'MAE là trung bình sai số tuyệt đối; RMSE nhấn mạnh lỗi lớn; bias dương nghĩa dự báo cao hơn nhãn. '
              'Miss ≥625 là nhãn cao nhưng dự báo thấp ngưỡng; false alarm là ngược lại. '
              '[Bảng V1](../outputs/daily_research/daily_ec_20261129/README.md), [bảng V2](../outputs/daily_research/daily_ec_v2_20261129/metrics.csv) '
              'và [audit ngày thiếu mực nước](../outputs/daily_research/daily_ec_v2_20261129/audit_manifest.json) giữ kết quả âm tính và thiếu dữ liệu.',
              '', '## Kiểm định triển vọng 2026–27','',
              '[Protocol](../data/holdout/prospective_2026_27_protocol.json) commit fb16ae5 trước phát hành đầu. '
              'Mùa 01/12/2026–31/05/2027; ba trạm, h=1/3/7; baseline persistence tại cùng giờ phát hành. '
              'Khóa hash registry/model và quy tắc phục vụ; không đổi giữa mùa. Dùng thời điểm tải UTC thật thay cho giờ đăng suy đoán. '
              'Chỉ chấm nếu issued_at_utc < first_seen_utc của nhãn đích, giữ snapshot bản công bố đầu tiên, revisions lưu riêng. '
              'Sổ có chuỗi hash, ngày không phát hành ghi MISSED_ISSUE, không phát hành bù.',
              '', 'Đợt chạy kiểm trước mùa có 9 hàng ISSUED ngày 29/11/2026 và 0 nhãn đã chấm: '
              '[sổ gốc](../data/prospective/daily_issue_log.csv), [scores](../data/prospective/scores.csv). '
              'Đây là kiểm vận hành, chưa có bằng chứng mô hình vượt persistence triển vọng. '
              '[Hướng dẫn tự đăng ký lịch](huong_dan_chay_du_bao_trien_vong.md); tác vụ chưa đăng ký.',
              '', '## Giới hạn và dữ liệu còn thiếu','',
              'Không có số liệu máy đo gốc của đơn vị vận hành; B2/B4 đã hủy vì không phản hồi sau nhiều lần gửi '
              '([tracker](data_requests_tracker.md)). Nhãn đỉnh bản tin không đại diện EC trung bình ngày hoặc hai phía cống. '
              'V1/V2 chỉ dựa trên hai mùa khô và đã xem holdout. Độ trễ lịch sử, múi giờ đăng bản tin và vintage covariate chưa được xác minh. '
              'Open-Meteo forecast/CMEMS anfc sống khác archive huấn luyện; nguồn từng đặc trưng được lưu trong sổ.',
              '', 'Chưa có EC MRC Mỹ Tho mới sau 2023 trong các series đã kiểm '
              '([Task 7](../outputs/operations/prospective_202612/mytho_new_ec.md)); chưa chấm mù mô hình tháng. '
              '[Khảo sát nguồn lân cận](nguon_ban_tin_man_cong_khai.md) phân biệt truy cập cổng với bảng đo được xác minh. '
              'Không thêm trạm mới vào protocol đông băng hoặc suy đoán tọa độ. Mô hình tháng và nội suy WebGIS giữ nguyên.',
              '', 'Báo cáo theo skill research-evidence-report tại `.claude/skills/research-evidence-report/SKILL.md`: '
              'đối chiếu số từ artifact, tách đo/nội suy/dự báo/cảnh báo, ghi kết quả và giới hạn có truy nguồn.']
    path=ROOT/'docs/research/ket_qua_lam_giau_du_lieu_va_du_bao_ngay_2026-11-29.md'
    path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(path)


if __name__=='__main__': main()
