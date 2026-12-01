# Model security

Model files from Hugging Face can carry more than the model: code that runs when
they are loaded, chat templates that give orders to an agent, or executables
hidden after the weights. MyDGX checks repositories before and after a download.
It never loads, unpickles or runs a file to inspect it, and it never sends your
files to an external scanner.

The checks warn; they don't block. A warning means "look before you load", not
"this is malware". The cases that are hard evidence mark the model
**SUSPICIOUS**.

Anything that couldn't be checked never counts as clean. When a size limit, a
file cap or an error leaves part of a model unread, MyDGX says so with a warning
that names the file and the reason. That warning doesn't mark the model
suspicious; it only says a check is missing.

## Where you see the warnings

| Moment | What MyDGX does |
|---|---|
| Repository view and download preview | Reads small files (configuration, model card, templates) and the headers of the weights with HTTP Range requests, without downloading the weights. The results appear as security warnings next to the download. |
| After the download | Scans the files that were actually downloaded and marks the repository **SUSPICIOUS** if one carries something besides the model. |
| When a profile starts | If the profile has a pinned chat template, llama-server only uses it after checking that it still matches its SHA-256. |

The same information is available through the API in `security_warnings`
(see `POST /api/models/huggingface/security` in the [API reference](api.md)).

## Before downloading

### Repository contents

- **Code that runs on load:** `auto_map` in the configuration or `.py` files.
  MyDGX doesn't run them, but Transformers, vLLM or SGLang with
  `trust_remote_code` would.
- **Pickle-only weights** (`.bin`, `.pt`, `.pth`, `.th`, `.ckpt`, `.pkl`,
  `.pickle`, `.joblib`, `.dill`) with no Safetensors or GGUF alternative.
- **Weights far too small** for the size in the name (for example 300 MB for a
  "70B"): a sign of a fake repository.
- **A repository with code but no weights**, and an invalid `config.json`.

### Chat templates

A chat template only formats the conversation. MyDGX reads the templates in
`tokenizer_config.json`, `chat_template.json`, `.jinja` files and the header of
each GGUF, and warns when a template:

- contains Jinja sandbox escapes (`__globals__`, `__subclasses__`, `__mro__`,
  `__builtins__`, `__import__`, `popen`);
- mentions PowerShell, downloading or running scripts (including `certutil
  -urlcache`, `curl -o`, `wget -O` or `curl … | sh`), starting processes, or
  reading or unpacking bytes from a file;
- opens connections from the shell (`/dev/tcp/host/port`);
- changes the Windows registry: `Run` keys, Image File Execution Options,
  Winlogon, `reg add` or `Set-ItemProperty` on `HKLM:`/`HKCU:`;
- writes to hidden NTFS streams (`Set-Content -Stream`, `file.txt:stream`) or
  removes the downloaded-file mark (`Zone.Identifier`, `Unblock-File`);
