import asyncio
import hashlib
import json
import time

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from .calibration import CalibrationStore
from .connection_api import same_origin
from .gcode import optimize_gcode
from .three_mf import MAX_ENTRIES, ThreeMFError, decode_gcode, extract_plate, inspect_3mf, replace_plate

router = APIRouter()


async def read_upload(request, limit=None):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if limit and len(raw) > limit:
            raise HTTPException(413, f"Il file supera il limite di {limit//(1024*1024)} MiB")
    return bytes(raw)


@router.get("/api/gcode/limits")
def upload_limits(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        value = runtime.settings.gcode_max_upload_mib
    cap = value*1024*1024 if value else None
    return {"text_max_bytes":cap, "archive_max_bytes":cap, "archive_max_entries":MAX_ENTRIES}


def process_upload(raw, is_archive, plate_id, analysis_only, options):
    archive_info = None
    gcode = raw
    if is_archive:
        inventory = inspect_3mf(raw)
        gcode, archive_info = extract_plate(raw, plate_id)
        archive_info["plates"] = inventory["plates"]
    report, output = optimize_gcode(decode_gcode(gcode), **options)
    report["format"] = "3mf" if is_archive else "gcode"
    report["input_sha256"] = hashlib.sha256(raw).hexdigest()
    report["input_bytes"] = len(raw)
    report["download_filename"] = "p1s-optimized.gcode.3mf" if is_archive else "p1s-optimized.gcode"
    if analysis_only:
        report["download_available"], output = False, None
        report["warnings"].insert(0, "Esempio/modalità solo analisi: nessun file stampabile viene esportato.")
    if is_archive:
        archive_info["gcode_input_bytes"] = len(gcode)
        archive_info["gcode_output_bytes"] = report["output_bytes"]
        archive_info["modified_entries"] = []
        archive_info["md5_updated"] = False
        if output is not None:
            replacement = (b"\xef\xbb\xbf" if gcode.startswith(b"\xef\xbb\xbf") else b"") + output.encode("utf-8")
            archive_info["gcode_output_bytes"] = len(replacement)
            archive_info["gcode_output_sha256"] = hashlib.sha256(replacement).hexdigest()
            output, modified = replace_plate(raw, archive_info["plate_id"], replacement)
            archive_info["modified_entries"] = modified
            archive_info["md5_updated"] = any(name.lower().endswith(".gcode.md5") for name in modified)
        report["output_bytes"] = len(output) if output is not None else None
        report["archive"] = archive_info
        report["warnings"].append("Il pacchetto conserva modelli, anteprime, altri piatti e preset originali. Stime/statistiche dello slicer restano originali; se esegui un nuovo slicing, le modifiche G-code vengono sostituite.")
        if not archive_info["md5_present"]:
            report["warnings"].append("Il piatto non ha un file .gcode.md5: nessun sidecar è stato aggiunto al contenitore.")
    return report, output


@router.post("/api/gcode/plates")
async def archive_plates(request: Request, filename: str = Query(..., min_length=1, max_length=200)):
    same_origin(request)
    if not filename.lower().endswith(".3mf"):
        raise HTTPException(415, "L'elenco dei piatti richiede un file .3mf")
    with request.app.state.runtime.lock:
        cap = request.app.state.runtime.settings.gcode_max_upload_mib
    raw = await read_upload(request, cap*1024*1024)
    try:
        return await asyncio.to_thread(inspect_3mf, raw)
    except ThreeMFError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/api/gcode/analyze")
async def analyze(request: Request, filename: str = Query(..., min_length=1, max_length=200),
                  profile_id: int | None = Query(None, ge=1),
                  plate_id: int | None = Query(None, ge=1, le=9999),
                  travel_speed: float | None = Query(None, gt=0, le=500, allow_inf_nan=False),
                  cleanup: bool = True, use_flow_limit: bool = True, analysis_only: bool = False):
    same_origin(request)
    name = filename.replace("\\", "/").rsplit("/",1)[-1]
    is_archive = name.lower().endswith(".3mf")
    if not is_archive and not name.lower().endswith((".gcode", ".gco", ".gc")):
        raise HTTPException(415, "Carica G-code testuale oppure un .3mf già affettato da Bambu Studio/OrcaSlicer")
    with request.app.state.runtime.lock:
        configured_limit = request.app.state.runtime.settings.gcode_max_upload_mib
    raw = await read_upload(request, configured_limit*1024*1024)
    if not is_archive:
        try:
            decode_gcode(raw)
        except ThreeMFError as exc:
            raise HTTPException(415, str(exc)) from None
    runtime = request.app.state.runtime
    with runtime.lock:
        store = runtime.store
        profile = CalibrationStore(store).get(profile_id) if profile_id else None
        if profile_id and not profile:
            raise HTTPException(404, "Profilo filamento non trovato nella sorgente attiva")
    flow = profile["max_volumetric_speed"] if profile and use_flow_limit else None
    try:
        report, output = await asyncio.to_thread(process_upload, raw, is_archive, plate_id, analysis_only,
                                                {"travel_speed":travel_speed, "max_flow":flow,
                                                 "filament_diameter":profile["filament_diameter"] if profile else 1.75,
                                                 "cleanup":cleanup, "profile":profile})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    report["filename"] = name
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
def download(report_id: int, request: Request, gcode_only: bool = False):
    row = get_report(report_id, request, True)
    if row["output"] is None:
        raise HTTPException(409, "L'analisi ha bloccato l'esportazione di questo file")
    report = json.loads(row["report"])
    output = row["output"]
    is_archive = report.get("format") == "3mf"
    if is_archive and gcode_only:
        try:
            output, _ = extract_plate(output, report["archive"]["plate_id"])
        except ThreeMFError:
            raise HTTPException(409, "L'archivio memorizzato non è leggibile") from None
    packaged = is_archive and not gcode_only
    filename = "p1s-optimized.gcode.3mf" if packaged else "p1s-optimized.gcode"
    return Response(output, media_type="model/3mf" if packaged else "text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
