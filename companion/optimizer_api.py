import asyncio
import hashlib
import json
import time

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from .calibration import CalibrationStore
from .connection_api import same_origin
from .gcode import optimize_gcode

router = APIRouter()
MAX_UPLOAD = 8 * 1024 * 1024


@router.post("/api/gcode/analyze")
async def analyze(request: Request, filename: str = Query(..., min_length=1, max_length=200),
                  profile_id: int | None = Query(None, ge=1),
                  travel_speed: float | None = Query(None, gt=0, le=500, allow_inf_nan=False),
                  cleanup: bool = True, use_flow_limit: bool = True, analysis_only: bool = False):
    same_origin(request)
    name = filename.replace("\\", "/").rsplit("/",1)[-1]
    if not name.lower().endswith((".gcode", ".gco", ".gc")):
        raise HTTPException(415, "Carica G-code testuale già generato dallo slicer. I contenitori .3mf e il G-code binario non sono supportati")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "Il file supera il limite di 8 MiB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(415, "Il file deve essere G-code testuale UTF-8/ASCII") from None
    if "\0" in text or raw.startswith(b"PK"):
        raise HTTPException(415, "File binario o archivio non supportato")
    runtime = request.app.state.runtime
    with runtime.lock:
        store = runtime.store
        profile = CalibrationStore(store).get(profile_id) if profile_id else None
        if profile_id and not profile:
            raise HTTPException(404, "Profilo filamento non trovato nella sorgente attiva")
    flow = profile["max_volumetric_speed"] if profile and use_flow_limit else None
    try:
        report, output = await asyncio.to_thread(optimize_gcode, text, travel_speed=travel_speed, max_flow=flow,
                                                filament_diameter=profile["filament_diameter"] if profile else 1.75,
                                                cleanup=cleanup, profile=profile)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    report["input_sha256"] = hashlib.sha256(raw).hexdigest()
    report["input_bytes"] = len(raw)
    report["filename"] = name
    if analysis_only:
        report["download_available"], output = False, None
        report["warnings"].insert(0, "Esempio/modalità solo analisi: nessun file stampabile viene esportato.")
    if use_flow_limit and not flow:
        report["warnings"].insert(0, "Nessun limite volumetrico applicato: seleziona un profilo con portata massima registrata.")
    with store.connect() as db:
        key = db.execute("INSERT INTO gcode_reports(scope,created_at,filename,report,output) VALUES(?,?,?,?,?)",
                         (store.scope, time.time(), name, json.dumps(report), output)).lastrowid
    return {"id": key, **report}


@router.get("/api/gcode")
def reports(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock, runtime.store.connect() as db:
        rows = db.execute("SELECT id,created_at,filename,report FROM gcode_reports WHERE scope=? ORDER BY id DESC LIMIT 20", (runtime.store.scope,)).fetchall()
        return {"items": [{"id":r["id"],"created_at":r["created_at"],"filename":r["filename"],
                           "change_count":json.loads(r["report"])["change_count"]} for r in rows]}


def get_report(report_id, request, include_output=False):
    runtime = request.app.state.runtime
    fields = "id,created_at,filename,report,output" if include_output else "id,created_at,filename,report"
    with runtime.lock, runtime.store.connect() as db:
        row = db.execute(f"SELECT {fields} FROM gcode_reports WHERE scope=? AND id=?", (runtime.store.scope,report_id)).fetchone()
        if not row:
            raise HTTPException(404, "Analisi non trovata")
        return dict(row)


@router.get("/api/gcode/{report_id}")
def report_detail(report_id: int, request: Request):
    row = get_report(report_id, request)
    return {"id":row["id"],"created_at":row["created_at"], **json.loads(row["report"])}


@router.get("/api/gcode/{report_id}/download")
def download(report_id: int, request: Request):
    row = get_report(report_id, request, True)
    if row["output"] is None:
        raise HTTPException(409, "L'analisi ha bloccato l'esportazione di questo file")
    return Response(row["output"], media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="p1s-optimized.gcode"'})
