"""Station list of Appendix 4 ('Danh muc tram do man') of Tra Vinh decision 1508/QD-UBND (06/10/2023), transcribed by eye from the scanned pages 13-16
(rendered with PyMuPDF). The appendix gives names, place descriptions, frequency, status and operator. It gives NO coordinates and no station codes.
Rows 15, 16, 23, 24 and 36 were read from the page thumbnails and the bottom of pages, the others at 110 dpi.
Run: python -X utf8 scripts/data_acquisition/qd1508_stations.py"""
import csv
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / 'data/staging/direct_20261203/qd1508_salinity_stations.csv'
KTTV, TINH = 'Trạm KTTV Quốc gia', 'Đài KTTV tỉnh'
CTY, STNMT = 'Công ty TNHH MTV QLKT công trình thủy lợi Trà Vinh', 'Sở Tài nguyên và Môi trường'
DRY = 'mùa khô, mỗi obs cách nhau 2 giờ'
HOUR = 'theo giờ'
# no, name, place, river stated in the appendix, frequency, operator
ROWS = [
    (1, 'Trà Vinh', 'xã Long Đức, TP Trà Vinh', 'Cổ Chiên', DRY, KTTV), (2, 'Hưng Mỹ', 'xã Hưng Mỹ, H. Châu Thành', 'Cổ Chiên', DRY, KTTV),
    (3, 'Cầu Quan', 'TT Cầu Quan, H. Tiểu Cần', 'Sông Hậu', DRY, KTTV), (4, 'Trà Kha', 'xã Định An, H. Trà Cú', 'Sông Hậu', DRY, KTTV),
    (5, 'Láng Thé', 'xã Đại Phước, H. Càng Long', 'Cổ Chiên', DRY, TINH), (6, 'Đức Mỹ', 'xã Đức Mỹ, H. Càng Long', 'Cổ Chiên', DRY, TINH),
    (7, 'Đường Đức', 'xã Ninh Thới, H. Cầu Kè', 'Sông Hậu', DRY, TINH), (8, 'Long Toàn', 'xã Long Toàn, TX Duyên Hải', 'Sông Long Toàn', DRY, TINH),
    (9, 'Vàm Trà Vinh', 'xã Long Đức, TP Trà Vinh', '', HOUR, CTY), (10, 'Láng Thé', 'xã Đại Phước, H. Càng Long', '', HOUR, CTY),
    (11, 'Bắc Trang', 'xã An Quảng Hữu, H. Trà Cú', '', HOUR, CTY), (12, 'Cầu Quan', 'TT Cầu Quan, H. Tiểu Cần', '', HOUR, CTY),
    (13, 'Kênh 3/2', 'xã Ngãi Hùng, H. Tiểu Cần', '', HOUR, CTY), (14, 'Láng Thé nội đồng', 'xã Đại Phước, H. Càng Long', 'nội đồng', HOUR, CTY),
    (15, 'Cái Hóp', 'xã Đức Mỹ, H. Càng Long', '', HOUR, CTY), (16, 'Cái Hóp nội đồng', 'xã Đức Mỹ, H. Càng Long', 'nội đồng', HOUR, CTY),
    (17, 'Cần Chông nội đồng', 'xã Tân Hòa, H. Tiểu Cần', 'nội đồng', HOUR, CTY), (18, 'Vàm Đường Đức', 'xã Ninh Thới, H. Cầu Kè', '', HOUR, CTY),
    (19, 'Bông Bót', 'xã An Phú Tân, H. Cầu Kè', '', HOUR, CTY), (20, 'Bông Bót nội đồng', 'xã An Phú Tân, H. Cầu Kè', 'nội đồng', HOUR, CTY),
    (21, 'Vàm Tân Dinh', 'xã An Phú Tân, H. Cầu Kè', '', HOUR, CTY), (22, 'Tân Dinh nội đồng', 'xã An Phú Tân, H. Cầu Kè', 'nội đồng', HOUR, CTY),
    (23, 'Tân An', 'xã Tân An, H. Càng Long', '', HOUR, STNMT), (24, 'Cái Hóp', 'xã Đức Mỹ, H. Càng Long', '', HOUR, STNMT),
    (25, 'Song Lộc', 'xã Song Lộc, H. Châu Thành', '', HOUR, STNMT), (26, 'Hưng Mỹ', 'xã Hưng Mỹ, H. Châu Thành', '', HOUR, STNMT),
    (27, 'Long Hòa', 'xã Long Hòa, H. Châu Thành', '', HOUR, STNMT), (28, 'Trà Cú', 'xã Lưu Nghiệp Anh, H. Trà Cú', '', HOUR, STNMT),
    (29, 'Hiệp Mỹ', 'xã Hiệp Mỹ Tây, H. Cầu Ngang', '', HOUR, STNMT), (30, 'Bong Bót', 'xã An Phú Tân, H. Cầu Kè', '', HOUR, STNMT),
    (31, 'Ninh Thới', 'xã Ninh Thới, H. Cầu Kè', '', HOUR, STNMT), (32, 'Rạch Vàm Cỏ', 'xã Long Vĩnh, H. Duyên Hải', '', HOUR, STNMT),
    (33, 'Phước Thiện', 'xã Đông Hải, H. Duyên Hải', '', HOUR, STNMT), (34, 'Long Toàn', 'Phường 1, TX Duyên Hải', '', HOUR, STNMT),
    (35, 'Thâu Râu', 'xã Hiệp Thạnh, TX Duyên Hải', '', HOUR, STNMT), (36, 'Láng Nước', 'xã Trường Long Hòa, TX Duyên Hải', '', HOUR, STNMT),
]


def main():
    with OUT.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['no', 'name', 'place_text', 'river_in_appendix', 'quantity', 'frequency', 'status', 'operator', 'coordinates', 'station_code', 'source', 'source_page'])
        for no, name, place, river, freq, op in ROWS:
            w.writerow([no, name, place, river, 'độ mặn', freq, 'hiện có (đánh dấu cột "Hiện có", 10/2023)', op, 'không có trong văn bản', '', 'QĐ 1508/QĐ-UBND Trà Vinh, Phụ lục 4', 13 if no <= 8 else 14 if no <= 16 else 15 if no <= 24 else 16])
    print(len(ROWS), 'stations;', sum(1 for r in ROWS if r[3] and r[3] != 'nội đồng'), 'with a river stated;', sum(1 for r in ROWS if r[3] == 'nội đồng'), 'inland')


if __name__ == '__main__':
    main()
