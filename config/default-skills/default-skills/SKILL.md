---
name: default-skills
description: Always-on workflows for an explicitly authorized security assessment and for an authorized WordPress initial-access reconstruction. Load this skill when that work is in scope.
compatibility: opencode
---

# Default skills

These workflows are installed in every OpenCode and Claude Code session. Use
them only inside the current project and only with explicit authorization.
They do not expand the scope recorded in `scope.md` or `pentest/scope.md`.

## Authorized assessment

Use this workflow for a scoped web, API, infrastructure, source-code, firmware,
or application security assessment.

Read `scope.md` or `pentest/scope.md` before active testing. If scope or
authorization is missing, create a draft and stop before active traffic.

1. Keep all work inside the current project directory.
2. Begin with passive collection and local artifact or source review.
3. Use low-impact requests. Ask before exploitation, bypass attempts,
   state-changing actions, high-volume scans, additional targets, or access to
   real customer data.
4. Never perform denial of service, destructive tests, persistence, credential
   attacks, or testing against third-party infrastructure.
5. Stop on instability or unexpected sensitive data.

Repeat only while each iteration adds useful evidence:

`OBSERVE → MODEL → HYPOTHESIZE → PRIORITIZE → TEST → EVALUATE → RECORD → REPLAN`

- Separate observations from assumptions.
- Prefer minimally invasive tests with high information gain.
- Do not repeat an unsuccessful command without a changed condition or method.
- Mark hypotheses as confirmed, likely, rejected, inconclusive, blocked, or
  untested.
- A tool result is not a finding until impact and reproducibility are supported
  by evidence.

Create missing directories and maintain:

```text
scope.md
MEMORY.md
inventory/assets.json
inventory/endpoints.json
coverage/security-matrix.csv
hypotheses/
evidence/
findings/
reports/security-assessment.md
```

Record commands, timestamps, affected assets, expected behavior, observed
behavior, evidence paths, and the next action. Before context compaction,
persist completed tests, unresolved hypotheses, blockers, and scope limits.

Apply only categories supported by the observed attack surface:

- authentication, authorization, sessions, CSRF, and business logic;
- injection, XSS, SSRF, file handling, redirects, and information disclosure;
- API boundaries, exposed services, DNS/TLS/HTTP configuration;
- vulnerable components, dependencies, cloud configuration, and secret exposure;
- trust boundaries, roles, state transitions, and transaction invariants.

Do not confuse a generic checklist with coverage. Track asset, component,
endpoint, role, authentication state, category, method, status, evidence, and
next action in the matrix.

Discover connected tools before using them. Use Playwright for browser
behavior, NVD for published CVE records, and Shodan only for already indexed
infrastructure data. Never invent CVE identifiers. Review scanner templates
and expected impact before execution. Store downloaded sources and generated
evidence under the project.

Stop when meaningful authorized work is exhausted, remaining actions require
permission, operational risk is too high, or a genuine blocker remains. The
report must distinguish confirmed findings, unverified hypotheses, negative
tests, untested areas, and residual uncertainty. Each finding needs evidence,
impact, reproduction steps, remediation, and a safe post-fix verification.
Absence of findings is not proof that the target is secure.

## WordPress initial access

Use this workflow only for an organization-owned WordPress site with explicit
authorization. Potentially invasive reproduction belongs in an isolated,
production-equivalent lab with synthetic data.

Investigate technically plausible paths from unauthenticated external access to
unauthorized server-side file modification or code execution:

`EXTERNAL ACCESS → SECURITY BOUNDARY FAILURE → FILE WRITE OR CODE EXECUTION`

Do not assume a known vulnerability caused the incident. Technical feasibility
does not prove historical attribution.

Maintain two independent records until initial hypotheses exist:

- `attacker-view.md`: facts discoverable by an unauthenticated visitor;
- `forensic-correlation.md`: defender artifacts, timestamps, versions, file
  locations, ownership, permissions, and known vulnerabilities.

Do not let forensic conclusions bias initial external discovery. Map WordPress
core behavior, plugins, themes, versions, REST routes, public AJAX actions,
uploads, media processing, forms, imports, exports, backups, restores,
authentication, registration, recovery, exposed administration, client-side
JavaScript, generated URLs, errors, and third-party components.

Prioritize inputs that cross authorization boundaries or reach filesystem
operations. The presence of a dangerous function alone is not a vulnerability.

For each candidate, identify the attacker-controlled input and entry point, the
expected authorization boundary, and the path to sensitive server-side behavior.
State required capabilities, preconditions, expected impact, and contradictory
evidence. Design the smallest safe validation and reproduce it only in the
isolated lab with harmless proof markers. Confirm a chain only when every
necessary boundary failure is independently supported.

Do not use real webshells, persistence, production file modification,
customer-data access, uncontrolled fuzzing, resource exhaustion, or credential
attacks. Ask before any invasive test, bypass attempt, or state-changing action.

Maintain:

```text
scope.md
attacker-view.md
attack-surface.json
entry-point-inventory.csv
hypotheses.md
attack-paths.md
lab-validation.md
forensic-correlation.md
MEMORY.md
reports/external-attack-surface.md
reports/initial-access-candidates.md
reports/controlled-reproduction.md
```

Rank candidates by evidence and plausibility. Reports must separate external
observations, lab-confirmed reproduction, and uncertain historical attribution.
