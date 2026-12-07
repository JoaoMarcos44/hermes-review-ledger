"""Coverage history and manual lifecycle for locally recorded findings."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import hashlib

import pytest

from anaconda_harness.ledger import save
from anaconda_harness.workflow import prior_coverage, status, transition
from review_ledger.models import LedgerError
from review_ledger.storage import Store


@pytest.fixture
def report(tmp_path):
    repo = tmp_path / "repository"
    repo.mkdir()
    return {
        "repository": str(repo.resolve()),
        "commit": "a" * 40,
        "scope": "repository",
        "model": "synthetic-model",
        "findings": [{
            "path": "src/example.py", "line": 3, "quote": "return item['id']",
            "observation": "The key may be absent.", "recommendation": "Validate the item.",
        }],
    }


def native_store(data_dir):
    profile_key = hashlib.sha256(str(data_dir.resolve()).encode()).hexdigest()
    return Store(data_dir, profile_key)


def test_coverage_uses_latest_digest_per_path_and_repository(tmp_path, report):
    data_dir = tmp_path / "profile"
    first = deepcopy(report)
    first["coverage"] = {"digests": {"src/A.py": "a" * 64, "src/b.py": "b" * 64}}
    save(data_dir, first)
    second = deepcopy(report)
    second["coverage"] = {"digests": {"src/b.py": "c" * 64, "src/c.py": "d" * 64}}
    save(data_dir, second)
    save(data_dir, report)  # Legacy reports carry no coverage and do not erase it.
    other = deepcopy(first)
    other["repository"] = str(tmp_path / "other-repository")
    other["coverage"]["digests"]["src/A.py"] = "e" * 64
    save(data_dir, other)

    expected = {"src/A.py": "a" * 64, "src/b.py": "c" * 64, "src/c.py": "d" * 64}
    assert prior_coverage(data_dir, report["repository"]) == expected
    assert prior_coverage(data_dir, report["repository"], paths=["src/b.py", "missing.py"]) == {
        "src/b.py": "c" * 64
    }
    assert prior_coverage(data_dir, report["repository"], paths=[]) == {}
    assert prior_coverage(data_dir, other["repository"]) == {
        "src/A.py": "e" * 64, "src/b.py": "b" * 64
    }


def test_coverage_supports_more_than_one_chunk_and_keeps_git_path_case(tmp_path, report):
    data_dir = tmp_path / "profile"
    report["coverage"] = {"digests": {f"src/Case{index}.py": "a" * 64 for index in range(40)}}
    save(data_dir, report)
    requested = [f"src/Case{index}.py" for index in range(40)] + ["src/case0.py"]

    result = prior_coverage(data_dir, report["repository"], paths=requested)
    assert result == report["coverage"]["digests"]
    with native_store(data_dir).connect() as conn:
        plan = conn.execute("""EXPLAIN QUERY PLAN SELECT path, digest FROM anaconda_coverage
            WHERE repository = ? AND path IN (?, ?)""", (report["repository"], *requested[:2]))
        assert any("INDEX" in row[3].upper() for row in plan)


def test_coverage_skips_malformed_legacy_entries(tmp_path, report):
    data_dir = tmp_path / "profile"
    report["coverage"] = {"digests": {"good.py": "a" * 64, "invalid.py": "not-a-digest", "none.py": None}}
    save(data_dir, report)
    assert prior_coverage(data_dir, report["repository"]) == {"good.py": "a" * 64}


def test_failed_save_rolls_back_coverage_with_the_audit(tmp_path, report):
    data_dir = tmp_path / "profile"
    report["coverage"] = {"digests": {"src/example.py": "a" * 64}}
    save(data_dir, report)
    native = native_store(data_dir)
    with native.connect() as conn, native.transaction(conn):
        conn.execute("""CREATE TRIGGER anaconda_abort_coverage_test
            BEFORE INSERT ON anaconda_audit_findings
            BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")

    changed = deepcopy(report)
    changed["coverage"]["digests"]["src/example.py"] = "b" * 64
    with pytest.raises(LedgerError):
        save(data_dir, changed)
    assert prior_coverage(data_dir, report["repository"]) == {"src/example.py": "a" * 64}


def test_no_store_or_unknown_finding_does_not_create_storage(tmp_path, report):
    data_dir = tmp_path / "missing-profile"
    assert prior_coverage(data_dir, report["repository"]) == {}
    with pytest.raises(ValueError, match="finding"):
        status(data_dir, "finding_unknown")
    with pytest.raises(ValueError, match="finding"):
        transition(data_dir, "finding_unknown", "UNDER_REVIEW", "Investigating")
    assert not data_dir.exists()


