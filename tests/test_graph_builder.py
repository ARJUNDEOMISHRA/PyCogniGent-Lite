from pathlib import Path

import pytest

from pycognigent.graph_builder import build_graph

FIXTURE = Path(__file__).parent / "fixtures" / "mini_repo"


def test_frame_lookup_uses_tightest_span_and_relative_path():
    index = build_graph(FIXTURE)
    node = index.locate("pkg/worker.py", 20)
    assert index.graph.nodes[node]["qualname"] == "run.child"
    assert index.graph.nodes[node]["kind"] == "function"
    assert index.locate("pkg/worker.py", 24) == "pkg/worker.py"
    assert index.locate("pkg/worker.py", 999) is None
    assert index.locate("missing/worker.py", 1) is None


def test_guarded_imported_call_preserves_multiple_edge_types():
    index = build_graph(FIXTURE)
    worker = index.locate("pkg/worker.py", 4)
    update = index.locate("pkg/worker.py", 7)
    clean = index.locate("pkg/base.py", 5)
    base = index.locate("pkg/base.py", 1)
    reset = index.locate("pkg/worker.py", 11)
    current = index.locate("pkg/worker.py", 14)
    edges = index.graph.edges
    assert edges[worker, base]["evidence"] == [{"kind": "INHERITS", "line": 4}]
    assert edges[update, clean]["evidence"] == [
        {"kind": "CALLS", "line": 7},
        {
            "kind": "HANDLES_EXCEPTION",
            "line": 7,
            "handler_line": 8,
            "exception": "ValueError",
        },
    ]
    assert edges[update, reset]["evidence"] == [{"kind": "CALLS", "line": 9}]
    assert edges[update, worker]["evidence"] == [
        {"kind": "MUTATES_STATE", "line": 7, "attribute": "total"}
    ]
    assert edges[current, worker]["evidence"][0]["kind"] == "READS_STATE"


def test_parse_errors_duplicate_definitions_and_ignored_paths(tmp_path):
    (tmp_path / "bad.py").write_text("def oops(")
    (tmp_path / "ok.py").write_bytes(
        b"# coding: latin-1\n# caf\xe9\ndef f(): pass\ndef f(): pass\nf()\n"
    )
    (tmp_path / "alias.py").symlink_to(tmp_path / "ok.py")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "hidden.py").write_text("def skip(): pass")
    first = build_graph(tmp_path)
    second = build_graph(tmp_path)
    assert list(first.graph) == list(second.graph)
    assert list(first.graph.edges(data=True)) == list(second.graph.edges(data=True))
    assert set(first.diagnostics) == {"bad.py"}
    assert first.locate("ok.py", 3) != first.locate("ok.py", 4)
    assert len(first.graph) == 3
    assert not any(
        e["kind"] == "CALLS"
        for _, _, data in first.graph.edges(data=True)
        for e in data["evidence"]
    )


def test_unknown_directory_is_reported(tmp_path):
    with pytest.raises(NotADirectoryError):
        build_graph(tmp_path / "missing")


def test_graph_command_produces_machine_readable_summary(capsys):
    import json

    from pycognigent.cli import main

    assert main(["graph", str(FIXTURE)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["nodes"]["file"] == 2
    assert summary["evidence"]["HANDLES_EXCEPTION"] == 1
    assert summary["diagnostics"] == {}


def test_explicit_raise_has_handler_evidence_inside_try(tmp_path):
    (tmp_path / "errors.py").write_text(
        "def run():\n"
        "    try:\n"
        "        raise ValueError('bad')\n"
        "    except (ValueError, KeyError):\n"
        "        raise\n"
    )
    result = build_graph(tmp_path)
    run = result.locate("errors.py", 3)
    evidence = result.graph[run][run]["evidence"]
    assert evidence == [
        {
            "kind": "HANDLES_EXCEPTION",
            "line": 3,
            "handler_line": 4,
            "exception": "ValueError",
        }
    ]
