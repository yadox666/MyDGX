#!/usr/bin/env python3
"""Create an OpenCode workspace configured for the MyDGX gateway."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from mcp_env import secret_available

SPANISH = os.environ.get("MYDGX_LANGUAGE") == "es"


def tr(spanish: str, english: str) -> str:
    return spanish if SPANISH else english

PLAYWRIGHT_MCP = "@playwright/mcp@0.0.83"
CHROME_DEVTOOLS_MCP = "chrome-devtools-mcp@1.17.0"
MAC_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
SHODAN_MCP = "@burtthecoder/mcp-shodan@1.0.32"
NVD_MCP = "@cyanheads/nist-nvd-mcp-server@0.3.2"
SEARXNG_MCP = Path(__file__).resolve().parent / "opencode_searxng_mcp.py"
# Inyecta SHODAN_API_KEY/NVD_API_KEY (entorno o .env de MyDGX) solo en el MCP.
MCP_ENV = Path(__file__).resolve().parent / "mcp_env.py"


def with_secrets(names: list[str], command: list[str]) -> list[str]:
    return [sys.executable, str(MCP_ENV), *names, "--", *command]
DEFAULT_CONTEXT = 262_144
SMALL_MODEL_MIN_CONTEXT = 16_384
REASONING_VARIANTS = ("none", "low", "medium", "high")
DEFAULT_STEPS = 8192
DEFAULT_MAX_OUTPUT = 32_000
MIN_MAX_OUTPUT = 4096
# The agents' system prompt plus tool and MCP schemas take ~16k tokens before the
# first message; below this the request fails and auto-compaction loops forever.
DEFAULT_MIN_AGENT_CONTEXT = 32_768
MANAGED_ASSISTANT_OWNER = "mydgx:managed-assistant"
# OpenCode aplica la última regla que coincide: la general va primero.
READ_RULES = {
    "*": "allow",
    "*.env": "deny",
    "*.env.*": "deny",
    "*.env.example": "allow",
    "*.pem": "deny",
    "*.key": "deny",
}
SKILLS_SOURCE = Path(__file__).resolve().parents[1] / "config" / "opencode" / "skills"
DEFAULT_SKILLS = Path(__file__).resolve().parents[1] / "config" / "default-skills"
SKILLS_LEDGER = ".mydgx-skills.json"
SHARED_SKILLS = {"default-skills"}
AGENT_SKILLS = {"opencode": "opencode", "claude": "claude-code"}


def _copy_skill_tree(source: Path, destination: Path) -> None:
    if destination.is_symlink() or destination.exists():
        shutil.rmtree(destination)
    destination.mkdir()
    for path in source.rglob("*"):
        if path.is_symlink():
            continue
        relative = path.relative_to(source)
        if ".." in relative.parts:
            continue
        copied = destination / relative
        if path.is_dir():
            copied.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copied)


def _install_tree(source: Path, target: Path, names: list[str], *, skip: set[str] | None = None) -> None:
    if not source.is_dir():
        return
    skipped = skip or set()
    for item in sorted(source.iterdir()):
        if item.name in skipped or not item.is_dir() or item.is_symlink() or item.name.startswith(".") or not (item / "SKILL.md").is_file():
            continue
        _copy_skill_tree(item, target / item.name)
        if item.name not in names:
            names.append(item.name)


def install_skills(target: Path, agent: str = "") -> None:
    """Copy the session skills, then the shipped skills for this agent.

    MYDGX_SKILLS_DIR is the set chosen in the tray for this launch. That set
    replaces the skills this installer wrote last time. default-skills is copied
    into every session. The opencode skill is copied only for OpenCode, and the
    claude-code skill only for Claude Code. Those shipped skills are never removed.
    """
    override = os.environ.get("MYDGX_SKILLS_DIR", "").strip()
    authoritative = False
    source = SKILLS_SOURCE
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_dir() or candidate.is_symlink():
            raise SystemExit(
                tr(
                    f"ERROR: MYDGX_SKILLS_DIR no es un directorio: {override}",
                    f"ERROR: MYDGX_SKILLS_DIR is not a directory: {override}",
                )
            )
        source = candidate.resolve()
        authoritative = True
    elif not source.is_dir() and not DEFAULT_SKILLS.is_dir():
        raise SystemExit(
            tr(
                f"ERROR: no se encontraron las plantillas de skills en {SKILLS_SOURCE}",
                f"ERROR: skill templates not found at {SKILLS_SOURCE}",
            )
        )
    target.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    _install_tree(source, target, names)
    other = {name for key, name in AGENT_SKILLS.items() if key != agent}
    _install_tree(DEFAULT_SKILLS, target, names, skip=other if agent else None)
    protected = set(SHARED_SKILLS)
    protected.add(AGENT_SKILLS[agent]) if agent in AGENT_SKILLS else protected.update(AGENT_SKILLS.values())
    ledger = target / SKILLS_LEDGER
    if not authoritative:
        return
    previous: list[str] = []
    if ledger.is_file() and not ledger.is_symlink():
        try:
            loaded = json.loads(ledger.read_text(encoding="utf-8")).get("names")
            previous = [name for name in loaded or [] if isinstance(name, str)]
        except (OSError, json.JSONDecodeError):
            previous = []
    for name in previous:
        if name in names or name in protected or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", name):
            continue
        stale = target / name
        if stale.is_dir() and not stale.is_symlink():
            shutil.rmtree(stale)
    ledger.write_text(json.dumps({"names": names}, indent=2) + "\n", encoding="utf-8")

INSTRUCTIONS = """\
You are using models served through the private MyDGX gateway.

