"""Decisão que o agente grava em campos curtos (#1079), para a tela não adivinhar a pergunta no chat.

Fica só nesta máquina, em `local/`, e vale para as frentes de `tasks.decisoes_gravadas`. A contagem não guarda texto.
"""
import datetime
import hashlib
import json
import re
from pathlib import Path

from . import agents, rounds
from .store import atomic_write, slug

PATH = Path("local", "decisoes-gravadas.json")
KEPT, COUNTED = 500, 5000
LIMITS = dict(pergunta=140, sobre=200, recomendacao=140, se_sim=140, se_nao=140)
FIELDS = (*LIMITS, "prazo")
REFUSED, WARNED, RECORDED = "recusada", "aviso", "gravada"
POINTS = re.compile(r"\b(?:abaixo|acima)\b(?! d[aeo]s?\b)", re.I)  # "abaixo de 2%" não aponta para o texto do chat
CODE = re.compile(r"(?<!\w)[@#]\d+")
NAMED = re.compile(r"\w{3,}[^\w()]*\([@#]\d+\)")  # o nome e, entre parênteses, o código


def _now():
    return datetime.datetime.now().astimezone().isoformat()


def _usable(item):
    """Um item estragado não derruba a leitura dos outros."""
    if not isinstance(item, dict):
        return False
    texts = lambda *names: all(isinstance(item.get(name), str) for name in names)
    return (texts("id", "conversa", "pergunta", "recomendacao", "gravada") and isinstance(item.get("posicao"), int) and bool(rounds._moment(item["gravada"]))
            and (item.get("encerrada") is None or bool(rounds._moment(item["encerrada"]))) and all(item.get(name) is None or texts(name) for name in (*FIELDS, "tarefa")))


