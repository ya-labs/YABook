"""Uso por modelo de uma tarefa ou de um agente `$n` (#949): turnos e tokens somados dos registros de `tokens/`.

Lê os turnos de todas as máquinas. Turno com mais de um modelo entra em cada um, com a parte de cada; a parte
sem modelo conhecido fica em `modelo: None`. "Sem dado" conta as rodadas cujo turno não trouxe uso de tokens.
"""
import json
from pathlib import Path

from .tokens import FIELDS

COUNTS = FIELDS + ("requisicoes",)


def _rows(root):
    """(máquina do arquivo, turno) de `tokens/AAAA-MM-<maquina>.jsonl`."""
    for path in sorted((Path(root) / "tokens").glob("*.jsonl")):
        machine = path.stem[8:]
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield machine, item


def _add(bucket, counts):
    for field in COUNTS:
        bucket[field] = bucket.get(field, 0) + (counts.get(field) or 0)


def _split(item):
    """Parte de cada modelo no turno: {modelo ou None: contagens}."""
    known = item.get("modelos") if isinstance(item.get("modelos"), dict) else None
    if not known:
        return {item.get("modelo") or None: item}
    parts = {model: counts for model, counts in known.items() if isinstance(counts, dict)}
    rest = {field: (item.get(field) or 0) - sum(counts.get(field) or 0 for counts in parts.values()) for field in COUNTS}
    if any(value > 0 for value in rest.values()):
        parts[None] = {field: max(value, 0) for field, value in rest.items()}
    return parts


def summarize(turns, without_data=0):
    total, models = dict(turnos=0), {}
    for item in turns:
        total["turnos"] += 1
        _add(total, item)
        for model, counts in _split(item).items():
            bucket = models.setdefault(model, dict(modelo=model, turnos=0))
            bucket["turnos"] += 1
            _add(bucket, counts)
    for field in COUNTS:
        total.setdefault(field, 0)
    ordered = sorted(models.values(), key=lambda bucket: (bucket["modelo"] is None, -bucket["turnos"], bucket["modelo"] or ""))
    return dict(total=total, modelos=ordered, sem_dado=without_data)


def _without_data(rounds_list, match=lambda item: True):
    """Rodadas gravadas a partir da #949 cujo turno não trouxe uso: `tokens` presente e vazio."""
    return sum(1 for item in rounds_list if "tokens" in item and not item["tokens"] and match(item))


def by_task(store, task_id):
    from . import rounds
    turns = [item for _, item in _rows(store.root) if item.get("tarefa") == task_id]
    return summarize(turns, _without_data(rounds.history(store, task_id)))


def by_agent(store, data):
    """Uso do agente: turnos gravados com o seu `$n`. Número repetido em outra máquina exige a mesma máquina."""
    from . import agents, rounds
    number, machine = data["numero"], agents._machine(data.get("maquina"))
    repeated = sum(1 for item in agents.all_agents(store) if item.get("numero") == number) > 1
    mine = lambda found, origin: found == number and (not repeated or origin == machine)
    turns = [item for origin, item in _rows(store.root) if mine(item.get("agente_id"), origin)]
    history = [item for task in data.get("tarefas", []) for item in rounds.history(store, task)]
    return summarize(turns, _without_data(history, lambda item: mine(item.get("agente_id"), agents._machine(item.get("maquina")))))
