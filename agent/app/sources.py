import json
import time
from contextlib import nullcontext
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx

ERROR_RATIO_QUERY = (
    'sum(rate(http_requests_total{job="demo-api",path="/items",status=~"5.."}[1m]))'
    ' / sum(rate(http_requests_total{job="demo-api",path="/items"}[1m]))'
)
REQUEST_RATE_QUERY = 'sum(rate(http_requests_total{job="demo-api",path="/items"}[1m]))'
P95_LATENCY_QUERY = (
    'histogram_quantile(0.95, sum by (le) '
    '(rate(http_request_duration_seconds_bucket{job="demo-api",path="/items"}[1m])))'
)
ERROR_THRESHOLD = 0.05


def _client(client: httpx.Client | None):
    return nullcontext(client) if client else httpx.Client(timeout=10)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _query_range(client: httpx.Client, base_url: str, query: str, start: float, end: float) -> list[tuple[float, float]]:
    resp = client.get(
        f"{base_url}/api/v1/query_range",
        params={"query": query, "start": start, "end": end, "step": "15s"},
    )
    resp.raise_for_status()
    result = resp.json()["data"]["result"]
    if not result:
        return []
    points = []
    for ts, value in result[0]["values"]:
        v = float(value)
        if v == v:
            points.append((float(ts), v))
    return points


def fetch_metrics(base_url: str, lookback_minutes: int, client: httpx.Client | None = None, now: float | None = None) -> dict:
    end = now or time.time()
    start = end - lookback_minutes * 60
    with _client(client) as c:
        errors = _query_range(c, base_url, ERROR_RATIO_QUERY, start, end)
        rate = _query_range(c, base_url, REQUEST_RATE_QUERY, start, end)
        p95 = _query_range(c, base_url, P95_LATENCY_QUERY, start, end)

    current = errors[-1][1] if errors else 0.0
    breach_start = None
    for ts, v in errors:
        if v > ERROR_THRESHOLD:
            breach_start = breach_start or ts
        else:
            breach_start = None

    return {
        "window_minutes": lookback_minutes,
        "error_ratio_now": round(current, 4),
        "error_ratio_peak": round(max((v for _, v in errors), default=0.0), 4),
        "above_threshold_since": _iso(breach_start) if breach_start else None,
        "request_rate_now": round(rate[-1][1], 2) if rate else 0.0,
        "p95_latency_seconds_now": round(p95[-1][1], 3) if p95 else None,
        "error_ratio_series": [[_iso(ts), round(v, 4)] for ts, v in errors[-20:]],
    }


def _parse_line(raw: str) -> dict:
    try:
        entry = json.loads(raw)
        if isinstance(entry, dict):
            return entry
    except json.JSONDecodeError:
        pass
    return {"message": raw, "level": "unknown"}


def _short_trace(trace: str | None, keep: int = 4) -> str | None:
    if not trace:
        return None
    lines = [l for l in trace.strip().splitlines() if l.strip()]
    return "\n".join(lines[-keep:])


def fetch_logs(
    base_url: str,
    lookback_minutes: int,
    max_lines: int,
    max_chars: int,
    client: httpx.Client | None = None,
    now: float | None = None,
) -> dict:
    end = now or time.time()
    start = end - lookback_minutes * 60
    with _client(client) as c:
        resp = c.get(
            f"{base_url}/loki/api/v1/query_range",
            params={
                "query": '{service="demo-api"}',
                "start": int(start * 1e9),
                "end": int(end * 1e9),
                "limit": 1000,
                "direction": "backward",
            },
        )
        resp.raise_for_status()
        streams = resp.json()["data"]["result"]

    entries = []
    for stream in streams:
        for ts_ns, raw in stream["values"]:
            entry = _parse_line(raw)
            entry["_ts"] = int(ts_ns)
            entries.append(entry)
    entries.sort(key=lambda e: e["_ts"], reverse=True)

    errors = [e for e in entries if e.get("level") in ("error", "critical")]
    others = [e for e in entries if e not in errors]
    error_counts = Counter(e.get("message", "") for e in errors)
    first_error = min((e["_ts"] for e in errors), default=None)

    selected, used = [], 0
    for e in errors + others:
        line = {
            "time": e.get("time") or _iso(e["_ts"] / 1e9),
            "level": e.get("level"),
            "version": e.get("version"),
            "message": e.get("message"),
        }
        trace = _short_trace(e.get("stack_trace"))
        if trace:
            line["stack_trace_tail"] = trace
        size = len(json.dumps(line))
        if len(selected) >= max_lines or used + size > max_chars:
            break
        selected.append(line)
        used += size

    return {
        "total_lines": len(entries),
        "error_lines": len(errors),
        "first_error_at": _iso(first_error / 1e9) if first_error else None,
        "top_errors": error_counts.most_common(3),
        "lines": selected,
    }


def fetch_deploys(path: str, limit: int = 5) -> dict:
    file = Path(path)
    if not file.exists():
        return {"recent": [], "current_version": None, "previous_version": None}
    deploys = []
    for raw in file.read_text().splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            deploys.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    deploys.sort(key=lambda d: d.get("time", ""))
    current = deploys[-1]["version"] if deploys else None
    previous = deploys[-2]["version"] if len(deploys) > 1 else None
    return {"recent": deploys[-limit:], "current_version": current, "previous_version": previous}
