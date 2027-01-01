# Configuration

MyDGX is configured with environment variables read from the `.env` file at the root
of the project. Copy `.env.example` to `.env` and edit only the local file. On the
DGX, the deployment creates `.env` and never overwrites it or copies it from the Mac.

Secrets (`*_API_KEY`, `*_TOKEN`) are only read on the server. They are never
returned to the browser, never written to logs or SQLite, and must not
appear in the code or in Git. The examples use placeholders such as
`YOUR_API_KEY`.

A test (`test_every_setting_is_documented`) fails if a variable is added without
being documented here.

### Changing parameters from Settings

The **Server · .env** card in Settings rewrites only these keys in `.env`
and applies them immediately, except those marked as requiring a restart:
`ENABLE_SYSTEM_UPDATES`, `ENABLE_FIRMWARE_UPDATES`, `ENABLE_SERVICE_CONTROL`, `HF_TOKEN`, `HF_DOWNLOAD_WORKERS`, `MODEL_IMPORT_MAX_GB`, `BENCHMARK_ENABLED`,
`BENCHMARK_AUTO_NEW_MODELS`, `BENCHMARK_REPETITIONS`, `BENCHMARK_QUIET_SECONDS`,
`ASSISTANT_ENABLED`, `ASSISTANT_MODEL`, `ENABLE_PROFILE_AUTOSTART` (restart),
`DEFAULT_PROFILE_ID` (restart), `PROFILE_START_TIMEOUT_SECONDS`,
`MYDGX_SESSION_TTL_MINUTES`, `MYDGX_SESSION_MAX_HOURS`, `METRICS_RETENTION_HOURS`, `SYSTEM_METRICS_RETENTION_HOURS`
and `LOG_RETENTION_DAYS`.

The Hugging Face token is checked with Hugging Face before it is saved and
is never shown again. The file keeps `600` permissions and its comments are
preserved. Authentication, network and privileged-operation keys
(`HOST`, `PORT`, `MYDGX_*_KEY`, `MYDGX_DASHBOARD_PASSWORD`,
`GATEWAY_API_KEY`…) can only be changed by hand in `.env`.

`ENABLE_SYSTEM_UPDATES`, `ENABLE_FIRMWARE_UPDATES` and `ENABLE_SERVICE_CONTROL`
appear in the **System maintenance** group. Turning them off is immediate;
turning them on requires typing `ACTIVAR ACTUALIZACIONES`, `ACTIVAR FIRMWARE`
or `ACTIVAR SERVICIOS`, is audited, and posts a notification.

### GB10 clock cap

On a detected GB10, Settings shows a **GB10 clock cap** switch. After a
confirmation it puts a ceiling on the GPU and limits the performance cores
(Cortex-X925) to 3000 MHz immediately, and a boot service applies the same
limits again on the next boot. The efficiency cores (Cortex-A725, 2808 MHz at
most) are left alone: below that frequency the scheduler moves busy threads onto
them and speed drops. Turning it off, also after a confirmation, restores
factory clocks and removes that service. It does not reboot and does not change
the kernel. The program is copied when the systemd services are installed;
until that install has been run, the switch does nothing.

The GPU ceiling has two options:

