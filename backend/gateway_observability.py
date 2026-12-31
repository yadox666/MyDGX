"""Gateway metrics, access log and live log streams.

SECURITY NOTES:
- Nothing here records prompts, completions, headers, API keys, query strings or client IPs.
- Live activity keeps the phase, counters and timings of each request, never its text or tool names.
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
import weakref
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
# Prompt tokens served from the engine's prefix cache: OpenAI, Anthropic and llama.cpp spellings.
CACHED_RE = re.compile(rb'"(cached_tokens|cache_read_input_tokens|cache_n)"\s*:\s*(\d+)')
# llama.cpp closes streams with timings even when the client did not ask for usage.
TIMINGS_RE = re.compile(rb'"(prompt_n|predicted_n)"\s*:\s*(\d+)')
# Quotes inside generated text arrive escaped, so these only match real JSON keys.
PHASE_RE = re.compile(
    rb'(?P<tool>"tool_calls"\s*:\s*\[\s*\{|"input_json_delta"|"tool_use"|"response\.function_call_arguments\.delta")'
    rb'|(?P<thinking>"(?:reasoning_content|reasoning)"\s*:\s*"[^"]|"thinking_delta"|"response\.reasoning[a-z_.]*\.delta")'
    rb'|(?P<writing>"content"\s*:\s*"[^"]|"text_delta"|"response\.output_text\.delta")'
)
PHASE_CARRY = 48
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
        self.timings: dict[bytes, int] = {}
        self.cache_outside_prompt = False

    def feed(self, chunk: bytes) -> None:
        window = self.carry + chunk
        if b"_tokens" in window:
            for name, value in USAGE_RE.findall(window):
                self.values[USAGE_KIND[name]] = int(value)
        if b"cache" in window:
            for name, value in CACHED_RE.findall(window):
                self.values["cached"] = int(value)
                self.cache_outside_prompt = name == b"cache_read_input_tokens"
        if b"_n\"" in window:
            self.timings.update((name, int(value)) for name, value in TIMINGS_RE.findall(window))
        self.carry = window[-64:]

    def usage(self) -> dict[str, int]:
        """Reported usage, completed with llama.cpp timings, where prompt_n leaves the cached part out."""
        values = dict(self.values)
        if "prompt" not in values and b"prompt_n" in self.timings:
            values["prompt"] = self.timings[b"prompt_n"] + values.get("cached", 0)
        if "completion" not in values and b"predicted_n" in self.timings:
            values["completion"] = self.timings[b"predicted_n"]
        return values

    def prompt_total(self) -> int | None:
        """Whole prompt including the cached part, which Anthropic reports separately."""
        values = self.usage()
        if "prompt" not in values:
            return None
        return values["prompt"] + (values.get("cached", 0) if self.cache_outside_prompt else 0)


class LiveRequest:
    """Phase and timing of one request in progress. `state` is the request state that gets the model alias."""

    def __init__(self, endpoint: str, state: Any) -> None:
        self.endpoint = endpoint
        self.state = state
        self.started = self.last_data = time.monotonic()
        self.phase = "waiting"
        self.streaming = False
        self.carry = b""

    @property
    def model(self) -> str | None:
        return getattr(self.state, "model_alias", None)

    def feed(self, chunk: bytes) -> None:
        self.last_data = time.monotonic()
        window = self.carry + chunk
        for match in PHASE_RE.finditer(window):
            self.phase = str(match.lastgroup)
        self.carry = window[-PHASE_CARRY:]

    def report(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "endpoint": self.endpoint,
            "phase": self.phase,
            "streaming": self.streaming,
            "seconds": round(now - self.started, 1),
            "quiet_seconds": round(now - self.last_data, 1),
        }


class LiveActivity:
    """Requests in progress. Weak references: one dropped without finishing must not look hung forever."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.requests: weakref.WeakSet[LiveRequest] = weakref.WeakSet()
        self.last: dict[str, dict[str, Any]] = {}
        self.progress: dict[tuple[str, int], tuple[tuple[int, int, int], float]] = {}

    def start(self, endpoint: str, state: Any) -> LiveRequest:
        entry = LiveRequest(endpoint, state)
        self.requests.add(entry)
        return entry

    def finish(self, entry: LiveRequest, sniffer: UsageSniffer | None) -> None:
        self.requests.discard(entry)
        if entry.model and sniffer is not None and (usage := sniffer.usage()):
            self.last[entry.model] = {
                "prompt_tokens": sniffer.prompt_total(),
                "cached_tokens": usage.get("cached"),
                "completion_tokens": usage.get("completion"),
                "seconds": round(time.monotonic() - entry.started, 1),
            }

    def by_model(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for entry in sorted(self.requests, key=lambda item: item.started):
            if entry.model:
                grouped.setdefault(entry.model, []).append(entry.report())
        return grouped

    def slots(self, model: str, payload: Any) -> list[dict[str, Any]]:
        """Busy llama.cpp slots, numbers only. It is the only view into requests sent without streaming."""
        now = time.monotonic()
        busy: list[dict[str, Any]] = []
        for slot in payload if isinstance(payload, list) else []:
            if not isinstance(slot, dict):
                continue
            key = (model, slot_number(slot.get("id")))
            if slot.get("is_processing") is not True:
                self.progress.pop(key, None)
                continue
            following = slot.get("next_token")
            following = following[0] if isinstance(following, list) and following else following
            decoded = slot_number(following.get("n_decoded")) if isinstance(following, dict) else 0
            cached = slot_number(slot.get("n_prompt_tokens_cache"))
            read = cached + slot_number(slot.get("n_prompt_tokens_processed"))
            mark = (slot_number(slot.get("id_task")), read, decoded)
            previous = self.progress.get(key)
            since = previous[1] if previous and previous[0] == mark else now
            self.progress[key] = (mark, since)
            busy.append({
                "phase": "generating" if decoded else "reading",
                # n_prompt_tokens grows batch by batch, so the total is only known once reading ends.
                "prompt_tokens": read if decoded else None,
                "read_tokens": read,
                "cached_tokens": cached,
                "generated_tokens": decoded,
                "quiet_seconds": round(now - since, 1),
            })
        return busy


def slot_number(value: Any) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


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
live = LiveActivity()
access_log = AccessLog()
