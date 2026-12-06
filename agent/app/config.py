import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    prometheus_url: str
    loki_url: str
    deploys_file: str
    mock_llm: bool
    anthropic_model: str
    lookback_minutes: int
    max_log_lines: int
    max_log_chars: int


def load_settings() -> Settings:
    return Settings(
        prometheus_url=os.getenv("PROMETHEUS_URL", "http://localhost:9090"),
        loki_url=os.getenv("LOKI_URL", "http://localhost:3100"),
        deploys_file=os.getenv("DEPLOYS_FILE", "data/deploys.jsonl"),
        mock_llm=os.getenv("MOCK_LLM", "true").lower() == "true",
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"),
        lookback_minutes=int(os.getenv("LOOKBACK_MINUTES", "15")),
        max_log_lines=int(os.getenv("MAX_LOG_LINES", "30")),
        max_log_chars=int(os.getenv("MAX_LOG_CHARS", "6000")),
    )
