import json
import logging
import sys

from fastapi import Body, FastAPI

from .config import load_settings
from .graph import build_graph, investigate

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("agent")

settings = load_settings()
graph = build_graph(settings)
app = FastAPI(title="ai-oncall-agent")


@app.get("/health")
def health():
    return {"ok": True, "mock_llm": settings.mock_llm}


@app.post("/investigate")
def investigate_alert(payload: dict = Body(...)):
    log.info("investigation started: %s", json.dumps([a.get("labels") for a in payload.get("alerts", [])]))
    result = investigate(graph, payload)
    log.info("investigation summary:\n%s", result["summary"])
    return result
