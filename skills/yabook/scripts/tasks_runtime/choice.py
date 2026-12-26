"""Origem da escolha: por que um card começou e em que posição da fila ele estava (#917).

O sistema grava no evento `mover` (em `inicios` do `capturar`, no lote), sem depender do agente: `prioridade` quando o card estava entre os que a fila
entregou à conversa, `pedido` quando a pessoa citou o card ou o moveu no quadro, e `outra` nos demais casos.
"""
import json
from datetime import date, timedelta

from . import agents, events, tree
from .store import atomic_write

LABELS = dict(prioridade="Prioridade", pedido="Pedido da pessoa", outra="Outra")


def _path(store, session):
    return store.root / "local" / "sessoes" / (session + ".json")


def _state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def offer(store, identifiers, session=None):
    """Guarda na conversa os cards que a fila acabou de entregar. Sem conversa identificada, nada é gravado."""
    session = session or agents.caller(store).get("sessao")
    if not session:
        return
    with store.lock():
        path = _path(store, session)
        atomic_write(path, json.dumps(dict(_state(path), fila_entregue=list(identifiers)), ensure_ascii=False) + "\n")


def source(store, identifier, origin):
    """Origem do início de `identifier`. Só lê: um início recusado não gasta a entrega da fila."""
    if origin == "quadro":
        return "pedido"
    session = agents.caller(store).get("sessao")
    if not session:
        return "outra"
    state = _state(_path(store, session))
    if identifier in (state.get("fila_entregue") or ()):
        return "prioridade"
    from .capture import cites
    return "pedido" if cites(state.get("citadas") or (), store.get(identifier)["data"]) else "outra"


def consume(store, origin):
    """Depois do início gravado: a entrega da fila vale para um início só."""
    session = None if origin == "quadro" else agents.caller(store).get("sessao")
    if not session:
        return
    path = _path(store, session)
    state = _state(path)
    if state.pop("fila_entregue", None) is not None:
        atomic_write(path, json.dumps(state, ensure_ascii=False) + "\n")


def finished(store, days=7, today=None):
    """Ids dos cards concluídos no período."""
    since = ((today or date.today()) - timedelta(days=days - 1)).isoformat()
    roles, moved = {column["id"]: column["papel"] for column in store.columns()}, {}
    for event in events.read_all(store.root):
        if event.get("acao") == "mover" and roles.get(event.get("para")) == "concluido":
            moved[event.get("tarefa")] = max(moved.get(event.get("tarefa"), ""), str(event.get("ts") or ""))
    return [data["id"] for data in (task["data"] for task in store.list())
            if roles.get(data.get("coluna")) == "concluido" and data.get("tipo") != "pergunta" and data.get("nivel") != "epico"
            and (moved.get(data["id"]) or str(data.get("atualizada") or ""))[:10] >= since]


def delivered(store, days, today=None):
    """Entregas do período com a origem do último início, para a pessoa marcar as importantes na retro. Sem chamados."""
    index, started = tree.index_of(store.list()), {}
    for event in events.read_all(store.root):
        if event.get("acao") == "mover" and event.get("escolha"):
            started[event.get("tarefa")] = event
        for start in event.get("inicios") or () if event.get("acao") == "capturar" else ():
            started[start["tarefa"]] = start
    found = []
    for identifier in finished(store, days, today):
        data, event = index[identifier], started.get(identifier)
        if event and not tree.ticket(data, index):
            found.append(dict(numero=data.get("numero"), titulo=data["titulo"], issue=data.get("issue") or [],
                              origem=event["escolha"], posicao=event.get("posicao")))
    return sorted(found, key=lambda item: (list(LABELS).index(item["origem"]), item["numero"] or 0))
