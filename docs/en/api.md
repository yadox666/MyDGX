# API reference

MyDGX exposes two HTTP APIs:

| Service | Default address | Purpose |
|---|---|---|
| **Dashboard** | `http://127.0.0.1:8088/api/...` | Manage the machine: telemetry, models, profiles, engines, benchmarks, system, logs and assistant. |
| **Gateway** | `http://127.0.0.1:4000/v1/...` | Consume the models of the loaded profiles over the OpenAI protocol (and Anthropic `/v1/messages`). |

This page lists **all** endpoints. A test (`test_every_route_is_documented`)
fails if a route is added without being documented here.

## Authentication and protections

**Dashboard.**

- If `MYDGX_API_KEY` is set, every request to `/api/*` (except
  `GET /api/health`) must carry the header `X-MyDGX-Key: YOUR_API_KEY`.
- With no key and listening only on loopback (`HOST=127.0.0.1`), the API accepts
  requests without the header. If `HOST` is not loopback and there is no key, it responds
  `503 Set MYDGX_DASHBOARD_PASSWORD or MYDGX_API_KEY for network access`.
- The Open WebUI tools (`/api/openwebui/tools/*`) use their own key,
  `OPENWEBUI_TOOL_API_KEY`, which is managed by the deployment.

**Gateway.** Loopback clients (for example through an SSH tunnel) do not
need a key. All others must send `Authorization: Bearer YOUR_GATEWAY_API_KEY`
or `x-api-key: YOUR_GATEWAY_API_KEY`. The gateway does not start on a network address
without `GATEWAY_API_KEY`.

**Both services reject browser requests coming from other websites:**

- `Host` must be loopback, the IP the service listens on (or the machine's own
  IPs if it listens on all of them) or a name in `TRUSTED_HOSTS`. This protects against DNS
  rebinding. Response: `403 Host not allowed`.
- On `POST`, `PUT`, `PATCH` and `DELETE`, an `Origin` other than the service's own
  (or the allowed CORS origins) and `Sec-Fetch-Site: cross-site` are rejected.
  `curl`, scripts and servers do not send `Origin`, so they are not affected.

**Confirmations.** Destructive or high-impact operations require an exact
confirmation text in the body or in `?confirm=`; it is stated for each endpoint.
That way an accidental click or request does not delete or stop anything.

**Jobs.** Long-running operations (downloads, verifications, profile
startup, benchmarks, updates) return `{"job_id": "..."}` and continue in the
background. Their progress is available at `GET /api/jobs/{job_id}`.

**Errors.** FastAPI format: `{"detail": "message in Spanish"}` with the appropriate
HTTP code (`400` validation, `403` disabled or forbidden, `404` does not exist,
`409` state conflict, `5xx` runtime failure).

```bash
# Example: overall status with a key (replace the placeholder; never paste it into versioned scripts)
curl -s -H "X-MyDGX-Key: $MYDGX_API_KEY" http://127.0.0.1:8088/api/overview
```

