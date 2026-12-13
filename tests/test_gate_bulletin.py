import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.domain import gate_bulletin as gb
from backend.services import gate_bulletin as service
from backend.services.workspace import WorkspaceError

OLD = """<table>
<tr><td colspan="8">III. MỰC NƯỚC ĐỒNG PHÍA TÂY</td></tr>
<tr><td rowspan="2">Điểm đo</td><td colspan="4">Mực nước (m)</td><td colspan="2">Chênh lệch</td><td>Mưa (mm)</td></tr>
<tr><td colspan="2">7h00 10/1/2026</td><td colspan="2">Mực nước dao động</td></tr>
<tr><td colspan="8">* Dự án Đông Ba Rài:</td></tr>
<tr><td>Cống Mười Nén</td><td colspan="2">0,36</td><td colspan="2">-0,50 -:- 1,32</td><td colspan="2">tăng 0,74 m</td><td>-</td></tr>
<tr><td colspan="8">IV.&nbsp; MỰC NƯỚC ĐỒNG PHÍA ĐÔNG</td></tr>
<tr><td rowspan="4">Điểm đo</td><td>Mực nước</td><td>Chênh lệch</td><td>Độ mặn (g/l)</td><td>Mưa (mm)</td></tr>
<tr><td colspan="2">7h00 10/1/2026</td><td colspan="2">Mực nước dao động</td></tr>
<tr><td>Dự án Gò Công</td><td colspan="2"></td><td></td><td></td></tr>
<tr><td>- Xuân Hòa</td><td colspan="2">đang lấy</td><td colspan="2">0,55-:-1,37</td><td></td><td>0,00</td><td>-</td></tr>
<tr><td>- Rạch Băng</td><td colspan="2">0,43</td><td colspan="2"></td><td>giảm 0,02 m</td><td>0,10</td><td>-</td></tr>
<tr><td colspan="3">* Vận hành công trình ngày</td><td colspan="2">10/01/2026</td></tr>
<tr><td colspan="8">* Dự án Gò Công: Vận hành theo Kế hoạch: Cống Xuân Hòa, Rạch Chợ vận hành lấy nước. Vận hành khác Kế hoạch: Cống Gò Gừa, Bà Mụ vận hành xả nước (giải quyết ô nhiễm).</td></tr>
</table>"""

NEW = """<table>
<tr><td colspan="8">IV. MỰC NƯỚC ĐỒNG PHÍA ĐÔNG</td></tr>
<tr><td rowspan="4">Điểm đo</td><td colspan="3">Mực nước</td><td rowspan="4">Chênh lệch</td><td colspan="2">Độ mặn (g/l)</td><td rowspan="4">Mưa (mm)</td></tr>
<tr></tr>
<tr><td>7h00 10/12/2026</td><td colspan="2">Mực nước dao động</td><td>Tại cống, cầu</td><td>Cách cống 200m</td></tr>
<tr></tr>
<tr><td colspan="8">Dự án Gò Công</td></tr>
<tr><td>- Vàm Kênh</td><td>0,41</td><td colspan="2"></td><td>tương đương</td><td>0,60</td><td>0,50</td><td>-</td></tr>
<tr><td>- Cống&nbsp; 862 (Nam)</td><td>0,51</td><td colspan="2"></td><td>tương đương</td><td>0,00</td><td></td><td>-</td></tr>
<tr><td>- Số 3 (ST)</td><td>0,47</td><td colspan="2">0,45-:-0,47</td><td>tương đương</td><td>0,00</td><td>0,00</td><td>1,5</td></tr>
<tr><td>- Bảo Định</td><td>đang xả</td><td colspan="2">-0,53 -:- 1,08</td><td></td><td>0,00</td><td>0,00</td><td>-</td></tr>
</table>"""


