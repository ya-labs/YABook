"""Chat parado esperando a pessoa (#995): um registro por conversa, feito só dos eventos do hook.

`pergunta` vem do Stop; `parada` é o pedido de permissão. Quem limpa é o servidor, lendo a conversa: a parada some quando
o chat volta a trabalhar; a pergunta, só quando a pessoa escreve. A interrupção é lida direto da conversa. Vale nesta
máquina, para conversas do Claude.

Um arquivo por conversa, sem a trava dos cards: cada chat grava só o seu, mesmo com a base ocupada."""
import datetime
import json
import os
import re
import threading
from pathlib import Path

from . import agents, conversations, decisions, rounds
from .store import atomic_write

try:
    from . import fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    fronts = None

FOLDER = Path("local", "esperas")
ANSWERED = Path("local", "esperas-respondidas.jsonl")  # quanto cada espera durou, para medir o efeito
AFTER = 600  # segundos parado até o aviso
KINDS = {"pergunta": "Esperando a sua resposta", "interrompido": "Você parou o chat; falta dizer o próximo passo",
         "permissao": "Pedido de permissão"}


def _file(store, conversation):
    return store.root / FOLDER / (re.sub(r"[^A-Za-z0-9._-]", "-", str(conversation)) + ".json")


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def records(store):
    """{conversa: espera}. O que passou do prazo das decisões sai da pasta."""
    folder, found = store.root / FOLDER, {}
    limit = _now(datetime.datetime.now().astimezone() - datetime.timedelta(days=decisions.DAYS))
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        item = _read(path)
        if not item.get("conversa"):
            continue
        if item.get("atualizado", limit) < limit:
            path.unlink(missing_ok=True)
            continue
        found[item["conversa"]] = item
    return found


