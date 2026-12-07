"""Plan an offline review using source text only, without loading target code."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
import hashlib


_CRITICAL = ("auth", "crypto", "security", "password", "permission", "token",
             "secret", "payment", "session", "database")


def plan(files: dict[str, str], budget_tokens: int, previous: dict[str, str],
         render_prompt: Callable[[dict[str, str]], str]) -> tuple[dict[str, str], dict]:
    """Select whole files and report the planning metrics.

    A module is the set of files directly in a Git-path directory. Directories
    are visited breadth-first, including intermediate directories; only those
    with files are reported. This is a folder map, not an import graph.

    Each module reports paths, file_count, line_count, source_bytes, criticality,
    complexity, previous_coverage, cost, score and selected paths. Criticality is
    1 for paths containing a security-sensitive marker, otherwise 0.25; complexity
    is min(line_count / 200, 1); previous_coverage is the fraction of files with
    matching submitted SHA-256 digests; cost is min(source_bytes / 16000, 1).
    Score = round(30*criticality + 25*complexity + 30*(1-previous_coverage)
                  + 15*(1-cost), 2). These are heuristics, not risk measurements.

    Modules are ranked by descending score, breaking ties in BFS order. Within
    each, previously unchanged files come last and paths break ties. Every
    candidate is rendered in full and skipped if it exceeds the budget.
    The caller's renderer must be deterministic and use the same serialization
    as submission. One budget unit is reserved per UTF-8 prompt byte; this is a
    conservative proxy, not a measurement of a particular model's tokens.
    """
    if type(budget_tokens) is not int or budget_tokens < 0:
        raise ValueError("budget must be a nonnegative integer")
    base_bytes = len(render_prompt({}).encode("utf-8"))
    if base_bytes > budget_tokens:
        raise ValueError("budget is insufficient for instructions")

    children: dict[str, set[str]] = {".": set()}
    groups: dict[str, list[str]] = {}
    for path in sorted(files):
        parent = "."
        for part in path.split("/")[:-1]:
            child = part if parent == "." else parent + "/" + part
            children[parent].add(child)
            children.setdefault(child, set())
            parent = child
        groups.setdefault(parent, []).append(path)

    digests = {path: hashlib.sha256(content.encode("utf-8")).hexdigest()
               for path, content in files.items()}
    modules = []
    queue = deque(["."])
    while queue:
        directory = queue.popleft()
        queue.extend(sorted(children[directory]))
        paths = groups.get(directory, [])
        if not paths:
            continue
        source_bytes = sum(len(files[path].encode("utf-8")) for path in paths)
        line_count = sum(len(files[path].splitlines()) for path in paths)
        criticality = 1.0 if any(marker in path.casefold() for path in paths
                                 for marker in _CRITICAL) else 0.25
        complexity = min(line_count / 200, 1.0)
        coverage = sum(previous.get(path) == digests[path] for path in paths) / len(paths)
        cost = min(source_bytes / 16000, 1.0)
        score = round(30 * criticality + 25 * complexity
                      + 30 * (1 - coverage) + 15 * (1 - cost), 2)
        modules.append({"module": directory, "files": paths, "file_count": len(paths),
                        "line_count": line_count, "source_bytes": source_bytes,
                        "criticality": criticality, "complexity": complexity,
                        "previous_coverage": coverage, "cost": cost,
                        "score": score, "selected": []})

    selected: dict[str, str] = {}
    prompt_bytes = base_bytes
    for module in sorted(modules, key=lambda item: -item["score"]):
        paths = sorted(module["files"],
                       key=lambda path: (previous.get(path) == digests[path], path))
        for path in paths:
            candidate = {**selected, path: files[path]}
            candidate_bytes = len(render_prompt(candidate.copy()).encode("utf-8"))
            if candidate_bytes <= budget_tokens:
                selected = candidate
                prompt_bytes = candidate_bytes
                module["selected"].append(path)

    return selected, {"budget_tokens": budget_tokens,
                      "instructions_reserve_bytes": base_bytes,
                      "prompt_reserve_bytes": prompt_bytes,
                      "digests": {path: digests[path] for path in selected},
                      "modules": modules}
