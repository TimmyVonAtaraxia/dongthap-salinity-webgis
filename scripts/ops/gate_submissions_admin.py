"""Backup, verify and retention purge of citizen submissions. Purge reports only unless --apply is given.

  python scripts/ops/gate_submissions_admin.py backup <destination-folder>
  python scripts/ops/gate_submissions_admin.py verify <backup-folder>
  python scripts/ops/gate_submissions_admin.py purge [--apply]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.services import gate_submissions as service  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['backup', 'verify', 'purge'])
    parser.add_argument('path', nargs='?')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.command != 'purge' and not args.path:
        parser.error('path is required')
    if args.command == 'backup':
        target, check = service.backup(args.path)
        print(target)
        print(json.dumps(check))
    elif args.command == 'verify':
        check = service.verify_backup(args.path)
        print(json.dumps(check))
        raise SystemExit(1 if check['mismatched'] else 0)
    else:
        print(json.dumps(dict(service.purge(apply=args.apply), applied=args.apply)))


if __name__ == '__main__':
    main()