def test_native_store_without_anaconda_tables_is_read_without_mutation(tmp_path, report):
    data_dir = tmp_path / "profile"
    native = native_store(data_dir)
    with native.connect() as conn:
        before = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert prior_coverage(data_dir, report["repository"]) == {}
    with pytest.raises(ValueError, match="finding"):
        status(data_dir, "finding_unknown")
    with native.connect() as conn:
        assert {row[0] for row in conn.execute("SELECT name FROM sqlite_master")} == before


def test_manual_lifecycle_and_ordered_timestamped_history(tmp_path, report):
    data_dir = tmp_path / "profile"
    finding_id = save(data_dir, report)["findings"][0]["finding_id"]
    assert status(data_dir, finding_id) == {"finding_id": finding_id, "state": "HYPOTHESIS", "history": []}
    steps = [
        ("UNDER_REVIEW", "Inspect evidence"),
        ("SUPPORTED", "Evidence confirms it"),
        ("UNDER_REVIEW", "Inspect further"),
        ("REJECTED", "Evidence was misleading"),
        ("UNDER_REVIEW", "New evidence"),
        ("SUPPORTED", "Confirmed again"),
        ("HUMAN_VERIFIED", "Reviewer verified"),
        ("REPORTED", "Recorded externally by a person"),
        ("PATCHED", "Fix manually verified"),
        ("UNDER_REVIEW", "Reopened after regression"),
        ("SUPPORTED", "Confirmed regression"),
        ("HUMAN_VERIFIED", "Reviewed again"),
        ("PATCHED", "Verified second fix"),
    ]
    expected_from = "HYPOTHESIS"
    for target, note in steps:
        current = transition(data_dir, finding_id, target, note)
        event = current["history"][-1]
        assert current["state"] == target
        assert (event["from"], event["to"], event["note"]) == (expected_from, target, note)
        assert datetime.fromisoformat(event["timestamp"]).utcoffset() == timezone.utc.utcoffset(None)
        expected_from = target
    assert status(data_dir, finding_id) == current
    assert len(current["history"]) == len(steps)


def test_new_audit_reuses_finding_state_and_history(tmp_path, report):
    data_dir = tmp_path / "profile"
    original = save(data_dir, report)
    finding_id = original["findings"][0]["finding_id"]
    expected = transition(data_dir, finding_id, "UNDER_REVIEW", "Inspecting")
    later = deepcopy(report)
    later["commit"] = "b" * 40
    assert save(data_dir, later)["findings"][0]["finding_id"] == finding_id
    assert status(data_dir, finding_id) == expected


def test_invalid_transitions_and_notes_do_not_change_history(tmp_path, report):
    data_dir = tmp_path / "profile"
    finding_id = save(data_dir, report)["findings"][0]["finding_id"]
    for target, note in [("SUPPORTED", "Skipped review"), ("INVALID", "Bad state"),
                         ("UNDER_REVIEW", " "), ("UNDER_REVIEW", "")]:
        with pytest.raises(ValueError):
            transition(data_dir, finding_id, target, note)
    assert status(data_dir, finding_id) == {"finding_id": finding_id, "state": "HYPOTHESIS", "history": []}
    with pytest.raises(ValueError, match="finding"):
        status(data_dir, "finding_unknown")


def test_concurrent_transition_checks_current_state_under_lock(tmp_path, report):
    data_dir = tmp_path / "profile"
    finding_id = save(data_dir, report)["findings"][0]["finding_id"]

    def attempt(_):
        try:
            return transition(data_dir, finding_id, "UNDER_REVIEW", "Started")
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert sum(result is not None for result in results) == 1
    current = status(data_dir, finding_id)
    assert current["state"] == "UNDER_REVIEW"
    assert len(current["history"]) == 1


def test_profile_and_schema_fences_apply_to_workflow(tmp_path, report):
    data_dir = tmp_path / "profile"
    finding_id = save(data_dir, report)["findings"][0]["finding_id"]
    native = native_store(data_dir)
    with native.connect() as conn:
        conn.execute("PRAGMA user_version=6")
    for operation in (lambda: prior_coverage(data_dir, report["repository"]),
                      lambda: status(data_dir, finding_id),
                      lambda: transition(data_dir, finding_id, "UNDER_REVIEW", "test")):
        with pytest.raises(LedgerError) as error:
            operation()
        assert error.value.code == "schema_too_new"


def test_wrong_profile_is_rejected_by_read_and_transition(tmp_path, report):
    data_dir = tmp_path / "profile"
    with Store(data_dir, "another-profile").connect():
        pass
    for operation in (lambda: prior_coverage(data_dir, report["repository"]),
                      lambda: status(data_dir, "finding_unknown"),
                      lambda: transition(data_dir, "finding_unknown", "UNDER_REVIEW", "test")):
        with pytest.raises(LedgerError) as error:
            operation()
        assert error.value.code == "profile_mismatch"
