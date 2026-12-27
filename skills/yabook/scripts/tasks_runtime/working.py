"""O que está trabalhando agora neste computador e quantos agentes ainda cabem.

Só coleta e faz a conta: não abre, não para e não limita nada. Serve o `yabook_estado.py` e a tela Fila de trabalhos.
Fontes: as pastas de fila, os turnos abertos do Tasks, a memória livre e a última leitura das janelas de uso.

Opções em `tasks.estado` do config, todas opcionais:
  filas          outras pastas de fila, além da do contrato (`tasks.fila`); aceita `situacao.json` (contrato) ou `painel.json`
  gb_por_agente  memória contada para cada agente novo
  gb_reserva     memória que fica livre
  uso_max        percentual da janela a partir do qual não cabe mais nenhum
  ligado         false desliga o comando e o bloco da tela
"""
import ctypes
import datetime
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

from chat_title import chat_titles, plain_title

from . import accounts, rounds, work_queue

GB_PER_AGENT = 0.5  # medido em 24/12/2026 com 27 sessões: de 0,2 a 0,5 GB cada; rodando testes, até 1,2 GB
GB_RESERVE = 1.8
USAGE_LIMIT = 100
OLD_READING = 30 * 60  # segundos; leitura de uso mais velha que isso mostra a idade
WINDOWS = (("five_hour", "5 horas"), ("seven_day", "semana"))
SHOWN = 12  # agentes no texto; o JSON traz todos


def options(cfg=None):
    raw = (cfg or {}).get("estado")
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ValueError("tasks.estado precisa ser um objeto com as opções")
    found = dict(gb_por_agente=GB_PER_AGENT, gb_reserva=GB_RESERVE, uso_max=USAGE_LIMIT)
    for key in found:
        value = raw.get(key, found[key])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or (value == 0 and key != "gb_reserva"):
            raise ValueError("tasks.estado.%s precisa ser um número maior que zero" % key)
        found[key] = value
    folders = raw.get("filas", [])
    if not (isinstance(folders, list) and all(isinstance(item, str) for item in folders)):
        raise ValueError("tasks.estado.filas precisa ser uma lista de pastas")
    # A do contrato vem primeiro; repetida na lista, conta uma vez.
    return dict(found, ligado=raw.get("ligado", True) is not False,
                filas=list(dict.fromkeys([work_queue.folder(cfg), *(Path(item).expanduser() for item in folders)])))


def free_memory():
    """GB livres, ou None quando o sistema não informa."""
    try:
        if sys.platform == "win32":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in ("total", "free", "page", "page_free", "virtual", "virtual_free", "extended")]
            status = Status()
            status.length = ctypes.sizeof(status)
            return status.free / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        return next(int(line.split()[1]) / 2 ** 20 for line in lines if line.startswith("MemAvailable:"))
    except (OSError, ValueError, StopIteration):
        return None


def _epoch(value):
    if isinstance(value, bool) or value is None:
        return None
    return float(value) if isinstance(value, (int, float)) else accounts._epoch(value) if isinstance(value, str) else None


def _table(value):
    """Os arquivos da fila são de outro programa: um campo com outro formato conta como vazio."""
    return value if isinstance(value, dict) else {}


