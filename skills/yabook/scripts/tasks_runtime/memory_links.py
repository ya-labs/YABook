"""Vínculos por ID canônico, versionados exclusivamente no card."""
from memory_runtime.core import Vault
from .commands import Tasks


def entries(root):
    return {item["id"]: item for item in Vault(root).entries()}


def related(task, records):
    return [{"id": identifier, "titulo": records.get(identifier, {}).get("title", identifier),
             "disponivel": identifier in records}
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


def update(store, root, task, memory, action, revision):
    if action not in ("vincular", "desvincular") or not isinstance(memory, str) or not revision:
        raise ValueError("Informe ação, ID da memória e revisão da tarefa")
    if action == "vincular" and (not root or memory not in entries(root)):
        raise ValueError("Memória ativa não encontrada na base local")
    current = store.get(task)
    if current["data"]["tipo"] == "pergunta":
        raise ValueError("Vínculos são destinados a cards de tarefas")
    ids = set(current["data"].get("memorias", []))
    if action == "vincular":
        ids.add(memory)
    else:
        ids.discard(memory)
    return Tasks(store, origem="quadro").edit(current["data"]["id"], {"memorias": sorted(ids)},
                                              expected_revision=revision)
