# Gateway design decisions

This page records the rules behind the model gateway on `127.0.0.1:4000` that
cannot be recovered from the code alone. Changing any of them is a security
decision, not a refactor. How clients connect is described in
[Gateway clients](gateway-clientes.md).

## 1. The gateway only forwards published aliases

A request reaches a backend only when its `model` field names an alias that a
loaded profile, the managed assistant, ComfyUI or the resident Whisper/TTS
services publish. Any other name gets `404 model_not_found` and nothing is
forwarded. `GET /v1/models` is built from MyDGX's own records of what is
loaded, never by asking a runtime what it holds.

The reason is Ollama: it loads any installed model on demand. If the gateway
forwarded unknown names, or relayed Ollama's own model list, any client could
make the Spark load a model that does not fit next to the active profile and
push it out of memory. The gateway therefore exposes a strictly narrower surface
than the runtimes behind it: the subset that was deliberately loaded.

**Any change that forwards an unrecognised name, or proxies a runtime's own model
list on an inference route, reopens that hazard.** The `RoutingContainmentTests`
in `backend/test_gateway_ops.py` guard this rule on every named endpoint.

The admin-only `/upstream/{alias}/...` passthrough is the deliberate exception:
it reaches a published model's own server for debugging and requires the
gateway key even from localhost once one is configured.

Aliases are unique ignoring case. A request for `Qwen` reaches the alias
`qwen`, and responses and metrics use the published spelling. When two sources publish the same alias, the first one serves and the
other stays hidden. The conflict is written once to the gateway log and listed
in `alias_conflicts` in `GET /running`; rename one of the aliases to publish both.

## 2. Backends listen on loopback only

llama.cpp profiles, Ollama, LiteLLM, Whisper and TTS bind to `127.0.0.1`, so the
gateway is the only way in from the network. The restriction follows what a
caller can cause, not which runtime is trusted: a runtime that loads models on
demand must never be reachable without going through rule 1.

## 3. Authentication on the gateway and on the dashboard

On localhost no key is needed. To listen on the network the gateway requires
`GATEWAY_API_KEY`, and the dashboard requires `MYDGX_DASHBOARD_PASSWORD` or
`MYDGX_API_KEY`. The two are protected together because a key on inference alone
would be pointless if anyone on the network could load or stop profiles through
the management API.

The gateway checks the client's key and then builds a new request for the
backend. The client's `Authorization`, `x-api-key` and cookies are never relayed.

## 4. The routing key includes the task

Each alias has a task (`chat`, `embeddings`, `image-generation`, `asr`, `tts`,
`video-generation`, `reranking`, `redaction`), and each endpoint accepts only
some tasks. A request to the wrong endpoint is refused with
`400 capability_not_supported` before anything is forwarded: some runtimes
accept a chat request against an image model and never answer. The error names
the endpoint that serves the model in `message`, and lists every one in
`supported_endpoints`:

```json
{
  "error": {
    "message": "Model 'embedder' does not support this endpoint; use /v1/embeddings",
    "code": "capability_not_supported",
    "supported_endpoints": ["/v1/embeddings"]
  }
}
```

`/v1/models` keeps listing every alias with its `task`: the gateway cannot tell
which kind of client is asking, so hiding models by task would hide them from the
client that wants them.

## 5. Health is checked for the requested model only

A named request probes only the backend it is going to use; results are cached
for 5 seconds when healthy and 2 seconds when not. A backend that stopped
answering therefore does not delay requests for other models. `GET /v1/models`,
`/running` and `/metrics` still probe every route. The Anthropic Messages and
Responses paths also probe every route, because LiteLLM's configuration is built
from all healthy chat models.
