"""Frente dona de cada card (#1129).

O card guarda em `frente_dona` o id fixo da frente do agente que o criou. O plano vale mais que o campo, na mesma ordem em
que o plano mostra o card: o principal de cada frente antes dos planos 2 em diante e, no empate, a primeira frente da lista.
A resposta é a mesma do plano e a mesma nos dois PCs. Frente que não existe mais não sai em lugar nenhum.
"""
import collections
import datetime
from pathlib import Path

from . import agents, events, fronts, team, tree
from .company import Company
from .precommit_hook import hides
from .store import atomic_write

FIELD = "frente_dona"
RECONCILED = "Card criado na conciliação"  # quem rodava a conciliação não é quem criou a issue


def _names(store, items):
    """{id, nome ou nome antigo: id}, nesta ordem de preferência, como em `fronts._match`.
    O id da frente apagada leva à que hoje atende pelo último nome dela."""
    found = {}
    for old in (False, True):  # o nome de hoje de uma vence o antigo de outra
        for item in items:
            for name in fronts.names(item)[1:] if old else fronts.names(item)[:1]:
                found.setdefault(name, item["id"])
    found.update({item["id"]: item["id"] for item in items})
    gone = {}
    for path in sorted((Path(store.root) / fronts.DIRECTORY / fronts.DELETED).glob("*/*.json")):  # a cópia mais nova por último
        if path.parent.name not in found:
            gone[path.parent.name] = found.get(next(iter(fronts._copied_names(fronts._read(path))), None))
    return dict(found, **{old: front for old, front in gone.items() if front})


def _planned(store, items):
    """{card: id da frente} pelos planos que não foram descartados."""
    groups, found = fronts._plan_groups(store), {}
    lists = [(item["id"], item["cards"]) for item in items]
    lists += [(item["id"], plan["cards"]) for item in items for plan in groups.get(item["id"], ())
              if plan["numero"] > 1 and plan.get("situacao") != "descartado"]
    for front, cards in lists:
        for card in cards:
            found.setdefault(card["tarefa"], front)
    return found


def _agent(store, origin):
    """Agente da conversa, lendo só os arquivos com o número que `agents.caller` já achou."""
    if not origin.get("agente_id"):
        return None
    found = []
    for path in (Path(store.root) / agents.FOLDER).glob("*-%d.json" % origin["agente_id"]):
        data = fronts._read(path)
        if data and data.get("numero") == origin["agente_id"] and data.get("estado") != "mesclado":
            found.append(data)
    chat = (origin.get("provedor"), origin.get("conversa"))
    mine = [data for data in found if any((item.get("provedor"), item.get("conversa")) == chat for item in data.get("chats", []))]
    return next(iter(mine or (found if len(found) == 1 else [])), None)


def of_origin(store, origin):
    """Id da frente do chat que está criando o card, ou None. `origin`: o retorno de `agents.caller`."""
    data = _agent(store, origin)
    items = fronts.listing(store) if data else []
    front = _names(store, items).get(team.own_front(data, items)) if data else None
    return None if front and hides(front, store.terms) else front  # o termo recusaria o card inteiro


def sign(store, cards, tasks, machine, plans):
    """Põe `dono`, só o id, nos cards do `/api/estado`. O card que esta máquina esconde, ou cujo texto confidencial não está
    aqui, só leva a dona que `plans`, os planos que o quadro mostra, já diz: neles o arquivado, por exemplo, não aparece."""
    items = fronts.listing(store)
    names, planned, shown = _names(store, items), _planned(store, items), {}
    for plan in plans:
        for card in plan["cards"]:
            shown.setdefault(card["id"], plan["id"].partition(":")[0])
    index = tree.index_of(tasks)
    company = Company(index, store.terms, machine)
    for card in cards:
        front = planned.get(card["id"]) or names.get(index[card["id"]].get(FIELD))
        if front and front != shown.get(card["id"]) and (card.get("confidencial") == "bloqueado" or company.card(card["id"])):
            front = shown.get(card["id"])
        if front:
            card["dono"] = front


def every(store, plans):
    """Os planos do quadro e, sem card nem título, as frentes que faltam neles."""
    shown = {plan["id"] for plan in plans}
    return plans + [dict(fronts.face(item), id=item["id"], cards=[]) for item in fronts.listing(store) if item["id"] not in shown]


# Cards de antes do campo -----------------------------------------------------
def _creators(store):
    """{card: (provedor, conversa, quando)} dos eventos de criação que dizem a conversa."""
    return {entry["tarefa"]: (entry.get("provedor"), entry["conversa"], entry.get("ts")) for entry in events.read_all(store.root)
            if entry.get("acao") == "criar" and entry.get("tarefa") and entry.get("conversa")}


def _front_then(data, items, moment):
    """Frente do agente quando criou o card, pelo histórico de cargos; sem linha daquele dia, a de hoje."""
    try:
        when = datetime.datetime.fromisoformat(moment)
        for line in data.get("historico_equipe") or []:
            if datetime.datetime.fromisoformat(line["de"]) <= when and (
                    not line.get("ate") or when < datetime.datetime.fromisoformat(line["ate"])):
                return line.get("frente")
    except (TypeError, ValueError, KeyError):
        pass
    return team.own_front(data, items)


def fill(store, apply=False):
    """Dona dos cards antigos: a do plano; sem plano, a da conversa que criou; na dúvida, nenhuma. Sem `apply`, só conta."""
    items, creators = fronts.listing(store), _creators(store)
    names, planned = _names(store, items), _planned(store, items)
    titles = {item["id"]: item["nome"] for item in items}
    chats = {(chat.get("provedor"), chat.get("conversa")): data for data in agents.all_agents(store)
             if data.get("estado") != "mesclado" for chat in data.get("chats", [])}
    chosen, rules, by_front = {}, collections.Counter(plano=0, conversa=0, nada=0), {}
    already = 0
    for task in store.view():
        data = task["data"]
        if data.get(FIELD):
            already += 1
            continue
        front, rule = planned.get(data["id"]), "plano"
        if not front and data["id"] in creators and RECONCILED not in task["body"]:
            provider, conversation, moment = creators[data["id"]]
            agent = chats.get((provider, conversation))
            front, rule = names.get(_front_then(agent, items, moment)) if agent else None, "conversa"
        if not front or hides(front, store.terms):
            rules["nada"] += 1
            continue
        chosen[data["id"]] = front
        rules[rule] += 1
        by_front.setdefault(titles[front], collections.Counter())[rule] += 1
    result = dict(cards=already + sum(rules.values()), ja_tinham=already, por_regra=dict(rules), sem_dona=rules["nada"],
                  por_frente={name: dict(count, total=sum(count.values())) for name, count in sorted(by_front.items())})
    if not apply:
        return dict(previa=True, **result)
    saved, failed = 0, []
    for identifier, front in chosen.items():
        try:
            with store.lock():  # uma trava por card: os hooks não esperam o lote inteiro
                task = store.get(identifier)
                if not task["data"].get(FIELD):
                    # Sem o `save`, que recalcula estimativa e datas de espera: aqui só entra a dona.
                    data = dict(task["data"], **{FIELD: front})
                    text = store.render(data, task["body"])
                    store.refuse_terms(data, text, store.render(task["data"], task["body"]))
                    atomic_write(store.path(identifier), text)
                    saved += 1
        except (KeyError, ValueError):  # card removido, ilegível ou com termo restrito
            failed.append(identifier)
    return dict(result, gravados=saved, recusados=failed)
