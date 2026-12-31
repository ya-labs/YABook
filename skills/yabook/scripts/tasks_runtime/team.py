"""Cargo de um chat na equipe (#1103): "YABook assume <cargo>" pelo próprio chat, ou `task agente cargo` pelo coordenador.

O cargo fica no cadastro do agente, em `equipe`; cada troca acrescenta uma linha a `historico_equipe`. O número, as
tarefas e a frente do chat não mudam. Dono de frente é coordenador e não recebe outro cargo. "coordenador do +X" faz do
agente o dono de uma frente que já existe.
"""
import datetime
import re
import unicodedata
from pathlib import Path

from notices import own_prompt
from . import agents

ROLES = ("desenhista", "desenvolvedor")
NAMES = dict(desenhista="Desenhista de telas", desenvolvedor="Desenvolvedor", coordenador="Coordenador")
LIST = "desenhista de telas, desenvolvedor, coordenador do +X (os dois primeiros também com \"do +X\"; só \"+X\" é o coordenador dela)"
# Token explícito no começo da mensagem, nunca frase livre: "YABook assume", "$yabook assuma" ou a skill com barra, que
# chega ao hook como foi digitada. `ROLE_COMMAND`, no yabook_hook.py, é a cópia desta regra: mude as duas juntas.
COMMAND = re.compile(r"(?:[$/]?yabook(?::yabook)?|/anthropic-skills:yabook) assum[ae](?: |$)")
PENDING = "ficha_pendente"


def _plain(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).casefold().split())


def command(prompt):
    """O cargo pedido na primeira linha da mensagem, ou None quando ela não começa pelo comando.

    O arquivo aberto ou o trecho selecionado que o VS Code põe antes não conta como começo."""
    first = own_prompt(str(prompt or "")).split("\n", 1)[0]
    if not COMMAND.match(_plain(first)):
        return None
    words = first.split(None, 2)
    return words[2].strip() if len(words) > 2 else ""


def _key(name):
    """A chave da frente, o mesmo slug do nome do arquivo (`fronts._plain`): "Docs Web" e "docs-web" são a mesma."""
    from .store import slug
    return slug(str(name).lstrip("+"), limit=60)


def _named(rest, names):
    """A frente cadastrada com o nome mais longo com que `rest` (o texto depois do `+`) começa, pela chave do arquivo.

    `names`: nomes, ou pares (nome ou id, nome atual); devolve o nome atual com `+`."""
    words, found = str(rest).split(), None
    pairs = [(item, item) if isinstance(item, str) else tuple(item) for item in names]
    for size in range(min(len(words), 6), 0, -1):
        key = _key(" ".join(words[:size]).rstrip(".,;:!?"))
        if found := next((shown for name, shown in pairs if _key(name) == key), None):
            return "+" + str(found).lstrip("+")
    return None


def _fronts_said(text, names):
    """As frentes ditas, sem repetir: cada `+` vira uma cadastrada ou o token até o espaço; "+2 dias" não é frente."""
    said = []
    for mark in re.finditer(r"(?<![\w+])\+(?=\w)", text):
        front = _named(text[mark.end():], names) or re.match(r"\+[^\s.,;:!?]+", text[mark.start():]).group()
        if front[1:2].isdigit() and not _named(text[mark.end():], names):
            continue
        if _key(front) not in {_key(item) for item in said}:
            said.append(front)
    return said


def role(text, names=()):
    """(cargo, frente dita) de um texto, como ("desenhista", "+X"), ("desenvolvedor", None) ou ("coordenador", "+X").

    `names`: as frentes cadastradas. Depois do `+` vale a de nome mais longo, comparada pela chave do arquivo, para
    "+Fluxo Git" não virar "+Fluxo" nem "+Docs-Web" virar "+Docs"; sem nenhuma, o token até o espaço. A pontuação do fim
    sai: "coordenador do +Vendas, depois revise" dá "+Vendas". Duas frentes diferentes no pedido são recusadas.
    "+Vendas" sozinho é o coordenador dela; com mais texto não é, para "+Vendas, como desenhista" não trocar o dono."""
    text = str(text or "")
    said = _fronts_said(text, names)
    if len(said) > 1:
        raise ValueError("O pedido cita %d frentes; diga uma só, como \"coordenador do +X\"" % len(said))
    token = re.search(r"(?<![\w+])\+(?=\w)", text)
    base = _plain(text[:token.start()] if token else text).strip(" .,;:!?")
    base = re.sub(r"\s+(?:d[oa]|de)$", "", base)
    front = said[0] if said else None
    if base in ("desenhista", "desenhista de telas", "desenhista de tela", "desenhista de interface"):
        return "desenhista", front
    if base in ("desenvolvedor", "desenvolvedora", "dev"):
        return "desenvolvedor", front
    alone = front and not base and _key(text[token.end():].strip(" .,;:!?")) in {
        _key(name) for item in (front, *names) for name in ((item,) if isinstance(item, str) else item[:1])}
    if front and (alone or base in ("coordenador", "coordenadora")):
        return "coordenador", front
    return None, None


