"""Names typed with old fonts or damaged spacing are readable when shown."""
import json
import re
import unittest

from backend.domain.gate_names import clean_locality, clean_name
from backend.services.workspace import ROOT


class GateNameTests(unittest.TestCase):
    def test_old_fonts_are_decoded(self):
        for source, shown in {
            'Cống N¨m Th¶nh': 'Cống Năm Thảnh', 'Cống M\xadêi Cån': 'Cống Mười Cồn', 'Cèng §¸': 'Cống Đá', '¤ng Quy': 'Ông Quy',
            'Cống KhÐm TrÑt': 'Cống Khém Trẹt', 'Cống Út HiÒn': 'Cống Út Hiền', 'Cống Ba KhÝa': 'Cống Ba Khía',
            'Cống Tr.bôm phía K.Laùng Bieån': 'Cống trạm bơm phía kênh Láng Biển', 'Cống K. 6 EÙp K. Naêm': 'Cống kênh 6 Ép kênh Năm',
        }.items():
            self.assertEqual(clean_name(source), shown)

    def test_brackets_spacing_and_abbreviations(self):
        for source, shown in {
            '(Cống tròn bờ Đông kênh 3 Thước- ĐN Mười Ngon)': 'Cống tròn bờ Đông kênh 3 Thước - đường nước Mười Ngon',
            'Cống tròn kênh Lung Bông - Đường nước N4)': 'Cống tròn kênh Lung Bông - Đường nước N4',
            'Cống Hai Lùng ( Đìa Heo Nái)': 'Cống Hai Lùng (Đìa Heo Nái)', 'cống ngầm Ô8': 'Cống ngầm Ô8',
            '(CốngtrònbờTâykênhKhángChiến-đườngnước Ba Trung)': 'Cống tròn bờ Tây kênh Kháng Chiến - đường nước Ba Trung',
        }.items():
            self.assertEqual(clean_name(source), shown)

    def test_correct_names_do_not_change(self):
        for name in ('Cống Vàm Giồng', 'Cống Tuân Hoà', 'Cống Huế', 'Cống tròn Ø100 ông Hùng', 'Cống hở Ô2 (cống dã chiến)',
                     'Cống Thoại Yên', 'Cống Nguyễn Tấn Thành', 'C1', 'Rạch Giồng'):
            self.assertEqual(clean_name(name), name)

    def test_locality(self):
        self.assertEqual(clean_locality('Tân.K.Trung · HUYỆN LẤP VÒ'), 'Tân Khánh Trung · huyện Lấp Vò')
        self.assertEqual(clean_locality('Myõ Quí · HUYỆN THÁP MƯỜI'), 'Mỹ Quí · huyện Tháp Mười')
        self.assertEqual(clean_locality('Xã Đồng Sơn-huyện Gò Công Tây'), 'Xã Đồng Sơn · huyện Gò Công Tây')
        self.assertEqual(clean_locality('Chưa chọn địa bàn'), '')

    def test_whole_catalogue_has_no_old_font_left(self):
        gates = json.loads((ROOT / 'data/derived/gate_review_v1/gates.json').read_text(encoding='utf-8'))['gates']
        for gate in gates:
            name = clean_name(gate['name'])
            self.assertTrue(name)
            self.assertEqual(name, clean_name(name), gate['gate_id'])
            self.assertIsNone(re.search(r'[¸µ¶·¹¨¾»¼½©ª«¬®¤¥§\xadñöæåäëïøûü]', name + clean_locality(gate['locality']).replace(' · ', ' ')), name)
            self.assertEqual(name.count('('), name.count(')'), name)


if __name__ == '__main__':
    unittest.main()
