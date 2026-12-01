"""Preflight guard for work outside the main checkout (owner decision 01/12/2026, section 2).

Rules it enforces, each testable:

* No path may resolve into the main checkout D:\\Study\\TLCN. Junctions, symbolic links and ``..`` are
  resolved first, so an indirect path is refused like a direct one. Sibling worktrees such as
  D:\\Study\\TLCN-acc are not inside the main checkout.
* Git commands in a worktree read the shared repository D:\\Study\\TLCN\\.git. That is an indirect
  dependency on the main checkout, so git is refused inside the two forbidden windows
  08:45-09:45 and 16:45-17:45 (Asia/Ho_Chi_Minh, UTC+7, no daylight saving).

Command line (exit code 0 = allowed, 2 = refused; nothing is read from the checked paths):

    python -I scripts/ops/access_guard.py --path data/external --path outputs
    python -I scripts/ops/access_guard.py --git --worktree .
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

MAIN_CHECKOUT = Path(r"D:\Study\TLCN")
VN_TZ = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")
FORBIDDEN_WINDOWS = ((time(8, 45), time(9, 45)), (time(16, 45), time(17, 45)))


class AccessRefused(RuntimeError):
    """Raised when a preflight rule refuses an access."""


def local_now(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(VN_TZ)


def in_forbidden_window(now: datetime | None = None) -> bool:
    """True inside [08:45, 09:45) or [16:45, 17:45) Asia/Ho_Chi_Minh."""
    clock = local_now(now).time()
    return any(start <= clock < end for start, end in FORBIDDEN_WINDOWS)


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def is_under_main(path, main: Path = MAIN_CHECKOUT) -> bool:
    """True when the path, after resolving links and '..', is the main checkout or inside it."""
    target, root = _norm(Path(path)), _norm(main)
    return target == root or target.startswith(root.rstrip("\\/") + os.sep)


def git_dir_of(worktree) -> Path | None:
    """The git directory a worktree uses (reads only the worktree's own .git file)."""
    dot_git = Path(worktree) / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():
        text = dot_git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            return Path(text.split(":", 1)[1].strip())
    return None


def check_paths(paths, main: Path = MAIN_CHECKOUT) -> None:
    refused = [str(p) for p in paths if is_under_main(p, main)]
    if refused:
        raise AccessRefused("Path resolves into the main checkout, refused: " + "; ".join(refused))


def check_git(worktree, now: datetime | None = None, main: Path = MAIN_CHECKOUT) -> None:
    """Refuse git in a forbidden window when the worktree's git directory lives in the main checkout."""
    if is_under_main(worktree, main):
        raise AccessRefused(f"Worktree {worktree} is the main checkout")
    git_dir = git_dir_of(worktree)
    if git_dir is not None and is_under_main(git_dir, main) and in_forbidden_window(now):
        raise AccessRefused(f"Git directory {git_dir} is in the main checkout and "
                            f"{local_now(now):%H:%M} Asia/Ho_Chi_Minh is inside a forbidden window")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--path", action="append", default=[], help="Path that the next step will read or write.")
    parser.add_argument("--git", action="store_true", help="The next step runs git in --worktree.")
    parser.add_argument("--worktree", default=".", help="Worktree for --git (default: current directory).")
    args = parser.parse_args(argv)
    try:
        check_paths(args.path)
        if args.git:
            check_git(args.worktree)
    except AccessRefused as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2
    print(f"ALLOWED at {local_now():%Y-%m-%d %H:%M} Asia/Ho_Chi_Minh")
    return 0


if __name__ == "__main__":
    sys.exit(main())
