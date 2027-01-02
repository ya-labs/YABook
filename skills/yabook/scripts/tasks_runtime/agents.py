"""Agentes `$n` do YABook Tasks (#693): a frente de trabalho de um chat, compartilhada entre provedores.

- `agentes/<máquina>-<n>.json`, versionado. O nome do arquivo inclui a máquina para duas máquinas que criam o
  mesmo número entre sincronizações não colidirem no Git; `lista` aponta números repetidos.
- O agente nasce na primeira rodada de uma conversa sem agente, com a tarefa ativa como frente.
- Claude e Codex se ligam ao mesmo `$n` com `agente vincular`; o agente guarda todos os chats, sem exclusividade.
- `local/chamadas.jsonl` (não versionado) diz à CLI de qual conversa veio o comando: o hook grava a conversa
  antes de cada chamada do Tasks. Com duas conversas na janela, a origem fica em branco, nunca errada.
"""
import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from background import read_many
from . import tree
from .store import atomic_write

try:
    import continuacao
except ImportError:  # plugins separados: sem a troca de conversa
    continuacao = None

FOLDER = "agentes"
CALLS = ("local", "chamadas.jsonl")
CALL_WINDOW = 15  # segundos entre o hook e a CLI
CALLS_KEPT = 200
RECENT_TASKS = 20
_SAFE = re.compile(r"[^a-z0-9-]+")
# Sinal do papel: `$n` desenvolvedor, `%n` coordenador e `>n` Orquestrador; o número é o mesmo agente. Na frente pode
# vir o símbolo colorido do nome do chat.
SIGNS = "$%>"
# O Orquestrador não tem frente nem dono gravado: é o chat com a bússola no começo do nome.
ORCHESTRATOR_MARK = "\U0001F9ED"
# Inclui ℹ️ e 1️⃣, feitos de letra ou dígito. As alternativas não se sobrepõem: repetição ambígua trava o nome longo.
_SYMBOL = r"(?:[^\w$%>@]|\u2139|\d\uFE0F?\u20E3)*"
# Símbolo na frente só vale junto do sinal: "#12", "+2" e "-2" não são agente.
_NUMBER = re.compile(r"^(?:%s[$%%>])?(\d+)$" % _SYMBOL)
_TAG = re.compile(r"^(?P<symbol>%s)(?P<sign>[$%%>])(?P<number>\d+)(?:@[\w-]+)?(?=$|[\s:·,.;)\-—])" % _SYMBOL)
_ROLE_FOLLOWS = re.compile(r"(?:@[\w-]+)?(?:\s+·|\s*$)")  # só assim o número de outro agente é trocado


def is_ref(text):
    """`$3`, `%3`, `>3` (com ou sem `@máquina`), e não o nome de uma frente."""
    value = str(text or "").strip().partition("@")[0]
    return any(sign in value for sign in SIGNS) and bool(_NUMBER.match(value))


def is_mark(text):
    """Símbolo que `numbered` aceita antes do sinal; com outro, o nome ganharia um segundo sinal."""
    return bool(_TAG.match("%s %%1" % text))


def orchestrates(title):
    """O nome do chat é o do Orquestrador."""
    return str(title or "").startswith(ORCHESTRATOR_MARK)


def chat_identity(people, agent, title):
    """Papel e frente de um chat, regra única da tela Agentes e da ficha do chat (#1103).

    O Orquestrador não tem frente nem cor: o chat dele leva a bússola no nome. Os demais vêm de `people`, o primeiro
    retorno de `fronts.identities`: o dono da frente é o coordenador, mesmo sem desenvolvedor."""
    if orchestrates(title):
        number = re.search(r"[%s](\d+)" % re.escape(SIGNS), str(title))
        return dict(nome="Orquestrador", cor=None, numero=agent["numero"] if agent else int(number.group(1)) if number else None,
                    papel="orquestrador")
    return people.get(reference(agent)) if agent else None