def _now(when=None):
    return (when or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")


def _coordinator(store, provider, conversation, task):
    """Campo do cadastro, frente do agente, frente do card ativo ou ninguém. Quem abriu o chat não conta."""
    agent = agents.find_chat(store, provider, conversation)
    if agent and agent.get("coordenador"):
        return agent["coordenador"]
    front = fronts.of_agent(store, agent) if agent and fronts else None
    if front and front["agente"] and front["agente"] != agents.reference(agent):
        return "%s · %s" % (front["agente"], front["nome"])
    task = task or (agent or {}).get("frente")  # chat que ainda não escolheu card nesta sessão: o card do agente
    face = fronts.identities(store)[1].get(task) if task and fronts else None
    if face and not (agent and face["numero"] == agent["numero"]):
        return face["nome"]
    return "sem coordenador"


def _session(store, session):
    try:
        data = json.loads((store.root / "local" / "sessoes" / (session + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _put(store, session, provider, conversation, field, value, when=None):
    path = _file(store, conversation)
    item = _read(path)
    old = item.get(field) or {}
    if old and all(old.get(key) == value[key] for key in value):
        return  # o mesmo aviso de novo não recomeça a contagem
    item.update(conversa=conversation, provedor=provider, sessao=session, atualizado=_now(when))  # só o do evento: o hook não lê o quadro
    item[field] = dict(value, desde=_now(when))
    atomic_write(path, json.dumps(item, ensure_ascii=False))


def stopped(store, session, provider, conversation, message, when=None):
    """Fim de resposta: o chat voltou a falar, então a parada acabou; pergunta nova vale no lugar da anterior."""
    if not str(provider).startswith("claude"):
        return  # sem a conversa para ler, a espera nunca sairia da lista
    clear(store, conversation, ("parada",), when)
    left = decisions.decision(message or "")
    if left:
        _put(store, session, provider, conversation, "pergunta", dict(texto=left["texto"], recomendacao=left["recomendacao"]), when)


def halted(store, session, provider, conversation, kind, tool="", when=None):
    _put(store, session, provider, conversation, "parada", dict(tipo=kind, ferramenta=tool), when)


def clear(store, conversation, fields=("parada", "pergunta"), when=None, since=None):
    """`parada` quando o chat volta a trabalhar; as duas quando a pessoa escreve. Com `since` ({campo: desde}), só sai a
    espera que foi conferida: a que o chat gravou depois fica."""
    path = _file(store, conversation)
    if not any(field in _read(path) for field in fields):
        return
    claim = path.with_name("%s.%d-%d.limpando" % (path.stem, os.getpid(), threading.get_ident()))
    try:
        os.replace(path, claim)  # tira o arquivo do caminho de uma vez: o que o chat gravar agora é outro
    except OSError:
        return  # em uso: a próxima leitura tenta de novo
    item = _read(claim)
    done = [item.pop(field) for field in fields
            if field in item and (since is None or item[field]["desde"] == since.get(field))]
    if "parada" in item or "pergunta" in item:
        try:
            with open(path, "x", encoding="utf-8") as handle:  # só se o chat não gravou outra nesse meio
                handle.write(json.dumps(item, ensure_ascii=False))
        except FileExistsError:
            pass
    claim.unlink(missing_ok=True)
    now = when or datetime.datetime.now().astimezone()
    for wait in done:
        minutes = round((now - datetime.datetime.fromisoformat(wait["desde"])).total_seconds() / 60, 1)
        line = dict(ts=_now(now), tipo=wait.get("tipo", "pergunta"), minutos=minutes)
        with open(store.root / ANSWERED, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def settle(store):
    """Tira o que a conversa mostra que já passou. A mensagem automática ou de outro chat não responde pergunta."""
    from notices import own_prompt
    files = None
    for conversation, item in records(store).items():
        files = conversations._files() if files is None else files
        path = files.get(conversation)
        if not path:
            continue
        seen = {field: item[field]["desde"] for field in ("parada", "pergunta") if field in item}
        since = {field: rounds._moment(value) for field, value in seen.items()}
        rows = list(rounds._lines(path, decisions.TAIL))
        marked = any('"origin":{' in row for row in rows)  # o histórico antigo não diz quem falou
        for row in rows:
            try:
                line = json.loads(row)
            except ValueError:
                continue
            if not isinstance(line, dict) or line.get("isSidechain") or line.get("isMeta"):
                continue
            moment = rounds._moment(line.get("timestamp")) if line.get("timestamp") else None
            if not moment:
                continue
            message = line.get("message") if isinstance(line.get("message"), dict) else {}
            content = message.get("content")
            blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
            said = content if isinstance(content, str) else " ".join(str(block.get("text") or "") for block in blocks)
            person = (conversations._person(line) and (not marked or decisions._typed(line))
                      and not decisions._interrupted(message) and own_prompt(said))
            worked = line.get("type") == "assistant" or any(block.get("type") == "tool_result" for block in blocks)
            fields = ("parada", "pergunta") if person else ("parada",) if worked else ()
            done = tuple(field for field in fields if field in since and moment > since[field])
            if done:
                clear(store, conversation, done, moment, seen)
                since = {field: value for field, value in since.items() if field not in done}


def pending(store):
    """(conversa, registro, tipo, dados) de cada chat parado; a parada vale mais que a pergunta guardada.

    O card e o coordenador são achados aqui, na leitura, pela conversa."""
    for conversation, item in records(store).items():
        found = item.get("parada") or item.get("pergunta")
        if found:
            task = _session(store, item.get("sessao") or "").get("ativa")
            item = dict(item, tarefa=task, coordenador=_coordinator(store, item.get("provedor"), conversation, task))
            yield conversation, item, found.get("tipo", "pergunta"), found


def text(kind, found):
    if kind == "pergunta":
        return found.get("texto") or KINDS[kind]
    return KINDS[kind] + (" para `%s`" % found["ferramenta"] if found.get("ferramenta") else "")


def relayed(item):
    """Pergunta de chat que um coordenador responde: aparece na tela com o nome dele, sem aviso do sistema. Permissão,
    interrupção e pergunta sem coordenador só a pessoa resolve."""
    return (item["origem"] == "chat" and item.get("espera") in (None, "pergunta")
            and item.get("coordenador") not in (None, "sem coordenador"))


def young(since, now=None):
    """Espera com menos de 10 minutos: aparece na tela, mas ainda não avisa."""
    now = now or datetime.datetime.now().astimezone()
    return bool(since) and (now - datetime.datetime.fromisoformat(since)).total_seconds() < AFTER
