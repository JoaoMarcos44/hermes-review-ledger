"""Persistence contracts for local audits using the native Hermes store."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib

import pytest

from anaconda_harness.ledger import load, save
from review_ledger.models import LedgerError
from review_ledger.storage import SCHEMA_VERSION, Store


@pytest.fixture
def report(tmp_path):
    repo = tmp_path / "repository"
    repo.mkdir()
    return {
        "repository": str(repo.resolve()),
        "commit": "a" * 40,
        "scope": "repository",
        "model": "synthetic-model",
        "metadata": {"languages": ["Python", "Português"], "complete": True},
        "findings": [
            {
                "path": "src/example.py",
                "line": 7,
                "quote": "return payload['value']",
                "observation": "A missing key raises an exception.",
                "recommendation": "Validate the payload first.",
                "severity": "medium",
            }
        ],
    }


def native_store(data_dir):
    profile_key = hashlib.sha256(str(data_dir.resolve()).encode()).hexdigest()
    return Store(data_dir, profile_key)


def test_roundtrip_preserves_metadata_and_does_not_mutate_input(tmp_path, report):
    data_dir = tmp_path / "profile"
    original = deepcopy(report)

    saved = save(data_dir, report)

    assert report == original
    assert saved["audit_id"]
    assert saved["findings"][0]["finding_id"]
    assert {k: v for k, v in saved.items() if k not in {"audit_id", "findings"}} == {
        k: v for k, v in original.items() if k != "findings"
    }
    assert {k: v for k, v in saved["findings"][0].items() if k != "finding_id"} == original["findings"][0]
    assert load(data_dir, saved["audit_id"]) == saved


def test_stable_finding_identity_and_independent_audit_history(tmp_path, report):
    data_dir = tmp_path / "profile"
    first = save(data_dir, report)
    later = deepcopy(report)
    later["commit"] = "b" * 40
    later["findings"][0]["observation"] = "The exception is still reachable."
    later["findings"][0]["recommendation"] = "Reject missing keys."
    second = save(data_dir, later)

    assert first["audit_id"] != second["audit_id"]
    assert first["findings"][0]["finding_id"] == second["findings"][0]["finding_id"]
    assert load(data_dir, first["audit_id"]) == first
    assert load(data_dir, second["audit_id"]) == second
    with native_store(data_dir).connect() as conn:
        assert conn.execute("SELECT count(*) FROM anaconda_findings").fetchone()[0] == 1


@pytest.mark.parametrize("changed", ["repository", "path", "line", "quote"])
def test_identity_distinguishes_repository_location_and_evidence(tmp_path, report, changed):
    data_dir = tmp_path / "profile"
    first = save(data_dir, report)
    other = deepcopy(report)
    if changed == "repository":
        other["repository"] = str(tmp_path / "other-repository")
    elif changed == "line":
        other["findings"][0]["line"] = 8
    else:
        other["findings"][0][changed] += " changed"
    second = save(data_dir, other)

    assert first["findings"][0]["finding_id"] != second["findings"][0]["finding_id"]


def test_git_paths_preserve_case_in_finding_identity(tmp_path, report):
    data_dir = tmp_path / "profile"
    report["findings"][0]["path"] = "src/Example.py"
    first = save(data_dir, report)
    report["findings"][0]["path"] = "src/example.py"
    second = save(data_dir, report)

    assert first["findings"][0]["finding_id"] != second["findings"][0]["finding_id"]


def test_finding_path_does_not_resolve_against_working_tree(tmp_path, report, monkeypatch):
    real_resolve = type(tmp_path).resolve

    def forbid_finding_path_resolution(path, *args, **kwargs):
        if path.name == "example.py":
            raise AssertionError("finding path must not consult the working tree")
        return real_resolve(path, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "resolve", forbid_finding_path_resolution)
    assert save(tmp_path / "profile", report)["findings"][0]["finding_id"]


@pytest.mark.parametrize("path", [
    "/tmp/example.py", "C:/example.py", "C:example.py", "//host/share/example.py",
    "\\\\host\\share\\example.py", "\\rooted\\example.py", "C:\\example.py",
    "../example.py", "src/../example.py", "src\\..\\example.py",
    "./src/example.py", "src//example.py",
])
def test_invalid_git_paths_are_rejected_without_writing(tmp_path, report, path):
    data_dir = tmp_path / "profile"
    report["findings"][0]["path"] = path

    with pytest.raises(ValueError, match="path"):
        save(data_dir, report)
    assert not data_dir.exists()


def test_load_missing_audit_does_not_create_data_directory_or_database(tmp_path):
    data_dir = tmp_path / "missing-profile"
    with pytest.raises(ValueError, match="audit"):
        load(data_dir, "unknown-audit")
    assert not data_dir.exists()

    data_dir.mkdir()
    with pytest.raises(ValueError, match="audit"):
        load(data_dir, "unknown-audit")
    assert not list(data_dir.iterdir())


def test_identical_duplicate_is_deduplicated_and_conflict_is_rejected(tmp_path, report):
    data_dir = tmp_path / "profile"
    duplicate = deepcopy(report)
    duplicate["findings"].append(deepcopy(duplicate["findings"][0]))
    saved = save(data_dir, duplicate)
    assert len(saved["findings"]) == 1
    assert load(data_dir, saved["audit_id"]) == saved

    duplicate["findings"][1]["observation"] = "A conflicting observation."
    with pytest.raises(ValueError, match="duplicate"):
        save(data_dir, duplicate)
    assert load(data_dir, saved["audit_id"]) == saved
    with native_store(data_dir).connect() as conn:
        assert conn.execute("SELECT count(*) FROM anaconda_audits").fetchone()[0] == 1


def test_native_store_profile_and_records_remain_compatible(tmp_path, report):
    data_dir = tmp_path / "profile"
    native = native_store(data_dir)
    with native.connect() as conn, native.transaction(conn):
        conn.execute("INSERT INTO ledger_meta VALUES ('synthetic-marker', 'preserved')")
        assert conn.execute("SELECT count(*) FROM reviews").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 0

    saved = save(data_dir / ".." / "profile", report)

    with native.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 5
        assert conn.execute("SELECT value FROM ledger_meta WHERE key='profile_key'").fetchone()[0] == native.profile_key
        assert conn.execute("SELECT value FROM ledger_meta WHERE key='synthetic-marker'").fetchone()[0] == "preserved"
        assert conn.execute("SELECT count(*) FROM reviews").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert load(data_dir, saved["audit_id"]) == saved
    with pytest.raises(LedgerError) as error:
        with Store(data_dir, "wrong-profile").connect():
            pass
    assert error.value.code == "profile_mismatch"


def test_failed_write_rolls_back_all_audit_and_finding_rows(tmp_path, report):
    data_dir = tmp_path / "profile"
    first = save(data_dir, report)
    native = native_store(data_dir)
    with native.connect() as conn, native.transaction(conn):
        conn.execute("""CREATE TRIGGER anaconda_abort_synthetic
            BEFORE INSERT ON anaconda_audit_findings
            WHEN NEW.position = 1
            BEGIN SELECT RAISE(ABORT, 'synthetic insertion failure'); END""")

    other = deepcopy(report)
    other["findings"][0]["quote"] = "new first evidence"
    extra = deepcopy(other["findings"][0])
    extra["line"] = 8
    other["findings"].append(extra)
    with pytest.raises(LedgerError):
        save(data_dir, other)

    assert load(data_dir, first["audit_id"]) == first
    with native.connect() as conn:
        assert conn.execute("SELECT count(*) FROM anaconda_audits").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM anaconda_findings").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM anaconda_audit_findings").fetchone()[0] == 1


def test_unknown_audit_and_invalid_json_are_rejected(tmp_path, report):
    data_dir = tmp_path / "profile"
    with pytest.raises(ValueError, match="audit"):
        load(data_dir, "unknown-audit")
    invalid = deepcopy(report)
    invalid["metadata"]["invalid"] = float("nan")
    with pytest.raises(ValueError):
        save(data_dir, invalid)


def test_newer_schema_is_fenced_for_read_and_write(tmp_path, report):
    data_dir = tmp_path / "profile"
    saved = save(data_dir, report)
    native = native_store(data_dir)
    with native.connect() as conn:
        conn.execute("PRAGMA user_version=6")
    for operation in (lambda: load(data_dir, saved["audit_id"]), lambda: save(data_dir, report)):
        with pytest.raises(LedgerError) as error:
            operation()
        assert error.value.code == "schema_too_new"


def test_two_workers_can_save_the_same_evidence(tmp_path, report):
    data_dir = tmp_path / "profile"
    with native_store(data_dir).connect():
        pass
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: save(data_dir, report), range(2)))
    assert results[0]["audit_id"] != results[1]["audit_id"]
    assert results[0]["findings"][0]["finding_id"] == results[1]["findings"][0]["finding_id"]
    assert all(load(data_dir, saved["audit_id"]) == saved for saved in results)
