"""Calibração de estimativas com cobertura explícita e resultados comparáveis."""
import statistics
from collections import Counter, defaultdict

from . import tree
from .events import _machine
from .sheet import recorded_hours_by_task

FAIXAS = {1: 1.5, 2: 4.0, 3: 10.0, 4: 30.0, 5: None}


def size_for(hours):
    return next(size for size, limit in FAIXAS.items() if limit is None or hours <= limit)


def hours_by_task(root, excluded=()):
    return {identifier: sum(values.values()) for identifier, values in recorded_hours_by_task(root, excluded).items()}


def excluded_machines(store):
    return {_machine(m) for m in store.config().get("calibracao", {}).get("maquinas_excluidas", ["casa"])}


def task_hours(task, own, children, excluded, visited):
    identifier = task["id"]
    if (identifier in visited or _machine(task.get("maquina")) in excluded
            or task.get("motivo_conclusao", "entregue") != "entregue"):
        return 0
    return own.get(identifier, 0) + sum(
        task_hours(child, own, children, excluded, visited | {identifier}) for child in children.get(identifier, []))


def children_by_parent(data):
    children = defaultdict(list)
    for task in data:
        if task.get("pai") and task["tipo"] != "pergunta":
            children[task["pai"]].append(task)
    return children


def comparable_hours(store, identifier):
    excluded = excluded_machines(store)
    data = [item["data"] for item in store.list()]
    task = next(item for item in data if item["id"] == identifier)
    return task_hours(task, hours_by_task(store.root, excluded), children_by_parent(data), excluded, set())


def compare(store):
    roles = {column["id"]: column["papel"] for column in store.columns()}
    data = [task["data"] for task in store.list()]
    index = {task["id"]: task for task in data}
    excluded = excluded_machines(store)
    own = hours_by_task(store.root, excluded)
    children = children_by_parent(data)
    counts = defaultdict(Counter)

    rows, missing_size = [], 0
    for task in data:
        if (roles.get(task["coluna"]) != "concluido" or task["tipo"] == "pergunta"
                or task.get("nivel") == "epico" or task.get("motivo_conclusao", "entregue") != "entregue"):
            continue
        initial = task.get("estimativa") or {}
        size = initial.get("size", task.get("size"))
        if size not in FAIXAS:
            missing_size += 1
            continue
        group = counts[size]
        group["concluidas"] += 1
        if _machine(task.get("maquina")) in excluded:
            group["excluidas"] += 1
            continue
        hours = round(task_hours(task, own, children, excluded, set()), 2)
        if not hours:
            group["sem_horas"] += 1
            continue
        outcome = size_for(hours)
        group["abaixo" if outcome < size else "acima" if outcome > size else "dentro"] += 1
        calibrated = (task.get("cobertura_estimativa") == "completa" and bool(initial.get("fatores"))
                      and not task.get("reestimativas"))
        group["comparaveis"] += int(calibrated)
        rows.append(dict(id=task["id"], numero=task.get("numero"), titulo=task["titulo"],
                         codigo=tree.code(task, index), size=size, horas=hours, size_pelas_horas=outcome,
                         estimativa=initial, comparavel=calibrated))
    groups = []
    for size, limit in FAIXAS.items():
        values = [row["horas"] for row in rows if row["size"] == size]
        stats = {key: counts[size][key] for key in
                 ("concluidas", "excluidas", "sem_horas", "abaixo", "dentro", "acima", "comparaveis")}
        measured = stats["abaixo"] + stats["dentro"] + stats["acima"]
        stats["dentro_pct"] = round(100 * stats["dentro"] / measured) if measured else None
        groups.append(dict(size=size, faixa=[FAIXAS.get(size - 1) or 0, limit], quantidade=len(values),
                           mediana=round(statistics.median(values), 2) if values else None,
                           minimo=min(values, default=None), maximo=max(values, default=None), **stats))
    outside = sorted((row for row in rows if row["size_pelas_horas"] != row["size"]),
                     key=lambda row: -abs(row["size_pelas_horas"] - row["size"]))
    observation = Counter()
    for row in rows:
        suggested = row["estimativa"].get("sugerido")
        if not row["comparavel"] or suggested not in FAIXAS:
            continue
        actual = row["size_pelas_horas"]
        initial_error, suggested_error = abs(row["size"] - actual), abs(suggested - actual)
        observation["comparadas"] += 1
        observation["melhorou" if suggested_error < initial_error else
                    "piorou" if suggested_error > initial_error else "empatou"] += 1
        observation["subestimadas_original"] += int(row["size"] < actual)
        observation["subestimadas_sugestao"] += int(suggested < actual)
    return dict(por_size=groups, fora_da_faixa=outside, tarefas=len(rows), amostra=rows, observacao=dict(observation),
                sem_size=missing_size, maquinas_excluidas=sorted(excluded))
