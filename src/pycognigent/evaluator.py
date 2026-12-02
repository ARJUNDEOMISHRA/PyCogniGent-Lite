"""Offline paired file-localization evaluation on pinned, clean Python sources."""

import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path
from statistics import fmean

from .click2cause import explore_seeds
from .graph_builder import build_graph
from .representations import RepresentationIndex
from .seeder import seed_hits
from .snapshots import snapshot_path, verify

METHODS = ("source_bm25", "rrf", "seeded_rrf", "click2cause")


def score_files(ranking, gold_files):
    """Score the entire returned ranking. Unretrieved relevant files contribute zero."""
    gold = set(gold_files)
    if not gold:
        raise ValueError("Expected at least one gold file")
    ranks = [i for i, path in enumerate(dict.fromkeys(ranking), 1) if path in gold]
    return {
        "AP": sum(n / rank for n, rank in enumerate(ranks, 1)) / len(gold),
        "RR": 1 / ranks[0] if ranks else 0.0,
        **{f"Hit@{k}": int(bool(ranks) and ranks[0] <= k) for k in (1, 5, 10)},
    }


def predict(root, report):
    """The inference boundary accepts only pre-fix source and the original issue."""
    graph = build_graph(root)
    index = RepresentationIndex(root, graph)
    lexical = index.search(report, views=("SOURCE",))
    fused = index.search(report)
    seeded = seed_hits(graph, report, fused, top_k=len(graph.graph))
    # Match the public localize command's default input pool and visit budget.
    explorer_input = {**seeded, "suspects": seeded["suspects"][:50]}
    full = explore_seeds(graph, report, explorer_input, top_k=24)

    def files(hits):
        return list(dict.fromkeys(graph.graph.nodes[n]["path"] for n in hits))

    rankings = {
        "source_bm25": files(lexical),
        "rrf": files(fused),
        "seeded_rrf": seeded["ranked_files"],
        "click2cause": full["ranked_files"],
    }
    return {
        "report_type": full["report_type"],
        "trace_frames": len(full["frames"]),
        "matched_frames": sum(frame["node"] is not None for frame in full["frames"]),
        "visits": full["visits"],
        "parse_diagnostics": graph.diagnostics,
        "indexed_files": len(graph.spans),
        "rankings": rankings,
    }


def summarize(rows):
    names = {"MAP": "AP", "MRR": "RR", **{f"Hit@{n}": f"Hit@{n}" for n in (1, 5, 10)}}
    return {
        "cases": len(rows),
        "methods": {
            method: {
                label: fmean(row["metrics"][method][metric] for row in rows)
                if rows
                else None
                for label, metric in names.items()
            }
            for method in METHODS
        },
    }


def evaluate(manifest: Path, cache: Path) -> dict:
    payload = manifest.read_bytes()
    cases = json.loads(payload)["cases"]
    if not cases or len({(c["dataset"], c["id"]) for c in cases}) != len(cases):
        raise ValueError("Expected a nonempty manifest of distinct cases")
    rows = []
    for case in cases:
        root = snapshot_path(cache, case)
        verify(root, case)
        prediction = predict(root, case["report"])
        gold = sorted(set(case["gold_files"]))
        row = {
            "id": case["id"],
            "dataset": case["dataset"],
            "base_commit": case["base_commit"],
            "gold_files": gold,
            **prediction,
            "metrics": {
                m: score_files(paths, gold)
                for m, paths in prediction["rankings"].items()
            },
        }
        rows.append(row)
    groups = {
        "all": rows,
        "ST": [r for r in rows if r["report_type"] == "ST"],
        "multi_file": [r for r in rows if len(r["gold_files"]) > 1],
    }
    for name in sorted({r["dataset"] for r in rows}):
        groups[name] = [r for r in rows if r["dataset"] == name]
    return {
        "runtime": {
            "python": platform.python_version(),
            **{name: version(name) for name in ("networkx", "numpy", "rank-bm25")},
        },
        "settings": {
            "pool_per_view": 50,
            "rrf_constant": 60,
            "roots": 3,
            "max_visits": 24,
            "max_depth": 3,
            "provider": "offline",
            "root_schedule": "round_robin",
            "root_selection": "distinct_files_first",
            "frame_relocation": "unique_statement_and_function",
        },
        "manifest_sha256": hashlib.sha256(payload).hexdigest(),
        "summary": {name: summarize(group) for name, group in groups.items()},
        "cases": rows,
    }
