"""SQLite-fenced ledger with WAL, BEGIN IMMEDIATE, and monotonic claim_epoch."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

from cairn.errors import FenceError, LedgerError
from cairn.project import Project
from cairn.ulid import new_ulid

TASK_STATES = (
    "queued",
    "claimed",
    "parked",
    "waiting_external",
    "verifying",
    "revision_needed",
    "ready_for_human",
    "done",
    "escalated",
)

PARKED_STATES = {"parked", "waiting_external"}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  role TEXT NOT NULL,
  node_id TEXT NOT NULL,
  state TEXT NOT NULL,
  claim_epoch INTEGER NOT NULL DEFAULT 0,
  claimed_by TEXT,
  claimed_at REAL,
  claim_ttl_seconds INTEGER NOT NULL DEFAULT 300,
  retry_count INTEGER NOT NULL DEFAULT 0,
  max_retries INTEGER NOT NULL DEFAULT 3,
  park_reason TEXT,
  resume_after REAL,
  parked_at REAL,
  frozen_ttl_remaining REAL,
  frozen_retry_count INTEGER,
  revision_round INTEGER NOT NULL DEFAULT 0,
  revision_lanes TEXT,
  payload TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS writes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  claim_epoch INTEGER NOT NULL,
  path TEXT NOT NULL,
  committed_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  ulid TEXT NOT NULL UNIQUE,
  run_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL,
  created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS revision_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  lane TEXT NOT NULL,
  position INTEGER NOT NULL,
  active INTEGER NOT NULL DEFAULT 0
);
"""


def connect(db_path: Path | str) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_ledger(project: Project, run_id: str) -> Path:
    run_dir = project.run_dir(run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / ".tmp").mkdir(exist_ok=True)
    db_path = project.ledger_path(run_id)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            ("run_id", run_id),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            ("schema_version", "1"),
        )
        _append_event(conn, run_id, "ledger_init", {"run_id": run_id})
    finally:
        conn.close()
    return db_path


def _append_event(conn: sqlite3.Connection, run_id: str, kind: str, payload: dict[str, Any]) -> str:
    ulid = new_ulid()
    conn.execute(
        "INSERT INTO events(ulid, run_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
        (ulid, run_id, kind, json.dumps(payload, sort_keys=True), time.time()),
    )
    return ulid


def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    task = dict(row)
    if task.get("payload"):
        task["payload"] = json.loads(task["payload"])
    else:
        task["payload"] = {}
    if task.get("revision_lanes"):
        task["revision_lanes"] = json.loads(task["revision_lanes"])
    else:
        task["revision_lanes"] = []
    return task


def enqueue(
    project: Project,
    run_id: str,
    *,
    task_id: str,
    role: str,
    node_id: str,
    payload: dict[str, Any] | None = None,
    ttl_seconds: int = 300,
    max_retries: int = 3,
) -> dict[str, Any]:
    conn = connect(project.ledger_path(run_id))
    now = time.time()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO tasks(
              id, run_id, role, node_id, state, claim_ttl_seconds, max_retries,
              payload, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                run_id,
                role,
                node_id,
                ttl_seconds,
                max_retries,
                json.dumps(payload or {}, sort_keys=True),
                now,
                now,
            ),
        )
        _append_event(conn, run_id, "enqueue", {"task_id": task_id, "role": role, "node_id": node_id})
        conn.execute("COMMIT")
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK")
        raise LedgerError(f"task already exists: {task_id}") from exc
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return get_task(project, run_id, task_id)


def _expire_stale_claims(conn: sqlite3.Connection, now: float) -> None:
    rows = conn.execute(
        "SELECT * FROM tasks WHERE state = 'claimed'"
    ).fetchall()
    for row in rows:
        claimed_at = row["claimed_at"] or 0
        ttl = row["claim_ttl_seconds"]
        if now > claimed_at + ttl:
            retry = row["retry_count"] + 1
            new_state = "escalated" if retry > row["max_retries"] else "queued"
            conn.execute(
                """
                UPDATE tasks
                SET state = ?, claimed_by = NULL, claimed_at = NULL,
                    retry_count = ?, updated_at = ?
                WHERE id = ? AND claim_epoch = ? AND state = 'claimed'
                """,
                (new_state, retry, now, row["id"], row["claim_epoch"]),
            )