- **Balanced, 2200 MHz.** The default, and the previous behavior.
- **Efficient, 1800 MHz.** Token generation is bound by memory bandwidth, not
  clock. In the measurements on the
  [NVIDIA forum](https://forums.developer.nvidia.com/t/lets-optimize-dgx-spark/387929),
  going from 2200 to about 1800 MHz uses roughly 8% less energy per token and
  generates 2% slower. Prefill does scale with clock, so long prompts notice it.

Changing the option while the limit is on asks for confirmation and applies it
again right away.

Below it, **Full CPU speed only while the GPU works** switches the cpufreq
governor with GPU activity. As soon as the GPU goes above 5% use or 22 W, every
CPU moves to `performance` and does not slow down between tokens. After 30 s
idle it returns to `schedutil` (or `ondemand` when the kernel lacks it), which
keeps the SoC several degrees cooler. If the SoC hot spot reaches 88 °C it stays
on `schedutil`. Frequency ceilings are left alone, so it combines with the cap
above. Turning it off restores the previous governor, and if MyDGX stops it
leaves the CPU on `schedutil`. The `mydgx-cpu-governor` program is copied when
the systemd services are installed (deploy with `--repair`); until then the
switch does nothing.

### Display memory reserved by the firmware

The firmware sets aside part of unified memory for the display: 2 GB by default.
Since firmware OTA2610 it is configurable, and **Auto** reserves only 512 MiB
when no monitor is connected at boot. Health reads the UEFI variable
`NvidiaDispFrmStatus`, which the firmware republishes on every boot, and shows
the reserved size under Memory. If it is larger than 512 MiB, an informational
finding says how many MiB you would recover and how: choose Auto in UEFI under
Advanced > Advanced Menu > Display Reserved Memory, or boot without a monitor if
Auto is already selected. If the variable does not exist, the firmware is
probably older than OTA2610. MyDGX only reads the variable; it never writes
firmware settings.

### SoC hot spot and CPU affinity

`nvidia-smi` only reports the GPU temperature. On some DGX Spark units the SoC
`acpitz` zones reach 95-97 °C and the machine powers off without logs while the
GPU reads 60-70 °C. MyDGX reads the maximum of `/sys/class/thermal` on every
sample and shows it as **SoC hot spot** on the dashboard, in Telemetry and in
Health. Health warns from 88 °C and turns critical from 93 °C. When the
firmware gives each zone its ACPI name (`TSOC`, `TGPU`, `TS0P`…), the dashboard
uses it, and hovering shows every zone.

Each sample also reads the GPU clock event reasons (`nvidia-smi`
`clocks_event_reasons`). The dashboard shows them while any is active, and
Health warns when two samples in the last 2 minutes show a hardware brake:
thermal (0x40), power (0x80) or generic (0x8). It is the last step before the
protective cutoff. Benchmarks store the clock, the SoC peak and the share of
the run that was throttled, so two results can be compared knowing whether one
measured the cooling rather than the model.

If it climbs, improve ventilation and apply the GB10 clock cap first: it brings
the Cortex-X925 cores down to 3000 MHz and is usually enough. If it is not,
the profile editor offers the experimental **Engine CPU affinity** option, which
pins llama.cpp and Privacy Filter to the Cortex-A725 cores. MyDGX detects those
cores on each machine, from each CPU's `midr_el1` or, when that is missing, from
its maximum frequency. It does not affect vLLM, Ollama or external endpoints,
because MyDGX does not launch those processes. It applies when each model
starts.

The cost is real: the whole engine runs on slower cores. On the NVIDIA forum,
vLLM was 43% slower with the whole process pinned; pinning only its
`EngineCore` thread had no cost, but MyDGX does not pin individual threads.
Measure with a benchmark before and after. It is a stopgap: if a unit heats up
much faster than an identical one under the same load, the likely cause is the
thermal paste or heatsink contact, and it is worth asking for a check or an RMA.

## Server and access

| Variable | Default | Description |
|---|---|---|
| `APP_NAME` | `MyDGX` | Displayed name. |
| `HOST` | `127.0.0.1` | Dashboard address. With a network address, configure a password or API key. |
| `PORT` | `8088` | Dashboard port. |
| `MYDGX_API_KEY` | empty | **Secret.** Key for `/api/*`, header `X-MyDGX-Key`. |
| `MYDGX_DASHBOARD_PASSWORD` | empty | **Secret.** If set, enables web login and an `HttpOnly` session cookie. |
| `MYDGX_SESSION_TTL_MINUTES` | `60` | Inactivity timeout of the web session. The dashboard renews it while you click, type, scroll or move the mouse; background polling doesn't count. Clamped between 1 minute and 24 hours. |
| `MYDGX_SESSION_MAX_HOURS` | `12` | Maximum session length since login, even if you keep working. Clamped between 1 hour and 7 days, and never shorter than the inactivity timeout. |
| `DUCKDNS_DOMAIN` | empty | DuckDNS subdomain or full name ending in `.duckdns.org`. Accepts several, separated by commas. |
| `DUCKDNS_TOKEN` | empty | **Secret.** DuckDNS token; used only on the DGX. |
| `TRUSTED_HOSTS` | empty | Extra names accepted in the `Host` header (for example `spark.lan`), separated by commas. Loopback and the listening address are already accepted. |
| `DATABASE_PATH` | `./data/mydgx.db` | SQLite database. |
| `DEVICE_VARIANT_OVERRIDE` | empty | Forces the machine identity: `nvidia`, `asus`, `hp`, `lenovo`, `dell` or `generic`. |

To install the hourly DuckDNS updater, set both values
directly in the DGX's `.env` and run from a terminal:

```bash
./start.sh deploy --duckdns --repair --interactive
```

The token is not copied from the Mac and does not appear in the logs. The timer
runs at boot and then roughly every hour.

### Publishing an app on the internet

With DuckDNS set up, an app listening on `127.0.0.1` can be published at
`https://<your-domain>.duckdns.org:65443`. For example, an app on port 8000:

```bash
./start.sh deploy --duckdns --public-app myapp:8000 --confirm-app-auth --repair --interactive
```

`scripts/install-public-proxy.sh` installs Caddy as the `mydgx-public-proxy`
service. Let's Encrypt validates the certificate over DNS through DuckDNS, and
Caddy renews it on its own, without opening ports 80 or 443. On the router,
forward only TCP 65443 to the DGX. The app keeps listening on `127.0.0.1` only.

Security measures:

- The first publication requires `--confirm-app-auth`: the app must have its own
  sign-in, because the proxy adds none.
- `--block-path` (in the script) answers 404 on internal paths such as
  `/health`. `--max-body` caps the request size (512MB by default).
- Caddy runs as the unprivileged `mydgx-caddy` user, under systemd sandboxing.
- The DuckDNS token is copied to `/etc/mydgx/public-proxy/duckdns.env`, readable
  only by root, and never appears in the Caddyfile. If you change the token, run
  the deploy again with `--repair`.
- Responses carry HSTS, `nosniff` and a ban on being embedded in frames, unless
  the app already sends its own headers. A plain HTTP request to the published
  port is redirected to HTTPS. Access logs go to journald, without cookies or
  `Authorization` headers.

#### With your own domain

`--public-domain` (or `--domain` in the script) accepts another DuckDNS name or
your own domain. For your own domain, create at your DNS provider:

| Record | Type | Value |
|---|---|---|
| `app.mydomain.com` | `A` or `CNAME` | Your public IP or `yourname.duckdns.org` |
| `_acme-challenge.app.mydomain.com` | `CNAME` | `yourname.duckdns.org` |

```bash
./start.sh deploy --public-app myapp:8000 --public-domain app.mydomain.com --confirm-app-auth --repair --interactive
```

Let's Encrypt follows the `_acme-challenge` CNAME to DuckDNS, so Caddy issues and
renews the certificate on its own without opening more ports. The installer
checks that CNAME before applying anything. If the `A` record points straight at
your IP you don't need `--duckdns`, although the token is still needed for
validation.

If your provider already gives you the certificate, pass it instead of
delegating. Renewal is then up to you: run the command again with the new
certificate.

```bash
sudo ./scripts/install-public-proxy.sh add myapp --domain app.mydomain.com --cert fullchain.pem --key privkey.pem
```

Running `add` again without options keeps the domain, ports, certificate and
blocked paths. Every deploy with `--repair` runs `refresh`, which regenerates
every published site with its settings.

#### Several apps

Each app is published on its own port:

```bash
sudo ./scripts/install-public-proxy.sh add NAME --upstream-port 8123 --port 65444 --block-path /health --confirm-app-auth
./scripts/install-public-proxy.sh status
sudo ./scripts/install-public-proxy.sh remove NAME
```

`./start.sh deploy --no-public-app NAME --repair --interactive` removes an app.
If it was the last one published, the proxy stops too.

## Telemetry and logs

| Variable | Default | Description |
|---|---|---|
| `METRICS_INTERVAL_SECONDS` | `5` | Sampling interval. |
| `METRICS_RETENTION_HOURS` | `168` | Hours of per-model metrics history. |
| `SYSTEM_METRICS_RETENTION_HOURS` | `720` | Hours of system telemetry history, for the charts of up to 1 month and the Excel export. If `METRICS_RETENTION_HOURS` is longer, that one applies. |
| `LOG_RETENTION_DAYS` | `30` | Days of technical logs. |

## Local services

| Variable | Default | Description |
|---|---|---|
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama. |
| `OPENWEBUI_URL` | `http://127.0.0.1:3000` | Open WebUI (internal use). |
| `OPENWEBUI_PUBLIC_URL` | empty | Open WebUI URL opened by the browser, for example through the tunnel. |
| `OPENWEBUI_TOOL_API_KEY` | empty | **Secret.** Key Open WebUI uses to call `/api/openwebui/tools/*`. Generated by the deployment. |
| `MYDGX_PROMPTS_CHAT_REMOTE` | `false` | If `true`, Open WebUI can search public prompts on prompts.chat. By default the library stays local. |
| `DGX_DASHBOARD_URL` | `http://127.0.0.1:11000` | Official NVIDIA dashboard. |
| `VLLM_URL` | `http://127.0.0.1:8000` | External vLLM. |
| `SGLANG_URL` | `http://127.0.0.1:30000` | External SGLang. |
| `TRTLLM_URL` | `http://127.0.0.1:8001` | External TensorRT-LLM. |
| `LMSTUDIO_URL` | `http://127.0.0.1:1234` | LM Studio (OpenAI-compatible server). |
| `COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI. |
| `COMFYUI_PUBLIC_URL` | empty | ComfyUI URL for the browser. |
| `COMFYUI_MEMORY_ADMISSION` | `1` | Before generating, checks that the workflow weights fit in memory; if not, the job is not started and the reply names what is using the memory. `0` turns it off. |
| `COMFYUI_SAVE_METADATA` | `0` | `1` makes ComfyUI keep the prompt and workflow in its files. With the systemd service, set it in `~/.local/share/mydgx/comfyui/comfyui.env`. |
| `WHISPER_URL` | `http://127.0.0.1:9000` | Transcription service. |
| `TTS_URL` | `http://127.0.0.1:9010` | Speech synthesis service. |
| `RIVA_URL` | `http://127.0.0.1:8002` | NVIDIA Riva. |
| `MULTIMODAL_MAX_UPLOAD_MB` | `64` | Maximum file size in the AI Lab. |

## Hugging Face

| Variable | Default | Description |
|---|---|---|
| `HF_HOME` | `~/.cache/huggingface` | Model cache. |
| `HF_TOKEN` | empty | **Secret.** For private or gated repositories and a higher quota. |
| `HF_DOWNLOAD_WORKERS` | `4` | Parallel file downloads. |
| `MODEL_IMPORT_MAX_GB` | `512` | Maximum size of a ZIP in **Models → Import ZIP**. In addition, the ZIP and its extraction must fit on disk with a 2 GiB margin. |

## llama.cpp

| Variable | Default | Description |
|---|---|---|
| `LLAMA_CPP_SERVER_PATH` | `llama-server` | Main executable. |
| `LLAMA_CPP_B10679_PATH` | empty | Older b10679 build, used by the models that require it. When upgrading to v1.0.0 it is kept at `/usr/local/lib/mydgx/llama-b10679/llama-server`. |
| `LLAMA_CPP_B11429_PATH` | empty | Pinned b11429 build (Cyber Harness), used by the models that require it. |

## Profiles and apps

| Variable | Default | Description |
|---|---|---|
| `ENABLE_PROFILE_AUTOSTART` | `true` | Reloads the default profile when MyDGX starts. |
| `DEFAULT_PROFILE_ID` | empty | Initial default profile (normally chosen with *Default only*). |
| `PROFILE_BIND_HOST` | `127.0.0.1` | Address the profile runtimes listen on. |
| `PROFILE_START_TIMEOUT_SECONDS` | `180` | Maximum wait for a model to respond on startup. |
| `PROFILE_RESTORE_RETRY_SECONDS` | `300` | Retry interval for restoring the default profile after a failure. |
| `PROFILE_APPS_ROOT` | user's home | Directory whose subdirectories with a `start.sh` can be profile apps. |
| `PROFILE_APPS` | empty | Optional allowlist of apps (`rag-ai,otra`). Empty: all valid ones. |
| `MYDGX_RECIPES_URL` | `recipes/recipes.json` on `yadox666/mydgx-benchmarks` | *Find recipes* catalog. Only `https://raw.githubusercontent.com/…` is accepted; if it fails and `config/recipes.json` exists, that copy is used. |

## Gateway

| Variable | Default | Description |
|---|---|---|
| `GATEWAY_ENABLED` | `true` | Starts the gateway with MyDGX. |
| `GATEWAY_PROMPTER_ENABLED` | `true` | Default for automatic prompt enhancement. `--enhance`, `--prompter`, and `--mejora` still work when it is off. |
| `GATEWAY_HOST` | `127.0.0.1` | Gateway address. Recommended: localhost only plus SSH tunnel. |
| `GATEWAY_PORT` | `4000` | Gateway port. |
| `GATEWAY_API_KEY` | empty | **Secret.** Required if the gateway listens on the network. |
| `GATEWAY_REQUEST_TIMEOUT_SECONDS` | `600` | Inference timeout. |
| `GATEWAY_MAX_REQUEST_MB` | `32` | Maximum request size. |
| `GATEWAY_LITELLM_PORT` | `4001` | Internal port of the LiteLLM adapter (Responses and Anthropic). |
| `GATEWAY_CORS_ORIGINS` | empty | Allowed browser origins, separated by commas. |

The gateway's web search has no environment variable. It is enabled by
default and is changed in **Settings → Gateway**. OpenCode picks it up on its
next start.

**Enhance prompt** is also enabled or disabled under **Settings → Gateway**,
where one of the loaded chat models can be selected. Automatic mode prioritizes
uncensored text models and falls back to automatic selection if the chosen model
is no longer available. If the first writer declines, the gateway tries the next
already loaded local writer in priority order. It does not start a new model,
change the image or video model, or retry after an explicit provider block.
With automatic enhancement, the Open WebUI filter may pass through the original
prompt if enhancement fails; `--prompter` shows the error and does not render.

If you attach photos (up to four PNG, JPEG or WebP files of at most 8 MB), the
prompter shows them to the writer only when that profile is loaded as
**vision**, with its projector (mmproj). A chat model without vision knows that
a reference exists but cannot see it. Photos are never fetched from URLs and do
not leave the Spark.

For Qwen-Image (Omni and Turbo) you can load the official Qwen-Image 2.1 prompt
enhancer as a llama.cpp profile from
[`mozophe/Qwen-Image-2.1-PE-MTP-GGUF`](https://huggingface.co/mozophe/Qwen-Image-2.1-PE-MTP-GGUF):

- Text to image: `qwen3.5_9b_qwen_image_2.1_pe_t2i_heretic.mtp.Q4_K_M.gguf`
  (about 6 GB). The file without `_heretic` is the original and refuses more.
- Edits: `qwen3.5_9b_qwen_image_2.1_pe_i2i_heretic.mtp.Q4_K_M.gguf`, as a vision
  profile with `qwen3.5_9b_qwen_image_2.1_pe_i2i.mmproj.bf16.gguf`. Until it is
  loaded, the text-to-image profile also writes Omni edits, describing the
  edited picture as a whole.
- Use at least 16384 tokens of context. It reasons for 800 to 5400 tokens
  before it answers, so it is slower than a regular writer.

When it is loaded, MyDGX prefers it over every other writer, but only for
Qwen-Image. It sends the official system prompt (downloaded from Hugging Face on
first use), turns reasoning on and applies the official sampling. It is never
used for video, other image models or translation. License: Qwen Research
License, non-commercial use only.

In a MyDGX image or video chat, `--raw <prompt>` skips enhancement.
`--enhance <prompt>`, `--prompter <prompt>`, and `--mejora <prompt>` force it
for one turn, even if the Open WebUI function is disabled or automatic
enhancement is off in the gateway. **Suggested** has editable examples
for the selected model, with tips on when to attach references before sending.
See the [character reference and continuity guide](continuidad-visual-openwebui.md)
for model recommendations and example prompts.

Host, port, timeout and size can also be changed from *Settings*. What is
saved in the interface takes precedence over `.env`.

Gateway error messages (`error.message`) are in English unless the
client asks for Spanish with `X-MyDGX-Language: es` or `Accept-Language: es`. Model
output is not automatically translated.

### Translate a message in Open WebUI

With any MyDGX gateway model selected, start a message with `--translate` or
`--traduce`. Both commands detect the source language and translate to the other:

- `--translate She says hello` → `Ella dice hola` (Spanish).
- `--translate Ella dice hola` → `She says hello` (English).

`/traduce` and `/translate` are aliases. Paste the text after the command;
earlier messages and attachments are not translated. The command uses the
prompter model set in **Settings → Gateway**, or its usual automatic fallback.
It works even when **Enhance prompt** is off. The translation appears in the
same chat without a generation request to the selected model or a model switch.

### Continue a scene in Open WebUI

1. Select **MiniMax H3 · Continue Scene** (`comfyui-video:minimax-h3-continue`)
   in a chat. It appears once Ref2VA is in use and its optional encoder is
   installed. Installing the encoder does not change the default video model.
2. Describe the opening shot. Attach up to three character photos if you have
   them. They guide identity and wardrobe rather than setting the first frame.
3. In the same conversation, describe only what happens next. The model reuses
   the latest reference photos and the ending of the latest video in that chat
   branch. New photos replace the previous set.

To start from an existing video, choose the same model, attach one **MP4 or
WebM** with Open WebUI's upload button (up to 64 MB and about one second or
longer), and describe what should happen next. A new upload takes precedence
over the last generated clip. The reply contains only the new segment. Follow
up in the same chat without reattaching the video. This works even when
**Enhance prompt** is off.

Each reply plays a new segment of about five seconds. MyDGX uses the last 22
frames and their soundtrack, if present, as a guide without repeating the
overlap in the reply. Audio is generated per segment; speech, music, and voice
continuity are not guaranteed.
Start a new chat for a shot that should not inherit the previous clip. If Open
WebUI has compacted away the reference photos, attach them again. If it has
dropped the last clip, the next turn starts a new shot. Everything runs locally,
without a separate scene library or external media uploads.

On a new DGX, enable managed **ComfyUI** if needed, then open
**Profiles → Video profile → Optional models**. Download **MiniMax H3 ·
10Eros-Max Ref2VA**, click **Install · 27.1 GB** next to **Continue Scene**,
and click **Use** on Ref2VA if it is not already in use. Refresh the Open WebUI
model list after the download. The additional encoder is opt-in; Ref2VA and
other workflows keep their existing encoders.

For **Qwen-Image 2.1 Uncensored Omni**, use **Profiles → Image profile →
Optional models → Download**, then click **Use**. Its recipe already includes
the Turbo LoRA, encoder, and VAE; there is no separate continuity download.

## Language

The Spark has a language, `es` or `en`. It is the **default**, not a rule: each
user can still choose another in the dashboard, the trays or Open WebUI.

| Variable | Default | Description |
|---|---|---|
| `MYDGX_SPARK_LANGUAGE` | the install's | Spark language. The first install asks for it (`deploy.sh`, MyDGXTray and the GNOME extension; the same variable in `deploy.sh`'s environment sets it without asking) and afterwards it changes in **Settings → DGX language**. Later deploys do not change it. When unset, `MYDGX_LANGUAGE` from `/etc/mydgx/components.env` is used, otherwise English. It is separate from `MYDGX_LANGUAGE`, which only picks the language of script messages. |

