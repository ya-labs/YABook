"""Planejamento da semana e limites de uso por conta (#927), em `plano/<maquina>.jsonl`, somente acréscimo.

Cada máquina grava só o próprio arquivo, então o sync nunca gera conflito; vale o registro mais
recente entre todas: o dia inteiro em `dia`, a leitura da conta em `uso` e os limites em `limites`.
O Codex é lido das sessões locais; o Claude no aplicativo não tem fonte para programas, e o agente
registra o percentual que o aplicativo informa a ele.
"""
import datetime
import json
import os
import re

from . import rounds
from .events import _append, _machine
from .precommit_hook import find_terms

DIRECTORY = "plano"
ACCOUNTS = {"claude": "Claude pessoal", "claude-empresa": "Claude da empresa", "codex": "Codex"}
LIMITS = (75, 90)  # desenvolvimento e máximo, até a pessoa mudar
MAX_ITEMS = 3
MAX_TEXT = 160
FREE_ITEMS = 3
WEEK_MINUTES = 10080
RECENT_TRANSCRIPTS = 8  # conversa antiga retomada muda a ordem dos arquivos; as mais recentes bastam
CARD = re.compile(r"^(@\d+)\b[\s:—-]*(.*)$", re.S)


def _now():
    return datetime.datetime.now().astimezone()


def _record(store, machine, entry):
    entry = dict(ts=_now().isoformat(timespec="microseconds"), **entry)
    _append(store.root / DIRECTORY / (_machine(machine) + ".jsonl"), entry)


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


# Compromissos ----------------------------------------------------------------
def _days(store):
    return {e["data"]: e.get("itens") or [] for e in _entries(store) if e.get("tipo") == "dia" and e.get("data")}


def _text(store, value, field):
    value = " ".join((value or "").split())
    if not value:
        raise ValueError("Informe " + field)
    if len(value) > MAX_TEXT:
        raise ValueError("%s passa de %d caracteres" % (field, MAX_TEXT))
    if find_terms(value, store.terms):
        raise ValueError("%s com termo confidencial; reescreva" % field)
    return value


def _commitment(store, value):
    """Texto livre, ou `@n [texto]` ligado a um card."""
    value = _text(store, value, "--fazer")
    card = CARD.match(value)
    item = dict(texto=value, estado="pendente")
    if card:
        item.update(tarefa=store.get(store.resolve(card[1]))["data"]["id"], texto=card[2].strip())
    return item


def _fits(items, date):
    if len(items) > MAX_ITEMS:
        raise ValueError("O dia %s aceita até %d compromissos" % (date, MAX_ITEMS))


def _position(items, number):
    if not number or not 1 <= number <= len(items):
        raise ValueError("Informe o número do compromisso no dia, de 1 a %d" % len(items) if items
                         else "O dia não tem compromissos")
    return number - 1


def edit_day(store, machine, date, add=(), remove=None, clear=False):
    """Acrescenta ou tira compromissos de um dia, inclusive futuro."""
    if not add and remove is None and not clear:
        raise ValueError("Informe --fazer, --tirar ou --limpar")
    with store.lock():
        items = [] if clear else list(_days(store).get(date, []))
        if remove is not None:
            items.pop(_position(items, remove))
        items += [_commitment(store, value) for value in add]
        _fits(items, date)
        _record(store, machine, dict(tipo="dia", data=date, itens=items))
    return dict(data=date, itens=_shown(store, items))


def close_item(store, machine, date, number, state, reason=None, to=None):
    """Confirmação da pessoa: feito, não feito com motivo (e, se houver, novo dia) ou reabertura."""
    with store.lock():
        days = _days(store)
        items = list(days.get(date, []))
        index = _position(items, number)
        item = {k: v for k, v in items[index].items() if k not in ("motivo", "para")}
        if items[index].get("para"):
            raise ValueError("Este compromisso já foi para %s; altere naquele dia" % items[index]["para"])
        item["estado"] = state
        if state == "nao_feito":
            item["motivo"] = _text(store, reason, "--motivo")
            if to:
                if to <= date:
                    raise ValueError("O novo dia precisa ser depois de " + date)
                arriving = {k: v for k, v in item.items() if k in ("texto", "tarefa")}
                target = list(days.get(to, [])) + [dict(arriving, estado="pendente", de=date)]
                _fits(target, to)  # recusa antes de gravar qualquer um dos dois dias
                item["para"] = to
                _record(store, machine, dict(tipo="dia", data=to, itens=target))
        items[index] = item
        _record(store, machine, dict(tipo="dia", data=date, itens=items))
    return dict(data=date, itens=_shown(store, items))


def _shown(store, items, tasks=None):
    tasks = tasks if tasks is not None else {t["data"]["id"]: t["data"] for t in store.list()}
    shown = []
    for item in items:
        card = tasks.get(item.get("tarefa")) or {}
        shown.append(dict(item, texto=item.get("texto") or card.get("titulo") or item.get("tarefa", ""),
                          **({"numero": card["numero"]} if card.get("numero") else {})))
    return shown


