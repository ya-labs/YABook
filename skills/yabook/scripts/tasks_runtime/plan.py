"""Plano do dia e limite semanal de uso (#927), em `plano/<maquina>.jsonl`, somente acréscimo.

Cada máquina grava só o próprio arquivo, então o sync nunca gera conflito; vale o registro mais
recente entre todas. O Codex é lido das sessões locais; o Claude no aplicativo não tem fonte para
programas, e o agente registra o percentual que o aplicativo informa a ele.
"""
import datetime
import json
import os
from pathlib import Path

from . import rounds
from .events import _append, _machine
from .precommit_hook import find_terms

DIRECTORY = "plano"
PROVIDERS = ("claude", "codex")
MAX_ITEMS = 3
MAX_STOP = 160
WEEK_MINUTES = 10080
RECENT_TRANSCRIPTS = 8  # conversa antiga retomada muda a ordem dos arquivos; as mais recentes bastam


def _now():
    return datetime.datetime.now().astimezone()


def _record(store, machine, entry):
    entry = dict(ts=_now().isoformat(timespec="milliseconds"), **entry)
    with store.lock():
        _append(store.root / DIRECTORY / (_machine(machine) + ".jsonl"), entry)
    return entry


def _entries(store):
    """Registros válidos de todas as máquinas, do mais antigo para o mais recente."""
    found = []
    folder = store.root / DIRECTORY
    for path in folder.glob("*.jsonl") if folder.is_dir() else ():
        for line in rounds._lines(path, None):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            moment = rounds._moment(item.get("ts")) if isinstance(item, dict) else None
            if moment:
                found.append((moment, item))
    return [item for _, item in sorted(found, key=lambda pair: pair[0])]


def day(store, date):
    """Itens e ponto de parada do dia; None sem plano."""
    entry = next((e for e in reversed(_entries(store)) if e.get("tipo") == "dia" and e.get("data") == date), None)
    if not entry or not (entry.get("itens") or entry.get("parada")):
        return None
    tasks = {task["data"]["id"]: task["data"] for task in store.list()}
    done = set(store.column_ids("concluido")) | set(store.column_ids("arquivado"))
    items = [dict(id=key, numero=tasks[key].get("numero"), titulo=tasks[key].get("titulo"),
                  concluido=tasks[key].get("coluna") in done)
             for key in entry.get("itens") or [] if key in tasks]
    return dict(data=date, itens=items, parada=entry.get("parada") or "", ts=entry["ts"])


def set_day(store, machine, date, items=None, stop=None, clear=False):
    """Grava o dia; o campo não informado continua como está."""
    if items is None and stop is None and not clear:
        raise ValueError("Informe --item, --parada ou --limpar")
    current = None if clear else day(store, date)
    if items is None:
        items = [item["id"] for item in current["itens"]] if current else []
    else:
        items = list(dict.fromkeys(store.resolve(item) for item in items))
        for item in items:
            store.get(item)  # recusa card inexistente
    if len(items) > MAX_ITEMS:
        raise ValueError("O dia aceita até %d itens" % MAX_ITEMS)
    stop = (current["parada"] if current else "") if stop is None else " ".join(stop.split())
    if len(stop) > MAX_STOP:
        raise ValueError("O ponto de parada passa de %d caracteres" % MAX_STOP)
    if find_terms(stop, store.terms):
        raise ValueError("Ponto de parada com termo confidencial; reescreva")
    _record(store, machine, dict(tipo="dia", data=date, itens=items, parada=stop))
    return day(store, date)


def record_usage(store, machine, provider, used, renews):
    """Leitura semanal informada pelo aplicativo ao agente."""
    if provider not in PROVIDERS:
        raise ValueError("Informe --provedor: " + " ou ".join(PROVIDERS))
    if used is None or not 0 <= used <= 100:
        raise ValueError("Informe --usado entre 0 e 100")
    try:
        moment = datetime.datetime.fromisoformat((renews or "").strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Informe --renova como AAAA-MM-DD HH:MM") from None
    moment = moment.astimezone()  # sem deslocamento, vale o fuso desta máquina
    if not _now() < moment <= _now() + datetime.timedelta(days=8):
        raise ValueError("A renovação semanal precisa estar nos próximos 8 dias")
    _record(store, machine, dict(tipo="uso", provedor=provider, usado=used, renova=moment.isoformat(timespec="minutes")))
    return next(item for item in usage(store) if item["provedor"] == provider)


def _modified(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def _codex_usage():
    """Última leitura da janela semanal nas sessões locais do Codex."""
    latest = None
    paths = sorted(rounds._codex_transcripts().values(), key=_modified, reverse=True)[:RECENT_TRANSCRIPTS]
    for path in paths:
        for _, moment, payload in rounds._codex_events(path, {"token_count"}):
            limits = payload.get("rate_limits")
            if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
                continue  # outro limite do mesmo plano, como o de um modelo específico
            windows = [limits.get(name) for name in ("primary", "secondary")]
            window = next((w for w in windows if isinstance(w, dict) and w.get("window_minutes") == WEEK_MINUTES), None)
            if not window or window.get("used_percent") is None or not window.get("resets_at"):
                continue
            if latest is None or moment > latest[0]:
                renews = datetime.datetime.fromtimestamp(window["resets_at"], datetime.timezone.utc).astimezone()
                latest = (moment, window["used_percent"], renews)
            break  # os eventos vêm do mais recente para o mais antigo
    return latest


def usage(store, now=None):
    """Uso semanal por provedor. Sem fonte não há percentual, e depois da renovação o antigo é omitido."""
    now = now or _now()
    readings = {}
    for entry in _entries(store):
        if entry.get("tipo") == "uso" and entry.get("provedor") in PROVIDERS:
            renews = rounds._moment(entry.get("renova"))
            if renews and isinstance(entry.get("usado"), (int, float)):
                readings[entry["provedor"]] = (rounds._moment(entry["ts"]), entry["usado"], renews)
    local = _codex_usage()
    if local and ("codex" not in readings or local[0] > readings["codex"][0]):
        readings["codex"] = local
    result = []
    for provider in PROVIDERS:
        if provider not in readings:
            result.append(dict(provedor=provider, estado="sem_dados"))
            continue
        read, used, renews = readings[provider]
        item = dict(provedor=provider, estado="atual", lido=read.astimezone().isoformat(timespec="seconds"),
                    renova=renews.astimezone().isoformat(timespec="minutes"))
        if renews <= now:
            item["estado"] = "renovado"
        else:
            item.update(usado=used, resta=max(0, round(100 - used, 1)))
        result.append(item)
    return result


def overview(store, date):
    return dict(data=date, dia=day(store, date), uso=usage(store))
