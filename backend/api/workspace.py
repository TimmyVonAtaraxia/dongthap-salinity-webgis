"""HTTP adapters for workspace browsing, archived estimates and dossier review."""
import csv
import io
import json
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from backend.services import workspace, forecasts, gates, spatial_simulation
from backend.api.multivariate import router as multivariate_router
from backend.api.dss_storage import router as dss_storage_router
from backend.api.station_research import internal_access, router as station_research_router
from backend.services.station_research import data_freshness, withhold_daily_frame
from backend.domain import publication, publication_legacy
from backend.auth.current_user import require_role
from backend.auth.roles import Role
from datetime import date

core_router = APIRouter()
router = APIRouter()
router.include_router(multivariate_router)
router.include_router(dss_storage_router)
router.include_router(station_research_router)


@router.get('/data-freshness')
def public_data_freshness():
    """Time and coverage of the newest scraped reading; the open map asks again every 10 minutes."""
    return data_freshness()

core_router.add_api_route('/summary', workspace.summary, methods=['GET'])
staff_only = [Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR))]


@core_router.get('/stations')
def public_stations(internal: bool = Depends(internal_access)):
    result = workspace.stations()
    return result if internal or publication.PUBLIC_WATER_READINGS else publication_legacy.metadata_only(result)


@core_router.get('/stations/{site_code}/observations')
def public_observations(site_code: str, date_from: date | None = None, date_to: date | None = None,
                        internal: bool = Depends(internal_access)):
    result = workspace.observations(site_code, date_from, date_to)
    if not internal and not publication.PUBLIC_WATER_READINGS:
        result = dict(result, items=[], total=0, withheld_rows=result['total'], values_withheld=True,
                      publication_note=publication_legacy.REASON)
    return result


core_router.add_api_route('/experiments/{experiment_id}', workspace.experiment, methods=['GET'], dependencies=staff_only)
core_router.add_api_route('/experiments/{experiment_id}/next-forecast', forecasts.next_forecast, methods=['GET'], dependencies=staff_only)
core_router.add_api_route('/boundaries', workspace.boundaries, methods=['GET'])
core_router.add_api_route('/communes', workspace.communes, methods=['GET'])
core_router.add_api_route('/gates', workspace.gates, methods=['GET'])
core_router.add_api_route('/database-gates', workspace.database_gates, methods=['GET'])
core_router.add_api_route('/future-forecast', forecasts.monthly_estimates, methods=['GET'], dependencies=staff_only)
core_router.add_api_route('/monthly-estimates', forecasts.monthly_estimates, methods=['GET'], dependencies=staff_only)


@core_router.get('/simulation/corridor')
def simulation_corridor():
    return spatial_simulation.simulation_corridor()


TIMELINE_UNUSED = ('weather_by_station', 'boundary_provenance')


@core_router.get('/simulation/timeline')
def simulation_timeline(internal: bool = Depends(internal_access)):
    result = spatial_simulation.simulation_timeline()
    # evidence kept by the service, not read by the page: three quarters of the payload
    result['items'] = [{key: value for key, value in item.items() if key not in TIMELINE_UNUSED} for item in result['items']]
    if internal:
        return result
    result = publication_legacy.metadata_only(result)
    for item in result.get('items', []):
        item['values_withheld'] = True
    return result