What follows the Spark language:

| Component | Effect |
|---|---|
| Web dashboard | With *Automatic*, it shows in the Spark language. |
| MyDGXTray and the GNOME extension | With *Automatic*, they use the language of the last connected Spark. MyDGXTray applies it when it reopens; the extension, right away. |
| Open WebUI | Default interface language (`DEFAULT_LOCALE`, applied when Open WebUI restarts) and read-aloud language. |
| Docling OCR | `es`: EasyOCR in Spanish and English; `en`: English only. |
| Speech (TTS) | Read-aloud language when the request does not name another. |
| Dictation (Whisper) | Unchanged: it detects the language of each recording, so nobody is forced to dictate in the same one. |

If an administrator set another interface, read-aloud or OCR language in Open
WebUI, MyDGX keeps it.

| Where | How it is chosen |
|---|---|
| Web interface | Spark language (*Automatic*), or the browser's until it is known; pinned for that browser with the ES/EN button in the header or in *Settings*. |
| Dashboard API (`/api/`) | `X-MyDGX-Language` or `Accept-Language` header; Spanish by default. |
| Gateway (`/v1/`) | Same, but English by default. |
| `start.sh`, `deploy.sh`, `serverize` | `MYDGX_LANGUAGE=es` or `en`; if unset, `LC_ALL`, `LC_MESSAGES`, `LANG` or `LANGUAGE`; with `C`/`POSIX`, the macOS language; otherwise, English. `deploy.sh` passes it to the DGX. |