class GateBulletinParseTests(unittest.TestCase):
    def test_old_single_salinity_column(self):
        readings, operations = gb.parse_bulletin(OLD)
        by = {r['point_name']: r for r in readings}
        self.assertEqual(set(by), {'Cống Mười Nén', 'Xuân Hòa', 'Rạch Băng'})
        west = by['Cống Mười Nén']
        self.assertEqual((west['section'], west['project'], west['observed_date']), ('WEST', 'Dự án Đông Ba Rài', '2026-01-10'))
        self.assertEqual((west['water_level_m'], west['range_min_m'], west['range_max_m'], west['change_m']), (0.36, -0.5, 1.32, 0.74))
        self.assertIsNone(west['salinity_gate_g_l'])
        x = by['Xuân Hòa']
        self.assertEqual((x['gate_status'], x['water_level_m'], x['salinity_gate_g_l'], x['salinity_200m_g_l']), ('TAKING_WATER', None, 0.0, None))
        self.assertEqual((by['Rạch Băng']['salinity_gate_g_l'], by['Rạch Băng']['change_m']), (0.1, -0.02))
        self.assertEqual(x['salinity_columns'], 1)

    def test_new_two_salinity_columns(self):
        readings, _ = gb.parse_bulletin(NEW)
        by = {r['point_name']: r for r in readings}
        self.assertEqual((by['Vàm Kênh']['salinity_gate_g_l'], by['Vàm Kênh']['salinity_200m_g_l'], by['Vàm Kênh']['change_m']), (0.6, 0.5, 0.0))
        self.assertEqual((by['Cống 862 (Nam)']['salinity_gate_g_l'], by['Cống 862 (Nam)']['salinity_200m_g_l']), (0.0, None))
        self.assertEqual((by['Số 3 (ST)']['rain_mm'], by['Số 3 (ST)']['range_min_m']), (1.5, 0.45))
        self.assertEqual(by['Bảo Định']['gate_status'], 'DRAINING')
        self.assertTrue(all(r['observed_date'] == '2026-12-10' and r['salinity_columns'] == 2 for r in readings))

    def test_operations_are_split_per_gate(self):
        _, operations = gb.parse_bulletin(OLD)
        got = {(o['gate_name'], o['action'], o['planned']) for o in operations}
        self.assertIn(('Xuân Hòa', 'TAKING_WATER', True), got)
        self.assertIn(('Rạch Chợ', 'TAKING_WATER', True), got)
        self.assertIn(('Gò Gừa', 'DRAINING', False), got)
        self.assertTrue(all(o['operation_date'] == '2026-01-10' and o['area'] == 'Dự án Gò Công' for o in operations))

    def test_name_key_matches_catalogue_spelling(self):
        self.assertEqual(gb.name_key('Số 3 (ST)'), gb.name_key('Số 3 Sông Tra'))
        self.assertEqual(gb.name_key('- Cống  862 (Nam)'), gb.name_key('Cống 862 (Nam)'))
        self.assertEqual(gb.name_key('Cống Xuân Hòa'), gb.name_key('Xuân Hòa'))
        self.assertEqual(gb.name_key('Cống Âu Nguyễn Tấn Thành'), gb.name_key('Cống âu Nguyễn Tấn Thành'))

    def test_match_gates_reports_ambiguity(self):
        gates = [{'gate_id': 'A', 'name': 'Cống Vàm Tháp'}, {'gate_id': 'B', 'name': 'Cống Vàm Tháp'}, {'gate_id': 'C', 'name': 'Xuân Hòa'}]
        self.assertEqual(gb.match_gates('Xuân Hòa', gates), ('MATCHED', ['C']))
        self.assertEqual(gb.match_gates('Vàm Tháp', gates), ('AMBIGUOUS', ['A', 'B']))
        self.assertEqual(gb.match_gates('Cầu Tân Thành', gates), ('NO_MATCH', []))

    def test_date_from_earlier_section_and_header_noise(self):
        html = """<table>
<tr><td colspan="8">II. ĐỘ MẶN TRÊN SÔNG</td></tr>
<tr><td>Điểm đo</td><td>7h00 15/4/2026</td></tr>
<tr><td colspan="8">III. MỰC NƯỚC ĐỒNG PHÍA TÂY</td></tr>
<tr><td>Đ iểm đo</td><td>a</td><td>b</td><td>c</td><td>d</td></tr>
<tr><td>Cống Cái Lá</td><td>-0,79</td><td>-0,9 -:- 0,4</td><td>giảm 0,1 m</td><td>-</td></tr>
<tr><td colspan="8">IV. MỰC NƯỚC ĐỒNG PHÍA ĐÔNG</td></tr>
<tr><td>Dự án Bảo Định</td><td>-</td><td></td><td></td><td></td><td>-</td></tr>
<tr><td>- Gò Cát</td><td>0,77</td><td>0,31 -:- 1,17</td><td></td><td>0,00</td><td>-</td></tr>
<tr><td colspan="3">* Vận hành công trình ngày</td><td></td></tr>
<tr><td colspan="8">* Khu vực Bảo Định: Vận hành theo kế hoạch: cống Gò Cát vận hành lấy nước.</td></tr>
</table>"""
        readings, operations = gb.parse_bulletin(html)
        self.assertEqual([r['point_name'] for r in readings], ['Cống Cái Lá', 'Gò Cát'])
        self.assertTrue(all(r['observed_date'] == '2026-04-15' for r in readings))
        self.assertEqual(readings[1]['project'], 'Dự án Bảo Định')
        self.assertEqual(operations[0]['operation_date'], '2026-04-15')


