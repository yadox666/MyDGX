"""Gateway metrics, access log and live log streams.

SECURITY NOTES:
- Nothing here records prompts, completions, headers, API keys, query strings or client IPs.
- Metric labels are limited to resolved model aliases and fixed endpoint templates, so a client
  cannot inflate label cardinality with made-up model names or paths.
- Model log lines pass through redact_log_text before they leave the process.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterable

DURATION_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600)
FIRST_BYTE_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
USAGE_RE = re.compile(rb'"(prompt_tokens|completion_tokens|input_tokens|output_tokens)"\s*:\s*(\d+)')
USAGE_KIND = {
    b"prompt_tokens": "prompt", b"input_tokens": "prompt",
    b"completion_tokens": "completion", b"output_tokens": "completion",
}
# Counting endpoints report sizes, not inference.
NO_TOKEN_ACCOUNTING = {"/v1/responses/input_tokens", "/v1/messages/count_tokens"}
ACCESS_BUFFER_LINES = 1000
ACCESS_LOG_BYTES = 5 * 1024 * 1024
ACCESS_LOG_BACKUPS = 3
MODEL_LOG_HISTORY_BYTES = 16 * 1024
LOG_POLL_SECONDS = 0.5


def label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def labels(**values: str) -> str:
    return "{" + ",".join(f'{key}="{label_value(value)}"' for key, value in values.items()) + "}"


class Histogram:
    def __init__(self, buckets: tuple[float, ...]) -> None:
        self.buckets = buckets
        self.counts = [0] * len(buckets)
        self.total = 0
        self.sum = 0.0

    def observe(self, value: float) -> None:
        self.total += 1
        self.sum += value
        for index, bound in enumerate(self.buckets):
            if value <= bound:
                self.counts[index] += 1

    def lines(self, name: str, **label_values: str) -> Iterable[str]:
        for bound, count in zip(self.buckets, self.counts):
            yield f"{name}_bucket{labels(**label_values, le=f'{bound:g}')} {count}"
        yield f"{name}_bucket{labels(**label_values, le='+Inf')} {self.total}"
        yield f"{name}_sum{labels(**label_values)} {self.sum:.6f}"
        yield f"{name}_count{labels(**label_values)} {self.total}"


class GatewayMetrics:
    """In-process counters; the gateway is a single uvicorn worker."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.requests: dict[tuple[str, str, str], int] = {}
        self.durations: dict[tuple[str, str], Histogram] = {}
        self.first_bytes: dict[tuple[str, str], Histogram] = {}
        self.tokens: dict[tuple[str, str], int] = {}
        self.in_flight: dict[str, int] = {}
        self.last_used: dict[str, float] = {}

    def started(self, endpoint: str) -> None:
        self.in_flight[endpoint] = self.in_flight.get(endpoint, 0) + 1

    def finished(
        self,
        endpoint: str,
        model: str,
        status: int,
        duration: float,
        first_byte: float | None,
        usage: dict[str, int],
    ) -> None:
        self.in_flight[endpoint] = max(0, self.in_flight.get(endpoint, 1) - 1)
        key = (endpoint, model, str(status))
        self.requests[key] = self.requests.get(key, 0) + 1
        self.durations.setdefault((endpoint, model), Histogram(DURATION_BUCKETS)).observe(duration)
        if first_byte is not None:
            self.first_bytes.setdefault((endpoint, model), Histogram(FIRST_BYTE_BUCKETS)).observe(first_byte)
        for kind, count in usage.items():
            self.tokens[(model, kind)] = self.tokens.get((model, kind), 0) + count
        if model != "-":
            self.last_used[model] = time.time()

    def render(self, extra: Iterable[str] = ()) -> str:
        lines = [
            "# HELP mydgx_gateway_requests_total Requests handled by the gateway.",
            "# TYPE mydgx_gateway_requests_total counter",
        ]
        for (endpoint, model, status), count in sorted(self.requests.items()):
            lines.append(f"mydgx_gateway_requests_total{labels(endpoint=endpoint, model=model, status=status)} {count}")
        lines += [
            "# HELP mydgx_gateway_request_duration_seconds Time until the last byte of the response.",
            "# TYPE mydgx_gateway_request_duration_seconds histogram",
        ]
        for (endpoint, model), histogram in sorted(self.durations.items()):
            lines.extend(histogram.lines("mydgx_gateway_request_duration_seconds", endpoint=endpoint, model=model))
        lines += [
            "# HELP mydgx_gateway_time_to_first_byte_seconds Time until the first response byte (first token when streaming).",
            "# TYPE mydgx_gateway_time_to_first_byte_seconds histogram",
        ]
        for (endpoint, model), histogram in sorted(self.first_bytes.items()):
            lines.extend(histogram.lines("mydgx_gateway_time_to_first_byte_seconds", endpoint=endpoint, model=model))
        lines += [
            "# HELP mydgx_gateway_tokens_total Tokens reported in upstream usage blocks.",
            "# TYPE mydgx_gateway_tokens_total counter",
        ]
        for (model, kind), count in sorted(self.tokens.items()):
            lines.append(f"mydgx_gateway_tokens_total{labels(model=model, kind=kind)} {count}")
        lines += [
            "# HELP mydgx_gateway_in_flight_requests Requests currently being served.",
            "# TYPE mydgx_gateway_in_flight_requests gauge",
        ]
        for endpoint, count in sorted(self.in_flight.items()):
            lines.append(f"mydgx_gateway_in_flight_requests{labels(endpoint=endpoint)} {count}")
        lines.extend(extra)
        return "\n".join(lines) + "\n"


