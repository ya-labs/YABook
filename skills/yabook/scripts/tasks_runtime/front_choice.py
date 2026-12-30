"""A escolha do plano de cada card (#1252): entra num plano da frente ou fica para depois.

Card de uma frente que usa planos e que não está em nenhum precisa de decisão. O que a pessoa deixou para depois guarda
`fora_do_plano`, com a versão ou só "depois", e não conta. Dentro de um plano o campo não vale nada.
"""
import re

from . import fronts, tree
from .front_owner import FIELD as OWNER, _names, _planned

FIELD = "fora_do_plano"
LATER = "depois"
HOW = "Escolha com task frente incluir %s %s --numero <plano> ou task frente depois %s %s --texto <versão>."


def _mine(tasks):
    front = tasks.front_owner().get(OWNER)
    return next((item for item in fronts.listing(tasks.store) if item["id"] == front), None)


def check(tasks, value):
    """Lê `2`, `depois` ou `depois:1.1` e recusa o que não vale, antes de criar o card: (frente, número ou None, texto)."""
    value = str(value).strip()
    later = re.fullmatch(LATER + r"(?:\s*:\s*(.+))?", value, re.I)
    if not later and not re.fullmatch(r"[1-9]\d*", value):
        raise ValueError("Informe em --plano o número do plano, depois ou depois:<versão>")
    front = _mine(tasks)
    if not front:
        raise ValueError("Este chat não tem frente; crie o card sem --plano e use task frente incluir")
    if later:
        return front, None, later[1] or LATER
    fronts._plan(tasks.store, front, int(value))
    return front, int(value), None


def place(tasks, card, choice):
    """Cumpre a escolha já conferida por `check`."""
    front, number, later = choice
    if number is None:
        postpone(tasks, front["nome"], card, later)
    elif number == 1:
        fronts.include(tasks.store, front["nome"], card)
    else:
        fronts.link(tasks.store, front["nome"], number, card)


def postpone(tasks, name, ref, when=None):
    """Deixa o card para depois: sai do plano em que estiver e guarda a versão. A etapa não muda."""
    store = tasks.store
    with store.lock():
        item, items = fronts.find(store, name), fronts.listing(store)
        task = fronts._card(store, items, item["id"], ref, move=True)
        held = fronts._holder(store, items, task)
        if held and held[0]["id"] != item["id"]:
            raise ValueError("O card está num plano da frente %s; quem decide é ela" % held[0]["nome"])
        # O card primeiro: se a gravação dele for recusada, o plano continua inteiro.
        tasks.edit(task, {FIELD: (when or "").strip() or LATER, **({} if store.get(task)["data"].get(OWNER) else {OWNER: item["id"]})})
        fronts._release(store, items, task)
    return dict(nome=item["nome"], card=fronts._number(store.get(task)["data"]), fora_do_plano=store.get(task)["data"][FIELD])


def clear(tasks, ref):
    """O card entrou num plano: a marca de depois sai, para não valer de novo se ele deixar o plano."""
    data = fronts._task(tasks.store, ref)
    if data.get(FIELD):
        tasks.edit(data["id"], unset=(FIELD,))


def undecided(store, index=None, entry=False):
    """{id da frente: cards abertos sem plano nem marca}. O Backlog só conta com `entry`: ali o card ainda não foi escolhido."""
    index = tree.index_of(store.view()) if index is None else index
    items, roles = fronts.listing(store), fronts._roles(store)
    names, planned = _names(store, items), _planned(store, items)
    using, found = set(planned.values()), {}
    skipped = fronts.CLOSED + (() if entry else ("entrada",))
    for data in sorted(index.values(), key=lambda data: data.get("numero") or 0):
        front = names.get(data.get(OWNER))
        if (front in using and data["id"] not in planned and not data.get(FIELD) and data.get("tipo") != "pergunta"
                and data.get("nivel") != "epico" and roles.get(data.get("coluna"), "arquivado") not in skipped):
            found.setdefault(front, []).append(data)
    return found


def warning(store, card):
    """O aviso para quem acabou de criar o card, ou texto vazio."""
    for front, cards in undecided(store, entry=True).items():
        for data in cards:
            if data["id"] == card:
                name, number = next(item["nome"] for item in fronts.listing(store) if item["id"] == front), fronts._number(data)
                return "%s está fora dos planos da %s. " % (number, name) + HOW % (name, number, name, number)
    return ""
