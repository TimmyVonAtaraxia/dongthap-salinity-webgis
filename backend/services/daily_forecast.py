"""Read-only daily EC inference, separate from the monthly model registry."""

from datetime import date, timedelta
import math
import os

from fastapi import HTTPException
import pandas as pd

from backend.domain import daily_ec

NAMES = {"RACH_MUONG": "Rạch Mương", "VAM_KENH": "Vàm Kênh", "VAM_GIONG": "Vàm Giồng"}
ISSUE_LOG = daily_ec.ROOT / 'data/prospective/daily_issue_log.csv'
ISSUE_SCORES = daily_ec.ROOT / 'data/prospective/scores.csv'


def issue_store_mode():
    """files (default): read the CSV source of truth. postgres: read the copy in schema prospective (migration 53).
    No fallback between the two: a failing store answers 503."""
    mode = os.getenv('WEBGIS_PROSPECTIVE_STORE', 'files').lower()
    if mode not in ('files', 'postgres'):
        raise HTTPException(503, 'WEBGIS_PROSPECTIVE_STORE phải là files hoặc postgres.')
    return mode


def _issue_rows_from_postgres():
    from backend import database
    from scripts.prospective.run_daily_cycle import row_hash
    with database.read_connection() as conn:
        rows = [dict(r['raw_row']) for r in conn.execute(
            "SELECT raw_row FROM prospective.issue WHERE track = 'V2' ORDER BY line_no").fetchall()]
        scores = [dict(r['raw_row']) for r in conn.execute(
            "SELECT raw_row FROM prospective.v_score_latest WHERE track = 'V2' AND score_file = 'scores'").fetchall()]
    previous = ''
    for row in rows:  # same chain check as verify_log, on the database copy
        if row['prev_row_sha256'] != previous or row_hash(row) != row['row_sha256']:
            raise ValueError('Issue log hash chain broken in prospective.issue')
        previous = row['row_sha256']
    return rows, scores


def _issue_rows():
    if issue_store_mode() == 'postgres':
        return _issue_rows_from_postgres()
    from scripts.prospective.run_daily_cycle import verify_log
    from scripts.live.collect_live import read_rows
    return verify_log(ISSUE_LOG), read_rows(ISSUE_SCORES)


def prospective_issues(station=None, start=None, end=None):
    if station is not None and station not in NAMES:
        raise HTTPException(404, 'Trạm không có trong protocol triển vọng.')
    if start: iso_day(start)
    if end: iso_day(end)
    if start and end and start > end: raise HTTPException(422, 'Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.')
    try:
        rows, score_rows = _issue_rows()
        scores = {r['issue_id']: r for r in score_rows}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, 'Không xác minh được sổ dự báo triển vọng.') from exc
    items = []
    for row in rows:
        if station and row['station'] != station: continue
        if start and row['issue_date'] < start: continue
        if end and row['issue_date'] > end: continue
        item = dict(row)
        score = scores.get(row['issue_id'], {})
        for key in ('ec_mS_m', 'persistence_ec_mS_m', 'ec_age_days'):
            item[key] = float(item[key]) if item.get(key) else None
        for key in ('observed_ec_mS_m', 'abs_error', 'persistence_abs_error'):
            item[key] = float(score[key]) if score.get(key) else None
        item['eligible'] = score.get('eligible', '').lower() == 'true'
        item['label_status'] = score.get('label_status', '')
        item['h'] = int(item['h'])
        items.append(item)
    return {'items': sorted(items, key=lambda r: (r['issue_date'], r['h']), reverse=True)}


def prospective_summary(station=None):
    items = prospective_issues(station)['items']
    rows = [r for r in items if r['eligible'] and r['status'] == 'ISSUED'
            and r['label_status'] not in ('PENDING', 'PARTIAL')]
    n = len(rows)
    return {'n': n, 'mae_mS_m': sum(r['abs_error'] for r in rows) / n if n else None,
            'n_partial': sum(r['label_status'] == 'PARTIAL' for r in items),
            'n_pending': sum(r['label_status'] == 'PENDING' for r in items),
            'persistence_mae_mS_m': sum(r['persistence_abs_error'] for r in rows) / n if n else None,
            'sample_unit': 'station × horizon × target_date',
            'limitation': 'chưa đủ mẫu để kết luận' if n < 30 else None}


