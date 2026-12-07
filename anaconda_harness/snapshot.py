"""Take bounded, literal snapshots of source files from a Git commit."""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import dataclass
import ntpath
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import subprocess
from threading import Event, Thread
import time


SOURCE_EXTENSIONS = frozenset({
    ".bash", ".c", ".cc", ".cpp", ".cs", ".css", ".dart", ".erl", ".ex",
    ".exs", ".go", ".h", ".hpp", ".hrl", ".hs", ".html", ".java", ".js",
    ".jsx", ".kt", ".kts", ".lua", ".m", ".mjs", ".ml", ".mli", ".mm",
    ".php", ".pl", ".ps1", ".py", ".rb", ".rs", ".scala", ".scss", ".sh",
    ".sql", ".svelte", ".swift", ".ts", ".tsx", ".vue", ".zig",
})
MAX_FILE_BYTES = 48 * 1024
MAX_TOTAL_BYTES = 96 * 1024
MAX_FILES = 32
MAX_TREE_ENTRIES = 50_000
MAX_TREE_BYTES = 16 * 1024 * 1024
TIMEOUT_SECONDS = 30

_SECRET_NAMES = frozenset({
    "access_token", "api_key", "apikey", "client-secret", "client_secret",
    "credential", "credentials", "id_dsa", "id_ecdsa", "id_ed25519", "id_rsa",
    "passwd", "password", "passwords", "private_key", "private-key", "secret",
    "secret-key", "secret_key", "secrets", "service-account", "service_account",
    "terraform.tfvars", "token", "tokens",
})
_SECRET_SUFFIXES = (".age", ".asc", ".gpg", ".jks", ".kdbx", ".key", ".keystore", ".p12", ".pfx", ".pem")
_OBJECT_ID = re.compile(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")


@dataclass(frozen=True)
class Snapshot:
    repo: Path
    commit: str
    scope: str
    files: dict[str, str]
    skipped: dict[str, int]


def _scope(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise ValueError("scope must be a relative POSIX path")
    if value.startswith("/") or ntpath.splitdrive(value)[0]:
        raise ValueError("scope must be a relative POSIX path")
    parts = value.split("/")
    if ".." in parts:
        raise ValueError("scope may not traverse parents")
    normalized = "/".join(part for part in parts if part not in ("", ".")) or "."
    try:
        if len(normalized.encode("utf-8")) > 4096:
            raise ValueError("scope is too long")
    except UnicodeEncodeError:
        raise ValueError("scope must be UTF-8") from None
    return normalized


def _environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update({
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        "GIT_TERMINAL_PROMPT": "0",
    })
    return env


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError("Git operation timed out")
    return remaining


def _run(repo: Path, args: list[str], env: dict[str, str], deadline: float, data: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(
            ["git", "--no-pager", "-C", str(repo), *args],
            input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=_remaining(deadline),
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Git operation timed out") from None
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Git command failed") from None
    return result.stdout


def _tree_records(repo: Path, commit: str, scope: str, env: dict[str, str], deadline: float):
    command = ["git", "--no-pager", "--literal-pathspecs", "-C", str(repo), "ls-tree", "-r", "-t", "-z", "--full-tree", commit]
    if scope != ".":
        command.extend(["--", scope])
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
    except OSError:
        raise ValueError("Git tree command failed") from None

    queue: Queue[bytes | None] = Queue(maxsize=2)
    stop = Event()
    read_failed = Event()

    def read_output() -> None:
        try:
            while not stop.is_set():
                chunk = os.read(process.stdout.fileno(), 64 * 1024)
                if not chunk:
                    break
                while not stop.is_set():
                    try:
                        queue.put(chunk, timeout=0.1)
                        break
                    except Full:
                        pass
        except OSError:
            read_failed.set()
        finally:
            while not stop.is_set():
                try:
                    queue.put(None, timeout=0.1)
                    break
                except Full:
                    pass

    reader = Thread(target=read_output, daemon=True)
    reader.start()
    pending = b""
    total = 0
    count = 0
    try:
        while True:
            try:
                chunk = queue.get(timeout=_remaining(deadline))
            except Empty:
                raise ValueError("Git operation timed out") from None
            if chunk is None:
                if read_failed.is_set():
                    raise ValueError("Git tree could not be read")
                break
            total += len(chunk)
            if total > MAX_TREE_BYTES:
                raise ValueError("Git tree exceeds byte limit")
            records = (pending + chunk).split(b"\x00")
            pending = records.pop()
            for record in records:
                count += 1
                if count > MAX_TREE_ENTRIES:
                    raise ValueError("Git tree exceeds entry limit")
                yield record
        if pending or process.wait(timeout=_remaining(deadline)) != 0:
            raise ValueError("Git tree could not be read")
    except subprocess.TimeoutExpired:
        raise ValueError("Git operation timed out") from None
    finally:
        stop.set()
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join()
        process.stdout.close()


def _secret(parts: list[str]) -> bool:
    for part in parts:
        name = part.casefold()
        stem = name.rsplit(".", 1)[0]
        if name in _SECRET_NAMES or stem in _SECRET_NAMES or name.endswith(_SECRET_SUFFIXES):
            return True
        if any(name.startswith(prefix + ".") for prefix in _SECRET_NAMES):
            return True
    return False


def _candidates(repo: Path, commit: str, scope: str, env: dict[str, str], deadline: float, missing_ok: bool):
    scope_bytes = scope.encode("utf-8")
    found = scope == "."
    skipped: Counter[str] = Counter()
    candidates: list[tuple[str, bytes]] = []
    with closing(_tree_records(repo, commit, scope, env, deadline)) as records:
        for record in records:
            try:
                header, raw_path = record.split(b"\t", 1)
                mode, kind, oid = header.split(b" ")
            except ValueError:
                raise ValueError("invalid Git tree") from None
            if not _OBJECT_ID.fullmatch(oid):
                raise ValueError("invalid Git tree object")
            if scope != "." and raw_path != scope_bytes and not raw_path.startswith(scope_bytes + b"/"):
                continue
            if raw_path == scope_bytes:
                found = True
            if mode == b"040000" and kind == b"tree":
                continue
            try:
                path = raw_path.decode("utf-8")
            except UnicodeDecodeError:
                skipped["path_encoding"] += 1
                continue
            parts = path.split("/")
            if any(part in ("", ".", "..") for part in parts) or "\\" in path:
                skipped["invalid_path"] += 1
            elif any(part.startswith(".") for part in parts):
                skipped["hidden"] += 1
            elif _secret(parts):
                skipped["secret"] += 1
            elif mode == b"120000":
                skipped["symlink"] += 1
            elif mode == b"160000" or kind == b"commit":
                skipped["submodule"] += 1
            elif kind != b"blob" or mode not in (b"100644", b"100755"):
                skipped["other"] += 1
            elif "." not in parts[-1] or "." + parts[-1].rpartition(".")[2].casefold() not in SOURCE_EXTENSIONS:
                skipped["extension"] += 1
            else:
                candidates.append((path, oid))
    if not found:
        if missing_ok:
            return [], Counter({"scope_absent": 1})
        raise ValueError("scope is absent from HEAD")
    return candidates, skipped


def _read_files(repo: Path, candidates: list[tuple[str, bytes]], skipped: Counter[str], env: dict[str, str], deadline: float) -> dict[str, str]:
    if not candidates:
        return {}
    request = b"".join(oid + b"\n" for _, oid in candidates)
    response = _run(repo, ["cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"], env, deadline, request)
    lines = response.splitlines()
    if len(lines) != len(candidates):
        raise ValueError("Git objects could not be inspected")
    selected: list[tuple[str, bytes, int]] = []
    total = 0
    for (path, oid), line in zip(candidates, lines):
        fields = line.split(b" ")
        if len(fields) != 3 or fields[0] != oid or fields[1] != b"blob" or not fields[2].isdigit() or len(fields[2]) > 20:
            raise ValueError("invalid Git blob metadata")
        size = int(fields[2])
        if size > MAX_FILE_BYTES:
            skipped["file_size"] += 1
        elif len(selected) >= MAX_FILES:
            skipped["file_limit"] += 1
        elif total + size > MAX_TOTAL_BYTES:
            skipped["total_size"] += 1
        else:
            selected.append((path, oid, size))
            total += size
    if not selected:
        return {}
    request = b"".join(oid + b"\n" for _, oid, _ in selected)
    response = _run(repo, ["cat-file", "--batch"], env, deadline, request)
    files: dict[str, str] = {}
    offset = 0
    for path, oid, size in selected:
        end = response.find(b"\n", offset)
        if end < 0 or response[offset:end] != oid + b" blob " + str(size).encode("ascii"):
            raise ValueError("invalid Git blob response")
        offset = end + 1
        contents = response[offset:offset + size]
        offset += size
        if len(contents) != size or response[offset:offset + 1] != b"\n":
            raise ValueError("invalid Git blob response")
        offset += 1
        if any((byte < 32 and byte not in (9, 10, 12, 13)) or byte == 127 for byte in contents):
            skipped["binary"] += 1
            continue
        try:
            files[path] = contents.decode("utf-8")
        except UnicodeDecodeError:
            skipped["encoding"] += 1
    if offset != len(response):
        raise ValueError("invalid Git blob response")
    return files


def capture(repo: Path, scope: str, *, missing_ok: bool = False) -> Snapshot:
    """Read eligible source blobs from HEAD without inspecting worktree files.

    Scope is a literal POSIX path relative to the repository root. Its tree is
    inventoried before filtering, and an excessive or unreadable tree
    rejects the capture. Skip counts apply to leaf entries, with the first
    applicable filter winning. File and byte budgets are reserved before blob
    contents are examined, so binary or non-UTF-8 blobs also consume budget.
    """
    normalized = _scope(scope)
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        location = Path(repo).resolve(strict=True)
    except (OSError, TypeError, RuntimeError):
        raise ValueError("invalid repository path") from None
    if not location.is_dir():
        raise ValueError("invalid repository path")
    env = _environment()
    root_bytes = _run(location, ["rev-parse", "--show-toplevel"], env, deadline)
    try:
        root = Path(root_bytes.decode("utf-8").rstrip("\n")).resolve(strict=True)
    except (OSError, UnicodeError, RuntimeError):
        raise ValueError("invalid repository root") from None
    if not location.is_relative_to(root) or not (root / normalized).is_relative_to(location):
        raise ValueError("O escopo ultrapassa o diretório indicado em --repo. Informe a raiz Git e o escopo autorizado.")
    commit_bytes = _run(root, ["rev-parse", "--verify", "HEAD^{commit}"], env, deadline).strip()
    if not _OBJECT_ID.fullmatch(commit_bytes):
        raise ValueError("invalid HEAD commit")
    commit = commit_bytes.decode("ascii")
    candidates, skipped = _candidates(root, commit, normalized, env, deadline, missing_ok)
    files = _read_files(root, candidates, skipped, env, deadline)
    return Snapshot(root, commit, normalized, files, dict(skipped))
