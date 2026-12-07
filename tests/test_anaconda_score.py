"""Exercise the offline benchmark CLI using invented finding IDs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "benchmarks" / "score.py"
EXAMPLE = ROOT / "benchmarks" / "synthetic.json"


class ScoreTests(unittest.TestCase):
    def run_score(self, data, env=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", str(SCRIPT), str(path)],
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=False,
                env=env,
            )

    def test_counts_findings_per_case(self):
        data = {
            "cases": {
                "one": {"expected_findings": ["a", "b"]},
                "two": {"expected_findings": ["a"]},
            },
            "groups": {
                "first": {"one": ["a", "unknown"], "two": []},
                "second": {"one": ["b"], "two": ["a"]},
            },
        }
        result = self.run_score(data)
        self.assertEqual(result.returncode, 0, result.stderr)
        groups = json.loads(result.stdout)["groups"]
        self.assertEqual(groups["first"], {
            "tp": 1, "fp": 1, "fn": 2, "precision": 0.5, "recall": 1 / 3,
        })
        self.assertEqual(groups["second"], {
            "tp": 2, "fp": 0, "fn": 1, "precision": 1.0, "recall": 2 / 3,
        })

    def test_missing_or_extra_case_is_rejected(self):
        cases = {"one": {"expected_findings": ["a"]}, "two": {"expected_findings": []}}
        for predictions in ({"one": []}, {"one": [], "two": [], "extra": []}):
            with self.subTest(predictions=predictions):
                result = self.run_score({
                    "cases": cases,
                    "groups": {"complete": {"one": [], "two": []},
                               "incomplete": predictions},
                })
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("case", result.stderr.lower())
                self.assertEqual(result.stdout, "")

    def test_empty_denominators_are_json_null(self):
        for labels, findings, recall in (([], [], None), (["a"], [], 0.0)):
            with self.subTest(labels=labels):
                data = {"cases": {"one": {"expected_findings": labels}},
                        "groups": {"group": {"one": findings}}}
                result = self.run_score(data)
                self.assertEqual(result.returncode, 0, result.stderr)
                metrics = json.loads(result.stdout)["groups"]["group"]
                self.assertIsNone(metrics["precision"])
                self.assertEqual(metrics["recall"], recall)

    def test_invalid_and_duplicate_ids_are_rejected(self):
        data = {"cases": {"one": {"expected_findings": ["a"]}},
                "groups": {"group": {"one": []}}}
        for labels, findings in ((["a", "a"], []), (["a"], ["a", "a"]),
                                 (["a"], [1]), (["a"], "a"), ([""], [])):
            with self.subTest(labels=labels, findings=findings):
                data["cases"]["one"]["expected_findings"] = labels
                data["groups"]["group"]["one"] = findings
                result = self.run_score(data)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_duplicate_json_case_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            path.write_text(
                '{"cases":{"one":{"expected_findings":[]},"one":{"expected_findings":[]}},'
                '"groups":{"group":{"one":[]}}}', encoding="utf-8"
            )
            result = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), str(path)],
                text=True, encoding="utf-8", capture_output=True, check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate", result.stderr.lower())
        self.assertEqual(result.stdout, "")

    def test_unicode_output_works_with_ascii_stdout(self):
        data = {"metadata": {"tag": "\u5b57"},
                "cases": {"one": {"expected_findings": []}},
                "groups": {"group": {"one": []}}}
        env = {**os.environ, "PYTHONIOENCODING": "ascii"}
        result = self.run_score(data, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["metadata"]["tag"], "\u5b57")

    def test_synthetic_example_and_help(self):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(EXAMPLE)],
            text=True, encoding="utf-8", capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertIs(report["metadata"]["synthetic"], True)
        self.assertIn("not", report["metadata"]["notice"].lower())
        self.assertEqual(set(report["groups"]), {
            "codex_without_harness", "codex_with_harness",
            "claude_without_harness", "claude_with_harness",
        })
        self.assertEqual(len({json.dumps(value, sort_keys=True)
                              for value in report["groups"].values()}), 1)
        help_result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--help"],
            text=True, encoding="utf-8", capture_output=True, check=False,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("JSON", help_result.stdout)


if __name__ == "__main__":
    unittest.main()
