"""Vínculos por ID canônico, versionados exclusivamente no card."""
from memory_runtime.core import Vault
from .commands import Tasks


def entries(root):
    """Sem os registros que ficam só neste PC: o card é enviado, e o id repete o título da memória."""
    return {item["id"]: item for item in Vault(root).entries() if not item.get("so_neste_pc")}


def related(task, records):
    """`proposital`: vínculo feito pela pessoa ou por comando, e não pelo uso ao fim da resposta (#877)."""
    chosen = task.get("memorias_proposito", [])
    return [{"id": identifier, "titulo": records.get(identifier, {}).get("title", identifier),
             "disponivel": identifier in records, "proposital": identifier in chosen}
            for identifier in task.get("memorias", [])]


def origins(store):
    index = {}
    for task in store.list():
        data = task["data"]
        for identifier in data.get("memorias", []):
            index.setdefault(identifier, []).append(
                dict(id=data["id"], numero=data.get("numero"), titulo=data["titulo"]))
    return index


def map_links(config_path):
    """Cards que citam cada memória e endereço do quadro, para o mapa da memória; sem Tasks configurado, nada."""
    from .init import read_config
    from .server import DEFAULT_PORT
    from .store import TaskStore
    try:
        cfg = read_config(config_path).get("tasks", {}) if config_path else {}
        port = int(cfg.get("port", DEFAULT_PORT))
        if cfg.get("root") and 0 < port < 65536:
            return dict(origins=origins(TaskStore(cfg["root"])), tasks_url=f"http://127.0.0.1:{port}/")
    except (OSError, ValueError):
        pass
    return {}


def update(store, root, task, memory, action, revision, deliberate=True, origem=None):
    """deliberate: falso só no vínculo que o hook faz pelo uso; ele não desfaz a marca de um vínculo de propósito."""
    if action not in ("vincular", "desvincular") or not isinstance(memory, str) or not revision:
        raise ValueError("Informe ação, ID da memória e revisão da tarefa")
    if action == "vincular" and (not root or memory not in entries(root)):
        raise ValueError("Memória ativa não encontrada na base local")
    current = store.get(task)
    if current["data"]["tipo"] == "pergunta":
        raise ValueError("Vínculos são destinados a cards de tarefas")
    ids = set(current["data"].get("memorias", []))
    chosen = ids.intersection(current["data"].get("memorias_proposito", []))
    if action == "vincular":
        ids.add(memory)
        if deliberate:
            chosen.add(memory)
    else:
        ids.discard(memory)
        chosen.discard(memory)
    return Tasks(store, origem=origem or ("quadro" if deliberate else "agente")).edit(current["data"]["id"],
                                              {"memorias": sorted(ids), "memorias_proposito": sorted(chosen)},
                                              expected_revision=revision)
