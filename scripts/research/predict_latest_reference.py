"""Research candidate using the latest observed reference day, computed now (never retro-issued).

The model horizon is counted from the observation reference day, while actual lead days are
counted from computation. Only strictly future target dates are kept. This lagged-reference
delivery rule is a research candidate, not the registered current-day issuance protocol.
Writes private candidate files only; never writes the issue ledger, registry or database.
"""
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import issue_research_forecast as pipeline

pd, np = pipeline.pd, pipeline.np
STATUS = 'CANDIDATE_LAGGED_REFERENCE'


def write_profile_and_report(dest, payload):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt
    from matplotlib.font_manager import FontProperties
    font = FontProperties(fname=str(ROOT / 'frontend/public/fonts/BeVietnamPro-Regular.ttf'))
    dates = sorted({s['valid_date'] for s in payload['segments']})
    if dates:
        figure, axes = plt.subplots(1, len(dates), figsize=(11,4.6), sharey=True, squeeze=False)
        for ax, date in zip(axes[0], dates):
            for segment in [s for s in payload['segments'] if s['valid_date'] == date]:
                span = segment['length_km']
                x = np.linspace(0,span,101)
                a,b = segment['values']
                y = a + (b-a)*x/span
                ax.plot(x,y,label=segment['model_name'],linewidth=2.2)
                ax.scatter([0,span],[a,b],s=25)
            ax.set_title('Ngày đích ' + date,fontproperties=font)
            ax.set_xlabel('Km từ neo Vàm Kênh về Long Hải',fontproperties=font)
            ax.grid(alpha=.2); ax.legend()
            ax.set_ylim(bottom=0)
        axes[0,0].set_ylabel('Độ mặn dự báo nghiên cứu (g/L)',fontproperties=font)
        figure.suptitle('Nội suy tuyến tính giữa hai neo dự báo · 10,34 km',fontproperties=font,fontsize=14)
        figure.text(.5,.025,'Số đo gốc 04/12/2026 · tính ngày 05/12/2026 · ứng viên nghiên cứu, chưa kiểm định quy tắc trễ · không dùng vận hành',
                    ha='center',fontproperties=font,fontsize=8)
        figure.tight_layout(rect=(0,.08,1,.92))
        figure.savefig(dest/'interpolation_profile.png',dpi=170)
        plt.close(figure)
    rows=['# Dự báo từ số liệu mới nhất — ứng viên nghiên cứu','',
          f'Thời điểm tính thật: {payload["computed_at"]}. Không ghi vào sổ phát hành chính thức.',
          '', 'Mô hình giữ nguyên M1 đã huấn luyện và kiểm replay. Đầu vào tham chiếu ngày 04/12; mô hình h=3/7 cho ngày đích 07/12 và 11/12. Tính vào 05/12 nên lead thực tế là 2/6 ngày; không gọi là D+3/D+7 từ thời điểm phát hành hiện tại.',
          '', '| Trạm | Ngày đích | RF (g/L) | MLP (g/L) |', '|---|---|---:|---:|']
    for station in sorted({r['station_id'] for r in payload['records']}):
        for date in sorted({r['valid_date'] for r in payload['records'] if r['station_id']==station}):
            cells={r['model_name']:r for r in payload['records'] if r['station_id']==station and r['valid_date']==date}
            rows.append(f'| {next(iter(cells.values()))["station_name"]} | {date} | {cells["RF"]["predicted_value"]:.3f} | {cells["MLP"]["predicted_value"]:.3f} |')
    rows += ['', 'Vàm Kênh–Long Hải có cùng hệ sông, cùng nhãn h07 và đường nghiên cứu đã lưu. Miền nội suy dài 10,34 km; bốn tổ hợp ngày đích × họ mô hình dùng cùng một đoạn vật lý. Các trạm chưa rõ tuyến không được dùng làm neo.',
             '', 'MLP có một số đầu ra bị cắt về 0 theo quy tắc mô hình gốc. Đó là kết quả mô hình, không phải chứng cứ nước ngọt hay an toàn. Chênh lệch RF–MLP lớn cần được trình bày, không chọn mô hình chỉ theo kết quả nhìn thấy ở đây.',
             '', 'Quy tắc tham chiếu lùi một ngày là ứng viên tích hợp mới, chưa kiểm định độc lập cho độ trễ đó. Không đổi protocol hoặc kết quả test đã khóa. Giá trị còn giữ INTERNAL vì quyền tái phân phối số liệu và dẫn xuất bản tin chưa được xác nhận.',
             '', '![Profile nội suy](interpolation_profile.png)']
    (dest/'report.md').write_text('\n'.join(rows),encoding='utf-8')