Internal logs (*Logs* and `logs/`) are always stored in Spanish.

## DGX Spark sizing

| Variable | Default | Description |
|---|---|---|
| `SPARK_CLUSTER_SIZE` | `1` | Number of linked Sparks (1 to 4), used to compute memory and bandwidth. |
| `SPARK_MEMORY_BANDWIDTH_GBPS` | `273` | Bandwidth per Spark, used to estimate tokens per second. |

## Privileged operations

| Variable | Default | Description |
|---|---|---|
| `ENABLE_SYSTEM_UPDATES` | `false` | Allows applying APT updates and the system repair. Editable from Settings with confirmation. |
| `ENABLE_FIRMWARE_UPDATES` | `false` | Allows installing firmware with fwupd. Editable from Settings with confirmation. |
| `ENABLE_SERVICE_CONTROL` | `false` | Allows starting, stopping and restarting services from the list. Editable from Settings with confirmation. |
| `SSH_GEOIP_ENABLED` | `true` | Looks up the country of public SSH client IPs on ipwho.is for the sidebar's active SSH card. LAN, Tailscale and loopback addresses are never sent. Set to `false` to keep every IP on the Spark. |
| `MANAGED_SERVICES` | `mydgx,mydgx-gateway,mydgx-searxng,mydgx-comfyui,mydgx-whisper,ollama,docker,open-webui` | Closed list of controllable services. |

