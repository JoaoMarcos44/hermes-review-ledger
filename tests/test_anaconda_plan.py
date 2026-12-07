"""Offline planning uses whole source texts and a conservative prompt reserve."""
from __future__ import annotations

import hashlib
import json
import unittest

from anaconda_harness.planning import plan


def render(files):
    return "Instructions: " + json.dumps(files, ensure_ascii=False)


def digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class PlanningTests(unittest.TestCase):
    def test_directory_modules_are_reported_in_breadth_first_order(self):
        files = {
            "z/sub/deep.py": "raise RuntimeError('never execute')",
            "a/child/nested.py": "this is not valid python!",
            "z/main.py": "pass",
            "a/main.py": "pass",
            "root.py": "pass",
        }
        selected, info = plan(files, 10_000, {}, render)
        self.assertEqual(selected, files)
        self.assertEqual([item["module"] for item in info["modules"]],
                         [".", "a", "z", "a/child", "z/sub"])
        self.assertEqual({item["module"]: item["files"] for item in info["modules"]}, {
            ".": ["root.py"], "a": ["a/main.py"], "z": ["z/main.py"],
            "a/child": ["a/child/nested.py"], "z/sub": ["z/sub/deep.py"],
        })

    def test_utf8_rendered_prompt_is_reserved_and_files_are_never_cut(self):
        files = {"ação.py": "x = 'ação'\n"}
        exact = len(render(files).encode("utf-8"))
        selected, info = plan(files, exact, {}, render)
        self.assertEqual(selected, files)
        self.assertEqual(info["prompt_reserve_bytes"], exact)
        self.assertEqual(info["instructions_reserve_bytes"], len(render({}).encode("utf-8")))
        self.assertEqual(info["budget_tokens"], exact)
        self.assertEqual(info["digests"], {"ação.py": digest(files["ação.py"])})
        self.assertGreater(exact, len(render(files)))

        selected, info = plan(files, exact - 1, {}, render)
        self.assertEqual(selected, {})
        self.assertEqual(info["digests"], {})
        self.assertEqual(info["prompt_reserve_bytes"], len(render({}).encode("utf-8")))

    def test_budget_must_cover_instructions(self):
        instruction_bytes = len(render({}).encode("utf-8"))
        with self.assertRaisesRegex(ValueError, "(?i)budget|instructions"):
            plan({}, instruction_bytes - 1, {}, render)
        self.assertEqual(plan({}, instruction_bytes, {}, render)[0], {})
        for invalid in (-1, True, 2.5):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                plan({}, invalid, {}, render)

    def test_oversized_file_does_not_block_later_smaller_file(self):
        files = {"a_large.py": "L" * 500, "z_small.py": "small"}
        budget = len(render({"z_small.py": "small"}).encode("utf-8"))
        selected, info = plan(files, budget, {}, render)
        self.assertEqual(selected, {"z_small.py": "small"})
        self.assertEqual(info["modules"][0]["selected"], ["z_small.py"])
        self.assertLessEqual(info["prompt_reserve_bytes"], budget)

    def test_changed_modules_and_changed_files_are_prioritized(self):
        files = {"a/file.py": "same", "b/file.py": "new!"}
        previous = {"a/file.py": digest("same"), "b/file.py": digest("old!")}
        budget = len(render({"b/file.py": "new!"}).encode("utf-8"))
        selected, info = plan(files, budget, previous, render)
        self.assertEqual(selected, {"b/file.py": "new!"})
        modules = {item["module"]: item for item in info["modules"]}
        self.assertEqual(modules["a"]["previous_coverage"], 1)
        self.assertEqual(modules["b"]["previous_coverage"], 0)
        self.assertGreater(modules["b"]["score"], modules["a"]["score"])

        files = {"a.py": "same", "b.py": "new!"}
        selected, _ = plan(files, len(render({"b.py": "new!"}).encode("utf-8")),
                           {"a.py": digest("same")}, render)
        self.assertEqual(selected, {"b.py": "new!"})

    def test_metrics_and_published_score_formula(self):
        files = {"auth/a.py": "if user:\n    login()\n", "auth/b.py": "pass\n"}
        selected, info = plan(files, 10_000, {"auth/a.py": digest(files["auth/a.py"])}, render)
        module = info["modules"][0]
        self.assertEqual(module["module"], "auth")
        self.assertEqual(module["file_count"], 2)
        self.assertEqual(module["line_count"], 3)
        self.assertEqual(module["source_bytes"], sum(len(s.encode("utf-8")) for s in files.values()))
        self.assertEqual(module["criticality"], 1.0)
        self.assertEqual(module["complexity"], 3 / 200)
        self.assertEqual(module["previous_coverage"], 0.5)
        self.assertEqual(module["cost"], module["source_bytes"] / 16000)
        self.assertEqual(module["score"], round(
            30 * module["criticality"] + 25 * module["complexity"]
            + 30 * (1 - module["previous_coverage"]) + 15 * (1 - module["cost"]), 2))
        self.assertEqual(set(module["selected"]), set(files))
        self.assertEqual(info["digests"], {path: digest(content) for path, content in selected.items()})

    def test_results_do_not_depend_on_input_mapping_order(self):
        pairs = [("b/x.py", "x"), ("a/y.py", "y"), ("a/x.py", "z"), ("root.py", "r")]
        first = plan(dict(pairs), 50, {}, render)
        second = plan(dict(reversed(pairs)), 50, {}, render)
        self.assertEqual(first, second)

    def test_empty_files_have_no_modules_or_digests(self):
        selected, info = plan({}, 100, {}, render)
        self.assertEqual(selected, {})
        self.assertEqual(info["modules"], [])
        self.assertEqual(info["digests"], {})


if __name__ == "__main__":
    unittest.main()
