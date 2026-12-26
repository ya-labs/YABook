"""Chat parado esperando a pessoa (#995): um registro por conversa, feito só dos eventos do hook.

`pergunta` vem do Stop; `parada` é a interrupção ou o pedido de permissão. A parada some quando o chat volta a trabalhar;
a pergunta, só quando a pessoa escreve. Vale nesta máquina."""
import datetime
import json
from pathlib import Path

from . import agents, decisions, fronts
from .store import atomic_write

FILE = Path("local", "esperas.json")
ANSWERED = Path("local", "esperas-respondidas.jsonl")  # quanto cada espera durou, para medir o efeito
AFTER = 600  # segundos parado até o aviso
KINDS = {"pergunta": "Esperando a sua resposta", "interrompido": "Você parou o chat; falta dizer o próximo passo",
         "permissao": "Esperando você permitir"}


def records(store):
    try:
        data = json.loads((store.root / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _now(when=None):
    return (when or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")


def _coordinator(store, provider, conversation, task):
    """Campo do cadastro, frente do agente, frente do card ativo ou ninguém. Quem abriu o chat não conta."""
    agent = agents.find_chat(store, provider, conversation)
    if agent and agent.get("coordenador"):
        return agent["coordenador"]
    front = fronts.of_agent(store, agent) if agent else None
    if front and front["agente"] and front["agente"] != agents.reference(agent):
        return "%s · %s" % (front["agente"], front["nome"])
    face = fronts.identities(store)[1].get(task) if task else None
    if face and not (agent and face["numero"] == agent["numero"]):
        return face["nome"]
    return "sem coordenador"


def _session(store, session):
    try:
        data = json.loads((store.root / "local" / "sessoes" / (session + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(store, data, when):
    limit = _now((when or datetime.datetime.now().astimezone()) - datetime.timedelta(days=decisions.DAYS))
    kept = {key: value for key, value in data.items() if value.get("atualizado", limit) >= limit}
    atomic_write(store.root / FILE, json.dumps(kept, ensure_ascii=False))


def _put(store, session, provider, conversation, field, value, when=None):
    with store.lock():
        data = records(store)
        task = _session(store, session).get("ativa")
        item = data.get(conversation) or {}
        old = item.get(field) or {}
        if old and all(old.get(key) == value[key] for key in value):
            return  # o mesmo aviso de novo não recomeça a contagem
        item.update(provedor=provider, sessao=session, tarefa=task, atualizado=_now(when),
                    coordenador=_coordinator(store, provider, conversation, task))
        item[field] = dict(value, desde=_now(when))
        data[conversation] = item
        _save(store, data, when)


def stopped(store, session, provider, conversation, message, when=None):
    """Fim de resposta: o chat voltou a falar, então a parada acabou; pergunta nova vale no lugar da anterior."""
    clear(store, conversation, ("parada",), when)
    left = decisions.decision(message or "")
    if left:
        _put(store, session, provider, conversation, "pergunta", dict(texto=left["texto"], recomendacao=left["recomendacao"]), when)


def halted(store, session, provider, conversation, kind, tool="", when=None):
    _put(store, session, provider, conversation, "parada", dict(tipo=kind, ferramenta=tool), when)


def clear(store, conversation, fields=("parada", "pergunta"), when=None):
    """`parada` quando o chat volta a trabalhar; as duas quando a pessoa escreve."""
    if not any(field in records(store).get(conversation, {}) for field in fields):
        return
    now = when or datetime.datetime.now().astimezone()
    with store.lock():
        data = records(store)
        item = data.get(conversation)
        if not item:
            return
        for field in fields:
            done = item.pop(field, None)
            if done:
                minutes = round((now - datetime.datetime.fromisoformat(done["desde"])).total_seconds() / 60, 1)
                line = dict(ts=_now(now), tipo=done.get("tipo", "pergunta"), minutos=minutes)
                with open(store.root / ANSWERED, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        if "parada" not in item and "pergunta" not in item:
            del data[conversation]
        _save(store, data, when)


def pending(store):
    """(conversa, registro, tipo, dados) de cada chat parado; a parada vale mais que a pergunta guardada."""
    for conversation, item in records(store).items():
        found = item.get("parada") or item.get("pergunta")
        if found:
            yield conversation, item, found.get("tipo", "pergunta"), found


def text(kind, found):
    if kind == "pergunta":
        return found.get("texto") or KINDS[kind]
    return KINDS[kind] + (" `%s`" % found["ferramenta"] if found.get("ferramenta") else "")


def young(since, now=None):
    """Espera com menos de 10 minutos: aparece na tela, mas ainda não avisa."""
    now = now or datetime.datetime.now().astimezone()
    return bool(since) and (now - datetime.datetime.fromisoformat(since)).total_seconds() < AFTER
