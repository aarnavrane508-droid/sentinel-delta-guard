"""Structured JSON logs, in-process metrics and a pluggable event sink."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import defaultdict, deque
from typing import Any

_SECRET_RE = re.compile(r"(api[-_]?key|secret|signature|token|authorization)(\"?\s*[:=]\s*\"?)([^\s\",}]+)", re.I)


def redact(text: str) -> str:
    return _SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + "***", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {"ts": round(record.created, 3), "level": record.levelname, "logger": record.name,
                                   "msg": redact(record.getMessage())}
        for k in ("request_id", "decision_id", "event", "latency_ms", "path", "status"):
            if hasattr(record, k):
                payload[k] = getattr(record, k)
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))[-800:]
        return json.dumps(payload, default=str)


def setup_logging() -> logging.Logger:
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    root = logging.getLogger("sentinel")
    root.handlers[:] = [h]
    root.setLevel(logging.INFO)
    root.propagate = False
    return root


log = logging.getLogger("sentinel")


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: dict[str, int] = defaultdict(int)
        self.latency: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=500))
        self.started = time.time()

    def inc(self, name: str, n: int = 1) -> None:
        with self._lock:
            self.counters[name] += n

    def observe(self, name: str, ms: float) -> None:
        with self._lock:
            self.latency[name].append(ms)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            lat = {}
            for k, v in self.latency.items():
                s = sorted(v)
                if s:
                    lat[k] = {"p50": round(s[len(s) // 2], 2), "p95": round(s[int(len(s) * 0.95) - 1 if len(s) > 1 else 0], 2),
                              "n": len(s)}
            return {"uptime_s": round(time.time() - self.started), "counters": dict(self.counters), "latency_ms": lat}


class LogEventSink:
    """Default EventSink: structured log line + metric counter + in-memory tail. Swap for Kafka etc."""

    def __init__(self, metrics: Metrics) -> None:
        self.metrics = metrics
        self.tail: deque[dict[str, Any]] = deque(maxlen=200)

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        self.metrics.inc(f"event.{event}")
        rec = {"ts": time.time(), "event": event, **payload}
        self.tail.appendleft(rec)
        log.info(event, extra={"event": event, "decision_id": payload.get("decision_id")})
