import json
from pathlib import Path

import pytest

from pycognigent.cli import main
from pycognigent.graph_builder import build_graph
from pycognigent.representations import RepresentationIndex
from pycognigent.seeder import analyze_report, retrieve

FIXTURE = Path(__file__).parent / "fixtures" / "mini_repo"


def test_rrf_exact_score_unmatched_terms_and_ties(tmp_path):
    for name in ("b.py", "a.py"):
        (tmp_path / name).write_text('"""zebra"""\n')
    index = RepresentationIndex(tmp_path, build_graph(tmp_path))
    hits = index.search("zebra")
    assert list(hits) == ["a.py", "b.py"]
    assert hits["a.py"].ranks == {"SUMMARY": 1, "SOURCE": 1}
    assert hits["a.py"].score == pytest.approx(2 / 61)
    assert hits["b.py"].score == pytest.approx(2 / 62)
    assert index.search("antelope") == {}
    assert index.search("") == {}


def test_function_retrieved_from_all_three_views():
    graph = build_graph(FIXTURE)
    hits = RepresentationIndex(FIXTURE, graph).search("normalize negative ValueError")
    node = graph.locate("pkg/base.py", 7)
    assert set(hits[node].ranks) == {"STRUCT", "SUMMARY", "SOURCE"}


def test_trace_precedes_callers_then_lexical_results():
    report = 'File "/ci/build/pkg/base.py", line 7, in normalize\nValueError: negative'
    result = retrieve(FIXTURE, report, top_k=2)
    assert result["report_type"] == "ST"
    assert [(r["symbol"], r["reason"]) for r in result["suspects"]] == [
        ("normalize", "frame"),
        ("Worker.update", "caller"),
    ]
    assert result["frames"][0]["line"] == 7
    assert result["ranked_files"] == ["pkg/base.py", "pkg/worker.py"]


def test_path_ambiguity_windows_function_mismatch_and_missing_line(tmp_path):
    for package in ("a", "b"):
        (tmp_path / package).mkdir()
        (tmp_path / package / "mod.py").write_text("def helper():\n    pass\n")
    graph = build_graph(tmp_path)
    report = r"""File "mod.py", line 2, in helper
File "C:\checkout\b\mod.py", line 2, in helper
File "a/mod.py", line 100, in helper
File "a/mod.py", line 2, in other"""
    kind, frames = analyze_report(report, graph)
    assert kind == "ST"
    assert [f.status for f in frames] == [
        "ambiguous",
        "matched",
        "out_of_range",
        "symbol_mismatch",
    ]
    assert frames[1].node == graph.locate("b/mod.py", 2)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Worker.update() fails", "PE"),
        ("Edit pkg/base.py please", "PE"),
        ("The total is sometimes incorrect", "NL"),
    ],
)
def test_report_types(text, expected):
    assert analyze_report(text, build_graph(FIXTURE)) == (expected, [])


def test_empty_repo_no_hits_and_cli_report_file(tmp_path, capsys):
    assert retrieve(tmp_path, "Something broke")["suspects"] == []
    path = tmp_path / "issue.txt"
    path.write_text('File "pkg/worker.py", line 11, in reset')
    assert (
        main(["retrieve", str(FIXTURE), "--report-file", str(path), "--top-k", "1"])
        == 0
    )
    assert (
        json.loads(capsys.readouterr().out)["suspects"][0]["symbol"] == "Worker.reset"
    )


def test_external_basename_cannot_override_lexical_ranking(tmp_path):
    (tmp_path / "common.py").write_text("def run(): pass\n")
    graph = build_graph(tmp_path)
    report = 'File "/usr/lib/other/common.py", line 1, in run'
    assert analyze_report(report, graph)[1][0].status == "unmapped"
    local_report = f'File "{tmp_path}/common.py", line 1, in run'
    assert analyze_report(local_report, graph)[1][0].status == "matched"


def test_program_element_case_for_named_rule_module(tmp_path):
    (tmp_path / "L031.py").write_text("def check(): pass\n")
    assert (
        analyze_report("L031 incorrectly flags this query", build_graph(tmp_path))[0]
        == "PE"
    )


def test_relocate_drifted_frame_only_with_unique_source_and_matching_function(tmp_path):
    (tmp_path / "worker.py").write_text(
        "def other():\n    pass\n\ndef process():\n    return compute(item)\n"
    )
    graph = build_graph(tmp_path)
    report = 'File "worker.py", line 2, in process\r\n    return compute(item)\r\nValueError: bad'
    frame = analyze_report(report, graph)[1][0]
    assert (frame.status, frame.line, frame.resolved_line) == ("relocated", 2, 5)
    assert frame.node == graph.locate("worker.py", 5)
    assert (
        analyze_report(report.replace("compute(item)", "unseen()"), graph)[1][0].node
        is None
    )
    with (tmp_path / "worker.py").open("a") as stream:
        stream.write("    return compute(item)\n")
    assert analyze_report(report, build_graph(tmp_path))[1][0].node is None


def test_wrapped_frame_paths_cannot_consume_next_frame():
    graph = build_graph(FIXTURE)
    report = (
        'File "broken\n'
        'File "C:\\pkg\\wo\r\nrker.py", line 7, in update\r\n'
        'File "pkg/base.py\r\n", line 7, in normalize'
    )
    frames = analyze_report(report, graph)[1]
    assert [f.node for f in frames] == [
        graph.locate("pkg/worker.py", 7),
        graph.locate("pkg/base.py", 7),
    ]
