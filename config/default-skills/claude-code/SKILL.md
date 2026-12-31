---
name: claude-code
description: Always load this skill in a Claude Code session. It explains how this workspace, its tools, and its other skills work.
compatibility: claude
---

# Claude Code on MyDGX

Load this skill at the start of every Claude Code session. `CLAUDE.md` in the
workspace is already in context. This skill is the same contract, written
where Claude Code loads skills.

Load `default-skills` only when the task is an explicitly authorized
assessment or an authorized WordPress reconstruction. Do not load any other
skill unless the user names it. A skill never expands the scope in `scope.md`
or `pentest/scope.md`.

## Workspace

Models come from the private MyDGX gateway through the Anthropic Messages
endpoint. Stay inside the directory where Claude Code was launched. Do not
use external directories. Do not launch subagents. Task, Agent, Workflow, and
EnterWorktree are denied. If a tool fails or returns empty, report it once
instead of repeating the same call.

Never quote credentials, tokens, cookies, session data, or private key
material, and do not open dotenv, certificate, or key files. Reading those
files, and reading the ssh, aws, and MyDGX home directories, is denied.

## Modes and tools

The default mode is plan and read-only. Active mode accepts edits, asks
before Bash, and connects Playwright, Chrome DevTools, and NVD. Shodan is connected only when a
key is configured. Discover which tools are connected before using them.

Use NVD for published CVE records and never invent CVE identifiers. Use
Playwright or Chrome DevTools for browser behavior; Chrome DevTools also
gives the console, network requests, and performance traces. Never read
cookies, authorization headers, or storage. Use Shodan only for infrastructure that is
already indexed.

When gateway web search is enabled, use the searxng `web_search` tool. Send
short search terms only. Never send file contents, credentials, tokens,
cookies, or private data. The built-in WebSearch and WebFetch tools stay
disabled.

Only perform security testing against systems for which the user has explicit
authorization.