Never read or quote .env files, credentials, tokens, keys, cookies, session data,
or private key material. Stay inside the workspace where OpenCode was launched.
Do not use external directories. Do not launch subagents. If a tool fails or
returns empty, report it once instead of repeating the same call.

Browser (Playwright, Chrome DevTools), Shodan, and NVD tools exist only in the
active profile. Discover which tools are connected before using them. Never read
cookies, authorization headers, or storage through the browser tools. Use NVD for published CVE records and
never invent CVE identifiers. Only perform security testing against systems for
which the user has explicit authorization.

When gateway web search is enabled, the searxng web_search tool is available in
both profiles. It queries the public web through local SearXNG. Send short
search terms only. Never send file contents, credentials, tokens, cookies, or
private data. The built-in websearch and webfetch tools stay disabled.

The opencode skill is installed in every session. Load it before other work.
default-skills is installed in every session. Load it when the task is an
authorized assessment or an authorized WordPress reconstruction. Do not load
any other skill unless the user names it. Skills never expand the scope or
authorization in scope.md.
"""

SCOPE = """\
# Scope

**Project:** Authorized local workspace
**Date started:** {today}

## In scope

- Document the authorized systems and objectives here.

## Out of scope

- Third-party infrastructure without written authorization.
- Destructive testing, denial of service, or credential attacks.

## Constraints

- Use low-impact request rates.
- Stop on instability or unexpected sensitive data.
- Store evidence inside this project.
"""

METHODOLOGY = """\
# Methodology

