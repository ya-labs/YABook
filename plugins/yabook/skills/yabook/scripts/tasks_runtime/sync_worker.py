"""Fila local de sincronização do Tasks, sem chamadas ao agente."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

from background import launch
from memory_runtime.file_lock import file_lock

from .commands import SyncConflict, sync
from .store import atomic_write

DEBOUNCE = 3
RETRY_DELAYS = (5, 15, 30, 60, 120, 300)
REQUEST = "sync-pedido"
RESULT = "sync-resultado.json"
PENDING = "sync-pendente-desde"
OVERDUE_HOURS = 1


def _read(local, name):
    try:
        return (local / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def _synced(local):
    raw = _read(local, RESULT)
    result = json.loads(raw) if raw else {}
    return result.get("estado") == "sincronizado" and result.get("pedido") == _read(local, REQUEST)


def status(store):
    local = store.root / "local"
    request = _read(local, REQUEST)
    raw = _read(local, RESULT)
    result = json.loads(raw) if raw else {}
    return result.get("estado", "nao_verificado") if request == result.get("pedido", "") else "local"


def settle(store, request):
    """A sincronização manual também atende o pedido pendente lido antes dela."""
    if request:
        atomic_write(store.root / "local" / RESULT, json.dumps(dict(pedido=request, estado="sincronizado")))


def receive(store, cfg):
    """Integra o remoto antes de uma gravação automática; False quando não deu, e nada deve ser gravado."""
    if not cfg.get("repository") or cfg.get("sync_automatico") is False:
        from .capture import _pull
        return _pull(store)
    request = _read(store.root / "local", REQUEST)
    try:
        sync(store.root, repository=cfg["repository"], confidential=cfg.get("confidential"))
    except (OSError, ValueError):  # sem rede ou em conflito: a próxima conferência tenta de novo
        return False
    settle(store, request)
    return True


def overdue(store, hours=OVERDUE_HOURS):
    """Aviso quando alterações esperam sincronização além do limite; vazio quando está em dia."""
    state = status(store)
    if state not in ("local", "sincronizando", "revisao"):
        return ""
    try:
        waiting = (time.time() - float(_read(store.root / "local", PENDING))) / 3600
    except ValueError:
        return ""
    if waiting < hours:
        return ""
    files = json.loads(_read(store.root / "local", RESULT) or "{}").get("arquivos") or []
    reason = " Há um conflito para revisar%s." % (" em " + ", ".join(files) if files else "") if state == "revisao" else ""
    return ("Cards do Tasks sem sincronizar há %d h nesta máquina.%s Nada foi perdido; "
            "rode `$yabook task sync` para ver o motivo." % (waiting, reason))


def schedule(cfg, config_path=None):
    if not cfg.get("repository") or cfg.get("sync_automatico") is False:
        return False
    local = Path(cfg["root"]).expanduser() / "local"
    try:
        local.mkdir(exist_ok=True)
        if not _read(local, PENDING) or _synced(local):  # a espera conta do primeiro pedido não atendido
            atomic_write(local / PENDING, str(time.time()))
        atomic_write(local / REQUEST, uuid.uuid4().hex)
        script = Path(__file__).resolve().parents[1] / "yabook_tasks.py"
        command = [sys.executable, str(script)] + (["--config", str(config_path)] if config_path else [])
        launch(command + ["sync-background"], env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true"))
    except OSError:
        return False  # A gravação local já foi concluída; outra abertura pode retomar.
    return True


def _drain(store, local, repository, confidential=None, before=None):
    delay_index = 0
    while True:
        request = _read(local, REQUEST)
        raw = _read(local, RESULT)
        result = json.loads(raw) if raw else {}
        if not request or (request == result.get("pedido") and result["estado"] in ("sincronizado", "revisao")):
            return request
        time.sleep(DEBOUNCE)
        request = _read(local, REQUEST)

        def report(state, **details):
            atomic_write(local / RESULT, json.dumps(dict(pedido=request, estado=state, **details)))

        report("sincronizando")
        if before:  # o que entra no mesmo commit; falha aqui não impede o envio dos cards
            try:
                before()
            except Exception:
                pass
        try:
            sync(store.root, repository=repository, confidential=confidential)
        except SyncConflict as conflict:
            report("revisao", arquivos=conflict.files)
            return request
        except (OSError, ValueError):
            report("local")
            time.sleep(RETRY_DELAYS[delay_index])
            delay_index = min(delay_index + 1, len(RETRY_DELAYS) - 1)
        else:
            report("sincronizado")
            delay_index = 0


def work(store, repository, confidential=None, before=None):
    local = store.root / "local"
    while True:
        with (local / "sync-worker.lock").open("a+", encoding="utf-8") as stream:
            try:
                with file_lock(stream, blocking=False):
                    done = _drain(store, local, repository, confidential, before)
            except BlockingIOError:
                return
        # Cobre um pedido publicado enquanto o processo anterior soltava a trava.
        if _read(local, REQUEST) == done:
            return
