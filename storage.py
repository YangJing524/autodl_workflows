"""Persistent jobs and immutable project styles for a single API instance."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from time import time
from uuid import uuid4


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class QueueFull(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS styles (id TEXT PRIMARY KEY, content TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL,
                    state TEXT NOT NULL, prompt_id TEXT, result TEXT, error TEXT,
                    request_key TEXT UNIQUE, created REAL NOT NULL, submitted REAL
                );
                CREATE INDEX IF NOT EXISTS pending_jobs ON jobs(state, created);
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

    def save_style(self, content):
        encoded = canonical(content)
        style_id = hashlib.sha256(encoded.encode()).hexdigest()
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO styles VALUES (?, ?)", (style_id, encoded))
        return style_id

    def style(self, style_id):
        with self.connect() as db:
            row = db.execute("SELECT content FROM styles WHERE id=?", (style_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def enqueue(self, kind, data, request_key):
        encoded = canonical(data)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if request_key:
                prior = db.execute("SELECT id, kind, data FROM jobs WHERE request_key=?", (request_key,)).fetchone()
                if prior:
                    previous, requested = json.loads(prior["data"]), json.loads(encoded)
                    # An omitted seed is chosen once when accepting the job.
                    if requested.get("seed") is None:
                        requested["seed"] = previous.get("seed")
                    if prior["kind"] != kind or previous != requested:
                        raise ValueError("Idempotency-Key already used with a different request")
                    return prior["id"]
            if db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','submitting','running')").fetchone()[0] >= 32:
                raise QueueFull
            from secrets import randbits
            if data.get("seed") is None:
                data = dict(data, seed=randbits(48))
            job_id = uuid4().hex
            db.execute("INSERT INTO jobs(id,kind,data,state,request_key,created) VALUES(?,?,?,'queued',?,?)",
                       (job_id, kind, canonical(data), request_key, time()))
        return job_id

    def get(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE jobs SET state='needs_review', error=? WHERE state='submitting'",
                       ("提交结果未确认，请核对后台队列。",))

    def next(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            running = db.execute("SELECT * FROM jobs WHERE state='running' ORDER BY created LIMIT 1").fetchone()
            if running:
                return dict(running)
            queued = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if queued is None:
                return None
            db.execute("UPDATE jobs SET state='submitting' WHERE id=?", (queued["id"],))
            return dict(queued)

    def submitted(self, job_id, prompt_id):
        with self.connect() as db:
            db.execute("UPDATE jobs SET state='running',prompt_id=?,submitted=? WHERE id=?",
                       (prompt_id, time(), job_id))

    def finish(self, job_id, state, *, error=None, result=None):
        with self.connect() as db:
            db.execute("UPDATE jobs SET state=?,error=?,result=? WHERE id=?", (state, error, result, job_id))