## Assistant

| Variable | Default | Description |
|---|---|---|
| `ASSISTANT_ENABLED` | `true` | Enables MyDGX Copilot. |
| `ASSISTANT_MODEL` | `llama3.2:3b` | Preferred model (Ollama or alias of a loaded profile). |
| `ASSISTANT_FALLBACK_TO_AVAILABLE` | `true` | Uses another local model with tools if the preferred one is unavailable. |
| `ASSISTANT_MIN_FALLBACK_PARAMETERS_B` | `3.0` | Minimum size, in billions of parameters, of the fallback model. |
| `ASSISTANT_MAX_TOOL_ROUNDS` | `6` | Maximum tool rounds per response. |
| `ASSISTANT_ACTION_TTL_SECONDS` | `300` | Expiry of proposed actions that have not been confirmed. |

## Benchmarks

| Variable | Default | Description |
|---|---|---|
| `BENCHMARK_ENABLED` | `true` | Enables benchmarks. |
| `BENCHMARK_AUTO_NEW_MODELS` | `true` | Automatically measures new models when the machine is idle. |
| `BENCHMARK_REPETITIONS` | `3` | Repetitions per test. |
| `BENCHMARK_TELEMETRY_INTERVAL_SECONDS` | `1.0` | Telemetry sampling during measurement. |
| `BENCHMARK_QUIET_SECONDS` | `120` | Idle time required before measuring automatically. |
| `BENCHMARK_QUEUE_POLL_SECONDS` | `20` | How often the queue is checked. |
| `BENCHMARK_QUEUE_MAX_AGE_HOURS` | `24` | Maximum age of a queue entry. |
| `BENCHMARK_RELEASE_IDLE_OLLAMA` | `true` | Unloads idle Ollama models before measuring. |
| `BENCHMARK_REPORT_GITHUB_REPO` | empty | `owner/name` repository where **Publish to GitHub** uploads the benchmark report. Empty disables publishing. |
| `BENCHMARK_REPORT_GITHUB_BRANCH` | `main` | Branch the report is written to. |
| `BENCHMARK_REPORT_GITHUB_PATH` | `benchmarks` | Repository folder for the reports (`mydgx-benchmarks-YYYY-MM-DD.md`). |
| `BENCHMARK_REPORT_GITHUB_TOKEN` | empty | Fine-grained token with **Contents: read and write** on that repository only. It also authorizes publishing the catalog to GitHub Pages when `BENCHMARK_CATALOG_GITHUB_TOKEN` is empty. Change it in Settings; the value is never shown or logged. |
| `BENCHMARK_CATALOG_GITHUB_TOKEN` | empty | Token used to publish the catalog to the GitHub Pages repository. When empty, `BENCHMARK_REPORT_GITHUB_TOKEN` is used. Saved from Settings → GitHub token. |

