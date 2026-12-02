"""Anchor report frames in a repository graph and combine seeds with retrieval."""

import re
import tokenize
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from .graph_builder import RepositoryGraph, build_graph
from .representations import RepresentationIndex

FRAME = re.compile(
    r"""^[ \t|]*File[ \t]+(?P<quote>["'])(?P<path>[^\r\n]+?"""
    r"""(?:\r?\n(?![ \t|]*File[ \t]+)[^\r\n]*?)?)(?P=quote),[ \t]*line[ \t]+(?P<line>\d+)"""
    r"""(?:,[ \t]*in[ \t]+(?P<symbol>[^\r\n]+))?""",
    re.MULTILINE,
)
SOURCE_LINE = re.compile(r"\r?\n[ \t]+(\S[^\r\n]*)")
ELEMENT = re.compile(
    r"\b\w+\.py\b|\b[A-Za-z_]\w*\(\)|\b[A-Za-z_]\w*\.\w+\b|\b\w+_\w+\b"
)


@dataclass
class Frame:
    path: str
    line: int
    symbol: str
    status: str
    node: str | None = None
    resolved_line: int | None = None


def _paths(raw: str, index: RepositoryGraph) -> list[str]:
    path = PurePosixPath(raw.replace("\\", "/")).as_posix()
    if index.root and PurePosixPath(path).is_relative_to(index.root):
        path = PurePosixPath(path).relative_to(index.root).as_posix()
        return [path] if path in index.spans else []
    if path in index.spans:
        return [path]
    matches = [p for p in index.spans if "/" in p and path.endswith("/" + p)]
    if matches:
        longest = max(len(p) for p in matches)
        return [p for p in matches if len(p) == longest]
    if not path.startswith("/") and not re.match(r"^[A-Za-z]:/", path):
        return [p for p in index.spans if p.endswith("/" + path)]
    # Installed packages commonly omit the checkout's src/ prefix.
    return [
        p
        for p in index.spans
        if p.startswith("src/") and "/" in p[4:] and path.endswith("/" + p[4:])
    ]


def _relocate(frame, path, index, source_line):
    """Accept line drift only with unique verbatim evidence inside the reported function."""
    if not source_line or not frame.symbol or index.root is None:
        return
    code = source_line.group(1).strip()
    with tokenize.open(index.root / path) as stream:
        matches = []
        for lineno, line in enumerate(stream, 1):
            if line.strip() != code:
                continue
            node = index.locate(path, lineno)
            if node:
                data = index.graph.nodes[node]
                name = data["qualname"]
                if data["kind"] == "function" and frame.symbol in (
                    name,
                    name.split(".")[-1],
                ):
                    matches.append((node, lineno))
                    if len(matches) > 1:
                        return
    if matches:
        frame.node, frame.resolved_line = matches[0]
        frame.status = "relocated"


def analyze_report(report: str, index: RepositoryGraph) -> tuple[str, list[Frame]]:
    frames = []
    for match in FRAME.finditer(report):
        raw, number, symbol = match.group("path", "line", "symbol")
        frame = Frame(
            "".join(raw.splitlines()), int(number), (symbol or "").strip(), "unmapped"
        )
        frames.append(frame)
        paths = _paths(frame.path, index)
        if len(paths) > 1:
            frame.status = "ambiguous"
        elif paths:
            key = index.locate(paths[0], frame.line)
            if key is None:
                frame.status = "out_of_range"
                _relocate(
                    frame, paths[0], index, SOURCE_LINE.match(report, match.end())
                )
                continue
            qualname = index.graph.nodes[key]["qualname"]
            if frame.symbol == "<module>":
                key = paths[0]
            elif frame.symbol and frame.symbol not in {
                qualname,
                qualname.split(".")[-1],
            }:
                frame.status = "symbol_mismatch"
                _relocate(
                    frame, paths[0], index, SOURCE_LINE.match(report, match.end())
                )
                continue
            frame.status, frame.node, frame.resolved_line = "matched", key, frame.line
    if frames or "Traceback (most recent call last):" in report:
        return "ST", frames
    if ELEMENT.search(report):
        return "PE", frames
    # Recognize standalone repository identifiers such as L031 and CamelCase classes.
    words = set(re.findall(r"\b[A-Za-z]\w*\b", report))
    distinctive = {
        word for word in words if re.search(r"[a-z][A-Z]|[A-Za-z][0-9]", word)
    }
    if distinctive:
        names = {PurePosixPath(path).stem for path in index.spans}
        names.update(
            data["qualname"].split(".")[-1] for _, data in index.graph.nodes(data=True)
        )
        if distinctive & names:
            return "PE", frames
    return "NL", frames


def retrieve(root: Path, report: str, *, top_k: int = 10) -> dict:
    if top_k < 1 or not report.strip():
        raise ValueError("Supply a nonblank report and a positive top_k")
    return rank_seeds(root, build_graph(root), report, top_k=top_k)


def rank_seeds(root: Path, index: RepositoryGraph, report: str, *, top_k: int) -> dict:
    """Rank seeds on an existing graph so exploration sees the same nodes and edges."""
    hits = RepresentationIndex(root, index).search(report, pool_size=max(50, top_k))
    return seed_hits(index, report, hits, top_k=top_k)


def seed_hits(index: RepositoryGraph, report: str, hits: dict, *, top_k: int) -> dict:
    report_type, frames = analyze_report(report, index)
    seeds = {}
    for frame in reversed(frames):
        if frame.node:
            seeds.setdefault(frame.node, "frame")
    for target in list(seeds):
        for caller in sorted(index.graph.predecessors(target)):
            evidence = index.graph[caller][target]["evidence"]
            if any(item["kind"] == "CALLS" for item in evidence):
                seeds.setdefault(caller, "caller")
    for node in hits:
        seeds.setdefault(node, "retrieval")

    suspects = []
    for node, reason in list(seeds.items())[:top_k]:
        data = index.graph.nodes[node]
        hit = hits.get(node)
        suspects.append(
            {
                "node": node,
                "path": data["path"],
                "symbol": data["qualname"],
                "start": data["start"],
                "end": data["end"],
                "reason": reason,
                "rrf_score": hit.score if hit else 0.0,
                "view_ranks": hit.ranks if hit else {},
            }
        )
    files = dict.fromkeys(index.graph.nodes[node]["path"] for node in seeds)
    return {
        "report_type": report_type,
        "frames": [asdict(f) for f in frames],
        "suspects": suspects,
        "ranked_files": list(files)[:top_k],
        "diagnostics": index.diagnostics,
    }
