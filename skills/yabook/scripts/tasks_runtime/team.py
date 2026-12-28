"""Cargo de um chat na equipe (#1103): "YABook assume <cargo>" pelo próprio chat, ou `task agente cargo` pelo coordenador.

O cargo fica no cadastro do agente, em `equipe`; cada troca acrescenta uma linha a `historico_equipe`. O número, as
tarefas e a frente do chat não mudam. Dono de frente é coordenador e não recebe outro cargo. "coordenador do +X" faz do
agente o dono de uma frente que já existe.
"""
import datetime
import re
import unicodedata

from . import agents

ROLES = ("desenhista", "desenvolvedor")
NAMES = dict(desenhista="Desenhista de telas", desenvolvedor="Desenvolvedor", coordenador="Coordenador")
LIST = "desenhista de telas, desenvolvedor, coordenador do +X"
# Token explícito no começo da mensagem, nunca frase livre: "YABook assume" ou "$yabook assuma".
COMMAND = re.compile(r"^\s*\$?yabook\s+assum[ae](?:\s+(?P<cargo>.*))?$", re.S)
PENDING = "ficha_pendente"


def _plain(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).casefold().split())


def command(prompt):
    """O cargo pedido na primeira linha da mensagem, ou None quando ela não começa pelo comando."""
    first = str(prompt or "").strip().split("\n", 1)[0]
    match = COMMAND.match(_plain(first))
    if not match:
        return None
    start = len(first) - len(first.lstrip())
    words = first[start:].split(None, 2)
    return words[2].strip() if len(words) > 2 else ""


def role(text):
    """(cargo, frente) de um texto: ("desenhista", None), ("desenvolvedor", None), ("coordenador", "+X") ou (None, None)."""
    plain = _plain(text).strip(" .!")
    if plain in ("desenhista", "desenhista de telas", "desenhista de tela", "desenhista de interface"):
        return "desenhista", None
    if plain in ("desenvolvedor", "desenvolvedora", "dev"):
        return "desenvolvedor", None
    if re.match(r"coordenadora?\s+(?:d[oa]\s+|de\s+)?\+\S", plain):
        return "coordenador", str(text)[str(text).index("+"):].strip(" .!")
    return None, None


def unknown(text):
    return "Cargo não reconhecido: \"%s\". Cargos: %s." % (" ".join(str(text or "").split()) or "vazio", LIST)


def _now(when=None):
    return (when or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")


def _owned(store, data):
    from . import fronts
    ref = agents.reference(data)
    return next((item for item in fronts.listing(store) if item["agente"] == ref), None)


def _front(store, data):
    """Id fixo da frente em que o chat já está: pela equipe, pelo segundo papel ou pelo card dela."""
    from . import fronts
    item = fronts.of_chat(store, data)
    return item["id"] if item else (data.get("equipe") or {}).get("frente")


def _history(data, front, cargo, origin, stamp):
    """Fecha a linha aberta e abre a do cargo novo."""
    lines = list(data.get("historico_equipe") or [])
    for line in lines:
        if not line.get("ate"):
            line["ate"] = stamp
    lines.append(dict(frente=front, cargo=cargo, de=stamp, ate=None, origem=origin))
    return lines


def give(store, data, cargo, origin, when=None):
    """Grava o cargo `desenhista` ou `desenvolvedor` no agente; recusa o dono de frente. Devolve o agente gravado."""
    if cargo not in ROLES:
        raise ValueError(unknown(cargo))
    if owned := _owned(store, data):
        raise ValueError("$%d é dono da frente %s e por isso é o coordenador dela; passe a frente a outro agente antes "
                         "de mudar o cargo" % (data["numero"], owned["nome"]))
    stamp, front = _now(when), _front(store, data)
    data["equipe"] = dict(frente=front, cargo=cargo, desde=stamp, origem=origin)
    data["historico_equipe"] = _history(data, front, cargo, origin, stamp)
    if origin == "coordenador":
        data[PENDING] = True  # o chat recebe a ficha nova na próxima mensagem
    else:
        data.pop(PENDING, None)
    data["atualizado"] = stamp
    return agents.save(store, data)


def coordinate(store, data, name, when=None):
    """Faz do agente o dono de uma frente que já existe; a frente nova fica para o `frente definir`."""
    from . import fronts
    try:
        item = fronts.find(store, name)
    except KeyError:
        raise ValueError("A frente %s não existe. Para criar: task frente definir %s --agente '%s' --cuida \"<assuntos>\""
                         % (name, name, agents.reference(data))) from None
    item = fronts.define(store, item["nome"], agent=agents.reference(data))
    stamp = _now(when)
    data = agents.get(store, agents.reference(data))
    data.pop("equipe", None)
    data.pop(PENDING, None)
    data["historico_equipe"] = _history(data, item["id"], "coordenador", "assumiu", stamp)
    data["atualizado"] = stamp
    return agents.save(store, data), item


def assume(store, machine, session, provider, conversation, text, title="", local=None, wait=None):
    """Resposta ao "YABook assume <cargo>" deste chat: a confirmação e a ficha do cargo, ou o porquê de não ter mudado."""
    from . import role_sheet
    cargo, front = role(text)
    if not cargo:
        return unknown(text)
    if not conversation:
        return "YABook assume: conversa não identificada; nada mudou."
    with store.lock(wait):
        data = role_sheet.chat_agent(store, machine, session, provider, conversation) or \
            agents.ensure(store, provider, machine, conversation, None)
        try:
            if cargo == "coordenador":
                data, item = coordinate(store, data, front)
                done = "coordenador da frente %s" % item["nome"]
            else:
                data = give(store, data, cargo, "assumiu")
                done = NAMES[cargo].lower()
        except ValueError as error:
            return "YABook assume: %s." % str(error).rstrip(".")
    sheet, _ = role_sheet.render(role_sheet.chat_role(store, data, title), data, local)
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
