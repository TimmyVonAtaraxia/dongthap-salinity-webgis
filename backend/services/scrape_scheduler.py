"""Built-in FastAPI background scheduler matching Tiền Giang bulletin hours (09:00 & 17:00 VN).

Runs inside the FastAPI lifespan when WEBGIS_SCHEDULER_ENABLED=true, executes a non-blocking
startup catch-up if the latest scheduled slot was missed while the machine was off, and records
every run (scheduled, startup catch-up, or manual) in an append-only JSONL log.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import threading
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from backend.paths import REPO_ROOT

logger = logging.getLogger('webgis.scheduler')

VN_TZ = ZoneInfo('Asia/Ho_Chi_Minh')
SCHEDULE_HOURS_VN = (9, 17)
DEFAULT_LOG_PATH = REPO_ROOT / 'data/live/scrape_runs.jsonl'

_LOG_LOCK = threading.Lock()
_TASK: asyncio.Task | None = None


def log_path() -> Path:
    override = os.environ.get('WEBGIS_SCRAPE_LOG_PATH')
    if override:
        return Path(override)
    live_override = os.environ.get('WEBGIS_EC_LIVE_FILE')
    if live_override:
        return Path(live_override).parent / 'scrape_runs.jsonl'
    return DEFAULT_LOG_PATH


def _stamp_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def next_run_vn(now_utc: datetime | None = None) -> datetime:
    """Return the next scheduled 09:00 or 17:00 Asia/Ho_Chi_Minh timestamp strictly after now_utc."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(VN_TZ)
    for hour in SCHEDULE_HOURS_VN:
        candidate = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate > now:
            return candidate
    tomorrow = now + timedelta(days=1)
    return tomorrow.replace(hour=SCHEDULE_HOURS_VN[0], minute=0, second=0, microsecond=0)


def most_recent_slot_vn(now_utc: datetime | None = None) -> datetime:
    """Return the most recent 09:00 or 17:00 Asia/Ho_Chi_Minh slot at or before now_utc."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(VN_TZ)
    for hour in reversed(SCHEDULE_HOURS_VN):
        candidate = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if candidate <= now:
            return candidate
    yesterday = now - timedelta(days=1)
    return yesterday.replace(hour=SCHEDULE_HOURS_VN[-1], minute=0, second=0, microsecond=0)


def append_run(record: dict) -> dict:
    """Append one run record to the JSONL log file."""
    path = log_path()
    with _LOG_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + '\n')
    return record


def read_recent_runs(limit: int = 10) -> list[dict]:
    """Read newest-first run records from the JSONL log."""
    path = log_path()
    if not path.is_file():
        return []
    records: list[dict] = []
    with _LOG_LOCK:
        try:
            lines = path.read_text(encoding='utf-8').splitlines()
        except OSError:
            return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    records.reverse()
    return records[:limit]


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def should_catch_up(now_utc: datetime | None = None) -> bool:
    """Return True if no successful run has completed since the most recent 09:00/17:00 VN slot."""
    now = now_utc or datetime.now(timezone.utc)
    slot_utc = most_recent_slot_vn(now).astimezone(timezone.utc)
    for rec in read_recent_runs(limit=50):
        if rec.get('status') == 'SUCCESS':
            finished = _parse_iso_utc(rec.get('finished_at_utc') or rec.get('started_at_utc'))
            if finished is not None and finished >= slot_utc:
                return False
            break
    from backend.services import live_bulletins
    try:
        latest_retrieved = _parse_iso_utc(live_bulletins.status().get('latest_retrieved_at_utc'))
        if latest_retrieved is not None and latest_retrieved >= slot_utc:
            return False
    except Exception:
        pass
    return True


def scheduler_status(now_utc: datetime | None = None) -> dict:
    """Summarize scheduler configuration, next run time, and recent run history."""
    now = now_utc or datetime.now(timezone.utc)
    nxt_vn = next_run_vn(now)
    recent = read_recent_runs(limit=10)
    return {
        'enabled': os.getenv('WEBGIS_SCHEDULER_ENABLED', '').lower() == 'true',
        'schedule_hours_vn': list(SCHEDULE_HOURS_VN),
        'schedule_label': '09:00 và 17:00 hằng ngày (giờ VN)',
        'next_run_at_vn': nxt_vn.isoformat(timespec='seconds'),
        'next_run_at_utc': _stamp_utc(nxt_vn),
        'last_run': recent[0] if recent else None,
        'recent_runs': recent,
    }


def run_once(trigger: str = 'SCHEDULED', actor: str = 'scheduler') -> dict:
    """Execute one bulletin scrape cycle and append the run outcome to scrape_runs.jsonl."""
    from backend.services import live_bulletins

    started = datetime.now(timezone.utc)
    record = {
        'trigger': trigger,
        'actor': actor,
        'started_at_utc': _stamp_utc(started),
        'started_at_vn': started.astimezone(VN_TZ).isoformat(timespec='seconds'),
        'status': 'FAILED',
        'fetched_articles': 0,
        'added_rows': 0,
        'new_dates': [],
        'error': None,
    }
    try:
        res = live_bulletins.sync_tiengiang(actor=actor, _record_log=False)
        record['status'] = 'SUCCESS'
        record['fetched_articles'] = int(res.get('fetched_articles') or 0)
        record['added_rows'] = int(res.get('added_rows') or 0)
        record['new_dates'] = list(res.get('new_dates') or [])
        if res.get('errors'):
            record['error'] = '; '.join(str(e.get('error') or e) for e in res['errors'])[:300]
    except Exception as exc:
        record['status'] = 'FAILED'
        record['error'] = str(exc)[:300]
        logger.warning('Scheduled bulletin scrape (%s) failed: %s', trigger, exc)
    finished = datetime.now(timezone.utc)
    record['finished_at_utc'] = _stamp_utc(finished)
    record['finished_at_vn'] = finished.astimezone(VN_TZ).isoformat(timespec='seconds')
    return append_run(record)


async def _scheduler_loop() -> None:
    try:
        await asyncio.sleep(12.0)
        if should_catch_up():
            logger.info('Running startup catch-up bulletin scrape...')
            await run_in_threadpool(run_once, 'STARTUP_CATCHUP', 'scheduler')
        while True:
            now = datetime.now(timezone.utc)
            target = next_run_vn(now).astimezone(timezone.utc)
            delay = max(1.0, (target - now).total_seconds())
            await asyncio.sleep(delay)
            await run_in_threadpool(run_once, 'SCHEDULED', 'scheduler')
    except asyncio.CancelledError:
        return


def start_scheduler() -> None:
    global _TASK
    if _TASK is not None and not _TASK.done():
        return
    _TASK = asyncio.create_task(_scheduler_loop(), name='tiengiang_scrape_scheduler')
    logger.info('Started Tiền Giang bulletin scheduler (09:00 & 17:00 Asia/Ho_Chi_Minh).')


async def stop_scheduler() -> None:
    global _TASK
    if _TASK is None:
        return
    task = _TASK
    _TASK = None
    if not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
