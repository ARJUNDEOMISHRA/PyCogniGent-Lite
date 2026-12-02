"""Bounded, offline hypothesis exploration over a statically indexed checkout."""

import math
import tokenize
from collections import deque
from dataclasses import asdict, dataclass
from itertools import islice
from pathlib import Path

from .graph_builder import build_graph
from .representations import tokens
from .seeder import rank_seeds

STOP_WORDS = {
    "and",
    "but",
    "call",
    "class",
    "def",
    "errors",
    "file",
    "for",
    "from",
    "into",
    "last",
    "line",
    "most",
    "not",
    "recent",
    "return",
    "self",
    "should",
    "src",
    "test",
    "tests",
    "that",
    "the",
    "this",
    "when",
    "with",
}
EDGE_ORDER = (
    "HANDLES_EXCEPTION",
    "CALLS",
    "MUTATES_STATE",
    "READS_STATE",
    "INHERITS",
    "CONTAINS",
)


def terms(text):
    return {t for t in tokens(text) if len(t) > 2 and t not in STOP_WORDS}


@dataclass(frozen=True)
class Candidate:
    node: str
    path: str
    symbol: str
    start: int
    end: int
    anchor_line: int | None
    snippet_start: int
    snippet: str
    role: str


@dataclass(frozen=True)
class Hypothesis:
    statement: str
    cues: tuple[str, ...]


@dataclass(frozen=True)
class Assessment:
    score: float
    evidence: str

    def __post_init__(self):
        if not math.isfinite(self.score) or not 0 <= self.score <= 1:
            raise ValueError("Provider scores must be finite and between zero and one")


@dataclass(frozen=True)
class Step:
    node: str
    symbol: str
    score: float
    evidence: str


class OfflineProvider:
    """Replace these three role methods to test alternative policies offline."""

    def hypothesize(self, report: str, root: Candidate) -> Hypothesis:
        query = terms(report)
        local = terms(f"{root.path} {root.symbol} {root.role} {root.snippet}")
        cues = tuple(sorted(query & local)[:12] or sorted(query)[:12])
        focus = ", ".join(cues[:5]) or "the reported behavior"
        statement = (
            f"The failure may originate in {root.symbol or root.path} or a direct "
            f"dependency handling {focus}."
        )
        return Hypothesis(statement, cues)

    def assess(
        self, hypothesis: Hypothesis, candidate: Candidate, scratchpad: tuple[Step, ...]
    ) -> Assessment:
        cues = set(hypothesis.cues)
        names = cues & terms(candidate.path + " " + candidate.symbol)
        facts = cues & terms(candidate.role)
        code = cues & terms(candidate.snippet)
        score = (
            0.18
            + 0.26 * bool(names)
            + 0.18 * min(len(facts), 3) / 3
            + 0.23 * min(len(code), 4) / 4
            + 0.32 * bool(candidate.anchor_line)
        )
        matches = ", ".join(sorted(names | facts | code)[:6]) or "none"
        return Assessment(
            round(min(score, 1), 3), f"Hypothesis cues in this location: {matches}"
        )

    def observe(self, report: str, candidate: Candidate) -> Assessment:
        """Fresh report-to-source check, with no hypothesis, scratchpad, or explorer score."""
        query = terms(report)
        identifiers = terms(Path(candidate.path).stem + " " + candidate.symbol)
        named = sorted(identifiers & query)
        code = sorted(terms(candidate.snippet) & query)
        score = (
            0.12
            + 0.33 * bool(named)
            + 0.38 * min(len(code), 5) / 5
            + 0.35 * bool(candidate.anchor_line)
        )
        evidence = (
            f"Source at {candidate.path}:{candidate.snippet_start}. "
            f"matching identifiers {', '.join(named[:4]) or 'none'}. "
            f"matching source terms {', '.join(code[:6]) or 'none'}"
        )
        if candidate.anchor_line:
            evidence += f". Matched checkout line {candidate.anchor_line}"
        return Assessment(round(min(score, 1), 3), evidence)


def _candidate(index, node, anchors, hop):
    data = index.graph.nodes[node]
    start, end = data["start"], data["end"]
    anchor = anchors.get(node)
    focus = anchor or (hop["line"] if hop and hop["source"] == node else start)
    first = max(start, focus - 5)
    with tokenize.open(index.root / data["path"]) as stream:
        snippet = "".join(islice(stream, first - 1, min(end, first + 23)))[:2400]
    role = " ".join([data["docstring"], *dict.fromkeys(data["role_facts"])])[:1200]
    return Candidate(
        node, data["path"], data["qualname"], start, end, anchor, first, snippet, role
    )


def _neighbors(graph, node, ranking):
    """Choose one source-located edge per neighbor; keep its original direction."""
    hops = {}
    for src, dst in [*graph.out_edges(node), *graph.in_edges(node)]:
        other = dst if src == node else src
        if other == node:
            continue
        for item in graph[src][dst]["evidence"]:
            kind = item["kind"]
            key = (EDGE_ORDER.index(kind), src != node, item["line"])
            if other not in hops or key < hops[other][0]:
                hops[other] = (
                    key,
                    {
                        "source": src,
                        "target": dst,
                        "path": graph.nodes[src]["path"],
                        **item,
                    },
                )
    order = sorted(hops, key=lambda n: (hops[n][0][:2], ranking.get(n, math.inf), n))
    return [(n, hops[n][1]) for n in order]


