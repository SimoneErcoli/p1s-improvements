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
                PRAGMA user_version=1;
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

    def history(self, limit=50, offset=0, state=None):
        where, params = "scope=?", [self.scope]
        if state:
            where += " AND state=?"
            params.append(state)
        with self.connect() as db:
            total = db.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}", params).fetchone()[0]
            rows = db.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                              [*params, limit, offset]).fetchall()
            return {"total": total, "items": [dict(r) for r in rows]}

    def stats(self):
        with self.connect() as db:
            row = db.execute("""SELECT COUNT(*) AS total,
                COALESCE(SUM(state='FINISH'),0) AS completed,
                COALESCE(SUM(state='FAILED'),0) AS failed,
                COALESCE(SUM(COALESCE(ended_at,updated_at)-started_at),0) AS observed_seconds
                FROM jobs WHERE scope=?""", (self.scope,)).fetchone()
            return dict(row)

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