def _now(when=None):
    return (when or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")


def _machine(value):
    return _SAFE.sub("-", (value or "local").lower()).strip("-") or "local"


def parse(ref):
    """`$3`, `%3`, `>3`, `3` ou 3 viram 3."""
    match = _NUMBER.match(str(ref).strip())
    if not match:
        raise ValueError("Agente inválido: %r; use $n" % ref)
    return int(match.group(1))


def _files(store):
    return sorted((Path(store.root) / FOLDER).glob("*.json"))


def all_agents(store):
    def read(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    found, paths = [], list(_files(store))
    for path, data in zip(paths, read_many(paths, read)):
        if isinstance(data, dict) and isinstance(data.get("numero"), int):
            data["_arquivo"] = path.name
            found.append(data)
    return sorted(found, key=lambda item: (item["numero"], item.get("criado", "")))


def by_key(store, key):
    """Agente pela chave do quadro: o arquivo (`casa-1.json`), que distingue números repetidos, ou `$n[@máquina]`."""
    key = str(key or "").strip()
    if key.endswith(".json"):
        found = next((item for item in all_agents(store) if item.get("_arquivo") == key), None)
        if found is None:
            raise ValueError("Agente inexistente: %s" % key)
        return found
    return get(store, key)


def sheet(store, key, now=None):
    """Ficha do agente para o quadro (#738): o contexto do `retomar`, os chats com o aviso de uso
    concorrente e os lembretes do agente que já valem e ainda não foram concluídos."""
    from . import model_usage, reminders
    data = by_key(store, key)
    ref = reference(data)
    result = resume(store, ref)
    chats = sorted(data.get("chats", []), key=lambda chat: chat.get("ultimo") or chat.get("desde") or "", reverse=True)
    recent = [chat for chat in chats if _recent(chat.get("ultimo") or chat.get("desde"), now, 7200)]
    targets = {"$%d" % data["numero"], ref} | former_refs(store, data["numero"])  # sem a máquina nos lembretes anteriores à #820
    pending = [item for item in reminders.pending(store.root)
               if item["destino"]["tipo"] == "agente" and item["destino"]["valor"] in targets and reminders.is_due(item)]
    return dict(result, chave=data.get("_arquivo"), referencia=ref, chamado=tickets(store, [data]).get(ref), chats=chats,
                aviso_concorrente=len(recent) > 1, lembretes=sorted(pending, key=lambda item: item["criado"]),
                uso_modelos=model_usage.by_agent(store, data))


def board_list(store, include_done=False):
    """Agentes para a visão Agentes do quadro (#739): frente resolvida com `pessoal` e a cadeia de
    ancestrais (para o recorte por épico), provedores, última atividade e
    lembretes do agente que já valem e não foram entregues. Ordem: última atividade primeiro."""
    from . import reminders, tree
    try:
        from . import fronts
        people = fronts.identities(store)[0]
    except ImportError:  # plugins separados
        people = {}
    index = tree.index_of(store.view())
    waiting = {}
    for item in reminders.pending(root=store.root):
        if item["destino"]["tipo"] == "agente" and not item.get("entregue_a") and reminders.is_due(item):
            waiting[item["destino"]["valor"]] = waiting.get(item["destino"]["valor"], 0) + 1
    numbers = {}
    for data in all_agents(store):
        numbers[data["numero"]] = numbers.get(data["numero"], 0) + 1
    result = []
    for data in all_agents(store):
        if not include_done and data.get("estado") != "ativo":
            continue
        front = index.get(data.get("frente"))
        chats = data.get("chats", [])
        last = max([data.get("atualizado") or ""] + [chat.get("ultimo") or chat.get("desde") or "" for chat in chats])
        result.append(dict(
            chave=data.get("_arquivo"), numero=data["numero"], maquina=data.get("maquina"), estado=data.get("estado"),
            referencia=reference(data) if numbers[data["numero"]] > 1 else "$%d" % data["numero"],
            identidade=people.get(reference(data)),
            provedores=sorted({chat.get("provedor") for chat in chats if chat.get("provedor")}),
            ultima_atividade=last or None,
            frente=dict(id=front["id"], numero=front.get("numero"), titulo=front.get("titulo"),
                        pessoal=tree.personal(front, index),
                        cadeia=[item["id"] for item in tree.chain(front, index)]) if front else None,
            lembretes_aguardando=sum(waiting.get(ref, 0) for ref in
                                     {"$%d" % data["numero"], reference(data)} | former_refs(store, data["numero"]))))
    return sorted(result, key=lambda item: item["ultima_atividade"] or "", reverse=True)


def tickets(store, items, index=None):
    """{agente: código do chamado} dos chats abertos para um chamado: as telas mostram o código no lugar do `$n` (#1219).

    Quem tem cargo gravado ou é dono de frente fica de fora: continua com o número, mesmo que a frente dele seja um chamado."""
    index = tree.index_of(store.view()) if index is None else index
    found = {reference(data): code for data in items if not (data.get("equipe") or {}).get("cargo")
             and (code := tree.inherited(index.get(data.get("frente")) or {}, index, "demanda"))}
    if not found:
        return {}
    try:
        from . import fronts
        crew = {owner for item in fronts.listing(store) for owner in (item["agente"], item["desenvolvedor"])}
    except ImportError:  # plugins separados
        crew = set()
    return {ref: str(code) for ref, code in found.items() if ref not in crew}


def reference(data):
    return "$%d@%s" % (data["numero"], _machine(data.get("maquina")))


def get(store, number, loaded=None):
    """`loaded`: a lista de `all_agents` já lida, para quem procura vários de uma vez."""
    value, _, machine = str(number).strip().partition("@")
    number = parse(value)
    matches = [item for item in (all_agents(store) if loaded is None else loaded) if item["numero"] == number
               and (not machine or _machine(item.get("maquina")) == machine)]
    if not matches:
        raise KeyError("Agente inexistente: $%d" % number)
    if len(matches) > 1:
        raise ValueError("Agente ambíguo: use " + " ou ".join(reference(item) for item in matches))
    return matches[0]


def save(store, data):
    name = data.get("_arquivo") or "%s-%d.json" % (_machine(data.get("maquina")), data["numero"])
    data = {key: value for key, value in data.items() if key != "_arquivo"}
    atomic_write(Path(store.root) / FOLDER / name, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    data["_arquivo"] = name
    return data


def find_chat(store, provider, conversation):
    """Agente ligado a esta conversa, ou None."""
    if not conversation:
        return None
    for item in all_agents(store):
        if item.get("estado") == "mesclado":
            continue
        if any(chat.get("provedor") == provider and chat.get("conversa") == conversation for chat in item.get("chats", [])):
            return item
    return None


def app_folders():
    """Pastas de dados do aplicativo Claude neste PC."""
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return [*(local / "Claude-Data").glob("*"), Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Claude"]
    return [Path.home() / "Library/Application Support/Claude", Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"]


def _app_records(texts, needle):
    """Registros do aplicativo que citam `needle`; o que não tiver o formato esperado fica de fora, como ausente."""
    for text in texts:
        if needle in text:
            try:
                data = json.loads(text)
            except ValueError:
                continue
            if isinstance(data, dict):
                yield data


# O que o Tasks usa de um registro do aplicativo: o arquivo inteiro passa de cem vezes isto.
APP_FIELDS = ("sessionId", "cliSessionId", "title", "lastActivityAt", "originCwd", "cwd", "workedBranches", "isArchived", "forkedFromSessionId",
              "spawnedFrom", "displayParentSessionId", "priorCliSessionIds", "priorCliSessionLeftAt", "adoptedFromOtherSurface")
_app_known = {}  # {registro: (marca, texto só com `APP_FIELDS`)}


def app_records(folders):
    """[(arquivo, texto JSON com `APP_FIELDS`)] dos chats do aplicativo; cada arquivo só é relido quando muda.

    O que está sendo regravado e não pôde ser lido vale como estava: o chat não some."""
    found = []
    for folder in folders:
        for path in folder.glob("claude-code-sessions/*/*/local_*.json"):
            known = _app_known.get(path)
            try:
                stat = path.stat()
                mark = stat.st_mtime_ns, stat.st_size, stat.st_ino
                if not known or known[0] != mark:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    slim = {key: data[key] for key in APP_FIELDS if key in data} if isinstance(data, dict) else None
                    known = _app_known[path] = mark, json.dumps(slim)
            except (OSError, ValueError):
                pass
            if known:
                found.append((path, known[1]))
    return found


def _in_app(texts, conversation):
    """Algum chat do aplicativo tem, ou teve, esta conversa."""
    return any(conversation == data.get("cliSessionId") or conversation in (data.get("priorCliSessionIds") or ())
               for data in _app_records(texts, conversation))


def _app_texts():
    return [text for _, text in app_records(app_folders())]


def _earlier_conversations(conversation, texts=None):
    """Ids que o mesmo chat do aplicativo já usou, do que ele deixou por último para o mais antigo.

    O fork é outro chat e não conta. O aplicativo também lista como anterior a conversa que hoje é de outro chat: essa
    é ignorada. O índice que ele faz de um transcript antigo não é outro chat."""
    texts = _app_texts() if texts is None else texts
    left, own, departed = {}, [], {}
    for data in _app_records(texts, conversation):
        prior = data.get("priorCliSessionIds")
        if data.get("cliSessionId") != conversation or data.get("forkedFromSessionId") or not isinstance(prior, list):
            continue
        own.append(data.get("sessionId"))
        moments = data.get("priorCliSessionLeftAt")
        moments = moments if isinstance(moments, dict) else {}
        ids = [(position, old) for position, old in enumerate(prior) if isinstance(old, str) and old and old != conversation]
        # Só ordena pela hora de saída se todos tiverem uma; faltando em parte, vale a ordem da lista.
        timed = all(isinstance(moments.get(old), (int, float)) for _, old in ids)
        for position, old in ids:
            if isinstance(moments.get(old), (int, float)):
                departed[old] = max(moments[old], departed.get(old, moments[old]))
            key = (moments[old] if timed else 0, position)
            left[old] = max(key, left.get(old, key))
    def index_only(data, old):  # o índice do transcript antigo: parado desde antes de o chat sair daquele id
        active = data.get("lastActivityAt")
        return bool(data.get("adoptedFromOtherSurface") and data.get("sessionId") == "local_" + old
                    and isinstance(active, (int, float)) and active < departed.get(old, active))

    for old in list(left):
        if any(data.get("cliSessionId") == old and data.get("sessionId") not in own and not index_only(data, old)
               for data in _app_records(texts, old)):
            del left[old]
    if continuacao and not _in_app(texts, conversation):  # o vínculo da troca (#1327) só vale fora do aplicativo
        return continuacao.fora(conversation)
    return sorted(left, key=left.get, reverse=True)


def current_conversations(conversations):
    """{id antigo: id de hoje} das conversas que o aplicativo continuou com outro id."""
    texts, found = _app_texts() if conversations else [], {}
    for old in set(conversations):
        for data in _app_records(texts, old):
            new = data.get("cliSessionId")
            if isinstance(new, str) and new != old and old in _earlier_conversations(new, texts):
                found[old] = new
        if continuacao and old not in found and not _in_app(texts, old) and (new := continuacao.seguinte(old)) \
                and not _in_app(texts, new):  # fora do aplicativo, só o vínculo da troca (#1327)
            found[old] = new
    return found


def continued(store, provider, machine, conversation, when=None):
    """Agente do mesmo chat quando o aplicativo troca o id da conversa (ao compactar, por exemplo), já ligado ao id novo.

    Sem isso o chat vira outro `$n`. Vale o dono do id deixado por último, que respeita um `vincular` feito depois."""
    if provider != "claude" or not conversation:
        return None
    data = next(filter(None, (find_chat(store, provider, old) for old in _earlier_conversations(conversation))), None)
    if data is None:
        return None
    stamp = _now(when)
    data.setdefault("chats", []).append(dict(provedor=provider, maquina=machine or "", conversa=conversation,
                                              desde=stamp, ultimo=stamp))
    data["atualizado"] = stamp
    return save(store, data)


def current_number(store, number):
    """O número que vale hoje: o próprio ou, se ele foi unido, o de quem ficou."""
    loaded = all_agents(store)
    seen = set()
    while number not in seen and not any(i["numero"] == number and i.get("estado") != "mesclado" for i in loaded):
        seen.add(number)
        number = next((i["mesclado_em"] for i in loaded if i["numero"] == number and i.get("unido")), number)
    return number


def former_refs(store, number):
    """Como os recados chamavam os números unidos em `number`: `$n@máquina` e, sem outro dono do número, `$n`."""
    loaded = all_agents(store)
    live = {item["numero"] for item in loaded if item.get("estado") != "mesclado"}
    wanted, found = {number}, set()
    for _ in loaded:
        for item in loaded:
            if item.get("unido") and item.get("mesclado_em") in wanted:
                wanted.add(item["numero"])
                found.add(reference(item))
                if item["numero"] not in live:
                    found.add("$%d" % item["numero"])
    return found


def merge(store, source, target, preview=False, working=False):
    """Une o registro duplicado `source` em `target`. Nada é apagado: o duplicado fica como mesclado, com o que tinha.

    Repetir não muda nada; uma falha no meio é terminada pela repetição, porque o destino é gravado primeiro."""
    with store.lock():
        gone, kept = get(store, source), get(store, target)
        if gone["_arquivo"] == kept["_arquivo"]:
            raise ValueError("Informe dois agentes diferentes")
        if kept.get("estado") == "mesclado":
            raise ValueError("$%d já foi mesclado em $%s" % (kept["numero"], kept.get("mesclado_em")))
        if gone.get("estado") == "mesclado" and gone.get("mesclado_em") != kept["numero"]:
            raise ValueError("$%d já foi mesclado em $%s" % (gone["numero"], gone.get("mesclado_em")))
        if kept.get("estado") == "concluido":
            raise ValueError("$%d está concluído; una em um agente ativo" % kept["numero"])
        known = {(chat.get("provedor"), chat.get("conversa")) for chat in kept.get("chats", [])}
        chats = [chat for chat in gone.get("chats", []) if (chat.get("provedor"), chat.get("conversa")) not in known]
        tasks = [item for item in gone.get("tarefas", []) if item not in kept.get("tarefas", [])]
        finds = [item for item in gone.get("achados", []) if item not in kept.get("achados", [])]
        result = dict(de=gone["numero"], para=kept["numero"], chats=len(chats), tarefas=tasks)
        busy = [] if gone.get("estado") == "mesclado" else [
            item["numero"] for item in (gone, kept)
            if any(_recent(chat.get("ultimo"), None, 7200) for chat in item.get("chats", []))]
        notice = "%s usado nas últimas 2 horas; para unir assim mesmo, use --mesmo-trabalhando" % (
            " e ".join("$%d" % number for number in busy))
        if preview:
            return dict(result, previa=True, **(dict(trabalhando=busy, aviso=notice) if busy else {}))
        if busy and not working:
            raise ValueError(notice)
        if chats or tasks or finds:
            kept["chats"] = kept.get("chats", []) + chats
            kept["tarefas"] = (kept.get("tarefas", []) + tasks)[-RECENT_TASKS:]
            if finds:
                kept["achados"] = kept.get("achados", []) + finds
            kept["atualizado"] = _now()
            save(store, kept)
        if not gone.get("unido"):  # a marca separa a união pedida do registro que o `vincular` esvaziou
            gone.update(estado="mesclado", mesclado_em=kept["numero"], unido=True, atualizado=_now())
            save(store, gone)
        return result


def create(store, provider, machine, conversation, front, when=None):
    number = max((item["numero"] for item in all_agents(store)), default=0) + 1
    stamp = _now(when)
    data = dict(numero=number, estado="ativo", frente=front, maquina=machine or "", criado=stamp, atualizado=stamp,
                tarefas=[front] if front else [],
                chats=[dict(provedor=provider or "desconhecido", maquina=machine or "", conversa=conversation,
                            desde=stamp, ultimo=stamp)])
    return save(store, data)


def reserve(store, machine):
    """Número sem conversa: o papel existe antes de o primeiro chat assumi-lo."""
    return save(store, dict(create(store, None, machine, None, None), chats=[]))


def touch(store, data, provider, conversation, task, when=None):
    """Atualiza o último uso do chat e a lista de tarefas recentes."""
    stamp = _now(when)
    for chat in data.get("chats", []):
        if chat.get("provedor") == provider and chat.get("conversa") == conversation:
            chat["ultimo"] = stamp
    if task:
        recent = [item for item in data.get("tarefas", []) if item != task] + [task]
        data["tarefas"] = recent[-RECENT_TASKS:]
        data["frente"] = data.get("frente") or task  # criado pela mensagem, antes de haver tarefa ativa (#919)
    data["atualizado"] = stamp
    return save(store, data)


def ensure(store, provider, machine, conversation, task, when=None):
    """Agente desta conversa; cria na primeira rodada, com a tarefa como frente."""
    data = find_chat(store, provider, conversation) or continued(store, provider, machine, conversation, when)
    if data is None:
        return create(store, provider, machine, conversation, task, when)
    return touch(store, data, provider, conversation, task, when)


def bind(store, number, provider, machine, conversation, when=None):
    """Liga esta conversa ao agente `$n`; o agente criado sozinho para ela é mesclado."""
    target = get(store, number)
    if target.get("unido"):
        current = current_number(store, target["numero"])
        raise ValueError("$%d foi unido a outro agente; use $%d" % (target["numero"], current))
    stamp = _now(when)
    previous = find_chat(store, provider, conversation)
    if previous and previous["_arquivo"] != target["_arquivo"]:
        previous["chats"] = [chat for chat in previous.get("chats", [])
                             if not (chat.get("provedor") == provider and chat.get("conversa") == conversation)]
        if not previous["chats"] and not previous.get("achados"):
            previous["estado"], previous["mesclado_em"] = "mesclado", target["numero"]
        previous["atualizado"] = stamp
        save(store, previous)
        for task in previous.get("tarefas", []):
            if task not in target.setdefault("tarefas", []):
                target["tarefas"].append(task)
    if not any(chat.get("provedor") == provider and chat.get("conversa") == conversation for chat in target.get("chats", [])):
        target.setdefault("chats", []).append(dict(provedor=provider or "desconhecido", maquina=machine or "",
                                                   conversa=conversation, desde=stamp, ultimo=stamp))
    target["estado"], target["atualizado"] = "ativo", stamp
    others = [chat for chat in target["chats"] if chat.get("conversa") != conversation and _recent(chat.get("ultimo"), when, 7200)]
    saved = save(store, target)
    aviso = None
    if others:
        aviso = "Outro chat usou $%d nas últimas 2 horas (%s); os dois podem editar as mesmas tarefas." % (
            target["numero"], ", ".join(chat.get("provedor", "?") for chat in others))
    return saved, aviso


def _recent(value, when, seconds):
    try:
        moment = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    reference = when or datetime.datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return (reference - moment).total_seconds() <= seconds




def update(store, number, *, front=None, conclude=False, when=None):
    data = get(store, number)
    stamp = _now(when)
    if front:
        data["frente"] = front
        data["tarefas"] = [item for item in data.get("tarefas", []) if item != front] + [front]  # a última é a atual
    if conclude:
        data["estado"] = "concluido"
    data["atualizado"] = stamp
    return save(store, data)


def listing(store, include_all=False):
    items = [item for item in all_agents(store) if include_all or item.get("estado") == "ativo"]
    counts = {}
    for item in all_agents(store):
        counts[item["numero"]] = counts.get(item["numero"], 0) + 1
    return dict(agentes=sorted(items, key=lambda item: item.get("atualizado", ""), reverse=True),
                numeros_repetidos=sorted(number for number, total in counts.items() if total > 1))


# Origem das chamadas da CLI ------------------------------------------------
def _calls(store):
    return Path(store.root).joinpath(*CALLS)


def mark_call(store, session, provider, conversation, number, when=None, subagent=False):
    """O hook registra a conversa logo antes de um comando do Tasks."""
    path = _calls(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-CALLS_KEPT:]
    except OSError:
        lines = []
    lines.append(json.dumps(dict(ts=_now(when), sessao=session, provedor=provider, conversa=conversation,
                                 agente_id=number, **(dict(sub=True) if subagent else {})), ensure_ascii=False))
    atomic_write(path, "\n".join(lines) + "\n")


def _marked(store):
    """Chamadas que o hook registrou, da mais antiga para a mais nova."""
    try:
        lines = _calls(store).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines[-CALLS_KEPT:]:
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


def recent_callers(store, when=None, window=CALL_WINDOW):
    """Conversas que chamaram a CLI na janela, por sessão."""
    return {item.get("sessao"): item for item in _marked(store) if _recent(item.get("ts"), when, window)}

# O comando recebe o id da conversa no ambiente. O Codex primeiro: aberto de dentro do Claude, ele traz os dois.
OWN_CONVERSATION = (("CODEX_THREAD_ID", "codex"), ("CLAUDE_CODE_SESSION_ID", "claude"))


def caller(store, when=None, window=CALL_WINDOW):
    """Conversa que chamou a CLI: a do ambiente; sem ela, só quando uma única conversa chamou na janela.

    Com as duas variáveis (um agente aberto dentro do outro), vale a conversa que o hook marcou por último.
    `sub`: a última chamada marcada pelo hook nesta conversa veio de um subagente, que traz o id do chat principal."""
    present = [(os.environ[variable], provider) for variable, provider in OWN_CONVERSATION if os.environ.get(variable)]
    if present:
        marked = _marked(store)
        last = {item.get("conversa"): position for position, item in enumerate(marked)}
        conversation, provider = max(present, key=lambda found: last.get(found[0], -1))  # empate: a primeira da lista
        latest = marked[last[conversation]] if conversation in last else {}
        found = find_chat(store, provider, conversation)  # o vínculo de agora vale mais que o número da marca
        number = found["numero"] if found else latest.get("agente_id")
        session = latest.get("sessao") or hashlib.sha256(conversation.encode()).hexdigest()  # o nome que o hook dá
        sub = bool(latest.get("sub")) and _recent(latest.get("ts"), when, window)
        return dict(sessao=session, provedor=provider, conversa=conversation, agente_id=number, **(dict(sub=True) if sub else {}))
    found = recent_callers(store, when, window)
    if len(found) != 1:
        return {}
    item = next(iter(found.values()))
    return {key: item[key] for key in ("sessao", "provedor", "conversa", "agente_id", "sub") if key in item}


def event_fields(store, origin=None):
    """Campos de autoria para os eventos do quadro. `origin`: o `caller` que já foi lido."""
    origin = caller(store) if origin is None else origin
    fields = dict(agente_id=origin.get("agente_id"), provedor=origin.get("provedor"), conversa=origin.get("conversa"))
    return {key: value for key, value in fields.items() if value}


TITLE_LIMIT = 40
OLD_TITLE = re.compile(r"^\$\d+(?:@[\w-]+)? (?:@\d+(?:\s|$)|·(?!\s+\+)(?:\s|$))")  # até a 0.33.0: `$n @n ...` ou `$n · ...`


def title(store, data, task_id=None):
    """Título automático do chat: `<código> <atividade>` da tarefa em andamento; sem ela, da frente."""
    index = tree.index_for(store, task_id, data.get("frente"))
    task = index.get(task_id) or index.get(data.get("frente"), {})
    code = tree.nearest_code(task, index)
    label = " ".join((task.get("titulo") or "").split())
    if len(label) > TITLE_LIMIT:
        label = label[:TITLE_LIMIT - 1].rstrip() + "…"
    return " ".join(filter(None, (str(code[1]) if code else "", label)))


def numbered(store, data, name):
    """Nome do chat com o número do agente, para os chats do Claude (#919).

    Nome que já traz o número, com qualquer sinal e símbolo na frente, volta igual. Com o número de outro agente, só o
    número muda. O `$n` posto antes de um número que já estava no nome é retirado. `$100 de desconto`, sem agente 100,
    é nome e ganha o número na frente.
    """
    numbers = {item["numero"] for item in all_agents(store)}
    own, name = data["numero"], name.strip()

    def tag(text):
        found = _TAG.match(text)
        return found if found and int(found.group("number")) in numbers else None

    found = tag(name)
    while found and found.group("sign") == "$" and not found.group("symbol"):
        rest = name[found.end():].lstrip()
        inner = tag(rest)
        # Depois de um prefixo, "$5 de desconto" é texto; número de agente é o próprio, o com símbolo ou o seguido de " · ".
        if not inner or not (int(inner.group("number")) == own or inner.group("symbol")
                             or _ROLE_FOLLOWS.match(rest, inner.end("number"))):
            break
        name, found = rest, inner
    # `$n` sem símbolo é o prefixo que o próprio YABook põe; nos demais, o que segue o número diz se é nome.
    ours = found and found.group("sign") == "$" and not found.group("symbol")
    if found and not ours and int(found.group("number")) != own and not _ROLE_FOLLOWS.match(name, found.end("number")):
        found = None  # ">3 dias sem resposta" é nome
    if not found:
        return ("$%d %s" % (own, name)).strip()
    return name[:found.start("number")] + str(own) + name[found.end("number"):]


def resume(store, number, rounds_per_task=3):
    """Contexto para retomar a frente do agente em outro chat, sem transcrição."""
    from . import rounds
    data = get(store, number)

    def card(task_id):
        try:
            task = store.get(task_id)
        except KeyError:
            return None
        info = {key: task["data"].get(key) for key in ("id", "numero", "titulo", "coluna", "proximo_passo",
                                                         "aguardando", "issue")}
        info["registro"] = [line for line in task["body"].splitlines() if line.startswith("- ")][-5:]
        info["rodadas"] = [{key: item.get(key) for key in ("ts", "agente", "agente_id", "resultado", "proxima_etapa")}
                           for item in rounds.history(store, task_id, rounds_per_task)]
        return info

    recent = [task for task in reversed(data.get("tarefas", [])) if task != data.get("frente")][:5]
    return dict(agente={key: value for key, value in data.items() if key not in ("_arquivo", "achados")},
                frente=card(data["frente"]) if data.get("frente") else None,
                tarefas_recentes=[item for item in map(card, recent) if item])
