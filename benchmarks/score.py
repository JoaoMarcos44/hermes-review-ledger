"""Score labeled finding IDs without running a model or executing case code."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def finding_ids(value: Any, location: str) -> set[str]:
    if not isinstance(value, list):
        raise ValueError(f"{location} must be a list of finding IDs")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{location} must contain non-empty string IDs")
    ids = set(value)
    if len(ids) != len(value):
        raise ValueError(f"{location} contains duplicate finding IDs")
    return ids


def score(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("input must be a JSON object")
    cases = data.get("cases")
    groups = data.get("groups")
    metadata = data.get("metadata", {})
    if not isinstance(cases, dict) or not cases:
        raise ValueError("cases must be a non-empty object")
    if not isinstance(groups, dict) or not groups:
        raise ValueError("groups must be a non-empty object")
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")

    expected = {}
    for case_id, case in cases.items():
        if not case_id.strip() or not isinstance(case, dict) or "expected_findings" not in case:
            raise ValueError("each case needs an ID and expected_findings")
        expected[case_id] = finding_ids(case["expected_findings"], f"case {case_id}")

    results = {}
    for group_id, findings_by_case in groups.items():
        if not group_id.strip() or not isinstance(findings_by_case, dict):
            raise ValueError("each group needs an ID and an object of cases")
        missing = sorted(expected.keys() - findings_by_case.keys())
        extra = sorted(findings_by_case.keys() - expected.keys())
        if missing or extra:
            raise ValueError(f"group {group_id} case mismatch: missing {missing}, extra {extra}")

        tp = fp = fn = 0
        for case_id, labels in expected.items():
            findings = finding_ids(findings_by_case[case_id], f"group {group_id}, case {case_id}")
            tp += len(labels & findings)
            fp += len(findings - labels)
            fn += len(labels - findings)
        results[group_id] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
        }
    return {"metadata": metadata, "groups": results}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Score finding IDs from a local JSON file, without running any model.",
        epilog=(
            'Format: {"cases": {"case-id": {"expected_findings": ["id"]}}, '
            '"groups": {"group-id": {"case-id": ["id"]}}}. '
            "Every group must provide every case; use [] for an evaluated case with no findings."
        ),
    )
    parser.add_argument("file", type=Path, help="JSON file with cases and group findings")
    args = parser.parse_args()
    try:
        data = json.loads(args.file.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        report = score(data)
    except (OSError, UnicodeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
