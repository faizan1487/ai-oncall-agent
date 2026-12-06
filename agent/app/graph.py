import logging
import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import analysis, sources
from .config import Settings

log = logging.getLogger("agent")


class InvestigationState(TypedDict, total=False):
    alert: dict
    metrics: dict
    logs: dict
    deploys: dict
    analysis: dict
    summary: str
    rollback_to: str | None
    errors: Annotated[list[str], operator.add]


def _first_alert(payload: dict) -> dict:
    alerts = payload.get("alerts") or []
    return alerts[0] if alerts else payload


def build_graph(settings: Settings, http_client: Any = None, llm: Any = None):
    def fetch_metrics(state: InvestigationState) -> dict:
        try:
            return {"metrics": sources.fetch_metrics(settings.prometheus_url, settings.lookback_minutes, client=http_client)}
        except Exception as exc:
            log.warning("fetch_metrics failed: %s", exc)
            return {"metrics": {}, "errors": [f"prometheus: {exc}"]}

    def fetch_logs(state: InvestigationState) -> dict:
        try:
            return {
                "logs": sources.fetch_logs(
                    settings.loki_url,
                    settings.lookback_minutes,
                    settings.max_log_lines,
                    settings.max_log_chars,
                    client=http_client,
                )
            }
        except Exception as exc:
            log.warning("fetch_logs failed: %s", exc)
            return {"logs": {}, "errors": [f"loki: {exc}"]}

    def fetch_deploys(state: InvestigationState) -> dict:
        try:
            return {"deploys": sources.fetch_deploys(settings.deploys_file)}
        except Exception as exc:
            log.warning("fetch_deploys failed: %s", exc)
            return {"deploys": {}, "errors": [f"deploys: {exc}"]}

    def analyze(state: InvestigationState) -> dict:
        args = (
            _first_alert(state.get("alert", {})),
            state.get("metrics", {}),
            state.get("logs", {}),
            state.get("deploys", {}),
            state.get("errors", []),
        )
        if settings.mock_llm:
            return {"analysis": analysis.mock_analyze(*args)}
        try:
            model = llm or analysis.make_llm(settings.anthropic_model)
            return {"analysis": analysis.llm_analyze(model, *args)}
        except Exception as exc:
            log.warning("LLM analysis failed, using rule-based summary: %s", exc)
            return {"analysis": analysis.mock_analyze(*args), "errors": [f"llm: {exc}"]}

    def format_summary(state: InvestigationState) -> dict:
        alert = _first_alert(state.get("alert", {}))
        name = (alert.get("labels") or {}).get("alertname", "Alert")
        a = state.get("analysis", {})
        deploys = state.get("deploys", {})
        lines = [
            f":rotating_light: *{name}* on demo-api",
            f"*What:* {a.get('what_is_broken', 'unknown')}",
            f"*Since:* {a.get('since', 'unknown')}",
            f"*Likely cause:* {a.get('likely_cause', 'unknown')}",
            f"*Next step:* {a.get('next_step', 'unknown')}",
            f"*Confidence:* {a.get('confidence', 'unknown')}",
        ]
        if deploys.get("current_version"):
            lines.append(f"*Version now:* {deploys['current_version']} (previous: {deploys.get('previous_version') or 'none'})")
        if state.get("errors"):
            lines.append(f"_Some data could not be loaded: {', '.join(e.split(':')[0] for e in state['errors'])}_")
        lines.append("_Read-only investigation by ai-oncall-agent. A human decides what to do._")
        return {"summary": "\n".join(lines[:12]), "rollback_to": deploys.get("previous_version")}

    g = StateGraph(InvestigationState)
    g.add_node("fetch_metrics", fetch_metrics)
    g.add_node("fetch_logs", fetch_logs)
    g.add_node("fetch_deploys", fetch_deploys)
    g.add_node("analyze", analyze)
    g.add_node("format_summary", format_summary)
    for node in ("fetch_metrics", "fetch_logs", "fetch_deploys"):
        g.add_edge(START, node)
        g.add_edge(node, "analyze")
    g.add_edge("analyze", "format_summary")
    g.add_edge("format_summary", END)
    return g.compile()


def investigate(graph, payload: dict) -> dict:
    result = graph.invoke({"alert": payload, "errors": []})
    return {
        "summary": result["summary"],
        "analysis": result["analysis"],
        "rollback_to": result.get("rollback_to"),
        "errors": result.get("errors", []),
        "evidence": {
            "metrics": result.get("metrics", {}),
            "logs": {k: v for k, v in result.get("logs", {}).items() if k != "lines"},
            "deploys": result.get("deploys", {}),
        },
    }
