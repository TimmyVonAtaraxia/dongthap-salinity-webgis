from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ProspectiveDocsTests(unittest.TestCase):
    def test_cancelled_requests_preserve_history(self):
        text = (ROOT / 'docs/data_requests_tracker.md').read_text(encoding='utf-8')
        for code in ('B2', 'B4'):
            line = next(line for line in text.splitlines() if line.startswith(f'| {code} |'))
            self.assertIn('Đã hủy — chủ dự án quyết định 29/11/2026, không phản hồi sau nhiều lần gửi', line)
        self.assertIn('Mẫu thư', text)
        self.assertIn('bản tin công khai thu theo ngày', text)
