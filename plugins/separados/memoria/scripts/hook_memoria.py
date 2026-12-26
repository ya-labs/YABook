"""Eventos da parte Memória: os mesmos do plugin yabook-memoria, chamados pela base."""
from pathlib import Path

import memoria_hook
from hook_base import LAUNCHER


def _project(event):
    return Path(event.get("cwd") or ".")


def inicio(event, cfg):
    text = memoria_hook.start(event, cfg, _project(event)) or ""
    return text.replace('python3 "%s"' % (memoria_hook.HERE / "yabook_memory.py"), LAUNCHER + " memoria")


def fim(event, cfg):
    memoria_hook.stop(event, cfg, _project(event))


def falha(event, cfg):
    result = memoria_hook.failure(event, cfg, _project(event))
    return result[0] if isinstance(result, tuple) else result
