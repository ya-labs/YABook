"""Chat parado esperando a pessoa (#995).

Pergunta e interrupção são lidas da própria conversa (`decisions._chats`). Aqui fica só o pedido de permissão, que a
conversa não mostra: um arquivo por conversa, gravado pelo hook sem a trava dos cards e sem ler o quadro. Vale nesta
máquina, para conversas do Claude."""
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
_trails = {}  # arquivo da conversa -> (data e tamanho, o que ele mostra): não relê o que não mudou


def _file(store, conversation):
    return store.root / FOLDER / (re.sub(r"[^A-Za-z0-9._-]", "-", str(conversation)) + ".json")


def _read(path):
    """O registro, ou {} quando o arquivo não tem o formato esperado."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        since = datetime.datetime.fromisoformat(data["desde"])
        if since.tzinfo and isinstance(data["conversa"], str) and isinstance(data["ferramenta"], str):
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {}


def records(store):
    """{conversa: pedido de permissão}. O que passou do prazo das decisões sai da pasta, mesmo ilegível."""
    folder, found = store.root / FOLDER, {}
    limit = datetime.datetime.now().astimezone() - datetime.timedelta(days=decisions.DAYS)
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        item = _read(path)
        try:
            old = (datetime.datetime.fromisoformat(item["desde"]) < limit) if item else path.stat().st_mtime < limit.timestamp()
            if old:
                path.unlink(missing_ok=True)
                continue
        except OSError:
            continue
        if item:
            found[item["conversa"]] = item
    return found


def halted(store, provider, conversation, tool="", when=None):
    """Cada pedido regrava a hora: o anterior já foi resolvido, ou o chat não teria chegado a este."""
    if not str(provider).startswith("claude"):
        return  # sem a conversa para ler, a espera nunca sairia da lista
    since = (when or datetime.datetime.now().astimezone()).isoformat()
    atomic_write(_file(store, conversation), json.dumps(dict(conversa=conversation, ferramenta=tool, desde=since), ensure_ascii=False))


def clear(store, conversation, since=None, when=None):
    """Tira o pedido. Com `since`, só o que foi conferido: o que o chat gravou depois fica."""
    path = _file(store, conversation)
    claim = path.with_name("%s.%d-%d.limpando" % (path.stem, os.getpid(), threading.get_ident()))
    try:
        os.replace(path, claim)  # tira o arquivo do caminho de uma vez: o que o chat gravar agora é outro
    except OSError:
        return  # já saiu, ou em uso: a próxima leitura tenta de novo
    item = _read(claim)
    if item and since and item["desde"] != since:
        try:
            with open(path, "x", encoding="utf-8") as handle:  # só se o chat não gravou outro nesse meio
                handle.write(json.dumps(item, ensure_ascii=False))
        except FileExistsError:
            pass
        item = {}
    claim.unlink(missing_ok=True)
    if item:
        now = when or datetime.datetime.now().astimezone()
        minutes = round((now - datetime.datetime.fromisoformat(item["desde"])).total_seconds() / 60, 1)
        with open(store.root / ANSWERED, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(ts=now.isoformat(timespec="seconds"), tipo="permissao", minutos=minutes)) + "\n")


def _trail(path):
    """(falas da pessoa, momentos de trabalho, ferramentas pedidas, ferramentas respondidas) do fim da conversa."""
    from notices import own_prompt
    try:
        stat = path.stat()
    except OSError:
        return [], [], [], {}
    mark = stat.st_mtime_ns, stat.st_size
    known = _trails.get(path)
    if known and known[0] == mark:
        return known[1]
    persons, worked, uses, results = [], [], [], {}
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
        typed = conversations._person(line) and (not marked or decisions._typed(line)) and own_prompt(said)
        if typed or decisions._interrupted(message):  # parar o chat também encerra o pedido
            persons.append(moment)
        for block in blocks:
            if block.get("type") == "tool_use":
                uses.append((block.get("id"), block.get("name"), moment))
            elif block.get("type") == "tool_result":
                results[block.get("tool_use_id")] = moment
        if line.get("type") == "assistant" or any(block.get("type") == "tool_result" for block in blocks):
            worked.append(moment)
    found = persons, worked, uses, results
    _trails[path] = mark, found
    return found


def _ended(path, tool, since):
    """Quando o pedido deixou de esperar, ou None.

    Sai quando a pessoa escreve, ou quando a ferramenta pedida tem resultado; outra que termina em paralelo não tira.
    Sem achar a ferramenta na conversa, sai com qualquer trabalho posterior."""
    persons, worked, uses, results = _trail(path)
    if later := [moment for moment in persons if moment > since]:
        return min(later)
    turn = max((moment for moment in persons if moment <= since), default=None)
    asked = [use for use, name, moment in uses if name == tool and moment <= since and (not turn or moment > turn)
             and not (use in results and results[use] <= since)]  # respondido antes do pedido: não é o dele
    if asked:
        return max(results[use] for use in asked) if all(use in results for use in asked) else None
    return min((moment for moment in worked if moment > since), default=None)


def pending(store, files=None):
    """(conversa, arquivo da conversa, registro) de cada pedido de permissão aberto; o que já passou sai aqui."""
    found = records(store)
    files = conversations._files() if found and files is None else files
    for conversation, item in found.items():
        path = files.get(conversation.lower())
        if not path:
            continue
        end = _ended(path, item["ferramenta"], datetime.datetime.fromisoformat(item["desde"]))
        if end:
            clear(store, conversation, item["desde"], end)
        else:
            yield conversation, path, item


def text(tool):
    return "Pedido de permissão" + (" para %s" % tool if tool else "")


def coordinators(store, owners, cards):
    """(conversa, card) -> quem responde a pergunta do chat. O quadro é lido uma vez para a tela toda.

    Campo do cadastro, frente do agente, frente do card ativo ou ninguém. Quem abriu o chat não conta."""
    crew = {ref: front for front in reversed(fronts.listing(store)) for ref in fronts._crew(front)} if fronts else {}

    def of(conversation, task):
        agent = owners.get(("claude", conversation))
        if agent and agent.get("coordenador"):
            return agent["coordenador"]
        front = crew.get(agents.reference(agent)) if agent else None
        if front and front["agente"] and front["agente"] != agents.reference(agent):
            return "%s · %s" % (front["agente"], front["nome"])
        task = task or (agent or {}).get("frente")  # chat que ainda não escolheu card nesta sessão: o card do agente
        face = cards.get(task) if task else None
        if face and not (agent and face["numero"] == agent["numero"]):
            return face["nome"]
        return "sem coordenador"

    return of


def relayed(item):
    """Pergunta de chat que um coordenador responde: aparece na tela com o nome dele, sem aviso do sistema. Permissão,
    interrupção e pergunta sem coordenador só a pessoa resolve."""
    return item["origem"] == "chat" and not item.get("espera") and item.get("coordenador") not in (None, "sem coordenador")


def young(since, now=None):
    """Espera com menos de 10 minutos: aparece na tela, mas ainda não avisa."""
    moment = rounds._moment(since) if since else None
    now = now or datetime.datetime.now().astimezone()
    return bool(moment) and (now - moment).total_seconds() < AFTER
