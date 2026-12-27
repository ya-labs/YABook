"""Resumo diário de métricas por máquina, versionado no repositório de tarefas.

Agrega o log local do hook (`hook-stats.jsonl`, que fica só nesta máquina) com os eventos, horas e
rodadas da própria máquina num arquivo `metricas/AAAA-MM-<máquina>.jsonl`, uma linha por dia. Cada
máquina grava só o próprio arquivo, então o sync do Tasks nunca gera conflito, e qualquer máquina lê
as métricas das outras. Só contagens: nunca texto de prompt, de resposta ou conteúdo de memória.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from . import events
from .store import atomic_write

VERSION = 1
BACKFILL_DAYS = 7
THROTTLE_SECONDS = 600
_RULE = re.compile(r"^YABook(?: Tasks)?:\s*")


def stats_path(config_path=None):
    """Log local do hook, ao lado do config.json do YABook."""
    config = config_path or os.environ.get("YABOOK_CONFIG") or "~/.config/yabook/config.json"
    return Path(config).expanduser().parent / "hook-stats.jsonl"


def _lines(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return
    yield from _parse(text)


def _parse(text):
    for line in text.split("\n"):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def _day(value):
    return str(value or "")[:10]


def _rule(reason):
    text = _RULE.sub("", reason or "").strip()
    return re.split(r"[;.:(]", text, maxsplit=1)[0].strip()[:60].strip() or "sem motivo"


def _percentile(values, share):
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(share * len(ordered)))], 1)


def _hook(records):
    eventos, erros, bloqueios, comandos, liberados = Counter(), Counter(), Counter(), Counter(), Counter()
    atritos = Counter()
    latencia = defaultdict(list)
    componentes, sessoes = Counter(), set()
    memoria = Counter()
    issue_size_sync = defaultdict(Counter)
    origens = defaultdict(Counter)
    for item in records:
        name = item.get("event") or "?"
        eventos[name] += 1
        if item.get("result") == "erro":
            erros[name] += 1
        if item.get("result") == "deny":
            bloqueios[_rule(item.get("reason"))] += 1
        if isinstance(item.get("ms"), (int, float)):
            latencia[item.get("evento") or name if name == "Latencia" else name].append(item["ms"])
        if isinstance(item.get("componentes"), dict):
            for key, value in item["componentes"].items():
                if isinstance(value, (int, float)):
                    componentes[key] += value
        if item.get("sessao"):
            sessoes.add(item["sessao"])
        if name == "UserPromptSubmit":
            memoria["prompts"] += 1
            ids = item.get("ids") or []
            memoria["prompts_com_memoria"] += bool(ids)
            memoria["injetados"] += len(ids)
            memoria["tokens_injetados"] += item.get("tokens") or 0
        elif name == "BloqueioLiberado":
            liberados[_rule(item.get("reason"))] += 1
        elif name == "TarefaAcao":
            origens[item.get("acao") or "?"][item.get("origem") or "?"] += 1
        elif name == "Comando":
            comandos.update(item.get("comandos") or [])
        elif name == "Atrito":
            atritos[item.get("tipo") or "?"] += 1
        elif name == "MemoriaUso":
            memoria["usados"] += len(item.get("usados") or [])
            for signal, count in (item.get("sinais") or {}).items():
                memoria["uso_" + signal] += count
        elif name == "IssueSizeSync":
            issue_size_sync[item.get("source") or "?"][item.get("status") or "?"] += 1
    hook = dict(eventos=dict(eventos), erros=dict(erros), bloqueios=dict(bloqueios), liberados=dict(liberados),
                comandos=dict(comandos), atritos=dict(atritos), acoes_tasks={kind: dict(count) for kind, count in sorted(origens.items())},
                issue_size_sync={source: dict(counts) for source, counts in sorted(issue_size_sync.items())},
                latencia_ms={name: dict(p50=_percentile(values, .5), p95=_percentile(values, .95), n=len(values))
                             for name, values in sorted(latencia.items())})
    contexto = dict(tokens=sum(componentes.values()), componentes=dict(componentes), sessoes=len(sessoes))
    return hook, contexto, dict(memoria)


def _tasks(root, machine, day):
    day_events = [item for item in _lines(root / "eventos" / f"{day[:7]}-{machine}.jsonl") if _day(item.get("ts")) == day]
    acoes = Counter(item.get("acao") or "?" for item in day_events)
    # #739: recorte usado em cada abertura da visão Agentes.
    recortes = Counter(item.get("recorte") or "tudo" for item in day_events if item.get("acao") == "agente_lista")
    # A mesma janela do card marcada por duas conversas conta uma vez, como na folha.
    janelas = {}
    for item in _lines(root / "horas" / f"{day[:7]}-{machine}.jsonl"):
        if item.get("data") == day and item.get("minutos"):
            key = item.get("janela"), item.get("tarefa")
            janelas[key] = max(janelas.get(key, 0), item["minutos"])
    minutos = sum(janelas.values())
    rodadas = sum(1 for path in (root / "rodadas").glob(f"*/{machine}.jsonl")
                  for item in _lines(path) if _day(item.get("ts")) == day)
    # O quadro só tem o estado atual: os épicos entram no resumo de hoje e os dias anteriores mantêm o que gravaram.
    epics = _epics(root, day) if day == date.today().isoformat() else None
    from . import agents
    try:
        from . import reminders
    except ImportError:  # plugins separados: sem a parte do Tasks
        reminders = None
    result = dict(eventos=dict(acoes), minutos=minutos, rodadas=rodadas, epicos_contexto=epics)
    if reminders and (lembretes := reminders.counts(root, machine, day)):
        result["lembretes"] = lembretes
    if achados := agents.finding_counts(root, machine, day):
        result["achados"] = achados
    if recortes:
        result["visao_agentes"] = dict(recortes)
    return result


def _epics(root, day):
    """Épicos elegíveis por estado do contexto no quadro atual; o quadro é o mesmo em todas as máquinas."""
    try:
        from . import epic_context, tree
        from .store import TaskStore
        store = TaskStore(root)
        roles = {column["id"]: column["papel"] for column in store.columns()}
        return epic_context.counts(tree.index_of(store.list()), roles, date.fromisoformat(day), epic_context.DEFAULT_DAYS)
    except (OSError, ValueError, KeyError):
        return None


def _tokens(root, machine, day, injected):
    """Tokens reais dos turnos do dia, no total e por tarefa e agente, com o peso do contexto injetado."""
    from .tokens import FIELDS
    turns = [item for item in _lines(root / "tokens" / f"{day[:7]}-{machine}.jsonl") if _day(item.get("ts")) == day]
    add = lambda bucket, item: [bucket.__setitem__(field, bucket.get(field, 0) + (item.get(field) or 0))
                                for field in FIELDS + ("requisicoes",)]
    total, tasks, agents = {}, defaultdict(dict), defaultdict(dict)
    for item in turns:
        add(total, item)
        add(tasks[item.get("tarefa") or "sem tarefa"], item)
        add(agents[item.get("agente") or "?"], item)
    entrada = sum(total.get(field, 0) for field in ("entrada", "cache_leitura", "cache_escrita"))
    replies = sorted(item["resposta_chars"] for item in turns if item.get("resposta_chars"))
    return dict(turnos=len(turns), sessoes=len({item.get("sessao") for item in turns}), **total,
                com_modelo=sum(1 for item in turns if item.get("modelo")),
                por_tarefa=dict(tasks), por_agente=dict(agents),
                resposta=dict(n=len(replies), mediana=_percentile(replies, .5) if replies else None,
                              p90=_percentile(replies, .9) if replies else None),
                contexto_injetado_pct=round(100 * injected / entrada, 2) if entrada else None)


def summarize(root, machine, day, stats, memory_root=None):
    """Contagens de um dia desta máquina; `stats` é a lista de registros do hook já lidos."""
    started = time.monotonic()
    machine = events._machine(machine)
    hook, contexto, memoria = _hook(item for item in stats if _day(item.get("ts")) == day)
    summary = dict(versao=VERSION, dia=day, maquina=machine, hook=hook, contexto=contexto, memoria=memoria,
                   tarefas=_tasks(Path(root), machine, day),
                   tokens=_tokens(Path(root), machine, day, contexto["tokens"]))
    try:
        from memory_runtime import maintenance  # noqa: F401
    except ImportError:  # plugins separados: sem a parte da Memória
        memory_root = None
    if memory_root and Path(memory_root).expanduser().is_dir():
        from memory_runtime.usage import learning, quality, stale_proposals
        summary["memoria"]["aprendizado"] = learning(Path(memory_root).expanduser(), day, machine=machine)
        from memory_runtime.maintenance import cleanup_counts
        try:
            cleanup = cleanup_counts(Path(memory_root).expanduser(), day)
        except (OSError, ValueError, KeyError):
            cleanup = None
        if cleanup:  # #601: frios sugeridos, arquivados, recusados e restaurados na faxina do dia
            summary["memoria"]["faxina"] = cleanup
        summary["memoria"]["qualidade"] = quality(Path(memory_root).expanduser(), stats, day, machine=machine)
        if day == date.today().isoformat():  # a fila só tem o estado atual
            summary["memoria"]["propostas_antigas"] = stale_proposals(Path(memory_root).expanduser())
    summary["custo_ms"] = round((time.monotonic() - started) * 1000, 1)
    return summary


def _file(root, machine, day):
    return Path(root) / "metricas" / f"{day[:7]}-{events._machine(machine)}.jsonl"


def _keep_counted(previous, summary):
    """O registro do hook guarda cerca de um dia: refeito depois disso, um dia já contado volta menor ou zerado.

    Vale o dia com mais eventos do hook, junto com tudo o que sai do mesmo registro. Limite: se o registro gira no meio
    de um dia cheio, o que vier depois só entra quando passar do total já guardado."""
    size = lambda item: sum((((item or {}).get("hook") or {}).get("eventos") or {}).values())
    if size(previous) <= size(summary):
        return
    summary["hook"] = previous["hook"]
    if "contexto" in previous:
        summary["contexto"] = previous["contexto"]
    counted = {key: value for key, value in (previous.get("memoria") or {}).items()
               if key == "qualidade" or not isinstance(value, dict) and key != "propostas_antigas"}
    summary["memoria"] = {**(summary.get("memoria") or {}), **counted}
    share = (previous.get("tokens") or {}).get("contexto_injetado_pct")
    if share is not None and summary.get("tokens"):
        summary["tokens"]["contexto_injetado_pct"] = share


def write(root, summary):
    """Substitui a linha do dia no arquivo do mês; gravar de novo o mesmo dia não duplica nada."""
    path = _file(root, summary["maquina"], summary["dia"])
    # Erro de leitura sobe: tratado como vazio, a regravação apagaria os outros dias do mês.
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    rows = {item["dia"]: item for item in _parse(text) if item.get("dia")}
    previous = rows.get(summary["dia"])
    _keep_counted(previous, summary)
    if previous and summary.get("tarefas", {}).get("epicos_contexto") is None \
            and (previous.get("tarefas") or {}).get("epicos_contexto") is not None:
        summary["tarefas"]["epicos_contexto"] = previous["tarefas"]["epicos_contexto"]
    # Sem a parte da Memória ou do Tasks, o que ela já tinha contado no dia continua gravado.
    for group, keys in (("memoria", ("aprendizado", "faxina", "qualidade")), ("tarefas", ("lembretes",))):
        kept = {key: value for key, value in ((previous or {}).get(group) or {}).items() if key in keys}
        if kept:
            summary[group] = {**kept, **(summary.get(group) or {})}
    if previous and {k: v for k, v in previous.items() if k != "custo_ms"} == \
            {k: v for k, v in summary.items() if k != "custo_ms"}:
        return False
    rows[summary["dia"]] = summary
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, "".join(json.dumps(rows[key], ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                               for key in sorted(rows)))
    return True


def due(root):
    """Passou o intervalo mínimo desde o último resumo."""
    try:
        marker = json.loads((Path(root) / "local" / "metricas.json").read_text(encoding="utf-8"))
        return time.time() - marker.get("em", 0) >= THROTTLE_SECONDS
    except (OSError, ValueError, AttributeError):
        return True


def refresh(root, machine, stats_file, *, today=None, days=BACKFILL_DAYS, force=False, memory_root=None, lock=None):
    """Atualiza hoje e os dias recentes; no máximo uma vez a cada THROTTLE_SECONDS, salvo `force`.

    `lock` abre a trava dos dados só na gravação: a conta demora, e as conversas não podem esperar por ela."""
    root = Path(root)
    marker = root / "local" / "metricas.json"
    now = time.time()
    if not force and not due(root):
        return []
    marker.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(marker, json.dumps(dict(em=now, dias=[])) + "\n")  # antes da conta: falha repetida também espera o intervalo
    today = today or date.today()
    stats_file = Path(stats_file)
    stats = list(_lines(stats_file.with_suffix(".jsonl.1"))) + list(_lines(stats_file))
    summaries = [summarize(root, machine, (today - timedelta(days=offset)).isoformat(), stats, memory_root)
                 for offset in range(days, -1, -1)]
    with lock() if lock else contextlib.nullcontext():  # a sincronização troca o arquivo do mês durante o rebase
        written = [summary["dia"] for summary in summaries
                   if (summary["hook"]["eventos"] or summary["tarefas"]["eventos"] or summary["tarefas"]["minutos"])
                   and write(root, summary)]
    atomic_write(marker, json.dumps(dict(em=now, dias=written)) + "\n")
    return written


def read(root, days=30, machine=None, today=None):
    """Resumos de todas as máquinas (ou de uma) nos últimos `days` dias, mais antigos primeiro."""
    today = today or date.today()
    first = (today - timedelta(days=days - 1)).isoformat()
    wanted = events._machine(machine) if machine else None
    rows = [item for path in sorted((Path(root) / "metricas").glob("*.jsonl")) for item in _lines(path)
            if item.get("dia", "") >= first and (wanted is None or item.get("maquina") == wanted)]
    return sorted(rows, key=lambda item: (item["dia"], item.get("maquina", "")))
