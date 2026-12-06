import json
import re
from datetime import datetime, timedelta

SYSTEM_PROMPT = """You are an on-call assistant. You get an alert plus read-only evidence \
(metrics, logs, recent deploys) about one service. Work out what is broken, since when, \
the most likely cause, and one concrete next step for the human on call. \
Use only the evidence given. If the evidence is thin, say so plainly instead of guessing. \
You cannot change anything; only suggest. Keep each field to one or two short sentences.

Reply with only a JSON object with these string keys: \
"what_is_broken", "since", "likely_cause", "next_step", "confidence" (low, medium or high)."""

FIELDS = ("what_is_broken", "since", "likely_cause", "next_step", "confidence")


def build_evidence(alert: dict, metrics: dict, logs: dict, deploys: dict, errors: list[str]) -> str:
    return json.dumps(
        {"alert": alert, "metrics": metrics, "logs": logs, "deploys": deploys, "fetch_errors": errors},
        indent=1,
        default=str,
    )


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def deploy_before_onset(deploys: dict, onset: str | None, window_minutes: int = 30) -> dict | None:
    onset_dt = _parse_time(onset)
    if not onset_dt:
        return None
    for d in reversed(deploys.get("recent", [])):
        t = _parse_time(d.get("time"))
        if t and onset_dt - timedelta(minutes=window_minutes) <= t <= onset_dt:
            return d
    return None


def mock_analyze(alert: dict, metrics: dict, logs: dict, deploys: dict, errors: list[str]) -> dict:
    service = (alert.get("labels") or {}).get("service", "demo-api")
    ratio = metrics.get("error_ratio_now")
    since = metrics.get("above_threshold_since") or logs.get("first_error_at") or alert.get("startsAt") or "unknown"
    top = logs.get("top_errors") or []
    top_msg = top[0][0] if top else None

    broken = f"{service} GET /items is returning 5xx errors"
    if ratio is not None:
        broken += f" ({ratio:.0%} of requests now, peak {metrics.get('error_ratio_peak', 0):.0%})"

    trace_hint = None
    for line in logs.get("lines", []):
        if line.get("stack_trace_tail"):
            trace_hint = line["stack_trace_tail"].splitlines()[-1]
            break

    deploy = deploy_before_onset(deploys, since)
    if deploy:
        cause = f"Started shortly after deploy of version {deploy['version']} at {deploy['time']}."
        if trace_hint:
            cause += f" Logs show: {trace_hint}"
        prev = deploys.get("previous_version")
        step = f"Check the {deploy['version']} change; if it is the cause, roll back" + (f" to {prev}." if prev else ".")
        confidence = "medium"
    elif trace_hint or top_msg:
        cause = f"Logs point to: {trace_hint or top_msg}. No deploy in the 30 min before onset."
        step = "Check the database (connections, pool size, slow queries) that the errors name."
        confidence = "medium" if trace_hint else "low"
    else:
        cause = "Not enough evidence in metrics, logs or deploys to name a cause."
        step = "Open the dashboards and logs for demo-api and look at the failing requests."
        confidence = "low"

    if errors:
        cause += f" Note: {len(errors)} data source(s) failed to load."
        confidence = "low"

    return {"what_is_broken": broken, "since": since, "likely_cause": cause, "next_step": step, "confidence": confidence}


def _message_text(message) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def parse_llm_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("LLM reply has no JSON object")
    data = json.loads(match.group(0))
    return {k: str(data.get(k, "unknown")) for k in FIELDS}


def llm_analyze(llm, alert: dict, metrics: dict, logs: dict, deploys: dict, errors: list[str]) -> dict:
    evidence = build_evidence(alert, metrics, logs, deploys, errors)
    reply = llm.invoke([("system", SYSTEM_PROMPT), ("human", evidence)])
    return parse_llm_json(_message_text(reply))


def make_llm(model: str):
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(model=model, max_tokens=8000, timeout=120, max_retries=2)
