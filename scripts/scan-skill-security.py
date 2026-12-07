#!/usr/bin/env python3
"""Scan every stored and shipped skill with the catalog security checker."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.coding_skills import (  # noqa: E402
    HTML_COMMENT,
    MD_HIDDEN,
    SCAN_FAIL,
    SCAN_WARN,
    UNICODE_TAG,
    _load,
    _scan_skill_files,
    shipped_default_skills,
)


def snippet_for(rule_id: str, files: dict[str, str]) -> str:
    blob = "\n".join(f"{name}\n{text}" for name, text in files.items() if isinstance(text, str))
    for _severity, group in (("fail", SCAN_FAIL), ("warn", SCAN_WARN)):
        for item_id, pattern, _title, _detail in group:
            if item_id != rule_id:
                continue
            match = pattern.search(blob)
            if not match:
                return ""
            start = max(0, match.start() - 70)
            end = min(len(blob), match.end() + 70)
            return " ".join(blob[start:end].split())
    if rule_id == "html-comment":
        match = HTML_COMMENT.search(blob)
        if match:
            return " ".join(match.group(0).split())[:220]
    if rule_id == "md-comment":
        match = MD_HIDDEN.search(blob)
        if match:
            return " ".join(match.group(0).split())[:220]
    if rule_id == "unicode-tag":
        match = UNICODE_TAG.search(blob)
        if match:
            return f"U+{ord(match.group(0)):04X}"
    return ""


def main() -> None:
    results: list[tuple[str, str, dict, dict[str, str]]] = []
    for skill in shipped_default_skills():
        files = skill.get("files") or {}
        results.append(("default", skill["id"], _scan_skill_files(files), files))
    for skill in _load()["skills"]:
        files = skill.get("files") or {}
        collection = skill.get("collection") or skill.get("origin") or "import"
        results.append((collection, skill["id"], _scan_skill_files(files), files))

    counts = Counter(scan["status"] for _coll, _sid, scan, _files in results)
    print(
        f"TOTAL {len(results)}  pass={counts.get('pass', 0)}  "
        f"warn={counts.get('warn', 0)}  fail={counts.get('fail', 0)}"
    )
    by_rule: Counter[tuple[str, str]] = Counter()
    for _coll, _sid, scan, _files in results:
        if scan["status"] == "pass":
            continue
        for item in scan["findings"]:
            by_rule[(scan["status"], item["id"])] += 1
    print("BY_RULE")
    for (status, rule_id), count in sorted(by_rule.items(), key=lambda item: (-item[1], item[0][0], item[0][1])):
        print(f"  {status:4} {count:4} {rule_id}")
    print("FLAGGED")
    for collection, skill_id, scan, files in results:
        if scan["status"] == "pass":
            continue
        print(f"\n[{scan['status'].upper()}] {collection} / {skill_id}")
        for item in scan["findings"]:
            snippet = snippet_for(item["id"], files)
            print(f"  - {item['id']}: {item['title']}")
            if snippet:
                print(f"    «{snippet[:240]}»")


if __name__ == "__main__":
    main()
