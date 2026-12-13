"""Custo por issue entregue: horas, tokens, rodadas, agentes e trocas de agente, somando as tarefas filhas.

Lê os registros já versionados no Tasks (horas, tokens, rodadas e eventos), de todas as máquinas.
Só contagens; nada do texto das conversas.
"""
from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .estimate import children_by_parent, hours_by_task, task_hours
from .tokens import FIELDS

TOP = 5
# Trechos do ciclo: criação da issue, início (Em andamento), PR aberto (validação) e merge (Concluído).
STEPS = (("ate_inicio", "criada", "inicio"), ("desenvolvimento", "inicio", "revisao"),
         ("revisao", "revisao", "merge"), ("ciclo", "criada", "merge"))


def _lines(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def _subtree(task, children, seen=None):
    seen = seen or set()
    if task["id"] in seen:
        return []
    seen.add(task["id"])
    return [task["id"]] + [item for child in children.get(task["id"], []) for item in _subtree(child, children, seen)]


def _switches(rounds):
    """Trocas de agente ou de conversa entre rodadas seguidas da mesma issue."""
    keys = [(item.get("agente"), item.get("conversa")) for item in sorted(rounds, key=lambda item: item.get("ts") or "")]
    return sum(1 for before, after in zip(keys, keys[1:]) if before != after)


def _median(values):
    return round(statistics.median(values), 2) if values else None


def _whole(value):
    return None if value is None else round(value)


def _minutes(start, end):
    try:
        delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    except (TypeError, ValueError):
        return None
    minutes = delta.total_seconds() / 60
    return round(minutes) if minutes >= 0 else None


def _spread(values):
    ordered = sorted(value for value in values if value is not None)
    if not ordered:
        return dict(n=0, mediana=None, p90=None)
    return dict(n=len(ordered), mediana=round(statistics.median(ordered)),
                p90=ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))])


def by_issue(store, days=30, today=None):
    """Issues concluídas nos últimos `days` dias, com o custo somado da árvore de cada uma."""
    root = Path(store.root)
    since = ((today or date.today()) - timedelta(days=days)).isoformat()
    roles = {column["id"]: column["papel"] for column in store.columns()}
    tasks = [item["data"] for item in store.list()]
    by_number = {"@%s" % task["numero"]: task["id"] for task in tasks if task.get("numero")}
    children = children_by_parent(tasks)
    own_hours = hours_by_task(root)
    memory_tasks = {task["id"] for task in tasks if task.get("memorias")}
    attachment_tasks = {task["id"] for task in tasks if task.get("anexos")}
    annotation_tasks = {task["id"] for task in tasks if task.get("anotacoes")}
    tokens, output = Counter(), Counter()
    for path in (root / "tokens").glob("*.jsonl"):
        for item in _lines(path):
            tokens[item.get("tarefa")] += sum(item.get(field) or 0 for field in FIELDS)
            output[item.get("tarefa")] += item.get("saida") or 0
    rounds = defaultdict(list)
    for path in (root / "rodadas").glob("*/*.jsonl"):
        rounds[path.parent.name].extend(_lines(path))
    resumed, concluded, started, review = Counter(), {}, {}, {}
    for path in (root / "eventos").glob("*.jsonl"):
        for item in _lines(path):
            target, when = item.get("tarefa"), str(item.get("ts") or "")
            if item.get("acao") == "retomar" and target:
                resumed[by_number.get(target, target)] += 1
            elif item.get("acao") == "mover" and target and when:
                role = roles.get(item.get("para"))
                if role == "concluido":
                    concluded[target] = max(concluded.get(target, ""), when)
                elif role in ("ativo", "validacao"):  # primeira entrada em cada fase
                    phase = started if role == "ativo" else review
                    phase[target] = min(phase.get(target) or when, when)
    rows = []
    for task in tasks:
        if (not task.get("issue") or task.get("nivel") == "epico" or roles.get(task.get("coluna")) != "concluido"
                or (concluded.get(task["id"]) or str(task.get("atualizada") or ""))[:10] < since):
            continue
        ids = _subtree(task, children)
        task_rounds = [item for identifier in ids for item in rounds.get(identifier, [])]
        subtree = set(ids)
        rows.append(dict(
            id=task["id"], issue=task["issue"][0], numero=task.get("numero"), titulo=task.get("titulo"), size=task.get("size"),
            com_memoria=bool(subtree & memory_tasks), com_anexo=bool(subtree & attachment_tasks),
            com_anotacao=bool(subtree & annotation_tasks),
            horas=round(task_hours(task, own_hours, children, set(), set()), 2),
            tokens=sum(tokens[identifier] for identifier in ids), saida=sum(output[identifier] for identifier in ids),
            rodadas=len(task_rounds), agentes=sorted({item.get("agente") for item in task_rounds if item.get("agente")}),
            trocas=_switches(task_rounds), retomadas=sum(resumed[identifier] for identifier in ids),
            tempos=_times(dict(criada=task.get("criada"), inicio=started.get(task["id"]), revisao=review.get(task["id"]),
                               merge=concluded.get(task["id"])))))
    return summarize(rows)


def _times(marks):
    """Minutos de cada trecho com as duas pontas registradas; fase pulada fica sem valor."""
    return {name: _minutes(marks.get(start), marks.get(end)) if marks.get(start) and marks.get(end) else None
            for name, start, end in STEPS}


def summarize(rows):
    sizes = sorted({row["size"] for row in rows if row["size"]})
    switches = sum(row["trocas"] for row in rows)
    # Cada `task retomar` depois de uma troca conta como troca que o aviso não resolveu sozinho.
    only_notice = sum(max(0, row["trocas"] - row["retomadas"]) for row in rows)
    return dict(
        issues=len(rows),
        com_memoria=sum(1 for row in rows if row.get("com_memoria")),
        com_anexo=sum(1 for row in rows if row.get("com_anexo")),
        com_anotacao=sum(1 for row in rows if row.get("com_anotacao")),
        # Medianas só das issues com o dado: tokens existem desde dez/2026 e horas dependem da captura.
        por_size={str(size): dict(n=len(group), horas_mediana=_median([row["horas"] for row in group if row["horas"]]),
                                  tokens_mediana=_whole(_median([row["tokens"] for row in group if row["tokens"]])),
                                  com_tokens=sum(1 for row in group if row["tokens"]))
                  for size in sizes for group in [[row for row in rows if row["size"] == size]]},
        trocas=switches, retomadas=sum(row["retomadas"] for row in rows),
        trocas_so_aviso_pct=round(100 * only_notice / switches) if switches else None,
        tempos={name: _spread([(row.get("tempos") or {}).get(name) for row in rows]) for name, _, _ in STEPS},
        mais_caras=[{key: row.get(key) for key in ("id", "issue", "numero", "titulo", "horas", "tokens", "rodadas", "agentes", "trocas")}
                    for row in sorted(rows, key=lambda row: -row["tokens"])[:TOP]])
