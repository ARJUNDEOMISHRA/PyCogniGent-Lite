"""BM25 over complementary repository views with reciprocal rank fusion."""

import re
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

from rank_bm25 import BM25Plus

from .graph_builder import RepositoryGraph

VIEWS = ("STRUCT", "SUMMARY", "SOURCE")
WORDS = re.compile(r"[^\W_]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def tokens(text: str) -> list[str]:
    terms = []
    for word in WORDS.findall(text):
        terms.append(word.casefold())
        parts = CAMEL.split(word)
        if len(parts) > 1:
            terms.extend(part.casefold() for part in parts)
    return terms


@dataclass
class Hit:
    ranks: dict[str, int] = field(default_factory=dict)

    @property
    def score(self) -> float:
        return sum(1 / (60 + rank) for rank in self.ranks.values())


class RepresentationIndex:
    def __init__(self, root: Path, index: RepositoryGraph):
        graph = index.graph
        self.nodes = []
        corpora = {view: [] for view in VIEWS}
        for path in sorted(index.spans):
            with tokenize.open(Path(root) / path) as stream:
                lines = stream.read().split("\n")
            for node in sorted(index.spans[path]):
                data = graph.nodes[node]
                name = data["qualname"] or path
                signature = data.get("signature", "")
                members = [
                    graph.nodes[child]["qualname"]
                    for child, edge in graph[node].items()
                    if any(item["kind"] == "CONTAINS" for item in edge["evidence"])
                ]
                imports = dict.fromkeys(
                    [*graph.nodes[path]["imports"], *data["imports"]]
                )
                structure = " ".join([path, name, signature, *members, *imports])
                summary = " ".join(
                    [
                        data["kind"],
                        name,
                        signature,
                        data["docstring"],
                        *dict.fromkeys(data["role_facts"]),
                    ]
                )
                source = "\n".join(lines[data["start"] - 1 : data["end"]])
                self.nodes.append(node)
                for view, text in zip(VIEWS, (structure, summary, source), strict=True):
                    corpora[view].append(tokens(text))

        # Zero delta gives unmatched documents zero score, even in one-document indexes.
        self.models = {
            view: BM25Plus(docs, delta=0) for view, docs in corpora.items() if any(docs)
        }

    def search(
        self, report: str, *, pool_size: int = 50, views=VIEWS
    ) -> dict[str, Hit]:
        """Fuse one-based ranks from positive matches, breaking ties by node ID."""
        if pool_size < 1:
            raise ValueError("pool_size must be positive")
        terms = list(dict.fromkeys(tokens(report)))
        hits = {}
        for view in views:
            model = self.models.get(view)
            if model is None or not terms:
                continue
            pairs = zip(self.nodes, model.get_scores(terms), strict=True)
            matches = sorted(
                ((node, s) for node, s in pairs if s > 0),
                key=lambda pair: (-pair[1], pair[0]),
            )
            for rank, (node, _) in enumerate(matches[:pool_size], start=1):
                hits.setdefault(node, Hit()).ranks[view] = rank
        return dict(sorted(hits.items(), key=lambda pair: (-pair[1].score, pair[0])))
