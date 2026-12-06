import json
import time

import httpx
import pytest

from app.config import Settings
from app.graph import build_graph, investigate

NOW = time.time()
ONSET = NOW - 300


def settings(tmp_path, mock_llm=True, deploys=None):
    file = tmp_path / "deploys.jsonl"
    if deploys is not None:
        file.write_text("".join(json.dumps(d) + "\n" for d in deploys))
    return Settings(
        prometheus_url="http://prom",
        loki_url="http://loki",
        deploys_file=str(file),
        mock_llm=mock_llm,
        anthropic_model="test-model",
        lookback_minutes=15,
        max_log_lines=5,
        max_log_chars=2000,
    )


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def prom_series(values):
    return {"status": "success", "data": {"resultType": "matrix", "result": [{"metric": {}, "values": values}]}}


def error_ratio_values():
    healthy = [[ONSET - 60 * i, "0"] for i in range(5, 0, -1)]
    broken = [[ONSET + 15 * i, "0.3"] for i in range(0, 20)]
    return healthy + broken


def loki_payload(n_errors=3, n_info=10):
    values = []
    for i in range(n_errors):
        values.append([
            str(int((ONSET + i) * 1e9)),
            json.dumps({
                "level": "error",
                "version": "1.1",
                "message": "GET /items failed: database timeout",
                "stack_trace": "Traceback (most recent call last):\n  File main.py\nDatabaseTimeoutError: QueuePool limit reached",
            }),
        ])
    for i in range(n_info):
        values.append([str(int((ONSET - 600 + i) * 1e9)), json.dumps({"level": "info", "message": "ok"})])
    return {"status": "success", "data": {"resultType": "streams", "result": [{"stream": {"service": "demo-api"}, "values": values}]}}


def mock_transport(prom_fail=False, loki_fail=False):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "prom":
            if prom_fail:
                return httpx.Response(503, text="unavailable")
            query = request.url.params["query"]
            if "status=~" in query:
                return httpx.Response(200, json=prom_series(error_ratio_values()))
            if "histogram_quantile" in query:
                return httpx.Response(200, json=prom_series([[NOW, "0.42"]]))
            return httpx.Response(200, json=prom_series([[NOW, "4"]]))
        if request.url.host == "loki":
            if loki_fail:
                return httpx.Response(500, text="boom")
            return httpx.Response(200, json=loki_payload())
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


ALERT = {
    "status": "firing",
    "alerts": [{"labels": {"alertname": "DemoApiHighErrorRate", "service": "demo-api"}, "startsAt": iso(ONSET + 60)}],
}
DEPLOYS = [{"version": "1.0", "time": iso(NOW - 7200)}, {"version": "1.1", "time": iso(ONSET - 120)}]


class FakeLLM:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        return type("Msg", (), {"content": self.reply})()


def test_mock_mode_blames_recent_deploy(tmp_path):
    graph = build_graph(settings(tmp_path, deploys=DEPLOYS), http_client=mock_transport())
    result = investigate(graph, ALERT)

    assert result["errors"] == []
    assert "1.1" in result["analysis"]["likely_cause"]
    assert "roll back to 1.0" in result["analysis"]["next_step"]
    assert result["analysis"]["since"] == iso(ONSET)
    assert result["rollback_to"] == "1.0"
    assert result["evidence"]["metrics"]["error_ratio_now"] == 0.3


def test_summary_is_short_slack_message(tmp_path):
    graph = build_graph(settings(tmp_path, deploys=DEPLOYS), http_client=mock_transport())
    summary = investigate(graph, ALERT)["summary"]

    assert len(summary.splitlines()) < 12
    assert summary.startswith(":rotating_light: *DemoApiHighErrorRate*")
    assert "*Likely cause:*" in summary


def test_no_recent_deploy_points_at_logs(tmp_path):
    old = [{"version": "1.0", "time": iso(NOW - 7200)}]
    graph = build_graph(settings(tmp_path, deploys=old), http_client=mock_transport())
    analysis = investigate(graph, ALERT)["analysis"]

    assert "QueuePool limit reached" in analysis["likely_cause"]
    assert "database" in analysis["next_step"]


def test_logs_put_errors_first_and_respect_cap(tmp_path):
    graph = build_graph(settings(tmp_path, deploys=DEPLOYS), http_client=mock_transport())
    state = graph.invoke({"alert": ALERT, "errors": []})

    lines = state["logs"]["lines"]
    assert len(lines) == 5
    assert [l["level"] for l in lines[:3]] == ["error"] * 3
    assert state["logs"]["error_lines"] == 3
    assert state["logs"]["total_lines"] == 13


def test_source_failures_are_reported_not_raised(tmp_path):
    graph = build_graph(settings(tmp_path, deploys=DEPLOYS), http_client=mock_transport(prom_fail=True, loki_fail=True))
    result = investigate(graph, ALERT)

    assert {e.split(":")[0] for e in result["errors"]} == {"prometheus", "loki"}
    assert result["analysis"]["confidence"] == "low"
    assert "could not be loaded: " in result["summary"]


def test_missing_deploys_file(tmp_path):
    graph = build_graph(settings(tmp_path, deploys=None), http_client=mock_transport())
    result = investigate(graph, ALERT)

    assert result["rollback_to"] is None
    assert result["evidence"]["deploys"]["recent"] == []


def test_llm_mode_uses_model_reply(tmp_path):
    reply = [
        {"type": "thinking", "thinking": ""},
        {"type": "text", "text": json.dumps({
            "what_is_broken": "LLM says broken",
            "since": "5 min ago",
            "likely_cause": "LLM cause",
            "next_step": "LLM step",
            "confidence": "high",
        })},
    ]
    llm = FakeLLM(reply)
    graph = build_graph(settings(tmp_path, mock_llm=False, deploys=DEPLOYS), http_client=mock_transport(), llm=llm)
    result = investigate(graph, ALERT)

    assert result["analysis"]["likely_cause"] == "LLM cause"
    assert len(llm.calls) == 1
    evidence = json.loads(llm.calls[0][1][1])
    assert evidence["deploys"]["current_version"] == "1.1"
    assert evidence["logs"]["error_lines"] == 3


@pytest.mark.parametrize("reply", ["not json at all", RuntimeError("api down")])
def test_llm_failure_falls_back_to_rules(tmp_path, reply):
    graph = build_graph(settings(tmp_path, mock_llm=False, deploys=DEPLOYS), http_client=mock_transport(), llm=FakeLLM(reply))
    result = investigate(graph, ALERT)

    assert "1.1" in result["analysis"]["likely_cause"]
    assert any(e.startswith("llm:") for e in result["errors"])
