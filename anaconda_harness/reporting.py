"""Local, static exports of audit observations and their literal evidence."""
from __future__ import annotations

import html
import ntpath
import os
import re

from .snapshot import _scope


_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#+.!|~=>:\-])")


def _literal(value) -> str:
    """Keep untrusted text out of Markdown/HTML structure and autolinks."""
    if value is None:
        return "não informado"
    text = str(value).replace("\r\n", "\n")
    text = "".join(
        " ⏎ " if char in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"
        else " ⇥ " if char == "\t"
        else f"\\u{ord(char):04x}" if ord(char) < 32 or 127 <= ord(char) < 160
        else char
        for char in text
    )
    return _MARKDOWN.sub(r"\\\1", html.escape(text, quote=True))


def markdown(report: dict) -> str:
    """Render a maintainer-facing report as inert Markdown; do not publish it."""
    if not isinstance(report, dict):
        raise ValueError("report must be an object")

    lines = [
        "# ANACONDA — Relatório de revisão estática",
        "",
        "Apenas a correspondência literal com a fonte foi verificada. "
        "As observações são hipóteses para revisão humana; o código não foi executado.",
        "",
        "## Metadados",
    ]
    for field, label in (
        ("audit_id", "Auditoria"), ("repository", "Repositório"),
        ("commit", "Commit original"), ("scope", "Escopo solicitado"),
        ("provider", "Provedor"), ("model", "Modelo"),
        ("access_program_requested", "Programa solicitado"),
        ("started_at", "Início"), ("finished_at", "Término"),
        ("timeout_seconds", "Limite em segundos"), ("method", "Método"),
        ("evidence_check", "Verificação da evidência"),
    ):
        lines.append(f"- {label}: {_literal(report.get(field))}")

    coverage = report.get("coverage")
    coverage = coverage if isinstance(coverage, dict) else {}
    submitted = coverage.get("submitted")
    lines.extend(["", "## Escopo e cobertura", "Arquivos enviados para inspeção:"])
    if isinstance(submitted, list):
        lines.extend(f"- {_literal(path)}" for path in submitted)
        if not submitted:
            lines.append("- Nenhum arquivo registrado.")
    else:
        lines.append("- Não informado.")
    lines.append(f"- Bytes de fonte enviados: {_literal(coverage.get('source_bytes'))}")
    skipped = coverage.get("skipped")
    if isinstance(skipped, dict):
        lines.append("Omissões registradas:")
        lines.extend(f"- {_literal(reason)}: {_literal(count)}" for reason, count in
                     sorted(skipped.items(), key=lambda item: str(item[0])))
        if not skipped:
            lines.append("- Nenhuma omissão registrada.")
    else:
        lines.append("Omissões: não informadas.")

    lines.extend(["", "## Resumo", _literal(report.get("summary")), "", "## Fontes, hipóteses e recomendações"])
    findings = report.get("findings")
    if not isinstance(findings, list):
        lines.append("Observações não informadas.")
    elif not findings:
        lines.append("Nenhuma observação registrada. A ausência de observações não comprova segurança.")
    else:
        for index, finding in enumerate(findings, 1):
            if not isinstance(finding, dict):
                raise ValueError("each finding must be an object")
            lines.extend([
                "", f"### Observação {index}",
                f"- Identificador: {_literal(finding.get('finding_id'))}",
                f"- Fonte: {_literal(finding.get('path'))}",
                f"- Linha original: {_literal(finding.get('line'))}",
                f"- Citação literal: {_literal(finding.get('quote'))}",
                f"- Hipótese: {_literal(finding.get('observation'))}",
                f"- Recomendação: {_literal(finding.get('recommendation'))}",
            ])

    lines.extend(["", "## Limitações", "- Inspeção estática e parcial; não há validação de comportamento ou risco."])
    limitations = report.get("limitations")
    if isinstance(limitations, list):
        lines.extend(f"- {_literal(limit)}" for limit in limitations)
        if not limitations:
            lines.append("- Nenhuma limitação adicional registrada.")
    else:
        lines.append("- Limitações adicionais não informadas.")
    return "\n".join(lines) + "\n"


