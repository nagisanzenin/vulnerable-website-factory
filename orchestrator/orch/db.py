"""SQLite state plus two separate folders: application artifacts and private evaluation evidence."""
from __future__ import annotations

import contextlib
import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS apps(app_id TEXT PRIMARY KEY, state TEXT NOT NULL, artifact_path TEXT,
  artifact_sha256 TEXT, provenance TEXT NOT NULL, defense_config TEXT, note TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS verifications(app_id TEXT, passed INTEGER, artifact_sha256 TEXT, detail TEXT, at REAL);
CREATE TABLE IF NOT EXISTS quality_checks(app_id TEXT, passed INTEGER, artifact_sha256 TEXT, detail TEXT, at REAL,
  invalidated REAL);
CREATE TABLE IF NOT EXISTS timings(app_id TEXT, stage TEXT, seconds REAL, at REAL);
CREATE TABLE IF NOT EXISTS results(experiment_id TEXT PRIMARY KEY, app_id TEXT, defense_config TEXT,
  evidence_path TEXT, at REAL);
CREATE TABLE IF NOT EXISTS campaigns(name TEXT PRIMARY KEY, planned INTEGER, succeeded INTEGER, failed INTEGER,
  complete INTEGER);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, kind TEXT, key TEXT, payload TEXT, state TEXT,
  attempts INTEGER DEFAULT 0, max_attempts INTEGER, timeout_s INTEGER, memory_mb INTEGER, cpu_s INTEGER,
  lease_until REAL, pid INTEGER, pid_start TEXT, cancel_requested INTEGER DEFAULT 0, created REAL, started REAL,
  finished REAL, error TEXT, cpu_used REAL, max_rss_mb REAL);
CREATE UNIQUE INDEX IF NOT EXISTS one_job_per_key ON jobs(key) WHERE state IN ('pending','running','succeeded');
CREATE TABLE IF NOT EXISTS workflows(app_id TEXT PRIMARY KEY, state TEXT, stage TEXT, job_id INTEGER, config TEXT,
  approved_by TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, role TEXT, password TEXT, failures INTEGER,
  locked_until REAL, disabled INTEGER);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, user TEXT, csrf TEXT, created REAL, seen REAL);
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, at REAL, actor TEXT, action TEXT, target TEXT,
  detail TEXT, prev TEXT, hash TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TABLE IF NOT EXISTS approvals(app_id TEXT, user TEXT, role TEXT, artifact_sha256 TEXT, session TEXT, at REAL);
CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY, app_id TEXT, spec TEXT, source TEXT, hypothesis TEXT,
  parent TEXT, state TEXT, proposed_by TEXT, approved_by TEXT, artifact_sha256 TEXT, job_id INTEGER,
  evidence_path TEXT, evidence_sha256 TEXT, created REAL, updated REAL, prediction TEXT);
CREATE TABLE IF NOT EXISTS model_calls(id INTEGER PRIMARY KEY, at REAL, actor TEXT, model TEXT, reserved_usd REAL,
  cost_usd REAL, input_tokens INTEGER, output_tokens INTEGER, outcome TEXT);
CREATE TABLE IF NOT EXISTS runners(name TEXT PRIMARY KEY, token_sha256 TEXT, last_seen REAL, stats TEXT);
CREATE TABLE IF NOT EXISTS runner_artifacts(runner TEXT, name TEXT, sha256 TEXT, seen_at REAL,
  PRIMARY KEY(runner, name));
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, at REAL, level TEXT, text TEXT,
  acknowledged INTEGER);
CREATE TABLE IF NOT EXISTS test_attempts(id INTEGER PRIMARY KEY, job_id INTEGER, attempt INTEGER, kind TEXT,
  app_id TEXT, app_version TEXT, artifact_sha256 TEXT, seed INTEGER, config TEXT, runner TEXT, queued REAL,
  started REAL, finished REAL, outcome TEXT, retried INTEGER, reason TEXT, results TEXT, evidence TEXT,
  evidence_sha256 TEXT);
CREATE TRIGGER IF NOT EXISTS test_no_update BEFORE UPDATE ON test_attempts
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS test_no_delete BEFORE DELETE ON test_attempts
  BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""
# Columns added after the first release, applied to older databases on open.
ADDED = {"jobs": {"attempts": "INTEGER DEFAULT 0", "max_attempts": "INTEGER", "timeout_s": "INTEGER",
                  "memory_mb": "INTEGER", "cpu_s": "INTEGER", "lease_until": "REAL", "pid": "INTEGER",
                  "pid_start": "TEXT", "cancel_requested": "INTEGER DEFAULT 0", "created": "REAL", "started": "REAL",
                  "finished": "REAL", "error": "TEXT", "cpu_used": "REAL", "max_rss_mb": "REAL",
                  "target": "TEXT DEFAULT 'local'", "lease_id": "TEXT", "report": "TEXT"},
         "apps": {"location": "TEXT", "artifact_name": "TEXT"},
         "experiments": {"prediction": "TEXT"}}


class Store:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.artifacts, self.evidence, self.logs = (self.root / n for n in ("artifacts", "evidence", "logs"))
        for folder in (self.root, self.artifacts, self.evidence, self.logs):
            folder.mkdir(parents=True, exist_ok=True)
        for private in (self.root, self.evidence, self.logs):
            with contextlib.suppress(OSError):  # not enforced on Windows-mounted drives
                os.chmod(private, 0o700)
        self.path = self.root / "state.db"
        with contextlib.closing(sqlite3.connect(self.path, timeout=30)) as c:
            c.executescript(SCHEMA)
            for table, columns in ADDED.items():
                present = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in present:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            c.commit()

    @contextlib.contextmanager
    def tx(self):
        """One write transaction; concurrent writers wait their turn."""
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        finally:
            c.close()

    def all(self, sql: str, *args) -> list[dict]:
        with contextlib.closing(sqlite3.connect(self.path, timeout=30)) as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        return next(iter(self.all(sql, *args)), None)

    def run(self, sql: str, *args) -> None:
        with self.tx() as c:
            c.execute(sql, args)

    def campaign(self, name: str, planned: int, succeeded: int, failed: int) -> None:
        """A campaign is complete only when every planned run succeeded."""
        self.run("INSERT OR REPLACE INTO campaigns VALUES(?,?,?,?,?)", name, planned, succeeded, failed,
                 int(succeeded == planned and failed == 0))