def main():
    pipeline.base.OUT = pipeline.DEST / 'driver_cache'
    upstream, tides, coast = pipeline.base.drivers()
    snapshot = pipeline.station_research.snapshot()
    captured = datetime.now(timezone.utc)
    table = pd.concat([pipeline.audit.targets(), pipeline.live_targets(captured)], ignore_index=True)
    table = table.drop_duplicates(['station_id', 'target_type', 'date'], keep='last')
    computed = datetime.now(timezone.utc)
    today = pd.Timestamp(str(computed.astimezone(pipeline.VN).date())).as_unit('ns')
    table = table[table.date <= today]
    models = {}
    for path in (pipeline.DEST / 'artifacts').glob('*.json'):
        m = json.loads(path.read_text(encoding='utf-8'))
        models[(m['target_type'], m['feature_config'], m['model_name'])] = m
    provenance, records, excluded = {}, [], []
    for kind in ('h07', 'peak2', 'morning'):
        own_kind = table[table.target_type == kind]
        series = {u: dict(zip(g.date, g.value)) for u, g in own_kind.groupby('station_id')}
        meta = {u: snapshot['stations'][u] for u in series}
        for unit, values in series.items():
            reference = max(values)
            age = int((today - reference).days)
            # This diagnostic only checks the most recent day; no unvalidated long stale history.
            if age > 1:
                excluded.append(dict(station_id=unit, target_type=kind, reason='REFERENCE_OLDER_THAN_ONE_DAY', age_days=age))
                continue
            if str(reference.date()) not in provenance:
                provenance[str(reference.date())] = pipeline.current_live_drivers(reference, captured, upstream)
            s, system, mouth, proxy, spatial, features, _ = pipeline.station_inputs(
                unit, values, series, meta, reference, kind, upstream, coast)
            for model_h in pipeline.base.HORIZONS:
                target = reference + pd.Timedelta(days=model_h)
                if target <= today:
                    continue
                f = pipeline.horizon_inputs(features, mouth, kind, target, model_h, tides)
                missing = pipeline.missing_inputs(f, spatial)
                config = pipeline.choose_config(features, missing)
                for family in ('RF', 'MLP'):
                    artifact = models.get((kind, config, family))
                    if not config or not artifact or not artifact['replay_verified']:
                        excluded.append(dict(station_id=unit, target_type=kind, model_horizon=model_h,
                                             reason='NO_VERIFIED_CONFIGURATION', missing_by_config=missing))
                        continue
                    value = pipeline.predict_artifact(artifact, f)
                    records.append(dict(station_id=unit, station_name=s['name'], target_type=kind,
                        computed_at=computed.isoformat(), issue_time=None, reference_date=str(reference.date()),
                        reference_age_days=age, valid_date=str(target.date()), model_horizon=model_h,
                        forecast_horizon=int((target - today).days), model_name=family,
                        model_version=artifact['version'], feature_config=config, predicted_value=value, unit='g/L',
                        forecast_status=STATUS, publication_status='INTERNAL', operational_use=False,
                        rule_validation='NOT_INDEPENDENTLY_VALIDATED_LAGGED_REFERENCE', river_system=system,
                        regional_proxy=proxy, input_available_at={c:captured.isoformat() for c in artifact['feature_schema']}))
    segments = pipeline.interpolate(records, snapshot, eligible_status=STATUS)
    run_id = computed.strftime('%Y%m%dT%H%M%S%fZ')
    dest = pipeline.DEST / 'candidates' / run_id
    dest.mkdir(parents=True, exist_ok=False)
    payload = dict(status=STATUS, computed_at=computed.isoformat(), issue_ledger_written=False,
        note='Model horizons are relative to reference_date. forecast_horizon is the actual calendar lead from computation. Not a retro-issued forecast.',
        counts=dict(stations=len({r['station_id'] for r in records}), predictions=len(records), segments=len(segments)),
        records=records, segments=segments, excluded=excluded, live_driver_provenance=provenance,
        input_live_sha256=pipeline.sha(ROOT / 'data/live/ec_live_2026_27.csv'))
    path = dest / 'candidate.json'
    path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    with (dest / 'predictions.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        fields = [k for k in records[0] if k != 'input_available_at'] if records else ['station_id','forecast_status']
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader(); writer.writerows(records)
    write_profile_and_report(dest, payload)
    (dest / 'manifest.json').write_text(json.dumps({'files': {p.name: pipeline.sha(p) for p in dest.iterdir() if p.is_file()}}, indent=2), encoding='utf-8')
    (pipeline.DEST / 'latest_candidate.json').write_text(json.dumps({'run_id':run_id,'sha256':pipeline.sha(path)}), encoding='utf-8')
    print(json.dumps(dict(folder=str(dest), **payload['counts'])), flush=True)


if __name__ == '__main__':
    main()
