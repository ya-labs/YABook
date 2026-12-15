"""Fila local de sincronização do Tasks, sem chamadas ao agente."""
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from memory_runtime.file_lock import file_lock

from .commands import SyncConflict, sync
from .store import atomic_write

DEBOUNCE = 3
RETRY_DELAYS = (5, 15, 30, 60, 120, 300)
REQUEST = "sync-pedido"
RESULT = "sync-resultado.json"


def _read(local, name):
    try:
        return (local / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def status(store):
    local = store.root / "local"
    request = _read(local, REQUEST)
    raw = _read(local, RESULT)
    result = json.loads(raw) if raw else {}
    return result.get("estado", "nao_verificado") if request == result.get("pedido", "") else "local"


def schedule(cfg, config_path=None):
    if not cfg.get("repository") or cfg.get("sync_automatico") is False:
        return False
    local = Path(cfg["root"]).expanduser() / "local"
    try:
        local.mkdir(exist_ok=True)
        atomic_write(local / REQUEST, uuid.uuid4().hex)
        script = Path(__file__).resolve().parents[1] / "yabook_tasks.py"
        command = [sys.executable, str(script)] + (["--config", str(config_path)] if config_path else [])
        subprocess.Popen(command + ["sync-background"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True,
                         env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true"))
    except OSError:
        return False  # A gravação local já foi concluída; outra abertura pode retomar.
    return True


def _drain(store, local, repository, confidential=None):
    delay_index = 0
    while True:
        request = _read(local, REQUEST)
        raw = _read(local, RESULT)
        result = json.loads(raw) if raw else {}
        if not request or (request == result.get("pedido") and result["estado"] in ("sincronizado", "revisao")):
            return request
        time.sleep(DEBOUNCE)
        request = _read(local, REQUEST)

        def report(state):
            atomic_write(local / RESULT, json.dumps(dict(pedido=request, estado=state)))

        report("sincronizando")
        try:
            sync(store.root, repository=repository, confidential=confidential)
        except SyncConflict:
            report("revisao")
            return request
        except (OSError, ValueError):
            report("local")
            time.sleep(RETRY_DELAYS[delay_index])
            delay_index = min(delay_index + 1, len(RETRY_DELAYS) - 1)
        else:
            report("sincronizado")
            delay_index = 0


def work(store, repository, confidential=None):
    local = store.root / "local"
    while True:
        with (local / "sync-worker.lock").open("a+", encoding="utf-8") as stream:
            try:
                with file_lock(stream, blocking=False):
                    done = _drain(store, local, repository, confidential)
            except BlockingIOError:
                return
        # Cobre um pedido publicado enquanto o processo anterior soltava a trava.
        if _read(local, REQUEST) == done:
            return