def _within_scope(path: str, scope: str) -> bool:
    return scope == "." or path == scope or path.startswith(scope + "/")


def _valid_path(path) -> bool:
    return (isinstance(path, str) and bool(path) and "\\" not in path and "\0" not in path
            and not path.startswith("/") and not ntpath.splitdrive(path)[0]
            and all(part not in {"", ".", ".."} for part in path.split("/")))


def compare_evidence(report: dict, snapshot) -> dict:
    """Compare recorded quotes with a supplied snapshot, without I/O or state changes.

    A unique literal occurrence is located on its original or a different line.
    Multiple occurrences are ambiguous, including overlaps and repetitions on the
    original line. Missing files are outside coverage; absent quotes are only
    changed evidence, never a verdict on the underlying observation.
    """
    if not isinstance(report, dict):
        raise ValueError("report must be an object")
    repository = report.get("repository")
    try:
        current_repository = os.fspath(snapshot.repo)
        current_commit = snapshot.commit
        current_scope = _scope(snapshot.scope)
        files = snapshot.files
        skipped = snapshot.skipped
    except (AttributeError, TypeError):
        raise ValueError("invalid snapshot") from None
    if (not isinstance(repository, str) or not os.path.isabs(repository)
            or not isinstance(current_repository, str) or not os.path.isabs(current_repository)
            or os.path.normcase(os.path.normpath(repository)) != os.path.normcase(os.path.normpath(current_repository))):
        raise ValueError("snapshot repository differs from report repository")
    original_commit = report.get("commit")
    original_scope = _scope(report.get("scope"))
    if not isinstance(original_commit, str) or not original_commit or not isinstance(current_commit, str) or not current_commit:
        raise ValueError("both commits must be recorded")
    if (not isinstance(files, dict) or not all(_valid_path(path) and isinstance(text, str) for path, text in files.items())
            or not isinstance(skipped, dict) or not all(isinstance(key, str) and type(count) is int and count >= 0
                                                       for key, count in skipped.items())):
        raise ValueError("invalid snapshot coverage")
    findings = report.get("findings")
    if not isinstance(findings, list):
        raise ValueError("findings must be a list")

    compared = []
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValueError("each finding must be an object")
        path, line, quote = finding.get("path"), finding.get("line"), finding.get("quote")
        if (not _valid_path(path) or type(line) is not int or line < 1 or not isinstance(quote, str)
                or not quote.strip() or "\0" in quote or len(quote.splitlines()) != 1
                or "\n" in quote or "\r" in quote):
            raise ValueError("invalid finding evidence")
        matching_lines = []
        occurrences = 0
        if not _within_scope(path, current_scope) or path not in files:
            status = "out_of_coverage"
        else:
            for number, source_line in enumerate(files[path].split("\n"), 1):
                source_line = source_line.removesuffix("\r")
                position = source_line.find(quote)
                if position < 0:
                    continue
                matching_lines.append(number)
                while position >= 0:
                    occurrences += 1
                    position = source_line.find(quote, position + 1)
            if occurrences > 1:
                status = "ambiguous"
            elif occurrences == 0:
                status = "evidence_changed"
            elif matching_lines[0] == line:
                status = "same_line"
            else:
                status = "moved_line"
        compared.append({
            "finding_id": finding.get("finding_id"), "path": path, "original_line": line,
            "quote": quote, "status": status, "matching_lines": matching_lines,
            "matching_occurrences": occurrences,
        })

    return {
        "audit_id": report.get("audit_id"), "repository": repository,
        "original_commit": original_commit, "current_commit": current_commit,
        "original_scope": original_scope, "current_scope": current_scope,
        "coverage": {"submitted": sorted(path for path in files if _within_scope(path, current_scope)),
                     "skipped": dict(sorted(skipped.items()))},
        "limitations": [
            "A comparação verifica apenas a presença literal no snapshot fornecido, sem executar o alvo.",
            "Evidência alterada ou fora da cobertura não demonstra correção da hipótese.",
            "Ocorrências repetidas impedem associar a citação a uma única localização.",
        ],
        "findings": compared,
    }
