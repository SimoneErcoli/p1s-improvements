import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Store:
    def __init__(self, path: Path, scope: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.scope = path, scope
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, identity TEXT NOT NULL,
                    name TEXT NOT NULL, state TEXT NOT NULL, started_at REAL NOT NULL,
                    updated_at REAL NOT NULL, ended_at REAL, progress REAL NOT NULL DEFAULT 0,
                    error INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS jobs_scope ON jobs(scope, id DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS one_open_job ON jobs(scope) WHERE ended_at IS NULL;
                CREATE TABLE IF NOT EXISTS samples (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, timestamp REAL NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS samples_time ON samples(scope, timestamp);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, timestamp REAL NOT NULL,
                    kind TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL,
                    job_id INTEGER, read_at REAL, dedupe TEXT,
                    UNIQUE(scope, dedupe)
                );
                CREATE INDEX IF NOT EXISTS events_scope ON events(scope,id DESC);
                CREATE TABLE IF NOT EXISTS filament_profiles (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS filament_scope ON filament_profiles(scope,id DESC);
                CREATE TABLE IF NOT EXISTS calibration_runs (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, profile_id INTEGER NOT NULL,
                    created_at REAL NOT NULL, completed_at REAL, applied_at REAL,
                    status TEXT NOT NULL DEFAULT 'planned', kind TEXT NOT NULL,
                    baseline TEXT NOT NULL, plan TEXT NOT NULL, result TEXT
                );
                CREATE INDEX IF NOT EXISTS calibration_scope ON calibration_runs(scope,profile_id,id DESC);
                CREATE TABLE IF NOT EXISTS gcode_reports (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, created_at REAL NOT NULL,
                    filename TEXT NOT NULL, report TEXT NOT NULL, output TEXT
                );
                CREATE INDEX IF NOT EXISTS gcode_scope ON gcode_reports(scope,id DESC);
                PRAGMA user_version=3;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def open_job(self):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE scope=? AND ended_at IS NULL", (self.scope,)).fetchone()
            return dict(row) if row else None

    def start_job(self, identity, name, state, now, progress, error):
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO jobs(scope,identity,name,state,started_at,updated_at,progress,error) VALUES(?,?,?,?,?,?,?,?)",
                (self.scope, identity, name, state, now, now, progress, error),
            )
            return cursor.lastrowid

    def update_job(self, job_id, state, now, progress, error, ended=False, name=None, identity=None):
        with self.connect() as db:
            db.execute("""UPDATE jobs SET state=?, updated_at=?, progress=?, error=?, ended_at=?,
                name=COALESCE(?,name), identity=COALESCE(?,identity) WHERE id=? AND scope=?""",
                (state, now, progress, error, now if ended else None, name, identity, job_id, self.scope))

    def _filters(self, state=None, from_ts=None, to_ts=None, q=None):
        where, params = "scope=?", [self.scope]
        if state:
            where += " AND state=?"
            params.append(state)
        if from_ts is not None:
            where += " AND started_at>=?"
            params.append(from_ts)
        if to_ts is not None:
            where += " AND started_at<?"
            params.append(to_ts)
        if q:
            where += " AND name LIKE ? ESCAPE '\\'"
            params.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        return where, params

    def history(self, limit=50, offset=0, state=None, from_ts=None, to_ts=None, q=None):
        where, params = self._filters(state, from_ts, to_ts, q)
        with self.connect() as db:
            total = db.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}", params).fetchone()[0]
            rows = db.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                              [*params, limit, offset]).fetchall()
            return {"total": total, "items": [dict(r) for r in rows]}

    def stats(self, **filters):
        where, params = self._filters(**filters)
        with self.connect() as db:
            row = db.execute(f"""SELECT COUNT(*) AS total,
                COALESCE(SUM(state='FINISH'),0) AS completed,
                COALESCE(SUM(state='FAILED'),0) AS failed,
                COALESCE(SUM(state='UNKNOWN'),0) AS unknown,
                COALESCE(SUM(ended_at IS NULL),0) AS active,
                AVG(CASE WHEN state='FINISH' THEN ended_at-started_at END) AS average_seconds,
                COALESCE(SUM(COALESCE(ended_at,updated_at)-started_at),0) AS observed_seconds
                FROM jobs WHERE {where}""", params).fetchone()
            result = dict(row)
            known = result["completed"] + result["failed"]
            result["success_rate"] = round(result["completed"] / known * 100, 1) if known else None
            return result

    def iter_jobs(self, **filters):
        where, params = self._filters(**filters)
        with self.connect() as db:
            cursor = db.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC", params)
            while rows := cursor.fetchmany(100):
                yield from (dict(row) for row in rows)

    def job_detail(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=? AND scope=?", (job_id, self.scope)).fetchone()
            if not row:
                return None
            job = dict(row)
            bounds = (self.scope, job["started_at"], job["ended_at"] or job["updated_at"])
            summary = dict(db.execute("""SELECT COUNT(*) AS sample_count,
                MIN(json_extract(payload,'$.nozzle')) AS nozzle_min,
                MAX(json_extract(payload,'$.nozzle')) AS nozzle_max,
                AVG(json_extract(payload,'$.nozzle')) AS nozzle_average,
                MIN(json_extract(payload,'$.bed')) AS bed_min,
                MAX(json_extract(payload,'$.bed')) AS bed_max,
                AVG(json_extract(payload,'$.bed')) AS bed_average
                FROM samples WHERE scope=? AND timestamp>=? AND timestamp<=?""", bounds).fetchone())
            step = max(1, (summary["sample_count"] + 719) // 720)
            rows = db.execute("""SELECT timestamp,payload FROM (
                SELECT timestamp,payload,ROW_NUMBER() OVER (ORDER BY timestamp,id) AS n
                FROM samples WHERE scope=? AND timestamp>=? AND timestamp<=?
                ) WHERE (n-1)%?=0 OR n=? ORDER BY timestamp""", (*bounds, step, summary["sample_count"])).fetchall()
            return {"job": job, "summary": summary,
                    "samples": [{"timestamp": r["timestamp"], **json.loads(r["payload"])} for r in rows]}

    def event(self, now, kind, message, level="info", job_id=None, dedupe=None):
        with self.connect() as db:
            db.execute("""INSERT OR IGNORE INTO events(scope,timestamp,kind,level,message,job_id,dedupe)
                VALUES(?,?,?,?,?,?,?)""", (self.scope, now, kind, level, message, job_id, dedupe))

    def events(self, limit=50, unread_only=False):
        with self.connect() as db:
            unread = db.execute("SELECT COUNT(*) FROM events WHERE scope=? AND read_at IS NULL", (self.scope,)).fetchone()[0]
            condition = " AND read_at IS NULL" if unread_only else ""
            rows = db.execute(f"SELECT * FROM events WHERE scope=?{condition} ORDER BY id DESC LIMIT ?", (self.scope, limit)).fetchall()
            return {"unread": unread, "items": [dict(r) for r in rows]}

    def read_events(self, through_id, now):
        with self.connect() as db:
            db.execute("UPDATE events SET read_at=? WHERE scope=? AND id<=? AND read_at IS NULL", (now, self.scope, through_id))

    def sample(self, now, payload):
        with self.connect() as db:
            db.execute("INSERT INTO samples(scope,timestamp,payload) VALUES(?,?,?)",
                       (self.scope, now, json.dumps(payload, allow_nan=False)))

    def prune(self, before):
        with self.connect() as db:
            db.execute("DELETE FROM samples WHERE timestamp < ?", (before,))

    def samples(self, since, limit=720):
        with self.connect() as db:
            rows = db.execute("""SELECT timestamp,payload FROM samples WHERE scope=? AND timestamp>=?
                ORDER BY timestamp DESC,id DESC LIMIT ?""", (self.scope, since, limit)).fetchall()
            return [{"timestamp": r["timestamp"], **json.loads(r["payload"])} for r in reversed(rows)]
