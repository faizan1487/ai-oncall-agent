import json
import logging
import os
import random
import sys
import time
import traceback
from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

VERSION = os.getenv("APP_VERSION", "1.0")
STARTED_AT = datetime.now(timezone.utc).isoformat()
ERROR_RATE = float(os.getenv("BREAK_ERROR_RATE", "0.3"))


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "time": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "service": "demo-api",
            "version": VERSION,
            "message": record.getMessage(),
        }
        entry.update(getattr(record, "extra_fields", {}))
        if record.exc_info:
            entry["stack_trace"] = "".join(traceback.format_exception(*record.exc_info))
        return json.dumps(entry)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
log = logging.getLogger("demo-api")
log.addHandler(handler)
log.setLevel(logging.INFO)
log.propagate = False

REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Request latency", ["method", "path"])

app = FastAPI(title="demo-api")
state = {"broken": False}


class DatabaseTimeoutError(Exception):
    pass


def query_items():
    if state["broken"] and random.random() < ERROR_RATE:
        time.sleep(random.uniform(0.2, 0.5))
        raise DatabaseTimeoutError(
            "QueuePool limit of size 5 overflow 10 reached, connection timed out after 30.00s (db=items-db:5432)"
        )
    time.sleep(random.uniform(0.005, 0.03))
    return [{"id": i, "name": f"item-{i}"} for i in range(1, 6)]


@app.middleware("http")
async def observe(request: Request, call_next):
    start = time.perf_counter()
    path = request.url.path
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception:
        status = 500
        raise
    finally:
        if path != "/metrics":
            LATENCY.labels(request.method, path).observe(time.perf_counter() - start)
            REQUESTS.labels(request.method, path, str(status)).inc()
    return response


@app.get("/items")
def get_items():
    try:
        return {"items": query_items()}
    except DatabaseTimeoutError:
        log.error(
            "GET /items failed: database timeout",
            exc_info=True,
            extra={"extra_fields": {"path": "/items", "status": 500, "error_type": "DatabaseTimeoutError"}},
        )
        return JSONResponse({"error": "internal server error"}, status_code=500)


@app.post("/break")
def break_app():
    state["broken"] = True
    log.warning("failure mode enabled", extra={"extra_fields": {"error_rate": ERROR_RATE}})
    return {"broken": True, "error_rate": ERROR_RATE}


@app.post("/fix")
def fix_app():
    state["broken"] = False
    log.info("failure mode disabled")
    return {"broken": False}


@app.get("/info")
def info():
    return {"version": VERSION, "started_at": STARTED_AT, "broken": state["broken"]}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


log.info("demo-api started", extra={"extra_fields": {"started_at": STARTED_AT}})
