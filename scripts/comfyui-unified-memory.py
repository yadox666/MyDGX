#!/usr/bin/env python3
"""Make ComfyUI's get_free_memory() see GB10's unified memory pool.

On GB10 the GPU and the CPU share one memory pool. torch.cuda.mem_get_info()
under-reports what is free when another CUDA process (a llama.cpp model loaded
by MyDGX) is resident, so ComfyUI offloads weights it could keep and samples
several times slower. The host's available memory is the real free figure there.

Usage: comfyui-unified-memory.py PATH/comfy/model_management.py
Exit codes: 0 patched or already patched, 2 the code no longer has the expected
shape (the file is left untouched).
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

MARKER = "# mydgx:unified-memory"
ANCHOR = "            mem_free_cuda, _ = torch.cuda.mem_get_info(dev)\n"
CALL = f"            mem_free_cuda = _mydgx_unified_free(dev, mem_free_cuda)  {MARKER}\n"
HELPER = f'''

def _mydgx_unified_free(dev, cuda_free):  {MARKER}
    """GB10 shares one pool with the host: what the host can still give is what is free."""
    try:
        if "GB10" not in torch.cuda.get_device_name(dev):
            return cuda_free
        return max(cuda_free, comfy.system_memory.virtual_memory_available())
    except Exception:
        return cuda_free
'''


def patch(source: str) -> str | None:
    if MARKER in source:
        return source
    start = source.find("def get_free_memory(")
    if start < 0 or "comfy.system_memory" not in source:
        return None
    end = source.find("\ndef ", start + 1)
    body = source[start:end if end >= 0 else len(source)]
    if body.count(ANCHOR) != 1:
        return None
    patched_body = body.replace(ANCHOR, ANCHOR + CALL)
    return source[:start] + patched_body + source[start + len(body):].rstrip("\n") + "\n" + HELPER


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: comfyui-unified-memory.py PATH/comfy/model_management.py", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    source = path.read_text(encoding="utf-8")
    patched = patch(source)
    if patched is None:
        print(f"{path}: get_free_memory() has an unexpected shape; not patched", file=sys.stderr)
        return 2
    if patched == source:
        return 0
    compile(patched, str(path), "exec")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        temporary.write(patched)
    os.chmod(temporary.name, path.stat().st_mode & 0o777)
    os.replace(temporary.name, path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
