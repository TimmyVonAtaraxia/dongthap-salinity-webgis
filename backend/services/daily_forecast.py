"""Read-only daily EC inference, separate from the monthly model registry."""

from datetime import date, timedelta
import math

from fastapi import HTTPException
import pandas as pd

from backend.domain import daily_ec

NAMES = {"RACH_MUONG": "Rạch Mương", "VAM_KENH": "Vàm Kênh", "VAM_GIONG": "Vàm Giồng"}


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


def predict(station: str, issue_date: str, h: int):
    issue = iso_day(issue_date)
    models, manifest = model_for(station)
    if h not in daily_ec.HORIZONS:
        raise HTTPException(422, "Tầm dự báo phải là 1, 3 hoặc 7 ngày.")
    try:
        inputs = daily_ec.build_features(station, issue_date, h, manifest.get("feature_version", "v1"))
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(503, "Không đọc được dữ liệu đầu vào dự báo ngày.") from exc
    features = {key: inputs.get(key) for key in manifest["feature_order"]}
    selected = manifest["selected_model"]
    selected = selected[str(h)] if isinstance(selected, dict) else selected
    required = manifest.get("required_features_by_h", {}).get(str(h), manifest["feature_order"])
    missing = [name for name in required if features.get(name) is None or not math.isfinite(features[name])]
    if missing:
        raise HTTPException(422, {"message": "Thiếu dữ liệu đầu vào theo ngày phát hành.", "missing_features": missing})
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
            "missing_features": [], "protocol": manifest["protocol"]}
