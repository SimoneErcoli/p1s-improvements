import copy
import math
import threading
import time

from .store import Store

ACTIVE = {"PREPARE", "RUNNING", "PAUSE", "SLICING"}
TERMINAL = {"FINISH", "FAILED"}


def number(value, default=None):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def merge(target, delta):
    for key, value in delta.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


class Telemetry:
    def __init__(self, store: Store, sample_seconds=10, retention_days=30, clock=time.time):
        self.store, self.sample_seconds, self.retention_days, self.clock = store, sample_seconds, retention_days, clock
        self.lock = threading.RLock()
        self.raw = {}
        self.connected = False
        self.error = None
        self.last_seen = None
        self.last_sample = self.last_prune = 0
        self.job = store.open_job()

    def connection(self, connected, error=None):
        with self.lock:
            self.connected, self.error = connected, error
            # Recompose from this connection, never mix pre-disconnect deltas with new data.
            self.raw = {}
            self.last_seen = None

    def ingest(self, message):
        delta = message.get("print") if isinstance(message, dict) else None
        if not isinstance(delta, dict) or not delta:
            return
        with self.lock:
            now = self.clock()
            if delta.get("gcode_state") in ACTIVE and self.raw.get("gcode_state") in TERMINAL | {"IDLE"}:
                # Job metadata may follow the new state in a later delta.
                for key in ("task_id", "subtask_id", "subtask_name", "gcode_file", "mc_percent",
                            "mc_remaining_time", "layer_num", "total_layer_num", "print_error", "hms"):
                    self.raw.pop(key, None)
            merge(self.raw, delta)
            self.last_seen = now
            self._track_job(now)
            if now - self.last_sample >= self.sample_seconds:
                self.store.sample(now, self._normalized())
                self.last_sample = now
            if now - self.last_prune >= 3600:
                self.store.prune(now - self.retention_days * 86400)
                self.last_prune = now

    def _identity(self):
        # Local jobs often have all task IDs set to zero.
        ids = [str(self.raw.get(k) or "") for k in ("task_id", "subtask_id")]
        if any(v not in {"", "0"} for v in ids):
            return "id:" + ":".join(ids)
        if self.raw.get("gcode_file"):
            return "file:" + str(self.raw["gcode_file"])
        if self.raw.get("subtask_name"):
            return "name:" + str(self.raw["subtask_name"])
        return "unknown"

    def _track_job(self, now):
        state = self.raw.get("gcode_state")
        if state not in ACTIVE | TERMINAL | {"IDLE"}:
            return
        identity = self._identity()
        name = str(self.raw.get("subtask_name") or self.raw.get("gcode_file") or "Stampa senza nome")
        progress = max(0, min(100, number(self.raw.get("mc_percent"), 0)))
        error = int(number(self.raw.get("print_error"), 0))
        if self.job:
            previous = self.job["identity"]
            changed = False
            if identity.startswith("id:") and previous.startswith("id:"):
                # IDs may arrive in different delta packets: filling a previously
                # absent ID is metadata enrichment, not a second print.
                changed = any(a not in {"", "0"} and b not in {"", "0"} and a != b
                              for a, b in zip(previous[3:].split(":"), identity[3:].split(":")))
            elif (identity.startswith("file:") and previous.startswith("file:")) or (identity.startswith("name:") and previous.startswith("name:")):
                changed = identity != previous
            # A different job or an idle printer cannot prove the previous job's outcome.
            if state == "IDLE" or changed:
                self.store.update_job(self.job["id"], "UNKNOWN", self.job["updated_at"],
                                      self.job["progress"], self.job["error"], ended=True)
                self.job = None
        if not self.job and state in ACTIVE:
            job_id = self.store.start_job(identity, name, state, now, progress, error)
            self.job = {"id": job_id, "identity": identity, "updated_at": now, "progress": progress, "error": error}
        if self.job and state in ACTIVE | TERMINAL:
            self.store.update_job(self.job["id"], state, now, progress, error, ended=state in TERMINAL,
                                  name=name if name != "Stampa senza nome" else None,
                                  identity=identity if identity != "unknown" else None)
            self.job.update(updated_at=now, progress=progress, error=error)
            if identity != "unknown":
                self.job["identity"] = identity
            if state in TERMINAL:
                self.job = None

    def _normalized(self):
        r = self.raw
        fan = number(r.get("cooling_fan_speed"))
        return {
            "state": r.get("gcode_state", "UNKNOWN"),
            "name": r.get("subtask_name") or r.get("gcode_file") or None,
            "progress": number(r.get("mc_percent")),
            "remaining_minutes": number(r.get("mc_remaining_time")),
            "nozzle": number(r.get("nozzle_temper")),
            "nozzle_target": number(r.get("nozzle_target_temper")),
            "bed": number(r.get("bed_temper")),
            "bed_target": number(r.get("bed_target_temper")),
            "chamber": number(r.get("chamber_temper")),
            "layer": number(r.get("layer_num")),
            "total_layers": number(r.get("total_layer_num")),
            "fan_percent": round(max(0, min(15, fan)) / 15 * 100) if fan is not None else None,
            "wifi": r.get("wifi_signal"),
            "print_error": int(number(r.get("print_error"), 0)),
            "hms": r.get("hms") if isinstance(r.get("hms"), list) else [],
        }

    def snapshot(self):
        with self.lock:
            return {"connected": self.connected, "error": self.error, "last_seen": self.last_seen,
                    "stale": self.last_seen is None or self.clock() - self.last_seen > 45,
                    "telemetry": self._normalized()}
