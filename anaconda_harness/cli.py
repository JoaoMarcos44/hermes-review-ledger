"""Command-line orchestration, evidence checks and report export."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

from review_ledger.models import LedgerError

from .codex import TIMEOUT_SECONDS, render_prompt, review
from .ledger import load, save
from .planning import plan
from .reporting import compare_evidence, markdown
from .snapshot import capture
from .workflow import prior_coverage, status, transition


DEFAULT_MODEL = "gpt-6.2-astra"


@contextmanager
def audit_lock(data_dir: Path):
    """One live provider invocation per ledger directory; the OS releases on exit."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / ".anaconda.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Não foi possível obter o bloqueio exclusivo do Ledger. "
                             "Confira se já há uma auditoria em andamento.") from exc
        yield


def _text(value, max_chars):
    return isinstance(value, str) and 0 < len(value) <= max_chars and bool(value.strip()) and "\0" not in value


def verify(answer: dict, files: dict[str, str]) -> None:
    """Only a matching source reference is verified. Observations remain hypotheses."""
    if not isinstance(answer, dict) or set(answer) != {"summary", "findings", "limitations"}:
        raise ValueError("A resposta deve conter summary, findings e limitations.")
    limits = answer["limitations"]
    if (not _text(answer["summary"], 4000) or not isinstance(limits, list) or len(limits) > 16
            or not all(_text(limit, 2000) for limit in limits)):
        raise ValueError("Resumo ou limitações inválidos.")
    findings = answer["findings"]
    if not isinstance(findings, list) or len(findings) > 32:
        raise ValueError("Lista de observações inválida.")
    for item in findings:
        if not isinstance(item, dict) or set(item) != {"path", "line", "quote", "observation", "recommendation"}:
            raise ValueError("Campos de uma observação inválidos.")
        path, n, quote = item["path"], item["line"], item["quote"]
        if (not _text(path, 2048) or path not in files or type(n) is not int or
                not _text(quote, 2000) or len(quote.splitlines()) != 1 or "\n" in quote or "\r" in quote
                or not _text(item["observation"], 4000) or not _text(item["recommendation"], 4000)):
            raise ValueError("Observação sem citação válida dentro do escopo.")
        lines = files[path].split("\n")
        if n < 1 or n > len(lines) or quote not in lines[n - 1].removesuffix("\r"):
            raise ValueError("A citação não corresponde à linha indicada no commit.")


def _repository_action(args):
    if not args.authorized:
        raise ValueError("Informe --authorized para usar o repositório indicado.")
    if args.compare:
        original = load(args.ledger_dir, args.compare)
        if args.scope is not None and args.scope != original["scope"]:
            raise ValueError("A comparação usa o escopo registrado na auditoria.")
        snap = capture(args.repo, original["scope"], missing_ok=True)
        return compare_evidence(original, snap)
    if not args.scope:
        raise ValueError("Informe --scope para selecionar arquivos do commit.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}", args.model):
        raise ValueError("Identificador de modelo inválido.")
    with nullcontext() if args.plan else audit_lock(args.ledger_dir):
        snap = capture(args.repo, args.scope)
        previous = prior_coverage(args.ledger_dir, str(snap.repo), paths=list(snap.files))
        selected, planning = plan(snap.files, args.budget_tokens, previous, render_prompt)
        digests = planning.pop("digests")
        skipped = dict(snap.skipped)
        if omitted := len(snap.files) - len(selected):
            skipped["prompt_budget"] = omitted
        base = {"harness": "ANACONDA", "repository": str(snap.repo), "commit": snap.commit,
                "scope": snap.scope, "provider": "codex-exec", "model": args.model,
                "access_program_requested": "daybreak_blue" if args.blue else "default",
                "planning": planning}
        if args.plan:
            return {**base, "mode": "offline_plan", "selected": list(selected), "skipped": skipped}
        if not selected:
            raise ValueError("Nenhuma fonte cabe no escopo e orçamento. Omissões: " + json.dumps(skipped))
        started = datetime.now(timezone.utc).isoformat()
        answer, usage = review(selected, args.model, args.blue)
        verify(answer, selected)
        return save(args.ledger_dir, {
            **base, "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
            "timeout_seconds": TIMEOUT_SECONDS, "provider_usage": usage, "method": "static_inspection",
            "evidence_check": "literal_source_line", "coverage": {
                "submitted": list(selected), "skipped": skipped, "digests": digests,
                "source_bytes": sum(len(s.encode("utf-8")) for s in selected.values()),
            }, **answer,
        })


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        from .terminal import session
        return session()

    parser = argparse.ArgumentParser(
        prog="anaconda",
        description="ANACONDA · auditoria estática. Execute anaconda sem argumentos para abrir o terminal interativo.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--repo", type=Path, help="repositório Git autorizado")
    mode.add_argument("--report", metavar="AUDIT_ID", help="recuperar relatório salvo")
    mode.add_argument("--status", metavar="FINDING_ID", help="consultar estado e histórico")
    mode.add_argument("--transition", metavar="FINDING_ID", help="registrar decisão humana")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--plan", action="store_true", help="planejar em modo offline")
    action.add_argument("--compare", metavar="AUDIT_ID", help="conferir citações salvas contra HEAD")
    parser.add_argument("--scope", help="arquivo ou diretório relativo ao repositório em HEAD")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="modelo solicitado ao Codex")
    parser.add_argument("--budget-tokens", type=int, default=32_000,
                        help="reserva do prompt local, uma unidade por byte UTF-8 (padrão 32000)")
    parser.add_argument("--blue", action="store_true", help="solicitar o programa oficial Daybreak Blue")
    parser.add_argument("--authorized", action="store_true",
                        help="confirmar autorização do escopo e, na auditoria online, do envio ao Codex")
    parser.add_argument("--ledger-dir", type=Path, default=Path(".anaconda"),
                        help="diretório de dados do Ledger (padrão: .anaconda no diretório atual)")
    parser.add_argument("--to", metavar="STATE", help="estado solicitado pelo operador")
    parser.add_argument("--note", help="justificativa da transição")
    parser.add_argument("--format", choices=("json", "markdown"), default="json", help="formato do relatório")
    args = parser.parse_args(argv)
    try:
        if (args.plan or args.compare) and args.repo is None:
            raise ValueError("--plan e --compare exigem --repo.")
        if (args.to or args.note) and not args.transition:
            raise ValueError("--to e --note exigem --transition.")
        if args.format == "markdown" and (args.plan or args.compare or args.status or args.transition):
            raise ValueError("O formato Markdown se aplica ao relatório da auditoria.")
        if args.report is not None:
            result = load(args.ledger_dir, args.report)
        elif args.status is not None:
            result = status(args.ledger_dir, args.status)
        elif args.transition is not None:
            if not args.to or not args.note:
                raise ValueError("Informe o estado em --to e a justificativa em --note.")
            result = transition(args.ledger_dir, args.transition, args.to, args.note)
        else:
            result = _repository_action(args)
        print(markdown(result) if args.format == "markdown" else json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (LedgerError, ValueError, OSError, RecursionError) as exc:
        print(f"ANACONDA: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("ANACONDA: revisão interrompida.", file=sys.stderr)
        return 130
