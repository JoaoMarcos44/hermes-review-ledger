"""Exercise the interactive terminal with local Git fixtures and no network."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from anaconda_harness import cli, terminal


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="terminal-test-", dir=Path.cwd())
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.previous)
        self.repo = self.root / "repositorio com espacos"
        self.repo.mkdir()
        self.git("init", "-q")
        source = self.repo / "pasta com espacos" / "a.py"
        source.parent.mkdir()
        source.write_bytes(b"def sample():\n    return 1\n")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", "commit", "-qm", "fixture")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def run_session(self, lines):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(lines)), redirect_stdout(stdout), redirect_stderr(stderr):
            result = terminal.session()
        return result, stdout.getvalue(), stderr.getvalue()

    def test_welcome_help_and_exit_do_not_inspect_or_call_provider(self):
        with patch.object(cli, "capture", side_effect=AssertionError("unexpected capture")), \
             patch.object(cli, "review", side_effect=AssertionError("unexpected provider")):
            code, output, error = self.run_session("/ajuda\n/sair\n")
        self.assertEqual(code, 0)
        self.assertEqual(error, "")
        self.assertIn("            ANACONDA", output)
        self.assertIn("/^\\/^\\", output)
        self.assertIn("---<", output)
        self.assertIn("\\~~~~", output)
        self.assertIn(str(self.root), output)
        for command in ("/ajuda", "/repo", "/escopo", "/modelo", "/plano",
                        "/auditar", "/relatorio", "/sair"):
            self.assertIn(command, output)
        self.assertFalse((self.root / ".anaconda").exists())

    def test_offline_plan_accepts_windows_paths_with_spaces_and_does_not_change_cwd(self):
        commands = (f'/repo "{self.repo}"\n'
                    '/escopo "pasta com espacos\\a.py"\n'
                    '/modelo fixture-model\n/plano\n/sair\n')
        with patch.object(cli, "review", side_effect=AssertionError("unexpected provider")):
            code, output, error = self.run_session(commands)
        self.assertEqual(code, 0, error)
        self.assertEqual(error, "")
        self.assertIn("offline", output.lower())
        self.assertIn("pasta com espacos/a.py", output)
        self.assertIn("fixture-model", output)
        self.assertEqual(Path.cwd(), self.root)
        self.assertFalse((self.root / ".anaconda").exists())

    def test_refusal_and_confirmation_apply_to_each_audit_and_report_is_offline(self):
        answer = {"summary": "Revisão de teste.", "findings": [], "limitations": []}
        commands = (f"/repo {self.repo}\n"
                    "/escopo pasta com espacos\\a.py\n/modelo fixture-model\n"
                    "/auditar\nnão\n/auditar\nENVIAR\n/auditar\n\n/sair\n")
        stdout, stderr = io.StringIO(), io.StringIO()

        def review(files, model, blue):
            before_send = stdout.getvalue()
            self.assertEqual(before_send.count("Repositório:"), 3)
            self.assertIn(str(self.repo), before_send)
            self.assertIn("pasta com espacos/a.py", before_send)
            self.assertIn("fixture-model", before_send)
            self.assertEqual(files, {"pasta com espacos/a.py": "def sample():\n    return 1\n"})
            self.assertEqual(model, "fixture-model")
            self.assertFalse(blue)
            return answer, None

        with patch("sys.stdin", io.StringIO(commands)), redirect_stdout(stdout), \
             redirect_stderr(stderr), patch.object(cli, "review", side_effect=review) as provider:
            code = terminal.session()
        output = stdout.getvalue()
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertEqual(stderr.getvalue(), "")
        provider.assert_called_once()
        self.assertEqual(output.lower().count("cancelada"), 2)
        self.assertIn("Revisão de teste", output)
        audit_id = re.search(r"audit_[0-9a-f]{32}", output)
        self.assertIsNotNone(audit_id)
        with patch.object(cli, "review", side_effect=AssertionError("unexpected provider")):
            code, report, error = self.run_session(f"/relatorio {audit_id.group()}\n/sair\n")
        self.assertEqual(code, 0, error)
        self.assertIn("Revisão de teste", report)
        self.assertIn(audit_id.group(), report)

    def test_sim_also_confirms_an_audit(self):
        answer = {"summary": "Revisão de teste.", "findings": [], "limitations": []}
        with patch.object(cli, "review", return_value=(answer, None)) as provider:
            code, output, error = self.run_session(f"/repo {self.repo}\n/auditar\nsim\n/sair\n")
        self.assertEqual(code, 0, error)
        provider.assert_called_once()
        self.assertIn("ID da auditoria: audit_", output)

    def test_invalid_commands_and_missing_arguments_keep_session_alive(self):
        with patch.object(cli, "capture", side_effect=AssertionError("unexpected capture")):
            code, output, _ = self.run_session("/repo\n/escopo\n/modelo\n/relatorio\n"
                                                "/plano extra\n/qualquer\n/sair\n")
        self.assertEqual(code, 0)
        self.assertIn("/ajuda", output)
        self.assertIn("/repo CAMINHO", output)
        self.assertIn("/relatorio AUDIT_ID", output)

    def test_invalid_repo_does_not_replace_the_current_repo(self):
        commands = f"/repo {self.repo}\n/repo {self.root / 'nao-existe'}\n/plano\n/sair\n"
        with patch.object(cli, "review", side_effect=AssertionError("unexpected provider")):
            code, output, error = self.run_session(commands)
        self.assertEqual(code, 0, error)
        self.assertIn("não existe", output.lower())
        self.assertIn("pasta com espacos/a.py", output)

    def test_eof_and_interrupt_exit_without_a_provider_or_traceback(self):
        for commands, expected in (([EOFError], 0), ([KeyboardInterrupt], 130),
                                   (["/auditar", EOFError], 0),
                                   (["/auditar", KeyboardInterrupt], 130)):
            with self.subTest(commands=commands):
                stdout, stderr = io.StringIO(), io.StringIO()
                with patch("builtins.input", side_effect=commands), redirect_stdout(stdout), \
                     redirect_stderr(stderr), patch.object(cli, "review") as provider:
                    code = terminal.session()
                self.assertEqual(code, expected)
                provider.assert_not_called()
                self.assertNotIn("Traceback", stdout.getvalue() + stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
