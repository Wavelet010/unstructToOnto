"""Durable orchestration status in the existing ontology SQLite workspace.

No second model queue and no copy of chunk results. A process crash leaves a
visible reservation; explicit abandonment/restart is required, not blind replay.
"""
import json
import uuid
from .review_registry import canonical, ReviewConflict, ReviewNotFound

ACTIVE = ("queued", "running", "cancel_requested")
TERMINAL = ("completed", "awaiting_review", "failed", "canceled", "abandoned")


class JobRegistry:
    def __init__(self, reviews):
        self.reviews = reviews
        self.ontologies = reviews.ontologies
        with self.ontologies._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS review_jobs (
                    job_id TEXT PRIMARY KEY, review_id TEXT NOT NULL,
                    operation TEXT NOT NULL, state TEXT NOT NULL,
                    phase TEXT NOT NULL, progress_json TEXT NOT NULL,
                    error TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    FOREIGN KEY(review_id) REFERENCES review_sessions(review_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS review_jobs_active_idx ON review_jobs(review_id)
                    WHERE state IN ('queued','running','cancel_requested');
                CREATE INDEX IF NOT EXISTS review_jobs_history_idx ON review_jobs(review_id,created_at);
            """)

    @staticmethod
    def view(row):
        result = dict(row)
        result["progress"] = json.loads(result.pop("progress_json"))
        return result

    def _row(self, db, review_id, job_id):
        row = db.execute("SELECT * FROM review_jobs WHERE review_id=? AND job_id=?", (review_id,job_id)).fetchone()
        if row is None:
            raise ReviewNotFound("Document job not found")
        return row

    def _create(self, db, review_id, operation):
        session = self.reviews._session(db,review_id)
        self.reviews._current_scope(db,session)
        if db.execute("SELECT 1 FROM review_jobs WHERE review_id=? AND state IN ('queued','running','cancel_requested')",(review_id,)).fetchone():
            raise ReviewConflict("A document job is already active")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'extraction_attempts\'").fetchone() and db.execute("SELECT 1 FROM extraction_attempts WHERE review_id=? AND state=\'running\'",(review_id,)).fetchone():
            raise ReviewConflict("Individual chunk extraction is active; finish or abandon before starting a document job")
        job_id = uuid.uuid4().hex
        progress = {"total":len(session["chunk_ids"]),"scanned":0,"matched":0,
                    "auto_confirmed":0,"extracted":0,"skipped":0,"reused":0,"failed":0}
        db.execute("""INSERT INTO review_jobs(job_id,review_id,operation,state,phase,progress_json)
                      VALUES (?,?,?,'queued','queued',?)""",(job_id,review_id,operation,canonical(progress)))
        return self.view(self._row(db,review_id,job_id))

    def create(self, review_id, operation):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._create(db,review_id,operation)

    def claim(self, review_id, job_id):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db,review_id,job_id)
            if row["state"] != "queued":
                return None
            db.execute("""UPDATE review_jobs SET state='running',phase='starting',
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE job_id=?""",(job_id,))
            return self.view(self._row(db,review_id,job_id))

    def detail(self, review_id, job_id):
        with self.ontologies._connect() as db:
            return self.view(self._row(db,review_id,job_id))

    def list(self, review_id, limit=20):
        with self.ontologies._connect() as db:
            self.reviews._session(db,review_id)
            rows = db.execute("SELECT * FROM review_jobs WHERE review_id=? ORDER BY rowid DESC LIMIT ?",(review_id,limit)).fetchall()
            return [self.view(row) for row in rows]

    def update(self, review_id, job_id, phase, progress, *, terminal=None, error=None):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db,review_id,job_id)
            if row["state"] not in ("running","cancel_requested"):
                return self.view(row)
            state = row["state"]
            if state=="cancel_requested":
                state = "canceled"
            elif terminal is not None:
                if terminal not in TERMINAL:
                    raise ValueError("Invalid terminal job state")
                state = terminal
            db.execute("""UPDATE review_jobs SET state=?,phase=?,progress_json=?,error=?,
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE job_id=?""",
                       (state,phase,canonical(progress),error,job_id))
            return self.view(self._row(db,review_id,job_id))

    def cancel(self, review_id, job_id, *, abandon=False):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db,review_id,job_id)
            if row["state"] in ACTIVE:
                state = "abandoned" if abandon else "canceled" if row["state"]=="queued" else "cancel_requested"
                db.execute("""UPDATE review_jobs SET state=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                              WHERE job_id=?""",(state,job_id))
            return self.view(self._row(db,review_id,job_id))
