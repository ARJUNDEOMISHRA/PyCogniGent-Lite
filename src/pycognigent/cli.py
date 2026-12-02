"""Inspect a repository graph from the command line."""

import argparse
import json
from collections import Counter
from pathlib import Path

from .click2cause import localize
from .evaluator import evaluate
from .graph_builder import build_graph
from .live_provider import LiveProviderError
from .seeder import retrieve
from .snapshots import prepare


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pycognigent")
    commands = parser.add_subparsers(dest="command", required=True)
    graph = commands.add_parser(
        "graph", help="index Python source and summarize the graph"
    )
    graph.add_argument("repository", type=Path)
    search = commands.add_parser("retrieve", help="rank files and symbols for a report")
    explore = commands.add_parser(
        "localize", help="explore and validate localization hypotheses"
    )
    explore.add_argument(
        "--provider",
        choices=("offline", "openai-compatible"),
        default="offline",
        help="Explicitly select live inference to send source excerpts to the configured endpoint",
    )
    explore.add_argument("--roots", type=int, default=3)
    explore.add_argument("--max-visits", type=int, default=24)
    explore.add_argument("--max-depth", type=int, default=3)
    for command in (search, explore):
        command.add_argument("repository", type=Path)
        reports = command.add_mutually_exclusive_group(required=True)
        reports.add_argument("--report", help="issue text or traceback")
        reports.add_argument(
            "--report-file", type=Path, help="UTF-8 issue text or traceback file"
        )
        command.add_argument("--top-k", type=int, default=10)
    fetch = commands.add_parser(
        "prepare-eval", help="download and verify pinned Python snapshots"
    )
    bench = commands.add_parser("evaluate", help="score the frozen cohort offline")
    bench.add_argument("--output", type=Path, help="write the JSON report to this path")
    for command in (fetch, bench):
        command.add_argument(
            "--manifest", type=Path, default=Path("data/eval_subset.json")
        )
        command.add_argument("--cache", type=Path, default=Path("data/cache/snapshots"))
    args = parser.parse_args(argv)
    if args.command in {"prepare-eval", "evaluate"}:
        try:
            if args.command == "prepare-eval":
                prepare(args.manifest, args.cache)
                return 0
            result = json.dumps(evaluate(args.manifest, args.cache), indent=2) + "\n"
            if args.output:
                args.output.write_text(result, encoding="utf-8")
            else:
                print(result, end="")
        except (OSError, ValueError, KeyError) as exc:
            parser.error(str(exc))
        return 0
    if not args.repository.is_dir():
        parser.error(f"Repository directory does not exist: {args.repository}")
    if args.command in {"retrieve", "localize"}:
        try:
            report = (
                args.report_file.read_text(encoding="utf-8")
                if args.report_file
                else args.report
            )
            if args.command == "localize":
                ranking = localize(
                    args.repository,
                    report,
                    top_k=args.top_k,
                    roots=args.roots,
                    provider=args.provider,
                    max_visits=args.max_visits,
                    max_depth=args.max_depth,
                )
            else:
                ranking = retrieve(args.repository, report, top_k=args.top_k)
        except (OSError, ValueError, LiveProviderError) as exc:
            parser.error(str(exc))
        print(json.dumps(ranking, indent=2))
        return 0
    result = build_graph(args.repository)
    nodes = Counter(data["kind"] for _, data in result.graph.nodes(data=True))
    evidence = Counter(
        item["kind"]
        for _, _, data in result.graph.edges(data=True)
        for item in data["evidence"]
    )
    print(
        json.dumps(
            {"nodes": nodes, "evidence": evidence, "diagnostics": result.diagnostics},
            sort_keys=True,
            indent=2,
        )
    )
    return 0
