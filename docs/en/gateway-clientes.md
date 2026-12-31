# Model gateway and clients

MyDGX publishes the active profile at `http://127.0.0.1:4000`. The gateway maintains
MyDGX's catalog, aliases, capabilities and security. LiteLLM runs
only as an internal adapter on `127.0.0.1:4001` to translate
Anthropic Messages and OpenAI Responses; it is not exposed directly.
Managed ComfyUI engines appear in the catalog even when no
conversational profile is loaded. The routing and security rules are recorded in
[Gateway design decisions](decisiones-gateway.md).

## Endpoints

- OpenAI Chat Completions: `POST /v1/chat/completions`
- OpenAI Responses: `POST /v1/responses`
- OpenAI Responses compaction: `POST /v1/responses/compact`
- OpenAI Responses input token count: `POST /v1/responses/input_tokens`
- Anthropic Messages: `POST /v1/messages`
- Anthropic token count: `POST /v1/messages/count_tokens`
- Catalog: `GET /v1/models`, with `context_length` and `capabilities`
  (`tools`, `reasoning`, `vision`) per alias. `tools` is `false` for
  llama.cpp models without a Jinja template. Each model also carries a description
  and a model card; see [Model details](api.md#model-details).
- Completions, embeddings, image generation and editing, audio, video and reranking: routes described in
  the README, depending on the model's task.
- Managed ComfyUI: `POST /v1/images/generations`, `POST /v1/videos`,
  `GET /v1/videos/{id}` and `GET /v1/videos/{id}/content`.

The Anthropic and Responses endpoints go through LiteLLM. Input token counting
uses the tokenizer selected by LiteLLM and does not run inference; stored
`conversation` IDs are not supported. Compaction uses the provider's native
endpoint when available; otherwise MyDGX generates a reusable plaintext summary
message marked as `plaintext-summary-v1`. Chat Completions and the multimedia
capabilities keep the native proxy. The requested model must always be a
healthy alias of the active profile.

Models that can think stream their reasoning in every format: `reasoning_content`
in Chat Completions, `reasoning` items in Responses and `thinking` blocks in
Anthropic Messages. Clients ask for it with their usual parameter
(`reasoning_effort`, `reasoning.effort` or `thinking`); see
[Reasoning](api.md#reasoning). In Open WebUI, set **Reasoning Effort** in the
model's advanced parameters (for example `high`) and the thinking appears in a
collapsible block while the model works. A per-request `thinking: disabled`
wins over a `reasoning_effort` set in the same request.

Prompt cache: on Chat Completions, a session identifier in `prompt_cache_key`
or in the `X-Session-Id` header sends each conversation back to the llama.cpp
slot that already holds its prompt. This only applies to models with more than
one parallel slot. When that slot is busy, the gateway does not pin the request
and llama.cpp picks a free slot, so no request waits for its old slot. Claude
Code (`/v1/messages`) gets this without any setup through its
`X-Claude-Code-Session-Id` header; its side requests, such as titles, are not
pinned, so they do not evict the conversation's cache.

## Open WebUI

The managed installation configures:

```env
ENABLE_OPENAI_API=True
OPENAI_API_BASE_URL=http://127.0.0.1:4000/v1
ENABLE_WEB_SEARCH=True
WEB_SEARCH_ENGINE=searxng
SEARXNG_QUERY_URL=http://127.0.0.1:8888/search
ENABLE_IMAGE_GENERATION=True
IMAGE_GENERATION_ENGINE=comfyui
COMFYUI_BASE_URL=http://127.0.0.1:8188
```

Open WebUI connects from localhost and does not need a copy of the gateway key.
The deployment installs SearXNG bound exclusively to `127.0.0.1:8888` and
enables five results per search. It uses an isolated container when Docker
is working; on rentals that do not allow the daemon, it installs the same service
in an isolated Python environment. No Brave, Tavily or other provider keys
are required.

For an agent to search, all three Open WebUI levels must be enabled:
global search in **Admin → Web Search**, search for the model, and the chat's
search button. Models with reliable native tool calling are better at deciding
when to search; with small models you may need to enable search
manually. A configuration previously saved in Admin takes precedence over the
environment variables.

With SearXNG installed, every new chat starts with web search on
(`DEFAULT_MODEL_METADATA` with `defaultFeatureIds: ["web_search"]`). Open WebUI
also asks for confirmation before each tool call (`ENABLE_TOOL_PERMISSIONS` and
the `ask` mode in `DEFAULT_INTERFACE_SETTINGS`). On an existing installation, the
deployment writes these values into the Open WebUI database once and marks
`MYDGX_CHAT_DEFAULTS` in `open-webui.env`. After that, whatever you change in
Admin, on a model or in the chat's permission selector is kept. A user who had
already chosen a permission mode keeps it.

The installation also connects Open WebUI's image generation to the gateway as
`comfyui-image`, so the chat's image button uses the model chosen in
**Profiles → Image profile** (Z-Image-Turbo by default). On an existing
installation, the deployment disables the old direct ComfyUI connection once,
without deleting it, and marks `MYDGX_IMAGE_DEFAULTS`; image connections you
added yourself are kept.
The installer also enables Open WebUI's native video button and connects it to
`comfyui-video` through the local gateway. **LTX-2.5 Distilled** is selected by
default; the model chosen in **Profiles → Video profile** remains authoritative. Video
jobs can take several minutes, so Open WebUI waits for up to 30 minutes. Existing
video connections created by an administrator are preserved, and all standard local
users receive permission to use this local connection. No external API key is needed.

Both models also appear in the chat's model selector, named after the model chosen in
the image and video profiles. If you pick the image model and write, the reply is the image. If you pick
the video model, the reply says it is generating and, when done, plays the video in
the message; meanwhile the gateway keeps the connection open. The video only stays in
the conversation; MyDGX deletes the ComfyUI output and history right after embedding it.
Open WebUI may keep a copy under its `uploads/` while the chat exists; deleting the chat
drops the conversation, and MyDGX sweeps orphaned uploads after a one-hour grace period.

With **LTX-2.5 Distilled** or **MiniMax H3** (and user models based on them) you can
also attach an image to the message and ask for it to be animated: the image is the
first frame and the text describes the motion. With no text, a subtle motion with a
slow camera push-in is applied. A portrait image gives a portrait video. The last
image of the last message is used; it reaches ComfyUI as a temporary file that is
deleted afterwards. Other video models reply that they don't animate images.

The **MyDGX Laboratorio IA** OpenAPI connection remains available as an optional
agent tool for starting a job, checking its progress and retrieving its result. It
uses its own deployment-generated credential and never reuses or exposes the general
MyDGX key.

With Whisper installed, chat dictation goes through the gateway as `mydgx-stt`;
with the TTS component installed, read-aloud uses `mydgx-tts`. Open WebUI's call
mode combines both. The gateway publishes these fixed aliases for the resident
Whisper (`:9000`) and TTS (`:9010`) services and only uses what the service
already holds in memory: `mydgx-tts` appears while a TTS model is loaded, and
`mydgx-stt` uses the loaded Whisper model or, when none is loaded, the service's
default model. No request evicts a model from memory. Because it goes through the
gateway, audio also shows up in the metrics and the access log. The speech language comes from `AUDIO_TTS_OPENAI_PARAMS`
(`{"language":"en"}` or `"es"` following MyDGX's language) and can be changed in
**Admin → Audio**. On an existing installation, the deployment turns each engine
on once, only if it was still on Open WebUI's default, and marks
`MYDGX_STT_DEFAULTS` and `MYDGX_TTS_DEFAULTS`. If you uninstall the component,
Open WebUI goes back to its default engine.

If you change the port from Settings, MyDGX updates `open-webui.env`; restart
MyDGX and Open WebUI to apply the change.

## Claude Code

Claude Code uses Anthropic Messages, not Chat Completions. MyDGX can install it,
discover the loaded aliases and configure it in `~/claude-code`:

```bash
./start.sh install-claude-code
cd ~/claude-code
/ruta/a/MyDGX-Dashboard/start.sh claude
/ruta/a/MyDGX-Dashboard/start.sh claude --active
```

Equivalent manual configuration:

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:4000
export ANTHROPIC_AUTH_TOKEN=YOUR_GATEWAY_API_KEY
export ANTHROPIC_DEFAULT_OPUS_MODEL=YOUR_PROFILE_MODEL_ALIAS
export ANTHROPIC_DEFAULT_SONNET_MODEL=YOUR_PROFILE_MODEL_ALIAS
export ANTHROPIC_DEFAULT_HAIKU_MODEL=YOUR_PROFILE_MODEL_ALIAS
claude
```

Use a model with reliable tool calling. The key can be any non-empty value
when access is localhost only; over the network it must match
`GATEWAY_API_KEY`.

Reasoning: Claude Code sends `thinking: {"type": "adaptive"}` with
`output_config.effort`; the gateway turns it into an explicit budget, so the
local model really thinks. The generated settings follow the profile default
(`alwaysThinkingEnabled`); Tab toggles thinking and `/effort` (or
`CLAUDE_CODE_EFFORT_LEVEL`) sets its level. Models that cannot reason get
`CLAUDE_CODE_DISABLE_THINKING=1`. If a loaded tool-capable model has at most 60%
of the main model's active parameters, the haiku tier (titles, summaries,
checks) uses it; `MYDGX_SMALL_MODEL` pins a specific one.

With the gateway's web search enabled, Claude Code receives the `searxng` MCP
in plan and active modes. The tool calls `POST /v1/search`, and the native `WebSearch`
and `WebFetch` remain denied. The key is referenced as
`${MYDGX_GATEWAY_API_KEY}` and is not copied into `mydgx-mcp.json`.

## OpenCode

MyDGX can install it, discover the loaded aliases and generate its configuration
in `~/opencode`:

```bash
./start.sh install-opencode
cd ~/opencode
/ruta/a/MyDGX-Dashboard/start.sh opencode
/ruta/a/MyDGX-Dashboard/start.sh opencode --active
```

You can also manually configure the OpenAI-compatible runtime for Chat
Completions:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "providers": {
    "mydgx": {
      "name": "MyDGX",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": {
        "baseURL": "http://127.0.0.1:4000/v1"
      },
      "models": {
        "YOUR_PROFILE_MODEL_ALIAS": {}
      }
    }
  }
}
```

Do not use the `openai` provider against a backend that only supports Chat
Completions; that provider may select Responses. MyDGX also exposes
Responses through LiteLLM when the client requires it.

Reasoning (OpenCode 1.x): models that can think get the `none`, `low`,
`medium` and `high` variants, which send `reasoning_effort`. Pick one with the
variant shortcut or `opencode run --variant high`; without a variant the
profile default applies. `small_model` (titles and summaries) uses a smaller
loaded model if there is one, or else the `<alias>-fast` entry: the same model
with `reasoning_effort: none`. `MYDGX_SMALL_MODEL` pins a specific one.

Tools: when the request declares `tools`, the gateway delivers each call
complete right before the final chunk, with its JSON arguments repaired if the
model malformed them (trailing commas, unclosed braces, code fences). It also
turns `<tool_call>{"name": …, "arguments": …}</tool_call>` blocks left in the
text into real calls, but only for tools declared in the request.

With the gateway's web search enabled (the default, in
Settings → Gateway), OpenCode receives the `searxng` MCP in plan and
active modes. The tool calls `POST /v1/search` on the same gateway, which
queries SearXNG at `127.0.0.1:8888`. `webfetch` and the native `websearch`
remain disabled. The key is still referenced as
`{env:MYDGX_GATEWAY_API_KEY}` and is not copied into the JSON.

With **RustXNG · Web reader** installed from **System → Components**, the
MyDGX MCP (OpenCode and Claude Code) exposes `web_read` for `web_search`
results that include a `read_id`. SearXNG searches and the reader returns
bounded Markdown without receiving the gateway key. Both processes start and
stop with the **SearXNG switch in Engines**. The RustXNG service only listens
on loopback, and installing it does not change Open WebUI.

If the gateway is not on localhost, export `MYDGX_GATEWAY_URL` and
`MYDGX_GATEWAY_API_KEY` before the command. The key is referenced from the
environment and is not copied into `opencode.json`.

## Codex CLI

Codex uses Responses exclusively:

```toml
model_provider = "mydgx"
model = "YOUR_PROFILE_MODEL_ALIAS"

[model_providers.mydgx]
name = "MyDGX"
base_url = "http://127.0.0.1:4000/v1"
env_key = "MYDGX_GATEWAY_KEY"
wire_api = "responses"
```

Define `MYDGX_GATEWAY_KEY` outside the file. Codex requires a model with solid tool
calling; a working text response does not validate the tools.

## Cline and Continue

Select the OpenAI-compatible provider, base
`http://127.0.0.1:4000/v1`, the profile alias and Chat Completions. Enable
tools only if the model and its template support them.

## Access from macOS

MyDGXTray creates three SSH forwards:

- dashboard: `127.0.0.1:18088` → DGX `127.0.0.1:8088`;
- Open WebUI: `127.0.0.1:13000` → DGX `127.0.0.1:3000`;
- gateway: `127.0.0.1:14000` → DGX `127.0.0.1:4000`.

In Mac applications use `http://127.0.0.1:14000/v1` for OpenAI and
`http://127.0.0.1:14000` for Claude Code. The ports are configurable in the
Tray's Settings.

## Network and CORS

Keep `GATEWAY_HOST=127.0.0.1` and use an SSH tunnel. If it must listen on the network:

1. configure `GATEWAY_API_KEY`;
2. use TLS through a reverse proxy;
3. restrict the firewall and clients;
4. add only explicit web origins to `GATEWAY_CORS_ORIGINS`.

Do not use `*` for CORS with credentials. Keys are not stored in profiles,
SQLite, code or shared configuration files.

## Diagnostics

```bash
curl http://127.0.0.1:4000/health
curl http://127.0.0.1:4000/v1/models
```

If Anthropic or Responses returns `adapter_unavailable`, check
`logs/litellm.log`, the LiteLLM installation, and that there is an active profile with
a healthy chat/vision model. RAG AI deployments and Voice Agent require their own specific
adapter; managed ComfyUI is already translated to compatible image and video.
