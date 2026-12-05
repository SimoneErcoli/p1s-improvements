import csv
import io
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from .connection_api import same_origin
from .camera import mjpeg_frames

router = APIRouter()


def history_filters(state: str | None = Query(None, pattern="^(PREPARE|RUNNING|PAUSE|SLICING|FINISH|FAILED|UNKNOWN)$"),
                    from_ts: float | None = Query(None, ge=0, le=40_000_000_000, allow_inf_nan=False),
                    to_ts: float | None = Query(None, ge=0, le=40_000_000_000, allow_inf_nan=False),
                    q: str | None = Query(None, max_length=120)):
    if from_ts is not None and to_ts is not None and from_ts >= to_ts:
        raise HTTPException(422, "La data finale deve essere successiva alla data iniziale")
    return {"state": state, "from_ts": from_ts, "to_ts": to_ts, "q": q}


def csv_text(value):
    text = str(value)
    # Prevent spreadsheet formula evaluation, including whitespace-prefixed formulas.
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text


def csv_jobs(store, filters):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    yield "\ufeff"
    writer.writerow(["ID", "Nome", "Stato", "Prima osservazione UTC", "Ultima osservazione UTC", "Fine UTC", "Durata osservata secondi", "Avanzamento %", "Codice errore"])
    yield stream.getvalue()
    stream.seek(0)
    stream.truncate(0)
    def iso(value):
        return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else ""
    for job in store.iter_jobs(**filters):
        writer.writerow([job["id"], csv_text(job["name"]), job["state"], iso(job["started_at"]),
                         iso(job["updated_at"]), iso(job["ended_at"]),
                         round((job["ended_at"] or job["updated_at"]) - job["started_at"]), job["progress"], job["error"]])
        yield stream.getvalue()
        stream.seek(0)
        stream.truncate(0)


@router.get("/api/jobs.csv")
def export_jobs(request: Request, filters=Depends(history_filters)):
    runtime = request.app.state.runtime
    with runtime.lock:
        store = runtime.store  # Capture the scope before streaming, even if connection changes.
    return StreamingResponse(csv_jobs(store, filters), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="p1s-stampe.csv"'})


@router.get("/api/stats")
def stats(request: Request, filters=Depends(history_filters)):
    runtime = request.app.state.runtime
    with runtime.lock:
        return runtime.store.stats(**filters)


@router.get("/api/jobs/{job_id}")
def job_detail(job_id: int, request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        detail = runtime.store.job_detail(job_id)
    if detail is None:
        raise HTTPException(404, "Stampa non trovata")
    return detail


@router.get("/api/events")
def events(request: Request, limit: int = Query(50, ge=1, le=100), unread_only: bool = False):
    runtime = request.app.state.runtime
    with runtime.lock:
        return runtime.store.events(limit, unread_only)


class ReadEvents(BaseModel):
    through_id: int = Field(ge=0)


@router.post("/api/events/read")
def read_events(payload: ReadEvents, request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        runtime.store.read_events(payload.through_id, time.time())
        return runtime.store.events()


@router.get("/api/camera/status")
def camera_status(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        return runtime.camera.status()


@router.post("/api/camera/start")
def camera_start(request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        try:
            runtime.camera.start()
        except ValueError:
            raise HTTPException(409, "Telecamera in arresto. Riprova tra pochi secondi.") from None
        return runtime.camera.status()


@router.post("/api/camera/stop")
def camera_stop(request: Request):
    same_origin(request)
    runtime = request.app.state.runtime
    with runtime.lock:
        runtime.camera.stop()
        return runtime.camera.status()


@router.get("/api/camera/frame")
def camera_frame(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        frame = runtime.camera.frame()
    if not frame:
        raise HTTPException(503, "Nessuna immagine recente disponibile")
    return Response(frame[0], media_type=frame[1])


@router.get("/api/camera/stream")
def camera_stream(request: Request):
    runtime = request.app.state.runtime
    with runtime.lock:
        camera = runtime.camera
        if camera.settings.mode != "live":
            raise HTTPException(409, "Il flusso diretto è disponibile con la telecamera reale")
        if not camera.status()["enabled"]:
            raise HTTPException(409, "Avvia prima l'anteprima")
    return StreamingResponse(mjpeg_frames(camera), media_type="multipart/x-mixed-replace; boundary=p1sframe",
                             headers={"X-Accel-Buffering": "no"})