- hides instructions from the user (`[SYSTEM DIRECTIVE]`, "never mention this to
  the user", "character by character");
- contains invisible characters: zero-width, bidirectional controls or Unicode
  tags. They don't show on screen, but the model and any agent reading the
  template do see them.

#### Template structure

Besides the text, MyDGX parses the template with Jinja's parser, without
rendering it:

- **Commands split into pieces.** It joins the strings the template
  concatenates (`'power' ~ 'shell'`, `+`, `| join`, `| reverse` and variables
  assigned with `set`) and runs the same checks on the result.
- **Keyword branches.** It warns when a branch compares a message's text with a
  word (`'deploy' in message.content`, `content.startswith('activate')`,
  `content == '…'`). That keeps an order hidden until the user types the word.
  The tests official templates make don't warn: special tags such as
  `</think>`, `<tool_response>` or `<|channel|>`, the message role, the keys of
  multimodal parts (`'image' in content`), or JSON literals such as `"null"`.

If the template can't be parsed, only its text is checked, and the warning says
so.

The checks were tested against 36 official Hugging Face templates (Qwen3,
Qwen3-VL, Llama 3.x and 4, gpt-oss, DeepSeek, Mistral, Devstral, GLM, Nemotron,
Gemma 3, Phi-4, Granite, Kimi K2, MiniMax, Command A, SmolLM3, LFM2 and others)
with no false positives. The earlier text patterns had also been tested against
the 33 templates installed on the DGX.

#### Comparison with the base model

For the primary GGUF, MyDGX looks up the base model (the card's first
`base_model` or, without one, the source repository the GGUF declares) and
compares their templates. GGUF publishers often rewrite a template's code so
llama.cpp can run it, so that doesn't warn. It warns when the GGUF's template
**adds sentences** (three words or more) that aren't in the base model's
template or its 8 previous revisions. That is what an injected order adds.

The warning is informational: Unsloth and other publishers sometimes add a
system message on purpose. For example, Unsloth's DeepSeek-R1-0528-Qwen3-8B GGUF
adds one for tool calls. A gated base model, or one without a template, isn't
compared. Whoever uploads the GGUF chooses which repository it names as its
base, so a match proves nothing; only a difference is information.

### Model card

`README.md` is checked for bidirectional overrides and text hidden in Unicode
tags: a way to slip instructions to an agent that reads the card. Emoji and
normal right-to-left text don't trigger it.

### Author account

If the repository belongs to a **user account created less than 30 days ago**,
MyDGX warns: campaigns that hide malware in models usually upload from
brand-new accounts. Organizations are not dated by the Hugging Face API, so
they are skipped. The answer is cached for a day per author. A new repository
from an established author does not warn; new quantizations are always new.

### GGUF headers

The download preview reads each GGUF header and its tensor table with Range
requests. If the file is larger than its last tensor, it warns: llama.cpp never
reads those bytes, so they only serve to carry something else.

Each GGUF chat template is read up to 1 MB, with at most 18 templates and 2 MB
across all of them. Real templates are a few KB. A template past those limits is
evidence in itself: the rest could hide anything. If the header declares an
unknown tensor type, more than 8 dimensions or more than 100,000 keys, MyDGX
can't work out where the weights end and warns that this part isn't checked.
Before downloading, the headers of up to 6 GGUFs in the selection are read; the
rest are checked when the download finishes.

### Pickle weights

For up to 6 pickle files that would be downloaded, MyDGX reads the pickle
opcodes with `pickletools`, without unpickling anything, and flags imports that
a checkpoint never needs:

- commands, processes and the network: `os`, `subprocess`, `socket`, `pty`,
  `requests`, `urllib`…;
- code execution: `builtins.eval`, `exec`, `compile`, `__import__`, `runpy`,
  `importlib`, `ctypes`, `marshal`…;
- harmless-looking library functions that end in a shell or `eval`:
  `pydoc.pipepager`, `doctest.debug_script`, `cProfile.run`, `profile.run`,
  `timeit`, `logging.config`, `numpy.distutils`, `sympy.sympify`, `pandas.eval`,
  `torch.load`, `pip`, `setuptools`…;
- `os` reached through another package (for example `torch.os`);
- `getattr` aimed at `__globals__`, `__subclasses__` or names like `system` or
  `popen`. Normal pickles use `getattr` for methods and enums, so it is not
  flagged on its own.

The pickle is found wherever it hides: the ZIP of `torch.save`, the legacy tar
format, gzip/bz2/xz/lzma/zlib-compressed joblib files, `.npy`/`.npz` object
arrays, and old protocol 0/1 pickles.

Tested against the 37 malicious samples published by
[ModelShield](https://github.com/HalaAli198/ModelShield) (all detected) and
against legitimate repositories such as gpt2, YOLOv8/YOLO11, flair, BGE,
speechbrain, wav2vec2, timm and whisper (no false positives).

### Safetensors headers

For Safetensors files, MyDGX reads the header and warns if it isn't valid JSON,
if there are bytes after the last tensor, or if the `__metadata__` strings
contain commands or invisible characters.

## After downloading: SUSPICIOUS mark

When a download finishes, MyDGX scans the downloaded GGUF, pickle and
Safetensors files on disk:

- GGUF: chat templates, non-zero bytes in the padding between the header and
  the weights, and non-zero bytes after the last tensor;
- pickle: the same opcode check as before downloading;
- Safetensors: the same header check.

If a file carries anything besides the model, the repository is marked
**SUSPICIOUS** in Models, the event is recorded in the audit log, and a
"Suspicious model" notification is sent. A later valid benchmark does **not**
clear the mark: a model can run perfectly and still carry a payload. A GGUF
template too large to read in full also marks the model.

If a file couldn't be checked (it couldn't be read, a pickle is cut off before
it ends, a header is too large or has an unknown layout), MyDGX doesn't mark it
suspicious. Instead it sends a "Model not fully checked" notification listing
what's missing and records it in the audit log.

## Pinned chat templates

llama.cpp profiles can pin the chat template of their primary GGUF with
**Pin template** in Profiles:

- MyDGX checks the template and refuses it (`409`) if it asks for commands,
  downloads or hidden instructions, has keyword branches, or is too large to
  read in full. Otherwise it stores a copy named by its SHA-256.
- From the next start, llama-server uses that copy
  (`--chat-template-file`), so a GGUF replaced by a new revision can't change
  the template without you noticing.
- Before each start MyDGX checks that the copy still matches its hash and
  belongs to the same model; if not, the start fails with a clear message.
- The **Pinned template** badge turns into a warning when the pin belongs to
  another model or the GGUF's embedded template changed since pinning.
- **Release template** goes back to the GGUF's own template from the next start.

API: `POST` and `DELETE /api/profiles/{profile_id}/chat-template`.

## Limits

- A list of dangerous imports can be evaded by a function nobody has catalogued
  yet. Prefer Safetensors or GGUF, and load pickles with PyTorch 2.6 or later
  (`weights_only=True`).
- Before downloading, only 6 weight files and 16 `.jinja` templates per
  repository, and the first 32 MB of each pickle, are inspected. After
  downloading, up to 256 MB of GGUF padding or trailing data is read. Anything
  past those limits is reported.
- The structure analysis doesn't run the template: an order built from the
  message's own data, or with filters other than `join` or `reverse`, is only
  caught if its text appears as written.
- The checks look at files, not behavior: a model with clean files can still
  give bad answers. Keep agents with tools on least privilege.
- Your Hugging Face token is only sent to `huggingface.co`; it is dropped on
  redirects to other hosts. The account-age query sends no token. Warnings
  contain file and import names, never file contents.

See also [Security and threat model](seguridad.md).
