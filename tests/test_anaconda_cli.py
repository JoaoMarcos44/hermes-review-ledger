"""Exercise the operator entry point using a synthetic Git repo and a local provider."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from anaconda_harness import cli, codex


class AnacondaTests(unittest.TestCase):
    def test_script_and_module_enter_session_without_options(self):
        root = Path(__file__).resolve().parents[1]
        for entry in (["harness.py"], ["-m", "anaconda_harness"]):
            with self.subTest(entry=entry):
                completed = subprocess.run(
                    [sys.executable, "-B", *entry], cwd=root, input="/sair\n",
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn("ANACONDA", completed.stdout.upper())
                self.assertIn("/ajuda", completed.stdout.lower())

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.data = self.root / "ledger"
        self.args = ["--repo", str(self.repo), "--scope", "a.py", "--authorized",
                     "--ledger-dir", str(self.data), "--model", "fixture-model"]
        self.line = "def sample():"
        self.finding = {"observation": "Entrada sem tipo declarado.", "path": "a.py", "line": 1,
                        "quote": self.line, "recommendation": "Revisar o contrato."}
        self.answer = {"summary": "Revisão estática.", "findings": [self.finding], "limitations": []}

    def git_fixture(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

        git("init", "-q")
        (self.repo / "a.py").write_text(self.line + "\n    return 1\n", encoding="utf-8")
        (self.repo / "outside.py").write_text("PRIVATE_SCOPE_MARKER\n", encoding="utf-8")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", "commit", "-qm", "fixture")

    def run_cli(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_authorization_required_before_read_or_persistence(self):
        with patch.object(cli, "capture", side_effect=AssertionError):
            code, _, message = self.run_cli([a for a in self.args if a != "--authorized"])
        self.assertNotEqual(code, 0)
        self.assertIn("--authorized", message)
        self.assertFalse(self.data.exists())

    def test_audit_and_offline_recall(self):
        self.git_fixture()
        program = self.root / "fixture_provider.py"
        program.write_text(
            "import json, os, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "assert args[-1] == '-' and '--json' in args\n"
            "assert args[args.index('--sandbox')+1] == 'read-only'\n"
            "assert args[args.index('--model')+1] == 'fixture-model'\n"
            "assert args[args.index('--cyber-access-program')+1] == 'daybreak_blue'\n"
            "assert not list(pathlib.Path.cwd().iterdir())\n"
            "prompt = sys.stdin.buffer.read().decode('utf-8')\n"
            "assert 'PRIVATE_SCOPE_MARKER' not in prompt and 'def sample():' in prompt\n"
            "schema = json.loads(pathlib.Path(args[args.index('--output-schema')+1]).read_text())\n"
            "assert 'findings' in schema['properties']\n"
            "pathlib.Path(args[args.index('-o')+1]).write_bytes(" +
            repr(json.dumps(self.answer).encode()) + ")\n"
            "print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 55}}))\n", encoding="utf-8")
        with patch.object(codex, "executable", return_value=[sys.executable, str(program)]):
            code, output, error = self.run_cli(self.args + ["--blue"])
        self.assertEqual(code, 0, error)
        report = json.loads(output)
        self.assertEqual(report["provider_usage"], {"input_tokens": 55})
        self.assertEqual(report["coverage"]["submitted"], ["a.py"])
        self.assertEqual(report["findings"][0]["quote"], self.line)
        self.assertEqual(len(report["commit"]), 40)
        with patch.object(codex, "executable", side_effect=AssertionError):
            code, saved, error = self.run_cli(["--report", report["audit_id"], "--ledger-dir", str(self.data)])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(saved), report)
        finding_id = report["findings"][0]["finding_id"]
        ledger_args = ["--ledger-dir", str(self.data)]
        code, decision, error = self.run_cli(["--transition", finding_id, "--to", "UNDER_REVIEW",
                                              "--note", "Conferir contrato da função.", *ledger_args])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(decision)["state"], "UNDER_REVIEW")
        code, state, error = self.run_cli(["--status", finding_id, *ledger_args])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(state), json.loads(decision))
        code, document, error = self.run_cli(["--report", report["audit_id"], "--format", "markdown", *ledger_args])
        self.assertEqual(code, 0, error)
        self.assertIn("ANACONDA", document)
        with patch.object(cli, "review", side_effect=AssertionError):
            code, result, error = self.run_cli(self.args + ["--plan"])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(result)["planning"]["modules"][0]["previous_coverage"], 1)
        code, comparison, error = self.run_cli(self.args + ["--compare", report["audit_id"]])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(comparison)["findings"][0]["status"], "same_line")
        subprocess.run(["git", "-C", str(self.repo), "rm", "-q", "a.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                        "-c", "core.hooksPath=", "commit", "-qm", "remove fixture"], check=True)
        code, comparison, error = self.run_cli(self.args + ["--compare", report["audit_id"]])
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(comparison)["findings"][0]["status"], "out_of_coverage")

    def test_offline_plan_does_not_send_or_initialize_a_profile(self):
        self.git_fixture()
        with patch.object(cli, "review", side_effect=AssertionError):
            code, result, error = self.run_cli(self.args + ["--plan"])
        self.assertEqual(code, 0, error)
        self.assertFalse(self.data.exists())
        plan = json.loads(result)
        self.assertEqual(plan["selected"], ["a.py"])
        self.assertNotIn(self.line, result)
        self.assertLessEqual(plan["planning"]["prompt_reserve_bytes"], plan["planning"]["budget_tokens"])

    def test_nested_repo_argument_cannot_expand_scope_to_parent(self):
        self.git_fixture()
        nested = self.repo / "nested"
        nested.mkdir()
        with patch.object(cli, "review", side_effect=AssertionError):
            code, _, error = self.run_cli(["--repo", str(nested), "--scope", ".", "--plan",
                                          "--authorized", "--ledger-dir", str(self.data)])
        self.assertNotEqual(code, 0)
        self.assertIn("--repo", error)

    def test_invalid_evidence_blocks_entire_report(self):
        self.git_fixture()
        for overrides in ({"path": "outside.py"}, {"line": True}, {"line": 3},
                          {"quote": "fabricated"}, {"quote": "\n"}, {"line": 0}):
            with self.subTest(overrides=overrides):
                response = {**self.answer, "findings": [{**self.finding, **overrides}]}
                with patch.object(cli, "review", return_value=(response, None)), patch.object(cli, "save") as save:
                    code, _, _ = self.run_cli(self.args)
                self.assertNotEqual(code, 0)
                save.assert_not_called()

    def test_invalid_model_response_shapes(self):
        for response in ([], {**self.answer, "secret": True}, {**self.answer, "limitations": "missing"},
                         {**self.answer, "findings": [None]}, {**self.answer, "summary": ""}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                cli.verify(response, {"a.py": self.line})

    def test_single_audit_lock_and_release(self):
        with cli.audit_lock(self.data):
            with self.assertRaises(ValueError), cli.audit_lock(self.data):
                self.fail("second writer acquired the lock")
        with cli.audit_lock(self.data):
            pass

    def test_provider_failure_does_not_persist(self):
        self.git_fixture()
        with patch.object(codex, "executable", return_value=[sys.executable, "-c", "raise SystemExit(8)"]):
            code, _, message = self.run_cli(self.args)
        self.assertNotEqual(code, 0)
        self.assertIn("8", message)
        self.assertFalse((self.data / "review-ledger.sqlite3").exists())
