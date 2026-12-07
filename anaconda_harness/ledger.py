"""Persist local Anaconda audits in the native profile-scoped ledger."""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
from pathlib import Path
from uuid import uuid4

from review_ledger.storage import Store


def _store(data_dir: Path) -> Store:
    data_dir = Path(data_dir)
    profile_key = hashlib.sha256(str(data_dir.resolve()).encode()).hexdigest()
    return Store(data_dir, profile_key)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _prepare(report: dict) -> tuple[dict, list[tuple[str, str, str]]]:
    if not isinstance(report, dict):
        raise ValueError("report must be an object")
    try:
        report = json.loads(_json(report))
    except (TypeError, ValueError) as exc:
        raise ValueError("report must contain JSON-compatible values") from exc

    for key in ("repository", "commit", "scope", "model", "findings"):
        if key not in report:
            raise ValueError(f"report is missing {key}")
    repository = report["repository"]
    if not isinstance(repository, str) or not repository.strip():
        raise ValueError("repository must be a local path")
    repository = str(Path(repository).resolve())
    report["repository"] = repository
    report.pop("audit_id", None)
    findings = report.pop("findings")
    if not isinstance(findings, list):
        raise ValueError("findings must be a list")

    prepared = []
    seen = {}
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValueError("each finding must be an object")
        if not isinstance(finding.get("path"), str) or not finding["path"].strip():
            raise ValueError("finding path must be a nonempty string")
        if type(finding.get("line")) is not int or finding["line"] < 1:
            raise ValueError("finding line must be a positive integer")
        for key in ("quote", "observation", "recommendation"):
            if not isinstance(finding.get(key), str):
                raise ValueError(f"finding {key} must be a string")
        finding.pop("finding_id", None)
        path = finding["path"]
        if ("\\" in path or "\x00" in path or path.startswith("/") or ntpath.splitdrive(path)[0]
                or any(part in {"", ".", ".."} for part in path.split("/"))):
            raise ValueError("finding path must be a relative Git path without traversal")
        identity = _json([os.path.normcase(repository), path,
                          finding["line"], finding["quote"]])
        finding_id = "finding_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
        if finding_id in seen:
            if seen[finding_id] != finding:
                raise ValueError("conflicting duplicate finding")
            continue
        seen[finding_id] = dict(finding)
        finding["finding_id"] = finding_id
        prepared.append((finding_id, identity, _json(finding)))
    return report, prepared


def _create_tables(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS anaconda_audits (
        audit_id TEXT PRIMARY KEY,
        report_json TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS anaconda_findings (
        finding_id TEXT PRIMARY KEY,
        identity_json TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS anaconda_audit_findings (
        audit_id TEXT NOT NULL REFERENCES anaconda_audits(audit_id),
        finding_id TEXT NOT NULL REFERENCES anaconda_findings(finding_id),
        position INTEGER NOT NULL CHECK (position >= 0),
        finding_json TEXT NOT NULL,
        PRIMARY KEY (audit_id, finding_id),
        UNIQUE (audit_id, position)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS anaconda_coverage (
        repository TEXT NOT NULL,
        path TEXT NOT NULL,
        digest TEXT NOT NULL,
        PRIMARY KEY (repository, path)
    )""")


def save(data_dir: Path, report: dict) -> dict:
    """Record one audit while sharing stable evidence identities across runs."""
    metadata, findings = _prepare(report)
    metadata_json = _json(metadata)
    coverage = metadata.get("coverage")
    digests = coverage.get("digests") if isinstance(coverage, dict) else None
    coverage_rows = []
    if isinstance(digests, dict):
        for path, digest in digests.items():
            if (isinstance(path, str) and path and isinstance(digest, str) and len(digest) == 64
                    and all(char in "0123456789abcdefABCDEF" for char in digest)):
                coverage_rows.append((os.path.normcase(metadata["repository"]), path, digest.lower()))
    audit_id = "audit_" + uuid4().hex
    store = _store(data_dir)
    with store.connect() as conn, store.transaction(conn):
        store._checked_version(conn)
        _create_tables(conn)
        conn.execute("INSERT INTO anaconda_audits VALUES (?, ?)", (audit_id, metadata_json))
        conn.executemany("""INSERT INTO anaconda_coverage VALUES (?, ?, ?)
            ON CONFLICT(repository, path) DO UPDATE SET digest = excluded.digest""", coverage_rows)
        for position, (finding_id, identity, finding_json) in enumerate(findings):
            inserted = conn.execute(
                "INSERT INTO anaconda_findings VALUES (?, ?) ON CONFLICT(finding_id) DO NOTHING",
                (finding_id, identity),
            )
            if not inserted.rowcount:
                existing = conn.execute(
                    "SELECT identity_json FROM anaconda_findings WHERE finding_id = ?", (finding_id,)
                ).fetchone()
                if existing[0] != identity:
                    raise ValueError("finding identity conflict")
            conn.execute("INSERT INTO anaconda_audit_findings VALUES (?, ?, ?, ?)",
                         (audit_id, finding_id, position, finding_json))
    metadata["audit_id"] = audit_id
    metadata["findings"] = [json.loads(finding_json) for _, _, finding_json in findings]
    return metadata


def load(data_dir: Path, audit_id: str) -> dict:
    """Load the exact contents recorded for one local audit."""
    if not isinstance(audit_id, str) or not audit_id.strip():
        raise ValueError("audit ID must be a nonempty string")
    store = _store(data_dir)
    if not store.path.exists() and not store.path.is_symlink() and not store.data_dir.is_symlink():
        raise ValueError(f"unknown audit ID: {audit_id}")
    with store.connect() as conn:
        conn.execute("BEGIN")
        try:
            store._checked_version(conn)
            tables = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'anaconda_audits'"
            ).fetchone()
            row = conn.execute(
                "SELECT report_json FROM anaconda_audits WHERE audit_id = ?", (audit_id,)
            ).fetchone() if tables else None
            if row is None:
                raise ValueError(f"unknown audit ID: {audit_id}")
            report = json.loads(row[0])
            report["audit_id"] = audit_id
            report["findings"] = [json.loads(item[0]) for item in conn.execute(
                "SELECT finding_json FROM anaconda_audit_findings WHERE audit_id = ? ORDER BY position",
                (audit_id,),
            )]
            return report
        finally:
            conn.rollback()
