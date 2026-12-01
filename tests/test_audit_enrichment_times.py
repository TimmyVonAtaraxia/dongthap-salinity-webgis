import unittest

from scripts.audit.audit_enrichment_times_20261129 import audit_time, page_evidence


class TimeAuditTests(unittest.TestCase):
    def test_same_calendar_date_is_ok(self):
        self.assertEqual(audit_time("2025-03-03", "2025-03-03 09:46:00")[1], "OK")

    def test_available_before_observation_is_flagged(self):
        self.assertEqual(audit_time("2025-03-05", "2025-03-03")[0:2],
                         (-2, "AVAILABLE_BEFORE_OBSERVATION"))

    def test_missing_observation(self):
        self.assertEqual(audit_time("", "2025-03-03")[1], "OBSERVATION_TIME_MISSING")

    def test_corrects_year_using_period_end_in_body(self):
        html = ("<title>Thông báo mặn ngày 05/03/2024</title>"
                "<table><tr><td>Từ 12 giờ ngày 04/03/2025 đến 12 giờ ngày "
                "05/03/2025</td></tr></table>")
        evidence = page_evidence(html)
        self.assertEqual(audit_time("2024-03-05", "2025-03-05", evidence),
                         (365, "YEAR_SUSPECT", "2025-03-05"))

    def test_late_repost_with_matching_year_is_not_changed(self):
        evidence = page_evidence("<title>Thông báo mặn ngày 01/01/2024</title>")
        self.assertEqual(audit_time("2024-01-01", "2025-02-04", evidence),
                         (400, "REPOSTED_LATE", ""))

    def test_late_notice_without_html_is_left_for_review(self):
        self.assertEqual(audit_time("2024-03-05", "2025-03-05"),
                         (365, "YEAR_SUSPECT", ""))
