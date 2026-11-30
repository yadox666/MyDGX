# Model security

Model files from Hugging Face can carry more than the model: code that runs when
they are loaded, chat templates that give orders to an agent, or executables
hidden after the weights. MyDGX checks repositories before and after a download.
It never loads, unpickles or runs a file to inspect it, and it never sends your
files to an external scanner.

The checks warn; they don't block. A warning means "look before you load", not
"this is malware". The cases that are hard evidence mark the model
**SUSPICIOUS**.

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
- mentions PowerShell, downloading or running scripts, starting processes, or
  reading or unpacking bytes from a file;
- hides instructions from the user (`[SYSTEM DIRECTIVE]`, "never mention this to
  the user", "character by character");
- contains invisible characters: zero-width, bidirectional controls or Unicode
  tags. They don't show on screen, but the model and any agent reading the
  template do see them.

These patterns were checked against the real templates installed on the DGX
(33 templates, no false positives), including the official Qwen tool-calling
template.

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
clear the mark: a model can run perfectly and still carry a payload.

## Pinned chat templates

llama.cpp profiles can pin the chat template of their primary GGUF with
**Pin template** in Profiles:

- MyDGX checks the template, refuses it (`409`) if it asks for commands,
  downloads or hidden instructions, and stores a copy named by its SHA-256.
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
- Before downloading, only 6 weight files per repository and the first 32 MB of
  each pickle are inspected. After downloading, up to 256 MB of GGUF padding or
  trailing data is read.
- The checks look at files, not behavior: a model with clean files can still
  give bad answers. Keep agents with tools on least privilege.
- Your Hugging Face token is only sent to `huggingface.co`; it is dropped on
  redirects to other hosts. The account-age query sends no token. Warnings
  contain file and import names, never file contents.

See also [Security and threat model](seguridad.md).