def front_names(store):
    """(nome, id ou nome antigo; nome atual) de cada frente, para achar a dita no pedido."""
    from . import fronts
    return [(name, item["nome"]) for item in fronts.listing(store)
            for name in (item["nome"], item["id"], *item.get("nomes_antigos", []))]


def unknown(text):
    return "Cargo não reconhecido: \"%s\". Cargos: %s." % (" ".join(str(text or "").split()) or "vazio", LIST)


def _now(when=None):
    return (when or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")


def _owned(store, data):
    from . import fronts
    ref = agents.reference(data)
    return next((item for item in fronts.listing(store) if item["agente"] == ref), None)


def own_front(data, items):
    """Id da frente que é do chat: a do dono ou do segundo papel e, sem ela, a da equipe. A do card em que ele trabalha não conta."""
    ref = agents.reference(data)
    return next((item["id"] for item in items if ref in (item["agente"], item["desenvolvedor"])), None) \
        or (data.get("equipe") or {}).get("frente")


def shown(data, front):
    """Nome do cargo gravado, para as telas; None sem cargo ou quando ele foi dado em outra frente. `front`: o id dela."""
    given = data.get("equipe") or {}
    return NAMES[given["cargo"]] if given.get("cargo") in ROLES and given.get("frente") in (None, "", front) else None


def _front(store, data, name=None):
    """Id fixo da frente do cargo: a dita no pedido, que precisa existir; senão a do dono ou do segundo papel, a que a
    equipe já tem e só então a do card em que o chat trabalha."""
    from . import fronts
    if name:
        try:
            return fronts.find(store, name)["id"]
        except KeyError:
            raise ValueError("A frente %s não existe; veja as cadastradas em frente list" % name) from None
    if front := own_front(data, fronts.listing(store)):
        return front
    item = fronts.of_chat(store, data)
    return item["id"] if item else None


def _history(data, front, cargo, origin, stamp):
    """Fecha a linha aberta e abre a do cargo novo."""
    lines = list(data.get("historico_equipe") or [])
    for line in lines:
        if not line.get("ate"):
            line["ate"] = stamp
    lines.append(dict(frente=front, cargo=cargo, de=stamp, ate=None, origem=origin))
    return lines


def chat_title(data, machine=None):
    """Nome do último chat do Claude do agente nesta máquina, pelo fim do histórico; vazio sem histórico aqui."""
    from chat_title import chat_titles
    here = agents._machine(machine) if machine else None
    chats = sorted((chat for chat in data.get("chats", []) if chat.get("provedor") == "claude" and chat.get("conversa")
                    and (here is None or agents._machine(chat.get("maquina")) == here)),
                   key=lambda chat: chat.get("ultimo") or chat.get("desde") or "", reverse=True)
    if not chats:
        return ""
    path = next(iter((Path.home() / ".claude" / "projects").glob("*/%s.jsonl" % chats[0]["conversa"])), None)
    titles = chat_titles(str(path)) if path else {}
    return titles.get("custom") or titles.get("ai") or ""


def _not_orchestrator(data, title, machine):
    if agents.orchestrates(chat_title(data, machine) if title is None else title):
        raise ValueError("$%d é o Orquestrador, que o nome do chat identifica; o cargo não mudaria a ficha dele" % data["numero"])


def give(store, data, cargo, origin, when=None, title=None, front_name=None, machine=None):
    """Grava o cargo `desenhista` ou `desenvolvedor` no agente; recusa o dono de frente e o Orquestrador.

    Devolve (agente, mudou): o mesmo cargo na mesma frente não grava nada. `title`: o nome do chat, quando já se sabe;
    sem ele, vem do histórico. `front_name`: a frente dita no pedido."""
    if cargo not in ROLES:
        raise ValueError(unknown(cargo))
    if owned := _owned(store, data):
        raise ValueError("$%d é dono da frente %s e por isso é o coordenador dela; passe a frente a outro agente antes "
                         "de mudar o cargo" % (data["numero"], owned["nome"]))
    _not_orchestrator(data, title, machine)
    stamp, front = _now(when), _front(store, data, front_name)
    team = data.get("equipe") or {}
    if (team.get("cargo"), team.get("frente")) == (cargo, front):
        if origin == "assumiu" and data.pop(PENDING, None):  # o próprio chat já recebe a ficha na resposta
            data = agents.save(store, data)
        return data, False
    data["equipe"] = dict(frente=front, cargo=cargo, desde=stamp, origem=origin)
    data["historico_equipe"] = _history(data, front, cargo, origin, stamp)
    if origin == "coordenador":
        data[PENDING] = True  # o chat recebe a ficha nova na próxima mensagem
    else:
        data.pop(PENDING, None)
    data["atualizado"] = stamp
    return agents.save(store, data), True


def coordinate(store, data, name, when=None, title=None, machine=None):
    """Faz do agente o dono de uma frente que já existe; a frente nova fica para o `frente definir`.

    Com a fila ligada nela (#1328), o chat novo toma o lugar do coordenador anterior, cujo chat encheu."""
    from . import fronts, role_sheet
    _not_orchestrator(data, title, machine)
    try:
        item = fronts.find(store, name)
    except KeyError:
        raise ValueError("A frente %s não existe. Para criar: task frente definir %s --agente '%s' --cuida \"<assuntos>\""
                         % (name, name, agents.reference(data))) from None
    ref = agents.reference(data)
    if item["agente"] == ref:  # já é o dono: a ficha vai na resposta, e a pendente não volta
        if data.pop(PENDING, None):
            data = agents.save(store, data)
        return data, item, False
    earlier = item["agente"]
    if earlier and not (role_sheet.fila and item["id"] in role_sheet.fila.ligadas()):
        raise ValueError("A frente %s já tem coordenador, %s. Para trocar, quem decide roda: task frente definir %s --agente '%s'"
                         % (item["nome"], item["agente"], item["nome"], ref))
    item = fronts.define(store, item["nome"], agent=ref)
    stamp = _now(when)
    if earlier:
        old = agents.get(store, earlier)
        for line in old.get("historico_equipe") or []:
            line["ate"] = line.get("ate") or stamp
        agents.save(store, dict(old, atualizado=stamp))
    data = agents.get(store, agents.reference(data))
    data.pop("equipe", None)
    data.pop(PENDING, None)
    data["historico_equipe"] = _history(data, item["id"], "coordenador", "assumiu", stamp)
    data["atualizado"] = stamp
    return agents.save(store, data), item, True


def assume(store, machine, session, provider, conversation, text, title="", local=None, wait=None, named=False):
    """Resposta ao "YABook assume <cargo>" deste chat: a confirmação e a ficha do cargo, ou o porquê de não ter mudado.

    `named`: o chat recebe o nome do cargo por `capture.chat_title`."""
    from . import capture, role_sheet
    try:
        cargo, front = role(text, front_names(store))
    except ValueError as error:
        return "YABook assume: %s." % error
    if not cargo:
        return unknown(text)
    if not conversation:
        return "YABook assume: conversa não identificada; nada mudou."
    earlier = item = None
    with store.lock(wait):
        data = role_sheet.chat_agent(store, machine, session, provider, conversation) or \
            agents.ensure(store, provider, machine, conversation, None)
        try:
            if cargo == "coordenador":
                from . import fronts
                earlier = (fronts._match(fronts.listing(store), front) or {}).get("agente")
                data, item, changed = coordinate(store, data, front, title=title, machine=machine)
                done = "coordenador da frente %s" % item["nome"]
            else:
                data, changed = give(store, data, cargo, "assumiu", title=title, front_name=front, machine=machine)
                done = NAMES[cargo].lower()
        except ValueError as error:
            return "YABook assume: %s." % str(error).rstrip(".")
        if named and (changed or cargo == "coordenador"):  # repetir o pedido da frente também dá o nome dela
            capture.role_assumed(store, session)
    sheet, _ = role_sheet.render(role_sheet.chat_role(store, data, title), data, local)
    if not changed:
        return "YABook: o chat $%d já tem o cargo de %s; nada mudou.\n%s" % (data["numero"], done, sheet)
    if role_sheet.fila and role_sheet.fila.ligadas():
        if item and item["id"] in role_sheet.fila.ligadas():
            sheet += "\n\n" + role_sheet.fila.assumiu(item["id"], earlier, conversation)
        role_sheet.fila.chegou(conversation)
    return "YABook: o chat $%d assumiu o cargo de %s.\n%s" % (data["numero"], done, sheet)


def pending(store, machine, session, provider="", conversation="", local=None, wait=None):
    """A ficha que o coordenador mandou para este chat, uma vez, na próxima mensagem."""
    from . import role_sheet
    data = role_sheet.chat_agent(store, machine, session, provider, conversation)
    if not data or not data.get(PENDING):
        return ""
    with store.lock(wait):
        data = agents.get(store, agents.reference(data))
        if not data.pop(PENDING, None):
            return ""
        agents.save(store, data)
    sheet, _ = role_sheet.render(role_sheet.chat_role(store, data, ""), data, local)
    return "YABook: o coordenador mudou o cargo deste chat.\n" + sheet