def model_for(station):
    if station not in NAMES:
        raise HTTPException(404, "Trạm dự báo EC ngày chưa có trong danh mục.")
    try:
        return daily_ec.load_daily_model(station)
    except (OSError, KeyError, ValueError) as exc:
        raise HTTPException(503, "Không xác minh được mô hình EC ngày.") from exc


def iso_day(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError
        return day
    except ValueError as exc:
        raise HTTPException(422, "Ngày phải theo dạng YYYY-MM-DD.") from exc


def catalog():
    items = []
    for station, name in NAMES.items():
        _, manifest = model_for(station)
        items.append({"station": station, "name_vi": name, **{
            key: manifest[key] for key in ("horizons", "gate", "feature_order", "train_period",
                                           "holdout_period", "role", "protocol", "selected_model")},
                      "selection_limitation": manifest.get("selection_limitation"),
                      "max_ec_age_days": 7,
        })
    return {"items": items}


def observations(station: str, start: str, end: str):
    if station not in NAMES:
        raise HTTPException(404, "Trạm dự báo EC ngày chưa có trong danh mục.")
    if iso_day(start) > iso_day(end):
        raise HTTPException(422, "Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.")
    try:
        frame = pd.read_csv(daily_ec.EC_FILE, keep_default_na=False)
    except OSError as exc:
        raise HTTPException(503, "Chưa đọc được dữ liệu EC ngày.") from exc
    items = frame[frame.station.eq(station) & frame.observation_date.between(start, end)]
    return {"station": station, "items": items.to_dict("records")}


def predict(station: str, issue_date: str, h: int, as_of_utc=None):
    issue = iso_day(issue_date)
    models, manifest = model_for(station)
    if h not in daily_ec.HORIZONS:
        raise HTTPException(422, "Tầm dự báo phải là 1, 3 hoặc 7 ngày.")
    try:
        kwargs = {} if as_of_utc is None else {"as_of_utc": as_of_utc}
        inputs = daily_ec.build_features(station, issue_date, h, manifest.get("feature_version", "v1"), **kwargs)
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(503, "Không đọc được dữ liệu đầu vào dự báo ngày.") from exc
    features = {key: inputs.get(key) for key in manifest["feature_order"]}
    # Fresh EC is mandatory even when the selected model needs no EC feature.
    ec_missing = [name for name in ("ec_last_published", "ec_age_days")
                  if inputs.get(name) is None or not math.isfinite(inputs[name])]
    if ec_missing:
        raise HTTPException(422, {"message": "Thiếu EC đã công bố theo ngày phát hành.", "missing_features": ec_missing})
    if inputs["ec_age_days"] > 7:
        raise HTTPException(422, f"EC công bố gần nhất đã cũ {inputs['ec_age_days']:g} ngày")
    selected = manifest["selected_model"]
    selected = selected[str(h)] if isinstance(selected, dict) else selected
    required = manifest.get("required_features_by_h", {}).get(str(h), manifest["feature_order"])
    missing = [name for name in required if features.get(name) is None or not math.isfinite(features[name])]
    fallback_reason = None
    if missing:
        fallback_reason = f"Mô hình {selected} thiếu đặc trưng: {', '.join(missing)}. Dùng persistence với EC không quá 7 ngày."
        selected = "persistence"
    target_date = (issue + timedelta(days=h)).isoformat()
    if selected == "persistence":
        estimated = features["ec_last_published"]
    elif selected == "climatology":
        estimated = float(daily_ec.climatology(models[h], pd.Series([target_date]))[0])
    else:
        estimated = float(models[h].predict(pd.DataFrame([features], columns=manifest["feature_order"]))[0])
    if not math.isfinite(estimated):
        raise HTTPException(503, "Mô hình không trả kết quả hữu hạn.")
    return {"station": station, "issue_date": issue_date, "target_date": target_date,
            "h": h, "ec_mS_m": max(0, estimated), "model": selected,
            "gate_status": manifest["gate"]["status"], "features": features,
            "missing_features": missing, "fallback_reason": fallback_reason,
            "selection_limitation": manifest.get("selection_limitation"), "protocol": manifest["protocol"]}
