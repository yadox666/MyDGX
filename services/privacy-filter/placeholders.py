"""Give each distinct secret its own placeholder, without keeping any of its characters.

The same value inside one text reuses the same marker (`<AWS_KEY_1>`). A different
value of the same kind gets the next number. The number is only a counter for that
text: it is not taken from the secret and it is not a hash of it.
"""

from __future__ import annotations

import re
from typing import Any

# Shapes the model often misses or labels too broadly. Order is the match order.
SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S)),
    ("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("OPENAI_KEY", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("BEARER", re.compile(r"(?<=\bBearer )[A-Za-z0-9._~+/-]{16,}=*", re.I)),
)
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_LABEL = re.compile(r"[^A-Za-z0-9]+")


def _luhn(digits: str) -> bool:
    total = 0
    for offset, character in enumerate(reversed(digits)):
        value = int(character)
        if offset % 2:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _overlaps(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(start < right and end > left for left, right in occupied)


def _label(value: str) -> str:
    normalized = _LABEL.sub("_", value).strip("_").upper()
    return normalized or "REDACTED"


def _card_span(text: str) -> str | None:
    digits = re.sub(r"[ -]", "", text)
    if not (13 <= len(digits) <= 19 and digits.isdigit() and digits[0] in "3456" and _luhn(digits)):
        return None
    return "CARD"


def _specific_label(surface: str) -> str | None:
    stripped = surface.strip()
    if not stripped:
        return None
    for label, pattern in SECRET_RULES:
        if pattern.fullmatch(stripped):
            return label
    return _card_span(stripped)


def index_redaction(source: str, spans: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Replace each detected value. Repeated identical values share one placeholder."""
    found: list[tuple[int, int, str]] = []
    occupied: list[tuple[int, int]] = []
    for span in spans:
        start, end = int(span["start"]), int(span["end"])
        if not (0 <= start < end <= len(source)) or _overlaps(start, end, occupied):
            continue
        surface = source[start:end]
        found.append((start, end, _specific_label(surface) or _label(str(span.get("label") or ""))))
        occupied.append((start, end))
    for label, pattern in SECRET_RULES:
        for match in pattern.finditer(source):
            if _overlaps(match.start(), match.end(), occupied):
                continue
            found.append((match.start(), match.end(), label))
            occupied.append((match.span()))
    for match in _CARD.finditer(source):
        if _overlaps(match.start(), match.end(), occupied):
            continue
        if _card_span(match.group()) is None:
            continue
        found.append((match.start(), match.end(), "CARD"))
        occupied.append((match.span()))

    numbers: dict[tuple[str, str], int] = {}
    counts: dict[str, int] = {}
    pieces: list[str] = []
    published: list[dict[str, Any]] = []
    cursor = 0
    for start, end, label in sorted(found):
        surface = source[start:end].strip()
        key = (label, surface)
        if key not in numbers:
            counts[label] = counts.get(label, 0) + 1
            numbers[key] = counts[label]
        placeholder = f"<{label}_{numbers[key]}>"
        pieces.append(source[cursor:start])
        pieces.append(placeholder)
        cursor = end
        published.append({"label": label.lower(), "start": start, "end": end, "placeholder": placeholder})
    pieces.append(source[cursor:])
    return "".join(pieces), published
