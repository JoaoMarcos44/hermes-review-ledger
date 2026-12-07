"""Interactive, local-first terminal for the existing ANACONDA commands."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path

from . import cli
from .reporting import markdown


_BANNER = r"""
       /^\/^\
     _|__|  o|
    /  / \__/---<
   /__/     \  \
      \      \  \__________
       \______\            \___
               \_______________\~~~~
            ANACONDA
"""

_HELP = """Comandos da sessão
  /ajuda                 mostrar esta ajuda
  /repo CAMINHO          escolher o repositório Git
  /escopo CAMINHO        escolher arquivo ou pasta relativa ao repositório
  /modelo NOME           escolher o modelo do Codex
  /plano                 planejar offline, sem enviar código
  /auditar               revisar com o Codex após confirmação
  /relatorio AUDIT_ID    consultar uma auditoria salva
  /sair                  encerrar a sessão

Os caminhos podem conter espaços e aspas externas são opcionais.
O escopo é relativo à raiz do repositório. A revisão usa o commit HEAD.
"""


def _safe(value: object) -> str:
    """Avoid interpreting terminal control characters in untrusted paths."""
    return "".join(f"\\u{ord(char):04x}" if ord(char) < 32 or 127 <= ord(char) < 160
                   else char for char in str(value))


def _argument(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if value[0] in "\"'":
        if len(value) < 2 or value[-1] != value[0]:
            print("Feche as aspas do argumento e tente novamente.")
            return None
        return value[1:-1].strip() or None
    return value


def _run(args: list[str]) -> dict | None:
    """Use the CLI's validation and services, formatting its JSON for people."""
    output = io.StringIO()
    with redirect_stdout(output):
        code = cli.main(args)
    return json.loads(output.getvalue()) if code == 0 else None


def _show_plan(result: dict) -> None:
    print("\nPlano offline")
    for key, label in (("repository", "Repositório"), ("commit", "Commit"),
                       ("scope", "Escopo"), ("model", "Modelo")):
        print(f"{label}: {_safe(result[key])}")
    selected = result["selected"]
    print(f"Arquivos selecionados: {len(selected)}")
    for path in selected:
        print(f"  - {_safe(path)}")
    planning = result["planning"]
    print(f"Reserva do prompt: {planning['prompt_reserve_bytes']} bytes "
          f"de {planning['budget_tokens']} unidades disponíveis")
    skipped = result["skipped"]
    if skipped:
        print("Omissões: " + ", ".join(f"{_safe(reason)}: {count}" for reason, count in skipped.items()))
    else:
        print("Omissões: nenhuma registrada")


def _show_report(result: dict) -> None:
    print(f"\nID da auditoria: {_safe(result['audit_id'])}")
    print(markdown(result))


def session() -> int:
    """Keep an interactive session in the current terminal until exit or EOF."""
    repo = Path.cwd()
    scope = "."
    model = cli.DEFAULT_MODEL
    print(_BANNER)
    print("Auditoria estática local-first. Digite /ajuda para ver os comandos.")
    print(f"Repositório: {_safe(repo)}\nEscopo: {scope}\nModelo: {model}")
    try:
        while True:
            parts = input("\nanaconda> ").strip().split(maxsplit=1)
            if not parts:
                continue
            command = "/" + parts[0].casefold().lstrip("/")
            value = parts[1] if len(parts) == 2 else ""

            if command in {"/ajuda", "/plano", "/auditar", "/sair"} and value:
                print(f"{command} não recebe argumentos. Veja /ajuda.")
                continue
            if command == "/sair":
                print("Até logo!")
                return 0
            if command == "/ajuda":
                print(_HELP)
                continue
            if command in {"/repo", "/escopo", "/modelo", "/relatorio"}:
                argument = _argument(value)
                if not argument:
                    placeholder = "AUDIT_ID" if command == "/relatorio" else (
                        "NOME" if command == "/modelo" else "CAMINHO")
                    print(f"Use {command} {placeholder}.")
                    continue
                if command == "/repo":
                    try:
                        candidate = Path(argument).expanduser().resolve()
                        if not candidate.is_dir():
                            print("O diretório do repositório não existe.")
                            continue
                    except (OSError, RuntimeError, ValueError) as exc:
                        print(f"Caminho inválido: {_safe(exc)}")
                        continue
                    repo = candidate
                    print(f"Repositório selecionado: {_safe(repo)}")
                elif command == "/escopo":
                    scope = argument.replace("\\", "/")
                    print(f"Escopo selecionado: {_safe(scope)}")
                elif command == "/modelo":
                    model = argument
                    print(f"Modelo selecionado: {_safe(model)}")
                else:
                    result = _run([f"--report={argument}"])
                    if result is not None:
                        _show_report(result)
                continue
            if command not in {"/plano", "/auditar"}:
                print("Comando desconhecido. Digite /ajuda.")
                continue

            args = [f"--repo={repo}", f"--scope={scope}", f"--model={model}"]
            if command == "/plano":
                result = _run([*args, "--plan", "--authorized"])
                if result is not None:
                    _show_plan(result)
                continue

            print("\nA auditoria enviará ao Codex o conteúdo dos arquivos selecionados "
                  "do commit HEAD dentro do escopo. O relatório será salvo em .anaconda "
                  "no diretório em que a sessão foi iniciada.")
            print(f"Repositório: {_safe(repo)}\nEscopo: {_safe(scope)}\nModelo: {_safe(model)}")
            confirmation = input("Autoriza este envio? Digite ENVIAR ou sim: ").strip().casefold()
            if confirmation not in {"enviar", "sim"}:
                print("Auditoria cancelada.")
                continue
            result = _run([*args, "--authorized"])
            if result is not None:
                _show_report(result)
    except EOFError:
        print("\nSessão encerrada.")
        return 0
    except KeyboardInterrupt:
        print("\nSessão interrompida.")
        return 130
