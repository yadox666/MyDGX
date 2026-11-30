#!/usr/bin/env python3
"""Builds po/en.po and locale/en.json for the GNOME extension.

Spanish is the source language, as in MyDGXTray. English translations come from the macOS
app (Resources/en.lproj/Localizable.strings) when the string matches, and otherwise from
po/en-extra.json. Exits with status 1 and lists the strings that have no translation.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "mydgx-tray@yadox666.github.io"
MAC_STRINGS = ROOT.parent / "macos/MyDGXTray/Resources/en.lproj/Localizable.strings"
EXTRA = ROOT / "po/en-extra.json"
OUTPUT = ROOT / "po/en.po"
# Read by lib/i18n.js so the language can be chosen in Preferences, independently of the session.
CATALOG = EXTENSION / "locale/en.json"

STRINGS_LINE = re.compile(r'^"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)";', re.M)
JS_CALL = re.compile(r"\b_\(\s*'((?:[^'\\]|\\.)*)'\s*\)")


def unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), text)


def po_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


def mac_to_js(text: str) -> str:
    return text.replace("%lld", "%d").replace("%@", "%s")


def js_to_mac(text: str) -> str:
    return text.replace("%d", "%lld").replace("%s", "%@")


def load_mac() -> dict[str, str]:
    if not MAC_STRINGS.exists():
        return {}
    content = MAC_STRINGS.read_text(encoding="utf-8")
    return {unescape(key): unescape(value) for key, value in STRINGS_LINE.findall(content)}


def extract() -> list[str]:
    seen: dict[str, None] = {}
    for path in sorted(EXTENSION.rglob("*.js")):
        for raw in JS_CALL.findall(path.read_text(encoding="utf-8")):
            seen.setdefault(unescape(raw), None)
    return list(seen)


def main() -> int:
    mac = load_mac()
    extra = json.loads(EXTRA.read_text(encoding="utf-8")) if EXTRA.exists() else {}
    entries: list[tuple[str, str]] = []
    missing: list[str] = []
    for msgid in extract():
        translation = extra.get(msgid)
        if translation is None and msgid in mac:
            translation = mac_to_js(mac[msgid])
        if translation is None and js_to_mac(msgid) in mac:
            translation = mac_to_js(mac[js_to_mac(msgid)])
        if translation is None:
            missing.append(msgid)
            continue
        entries.append((msgid, translation))

    lines = [
        'msgid ""',
        'msgstr ""',
        '"Project-Id-Version: mydgx-tray\\n"',
        '"Language: en\\n"',
        '"MIME-Version: 1.0\\n"',
        '"Content-Type: text/plain; charset=UTF-8\\n"',
        '"Content-Transfer-Encoding: 8bit\\n"',
        "",
    ]
    for msgid, msgstr in entries:
        lines += [f'msgid "{po_escape(msgid)}"', f'msgstr "{po_escape(msgstr)}"', ""]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    CATALOG.parent.mkdir(parents=True, exist_ok=True)
    CATALOG.write_text(json.dumps(dict(entries), ensure_ascii=False, indent=0, sort_keys=True) + "\n",
                       encoding="utf-8")
    print(f"{OUTPUT.relative_to(ROOT)}: {len(entries)} translated, {len(missing)} missing")
    for msgid in missing:
        print(f"  missing: {json.dumps(msgid, ensure_ascii=False)}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