@core_router.get('/simulation/frame')
def simulation_frame(
    year_month: Annotated[str, Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')],
    open_below_ec: Annotated[float, Query(ge=0, allow_inf_nan=False)] = 120.0,
    close_above_ec: Annotated[float, Query(gt=0, allow_inf_nan=False)] = 150.0,
    internal: bool = Depends(internal_access),
):
    result = spatial_simulation.simulation_frame(year_month, open_below_ec, close_above_ec)
    return result if internal else publication_legacy.monthly_frame(result)


@core_router.get('/simulation/daily-dates')
def simulation_daily_dates(
    observation_type: Annotated[str | None, Query(max_length=32)] = None,
    anchor_policy: Annotated[str | None, Query(max_length=16)] = None,
    label_rule: Annotated[str | None, Query(max_length=16)] = None,
):
    return spatial_simulation.simulation_daily_dates(observation_type, anchor_policy, label_rule)


@core_router.get('/simulation/raster-points')
def simulation_raster_points(year_month: Annotated[str, Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')]):
    return spatial_simulation.simulation_raster_points(year_month)


@core_router.get('/simulation/daily-frame')
def simulation_daily_frame(
    date: Annotated[str, Query(pattern=r'^\d{4}-\d{2}-\d{2}$')],
    open_below_ec: Annotated[float, Query(ge=0, allow_inf_nan=False)] = 120.0,
    close_above_ec: Annotated[float, Query(gt=0, allow_inf_nan=False)] = 150.0,
    observation_type: Annotated[str | None, Query(max_length=32)] = None,
    anchor_policy: Annotated[str | None, Query(max_length=16)] = None,
    label_rule: Annotated[str | None, Query(max_length=16)] = None,
    internal: bool = Depends(internal_access),
):
    frame = spatial_simulation.simulation_daily_frame(date, open_below_ec, close_above_ec,
                                                      observation_type, anchor_policy, label_rule)
    # the daily layer is built from bulletins whose redistribution rights are not established
    return frame if internal or publication.PUBLIC_WATER_READINGS else withhold_daily_frame(frame)


@core_router.get('/database-gates/{gate_code}/candidate-stations')
def candidate_stations(
    gate_code: str,
    radius_km: Annotated[float, Query(gt=0, le=200)] = 50,
):
    return workspace.candidate_stations(gate_code, radius_km)


@core_router.get('/gate-template/{kind}')
def gate_template(
    kind: str,
    gate_code: Annotated[str | None, Query(max_length=64)] = None,
):
    return workspace.gate_template(kind, gate_code)


@core_router.post('/gate-evaluation')
async def gate_evaluation(request: Request):
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 262144:
            raise HTTPException(413, detail='Gate dossier exceeds 256 KiB.')
        chunks.append(chunk)
    try:
        def invalid_constant(value):
            raise ValueError('Non-finite JSON number.')
        payload = json.loads(b''.join(chunks), parse_constant=invalid_constant)
        policy, data = payload['policy'], payload['input']
        if not isinstance(policy, dict) or not isinstance(data, dict):
            raise ValueError('Object required.')
        return gates.review_dossier(policy, data)
    except (
        ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError
    ) as exc:
        raise HTTPException(
            422, detail='Expected a JSON object with policy and input objects.'
        ) from exc


@core_router.get('/monthly-estimates/export', dependencies=staff_only)
def export_estimates(station: str | None = None):
    result = forecasts.monthly_estimates(station)
    stream = io.StringIO(newline='')
    fields = list(dict.fromkeys(list(result['items'][0]) + [
        'data_kind', 'unit', 'live_forecast_available', 'gate_decision_eligible'
    ]))
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    for row in result['items']:
        writer.writerow(
            dict(row, **{field: result[field] for field in fields if field not in row})
        )
    return Response(
        stream.getvalue(),
        media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="monthly-ec-estimates.csv"'},
    )


@core_router.get('/artifacts/{experiment_id}/{filename}', dependencies=staff_only)
def artifact(experiment_id: str, filename: str):
    return FileResponse(
        workspace.artifact_path(experiment_id, filename),
        filename=experiment_id + '_' + filename,
    )


@core_router.get('/gate-source')
def gate_source():
    return FileResponse(
        workspace.ROOT / 'data/raw/spatial/gates/dongthap_gate_catalog_2025.pdf',
        media_type='application/pdf',
    )


@core_router.get('/canonical-registry')
def canonical_registry():
    path = workspace.ROOT / 'config/canonical_data_registry.json'
    if not path.is_file():
        raise HTTPException(503, 'Chưa có tệp cấu hình nguồn dữ liệu chuẩn.')
    payload = json.loads(path.read_text(encoding='utf-8'))
    pointer_rel = payload.get('active_canonical', {}).get('daily_model_pointer', {}).get('path')
    if pointer_rel:
        pointer_path = workspace.ROOT / pointer_rel
        if pointer_path.is_file():
            pointer = json.loads(pointer_path.read_text(encoding='utf-8'))
            payload['active_canonical']['daily_model_pointer']['active_run_id'] = pointer.get('run_id')
            payload['active_canonical']['daily_model_pointer']['manifest_sha256'] = pointer.get('sha256')
    return payload


router.include_router(core_router)
