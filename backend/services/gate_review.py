"""Three-group map layer for irrigation structures, and the checks that apply a review decision file.

Groups follow reviewed decisions only. A research score never turns a structure green or red.
"""
import csv
import hashlib
import io
import json
import os
from pathlib import Path

from backend.domain.gate_names import clean_locality, clean_name
from backend.services.workspace import ROOT, WorkspaceError

DEFAULT_DIR = ROOT / 'data/derived/gate_review_v1'
OWNER_VALUES = ('APPROVE', 'REJECT', 'HOLD', 'REQUEST_MORE_EVIDENCE')
FROZEN_COLUMNS = ('current_status', 'current_lat', 'current_lon', 'proposed_lat', 'proposed_lon', 'proposed_decision',
                  'evidence_id')


def _directory():
    return Path(os.getenv('WEBGIS_GATE_REVIEW_DIR') or DEFAULT_DIR)


def _load():
    directory = _directory()
    try:
        body = (directory / 'gates.json').read_bytes()
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        if hashlib.sha256(body).hexdigest() != manifest['sha256']:
            raise ValueError('checksum mismatch')
        return json.loads(body), directory
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, 'Gói đối soát công trình chưa có hoặc sai checksum.') from exc


def _decisions(directory):
    try:
        return json.loads((directory / 'owner_decisions.json').read_text(encoding='utf-8'))['gates']
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, 'Tệp quyết định công trình không đọc được.') from exc


def group_of(gate, owner):
    """VERIFIED (green) / REVIEW (yellow) / REJECTED (red). Only an owner APPROVE or REJECT moves a record."""
    if owner:
        decision, proposed = owner['owner_decision'], gate['proposed_decision']
        if decision == 'APPROVE' and proposed == 'APPROVE_VERIFIED':
            return 'VERIFIED'
        # rejecting a coordinate is not rejecting the structure: the record stays under review
        if decision == 'APPROVE' and proposed == 'REJECT_RECORD':
            return 'REJECTED'
        if decision == 'REJECT' and proposed in ('APPROVE_VERIFIED', 'APPROVE_RESEARCH_DISPLAY'):
            return 'REVIEW'
    return 'REVIEW'


def catalogue(internal=False):
    data, directory = _load()
    owner = _decisions(directory)
    items, counts = [], {'VERIFIED': 0, 'REVIEW': 0, 'REJECTED': 0}
    for gate in data['gates']:
        decision = owner.get(gate['gate_id'])
        group = group_of(gate, decision)
        counts[group] += 1
        rejected_location = gate['placeholder'] or bool(decision and decision['owner_decision'] == 'APPROVE'
                                                        and gate['proposed_decision'] == 'REJECT_LOCATION')
        location_rejected = group == 'REJECTED' or rejected_location
        refused = bool(decision) and decision['owner_decision'] == 'REJECT'
        # a position whose reuse terms are not confirmed is withheld from visitors; identity stays listed
        hidden = not internal and gate.get('publication') == 'UNCONFIRMED'
        if hidden:
            gate = {**gate, 'lat': None, 'lon': None, 'position_withheld': True,
                    'evidence': 'Tọa độ chưa công bố: quyền sử dụng của tài liệu nguồn chưa được xác nhận.'}
        shown = {'name': clean_name(gate.get('name') or ''), 'locality': clean_locality(gate.get('locality'))}
        if shown['name'] != (gate.get('name') or ''):
            shown['name_source'] = gate['name']
        items.append({**gate, **shown, 'group': group, 'owner_decision': decision['owner_decision'] if decision else None,
                      'location_rejected': rejected_location,
                      # A placeholder or a rejected point is only ever offered to the reconciliation view.
                      'show_by_default': gate['lat'] is not None and not location_rejected and not refused})
    return {'package': data['package'], 'counts': counts, 'total': len(items),
            'with_coordinate': sum(i['lat'] is not None and not i['placeholder'] for i in items),
            'without_coordinate': sum(i['lat'] is None and not i.get('position_withheld') for i in items),
            'placeholder': sum(i['placeholder'] for i in items), 'gates': items,
            'position_withheld': sum(i.get('position_withheld', False) for i in items),
            'note': 'Danh sách là hồ sơ ứng viên, chưa phải số cống đã xác minh. Nhóm màu chỉ đổi theo quyết định của '
                    'owner. Vị trí đã duyệt không chứng minh liên thông thủy lực hay trạng thái đóng mở.'}


def gate_name(gate_id):
    """Name as written in the source, the key used to match the bulletin."""
    data, _ = _load()
    return next((g['name'] for g in data['gates'] if g['gate_id'] == gate_id), None)


def check_decision_file(content, manifest):
    """Validate an owner-filled CSV against the package it was generated from. Returns (accepted, errors)."""
    rows = list(csv.DictReader(io.StringIO(content.lstrip('﻿'))))
    accepted, errors, seen = {}, [], set()
    for line, row in enumerate(rows, start=2):
        code = (row.get('gate_id') or '').strip()
        decision = (row.get('owner_decision') or '').strip().upper()
        if not decision:
            continue
        reference = manifest['rows'].get(code)
        if reference is None:
            errors.append(f'Dòng {line}: mã {code!r} không có trong gói.')
        elif code in seen:
            errors.append(f'Dòng {line}: mã {code} lặp lại.')
        elif decision not in OWNER_VALUES:
            errors.append(f'Dòng {line}: owner_decision phải là {", ".join(OWNER_VALUES)}.')
        else:
            changed = [c for c in FROZEN_COLUMNS if not _same(row.get(c, ''), reference[c])]
            if changed:
                errors.append(f'Dòng {line}: {code} đã đổi so với gói ({", ".join(changed)}).')
            else:
                accepted[code] = {'owner_decision': decision, 'owner_note': (row.get('owner_note') or '').strip(),
                                  'proposed_decision': reference['proposed_decision']}
        seen.add(code)
    return accepted, errors


def _same(left, right):
    """Excel may rewrite 10.300000 as 10.3; compare numbers as numbers."""
    left, right = str(left).strip(), str(right).strip()
    if left == right:
        return True
    try:
        return abs(float(left) - float(right)) < 5e-7
    except ValueError:
        return False
