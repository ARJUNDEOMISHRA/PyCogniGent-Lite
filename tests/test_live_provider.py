import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pycognigent.api import create_app
from pycognigent.cli import main
from pycognigent.click2cause import localize
from pycognigent.live_provider import LiveProviderError

FIXTURE = Path(__file__).parent / "fixtures" / "mini_repo"
REPORT = 'File "pkg/base.py", line 7, in normalize\nValueError: negative'
HYPOTHESIS = {
    "statement": "The validator may reject negative values.",
    "cues": ["negative"],
}
ASSESSMENT = {
    "score": 0.94,
    "evidence": "normalize raises ValueError on negative input.",
}


@pytest.fixture
def endpoint(monkeypatch):
    monkeypatch.setenv("PYCOGNIGENT_MODEL", "fixture-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:12345/v1/")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    requests = []
    replies = [HYPOTHESIS, ASSESSMENT, ASSESSMENT]

    def handle(request):
        requests.append(request)
        value = replies.pop(0)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(value)}}]}
        )

    # Use the real HTTP client with an in-process transport. No sockets or API credentials.
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda self, request: handle(request)
    )
    return requests, replies


def test_live_cli_completes_all_roles_with_independent_observation(endpoint, capsys):
    requests, _ = endpoint
    assert (
        main(
            [
                "localize",
                str(FIXTURE),
                "--report",
                REPORT,
                "--provider",
                "openai-compatible",
                "--roots",
                "1",
                "--max-visits",
                "1",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["provider"] == {"name": "openai-compatible", "model": "fixture-model"}
    assert result["ranked_files"] == ["pkg/base.py"]
    assert len(requests) == 3
    contexts = []
    for request in requests:
        assert str(request.url) == "http://localhost:12345/v1/chat/completions"
        assert "Authorization" not in request.headers
        body = json.loads(request.content)
        assert body["model"] == "fixture-model"
        contexts.append(json.loads(body["messages"][1]["content"]))
    assert contexts[0]["report"] == contexts[2]["report"] == REPORT
    assert contexts[1]["hypothesis"] == HYPOTHESIS
    assert "scratchpad" in contexts[1]
    assert set(contexts[2]) == {"report", "candidate"}
    assert contexts[2]["candidate"]["path"] == "pkg/base.py"


def test_offline_default_ignores_live_settings(endpoint):
    requests, _ = endpoint
    default = localize(FIXTURE, REPORT, max_visits=1)
    assert default == localize(FIXTURE, REPORT, max_visits=1, provider="offline")
    assert default["provider"] == {"name": "offline"} and not requests


@pytest.mark.parametrize(
    "invalid",
    [
        {"score": 3, "evidence": "out of range"},
        {"score": True, "evidence": "boolean"},
        {"score": "0.8", "evidence": "string"},
        {"score": 0.5, "evidence": ""},
        {"unexpected": "field"},
        ["not an object"],
    ],
)
def test_malformed_assessment_stops_run(endpoint, invalid):
    requests, replies = endpoint
    replies[1] = invalid
    with pytest.raises(LiveProviderError):
        localize(FIXTURE, REPORT, roots=1, max_visits=1, provider="openai-compatible")
    assert len(requests) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"statement": "", "cues": []},
        {"statement": "check", "cues": "not a list"},
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]}),
        httpx.ConnectTimeout("timeout"),
    ],
)
def test_bad_response_does_not_silently_fall_back(endpoint, bad):
    requests, replies = endpoint
    replies[0] = bad
    with pytest.raises(LiveProviderError):
        localize(FIXTURE, REPORT, provider="openai-compatible")
    assert len(requests) == 1


def test_rest_opt_in_sanitizes_failure_and_keeps_offline_available(endpoint):
    requests, replies = endpoint
    marker = "private-response-body"
    replies[0] = httpx.Response(429, text=marker)
    client = TestClient(create_app(FIXTURE.parent))
    task = {"repository": "mini_repo", "report": REPORT, "max_visits": 1}
    response = client.post("/localize", json={**task, "provider": "openai-compatible"})
    assert (
        response.status_code == 502
        and "429" in response.text
        and marker not in response.text
    )
    assert client.post("/localize", json=task).status_code == 200
    assert len(requests) == 1


def test_missing_configuration_is_actionable_before_any_request(endpoint, monkeypatch):
    requests, _ = endpoint
    monkeypatch.delenv("PYCOGNIGENT_MODEL")
    with pytest.raises(LiveProviderError, match="PYCOGNIGENT_MODEL"):
        localize(FIXTURE, REPORT, provider="openai-compatible")
    monkeypatch.setenv("PYCOGNIGENT_MODEL", "fixture")
    monkeypatch.delenv("OPENAI_BASE_URL")
    with pytest.raises(LiveProviderError, match="OPENAI_API_KEY"):
        localize(FIXTURE, REPORT, provider="openai-compatible")
    assert not requests


def test_bearer_auth_is_taken_from_environment_and_redirect_is_not_followed(
    endpoint, monkeypatch
):
    import secrets

    requests, replies = endpoint
    key = secrets.token_hex(16)
    monkeypatch.setenv("OPENAI_API_KEY", key)
    replies[0] = httpx.Response(
        307, headers={"location": "https://elsewhere.invalid/v1"}
    )
    with pytest.raises(LiveProviderError, match="307") as exc:
        localize(FIXTURE, REPORT, provider="openai-compatible")
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == f"Bearer {key}"
    assert key not in str(exc.value) and key not in requests[0].content.decode()


def test_dashboard_helper_can_opt_in_per_run(endpoint):
    from pycognigent.dashboard import analyze

    requests, _ = endpoint
    options = {"repository": "mini_repo", "report": REPORT, "roots": 1, "max_visits": 1}
    result = analyze(FIXTURE.parent, **options, provider="openai-compatible")
    assert result["provider"]["model"] == "fixture-model"
    assert analyze(FIXTURE.parent, **options)["provider"] == {"name": "offline"}
    assert len(requests) == 3
