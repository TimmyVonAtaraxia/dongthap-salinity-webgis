import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import access_guard as guard  # noqa: E402

VN = timezone(timedelta(hours=7))


def vn(hour, minute):
    return datetime(2026, 12, 1, hour, minute, tzinfo=VN)


class ForbiddenWindowTest(unittest.TestCase):
    def test_window_edges(self):
        self.assertFalse(guard.in_forbidden_window(vn(8, 44)))
        self.assertTrue(guard.in_forbidden_window(vn(8, 45)))
        self.assertTrue(guard.in_forbidden_window(vn(9, 39)))
        self.assertFalse(guard.in_forbidden_window(vn(9, 45)))
        self.assertTrue(guard.in_forbidden_window(vn(16, 45)))
        self.assertFalse(guard.in_forbidden_window(vn(17, 45)))

    def test_utc_input_is_converted_to_vietnam_time(self):
        # 02:00 UTC is 09:00 in Asia/Ho_Chi_Minh.
        self.assertTrue(guard.in_forbidden_window(datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)))
        self.assertFalse(guard.in_forbidden_window(datetime(2026, 12, 1, 8, 45, tzinfo=timezone.utc)))

    def test_naive_time_is_rejected(self):
        with self.assertRaises(ValueError):
            guard.in_forbidden_window(datetime(2026, 12, 1, 9, 0))


class MainPathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.main = self.root / "TLCN"
        (self.main / "data").mkdir(parents=True)
        (self.root / "TLCN-acc" / "data").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_main_and_children_are_refused(self):
        self.assertTrue(guard.is_under_main(self.main, self.main))
        self.assertTrue(guard.is_under_main(self.main / "data" / "x.csv", self.main))

    def test_sibling_worktree_with_same_prefix_is_allowed(self):
        self.assertFalse(guard.is_under_main(self.root / "TLCN-acc" / "data", self.main))

    def test_dotdot_into_main_is_refused(self):
        self.assertTrue(guard.is_under_main(self.root / "TLCN-acc" / ".." / "TLCN" / "data", self.main))

    def test_link_into_main_is_refused(self):
        link = self.root / "TLCN-acc" / "data" / "via_link"
        try:
            os.symlink(self.main / "data", link, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.main / "data")],
                                  capture_output=True)
            if done.returncode != 0:
                self.skipTest("cannot create a symlink or junction here")
        self.assertTrue(guard.is_under_main(link / "file.csv", self.main))

    def test_check_paths_names_every_refused_path(self):
        with self.assertRaises(guard.AccessRefused) as caught:
            guard.check_paths([self.root / "TLCN-acc", self.main / "a", self.main / "b"], self.main)
        self.assertIn("a", str(caught.exception))
        self.assertIn("b", str(caught.exception))


class GitGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.main = self.root / "TLCN"
        (self.main / ".git" / "worktrees" / "acc").mkdir(parents=True)
        self.worktree = self.root / "TLCN-acc"
        self.worktree.mkdir()
        (self.worktree / ".git").write_text(f"gitdir: {self.main / '.git' / 'worktrees' / 'acc'}\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_worktree_git_dir_is_in_main(self):
        self.assertTrue(guard.is_under_main(guard.git_dir_of(self.worktree), self.main))

    def test_git_refused_in_window_and_allowed_outside(self):
        with self.assertRaises(guard.AccessRefused):
            guard.check_git(self.worktree, vn(16, 50), self.main)
        guard.check_git(self.worktree, vn(15, 0), self.main)

    def test_git_in_main_checkout_itself_is_refused(self):
        with self.assertRaises(guard.AccessRefused):
            guard.check_git(self.main, vn(15, 0), self.main)


class CommandLineTest(unittest.TestCase):
    def test_exit_code_two_for_main_path(self):
        script = Path(guard.__file__)
        done = subprocess.run([sys.executable, "-I", str(script), "--path", str(guard.MAIN_CHECKOUT / "data")],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("REFUSED", done.stderr)


if __name__ == "__main__":
    unittest.main()
