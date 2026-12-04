"""Publication filtering for the old MRC/RIA2 monthly read paths.

Both sources lack a recorded redistribution grant. Metadata/positions remain browsable;
observed salinity and products directly derived from it stay with authorized staff.
"""
import copy

REASON = 'Giá trị MRC/RIA2 và dẫn xuất chưa có căn cứ tái phân phối; danh mục và vị trí vẫn công khai.'


def metadata_only(payload):
    def redact(value):
        if isinstance(value, list):
            return [redact(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {}
        for key, item in value.items():
            lower = key.lower()
            configuration = lower.startswith(('open_below', 'close_at', 'close_above', 'threshold', 'cap_ec'))
            if not configuration and ('ec_' in lower or '_ec' in lower or 'salinity_g' in lower) and isinstance(item, (int, float)):
                out[key] = None
            elif key in ('predictions', 'isohaline_boundaries'):
                out[key] = []
            else:
                out[key] = redact(item)
        return out
    result = redact(copy.deepcopy(payload))
    result.update(values_withheld=True, publication_note=REASON)
    return result


def monthly_frame(payload):
    result = metadata_only(payload)
    result['boundary_conditions'] = []
    for gate in result.get('gates', []):
        gate.update(simulated_gate_state=None, advisory=None, gate_advisory=None,
                    ec_status='NO_ESTIMATE', ec_status_reason='VALUES_WITHHELD', ec_status_reason_vi=REASON)
    for piece in result.get('river_segments', []):
        props = piece.get('properties', piece)
        props.update(status='WITHHELD', ec_mS_m=None)
    return result