## Deployment variables

These are read by `start.sh deploy` on the Mac, not by the backend:

| Variable | Description |
|---|---|
| `OPENWEBUI_VERSION` | Open WebUI version (pinned by default). |
| `SEARXNG_IMAGE` | SearXNG image, pinned by digest. |
| `COMFYUI_REF` | ComfyUI commit. Its PyTorch, torchvision, torchaudio and their CUDA 13.0 index are pinned in `config/components.env` (`MYDGX_PIN_COMFYUI_TORCH*`). |
| `MYDGX_INSTALL_OPENWEBUI`, `_SEARXNG`, `_DOCLING`, `_COMFYUI`, `_WHISPER`, `_TTS`, `_HASHCAT`, `_TENSORFOLD` | `0` skips that component (the setup wizard sets them from its checkboxes). Pinned versions live in `config/components.env`. |
| `MYDGX_KNOWN_HOSTS` | File of trusted SSH keys (default `~/.MyDGX/known_hosts`). |
| `MYDGX_SSH_HOST_FINGERPRINT` | Expected DGX fingerprint (`SHA256:...`) for non-interactive deployments. |
| `MYDGX_SSH_ACCEPT_NEW` | `1` accepts a new key without confirmation. Only for ephemeral machines. |
| `MYDGX_HASHCAT_SHA256` | Expected SHA-256 if the hashcat version is changed. |
| `MYDGX_TENSORFOLD_SHA256` | Expected SHA-256 if the TensorFold version or platform is changed. |
| `MYDGX_CLAUDE_INSTALLER_SHA256` | SHA-256 of the native Claude Code installer. |

See [Security](seguridad.md) for verification details.