def _root_nodes(seeds, count):
    frames = [seed for seed in seeds if seed["reason"] == "frame"]
    lexical = sorted(seeds, key=lambda seed: -seed["rrf_score"])
    # Each file gets one root before a second frame from that file consumes a slot.
    first_by_file = {}
    for seed in [*frames, *lexical]:
        first_by_file.setdefault(seed["path"], seed["node"])
    order = [*first_by_file.values(), *(seed["node"] for seed in seeds)]
    return list(dict.fromkeys(order))[:count]


def localize(
    root: Path,
    report: str,
    *,
    top_k: int = 10,
    roots: int = 3,
    max_visits: int = 24,
    max_depth: int = 3,
    provider=None,
) -> dict:
    """Rank observer-supported locations and record every visit and prune decision."""
    if min(top_k, roots, max_visits) < 1 or max_depth < 0 or not report.strip():
        raise ValueError(
            "Supply a report, positive top_k, roots and visits, and nonnegative depth"
        )
    from .live_provider import provider_session

    with provider_session(provider) as (chosen, identity):
        root = Path(root)
        index = build_graph(root)
        retrieval = rank_seeds(root, index, report, top_k=max(50, top_k, roots))
        result = explore_seeds(
            index,
            report,
            retrieval,
            top_k=top_k,
            roots=roots,
            max_visits=max_visits,
            max_depth=max_depth,
            provider=chosen,
        )
        result["provider"] = identity
        return result


def explore_seeds(
    index,
    report,
    retrieval,
    *,
    top_k,
    roots=3,
    max_visits=24,
    max_depth=3,
    provider=None,
):
    """Explore precomputed input seeds on the same source graph."""
    seeds = retrieval["suspects"]
    ranking = {s["node"]: i for i, s in enumerate(seeds)}
    anchors = {
        f["node"]: f.get("resolved_line") or f["line"]
        for f in retrieval["frames"]
        if f["node"]
    }
    root_nodes = _root_nodes(seeds, min(max_visits, roots))
    if provider is None:
        provider = OfflineProvider()
    trace, hypotheses, accepted = [], [], {}
    pending = deque()
    for seed in root_nodes:
        seed_location = _candidate(index, seed, anchors, None)
        hypothesis = provider.hypothesize(report, seed_location)
        record = {"root": seed, **asdict(hypothesis), "stop": "visit_budget"}
        hypotheses.append(record)
        pending.append((seed_location, hypothesis, record, [(seed, None, ())]))

    # Interleave one DFS visit per live hypothesis. Each root keeps its own branch stack.
    while pending and len(trace) < max_visits:
        search = pending.popleft()
        seed_location, hypothesis, record, stack = search
        seed = seed_location.node
        node, hop, branch = stack.pop()
        depth = len(branch)
        candidate = (
            seed_location if not branch else _candidate(index, node, anchors, hop)
        )
        assessment = provider.assess(hypothesis, candidate, branch)
        event = {
            "root": seed,
            "node": node,
            "depth": depth,
            "hop": hop,
            "score": assessment.score,
            "evidence": assessment.evidence,
        }
        trace.append(event)
        if branch and assessment.score < branch[-1].score:
            event["action"] = "prune"
        else:
            verdict = provider.observe(report, candidate)
            event.update(
                observer_score=verdict.score,
                observer_evidence=verdict.evidence,
                action="accept" if verdict.score >= 0.5 else "reject",
            )
            if verdict.score >= 0.5:
                priority = (
                    -verdict.score,
                    -assessment.score,
                    ranking.get(node, math.inf),
                    node,
                )
                if node not in accepted or priority < accepted[node][0]:
                    accepted[node] = (
                        priority,
                        {
                            "node": node,
                            "path": candidate.path,
                            "symbol": candidate.symbol,
                            "start": candidate.start,
                            "end": candidate.end,
                            "root": seed,
                            "observer_score": verdict.score,
                            "score": assessment.score,
                            "evidence": verdict.evidence,
                        },
                    )
            if min(assessment.score, verdict.score) >= 0.90:
                record["stop"] = "threshold"
                stack.clear()
            elif depth < max_depth:
                trail = (
                    *branch,
                    Step(node, candidate.symbol, assessment.score, assessment.evidence),
                )
                active = {step.node for step in trail}
                stack.extend(
                    (n, edge, trail)
                    for n, edge in reversed(_neighbors(index.graph, node, ranking))
                    if n not in active
                )
        if stack:
            pending.append(search)
        elif record["stop"] != "threshold":
            record["stop"] = "exhausted"
    suspects = [s for _, s in sorted(accepted.values(), key=lambda pair: pair[0])]
    files = dict.fromkeys(s["path"] for s in suspects)
    return {
        "report_type": retrieval["report_type"],
        "frames": retrieval["frames"],
        "retrieval": {
            "suspects": seeds[:top_k],
            "ranked_files": retrieval["ranked_files"][:top_k],
        },
        "hypotheses": hypotheses,
        "visits": len(trace),
        "trace": trace,
        "suspects": suspects[:top_k],
        "ranked_files": list(files)[:top_k],
        "diagnostics": index.diagnostics,
    }