class UsageSniffer:
    """Pick the last usage numbers out of a JSON body or SSE stream without parsing it."""

    def __init__(self) -> None:
        self.carry = b""
        self.values: dict[str, int] = {}

    def feed(self, chunk: bytes) -> None:
        window = self.carry + chunk
        if b"_tokens" in window:
            for name, value in USAGE_RE.findall(window):
                self.values[USAGE_KIND[name]] = int(value)
        self.carry = window[-64:]


class AccessLog:
    """One JSON line per request: rotating file plus a ring buffer for live streaming."""

    def __init__(self) -> None:
        self.lines: deque[tuple[int, str]] = deque(maxlen=ACCESS_BUFFER_LINES)
        self.sequence = 0
        self.logger = logging.getLogger("mydgx.gateway.access")
        self.logger.propagate = False
        self.logger.setLevel(logging.INFO)
        self.handler: logging.Handler | None = None

    def open(self, path: Path) -> None:
        self.close()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                path, maxBytes=ACCESS_LOG_BYTES, backupCount=ACCESS_LOG_BACKUPS, encoding="utf-8"
            )
        except OSError:
            return
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(handler)
        self.handler = handler

    def close(self) -> None:
        if self.handler is not None:
            self.logger.removeHandler(self.handler)
            self.handler.close()
            self.handler = None

    def write(self, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        self.sequence += 1
        self.lines.append((self.sequence, line))
        if self.handler is not None:
            self.logger.info(line)

    async def stream(self, history: bool, disconnected: Callable[[], Any]) -> AsyncIterator[bytes]:
        last = 0 if history else self.sequence
        while True:
            fresh = [(sequence, line) for sequence, line in list(self.lines) if sequence > last]
            if fresh:
                last = fresh[-1][0]
                yield "".join(f"{line}\n" for _, line in fresh).encode()
            if await disconnected():
                return
            await asyncio.sleep(LOG_POLL_SECONDS)


async def tail_file(
    path: Path,
    history: bool,
    disconnected: Callable[[], Any],
    redact: Callable[[str], str],
) -> AsyncIterator[bytes]:
    """Follow a log file like tail -f, surviving truncation and recreation."""
    position = 0
    pending = b""
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    position = max(0, size - MODEL_LOG_HISTORY_BYTES) if history else size
    skip_partial = history and position > 0
    while True:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size < position:
            position = 0
            pending = b""
        if size > position:
            with path.open("rb") as handle:
                handle.seek(position)
                data = handle.read(min(size - position, 1024 * 1024))
            position += len(data)
            pending += data
            if skip_partial:
                pending = pending.split(b"\n", 1)[1] if b"\n" in pending else b""
                skip_partial = False
            *complete, pending = pending.split(b"\n")
            if len(pending) > MODEL_LOG_HISTORY_BYTES:
                complete.append(pending)
                pending = b""
            if complete:
                text = "\n".join(redact(line.decode("utf-8", "replace")) for line in complete)
                yield (text + "\n").encode()
        if await disconnected():
            return
        await asyncio.sleep(LOG_POLL_SECONDS)


metrics = GatewayMetrics()
access_log = AccessLog()