def _situation(date, today, items):
    if date == today:
        return "hoje"
    if not items:
        return "livre"
    if date > today:
        return "planejado"
    return "a_fechar" if any(item["estado"] == "pendente" for item in items) else "fechado"


def week(store, activity, today):
    """Um bloco por dia. `activity` é a semana já capturada (`Board.week`); o que não é compromisso fica em Livre."""
    planned, tasks = _days(store), {t["data"]["id"]: t["data"] for t in store.list()}
    days = []
    for captured in activity["dias"]:
        date, items = captured["data"], planned.get(captured["data"], [])
        linked = {item.get("tarefa") for item in items}
        free = [dict(tarefa=t["tarefa"], titulo=t["titulo"], horas=round(t["horas"] + t["informado"], 6))
                for t in captured["tarefas"] if t["tarefa"] not in linked]
        free.sort(key=lambda t: -t["horas"])
        days.append(dict(data=date, situacao=_situation(date, today, items), itens=_shown(store, items, tasks),
                         livre=free[:FREE_ITEMS], livre_mais=max(0, len(free) - FREE_ITEMS)))
    return dict(inicio=activity["inicio"], hoje=today, contas=usage(store), dias=days)


# Uso e limites ---------------------------------------------------------------
def _account(value):
    if value not in ACCOUNTS:
        raise ValueError("Informe --conta: " + ", ".join(ACCOUNTS))
    return value


def record_usage(store, machine, account, used, renews):
    """Leitura semanal informada pelo aplicativo ao agente; sem `used`, guarda só a renovação."""
    _account(account)
    if used is not None and not 0 <= used <= 100:
        raise ValueError("Informe --usado entre 0 e 100")
    try:
        moment = datetime.datetime.fromisoformat((renews or "").strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Informe --renova como AAAA-MM-DD HH:MM") from None
    moment = moment.astimezone()  # sem deslocamento, vale o fuso desta máquina
    if not _now() < moment <= _now() + datetime.timedelta(days=8):
        raise ValueError("A renovação semanal precisa estar nos próximos 8 dias")
    entry = dict(tipo="uso", conta=account, renova=moment.isoformat(timespec="minutes"))
    if used is not None:
        entry["usado"] = used
    with store.lock():
        _record(store, machine, entry)
    return next(item for item in usage(store) if item["conta"] == account)


def set_limits(store, machine, account=None, develop=None, maximum=None):
    """Limites de uma conta ou, sem `account`, de todas. O não informado continua como está."""
    if develop is None and maximum is None:
        raise ValueError("Informe --desenvolver ou --maximo")
    accounts = [_account(account)] if account else list(ACCOUNTS)
    with store.lock():
        current, changes = _limits(_entries(store)), []
        for name in accounts:
            low = current[name][0] if develop is None else develop
            high = current[name][1] if maximum is None else maximum
            if not 0 < low < high <= 100:
                raise ValueError("O limite de desenvolvimento precisa ser menor que o máximo, entre 0 e 100")
            changes.append(dict(tipo="limites", conta=name, desenvolver=low, maximo=high))
        for change in changes:
            _record(store, machine, change)
    return dict(contas=usage(store))


def _limits(entries):
    limits = dict.fromkeys(ACCOUNTS, LIMITS)
    for entry in entries:
        if entry.get("tipo") == "limites" and entry.get("conta") in ACCOUNTS:
            limits[entry["conta"]] = (entry["desenvolver"], entry["maximo"])
    return limits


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
    """Uso semanal por conta. Sem fonte não há percentual, e depois da renovação o antigo é omitido."""
    now, entries = now or _now(), _entries(store)
    readings, renewals, limits = {}, {}, _limits(entries)
    for entry in entries:
        renews = rounds._moment(entry.get("renova")) if entry.get("tipo") == "uso" else None
        if not renews or entry.get("conta") not in ACCOUNTS:
            continue
        renewals[entry["conta"]] = renews
        if isinstance(entry.get("usado"), (int, float)):
            readings[entry["conta"]] = (rounds._moment(entry["ts"]), entry["usado"], renews)
    local = _codex_usage()
    if local and ("codex" not in readings or local[0] > readings["codex"][0]):
        readings["codex"], renewals["codex"] = local, local[2]
    result = []
    for account, name in ACCOUNTS.items():
        develop, maximum = limits[account]
        item = dict(conta=account, nome=name, estado="sem_dados", desenvolver=develop, maximo=maximum)
        if account in renewals and renewals[account] > now:
            item["renova"] = renewals[account].astimezone().isoformat(timespec="minutes")
        if account in readings:
            read, used, renews = readings[account]
            item.update(estado="renovado" if renews <= now else "atual",
                        lido=read.astimezone().isoformat(timespec="seconds"))
            if renews > now:
                item.update(usado=used, resta=max(0, round(100 - used, 1)))
                if used > develop:
                    item["aviso"] = "maximo" if used > maximum else "desenvolver"
        result.append(item)
    return result
