"""Envio da memória em segundo plano: o hook só agenda; commit e push rodam em processo próprio (#817)."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

from background import launch

from .core import Vault, read_json, write_json
from .file_lock import file_lock
from .gitstore import (CONFLICT, adopt_remote, has_remote, lost_remote, publish, remote_url, settle,
                       waits_for_person)

RETRY_DELAYS = (5, 15, 30, 60)  # esgotadas, o envio fica pendente até o próximo agendamento
REQUEST = "publish-pedido"
RESULT = "publish-resultado.json"
DONE = ("published", "unchanged", "local_only")


def _read(local, name):
    try:
        return (local / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def pending(vault):
    """Publicação ainda não enviada: a automática e qualquer uma já com commit; a manual sem commit segue com a pessoa."""
    path = vault.local / "publication.json"
    try:
        receipt = read_json(path) if path.exists() else None
    except (OSError, ValueError):
        return None
    return receipt if receipt and (receipt.get("automatic") or receipt.get("commit")) else None


def _result(vault):
    try:
        return json.loads(_read(vault.local, RESULT) or "{}")
    except ValueError:
        return {}


def notice(vault, status):
    """O que dizer sobre um envio parado: a causa e o que resolve."""
    if status == "conflict":
        return " ".join(filter(None, (CONFLICT, _result(vault).get("copia"))))
    return _result(vault).get("error") or "O envio segue pendente e será tentado de novo; `publish` tenta agora."


def opening(vault, status):
    """Aviso do início da conversa sobre o envio; vazio quando não há o que dizer."""
    if status in (None, "agendado"):
        return lost_remote(vault) or ""
    return "Envio da memória parado (%s); a memória local está atualizada. %s" % (status, notice(vault, status))


def last_failure(vault):
    """Motivo da última tentativa que não enviou, enquanto a publicação segue pendente."""
    status = _result(vault).get("status")
    return status if pending(vault) and status and status not in DONE else None


def schedule(root, config_path=None):
    """Pede o envio e inicia o processo; devolve None sem publicação pendente, senão a última falha ou 'agendado'."""
    vault = Vault(root)
    adopt_remote(vault)
    receipt = pending(vault)
    if not receipt:
        return None
    if receipt.get("commit") and not has_remote(vault):
        try:
            with vault.writing(timeout=5):  # roda no hook, que tem prazo; com outra gravação em curso, fica para a próxima vez
                publish(vault)  # sem remoto o commit já conclui: nem processo de envio, nem aviso
        except (OSError, ValueError):
            pass
        return None
    if receipt.get("commit") and waits_for_person(vault):
        return None  # modo manual: o primeiro envio é da pessoa, com `publish`
    failure = last_failure(vault)
    if failure == "refused" and _result(vault).get("url") == remote_url(vault) and not _result(vault).get("publico"):
        return failure  # o destino recusado é o mesmo: tentar de novo não muda nada; já o público pode voltar a ser privado
    try:
        (vault.local / REQUEST).write_text(uuid.uuid4().hex, encoding="utf-8")
        script = Path(__file__).resolve().parents[1] / "yabook_memory.py"
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true")
        if config_path:
            env["YABOOK_CONFIG"] = str(config_path)
        launch([sys.executable, str(script), "--root", str(vault.root), "publish-background"], env=env)
    except OSError:
        return failure or "failed"  # a publicação continua pendente; o próximo hook agenda de novo
    return failure or "agendado"


def _send(vault):
    if not pending(vault):
        return dict(status="unchanged")
    try:
        # Commit, push e, com o remoto à frente, rebase e novo push; conflito deixa a base local como estava.
        result = settle(vault) or dict(status="unchanged")
    except (OSError, ValueError) as error:
        result = dict(status="failed", error=str(error)[:300])
    reconcile = (result.get("reconcile") or {}).get("status")
    if reconcile == "conflict":
        result["status"] = "conflict"
    return result


def _drain(vault):
    local, attempt = vault.local, 0
    while True:
        request = _read(local, REQUEST)
        result = _send(vault)
        write_json(local / RESULT, dict(pedido=request, status=result["status"], url=remote_url(vault), publico=result.get("publico"),
                                         copia=(result.get("reconcile") or {}).get("copia"),
                                         error=result.get("error") or result.get("motivo") or result.get("reason"),
                                         em=time.time()))
        if result["status"] in DONE:
            if _read(local, REQUEST) == request:
                return request
            continue
        if result["status"] in ("conflict", "refused") or attempt >= len(RETRY_DELAYS):
            return request
        time.sleep(RETRY_DELAYS[attempt])
        attempt += 1


def work(root):
    vault = Vault(root)
    local = vault.local
    local.mkdir(parents=True, exist_ok=True)
    while True:
        with (local / "publish-worker.lock").open("a+", encoding="utf-8") as stream:
            try:
                with file_lock(stream, blocking=False):
                    done = _drain(vault)
            except BlockingIOError:
                return  # outro processo já está enviando e lê o pedido novo antes de sair
        # Cobre um pedido gravado enquanto este processo soltava a trava.
        if _read(local, REQUEST) == done:
            return