def _number_or_none(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _minutes(value, now):
    moment = _epoch(value)
    return max(0, int((now - moment) // 60)) if moment else None


# Filas -----------------------------------------------------------------------
def _contract(folder, now):
    data = work_queue.overview(folder)
    jobs = [job for job in data["trabalhos"] if job.get("situacao") == "rodando"]
    agents = [dict(titulo=str(job.get("titulo") or job["id"]), etapa=str(job.get("etapa") or "") or None, minutos=_minutes(job.get("desde"), now),
                   sinal_min=_minutes(job.get("sinal"), now), conversa=job.get("conversa"), origem="fila", trabalho=job["id"]) for job in jobs]
    return dict(programa=data["programa"], gravada=str(data.get("gravada") or ""), vagas=data.get("vagas"),
                situacoes=dict(Counter(job.get("situacao") for job in data["trabalhos"])), uso=_table(data.get("uso"))), agents


def _panel(folder):
    """`painel.json` de uma fila que ainda não publica o contrato. Os nomes vêm do `itens.json` ao lado, quando existe."""
    data = work_queue._read(folder / "painel.json")
    if data is None:
        return dict(programa="sem sinal", situacoes={}, uso={}), []
    try:
        items = json.loads((folder / "itens.json").read_text(encoding="utf-8"))
        titles = {str(item["id"]): str(item.get("titulo") or item["id"]) for item in items}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        titles = {}
    agents = []
    for name, live in _table(data.get("vivos")).items():
        live = _table(live)
        # "x-revisao" é a etapa "revisao" do trabalho "x"; vale o nome mais longo que serve.
        job = max((key for key in titles if name == key or name.startswith(key + "-")), key=len, default=name)
        agents.append(dict(titulo=titles.get(job, job), etapa=name[len(job) + 1:] or None, minutos=_number_or_none(live.get("min")),
                           sinal_min=int((_number_or_none(live.get("sinal_seg")) or 0) // 60), conversa=None, origem="fila", trabalho=job))
    silent = work_queue._age(data.get("h")) > work_queue.SILENCE_SECONDS
    return dict(programa="sem sinal" if silent else "ligado", gravada=str(data.get("h") or ""),
                situacoes=dict(Counter(map(str, _table(data.get("itens")).values()))), uso=_table(data.get("uso"))), agents


def queues(opts, now):
    """([fila], [agente]). De um programa sem sinal ou desligado não se conta ninguém como trabalhando."""
    found, agents = [], []
    for folder in opts["filas"]:
        if (folder / "situacao.json").is_file():
            queue, working = _contract(folder, now)
            for agent in working:
                agent["na_tela"] = folder == opts["filas"][0]  # a tela Fila já mostra estes em Rodando
        elif (folder / "painel.json").is_file():
            queue, working = _panel(folder)
        elif folder != opts["filas"][0]:  # citada na configuração: a falta aparece
            queue, working = dict(programa="ausente", situacoes={}, uso={}), []
        else:
            continue
        found.append(dict(queue, nome=folder.name))
        agents += [dict(agent, fila=folder.name) for agent in working] if queue["programa"] == "ligado" else []
    return found, agents


def marks(cfg=None):
    """Muda quando uma fila fora do contrato grava ou para de gravar; o contrato já tem a própria marca."""
    found = []
    try:
        opts = options(cfg)
    except ValueError:
        return found
    for folder in opts["filas"] if opts["ligado"] else ():
        for name in ("situacao.json", "painel.json"):
            try:
                stat = (folder / name).stat()
            except OSError:
                continue
            found.append((str(folder), name, stat.st_mtime_ns, time.time() - stat.st_mtime > work_queue.SILENCE_SECONDS))
    return found


# Conversas -------------------------------------------------------------------
def chats(store, machine, now):
    from . import conversations
    moment = datetime.datetime.fromtimestamp(now).astimezone()
    found = []
    for conversation, turn in rounds.running(store, moment, conversations._files(), machine).items():
        try:
            data = store.get(turn["tarefa"])["data"] if turn.get("tarefa") else {}
        except (KeyError, ValueError, OSError):
            data = {}
        title = "@%s %s" % (data["numero"], data["titulo"]) if data.get("numero") else data.get("titulo")
        if not title:
            names = chat_titles(turn.get("transcricao")) if turn.get("agente", "claude") == "claude" else {}
            title = plain_title(names.get("custom") or names.get("ai"))
        found.append(dict(titulo=title or "Conversa sem tarefa", etapa=None, minutos=_minutes(turn["desde"], now), sinal_min=None,
                          conversa=conversation, origem=turn.get("agente") or "claude"))
        found += [dict(titulo=item["descricao"] or "Agente aberto pela conversa", etapa=None, minutos=_minutes(item["desde"], now),
                       sinal_min=None, conversa=None, origem="subagente") for item in turn["subagentes"]]
    return found


# Uso e conta -----------------------------------------------------------------
def usage(readings, now):
    """Leitura mais nova de cada janela. Depois da renovação, o percentual antigo não vale mais."""
    reading = accounts.claude_reading()
    if reading:
        at, _, entry = reading
        short = entry.get("curta") or {}
        readings = [*readings, (dict(five_hour=dict(pct=short.get("usado"), renova=short.get("renova")),
                                     seven_day=dict(pct=entry.get("usado"), renova=entry.get("renova"))), at)]
    result = {}
    for name, _ in WINDOWS:
        known = []
        for windows, written in readings:
            window = windows.get(name)
            if isinstance(window, dict) and (isinstance(window.get("pct"), (int, float)) or window.get("estado") == "rejected"):
                known.append((_epoch(window.get("lido")) or _epoch(written) or 0, window))
        if not known:
            result[name] = dict(pct=None, renova=None, renovou=False, lido_min=None)
            continue
        read, window = max(known, key=lambda item: item[0])
        renews = _epoch(window.get("renova"))
        renewed = bool(renews and renews <= now)
        result[name] = dict(pct=None if renewed else 100 if window.get("estado") == "rejected" else window["pct"],
                            renova=accounts._iso(renews) if renews else None, renovou=renewed, lido_min=_minutes(read, now))
    return result


def _number(value):
    return ("%.1f" % value).rstrip("0").rstrip(".").replace(".", ",") if value is not None else "?"


def capacity(free, windows, opts):
    """(quantos cabem, conta). None quando falta a memória; janela sem leitura não bloqueia e aparece na conta."""
    full = [label for name, label in WINDOWS if (windows[name]["pct"] or 0) >= opts["uso_max"]]
    if full:
        return 0, "janela de %s em %s%% ou mais" % (" e ".join(full), _number(opts["uso_max"]))
    if free is None:
        return None, "este sistema não informa a memória livre"
    free = round(free, 1)  # a conta mostrada precisa fechar com o número mostrado
    fits = max(0, math.floor((free - opts["gb_reserva"]) / opts["gb_por_agente"] + 1e-9))
    text = "(%s GB livres − %s de reserva) ÷ %s por agente" % tuple(_number(value) for value in (free, opts["gb_reserva"], opts["gb_por_agente"]))
    unread = [label for name, label in WINDOWS if windows[name]["pct"] is None]
    return fits, text + ("; sem leitura da janela de " + " e ".join(unread) if unread else "")


def collect(store=None, cfg=None, now=None):
    """Retrato para o comando e para a tela. Desligado, devolve só `ligado: false`."""
    now, opts = now or time.time(), options(cfg)
    if not opts["ligado"]:
        return dict(ligado=False)
    lines, agents = queues(opts, now)
    known = {agent["conversa"] for agent in agents if agent["conversa"]}
    if store is not None:
        agents += [chat for chat in chats(store, (cfg or {}).get("machine"), now) if chat["conversa"] not in known]
    windows = usage([(line.pop("uso"), line.get("gravada")) for line in lines], now)
    free = free_memory()
    fits, account = capacity(free, windows, opts)
    return dict(ligado=True, em=accounts._iso(now), agentes=sorted(agents, key=lambda item: -(item["minutos"] or 0)),
                memoria_livre_gb=round(free, 1) if free is not None else None, uso=windows, cabem=fits, conta=account, filas=lines)


# Texto -----------------------------------------------------------------------
def duration(minutes):
    if minutes is None:
        return "sem hora de início"
    return "há %d min" % minutes if minutes < 60 else "há %d h %02d" % divmod(minutes, 60)


def _window(label, window):
    if window["renovou"]:
        return label + " já renovou, sem leitura nova"
    if window["pct"] is None:
        return label + " sem leitura"
    renews = datetime.datetime.fromisoformat(window["renova"]).strftime("%d/%m %H:%M") if window["renova"] else None
    old = window["lido_min"] is not None and window["lido_min"] * 60 >= OLD_READING
    return "%s %s%%%s%s" % (label, _number(window["pct"]), ", renova " + renews if renews else "",
                            ", lido " + duration(window["lido_min"]) if old else "")


def render(data):
    if not data["ligado"]:
        return "Desligado em tasks.estado.ligado do config do YABook."
    agents = data["agentes"]
    lines = ["Trabalhando agora: %d" % len(agents)]
    for agent in agents[:SHOWN]:
        quiet = agent["sinal_min"] or 0
        lines.append("- " + " · ".join(filter(None, (agent["titulo"], agent["etapa"], duration(agent["minutos"]), agent["origem"],
                                                       "sem sinal " + duration(quiet) if quiet >= 5 else None))))
    if len(agents) > SHOWN:
        lines.append("- e mais %d (todos em --json)" % (len(agents) - SHOWN))
    lines += ["Ainda cabem: %s = %s" % ("não sei" if data["cabem"] is None else data["cabem"], data["conta"]),
              "Memória livre: %s" % ("sem leitura" if data["memoria_livre_gb"] is None else _number(data["memoria_livre_gb"]) + " GB"),
              "Uso: " + "; ".join(_window(label, data["uso"][name]) for name, label in WINDOWS)]
    for line in data["filas"]:
        counts = ", ".join("%d %s" % (count, state) for state, count in line["situacoes"].items())
        since = " desde " + line["gravada"][:16].replace("T", " ") if line["programa"] == "sem sinal" and line.get("gravada") else ""
        slots = "%s vagas" % line["vagas"] if line.get("vagas") else None
        lines.append("Fila %s: %s" % (line["nome"], " · ".join(filter(None, (line["programa"] + since, slots, counts)))))
    return "\n".join(lines)
