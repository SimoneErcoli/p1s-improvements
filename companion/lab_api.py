import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .calibration import CalibrationInput, CalibrationResult, CalibrationStore, FilamentProfile, ProfileUpdate, build_plan
from .connection_api import same_origin

router = APIRouter()


def require(value, message="Profilo non trovato"):
    if value is None:
        raise HTTPException(404, message)
    return value


@router.get("/api/filaments")
def profiles(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        return {"items": CalibrationStore(runtime.store).profiles()}


@router.post("/api/filaments")
def new_profile(payload: FilamentProfile, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        return CalibrationStore(runtime.store).create(payload.model_dump())


@router.put("/api/filaments/{profile_id}")
def edit_profile(profile_id: int, payload: ProfileUpdate, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        repo = CalibrationStore(runtime.store)
        require(repo.get(profile_id))
        try:
            return repo.update(profile_id, payload.revision, payload.model_dump(exclude={"revision"}))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None


@router.get("/api/filaments/{profile_id}")
def profile_detail(profile_id: int, request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        repo = CalibrationStore(runtime.store)
        return {"profile": require(repo.get(profile_id)), "runs": repo.runs(profile_id)}


@router.get("/api/filaments/{profile_id}/export")
def export_profile(profile_id: int, request: Request):
    data = profile_detail(profile_id, request)
    data["format"] = "p1s-companion-filament-v1"
    data["instructions"] = "Archivio Companion: trasferire manualmente i valori nel proprio preset slicer e il K nel controllo flow dynamics previsto. Non è un preset importabile direttamente nello slicer."
    return Response(json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="filamento-calibrato.json"'})


@router.post("/api/filaments/{profile_id}/calibrations")
def new_calibration(profile_id: int, payload: CalibrationInput, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        repo = CalibrationStore(runtime.store)
        profile = require(repo.get(profile_id))
        try:
            return repo.create_run(profile, build_plan(profile, payload))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None


@router.post("/api/calibrations/{run_id}/result")
def save_result(run_id: int, payload: CalibrationResult, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        repo = CalibrationStore(runtime.store)
        run = require(repo.run(run_id), "Sessione non trovata")
        try:
            return repo.complete(run, payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None


@router.post("/api/calibrations/{run_id}/apply")
def apply_result(run_id: int, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        repo = CalibrationStore(runtime.store)
        run = require(repo.run(run_id), "Sessione non trovata")
        try:
            return repo.apply(run)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
