import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pycognigent.api import create_app
from pycognigent.cli import main

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/mini_repo"
REPORT = 'File "pkg/base.py", line 7, in normalize\nValueError: negative'


def test_rest_cli_and_dashboard_use_the_same_result(capsys):
    from pycognigent.dashboard import analyze

    request = {"repository": "mini_repo", "report": REPORT, "top_k": 2, "max_visits": 4}
    client = TestClient(create_app(FIXTURE.parent))
    response = client.post("/localize", json=request)
    assert response.status_code == 200, response.text
    assert (
        main(
            [
                "localize",
                str(FIXTURE),
                "--report",
                REPORT,
                "--top-k",
                "2",
                "--max-visits",
                "4",
            ]
        )
        == 0
    )
    cli = json.loads(capsys.readouterr().out)
    assert response.json() == cli
    assert json.loads(json.dumps(analyze(FIXTURE.parent, **request))) == cli
    assert cli["suspects"][0]["symbol"] == "normalize"
    assert cli["retrieval"]["suspects"][0]["rrf_score"] > 0
    assert cli["visits"] <= 4


@pytest.mark.parametrize(
    "changes",
    [
        {"repository": "../"},
        {"repository": "missing"},
        {"report": " "},
        {"repository": ""},
        {"top_k": 0},
        {"max_visits": -3},
        {"max_depth": -1},
        {"roots": 0},
        {"gold_files": ["correct.py"]},
    ],
)
def test_api_reports_invalid_requests(changes):
    client = TestClient(create_app(FIXTURE.parent))
    assert client.post(
        "/localize", json={"repository": "mini_repo", "report": REPORT, **changes}
    ).status_code in (403, 404, 422)


def test_repository_symlink_must_stay_inside_root(tmp_path):
    root = tmp_path / "repos"
    root.mkdir()
    (root / "alias").symlink_to(FIXTURE, target_is_directory=True)
    client = TestClient(create_app(root))
    assert (
        client.post(
            "/localize", json={"repository": "alias", "report": REPORT}
        ).status_code
        == 403
    )


def test_dot_preserves_edge_direction_and_escapes_labels():
    from pycognigent.dashboard import trace_dot

    left, right = 'a.py::f"q', "b.py::g"
    event = {
        "node": left,
        "action": "accept",
        "hop": {"source": right, "target": left, "kind": "CALLS", "line": 12},
    }
    dot = trace_dot([event, event])
    assert dot.count(" -> ") == 1
    assert f"{json.dumps(right)} -> {json.dumps(left)}" in dot
    assert "CALLS" in dot


def test_saved_benchmark_has_all_methods_and_counts():
    from pycognigent.dashboard import benchmark_summary

    group = benchmark_summary(ROOT / "data/heldout_results.json")["all"]
    assert group["cases"] == 20
    assert group["methods"]["click2cause"]["Hit@5"] == 0.55


def test_streamlit_form_persists_results_and_clears_invalid_run(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("PYCOGNIGENT_REPO_ROOT", str(ROOT))
    app = AppTest.from_file(str(ROOT / "app/streamlit_app.py")).run()
    assert not app.exception
    app.button[0].click().run()
    assert not app.exception
    _, result = app.session_state["localization_run"]
    assert result["ranked_files"][0] == "pkg/base.py"
    app.selectbox[0].set_value("Development").run()
    assert not app.exception
    assert app.session_state["localization_run"][1] == result
    app.text_area[0].set_value(" ").run()
    app.button[0].click().run()
    assert app.error
    assert "localization_run" not in app.session_state
