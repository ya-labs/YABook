#!/usr/bin/env python3
"""Hook único dos plugins separados: chama a base e só as partes instaladas.

Cada parte tem um `hook_<parte>.py` com as funções dos eventos que usa. Falha de uma parte fica no registro local e
não atrapalha as outras nem a conversa. Com o plugin completo ligado, não faz nada.
"""
import hashlib
import importlib
import json
import os
import sys
import time
from pathlib import Path

import partes

EVENTS = dict(SessionStart="inicio", UserPromptSubmit="pedido", PreToolUse="antes", PostToolUse="depois", Stop="fim",
              PostToolUseFailure="falha")


def config_path():
    return Path(os.environ.get("YABOOK_CONFIG") or Path.home() / ".config/yabook/config.json").expanduser()


def record_stats(event, characters, **details):
    """Custo por parte e evento, no mesmo registro local do plugin completo; nunca o conteúdo."""
    path = config_path().parent / "hook-stats.jsonl"
    try:
        if path.exists() and path.stat().st_size > 2_000_000:
            path.replace(path.with_suffix(".jsonl.1"))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), event=event, chars=characters,
                                         host="claude", **details), ensure_ascii=False) + "\n")
    except OSError:  # sem pasta de configuração não há onde medir
        pass


def spawn_background(*_args, **_options):
    """A repetição do Size em segundo plano ainda é do plugin completo; quem chama já informa a falha."""
    raise OSError("sem repetição em segundo plano nos plugins separados")


def run(event):
    """Textos da base e das partes para um evento, na ordem base e depois partes."""
    function = EVENTS.get(event.get("hook_event_name"))
    if not function or partes.complete_active():
        return ""
    cfg, texts = partes._read(config_path()), []
    event = dict(event, sessao=hashlib.sha256(str(event.get("session_id") or "").encode()).hexdigest())
    for part in ("base", *partes.installed()):
        started, details, text = time.perf_counter(), {}, ""
        try:
            handler = getattr(importlib.import_module("hook_" + part.replace("-", "_")), function, None)
            if not handler:
                continue
            text = handler(event, cfg) or ""
        except Exception as error:
            details = dict(result="erro", error=type(error).__name__ + ": " + str(error)[:160])
        record_stats(event["hook_event_name"], len(text), plugin="yabook-" + part,
                     ms=round((time.perf_counter() - started) * 1000, 1), **details)
        if text:
            texts.append(text)
    return "\n".join(texts)


def main():
    try:
        from stdio_utf8 import utf8_stdio
        utf8_stdio()
        event = json.loads(sys.stdin.read() or "{}")
        from memory_runtime import file_lock as locking
        locking.default_wait = 5  # segundos pela trava dos dados; depois o hook segue sem gravar (#979)
        if text := run(event):
            print(json.dumps(dict(hookSpecificOutput=dict(hookEventName=event["hook_event_name"], additionalContext=text)),
                             ensure_ascii=False))
    except Exception as error:  # o hook nunca impede nada
        print("YABook hook: " + type(error).__name__, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