1. Confirm scope and authorization before active testing.
2. Start with passive collection and local artifact review.
3. Model the attack surface and trust boundaries.
4. Form evidence-based hypotheses and select minimally invasive tests.
5. Record evidence, negative results, blockers, and residual uncertainty.
6. Propose remediation and safe post-fix verification.
"""


def request_json(url: str, api_key: str) -> dict:
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def discover(base_url: str, api_key: str) -> tuple[list[dict], bool]:
    root = base_url.removesuffix("/v1").rstrip("/")
    health = request_json(f"{root}/health", api_key)
    if health.get("status") != "ok":
        raise RuntimeError(tr("el gateway está desactivado", "the gateway is disabled"))
    web_search = health.get("web_search", True)
    if not isinstance(web_search, bool):
        web_search = True
    payload = request_json(f"{base_url.rstrip('/')}/models", api_key)
    models = []
    for item in payload.get("data", []):
        model_id = item.get("id")
        task = item.get("task", "chat")
        if model_id and task in {"chat", "vision"}:
            context = item.get("context_length", DEFAULT_CONTEXT)
            if not isinstance(context, int) or context < 1:
                context = DEFAULT_CONTEXT
            # Gateways anteriores no publican capabilities; se asume tool calling.
            capabilities = item.get("capabilities") or {}
            modalities = item.get("input_modalities") or ["text"]
            models.append({
                "id": model_id,
                "name": str(item.get("name") or item.get("display_name") or model_id),
                "context": context,
                "task": task,
                "tools": bool(capabilities.get("tools", True)),
                "reasoning": bool(capabilities.get("reasoning", False)),
                "reasoning_default": bool(capabilities.get("reasoning_default", capabilities.get("reasoning", False))),
                "vision": bool(capabilities.get("vision", task == "vision" or "image" in modalities)),
                "assistant": item.get("owned_by") == MANAGED_ASSISTANT_OWNER,
                "profile": str(item.get("owned_by") or "").removeprefix("mydgx:"),
            })
    if not models:
        raise RuntimeError(
            tr(
                "el gateway no publica ningún modelo de chat o visión",
                "the gateway does not publish any chat or vision models",
            )
        )
    return models, web_search


def max_output_tokens(context: int, env_name: str) -> int:
    try:
        value = int(os.environ.get(env_name, "0"))
    except ValueError:
        value = 0
    if value > 0:
        return value
    return max(MIN_MAX_OUTPUT, min(DEFAULT_MAX_OUTPUT, context // 8))


def step_limit() -> int:
    try:
        value = int(os.environ.get("MYDGX_OPENCODE_MAX_STEPS", str(DEFAULT_STEPS)))
    except ValueError:
        value = DEFAULT_STEPS
    return value if value > 0 else 2_147_483_647


def opencode_major(version: str) -> int:
    match = re.search(r"(?<!\d)(\d+)(?:\.\d+)", version)
    return int(match.group(1)) if match else 1


def min_agent_context() -> int:
    try:
        value = int(os.environ.get("MYDGX_AGENT_MIN_CONTEXT", str(DEFAULT_MIN_AGENT_CONTEXT)))
    except ValueError:
        value = DEFAULT_MIN_AGENT_CONTEXT
    return max(value, 0)


def context_error(models: list[dict], minimum: int) -> str:
    loaded = ", ".join(
        f"{model['id']} ({model['context']} tokens"
        + (
            f", {tr('perfil', 'profile')} {model['profile']}"
            if model.get("profile")
            else ""
        )
        + ")"
        for model in models
    )
    return tr(
        f"ERROR: los agentes de código necesitan un modelo con al menos {minimum} tokens de contexto.\n"
        f"       Su prompt de sistema y sus herramientas ocupan unos 16 000 antes del primer mensaje.\n"
        f"       Cargados: {loaded}.\n"
        "       Sube el contexto del perfil en el dashboard (Perfiles → editar → contexto, p. ej. 65536)\n"
        "       y vuelve a cargarlo, o fija MYDGX_AGENT_MIN_CONTEXT si sabes lo que haces.",
        f"ERROR: code agents need a model with at least {minimum} context tokens.\n"
        f"       System prompt and tools use about 16,000 before the first message.\n"
        f"       Loaded: {loaded}.\n"
        "       Raise profile context in the dashboard (Profiles → edit → context, e.g. 65536)\n"
        "       and reload it, or set MYDGX_AGENT_MIN_CONTEXT if you know what you're doing.",
    )


def select_model(models: list[dict], requested: str) -> dict:
    minimum = min_agent_context()
    if requested:
        selected = next((model for model in models if model["id"] == requested), None)
        if selected is None:
            available = ", ".join(model["id"] for model in models)
            raise SystemExit(
                tr(
                    f"ERROR: el modelo {requested!r} no está cargado. Disponibles: {available}",
                    f"ERROR: model {requested!r} is not loaded. Available: {available}",
                )
            )
        if selected["context"] < minimum:
            raise SystemExit(context_error([selected], minimum))
    else:
        usable = [model for model in models if model["context"] >= minimum]
        if not usable:
            raise SystemExit(context_error(models, minimum))
        # El gateway ordena alfabéticamente; se prefiere un modelo del perfil
        # con tool calling, de chat y con más contexto antes que el asistente.
        selected = min(
            usable,
            key=lambda model: (
                model["assistant"], not model["tools"], model["task"] != "chat", -model["context"],
            ),
        )
    if not selected["tools"]:
        print(
            tr(
                f"AVISO: {selected['id']} no admite tool calling en el gateway "
                "(llama.cpp sin --jinja); el agente no podrá usar herramientas.",
                f"WARNING: {selected['id']} does not support tool calling on the gateway "
                "(llama.cpp without --jinja); the agent cannot use tools.",
            ),
            file=sys.stderr,
        )
    return selected


def parameter_billions(model: dict) -> float | None:
    """Active parameters from names like 'Qwen3-8B' or 'Qwen3-30B-A3B'."""
    text = f"{model.get('name', '')} {model['id']}"
    active = re.search(r"(?<![A-Za-z0-9])A(\d+(?:\.\d+)?)B(?![A-Za-z])", text)
    if active:
        return float(active.group(1))
    total = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)[Bb](?![A-Za-z])", text)
    return float(total.group(1)) if total else None


def select_small_model(models: list[dict], selected: dict) -> dict | None:
    """Faster loaded model for titles and summaries; None reuses the main one."""
    requested = os.environ.get("MYDGX_SMALL_MODEL", "").strip()
    if requested:
        chosen = next((model for model in models if model["id"] == requested), None)
        if chosen is None:
            raise SystemExit(
                tr(
                    f"ERROR: MYDGX_SMALL_MODEL={requested!r} no está cargado.",
                    f"ERROR: MYDGX_SMALL_MODEL={requested!r} is not loaded.",
                )
            )
        return None if chosen["id"] == selected["id"] else chosen
    main_size = parameter_billions(selected)
    if main_size is None:
        return None
    candidates = [
        (size, model)
        for model in models
        if model["id"] != selected["id"]
        and model["tools"]
        and not model["assistant"]
        and model["context"] >= SMALL_MODEL_MIN_CONTEXT
        and (size := parameter_billions(model)) is not None
        and size <= main_size * 0.6
    ]
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def playwright_command(workspace: Path) -> list[str]:
    command = ["npx", "-y", PLAYWRIGHT_MCP, "--headless", "--no-sandbox"]
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    browser = os.environ.get("MYDGX_PLAYWRIGHT_BROWSER", "").strip()
    if not browser and chrome.is_file():
        browser = "chrome"
    if browser:
        profile = workspace / ".opencode" / "playwright-profile"
        profile.mkdir(parents=True, exist_ok=True)
        command.extend(["--browser", browser, "--user-data-dir", str(profile)])
    else:
        command.append("--isolated")
    return command


def chrome_executable() -> str:
    if MAC_CHROME.is_file():
        return str(MAC_CHROME)
    for name in ("google-chrome-stable", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def chrome_devtools_args(workspace: Path, agent_dir: str) -> list[str] | None:
    """npx arguments for Chrome DevTools MCP, or None without Chrome.

    By default each workspace gets its own headless profile, like Playwright.
    MYDGX_CHROME_PROFILE points at a profile the user signs into; that browser
    opens a window so the user can see it and log in.
    """
    chrome = chrome_executable()
    if not chrome:
        return None
    args = ["-y", CHROME_DEVTOOLS_MCP, "--no-usage-statistics"]
    shared = os.environ.get("MYDGX_CHROME_PROFILE", "").strip()
    if shared:
        args.append(f"--userDataDir={Path(shared).expanduser()}")
    else:
        profile = workspace / agent_dir / "chrome-devtools-profile"
        profile.mkdir(parents=True, exist_ok=True)
        args.extend(["--headless", f"--userDataDir={profile}"])
    if chrome != str(MAC_CHROME):
        args.append(f"--executablePath={chrome}")
    return args


def write_config(
    workspace: Path,
    base_url: str,
    models: list[dict],
    selected: dict,
    active: bool,
    version: str,
    web_search: bool = True,
) -> Path:
    config_dir = workspace / ".opencode"
    config_dir.mkdir(parents=True, exist_ok=True)
    instructions = config_dir / "BUGHUNTER-LAB.md"
    major = opencode_major(version)

    options = {
        "baseURL": base_url.rstrip("/"),
        "apiKey": "{env:MYDGX_GATEWAY_API_KEY}",
        "timeout": 1_800_000,
        "headerTimeout": 1_800_000,
        "chunkTimeout": 1_800_000,
    }
    model_config = {
        model["id"]: {
            "name": model["id"],
            "modelID": model["id"],
            "tool_call": model["tools"],
            "reasoning": model["reasoning"],
            "attachment": model["vision"],
            "modalities": {
                "input": ["text", "image"] if model["vision"] else ["text"],
                "output": ["text"],
            },
            "temperature": True,
            "limit": {
                "context": model["context"],
                "output": max_output_tokens(model["context"], "MYDGX_OPENCODE_MAX_OUTPUT_TOKENS"),
            },
        }
        for model in models
        if model["context"] >= min_agent_context() or model["id"] == selected["id"]
    }
    small = select_small_model(models, selected)
    small_id = (small or selected)["id"]
    if small and small_id not in model_config:
        model_config[small_id] = {
            "name": small_id,
            "modelID": small_id,
            "tool_call": small["tools"],
            "reasoning": small["reasoning"],
            "attachment": small["vision"],
            "modalities": {"input": ["text"], "output": ["text"]},
            "temperature": True,
            "limit": {
                "context": small["context"],
                "output": max_output_tokens(small["context"], "MYDGX_OPENCODE_MAX_OUTPUT_TOKENS"),
            },
        }
    if major < 2:
        # Validated with OpenCode 1.19: variants feed reasoning_effort (--variant or
        # the variant shortcut); without one the profile's default applies.
        for model in models:
            if model["reasoning"] and model["id"] in model_config:
                model_config[model["id"]]["variants"] = {
                    effort: {"reasoningEffort": effort} for effort in REASONING_VARIANTS
                }
        # Titles and summaries should not think; this entry calls the same model
        # with reasoning_effort=none.
        if (small or selected)["reasoning"]:
            fast_id = f"{small_id}-fast"
            model_config[fast_id] = {
                **{key: value for key, value in model_config[small_id].items() if key != "variants"},
                "id": small_id,
                "name": f"{small_id} (fast)",
                "reasoning": False,
                "options": {"reasoningEffort": "none"},
            }
            small_id = fast_id
    if major >= 2:
        provider = {
            "name": "MyDGX",
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": options,
            "models": model_config,
        }
        provider_key = "providers"
    else:
        for value in model_config.values():
            value.pop("modelID", None)
        provider = {
            "npm": "@ai-sdk/openai-compatible",
            "name": "MyDGX",
            "options": options,
            "models": model_config,
        }
        provider_key = "provider"

    denied = {
        "webfetch": "deny",
        "websearch": "deny",
        "task": "deny",
        "question": "deny",
        "external_directory": "deny",
        "doom_loop": "deny",
    }
    plan_permissions = {**denied, "skill": "allow", "read": READ_RULES, "edit": "deny", "bash": "deny"}
    active_permissions = {
        **denied,
        "skill": "allow",
        "read": READ_RULES,
        "edit": "allow",
        "glob": "allow",
        "grep": "allow",
        "list": "allow",
        "bash": "ask",
        "playwright_*": "allow",
        "chrome-devtools_*": "allow",
        "shodan_*": "allow",
        "nvd_*": "allow",
    }
    if web_search:
        plan_permissions["searxng_*"] = "allow"
        active_permissions["searxng_*"] = "allow"
    permissions = active_permissions if active else plan_permissions
    tools = {"webfetch": False, "websearch": False, "skill": True, "question": False}
    if not active:
        tools.update({"write": False, "edit": False, "bash": False})

    config: dict = {
        "$schema": "https://opencode.ai/config.json",
        "model": f"mydgx/{selected['id']}",
        "small_model": f"mydgx/{small_id}",
        "share": "disabled",
        "autoupdate": False,
        "snapshot": False,
        "lsp": False,
        "formatter": False,
        "subagent_depth": 0,
        "default_agent": "build" if active else "plan",
        "enabled_providers": ["mydgx"],
        "instructions": [str(instructions)],
        "permission": permissions,
        "tools": tools,
        # Sin "prompt": en OpenCode sustituye al system prompt base del agente.
        # Las reglas de MyDGX llegan mediante "instructions".
        "agent": {
            "plan": {
                "steps": step_limit(),
                "maxSteps": step_limit(),
                "permission": plan_permissions,
            },
            "build": {
                "mode": "primary",
                "steps": step_limit(),
                "maxSteps": step_limit(),
                "permission": permissions,
            },
        },
        provider_key: {"mydgx": provider},
    }
    mcp: dict = {}
    if web_search:
        mcp["searxng"] = {
            "type": "local",
            "command": [sys.executable, str(SEARXNG_MCP)],
            "environment": {
                "MYDGX_GATEWAY_URL": base_url.rstrip("/"),
                "MYDGX_GATEWAY_API_KEY": "{env:MYDGX_GATEWAY_API_KEY}",
            },
            "enabled": True,
            "timeout": 20_000,
        }
    if active:
        mcp.update({
            "playwright": {
                "type": "local",
                "command": playwright_command(workspace),
                "environment": {
                    "PLAYWRIGHT_BROWSERS_PATH": "{env:PLAYWRIGHT_BROWSERS_PATH}",
                    "HOME": "{env:HOME}",
                },
                "enabled": True,
                "timeout": 120_000,
            },
            "shodan": {
                "type": "local",
                "command": with_secrets(["SHODAN_API_KEY"], ["npx", "-y", SHODAN_MCP]),
                "enabled": secret_available("SHODAN_API_KEY"),
                "timeout": 30_000,
            },
            "nvd": {
                "type": "local",
                "command": with_secrets(["NVD_API_KEY"], ["npx", "-y", NVD_MCP]),
                "environment": {
                    "MCP_TRANSPORT_TYPE": "stdio",
                    "NVD_REQUEST_TIMEOUT_MS": "30000",
                },
                "enabled": True,
                "timeout": 60_000,
            },
        })
        chrome = chrome_devtools_args(workspace, ".opencode")
        if chrome:
            mcp["chrome-devtools"] = {
                "type": "local",
                "command": ["npx", *chrome],
                "environment": {"CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS": "1", "HOME": "{env:HOME}"},
                "enabled": True,
                "timeout": 120_000,
            }
    if mcp:
        config["mcp"] = mcp

    payload = json.dumps(config, indent=2) + "\n"
    path = config_dir / "opencode.json"
    path.write_text(payload, encoding="utf-8")
    (workspace / "opencode.json").write_text(payload, encoding="utf-8")
    return path


def create_workspace(workspace: Path, slug: str, version: str) -> None:
    workspace.mkdir(parents=True, exist_ok=True)
    config_dir = workspace / ".opencode"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "BUGHUNTER-LAB.md").write_text(INSTRUCTIONS + "\n", encoding="utf-8")
    version_match = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", version)
    plugin_version = version_match.group(1) if version_match else "1.19.0"
    (config_dir / "package.json").write_text(
        json.dumps(
            {"dependencies": {"@opencode-ai/plugin": plugin_version}},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    install_skills(workspace / ".opencode" / "skills", agent="opencode")
    readme = workspace / "README.md"
    if not readme.exists():
        readme.write_text(
            "# OpenCode · MyDGX\n\n"
            "Este workspace usa el gateway privado de MyDGX. Cada proyecto puede "
            "vivir en un subdirectorio; la configuración está en el directorio raíz.\n",
            encoding="utf-8",
        )
    if slug:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", slug):
            raise SystemExit(
                tr(
                    "ERROR: el nombre debe usar minúsculas, números, _ o -.",
                    "ERROR: name must use lowercase letters, digits, _ or -.",
                )
            )
        project = workspace / slug
        project.mkdir(parents=True, exist_ok=True)
        pentest = project / "pentest"
        pentest.mkdir(parents=True, exist_ok=True)
        scope = pentest / "scope.md"
        if not scope.exists():
            scope.write_text(SCOPE.format(today=date.today().isoformat()), encoding="utf-8")
        methodology = pentest / "methodology.md"
        if not methodology.exists():
            methodology.write_text(METHODOLOGY, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--model", default="")
    parser.add_argument("--slug", default="")
    parser.add_argument("--active", action="store_true")
    parser.add_argument("--assets-only", action="store_true")
    args = parser.parse_args()

    create_workspace(args.workspace, args.slug, args.version)
    if args.assets_only:
        print(args.workspace.resolve())
        return 0
    try:
        models, web_search = discover(args.base_url, os.environ.get("MYDGX_GATEWAY_API_KEY", ""))
    except (OSError, RuntimeError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise SystemExit(
            tr(
                f"ERROR: no se pudo configurar OpenCode desde {args.base_url}: {exc}",
                f"ERROR: could not configure OpenCode from {args.base_url}: {exc}",
            )
        ) from exc
    if not web_search:
        print(
            tr(
                "AVISO: la búsqueda web del gateway está desactivada; OpenCode no recibe la herramienta.",
                "WARNING: gateway web search is disabled; OpenCode will not get the tool.",
            ),
            file=sys.stderr,
        )
    selected = select_model(models, args.model)
    path = write_config(
        args.workspace.resolve(),
        args.base_url,
        models,
        selected,
        args.active,
        args.version,
        web_search,
    )
    print(f"{selected['id']}\t{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