class GateBulletinStoreTests(unittest.TestCase):
    def store(self, tamper=False):
        folder = Path(tempfile.mkdtemp())
        files = {
            'readings.csv': 'report_id,observed_date,section,project,point_name,point_key,water_level_m,gate_status,level_text,range_min_m,'
                            'range_max_m,change_m,change_text,salinity_gate_g_l,salinity_200m_g_l,salinity_columns,rain_mm,source_url,source_file\n'
                            '1,2026-12-09,EAST,P,Vàm Kênh,vàm kênh,0.4,,"0,4",,,0.0,,0.5,,1,,u,f\n'
                            '2,2026-12-10,EAST,P,Vàm Kênh,vàm kênh,,DRAINING,đang xả,,,,,0.6,0.5,2,1.5,u,f\n'
                            '2,2026-12-10,EAST,P,Gò Cát,gò cát,0.7,,"0,7",,,,,0.0,0.0,2,,u,f\n',
            'operations.csv': 'report_id,operation_date,area,gate_name,point_key,action,planned,sentence,source_url\n'
                              '2,2026-12-10,P,Vàm Kênh,vàm kênh,DRAINING,False,s,u\n',
            'points.csv': 'point_key,point_name,section,project,match_status,gate_ids,first,last,readings,salinity_readings\n'
                          'vàm kênh,Vàm Kênh,EAST,P,MATCHED,G1,2026-12-09,2026-12-10,2,2\ngò cát,Gò Cát,EAST,P,MATCHED,G2,2026-12-10,2026-12-10,1,1\n',
        }
        for name, text in files.items():
            (folder / name).write_text(text, encoding='utf-8')
        sha = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in files}
        if tamper:
            sha['readings.csv'] = '0' * 64
        (folder / 'manifest.json').write_text(json.dumps({'dataset': 'd', 'built_at_utc': 't', 'sha256': sha}), encoding='utf-8')
        return patch.dict(os.environ, {'WEBGIS_GATE_BULLETIN_DIR': str(folder)})

    def test_only_points_matched_to_the_gate_newest_first(self):
        with self.store():
            out = service.for_gate('G1', 'Cống Vàm Kênh', days=7)
        self.assertEqual([r['observed_date'] for r in out['readings']], ['2026-12-10', '2026-12-09'])
        self.assertEqual(out['readings'][0]['salinity_gate_g_l'], 0.6)
        self.assertEqual((out['total_readings'], out['total_operations'], out['ambiguous']), (2, 1, False))
        self.assertFalse(out['operations'][0]['planned'])
        self.assertEqual(out['points'][0]['readings'], 2)

    def test_checksum_mismatch_refuses(self):
        with self.store(tamper=True), self.assertRaises(WorkspaceError):
            service.for_gate('G1')


class GateBulletinBackendTests(unittest.TestCase):
    PG = {'points': [{'point_name': 'Vàm Kênh', 'section': 'EAST', 'project': 'P', 'match_status': 'AMBIGUOUS', 'first': '2026-12-01',
                      'last': '2026-12-10', 'readings': 9, 'salinity_readings': 9}],
          'readings': [], 'total_readings': 9, 'operations': [], 'total_operations': 0}

    def test_postgres_mode_reads_the_warehouse_with_caller_scope(self):
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}):
            os.environ.pop('WEBGIS_GATE_BULLETIN_DIR', None)
            with patch.object(service.gate_bulletin_warehouse, 'for_gate', return_value=dict(self.PG)) as read:
                out = service.for_gate('G1', 'Cống Vàm Kênh', 7, internal=True)
        read.assert_called_once_with('G1', ['vàm kênh'], 7, True)
        self.assertEqual((out['backend'], out['total_readings'], out['ambiguous']), ('POSTGRESQL_RLS', 9, True))

    def test_missing_tables_fall_back_to_the_checked_file(self):
        with GateBulletinStoreTests().store():
            folder = Path(os.environ['WEBGIS_GATE_BULLETIN_DIR'])
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), patch.object(service, '_directory', return_value=folder):
            os.environ.pop('WEBGIS_GATE_BULLETIN_DIR', None)
            with patch.object(service.gate_bulletin_warehouse, 'for_gate',
                              side_effect=service.gate_bulletin_warehouse.GateBulletinUnavailable('UndefinedTable')) as read:
                out = service.for_gate('G1', 'Cống Vàm Kênh', 7)
        read.assert_called_once()
        self.assertEqual((out['backend'], out['total_readings']), ('FILE', 2))


if __name__ == '__main__':
    unittest.main()
