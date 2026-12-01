from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ProspectiveDocsTests(unittest.TestCase):
    def test_handover_links_and_operational_commands(self):
        import re
        path=ROOT/'outputs/operations/prospective_202612/handover.md'
        self.assertTrue(path.exists(), 'Prospective handover missing')
        text=path.read_text(encoding='utf-8')
        self.assertIn('register_task.ps1',text)
        self.assertIn('Task 8',text)
        for target in re.findall(r'\]\(([^)]+)\)',text):
            if not target.startswith(('http://','https://')):
                self.assertTrue((path.parent/target.split('#')[0]).exists(),target)
    def test_evidence_report_has_resolvable_artifact_links(self):
        import re
        path=ROOT/'docs/research/ket_qua_lam_giau_du_lieu_va_du_bao_ngay_2026-11-29.md'
        self.assertTrue(path.exists(), 'Evidence report missing')
        for target in re.findall(r'\]\(([^)]+)\)',path.read_text(encoding='utf-8')):
            if not target.startswith(('https://','http://')):
                self.assertTrue((path.parent/target.split('#')[0]).exists(),target)
    def test_cancelled_requests_preserve_history(self):
        text = (ROOT / 'docs/research/data_requests_tracker.md').read_text(encoding='utf-8')
        for code in ('B2', 'B4'):
            line = next(line for line in text.splitlines() if line.startswith(f'| {code} |'))
            self.assertIn('Đã hủy — chủ dự án quyết định 29/11/2026, không phản hồi sau nhiều lần gửi', line)
        self.assertIn('Mẫu thư', text)
        self.assertIn('bản tin công khai thu theo ngày', text)
