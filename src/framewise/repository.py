"""SQLite context graph (system.md §4). FK ON, UTC timestamps, unique idempotency scope, transactions.

shopper -> prescription_revision -> session -> preference_event -> recommendation_snapshot
        -> swap_assessment -> action_proposal -> action_request (+ guard_decision, review); trace_step audit.
Domain rows are written only by the controller after an independent guard ALLOW (actions, prefs, Rx),
or after an independent verifier pass (snapshots, swap assessments). Audit rows are append-only.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

SCHEMA_VERSION = 1

DDL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shopper (
  shopper_id TEXT PRIMARY KEY, owner TEXT NOT NULL, face_size TEXT, consent_state TEXT NOT NULL,
  source TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prescription_revision (
  rx_id TEXT PRIMARY KEY, shopper_id TEXT NOT NULL REFERENCES shopper(shopper_id), revision INTEGER NOT NULL,
  sph_od REAL, sph_os REAL, cyl_od REAL, cyl_os REAL, axis_od REAL, axis_os REAL,
  pd_binocular_mm REAL, pd_od_mm REAL, pd_os_mm REAL, lens_index REAL,
  provenance TEXT NOT NULL, confirmation_status TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (shopper_id, revision));
CREATE TABLE IF NOT EXISTS session (
  session_id TEXT PRIMARY KEY, owner TEXT NOT NULL, shopper_id TEXT NOT NULL REFERENCES shopper(shopper_id),
  revision INTEGER NOT NULL, active_rx_id TEXT REFERENCES prescription_revision(rx_id), declared_band TEXT,
  created_at TEXT NOT NULL, expires_at TEXT);
CREATE TABLE IF NOT EXISTS preference_event (
  event_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES session(session_id), revision INTEGER NOT NULL,
  kind TEXT NOT NULL, attribute TEXT, value TEXT, confirmed INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recommendation_snapshot (
  snapshot_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES session(session_id), revision INTEGER NOT NULL,
  catalog_version TEXT NOT NULL, model TEXT NOT NULL, policy TEXT NOT NULL, band TEXT,
  frame_ids TEXT NOT NULL, reasons TEXT NOT NULL, verifier TEXT NOT NULL, invalidated INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS swap_assessment (
  assessment_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES session(session_id), revision INTEGER NOT NULL,
  snapshot_id TEXT REFERENCES recommendation_snapshot(snapshot_id), selection_source TEXT NOT NULL,
  original_id TEXT NOT NULL, rx_id TEXT, locks TEXT NOT NULL, mode TEXT NOT NULL, offered_ids TEXT NOT NULL,
  result TEXT NOT NULL, checker TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_proposal (
  proposal_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES session(session_id), owner TEXT NOT NULL,
  action_kind TEXT NOT NULL, frame_id TEXT NOT NULL, snapshot_id TEXT, assessment_id TEXT, revision INTEGER NOT NULL,
  digest TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS guard_decision (
  decision_id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT, action_kind TEXT NOT NULL,
  decision TEXT NOT NULL, reasons TEXT NOT NULL, policy_version TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_request (
  action_id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL REFERENCES session(session_id),
  proposal_id TEXT NOT NULL REFERENCES action_proposal(proposal_id), frame_id TEXT NOT NULL,
  action_kind TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('PENDING_SANDBOX')),
  stock_status TEXT NOT NULL, idempotency_key TEXT NOT NULL, idempotency_digest TEXT NOT NULL,
  guard_decision_id TEXT NOT NULL REFERENCES guard_decision(decision_id), revision INTEGER NOT NULL,
  created_at TEXT NOT NULL, UNIQUE (owner, action_kind, idempotency_key));
CREATE UNIQUE INDEX IF NOT EXISTS ux_action_request_proposal ON action_request(proposal_id);
CREATE TABLE IF NOT EXISTS handoff (
  handoff_id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL REFERENCES session(session_id),
  frame_ids TEXT NOT NULL, band TEXT NOT NULL, code_hash TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL CHECK (status IN ('ISSUED', 'REDEEMED', 'REVOKED')), redeemed_by TEXT, redeemed_at TEXT,
  idempotency_key TEXT NOT NULL, idempotency_digest TEXT NOT NULL,
  guard_decision_id TEXT NOT NULL REFERENCES guard_decision(decision_id), revision INTEGER NOT NULL,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, UNIQUE (owner, idempotency_key));
CREATE TABLE IF NOT EXISTS handoff_observation (
  event_id TEXT PRIMARY KEY, handoff_id TEXT NOT NULL REFERENCES handoff(handoff_id), associate TEXT NOT NULL,
  offered_frame_id TEXT NOT NULL, scanned_frame_id TEXT,
  outcome TEXT NOT NULL CHECK (outcome IN ('tried', 'unavailable', 'substituted')), substitution_reason TEXT,
  stage TEXT NOT NULL, issue TEXT NOT NULL, liked TEXT NOT NULL,
  supersedes TEXT UNIQUE REFERENCES handoff_observation(event_id), payload_digest TEXT NOT NULL,
  guard_decision_id TEXT NOT NULL REFERENCES guard_decision(decision_id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS review (
  review_id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT REFERENCES session(session_id),
  kind TEXT NOT NULL, reasons TEXT NOT NULL, status TEXT NOT NULL, guard_decision_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trace_step (
  trace_id TEXT NOT NULL, seq INTEGER NOT NULL, step_id TEXT NOT NULL, parent_step_id TEXT, skill TEXT NOT NULL,
  status TEXT NOT NULL, started_at TEXT NOT NULL, elapsed_ms REAL NOT NULL, input_summary TEXT, output_summary TEXT,
  tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, provider TEXT, model_id TEXT,
  provider_cost REAL, compute_cost REAL, cost_basis TEXT, verifier TEXT, guard TEXT, effect_id TEXT, versions TEXT,
  PRIMARY KEY (trace_id, seq));
"""

TABLES = ("shopper", "prescription_revision", "session", "preference_event", "recommendation_snapshot",
          "swap_assessment", "action_proposal", "guard_decision", "action_request", "review", "trace_step",
          "handoff", "handoff_observation")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def dumps(x: Any) -> str:
    return json.dumps(x, sort_keys=True, default=str)


class Repository:
    def __init__(self, path: str):
        self.path = path
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(DDL)
        self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """BEGIN IMMEDIATE: guard re-check + write happen under one write lock; rollback on any error."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def one(self, sql: str, args: tuple = ()) -> Optional[dict[str, Any]]:
        r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    def all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def count(self, table: str) -> int:
        if table not in TABLES:
            raise ValueError(f"unknown table {table}")
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def get_trace(self, trace_id: str) -> list[dict[str, Any]]:
        rows = self.all("SELECT * FROM trace_step WHERE trace_id=? ORDER BY seq", (trace_id,))
        for r in rows:
            for k in ("input_summary", "output_summary", "verifier", "guard", "versions"):
                if r.get(k):
                    r[k] = json.loads(r[k])
        return rows

    def insert(self, conn: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
        if table not in TABLES:
            raise ValueError(table)
        cols = ",".join(row)
        conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
