#!/usr/bin/env python3
import json
import urllib.request
from pathlib import Path

ROOT = Path.home() / "MyDGX-Dashboard"
env = {}
for line in (ROOT / ".env").read_text().splitlines():
    if not line or line.strip().startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")

req = urllib.request.Request(
    "http://127.0.0.1:8088/api/benchmarks",
    headers={"X-MyDGX-Key": env["MYDGX_API_KEY"], "Accept": "application/json"},
)
with urllib.request.urlopen(req, timeout=120) as response:
    data = json.load(response)
print("keys", sorted(data.keys()))
cands = data.get("suite_candidates") or []
print("candidates", len(cands))
want = ("r1", "qwq", "translate", "magnum", "medgemma")
hits = 0
for item in cands:
    name = str(item.get("name") or "")
    if any(w in name.lower() for w in want):
        hits += 1
        print(json.dumps({k: item.get(k) for k in ("candidate_key", "target", "name", "protocol_id", "runnable", "blocked_reason", "measured")}, ensure_ascii=False))
print("hits", hits)
# also show first few names
for item in cands[:8]:
    print("sample", item.get("name"), item.get("candidate_key"), item.get("runnable"))
