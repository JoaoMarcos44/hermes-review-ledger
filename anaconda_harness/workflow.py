"""Indexed prior coverage and a manual lifecycle for recorded local findings."""
from __future__ import annotations

from itertools import islice
import os
from pathlib import Path

from review_ledger.storage import now

from .ledger import _store


_NEXT = {
    "HYPOTHESIS": {"UNDER_REVIEW"},
    "UNDER_REVIEW": {"SUPPORTED", "REJECTED"},
    "SUPPORTED": {"HUMAN_VERIFIED", "UNDER_REVIEW"},
    "HUMAN_VERIFIED": {"REPORTED", "PATCHED"},
    "REPORTED": {"PATCHED"},
    "REJECTED": {"UNDER_REVIEW"},
    "PATCHED": {"UNDER_REVIEW"},
}


def _missing(store) -> bool:
    return not store.path.exists() and not store.path.is_symlink() and not store.data_dir.is_symlink()


def _has_table(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def prior_coverage(data_dir: Path, repository: str, paths=None) -> dict[str, str]:
    """Return the most recently recorded digest for each requested Git path."""
    if not isinstance(repository, str) or not repository.strip():
        raise ValueError("repository must be a local path")
    repository = os.path.normcase(str(Path(repository).resolve()))
    if isinstance(paths, (str, bytes)):
        raise ValueError("paths must be a collection of strings")
    if paths is not None:
        try:
            paths = iter(paths)
        except TypeError as exc:
            raise ValueError("paths must be a collection of strings") from exc

    store = _store(data_dir)
    if _missing(store):
        return {}
    with store.connect() as conn:
        conn.execute("BEGIN")
        try:
            store._checked_version(conn)
            if not _has_table(conn, "anaconda_coverage"):
                return {}
            if paths is None:
                rows = conn.execute(
                    "SELECT path, digest FROM anaconda_coverage WHERE repository = ?", (repository,)
                )
                return {row[0]: row[1] for row in rows}
            result = {}
            while chunk := tuple(islice(paths, 32)):
                if any(not isinstance(path, str) for path in chunk):
                    raise ValueError("paths must be a collection of strings")
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT path, digest FROM anaconda_coverage WHERE repository = ? AND path IN ({placeholders})",
                    (repository, *chunk),
                )
                result.update((row[0], row[1]) for row in rows)
            return result
        finally:
            conn.rollback()


def _validate_finding(finding_id: str) -> None:
    if not isinstance(finding_id, str) or not finding_id.strip():
        raise ValueError("finding ID must be a nonempty string")


def _require_finding(conn, finding_id: str) -> None:
    if not _has_table(conn, "anaconda_findings") or not conn.execute(
        "SELECT 1 FROM anaconda_findings WHERE finding_id = ?", (finding_id,)
    ).fetchone():
        raise ValueError(f"unknown finding ID: {finding_id}")


def _status(conn, finding_id: str, through: int | None = None) -> dict:
    _require_finding(conn, finding_id)
    history = []
    if _has_table(conn, "anaconda_finding_events"):
        query = "SELECT from_state, to_state, note, timestamp FROM anaconda_finding_events WHERE finding_id = ?"
        params = (finding_id,)
        if through is not None:
            query += " AND sequence <= ?"
            params += (through,)
        for row in conn.execute(query + " ORDER BY sequence", params):
            history.append({"from": row[0], "to": row[1], "note": row[2], "timestamp": row[3]})
    return {"finding_id": finding_id, "state": history[-1]["to"] if history else "HYPOTHESIS",
            "history": history}


def status(data_dir: Path, finding_id: str) -> dict:
    """Return the current manual state and ordered transition history."""
    _validate_finding(finding_id)
    store = _store(data_dir)
    if _missing(store):
        raise ValueError(f"unknown finding ID: {finding_id}")
    with store.connect() as conn:
        conn.execute("BEGIN")
        try:
            store._checked_version(conn)
            return _status(conn, finding_id)
        finally:
            conn.rollback()


def transition(data_dir: Path, finding_id: str, target: str, note: str) -> dict:
    """Record an allowed manual transition with its note and UTC timestamp."""
    _validate_finding(finding_id)
    if not isinstance(target, str) or target not in _NEXT:
        raise ValueError("invalid target state")
    if not isinstance(note, str) or not note.strip():
        raise ValueError("transition note is required")
    store = _store(data_dir)
    if _missing(store):
        raise ValueError(f"unknown finding ID: {finding_id}")
    with store.connect() as conn:
        with store.transaction(conn):
            store._checked_version(conn)
            _require_finding(conn, finding_id)
            conn.execute("""CREATE TABLE IF NOT EXISTS anaconda_finding_events (
                sequence INTEGER PRIMARY KEY,
                finding_id TEXT NOT NULL REFERENCES anaconda_findings(finding_id),
                from_state TEXT NOT NULL,
                to_state TEXT NOT NULL,
                note TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )""")
            conn.execute("""CREATE INDEX IF NOT EXISTS anaconda_finding_events_by_finding
                ON anaconda_finding_events(finding_id, sequence)""")
            previous = conn.execute("""SELECT to_state FROM anaconda_finding_events
                WHERE finding_id = ? ORDER BY sequence DESC LIMIT 1""", (finding_id,)).fetchone()
            current = previous[0] if previous else "HYPOTHESIS"
            if target not in _NEXT.get(current, set()):
                raise ValueError(f"transition from {current} to {target} is not allowed")
            sequence = conn.execute("""INSERT INTO anaconda_finding_events
                (finding_id, from_state, to_state, note, timestamp) VALUES (?, ?, ?, ?, ?)""",
                (finding_id, current, target, note, now())).lastrowid
        conn.execute("BEGIN")
        try:
            store._checked_version(conn)
            return _status(conn, finding_id, through=sequence)
        finally:
            conn.rollback()