def load(store):
    """Arquivo que existe e não pôde ser lido levanta o erro: gravar por cima apagaria as decisões."""
    try:
        data = json.loads((store.root / PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return dict(itens=[], contagem=[])
    if not isinstance(data, dict) or not isinstance(data.get("itens"), list) or not isinstance(data.get("contagem"), list):
        raise ValueError("Registro das decisões gravadas ilegível: " + str(store.root / PATH))
    return dict(data, itens=[item for item in data["itens"] if _usable(item)])


def _save(store, data, event=None):
    if event:
        data["contagem"].append([_now(), event])
    path = store.root / PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(dict(itens=data["itens"][-KEPT:], contagem=data["contagem"][-COUNTED:]), ensure_ascii=False))


def listed(cfg, front):
    """A frente está em `tasks.decisoes_gravadas`. Sem a lista, nenhuma está."""
    plain = lambda name: slug(str(name).lstrip("+"))
    return bool(front) and plain(front) in map(plain, (cfg or {}).get("decisoes_gravadas") or ())


def _chat(conversation):
    """Os ids do mesmo chat: o aplicativo continua a conversa com outro id."""
    return [conversation, *agents._earlier_conversations(conversation)]


def _front(store, chat):
    try:
        from . import fronts
    except ImportError:  # plugins separados: sem a parte de Agentes
        return None
    agent = next(filter(None, (agents.find_chat(store, "claude", conversation) for conversation in chat)), None)
    face = fronts.identities(store)[0].get(agents.reference(agent)) if agent else None
    return face and face["nome"]


def problems(fields):
    """Tudo o que falta corrigir, de uma vez: cada recusa custa outra chamada ao agente."""
    found = []
    for key, limit in LIMITS.items():
        text, name = fields.get(key, ""), "--" + key.replace("_", "-")
        if not text and key != "se_nao":
            found.append("falta %s" % name)
        if len(text) > limit:
            found.append("%s tem %d caracteres, e o limite é %d" % (name, len(text), limit))
        if POINTS.search(text):
            found.append('%s diz "abaixo" ou "acima", escreva do que se trata' % name)
        if CODE.search(NAMED.sub("", text)):
            found.append('%s cita um código sem o nome, escreva como em "a chave nova (@12)"' % name)
    question = fields.get("pergunta", "")
    if question and (not question.endswith("?") or question.count("?") > 1 or re.search(r"[.!]\s+[A-ZÀ-Ý]", question)):
        found.append("--pergunta é uma frase só, com uma interrogação, no fim")
    if fields.get("prazo"):
        try:
            datetime.datetime.strptime(fields["prazo"], "%Y-%m-%d")
        except ValueError:
            found.append("--prazo é AAAA-MM-DD")
    return found


def record(store, cfg, raw, conversation, instead=None):
    """Grava a decisão da conversa. A mesma pergunta é atualizada; `instead` encerra a que esta substitui."""
    from . import conversations
    fields = {key: " ".join(value.split()) for key, value in raw.items() if value and value.strip()}
    path = conversations._files().get(str(conversation or "").lower())
    if not path:
        raise ValueError("Só uma conversa do Claude deste computador grava decisão")
    chat = _chat(conversation)
    if not listed(cfg, _front(store, chat)):
        raise ValueError("Gravar decisão está desligado para esta frente (tasks.decisoes_gravadas); escreva a pergunta no chat")
    with store.lock():
        data, found = load(store), problems(fields)
        if fields.get("tarefa"):
            try:
                fields["tarefa"] = store.get(store.resolve(fields["tarefa"]))["data"]["id"]
            except (KeyError, ValueError):
                found.append("--tarefa não existe")
        old = next((item for item in data["itens"] if instead and item["id"] == instead), None)
        if instead and not old:
            found.append("--no-lugar não é uma decisão gravada")
        if found:
            _save(store, data, REFUSED)
            raise ValueError("Decisão recusada: " + "; ".join(found))
        equal = [item for item in data["itens"] if item["conversa"] in chat and item["pergunta"] == fields["pergunta"]]
        identifier = equal[-1]["id"] if equal else hashlib.sha256("\0".join(("gravada", conversation, fields["pergunta"])).encode()).hexdigest()[:16]
        when = _now()
        if old:
            old["encerrada"] = when
        data["itens"] = [item for item in data["itens"] if item not in equal]
        data["itens"].append(dict(fields, id=identifier, conversa=conversation, gravada=when, posicao=path.stat().st_size))
        _save(store, data, RECORDED)
    return dict(gravada=identifier)


def withdraw(store, identifier):
    with store.lock():
        data = load(store)
        found = next((item for item in data["itens"] if item["id"] == identifier), None)
        if not found:
            raise KeyError("Decisão gravada inexistente: %s" % identifier)
        when, today = _now(), agents.current_conversations([item["conversa"] for item in data["itens"] if item["pergunta"] == found["pergunta"]])
        chat = lambda item: today.get(item["conversa"], item["conversa"])
        for item in data["itens"]:  # a mesma pergunta, gravada antes de o aplicativo dizer que o chat mudou de id
            if item["pergunta"] == found["pergunta"] and chat(item) == chat(found):
                item["encerrada"] = when
        _save(store, data)
    return dict(retirada=identifier)


def totals(store):
    """Contagem para as métricas, no total e por dia, sem texto das decisões."""
    names, days = {RECORDED: "gravadas", REFUSED: "recusadas", WARNED: "avisos"}, {}
    total = dict.fromkeys(names.values(), 0)
    for when, event in load(store)["contagem"]:
        for counts in (total, days.setdefault(when[:10], dict.fromkeys(names.values(), 0))):
            counts[names[event]] += 1
    return dict(total, dias=days)


def same(question, text):
    """A pergunta gravada aparece inteira no texto, sem contar pontuação e maiúsculas."""
    plain = lambda value: " %s " % re.sub(r"\W+", " ", value or "").lower().strip()
    return plain(question) in plain(text)


_spoke = {}  # {(arquivo, decisão, gravação): (até onde leu, hora da fala)}


def answered(path, item):
    """Hora em que a pessoa escreveu na conversa depois da gravação, ou None. Lê só o que a conversa acrescentou.

    Recado de outro agente e aviso automático não contam."""
    from . import conversations, decisions
    key, own = (path, item["id"], item["gravada"]), path.stem.lower() == item["conversa"].lower()
    position, found = _spoke.get(key) or (item["posicao"] if own else 0, None)  # em outro arquivo, a posição não vale
    if found:
        return found
    try:
        with open(path, "rb") as handle:
            handle.seek(position)
            data = handle.read()
    except OSError:
        return None
    data = data[:data.rfind(b"\n") + 1]  # a última linha pode estar pela metade
    recorded = rounds._moment(item["gravada"])
    for row in data.decode("utf-8", errors="replace").split("\n"):
        if '"type":"user"' not in row and '"queued_command"' not in row:
            continue
        try:
            line = json.loads(row)
        except ValueError:
            continue
        if isinstance(line, dict) and not line.get("isSidechain") and decisions._typed(line) and conversations._person(line):
            moment = rounds._moment(line.get("timestamp"))
            if moment and moment > recorded:
                found = moment
                break
    _spoke[key] = position + len(data), found
    return found


def missing(store, cfg, conversation, text, since, wait=None):
    """A resposta deixou `text` para a pessoa e nada foi gravado depois de `since`. Conta o aviso e devolve True."""
    chat = _chat(conversation)
    if not listed(cfg, _front(store, chat)):
        return False
    with store.lock(wait):
        data = load(store)
        for item in data["itens"]:  # a mesma pergunta já gravada não é cobrada de novo, nem depois de uma fala da pessoa
            if item["conversa"] in chat and (item["gravada"] >= since or not item.get("encerrada") and same(item["pergunta"], text)):
                return False
        _save(store, data, WARNED)
    return True
