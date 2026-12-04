"""Read the checksum-verified recursive candidate. Never run inference in an HTTP request."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from zoneinfo import ZoneInfo

from backend.services import research_forecast
from backend.services.workspace import WorkspaceError


def today():
    return datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date()


def read():
    folder = research_forecast._delivery_dir()
    try:
        pointer = json.loads((folder / 'latest_calendar.json').read_text(encoding='utf-8'))
        if not pointer['run_id'].isalnum():
            raise ValueError('Invalid run ID')
        raw = (folder / 'candidates' / pointer['run_id'] / 'calendar.json').read_bytes()
        if hashlib.sha256(raw).hexdigest() != pointer['sha256']:
            raise ValueError('Checksum mismatch')
        data = json.loads(raw)
        if data['issue_date'] != today().isoformat() or datetime.fromisoformat(data['computed_at']) > datetime.now(timezone.utc):
            return None  # never relabel yesterday's issue as today's D+7
        return data
    except FileNotFoundError:
        return None
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, 'Không đọc được gói dự báo ngày đã kiểm checksum.') from exc


def dates():
    return [(today() + timedelta(days=i)).isoformat() for i in range(1, 8)]


def values(day, kind, model, config='M1'):
    data = read()
    records = [r for r in (data or {}).get('records', []) if
               (r['valid_date'], r['target_type'], r['model_name'], r['feature_config']) == (day, kind, model, config)]
    metadata = dict(status=data['status'] if records else 'NOT_ISSUED',
                    computed_at=(data or {}).get('computed_at'),
                    rule_validation=(data or {}).get('rule_validation'),
                    nature=(data or {}).get('nature'),
                    actual_lead_days=(datetime.fromisoformat(day).date() - today()).days,
                    reference_dates=sorted({r['reference_date'] for r in records}))
    return {r['station_id']: r['predicted_value'] / 0.0064 for r in records}, metadata