## Status and configuration

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Dashboard health (`status`, `name`, `version`). No authentication. |
| GET | `/api/auth/status` | Whether the dashboard requires a password (`required`), whether the current session is valid (`authenticated`), the seconds it has left and the session duration. No authentication; not cached. |
| POST | `/api/auth/login` | Receives `{"password": "…"}` and, if it matches, opens a session with an `httponly`, `samesite=strict` cookie. Returns `401` if the password is wrong and `429` with `Retry-After` after too many attempts. |
| POST | `/api/auth/refresh` | Renews a valid session cookie for another `MYDGX_SESSION_TTL_MINUTES`, never past `MYDGX_SESSION_MAX_HOURS` since login. The dashboard calls it only after user activity. Returns `401` if the session has expired. |
| POST | `/api/auth/logout` | Ends the session by deleting the cookie. |
| GET | `/api/config` | Public configuration: service URLs, whether an HF token or keys are configured (booleans only), enabled features. |
| GET | `/api/overview` | Current telemetry, machine identity, services, running benchmark suite, memory map, loaded profiles (`running_profiles`) and active web apps (`web_apps`: `name`, `alias`, `port`, `url`, `state`, `reachable`). |
| GET | `/api/metrics/history` | Host history. Parameters: `minutes`, or ISO `start` and `end`. Each sample includes `soc_temperature`, the maximum of `/sys/class/thermal` in °C, or `null` when there are no thermal zones, and `gpu_throttle_mask`, the NVML clock event reason mask (only 0x4, 0x8, 0x20, 0x40 and 0x80), or `null` when the driver does not report it. `/api/overview` adds `thermal_zones` (name and °C per zone) and `gpu_throttle_reasons`. |
| GET | `/api/metrics/history.xlsx` | The same history as a downloadable Excel file. Accepts `minutes`, or `start` and `end`, and `tz` (IANA zone for the date column, for example `Europe/Madrid`; the Spark's by default). Up to 24 h it includes every sample; longer periods have one row per minute with the average and maximum of GPU, temperatures and power. |
| GET | `/api/metrics/models` | Per-model telemetry. Parameters: `minutes`, `profile_id`. |
| GET | `/api/energy` | Estimated electricity use of the machine: current power at the wall, kWh and cost for today, the last 7 days and the month (measured, to date and projected), the monthly estimate and per-day totals. Computed as (GPU power + `rest_watts`) / `efficiency`. |
| GET | `/api/energy/history` | Consumption between two local Spark dates. Parameters: `start` and `end` (`YYYY-MM-DD`; the last 30 days by default, at most 3660 days) and `group` (`day` or `month`). Returns per period and in total `kwh`, `cost`, `covered_hours`, `coverage` (measured versus elapsed hours) and `average_watts`, plus `first_day`, the first day with data. Periods without telemetry are zero. `422` if the range is invalid. |
| GET | `/api/energy/history.csv` | The same history as a downloadable CSV (UTF-8 with BOM, comma-separated, dot decimals), with columns `period`, `kwh`, `cost`, `currency`, `price_per_kwh`, `covered_hours`, `coverage_pct` and `average_watts`, and a final `TOTAL` row. |
| PUT | `/api/energy/settings` | Saves the price (`price_per_kwh`, `currency`) and calibration (`rest_watts`, the rest of the machine; `efficiency`, the power supply's). Returns the recalculated report. |
| GET | `/api/settings/env` | `.env` parameters editable from Settings (current value, default value, limits and whether they require a restart), `hf_token_configured` and `github_token_configured`. No token is returned. |
| GET | `/api/settings/language` | Spark language (`es` or `en`), whether it comes from Settings or the install (`source`), the Open WebUI default language and the OCR languages. |
| PUT | `/api/settings/language` | Changes the Spark language. Body: `{"language": "es"}`. Saves it as `MYDGX_SPARK_LANGUAGE` in `.env` and applies it as the default to Open WebUI (interface, read-aloud and Docling OCR) without touching what an administrator set to another language; with `ENABLE_SERVICE_CONTROL` it restarts Open WebUI if it was running, otherwise it returns `openwebui_restart_required`. |
| PUT | `/api/settings/env` | Changes those parameters in `.env` and in memory. Body: `values` (key → value), `hf_token` (verified with Hugging Face before saving) or `clear_hf_token`, `github_token` (verified with GitHub and written to `BENCHMARK_CATALOG_GITHUB_TOKEN`, or to `BENCHMARK_REPORT_GITHUB_TOKEN` when that is the key already authorizing Pages) or `clear_github_token`. Authentication, network and privileged-operation keys are not accepted. The token is never returned. |
| POST | `/api/settings/hf-token/verify` | Checks the configured `HF_TOKEN` with Hugging Face. Returns `configured`, `valid` and the account name. |
| POST | `/api/settings/github-token/verify` | Checks the GitHub token already stored in `.env` for publishing the catalog to GitHub Pages. Returns `configured`, `valid` and the login when GitHub shows it. The token is never returned. |
| GET | `/api/notifications` | Error notices (failed download, error loading a model or starting a profile, failed benchmark, broken or incomplete model): date, title, text, sanitized log and whether they have been read. Also returns `unread`. Parameter: `limit`. |
| POST | `/api/notifications/read` | Marks notices as read. Body: `ids` or `all: true`. |
| GET | `/api/gateway/config` | Gateway configuration and status: host, port, published aliases, active profile and `web_search`. `models` lists the profile models plus the routes MyDGX publishes on its own while their service answers: `comfyui-image` and `comfyui-video` with the chosen model, `mydgx-stt` and `mydgx-tts`. |
| PUT | `/api/gateway/config` | Changes `enabled`, `host`, `port`, `request_timeout_seconds`, `max_request_mb` and `web_search` (default `true`). Host, port and enablement require restarting the gateway. Web search applies on save. |
| GET | `/api/gateway/grounding` | Anti-hallucination system prompt: `enabled` (default for every chat model), `text`, `custom` and `default_text`. |
| PUT | `/api/gateway/grounding` | Saves `enabled` and `text` (empty restores the default text; `{date}` becomes the UTC date). The gateway adds it only to chat or vision requests without their own `system` or `developer` message. Each profile and model can override it with `grounding_prompt` / `model_grounding_prompt` = `inherit`, `on` or `off`. Applies without a restart. |
## Models

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/models` | Installed Ollama and Hugging Face models, models loaded in memory, and persistence. |
| PUT | `/api/models/persistence` | Adds or removes a model from the **Default** profile, which always starts with MyDGX. If Default is loaded, the change applies immediately. Body: `source` (`ollama`/`huggingface`), `model_id`, `enabled` and, optionally, `context_size`. Without `context_size` it uses the same context as `quick/start`. |
| POST | `/api/models/quick/start` | **Starts** an installed model immediately in the **Quick** profile, if it fits in memory. Quick is not restored on restart. Body: `source`, `model_id` and, optionally, `context_size` (clamped to the range between the agents' minimum and the model's maximum, which `GET /api/models` publishes in `quick_start.context`). `409` if it does not fit or is already loaded. |
| GET | `/api/models/settings` | **Startup settings** of a downloaded GGUF. For each value it gives the automatic one, the effective one and its origin (`ficha`, `GGUF`, `manual`…). Includes the main quantizations with their architecture and whether the installed llama.cpp recognizes it, the mmproj files, the context range and the drafters available for speculative decoding. Parameter: `model_id`. |
| PUT | `/api/models/settings` | Saves manual values for that model; a `null` field reverts to automatic and a body with only `model_id` resets everything. Fields: `model_filename`, `mmproj_filename` (`""` disables vision), `context_size`, `context_max`, sampling (`temperature`, `top_p`, `top_k`, `min_p`, `repeat_penalty`, `presence_penalty`), `cache_type_k`/`cache_type_v`, `spec_type` (`off` or a `draft-*`), `draft_filename` and `spec_draft_n_max`. If the model is in Default, it is updated there too. |
| POST | `/api/models/quick/stop` | **Stops** a Quick model without touching the others. When the last one is stopped, Quick disappears. Body: `source`, `model_id`. |
| POST | `/api/models/stop-all` | **Stops all models** except the chat one: stops the loaded profiles (Quick included) except Default and the one hosting the assistant's model, and unloads resident Ollama models that do not belong to them. Does not touch ComfyUI, TTS or Whisper. Returns `stopped_profiles`, `released_ollama` and `kept_profiles`; `409` if a profile is starting. |
| POST | `/api/models/comfyui/release` | **Frees** ComfyUI memory. Unloads all the models it has loaded, because ComfyUI does not allow releasing just one; they are loaded again on the next generation and are not preloaded until ComfyUI restarts or the model in use changes. Returns `502` if ComfyUI does not respond. |
| GET | `/api/comfyui/image-models` | Image models the `comfyui-image` alias can run (Z-Image-Turbo, Qwen-Image 2.1 Turbo, Qwen-Image 2.1 Uncensored Omni, MOSS-Image, MOSS-Image NSFW Uncensored, Ideogram 4.6, FLUX 3 Klein, FLUX.1 Schnell): license, size, whether they are downloaded, the `default`, preferred defaults (`selected_ids` / `active_ids`; `selected`/`active` remain the primary), `loaded` on each model ComfyUI holds in memory and `preloading` while the preload runs. Each installed model also exposes a tool `alias` (`comfyui-image:<id>`) published on the gateway; `image_to_video` / `reference` mark workflows that take an attached image or two reference photos. Every time ComfyUI starts, MyDGX preloads preferred image and video models with a minimal 256 px graph, if they fit in available memory with an 8 GiB margin and after profiles are restored. |
| PUT | `/api/comfyui/image-model` | Manages preferred image defaults. Body: `id` and optional `enabled` (`true` adds and makes it primary, `false` removes it if another remains, omitted replaces the whole set as before). Frees ComfyUI memory and preloads preferred models. `404` if unknown, `409` if not downloaded or if the set would become empty. |
| POST | `/api/comfyui/image-models/{choice_id}/download` | Downloads that model's pinned files, with their SHA-256 checked when published, into ComfyUI. Returns `job_id`. FLUX 3 Klein and Ideogram 4.6 need `HF_TOKEN` with access to their gated repositories. |
| GET | `/api/comfyui/video-models` | Video recipes, with the same fields as the image ones. Both lists put non-installed optional recipes (including H3 and Omni) in `optional_models`, separate from `models`. Video also reports `continuity` with the Ref2VA base ID, extra encoder size and install/visibility status. |
| PUT | `/api/comfyui/video-model` | Manages preferred video defaults. Body: `id` and optional `enabled` (`true` adds and makes it primary, `false` removes it if another remains, omitted replaces the whole set). Frees ComfyUI memory and preloads preferred models. `404` if unknown, `409` if not downloaded or if the set would become empty. |
| PUT | `/api/comfyui/generation/{kind}/{choice_id}` | Saves per-model output geometry (`kind`: `image` or `video`). Body: optional `resolution` (e.g. `1280x736`) and `frames`; `{}` restores the bundled defaults. Returns the saved values and valid options, also exposed as `generation` in the models list (`continuity_generation` for `minimax-h3-continue`). Unsupported combinations return `422`. Does not restart ComfyUI. |
| POST | `/api/comfyui/video-models/{choice_id}/download` | Downloads that model's pinned files, with their SHA-256 checked, into ComfyUI. Returns `job_id`. For `minimax-h3-continue`, installs only the additional encoder after Ref2VA is installed; reuses any active install job and returns `job_id: null` if it is ready. LTX-2.5 needs `HF_TOKEN` with access to its gated repository. |
| GET | `/api/coding-skills` | Catalog of OpenCode and Claude Code skills: description, categories, import, repository and author. `q` filters those fields. `extended=true` also searches file contents. `shipped=true` also lists the always-on default skills (`opencode`, `claude-code`, `default-skills`), which are not in the tray catalog. |
| GET | `/api/coding-skills/bundle` | Skills for one session. Parameter `agent`: `opencode` or `claude`. `ids` limits the copy to those skills; when omitted, returns the skills enabled for that tool. Returns `revision` and the files with SHA-256. No keys are included, and neither are skills whose security scan reports a risk. `SKILL.md` always leaves with a valid YAML header and a description, even if the stored one lacks them. |
| POST | `/api/coding-skills/import` | Imports a ZIP that was already downloaded. Skills stay disabled and manual. `400` when the path, size or content is not allowed. `repaired` counts those with a malformed YAML header or no description; each skill lists them in `header_issues`. |
| POST | `/api/coding-skills/import-url` | Imports an https GitHub URL, a ZIP or a `SKILL.md`. Body: `url`. Credentials and private-network addresses are refused. Skills stay disabled. |
| GET | `/api/coding-skills/marketplace` | Searches the public [skills.sh](https://skills.sh) directory (`q` required, min 2 characters; optional `owner` and `limit`). Returns name, repository, installs and whether it is already in the catalog. Does not use the Vercel CLI or its telemetry. |
| POST | `/api/coding-skills/marketplace/install` | Resolves the `SKILL.md` on GitHub (`source` = `owner/repo`, `skill_id`) and imports it into the MyDGX catalog (disabled). Same validation as `import-url`. |
| GET | `/api/coding-skills/{skill_id}` | One skill, with the markdown to edit and the file list. |
| PUT | `/api/coding-skills/{skill_id}` | Saves the markdown, categories and the `opencode`, `claude` and `invoke` switches (`auto` or `manual`). The `name` does not change. Refuses the shipped default skills. `400` when enabling a skill with a detected risk (for example one that orders a script to run right after install or hides a loader). |
| DELETE | `/api/coding-skills/{skill_id}` | Removes the skill from the catalog. The next tray session stops deploying it. Refuses the shipped default skills. |
| GET | `/api/comfyui/model-candidates/{repo_id}` | Analyzes a Hugging Face repository for the image or video profile: single safetensors files with a SHA-256 (`files`), resolved revision, license, gated access, `base_model`, suggested profile (`kind`), suggested base family per profile (`suggested_base`), available families (`bases`, with `steps` when the workflow has a step scheduler) and security warnings. `lora` tells whether the repository looks like a LoRA, and `lora_bases` lists the models it can be applied over. Parameter: `revision`. |
| POST | `/api/comfyui/image-models` | **Adds** a Hugging Face model to the image profile and queues its download. It uses the workflow, text encoder and VAE of the `base` family and only swaps the diffusion model. Body: `repo`, `revision`, `filename` (a `.safetensors` file of the repository with a published SHA-256), `base` (a catalog model with a single diffusion model), `name`, `uncensored` and optional `steps` (1-100, only when the base has a step scheduler). With `lora_strength` (-4 to 4) the file is a LoRA applied over the base's diffusion model instead of replacing it; any model in `lora_bases` works. Returns `id` and `job_id`. `400` if the base or file is not valid, `409` if it is already there, if the gated repository grants no access or if ComfyUI already has another file with that name. At most 24 per profile; they are stored in the database. |
| POST | `/api/comfyui/video-models` | Same as above for the video profile. Wan 2.2 cannot be a base because it uses two diffusion models. |
| DELETE | `/api/comfyui/image-models/{choice_id}` | **Removes** a user-added image model and its link in ComfyUI; the Hugging Face cache copy stays in *Models*. `404` for catalog models, `409` if it is in use. |
| DELETE | `/api/comfyui/video-models/{choice_id}` | Same as above for the video profile. |
| GET | `/api/models/search` | Recommendations for this machine (memory, compatibility, estimated performance, HF community score). Parameters: `q`, `task`, `size`, `alignment`, `runtime`, `model_format`, `modality`, `limit`, `page`. |
| GET | `/api/models/huggingface/search` | General Hugging Face search. Parameters: `q`, `task`, `modality`, `limit`. |
| GET | `/api/models/huggingface/favorites` | List of favorites. |
| PUT | `/api/models/huggingface/favorites` | Adds or removes a favorite. Body: `repo_id`, `enabled`. |
| GET | `/api/models/huggingface/inspect/{repo_id}` | Metadata, formats, files and capabilities of a repository. Parameter: `revision`. |
| POST | `/api/models/huggingface/download` | Downloads a snapshot. If the repo contains GGUF files, it downloads only `*.gguf` plus the README, licence and config files. It pins every downloaded file to the resolved commit, and repairs and reinstalls reuse that commit. Body: `repo_id`, `revision`, `include_companions` (default `true`: also queues vLLM recipe companions such as DFlash2). Returns `job_id`, `companions`, and `companion_jobs`. |
| POST | `/api/models/huggingface/security` | Checks a repo before a full download without downloading anything. It returns the resolved commit (`revision`), the files that would be downloaded (`files`, `total_files`, `gguf_only`) and `security_warnings`. The warnings cover `auto_map` or `.py` code, pickle-only weights, weights far too small for the size in the name, an invalid `config.json`, and chat templates containing `__globals__`, `__subclasses__` or `popen`, or asking for PowerShell, downloading or starting processes, unpacking bytes from a file, or hiding instructions from the user. They also flag invisible characters (zero-width, bidirectional or Unicode tags) in templates, bidirectional controls or tag-encoded text in `README.md`, and a user account created less than 30 days ago (organizations are not dated). For up to 6 `.bin`, `.pt`, `.pth`, `.th`, `.ckpt`, `.pkl`, `.pickle`, `.joblib`, `.dill`, `.npy`, `.npz` or `.safetensors` files that would be downloaded, Range requests read the pickle opcodes and flag imports that run commands, open files or the network, without unpickling anything. They also cover stdlib and library helpers that end in a shell or `eval` (`pydoc.pipepager`, `cProfile.run`, `sympy.sympify`, `numpy.distutils`…), `os` reached through another package (`torch.os`), and `getattr` aimed at `__globals__`-style attributes. The pickle is found inside the torch ZIP and legacy tar, gzip/bz2/xz/lzma/zlib-compressed joblib files, `.npy`/`.npz` object arrays and protocol 0/1 pickles; they also read the Safetensors header and flag invalid JSON, bytes after the last tensor, and metadata with commands or invisible characters. These are warnings, not a block. Body: `repo_id`, `revision`. |
| POST | `/api/models/huggingface/files/download` | Downloads only some files (for example a GGUF). Body: `repo_id`, `revision`, `files`. Returns `job_id`. Before downloading, the preview reads each GGUF header with Range requests and also warns when the file carries bytes after its last tensor. When finished, it checks every downloaded GGUF (templates, padding and bytes after the last tensor), pickle (opcodes) and Safetensors file (header) and, if one carries anything besides the model, marks it `suspicious` and sends a notification. It then queues an automatic benchmark of the main GGUF files downloaded. That benchmark checks that they start and respond, and measures real versus estimated memory and drafter acceptance. |
| POST | `/api/models/huggingface/preflight` | **Preflight check** without downloading anything: reads the header of each selected GGUF via HTTP Range. Returns the role (main, mmproj or drafter), architecture, `projector_type` for mmproj, and `runtime_supported` when installed llama.cpp support can be checked. Includes native context, quantization, built-in MTP and estimated memory at 32K. Warns about unsupported projectors, incomplete shards, missing main model, non-MTP drafters with mmproj and insufficient memory. `suggested_draft` lists available unselected drafters. Body: `repo_id`, `revision`, `files`. |
| GET | `/api/models/import/limits` | Limits for importing a ZIP: free space, maximum ZIP size right now (`max_upload_now_bytes`, the ZIP and its extraction fit with a 2 GiB margin), the `MODEL_IMPORT_MAX_GB` cap, the maximum memory for the main model and the namespace (`imported`). |
| POST | `/api/models/import/upload` | **Imports a GGUF model from a ZIP**. The body is the raw ZIP (not multipart) with a mandatory `Content-Length`; parameters `filename` (must end in `.zip`) and `run_test` (`true` by default). Responds with the `{job_id}` of a `models.import` job with five steps: upload, check (safe paths, no encryption or symbolic links, reasonable compression, valid `mydgx.json`), extract to `imported/<nombre>` in the HF cache, analyze (complete parts, architecture, memory) and test with a one-repetition benchmark. The result is read at `/api/jobs/{job_id}/result`. 400 if the file is not valid, 409 if another import is already running, 413 if it does not fit. Cancelable. |
| POST | `/api/models/huggingface/integrity/{repo_id}` | Verifies the SHA-256 hashes of the local cache against Hugging Face. Returns `job_id`. |
| DELETE | `/api/models/huggingface/{repo_id}` | Deletes a repository from the cache. `?confirm=` the exact `repo_id`. `409` if a loaded profile or a download is using it. |
| POST | `/api/models/ollama/pull` | Downloads an Ollama model. Body: `name`. Returns `job_id`. |
| POST | `/api/models/ollama/update` | Downloads an Ollama model again to update it. Body: `name`. |
| POST | `/api/models/ollama/load` | Loads an Ollama model into memory. Body: `name`, `keep_alive` (`10m`, `1h`, `0`...). |
| POST | `/api/models/ollama/unload` | Unloads an Ollama model from memory. Body: `name`. |
| DELETE | `/api/models/ollama/{name}` | Removes an Ollama model. `?confirm=` the exact name. |

All downloads are limited to the size of the machine's physical memory.

## Profiles

A profile groups one or more models (main plus additional) with their engine,
port, context and parameters. Up to four chat or vision profiles or Quick models
can be loaded at the same time; `GET /api/profiles` (`runtime`) and the startup
plan report the occupied slots in `llm_slots` and `max_llm_slots`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/profiles` | Profiles with models, memory plan, execution status, available apps (`apps`, with alias and web port in `apps.web`), runtime status and detected cores (`cpu_topology`). Each profile accepts `cpu_affinity` = `all` (default) or `efficiency`, experimental: pins llama.cpp and Privacy Filter to the efficiency cores at launch; if the machine does not expose them, the model does not start. |
| POST | `/api/profiles` | Creates a profile (body `ProfilePayload`, see below). |
| PUT | `/api/profiles/{profile_id}` | Replaces a profile's configuration. On a recipe, it keeps the link and marks it as edited (`recipe_modified`), so it stops updating itself. |
| GET | `/api/profiles/recipes` | Recipe catalog from GitHub (`source: github`) or, offline, the local copy (`source: local` and `error`). Each recipe has `version`, `changelog`, `categories` (`text`, `code`, `vision`, `embeddings`, `image`, `video`, `audio`) and `description` (`es`, `en`), `memory_gib`, `installed_version` (0 when not installed) `installed_ids`, `missing_models` (models of the installed recipe not yet downloaded) and `running`. `?refresh=true` skips the 5-minute cache. |
| POST | `/api/profiles/recipes/{recipe_id}/install` | Installs the recipe as an editable profile with its own `id` and name. Body: `download_models`. Returns `id`, `name`, `version` and the download `jobs`. `409` if it is already installed or the name exists. |
| POST | `/api/profiles/recipes/{recipe_id}/copy` | Creates a normal, editable profile from the published recipe. Body: `name` (required, cannot start with `RECIPE`) and `download_models`. Returns `id`, `name` and `jobs`. |
| POST | `/api/profiles/recipes/{recipe_id}/download` | Queues the download of any missing models of an installed recipe, additional models and MTP drafters included. Returns `id` and `jobs`. `404` if it is not installed. |
| POST | `/api/profiles/recipes/{recipe_id}/update` | Replaces the installed recipe with the published version, even a lower one (to withdraw a faulty version). Keeps `id`, favorite, default and the start app unless the recipe sets another, and clears the `recipe_modified` flag. `409` if the profile is loaded. |
| POST | `/api/profiles/{profile_id}/duplicate` | Creates an editable copy with another name (`name`). Copies models and parameters, but not the favorite or default flag, and assigns new llama.cpp ports. `409` if the name already exists. |
| POST | `/api/profiles/{profile_id}/models` | Adds a downloaded model as an additional model, with the same configuration as *Start*. Body: `source` (`huggingface` or `ollama`), `model_id` and, optionally, `context_size`. It gets its own port and alias. If the profile is loaded, it applies when the profile is restarted. `409` if it already contains it or already has the maximum number of models; `403` on Default and Quick. |
| PATCH | `/api/profiles/{profile_id}/favorite` | Marks or unmarks as favorite. Body: `favorite`. |
| POST | `/api/profiles/{profile_id}/download` | Downloads all of the profile's missing models. Returns `job_id`. |
| POST | `/api/profiles/{profile_id}/models/{model_id}/download` | Downloads a single model of the profile. |
| POST | `/api/profiles/{profile_id}/activate` | Marks it as default (started when MyDGX starts) without loading it. |
| GET | `/api/profiles/{profile_id}/runtime-plan` | Combined plan before starting: required memory, alias and port conflicts, reassignments. When only free memory is short, `unload_hint` (`kind` = `profile` or `runtime`, `id`, `name`, `freed_mb`) names the smallest thing whose stop makes room; `null` when nothing is enough on its own. Memory a vLLM, SGLang or TensorRT-LLM server already holds on the profile's port is not counted twice. |
| POST | `/api/profiles/{profile_id}/start` | Prepares (downloads whatever is missing) and starts the profile. Returns `job_id` (`profile.prepare-start`, cancelable). |
| POST | `/api/profiles/{profile_id}/stop` | Stops a loaded profile and its app. |
| POST | `/api/profiles/{profile_id}/chat-template` | Pins the chat template of the primary GGUF: checks it, stores a copy under its SHA-256, and llama-server uses that copy (`--chat-template-file`) from the next start. `409` if the template asks for commands, downloads or hidden instructions. |
| DELETE | `/api/profiles/{profile_id}/chat-template` | Goes back to the template inside the GGUF from the next start. |
| POST | `/api/profiles/stop` | Stops all profiles and their apps. |
| DELETE | `/api/profiles/{profile_id}` | Deletes the profile. `?confirm=` the exact profile name. |
| GET | `/api/profiles/model-defaults` | Parameters a downloaded model would start with (the same as *Start*: context, sampling from the model card or the GGUF, KV cache, `mmproj`), used to prefill a model in a profile. Parameters: `source` (`huggingface` or `ollama`) and `model_id`. |
| GET | `/api/profiles/recommend/{repo_id}` | Recommends engine, GGUF file, context and parameters for a repository. Parameters: `task`, `runtime`. |
| GET | `/api/profile-apps` | Lists the apps in the apps folder with their `start.sh`, runs `start.sh status` for each one (skipping apps with an action in progress) and returns `root`, `available`, `states` and `web`. |
| POST | `/api/profile-apps/{name}/{action}` | Runs a profile app's `start.sh`. `action`: `start`, `stop`, `restart` or `status`. |
| PUT | `/api/profile-apps/{name}/web` | Sets an app's alias and web port (`alias`, `port` 1024-65535; `port: null` removes it). `409` if the alias or port is already in use (MyDGX, gateway, services, profile models, systray tunnels, Default/Quick ranges or another app). Returns `restart_required` if the app is running. |

Main fields of `ProfilePayload`: `name`, `engine` (`llama.cpp`, `ollama`,
`vllm`, `sglang`, `tensorrt-llm`, `openai-compatible`, `comfyui`, `diffusers`,
`whisper`, `riva`, `nvidia-nim`), `task`, `model_ref`, `model_repo`,
`model_filename` or `model_files`, `model_alias`, `port`, `context_size`,
sampling parameters (`temperature`, `top_p`, `top_k`, `min_p`...),
`additional_models` (up to 12), `memory_reserve_mb`, `auto_fit_context`,
`minimum_context_size` and `app` (name of the app started with the profile;
see [Usage guide](guia-de-uso.md#profile-app)).

## AI Lab and Open WebUI tools

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/multimodal/capabilities` | Available models and tasks (image, audio, video, embeddings, reranking, TTS, ASR). |
| POST | `/api/multimodal/run` | Runs a task. Body: `model`, `task`, `prompt`, `data_url` (base64 file), `documents`, `voice`, `response_format`. |
| POST | `/api/multimodal/video/jobs` | Launches a video generation in the background. Returns `job_id`. |
| GET | `/api/artifacts/{artifact_id}` | Downloads a generated result (image, audio, video). |
| GET | `/api/tts/voices` | Cloned voices available for TTS and the install language. |
| POST | `/api/tts/voices` | Adds a voice to clone. Body: `name`, `language`, `reference_text`, `data_url` (audio), `consent: true`. |
| DELETE | `/api/tts/voices/{voice_id}` | Deletes a cloned voice and its reference audio. |
| GET | `/api/tts/languages` | Languages of the Meta MMS-TTS voices (1140, one per model): `id`, `repo`, name in `es` and `en`, `installed`, `job_id` of the running download and `recommended`; plus `license` (CC-BY-NC-4.0), `endpoint` and `max_selection`. |
| POST | `/api/tts/languages` | Downloads several languages at once. Body: `languages` (1 to 50 `id`s). Returns `jobs` with, per language, the `job_id`, `installed: true` if it was already there, or `error`. `400` if an `id` does not exist. |
| DELETE | `/api/tts/languages/{language_id}` | Deletes one language's voice. `409` if a profile uses it. |
| POST | `/api/openwebui/tools/speech` | Reads text aloud from an Open WebUI chat. Body: `text`, `voice`, `language`. Returns an embedded player. |
| GET | `/api/openwebui/tools/openapi.json` | OpenAPI specification that Open WebUI imports as a tool server. |
| GET | `/api/openwebui/tools/capabilities` | Capabilities exposed to Open WebUI. |
| POST | `/api/openwebui/tools/run` | Runs a multimodal task from Open WebUI. |
| POST | `/api/openwebui/tools/video/jobs` | Launches a video from Open WebUI. Body: `model`, `prompt`. |
| GET | `/api/openwebui/tools/jobs/{job_id}` | Status of a job launched from Open WebUI. |
| GET | `/api/openwebui/tools/jobs/{job_id}/result` | Result of that job. |
| POST | `/api/openwebui/tools/prompts/search` | Searches drafts in the local prompt library. Body: `query`, `limit`, `tag`, `language`. |
| POST | `/api/openwebui/tools/prompts/get` | Returns a local prompt. Body: `id`, `language`, `variables`. |
| POST | `/api/openwebui/tools/prompts/remote/search` | Searches public prompts on prompts.chat. Answers only if `MYDGX_PROMPTS_CHAT_REMOTE=true`. |
| POST | `/api/openwebui/tools/prompts/remote/get` | Returns a public prompts.chat prompt. Answers only if `MYDGX_PROMPTS_CHAT_REMOTE=true`. |

Task and format details in [AI Lab](laboratorio-ia.md).

## Benchmarks

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/benchmarks` | Runs, queue, running suite and scoring algorithm. Parameter: `limit`. |
| GET | `/api/benchmarks/runs` | Protocols and runs only, without the queue or suite candidates. *Models* uses it to show each model's benchmark data. Parameter: `limit` (default 500). |
| GET | `/api/benchmarks/pending` | Number of installed, runnable models that have not completed the suite yet (`pending`). Used by the sidebar counter. |
| POST | `/api/benchmarks/runs` | Measures a target. Body: `target`, `protocol_id`, `repetitions`, `strict_isolation`. |
| POST | `/api/benchmarks/suite` | Launches a suite over several candidates. Body: `repetitions`, `candidate_keys`, `optional_protocols` (`tool-calling`, `cyber`; empty by default, so tool calling and cybersecurity only run when requested). |
| POST | `/api/benchmarks/suite/{suite_id}/stop` | Stops the suite and restores the previous state. |
| POST | `/api/benchmarks/queue/{entry_id}/skip` | Removes a model from the automatic queue. |
| GET | `/api/benchmarks/runs/{run_id}` | Details of a run. |
| GET | `/api/benchmarks/runs/{run_id}/outputs/{filename}` | Image or video archived by an image or video run (`<sha256>.png`, `.mp4` or `.webm`). |
| GET | `/api/benchmarks/runs/{run_id}/export` | Exports the run as a verifiable bundle. |
| POST | `/api/benchmarks/runs/{run_id}/rejudge` | Re-judges the archived outputs of a finished uncensored visual probe with the loaded vision model, without regenerating them, and updates its summary. |
| POST | `/api/benchmarks/import` | Imports an exported bundle. Body: `bundle`. |
| GET | `/api/benchmarks/report` | Markdown report with each model's latest valid run for text, tool calling and cybersecurity, in the request's language. No hostname, IP or model answers. Returns `filename`, `content`, `sha256` and `github_enabled`. |
| POST | `/api/benchmarks/report/publish` | Uploads the report to GitHub (`BENCHMARK_REPORT_GITHUB_*`). Body: `confirm` = `"PUBLICAR INFORME"`. 409 when not configured. Returns `repository`, `path`, `url` and `commit`. |

Full methodology in [Benchmarks](benchmarks.md).

## Chat and assistant

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/chat` | Direct chat with a model (Ollama or `profile:PROFILE_ID:MODEL_ID`). Body: `model`, `message`, `history`. |
| GET | `/api/assistant/status` | Assistant availability, chosen model and fallbacks. |
| POST | `/api/assistant/chat` | Operations assistant turn. Body: `message`, `history`, `model`. |
| POST | `/api/assistant/actions/confirm` | Executes a proposed action. Body: `action_id`. |
| POST | `/api/assistant/actions/reject` | Discards a proposed action. Body: `action_id`. |

Details in [MyDGX Assistant](asistente-mydgx.md).

## Jobs, logs and audit

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/jobs` | Recent jobs with progress and status. |
| GET | `/api/jobs/{job_id}` | Status and events of a job. |
| POST | `/api/jobs/{job_id}/cancel` | Cancels a supported job: downloads, verifications and profile preparation. |
| GET | `/api/jobs/{job_id}/result` | Result of a finished job. |
| GET | `/api/logs` | Structured technical logs. Parameters: `level`, `category`, `q`, `before_id` (pagination), `limit`. |
| GET | `/api/audit` | Action audit (who changed what and whether it succeeded). |

## Engines and memory mode

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/engines` | Discovered engines (llama.cpp, Ollama, vLLM, SGLang, TensorRT-LLM, ComfyUI, Whisper, SearXNG, Docling OCR), their status and whether they can be controlled. |
| POST | `/api/engines/{engine_id}/action` | Persistently enables or disables ComfyUI, Whisper, SearXNG or Docling OCR (ComfyUI and Whisper: stopping first unloads their models and then drops the disk cache their weights left behind; `docling`: stopping its container unloads the OCR models and it does not start on boot unless `MYDGX_DOCLING_AUTOSTART=1`, and a user stop survives deploys). Body: `action` (`start`/`stop`), `confirm` = `"<action> <engine_id>"`. `409` if a loaded profile uses the engine. |
| GET | `/api/memory-mode` | Optional services, which ones are stopped by memory mode, and free memory. |
| POST | `/api/memory-mode/services/{service_id}` | Stops or starts an optional service (`comfyui`, `whisper`, `tts`, `open-webui`, `searxng`, `docling`). Body: `action`, `confirm` = `"<action> <service_id>"`. |
| POST | `/api/memory-mode/release` | Frees memory: stops services, unloads Ollama and optionally stops profiles. Body: `services`, `release_ollama`, `stop_profiles`, `confirm` = `"liberar memoria"`. |
| POST | `/api/memory-mode/restore` | Starts again whatever memory mode stopped. Body: `confirm` = `"restaurar servicios"`. |

## System

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/storage` | Partitions, NVMe drives and SMART, and system disk usage by group (System, Models, Apps, MyDGX, User and other), with `disk_total` and `disk_free`. `home_directories` breaks down "User and other" by top-level home directory (excluding what is already counted in the other groups; those under 50 MB are grouped into "Other"). Read-only images (snap `squashfs`, `erofs`, `iso9660`) do not appear as partitions. Usage is measured in the background and cached for 10 minutes: while it is being calculated, `usage_pending` is `true` and the last measurement is returned (or empty lists the first time); `usage_updated_at` indicates when it was measured. `?refresh=true` forces a new measurement. |
| GET | `/api/system/health-center` | DGX diagnosis with severity and confidence: temperature, PSI/swap memory pressure, disk, sustained low-power state, model failures, services, PyTorch/SM121 and Docker compatibility, KV OOM, and current-boot Xid/OOM/thermal events. Returns status, collector completeness, active findings, seven-day resolutions, and `checks` (observed value, threshold, and `ok`/`warning`/`critical`/`unknown`/`not_applicable` status per rule). `?refresh=true` repeats the PyTorch probe, which is otherwise reused for ten minutes. |
| GET | `/api/system/health-center/summary` | Lightweight header summary without re-evaluating: status, counts, and up to three active findings. A full evaluation runs in the background every five minutes. |
| GET | `/api/system/backups` | Lists the backups in `data/backups`: `name`, `size`, `created_at`, `secrets` (encrypted secrets included), `openwebui` and `reason` (`manual` or `pre-restore`), newest first. |
| POST | `/api/system/backups` | Creates a `.tar.gz` backup with the database, `config`, `data/*.json` and the Open WebUI data, without plaintext `.env` or `*.env` files. Optional body `{"passphrase": "…"}` (at least 12 characters): adds the secrets encrypted with AES-256-GCM. Returns the list fields. `400` if the passphrase is too short; `409` if another one is being created; `507` if there is not enough space. Restore it without the dashboard with `./start.sh --recover FILE`. |
| GET | `/api/system/backups/{name}` | Downloads the backup. `404` if the name is not a MyDGX backup. |
| DELETE | `/api/system/backups/{name}` | Deletes the backup from the DGX. |
| GET | `/api/system/model-vault` | Suitable removable volumes, local HF inventory, and any active vault job. |
| POST | `/api/system/model-vault/export` | Copies selected models to `{mount}/mydgx-model-vault/`. Body: `mountpoint`, `repo_ids`, `confirm`=`COPIAR MODELOS`. Returns `job_id`. |
| POST | `/api/system/model-vault/import` | Restores models from a mounted vault. Body: `mountpoint`, `repo_ids`, `merge_configs`, `confirm`=`RESTAURAR MODELOS`. Returns `job_id`. |
| GET | `/api/system/health-center/report` | Generates a redacted JSON report: no raw logs, hostname, network, or credentials; includes non-identifying platform data, collector status, and matching evidence only. |
| GET | `/api/system/readiness` | Check that MyDGX and the system are ready, with warnings and recommendations. |
| GET | `/api/system/versions` | System, kernel, CUDA, driver and runtime versions. |
| GET | `/api/system/ports` | Listening TCP ports and bound UDP ports with the owning application: Docker container, MyDGX service, process name and user, or well-known system service. `exposure` is `local` when every address is loopback, otherwise `network`. Processes owned by root or other users are resolved through the read-only `/usr/local/libexec/mydgx-socket-owners` helper (`ss -lntup`, no arguments allowed by sudoers); `owners_visible` is `false` until it is installed. Never returns command-line arguments. |
| GET | `/api/ssh/sessions` | SSH clients connected right now, one entry per TCP connection: `ip`, `scope` (`public`, `lan`, `tailscale`, `loopback`), `user`, `tty` (`notty` for tunnel or scp-only sessions), `started_at` and `tunnels`. Each tunnel has `kind` (`local` for `-L`, `remote` for `-R`), the target `host` and `port`, a MyDGX `label` when the port belongs to a known service, and `active` with the number of open `connections`. Idle tunnels stay listed until the session closes. Tunnels come from the same `mydgx-socket-owners` helper, which also prints the sshd-owned established connections; without it `tunnels_visible` is `false` and only the client IPs are listed. Public IPs get `location` (country, ISO code, city, ISP) from ipwho.is, cached for 24 hours; LAN, Tailscale and loopback addresses are never sent. Set `SSH_GEOIP_ENABLED=false` to turn the lookup off. |
| GET | `/api/system/integrity` | Integrity of the kernel, DKMS, NVIDIA packages, llama.cpp and services. |
| GET | `/api/system/purge` | What the purge would delete. `categories` holds `mydgx_logs`, `app_logs`, `db_logs`, `generated`, `openwebui_chats`, `journal` and `docker_logs`, each with `available`, `items` and `bytes` (`null` when unknown); `openwebui_chats` adds `chats`. `journal` and `docker_logs` are only `available` when sudoers allows their repair-script mode. `confirm` is the phrase the POST expects. |
| POST | `/api/system/purge` | Deletes the chosen categories. Body: `categories` (one or more of the above) and `confirm` = `"PURGAR REGISTROS"`. Logs in use are emptied in place and rotated ones deleted; `db_logs` deletes system logs, notifications and the events and results of finished jobs, then compacts the database; `generated` empties the AI Lab artifacts, ComfyUI `output`, `input` and `temp`, its history, and the Open WebUI audio and image cache; `openwebui_chats` deletes every chat, their attachments outside knowledge bases (including `uploads/{id}_*` when `file.path` is empty), the `webui.before-*.db` and `webui.db.bak-*` backups, then immediately sweeps orphan uploads left behind by Open WebUI. Separately, the health watchdog periodically removes uploads whose `chat_file` rows point at deleted chats; when it sees a chat was deleted (and on its first pass after startup) it compacts `webui.db` and empties its WAL so the text does not stay on disk, and it keeps only the 2 newest `mydgx.before-*.db` copies. The audit trail is never deleted and records the purge. Returns `results` per category and `failed`. `400` on the wrong confirmation, `409` if a purge is already running. |
| GET | `/api/system/clock-cap` | GB10 clock cap: whether this machine is a GB10, whether the installed program is present, and whether the limit is active and saved for the next boot. `preset` is the saved GPU ceiling (`balanced` = 2200 MHz, `efficient` = 1800 MHz, `null` when off), `presets` lists both, and `cpu_cap_mhz` is the 3000 MHz Cortex-X925 ceiling. |
| PUT | `/api/system/clock-cap` | Applies or removes that limit now and across reboot. Does not reboot and does not change the kernel. Body: `enabled`, `preset` (`balanced` by default, or `efficient`) and `confirm` = `"APLICAR LIMITE GB10"` or `"QUITAR LIMITE GB10"`. Sending another `preset` while it is on applies it again. `400` on the wrong machine or confirmation, `409` if the program is not installed, `502` if the change did not stick. |
| GET | `/api/system/cpu-governor` | CPU governor that follows the GPU: `available` (GB10), `installed`, `supported` (the kernel offers `performance` and `schedutil` or `ondemand`), `enabled`, `mode` (`performance`, `schedutil` or `null`), `current` (governors set now), `idle_seconds` and `error`. |
| PUT | `/api/system/cpu-governor` | Turns that setting on or off. Body: `enabled`. Turning it off restores the governor that was set when it was turned on. `400` outside a GB10, `409` if the program is not installed or the kernel does not support it, `502` if the change was not applied. |
| GET | `/api/services` | Managed systemd services and containers. |
| POST | `/api/services/action` | `start`, `stop` or `restart` of a service in `MANAGED_SERVICES`. Requires `ENABLE_SERVICE_CONTROL=true`. Body: `name`, `action`, `confirm` = `"<action> <name>"`. |
| GET | `/api/updates` | Upgradable APT packages, with category and whether they are security updates. |
| POST | `/api/updates/apply` | Applies APT updates. Requires `ENABLE_SYSTEM_UPDATES=true` and 5 GB free. Body: `confirm` = `"ACTUALIZAR MYDGX"`. Returns `job_id`. |
| GET | `/api/updates/firmware` | Pending firmware according to fwupd (device, current and new version, notes, whether it needs a restart), pending restart, and ConnectX-7 status. Cached for 10 minutes; `?refresh=true` forces a new check. |
| POST | `/api/updates/firmware/apply` | Installs pending firmware with `fwupdmgr update`, without restarting. Requires `ENABLE_FIRMWARE_UPDATES=true` and no running jobs. Body: `confirm` = `"ACTUALIZAR FIRMWARE"`. Returns `job_id`. |
| GET | `/api/components` | Optional components of this MyDGX version (Open WebUI, SearXNG, RustXNG, Docling, ComfyUI, Whisper, TTS, Hashcat, TensorFold, tool-eval-bench, FAITH, example skills): `status` (`missing`, `outdated`, `installed`), installed and pinned versions (from `config/components.env`; example skills are compared with the bundled files), unmet requirements (`docker`, `systemd`, `helper`) and the running `component.install` job. RustXNG also reports `reader_running` when installed. The `tts-languages` card (`kind: languages`) is not installed through `/api/components/{id}/install`: `languages` lists the downloaded MMS languages, managed with `/api/tts/languages`. |
| POST | `/api/components/{component_id}/install` | Installs or updates one component to its pinned version as a `component.install` job. Body: `confirm` = `"INSTALAR <ID>"` (for example `"INSTALAR WHISPER"`). One job at a time; refused during system maintenance or with unmet requirements (409). Returns `job_id`. |
| POST | `/api/components/rustxng/check` | Tests the reader against a fixed public page; does not accept a URL. Returns `ok`, `url` and `chars`. RustXNG follows the SearXNG toggle in Engines. |
| POST | `/api/system/repair` | Repairs the NVIDIA runtime, DKMS and llama.cpp. Requires `ENABLE_SYSTEM_UPDATES=true`. Body: `confirm` = `"REPARAR MYDGX"`. Returns `job_id`. |
| GET | `/api/vllm/recipes` | Managed vLLM recipe catalog (image, NVFP4/Qwen4/DFlash2 flags, estimated memory), Docker readiness, and instances started by MyDGX. |
| GET | `/api/models/huggingface/companions?repo_id=` | Companion repos for a managed recipe (e.g. DFlash2 drafter) and whether the model can be installed from Hugging Face. |
| GET | `/api/system/llama-cpp` | llama.cpp engine status: installed ref, pinned target, whether Health detected an outdated binary, and whether the System update button is allowed. |
| POST | `/api/system/llama-cpp/update` | Updates llama.cpp to the pinned ref (`--update-llama`). Manual only after a Health notice (or when the installed ref differs). Requires `ENABLE_SYSTEM_UPDATES=true`, sudoers, and ≥2 GB free. Body: `confirm` = `"ACTUALIZAR LLAMA"`. Returns `job_id` (`system.llama_update`). |
| GET | `/api/system/comfyui` | ComfyUI engine status: installed ref, pin from `config/components.env`, whether an update is available, and whether the component installer can run. |
| POST | `/api/system/comfyui/update` | Updates ComfyUI to the pinned ref (same path as System → Components). Body: `confirm` = `"ACTUALIZAR COMFYUI"`. Returns `job_id` (`component.install`). |

## Gateway (`/v1`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Gateway health. Includes `web_search`. |
| GET | `/metrics` | Prometheus metrics: requests, latency and time to first byte per endpoint and alias, tokens from usage blocks, in-flight requests, and `mydgx_gateway_model_up`. Same authentication as the rest of the gateway. |
| GET | `/running` | Published models with health, profile and last gateway use, plus `alias_conflicts` (aliases hidden because another source already publishes them). Loading and unloading stay in MyDGX. |
| GET | `/activity` | Requests in progress per model: phase (`waiting`, `thinking`, `tool`, `writing`), seconds and time without data. With llama.cpp it adds the busy `slots`: prompt read, cached and generated tokens, also without streaming; `prompt_tokens` is null until reading ends. `last` sums up the last finished request. Numbers only, never text or tool names. |
| GET | `/logs/stream/access` | Live access log, one JSON line per request (endpoint, alias, status, durations, token counts, `local` or `remote`). Never prompts, answers, headers or IPs. `?no-history` skips the buffered lines. Also written to `logs/gateway-access.log` (rotated at 5 MB, 3 copies). Admin: once `GATEWAY_API_KEY` is set it is required even from loopback; without it, only loopback callers. |
| GET | `/logs/stream/models/{alias}` | Live log of a published model that MyDGX launched (llama.cpp, Privacy Filter), with secrets redacted. `404` for external engines. `?no-history` skips the last 16 KB. Admin. |
| GET | `/upstream/{alias}/{path}` | Raw passthrough to the model's own server (for example `/upstream/chat/slots` or `/upstream/chat/props`), for debugging. Query string, `content-type` and `accept` are forwarded; no other headers. Admin. |
| POST | `/upstream/{alias}/{path}` | Same passthrough with a body (up to `max_request_mb`). Admin. |
| POST | `/v1/search` | Web search via local SearXNG. Body: `{"query":"terms","limit":5}`. If `"include_read_ids":true` and RustXNG is installed, eligible results include `read_id`. `403` if disabled, `503` if SearXNG does not respond. The query is not logged. |
| POST | `/v1/web/read` | Reads a `read_id` obtained by the same client from `/v1/search`, with the same authentication. Body: `{"read_id":"<id>","max_chars":4000}` (max 20,000). Returns the final URL, title, untrusted Markdown and `truncated`. Direct URLs are not accepted. `404` for missing or expired IDs (10 minutes), `502` if the page cannot be extracted, `503` if the reader is missing or unavailable. |
| GET | `/v1/models` | Models published by the loaded profiles (alias and full name), with a description and model card. See [Model details](#model-details). |
| GET | `/v1/models/{model_id}` | Details of a published model. |
| POST | `/v1/chat/completions` | OpenAI chat (streaming included). |
| POST | `/v1/completions` | Classic text completion. |
| POST | `/v1/responses` | OpenAI Responses API. |
| POST | `/v1/responses/compact` | Compacts Responses input through the selected provider. If the provider lacks native compaction, MyDGX returns a reusable plaintext summary message and marks it as `mydgx.compaction_format=plaintext-summary-v1`; it never labels plaintext as encrypted content. |
| POST | `/v1/responses/input_tokens` | Counts Responses input tokens without inference. For llama.cpp models the count is exact: llama-server applies the model's chat template and tokenizer, tools included. Inputs with images, other engines, and counts during a benchmark use LiteLLM's estimate. Stored `conversation` IDs are not supported. |
| POST | `/v1/messages` | Anthropic Messages API (for Claude Code). |
| POST | `/v1/messages/count_tokens` | Anthropic-style token counting. |
| POST | `/v1/embeddings` | Embeddings. |
| POST | `/v1/rerank` | Document reranking. |
| POST | `/v1/redact` | Personal data redaction with a Privacy Filter profile. You can also chat with that model (for example from Open WebUI): `/v1/chat/completions` returns the last user message with a distinct placeholder per value (`<PRIVATE_EMAIL_1>`, `<AWS_KEY_1>`, `<CARD_1>`) in a code block, plus a summary of what was replaced. In chat, credentials with an unambiguous format are masked too (AWS keys, GitHub, OpenAI, or Slack tokens, JWTs, PEM private keys, and `Bearer …`). |
| POST | `/v1/images/generations` | Image generation (ComfyUI). |
| POST | `/v1/images/edits` | ComfyUI img2img or inpainting. Accepts JSON data URLs or multipart; remote images are not fetched. |
| POST | `/v1/audio/transcriptions` | Transcription (Whisper). |
| POST | `/v1/audio/translations` | Audio translation into English (Whisper). |
| POST | `/v1/audio/speech` | Speech synthesis (TTS). `speed` (0.25 to 4) changes the pace on engines that support it. |
| GET | `/v1/audio/voices` | Voices of a TTS model: `?model=ALIAS`, `mydgx-tts` when omitted. Forwarded to the engine's own `/v1/audio/voices`; its status code comes back unchanged. The resident TTS service has no voice list and answers with its reference voice as `default`. |
| POST | `/infill` | llama.cpp fill-in-the-middle for editor plugins (llama.vim, Continue). Same body as llama-server's `/infill` plus `model`. `400` for other engines. |
| POST | `/v1/videos/generations` | Synchronous video generation. With `image` (data URL) it animates that image on LTX-2.5 and MiniMax H3. |
| POST | `/v1/videos` | Creates an asynchronous video job. |
| GET | `/v1/videos/{video_id}` | Status of a video. |
| GET | `/v1/videos/{video_id}/content` | Downloads the finished video. |
| DELETE | `/v1/videos/{video_id}` | Deletes the video and its job. |
| POST | `/internal/litellm/{alias}/v1/chat/completions` | Internal leg used by the bundled LiteLLM for Anthropic Messages. Accepts only the per-process token generated at startup, from the gateway's own host. Not for clients. |
| POST | `/internal/litellm/{alias}/v1/responses` | Same internal leg for the Responses API, forwarded to the runtime's native Responses endpoint with the reasoning switch applied. Not for clients. |

```bash
curl -s http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"ALIAS_DEL_PERFIL","messages":[{"role":"user","content":"Hello"}]}'
```

### Operations

The gateway checks a model's health at most every 5 seconds (2 seconds after a failure) instead of on every request, and a refused connection hides the alias until the next check. Upstream connections are kept alive and reused. Streaming responses carry `X-Accel-Buffering: no` so nginx and Caddy do not buffer them.

```bash
# Prometheus metrics and live logs (admin endpoints need the key even from loopback once it is set)
curl -s http://127.0.0.1:4000/metrics -H "Authorization: Bearer $GATEWAY_API_KEY"
curl -Ns http://127.0.0.1:4000/logs/stream/access -H "Authorization: Bearer $GATEWAY_API_KEY"
curl -Ns 'http://127.0.0.1:4000/logs/stream/models/ALIAS?no-history' -H "Authorization: Bearer $GATEWAY_API_KEY"
```

The gateway never loads a model on demand: models come only from the profiles loaded in MyDGX, because other applications on the Spark may be using that memory.

### Reasoning

Models that can think show their reasoning with every API format:

| API | How to ask | What comes back |
|---|---|---|
| Chat Completions | `reasoning_effort` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`), `reasoning: {"effort", "enabled", "exclude"}`, `thinking: {"type": "enabled"}` or `enable_thinking` | `message.reasoning_content`; in streaming, `delta.reasoning_content` while the model thinks. |
| Responses | `reasoning: {"effort": "high"}` | A `reasoning` output item and `response.reasoning_*` streaming events. |
| Anthropic Messages | `thinking: {"type": "enabled", "budget_tokens": N}` | `thinking` content blocks. |

For llama.cpp, MyDGX turns the request into the chat template switch (`enable_thinking`, `thinking`, `reasoning_effort`). Without any of these parameters, the profile's **Reasoning off** setting is the default. If a model writes `<think>…</think>` inside the text, MyDGX moves it to `reasoning_content`. Ollama's `reasoning` field is also copied to `reasoning_content`. `reasoning.exclude: true` removes the reasoning from the answer. `budget_tokens` and `reasoning.max_tokens` only turn thinking on; llama.cpp has no per-request budget.

`/v1/models` reports `capabilities.reasoning` (the model can think) and `capabilities.reasoning_default` (it thinks without being asked).

### Model details

`GET /v1/models` and `GET /v1/models/{model_id}` add these fields to the OpenAI ones. Clients that do not know them ignore them and still see the model list.

| Field | Content |
|---|---|
| `description` | What the model is and what it is for, in plain text. |
| `architecture` | `modality` (for example `text+image->text`), `input_modalities` and `output_modalities`, in OpenRouter's format. |
| `supported_parameters` | Accepted chat parameters, with OpenRouter's names. Chat and vision models only. |
| `model_card` | `author`, `source`, `base_model`, `license`, `languages`, `specialties`, `parameters_b`, `active_parameters_b`, `parameters_estimated`, `quantization`, `native_context_length`, `size_gb`, `uncensored`, `uncensored_method`, `specialization`, `tool_calling`, `tool_calling_notes` and `training_data`. |

- `model_card` only holds what is known: a missing field means MyDGX does not have that fact.
- `specialization` and `training_data` are text in the request language; when the author does not publish the training data, the text says so. `tool_calling` tells whether the model supports tools; `capabilities.tools`, whether they are enabled in the loaded model. `description` repeats these facts for clients that only read that field.
- `context_length` is the context the model is loaded with; `model_card.native_context_length` is the maximum the file declares.
- `capabilities` and `architecture` describe the model as loaded. The description may mention vision even if the profile does not enable it.
- The language comes from `X-MyDGX-Language` or `Accept-Language`, else it is the Spark's. Models without a reviewed card show their author's Hugging Face text, in its original language.
- Local paths, internal addresses and the repositories of ComfyUI models and LoRAs added by the user are not published.

Client configuration (OpenCode, Claude Code, Open WebUI, OpenAI SDK) in
[Gateway clients](gateway-clientes.md).
