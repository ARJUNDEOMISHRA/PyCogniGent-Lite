import json
from pathlib import Path

import pytest

from pycognigent.cli import main
from pycognigent.click2cause import Assessment, OfflineProvider, localize

FIXTURE = Path(__file__).parent / "fixtures" / "mini_repo"


class Scripted(OfflineProvider):
    def __init__(self, scores, verdicts):
        self.scores = scores
        self.verdicts = verdicts
        self.paths = []

    def assess(self, hypothesis, candidate, scratchpad):
        self.paths.append((candidate.symbol, [step.symbol for step in scratchpad]))
        return Assessment(
            self.scores.get(candidate.symbol, 0.1), "scripted exploration"
        )

    def observe(self, report, candidate):
        return Assessment(self.verdicts.get(candidate.symbol, 0.1), "independent check")


def test_prune_backtrack_and_independent_observer(tmp_path):
    (tmp_path / "sample.py").write_text(
        "def root():\n    alpha()\n    beta()\n"
        "def alpha():\n    hidden()\n"
        "def beta():\n    root()\n"
        "def hidden(): pass\n"
    )
    provider = Scripted(
        {"root": 0.50, "alpha": 0.49, "beta": 0.95}, {"root": 0.6, "beta": 0.2}
    )
    result = localize(
        tmp_path, 'File "sample.py", line 2, in root', roots=1, provider=provider
    )
    seen = dict(provider.paths)
    assert seen["alpha"] == seen["beta"] == ["root"]
    assert "hidden" not in seen
    assert [p for p in provider.paths if p[0] == "root"] == [("root", [])]
    assert [s["symbol"] for s in result["suspects"]] == ["root"]
    events = result["trace"]
    assert any(e["action"] == "prune" and "alpha@" in e["node"] for e in events)
    rejected = next(
        e for e in events if e["action"] == "reject" and "beta@" in e["node"]
    )
    assert rejected["hop"]["kind"] == "CALLS"
    assert rejected["hop"]["line"] == 3
    assert rejected["observer_score"] == 0.2


def test_threshold_stops_only_its_root_and_reserves_visits():
    report = (
        'File "pkg/worker.py", line 7, in update\n'
        'File "pkg/base.py", line 7, in normalize'
    )
    provider = Scripted(
        {"normalize": 0.9, "Worker.update": 0.8},
        {"normalize": 0.9, "Worker.update": 0.8},
    )
    result = localize(FIXTURE, report, roots=2, max_visits=6, provider=provider)
    assert provider.paths[:2] == [("normalize", []), ("Worker.update", [])]
    assert result["hypotheses"][0]["stop"] == "threshold"
    result = localize(FIXTURE, report, roots=2, max_visits=2, provider=Scripted({}, {}))
    assert result["visits"] == 2
    assert len(result["hypotheses"]) == 2


def test_cycle_depth_bounds_empty_and_validation(tmp_path):
    assert localize(tmp_path, "missing")["visits"] == 0
    result = localize(FIXTURE, "Worker.update()", roots=1, max_depth=0)
    assert result["visits"] == 1
    assert all(e["depth"] == 0 for e in result["trace"])
    with pytest.raises(ValueError):
        localize(tmp_path, "issue", max_visits=0)
    with pytest.raises(ValueError):
        localize(
            FIXTURE,
            "Worker.update()",
            provider=Scripted({"Worker.update": float("nan")}, {}),
        )


def test_cli_is_repeatable_and_report_only(tmp_path, capsys):
    path = tmp_path / "issue.txt"
    path.write_text('File "pkg/base.py", line 7, in normalize\nValueError: negative')
    args = [
        "localize",
        str(FIXTURE),
        "--report-file",
        str(path),
        "--top-k",
        "1",
        "--max-visits",
        "5",
    ]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert main(args) == 0
    assert capsys.readouterr().out == out
    result = json.loads(out)
    assert result["suspects"][0]["symbol"] == "normalize"
    assert result["ranked_files"] == ["pkg/base.py"]
    assert 1 <= result["visits"] <= 5


def test_explorer_can_promote_a_non_seed_neighbor(tmp_path):
    (tmp_path / "fix.py").write_text("def overlooked():\n    return 0\n")
    (tmp_path / "trace.py").write_text(
        "from fix import overlooked\ndef root():\n    overlooked()\n"
    )
    result = localize(
        tmp_path,
        'File "trace.py", line 3, in root',
        roots=1,
        provider=Scripted(
            {"root": 0.55, "overlooked": 0.8}, {"root": 0.52, "overlooked": 0.99}
        ),
    )
    assert result["ranked_files"][0] == "fix.py"
    best = result["suspects"][0]
    assert best["symbol"] == "overlooked"
    assert best["node"] != best["root"]


def test_each_live_root_gets_a_turn_before_another_branch_visit(tmp_path):
    for package in ("a", "b", "c"):
        (tmp_path / f"{package}.py").write_text(
            "def root():\n    return child()\ndef child():\n    return leaf()\n"
            "def leaf():\n    return 1\n"
        )
    report = "\n".join(f'File "{p}.py", line 2, in root' for p in ("a", "b", "c"))
    result = localize(
        tmp_path, report, roots=3, max_visits=6, provider=Scripted({}, {})
    )
    order = [h["root"] for h in result["hypotheses"]]
    assert [e["root"] for e in result["trace"]] == order * 2
    assert [e["depth"] for e in result["trace"]] == [0, 0, 0, 1, 1, 1]


def test_repeated_frames_leave_root_slots_for_distinct_files():
    from pycognigent.click2cause import _root_nodes

    def seed(node, reason, score):
        return {
            "node": node,
            "path": node.split("::")[0],
            "reason": reason,
            "rrf_score": score,
        }

    seeds = [
        seed("core.py::inner", "frame", 0.0),
        seed("core.py::outer", "frame", 0.03),
        seed("cli.py::run", "frame", 0.01),
        seed("helper.py::log", "caller", 0),
        seed("config.py::read", "retrieval", 0.04),
    ]
    assert _root_nodes(seeds, 3) == ["core.py::inner", "cli.py::run", "config.py::read"]
    assert _root_nodes(seeds[:2], 2) == ["core.py::inner", "core.py::outer"]