def claim(
    project: Project,
    run_id: str,
    *,
    worker_id: str,
    role: str | None = None,
    task_id: str | None = None,
    ttl_seconds: int | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    now = time.time() if now is None else now
    conn = connect(project.ledger_path(run_id))
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_stale_claims(conn, now)
        if task_id:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        else:
            params: list[Any] = []
            sql = "SELECT * FROM tasks WHERE state = 'queued'"
            if role:
                sql += " AND role = ?"
                params.append(role)
            sql += " ORDER BY created_at ASC LIMIT 1"
            row = conn.execute(sql, params).fetchone()
        if row is None or row["state"] != "queued":
            conn.execute("COMMIT")
            return None
        if role and row["role"] != role:
            conn.execute("COMMIT")
            return None
        new_epoch = int(row["claim_epoch"]) + 1
        ttl = ttl_seconds if ttl_seconds is not None else row["claim_ttl_seconds"]
        cur = conn.execute(
            """
            UPDATE tasks
            SET state = 'claimed', claim_epoch = ?, claimed_by = ?, claimed_at = ?,
                claim_ttl_seconds = ?, updated_at = ?
            WHERE id = ? AND state = 'queued' AND claim_epoch = ?
            """,
            (new_epoch, worker_id, now, ttl, now, row["id"], row["claim_epoch"]),
        )
        if cur.rowcount != 1:
            conn.execute("COMMIT")
            return None
        stage = project.run_dir(run_id) / ".tmp" / str(new_epoch)
        stage.mkdir(parents=True, exist_ok=True)
        _append_event(
            conn,
            run_id,
            "claim",
            {"task_id": row["id"], "worker_id": worker_id, "claim_epoch": new_epoch},
        )
        conn.execute("COMMIT")
        task = get_task(project, run_id, row["id"])
        task["stage_dir"] = str(stage)
        return task
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def get_task(project: Project, run_id: str, task_id: str) -> dict[str, Any]:
    conn = connect(project.ledger_path(run_id))
    try:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LedgerError(f"unknown task {task_id}")
        return _row_to_task(row)
    finally:
        conn.close()


def list_tasks(project: Project, run_id: str) -> list[dict[str, Any]]:
    conn = connect(project.ledger_path(run_id))
    try:
        rows = conn.execute("SELECT * FROM tasks ORDER BY created_at ASC").fetchall()
        return [_row_to_task(r) for r in rows]
    finally:
        conn.close()


def park(
    project: Project,
    run_id: str,
    *,
    task_id: str,
    worker_id: str,
    claim_epoch: int,
    reason: str,
    resume_after: float | None = None,
    waiting_external: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    conn = connect(project.ledger_path(run_id))
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LedgerError(f"unknown task {task_id}")
        if row["claim_epoch"] != claim_epoch or row["claimed_by"] != worker_id:
            raise FenceError("park rejected: claim_epoch does not own the claim")
        if row["state"] != "claimed":
            raise LedgerError(f"cannot park task in state {row['state']}")
        claimed_at = row["claimed_at"] or now
        remaining = max(0.0, (claimed_at + row["claim_ttl_seconds"]) - now)
        state = "waiting_external" if waiting_external else "parked"
        conn.execute(
            """
            UPDATE tasks
            SET state = ?, park_reason = ?, resume_after = ?, parked_at = ?,
                frozen_ttl_remaining = ?, frozen_retry_count = retry_count,
                updated_at = ?
            WHERE id = ? AND claim_epoch = ?
            """,
            (state, reason, resume_after, now, remaining, now, task_id, claim_epoch),
        )
        _append_event(
            conn,
            run_id,
            "park",
            {"task_id": task_id, "reason": reason, "state": state, "claim_epoch": claim_epoch},
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return get_task(project, run_id, task_id)


def resume(
    project: Project,
    run_id: str,
    *,
    task_id: str,
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else now
    conn = connect(project.ledger_path(run_id))
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LedgerError(f"unknown task {task_id}")
        if row["state"] not in PARKED_STATES:
            raise LedgerError(f"cannot resume task in state {row['state']}")
        if row["resume_after"] is not None and now < row["resume_after"]:
            raise LedgerError("resume_after has not been reached")
        remaining = row["frozen_ttl_remaining"]
        ttl = row["claim_ttl_seconds"]
        if remaining is not None:
            ttl = max(1, int(remaining))
        retry = row["frozen_retry_count"] if row["frozen_retry_count"] is not None else row["retry_count"]
        conn.execute(
            """
            UPDATE tasks
            SET state = 'queued', claimed_by = NULL, claimed_at = NULL,
                park_reason = NULL, resume_after = NULL, parked_at = NULL,
                frozen_ttl_remaining = NULL, frozen_retry_count = NULL,
                claim_ttl_seconds = ?, retry_count = ?, updated_at = ?
            WHERE id = ?
            """,
            (ttl, retry, now, task_id),
        )
        _append_event(conn, run_id, "resume", {"task_id": task_id})
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return get_task(project, run_id, task_id)


def _claim_still_valid(row: sqlite3.Row, worker_id: str, claim_epoch: int, now: float) -> None:
    if row["claim_epoch"] != claim_epoch or row["claimed_by"] != worker_id:
        raise FenceError(
            f"commit rejected: claim_epoch {claim_epoch} does not own task {row['id']} "
            f"(current epoch {row['claim_epoch']})"
        )
    if row["state"] != "claimed":
        raise FenceError(f"commit rejected: task state is {row['state']}")
    claimed_at = row["claimed_at"] or 0
    if now > claimed_at + row["claim_ttl_seconds"]:
        raise FenceError("commit rejected: claim TTL expired")


def commit(
    project: Project,
    run_id: str,
    *,
    task_id: str,
    worker_id: str,
    claim_epoch: int,
    next_state: str = "verifying",
    now: float | None = None,
) -> dict[str, Any]:
    if next_state not in TASK_STATES:
        raise LedgerError(f"invalid next_state {next_state}")
    now = time.time() if now is None else now
    run_dir = project.run_dir(run_id)
    stage = run_dir / ".tmp" / str(claim_epoch)
    conn = connect(project.ledger_path(run_id))
    moved: list[str] = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LedgerError(f"unknown task {task_id}")
        _claim_still_valid(row, worker_id, claim_epoch, now)
        if stage.exists():
            for src in sorted(stage.rglob("*")):
                if not src.is_file():
                    continue
                rel = src.relative_to(stage).as_posix()
                dest = project.root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dest)
                moved.append(rel)
                conn.execute(
                    "INSERT INTO writes(task_id, claim_epoch, path, committed_at) VALUES (?, ?, ?, ?)",
                    (task_id, claim_epoch, rel, now),
                )
        conn.execute(
            """
            UPDATE tasks
            SET state = ?, updated_at = ?
            WHERE id = ? AND claim_epoch = ? AND claimed_by = ? AND state = 'claimed'
            """,
            (next_state, now, task_id, claim_epoch, worker_id),
        )
        _append_event(
            conn,
            run_id,
            "commit",
            {"task_id": task_id, "claim_epoch": claim_epoch, "paths": moved, "state": next_state},
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    task = get_task(project, run_id, task_id)
    task["committed_paths"] = moved
    return task


def set_state(
    project: Project,
    run_id: str,
    task_id: str,
    state: str,
    *,
    revision_lanes: list[str] | None = None,
) -> dict[str, Any]:
    if state not in TASK_STATES:
        raise LedgerError(f"invalid state {state}")
    conn = connect(project.ledger_path(run_id))
    now = time.time()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise LedgerError(f"unknown task {task_id}")
        lanes_json = json.dumps(revision_lanes) if revision_lanes is not None else row["revision_lanes"]
        revision_round = row["revision_round"]
        if state == "revision_needed":
            revision_round = int(revision_round) + 1
        conn.execute(
            """
            UPDATE tasks
            SET state = ?, revision_lanes = ?, revision_round = ?,
                claimed_by = CASE WHEN ? IN ('queued', 'revision_needed', 'done', 'escalated', 'ready_for_human')
                                  THEN NULL ELSE claimed_by END,
                updated_at = ?
            WHERE id = ?
            """,
            (state, lanes_json, revision_round, state, now, task_id),
        )
        if revision_lanes:
            conn.execute("DELETE FROM revision_queue WHERE task_id = ?", (task_id,))
            for i, lane in enumerate(revision_lanes):
                conn.execute(
                    "INSERT INTO revision_queue(task_id, lane, position, active) VALUES (?, ?, ?, ?)",
                    (task_id, lane, i, 1 if i == 0 else 0),
                )
        _append_event(conn, run_id, "set_state", {"task_id": task_id, "state": state})
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return get_task(project, run_id, task_id)


def active_revision_lane(project: Project, run_id: str, task_id: str) -> str | None:
    conn = connect(project.ledger_path(run_id))
    try:
        row = conn.execute(
            "SELECT lane FROM revision_queue WHERE task_id = ? AND active = 1 ORDER BY position ASC LIMIT 1",
            (task_id,),
        ).fetchone()
        return None if row is None else row["lane"]
    finally:
        conn.close()


def advance_revision_lane(project: Project, run_id: str, task_id: str) -> str | None:
    conn = connect(project.ledger_path(run_id))
    try:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT * FROM revision_queue WHERE task_id = ? AND active = 1 ORDER BY position ASC LIMIT 1",
            (task_id,),
        ).fetchone()
        if current is None:
            conn.execute("COMMIT")
            return None
        conn.execute("UPDATE revision_queue SET active = 0 WHERE id = ?", (current["id"],))
        nxt = conn.execute(
            "SELECT * FROM revision_queue WHERE task_id = ? AND position > ? ORDER BY position ASC LIMIT 1",
            (task_id, current["position"]),
        ).fetchone()
        if nxt:
            conn.execute("UPDATE revision_queue SET active = 1 WHERE id = ?", (nxt["id"],))
            lane = nxt["lane"]
        else:
            lane = None
        conn.execute("COMMIT")
        return lane
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def list_writes(project: Project, run_id: str, task_id: str | None = None) -> list[str]:
    conn = connect(project.ledger_path(run_id))
    try:
        if task_id:
            rows = conn.execute("SELECT path FROM writes WHERE task_id = ?", (task_id,)).fetchall()
        else:
            rows = conn.execute("SELECT path FROM writes").fetchall()
        return [r["path"] for r in rows]
    finally:
        conn.close()


def list_events(project: Project, run_id: str) -> list[dict[str, Any]]:
    conn = connect(project.ledger_path(run_id))
    try:
        rows = conn.execute("SELECT * FROM events ORDER BY seq ASC").fetchall()
        out = []
        for row in rows:
            out.append(
                {
                    "ulid": row["ulid"],
                    "run_id": row["run_id"],
                    "kind": row["kind"],
                    "payload": json.loads(row["payload"]),
                    "created_at": row["created_at"],
                    "seq": row["seq"],
                }
            )
        return out
    finally:
        conn.close()


def healthcheck(project: Project, run_id: str, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    tasks = list_tasks(project, run_id)
    stale_claims = []
    retry_loops = []
    parked = []
    idle_roles: dict[str, int] = {}
    for task in tasks:
        idle_roles.setdefault(task["role"], 0)
        if task["state"] == "claimed":
            claimed_at = task["claimed_at"] or 0
            if now > claimed_at + task["claim_ttl_seconds"]:
                stale_claims.append(task["id"])
            idle_roles[task["role"]] += 1
        if task["retry_count"] >= task["max_retries"] and task["state"] not in {"done", "escalated"}:
            retry_loops.append(task["id"])
        if task["state"] in PARKED_STATES:
            parked.append({"id": task["id"], "reason": task["park_reason"], "state": task["state"]})
        if task["state"] in {"queued", "claimed", "verifying"}:
            idle_roles[task["role"]] += 1
    idle = [role for role, n in idle_roles.items() if n == 0]
    return {
        "run_id": run_id,
        "stale_claims": stale_claims,
        "retry_loops": retry_loops,
        "parked": parked,
        "idle_roles": idle,
        "task_count": len(tasks),
        "ok": not stale_claims and not retry_loops,
    }


def frozen_park_does_not_expire(project: Project, run_id: str, task_id: str, now: float) -> bool:
    """Parked tasks ignore wall-clock TTL; used by tests and healthcheck."""
    task = get_task(project, run_id, task_id)
    if task["state"] not in PARKED_STATES:
        return False
    conn = connect(project.ledger_path(run_id))
    try:
        conn.execute("BEGIN IMMEDIATE")
        _expire_stale_claims(conn, now)
        conn.execute("COMMIT")
    finally:
        conn.close()
    after = get_task(project, run_id, task_id)
    return after["state"] in PARKED_STATES and after["retry_count"] == task["retry_count"]
