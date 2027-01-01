"""Frentes e seus planos (#964): `frentes/<frente>.json` guarda o agente dono e os cards em ordem.

O nome do arquivo é a chave fixa da frente: renomear muda `nome` e guarda o anterior em `nomes_antigos`, numa
gravação só, sem mover plano, fila nem cópia.

A etapa não é copiada: o quadro e a continuação leem cada card. Início, PR e integração já chegam ao card pelo
fluxo da issue; aqui só fica o que o card não sabe: código que ainda não saiu do computador, gravado ao fim de
cada resposta em `frentes/paradas/<máquina>.json`. Um arquivo por máquina não disputa o mesmo registro no Git.
"""
import datetime
import json
import re
import secrets
import subprocess
import unicodedata
from pathlib import Path

from chat_title import is_emoji
from . import agents, events, subjects, team, tree
from .choice import finished
from .precommit_hook import find_terms, hides
from .store import atomic_write, now, slug

DIRECTORY = "frentes"
STOPS = "paradas"
MAX_NAME = 40
MAX_CARES = 160  # `cuida`: uma linha com os assuntos da frente
MAX_CARDS = 200
CLOSED = ("concluido", "arquivado")
# Cor da frente, na ordem em que o programa entrega; o tom de cada nome está em `site/app.css`. Acabadas as cores, repete as mesmas, com `-quadrado` no nome; na tela, ficam iguais.
COLORS = ("azul", "verde", "laranja", "roxo", "marrom", "amarelo", "vermelho", "preto", "branco", "rosa", "ciano", "cinza", "limao")
COLORS += tuple(color + "-quadrado" for color in COLORS)
POSITIONS = ("agora", "seguida", "fim")
# Vários planos por frente (#901): só se grava a situação que os cards não dizem.
PLANS = "planos"
PLAN_STATES = ("planejando", "pausado", "descartado")
MAX_TITLE, MAX_DESCRIPTION = 120, 2000
_NOTE_BRANCH = re.compile(r"— Desenvolvimento iniciado na branch (\S+?)\.?$", re.M)
_NOTE_PR = re.compile(r"— PR aberto: (\S+?)\.?$", re.M)


def _folder(store):
    return Path(store.root) / DIRECTORY


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# Campos que a frente dispensa: o de outro tipo conta como vazio na leitura, e `_write` guarda o valor original.
OPTIONAL = dict(desenvolvedor=str, assunto=str, cuida=str, documentos=list, nomes_antigos=list)


def _valid(data):
    """Dá para saber o nome, o coordenador e os cards?"""
    return bool(data and isinstance(data.get("nome"), str) and data["nome"].strip() and isinstance(data.get("cards"), list)
                and isinstance(data.get("agente"), (str, type(None))))


def _is_card(entry):
    return isinstance(entry, dict) and isinstance(entry.get("tarefa"), str)


def _files(store):
    """(arquivo, dados) de cada frente; None no lugar dos dados do arquivo inválido."""
    for path in sorted(_folder(store).glob("*.json")):
        data = _read(path)
        yield path, data if _valid(data) else None


def unread(store):
    """Os ids das frentes que `listing` pula: o arquivo delas não pôde ser lido."""
    return [path.stem for path, data in _files(store) if not data]


def _broken(store, name):
    """O aviso de que a frente desse nome tem o arquivo inválido, ou None. Gravar por cima dele apagaria os cards."""
    for path, data in _files(store):
        if data:
            continue
        try:  # cortado no meio, o arquivo ainda diz o nome, que pode ser outro depois de renomear
            written = [json.loads(found) for found in re.findall(r'"nome"\s*:\s*("(?:[^"\\]|\\.)*")', path.read_text(encoding="utf-8", errors="replace"))]
        except (OSError, ValueError):
            written = []
        if _plain(name) in [path.stem, *map(_plain, written), *_copied_names(dict(frente=_read(path)))]:
            return _unreadable(path)
    return None


def _unreadable(path):
    return "O arquivo da frente não pôde ser lido e ficou como estava. Corrija antes de continuar: %s/%s" % (DIRECTORY, path.name)


def listing(store):
    """Frentes cadastradas; arquivo inválido não derruba as outras."""
    items = []
    for path, data in _files(store):
        if not data:
            continue
        cards = [dict(tarefa=card["tarefa"], **({"entrou_depois": True} if card.get("entrou_depois") else {}))
                 for card in data["cards"] if _is_card(card)]
        data = dict(data, **{field: None for field, kind in OPTIONAL.items() if not isinstance(data.get(field), kind)})
        items.append(dict(id=path.stem, nome=data["nome"], agente=data.get("agente"), desenvolvedor=data["desenvolvedor"],
                          pausada=data.get("pausada") is True, assunto=data["assunto"], cuida=data["cuida"],
                          emoji=data.get("emoji") if valid_emoji(data.get("emoji")) else None,
                          documentos=[str(item) for item in data["documentos"] or []],
                          nomes_antigos=[str(item) for item in data["nomes_antigos"] or []],
                          fechado_em=data.get("fechado_em"), cor=data.get("cor") if data.get("cor") in COLORS else None, cards=cards))
    for item in items:  # frente de antes da cor: recebe uma livre, gravada na próxima alteração
        item["cor"] = item["cor"] or _free_color(items)
    return items


def valid_emoji(text):
    """Emoji que pode marcar uma frente: um só, reconhecido por `agents.numbered`, e nunca a bússola do Orquestrador."""
    return isinstance(text, str) and is_emoji(text) and agents.is_mark(text) and not agents.orchestrates(text)


def _free_color(items):
    used = {item["cor"] for item in items}
    return next((color for color in COLORS if color not in used and not color.startswith("limao")), COLORS[0])  # limão só se alguém pedir


def face(item, number=None, role="coordenador"):
    """Como uma frente aparece em toda tela: cor, número e nome. Sem `number`, o do coordenador."""
    owner = re.match(r"\$(\d+)", item["agente"] or "")
    return dict(nome=item["nome"], cor=item["cor"], numero=number or (int(owner.group(1)) if owner else None), papel=role)


def identities(store):
    """Quem é cada agente e de que frente é cada card: (`agente -> {nome, cor, papel}`, `card -> {nome, cor, agente}`).
    Quem não é o coordenador traz também `cargo`, quando há um gravado para esta frente.

    O desenvolvedor herda a cor do coordenador: pelo segundo papel da frente ou pelo card dela em que trabalha."""
    items = listing(store)
    cards = _card_fronts(store, items)
    crew = {ref: item for item in items for ref in _crew(item)}
    people = {}
    for data in agents.all_agents(store):
        ref = agents.reference(data)
        if item := crew.get(ref) or cards.get(data.get("frente")):
            people[ref] = face(item, data["numero"], "coordenador" if item["agente"] == ref else "desenvolvedor")
            if item["agente"] != ref and (role := team.shown(data, item["id"])):
                people[ref]["cargo"] = role
    return people, {task: face(item) for task, item in cards.items()}


def _card_fronts(store, items):
    """{card: frente} dos cards da frente e dos planos seguintes que não foram descartados."""
    groups = _plan_groups(store)
    cards = {card["tarefa"]: item for item in items for plan in groups.get(item["id"], ())
             if plan["numero"] > 1 and plan.get("situacao") != "descartado" for card in plan["cards"]}
    cards.update({card["tarefa"]: item for item in items for card in item["cards"]})
    return cards


def of_chat(store, data):
    """Frente do agente pela regra de `identities`: a do dono ou do segundo papel e, sem ela, a do card em que trabalha."""
    ref, items = agents.reference(data), listing(store)
    return next((item for item in items if ref in _crew(item)), None) or (
        _card_fronts(store, items).get(data.get("frente")) if data.get("frente") else None)


def working(store, now=None, hours=24):
    """{frente: {nome, cards}} com os cards em que um agente trabalhou nas últimas horas.

    O card conta pela frente do plano em que está ou, sem plano, pelo assunto igual ao dela. Sem os dois, fica de fora:
    não se atribui frente por suposição."""
    now = now or datetime.datetime.now().astimezone()
    items, groups, roles = listing(store), _plan_groups(store), _roles(store)
    planned = {card["tarefa"]: item for item in items for plan in groups.get(item["id"], ())
               if plan.get("situacao") != "descartado" for card in plan["cards"]}
    planned.update({card["tarefa"]: item for item in items for card in item["cards"]})  # o plano principal
    index, known = tree.index_of(store.view()), {entry["id"] for entry in subjects.listing(store)}
    by_subject = {}
    for item in items:
        if item["assunto"]:
            by_subject.setdefault(item["assunto"], item)
    found = {}
    for data in agents.all_agents(store):
        card = index.get((data.get("tarefas") or [data.get("frente")])[-1])  # o card em que está agora, não o primeiro
        if not card or data.get("estado") == "mesclado" or card.get("arquivada") or card.get("coluna") in CLOSED or roles.get(card.get("coluna")) in CLOSED:
            continue
        stamps = [data.get("atualizado")] + [chat.get("ultimo") or chat.get("desde") for chat in data.get("chats", [])]
        try:
            last = max(datetime.datetime.fromisoformat(stamp).astimezone() for stamp in stamps if stamp)
        except (TypeError, ValueError):
            continue
        if now - last > datetime.timedelta(hours=hours):
            continue
        front = planned.get(card["id"]) or by_subject.get(tree.subject(card, index, known)[0])
        if not front:
            continue
        entry = found.setdefault(front["id"], dict(nome=front["nome"], cards={}))["cards"]
        entry.setdefault(card["id"], dict(id=card["id"], numero=card.get("numero"), titulo=card.get("titulo"), agentes=[]))["agentes"].append(agents.reference(data))
    return {key: dict(value, cards=sorted(value["cards"].values(), key=lambda card: card["numero"] or 0)) for key, value in found.items()}


def _plain(name):
    return slug(str(name).lstrip("+"), limit=60)


def names(item):
    """Tudo por que a frente atende: o nome de hoje, a chave do arquivo e os nomes antigos, sem `+` e sem acento."""
    return list(dict.fromkeys([_plain(item["nome"]), item["id"], *map(_plain, item["nomes_antigos"])]))


def _match(items, name):
    """A frente de um nome: o nome de hoje vale antes da chave e dos antigos."""
    plain = _plain(name)
    return next((item for item in items if _plain(item["nome"]) == plain), None) \
        or next((item for item in items if plain in names(item)), None)


def key(store, name):
    """Chave fixa (o nome do arquivo) da frente desse nome; sem frente, a do próprio nome."""
    found = _match(listing(store), name)
    return found["id"] if found else _plain(name)


def find(store, name):
    """Frente pelo nome (com ou sem `+`) ou pelo número de um agente dela (`$n`, `%n` ou `>n`)."""
    items, name = listing(store), str(name or "").strip()
    if agents.is_ref(name):
        owner = agents.reference(agents.get(store, name))
        found = [item for item in items if owner in _crew(item)]
    else:
        found = list(filter(None, [_match(items, name)]))
    if not found:
        if broken := _broken(store, name):
            raise KeyError(broken)
        raise KeyError("Frente inexistente: %s. Cadastradas: %s" % (name, ", ".join(item["nome"] for item in items) or "nenhuma"))
    return found[0]


def _crew(item):
    """Agentes da frente: o dono e, na frente com dois papéis, o desenvolvedor. Com ele, o dono é o coordenador."""
    return [ref for ref in (item["agente"], item["desenvolvedor"]) if ref]


def of_agent(store, data):
    """Frente do agente, ou None."""
    return next((item for item in listing(store) if agents.reference(data) in _crew(item)), None)


def _write(store, item):
    """Grava a frente; campo do arquivo que esta versão não conhece fica como está, para a versão nova não perdê-lo.

    O arquivo inválido é recusado. O que `listing` não leu continua: o campo de outro tipo no lugar dele ou, se ganhou valor,
    em `ilegiveis`; o item da lista que não é um card, no fim dela."""
    path = _folder(store) / (item["id"] + ".json")
    current = _read(path) or {}
    if path.exists() and not _valid(current):
        raise ValueError(_unreadable(path))
    unknown = {key: value for key, value in current.items() if key not in item and key != "atualizado"}
    content = dict(unknown, **{key: value for key, value in item.items() if key != "id" and value not in (None, [], False)})
    for field, kind in OPTIONAL.items():
        if current.get(field) is not None and not isinstance(current[field], kind):
            if field in content:
                known = content.get("ilegiveis")
                content["ilegiveis"] = dict(known if isinstance(known, dict) else {}, **{field: current[field]})
            else:
                content[field] = current[field]
    content["cards"] = item["cards"] + [entry for entry in current.get("cards", ()) if not _is_card(entry)]
    atomic_write(path, json.dumps(dict(content, atualizado=now()), ensure_ascii=False, indent=2) + "\n")


def _holder(store, items, task):
    """Onde o card está: (frente, número do plano), ou None. O plano 1 é a lista da própria frente."""
    if found := next((item for item in items if any(card["tarefa"] == task for card in item["cards"])), None):
        return found, 1
    groups = _plan_groups(store)
    for item in items:
        for plan in groups.get(item["id"], ()):
            if plan["numero"] > 1 and plan.get("situacao") != "descartado" and any(card["tarefa"] == task for card in plan["cards"]):
                return item, plan["numero"]
    return None


def _label(item, number):
    return "%s-%d" % (item["nome"].lstrip("+"), number)


def _number(data):
    return "@%s" % data["numero"] if data.get("numero") else data["id"]


def _task(store, ref):
    ref = str(ref).strip()
    return store.get(store.resolve("@" + ref if ref.isdigit() else ref))["data"]


def _card(store, items, own, ref, number=1, move=False):
    """Id do card que pode entrar no plano `number` da frente `own`. Com `move`, o card em outro plano é aceito."""
    data = _task(store, ref)
    if data.get("tipo") == "pergunta" or data.get("nivel") == "epico":
        raise ValueError("%s é %s e não entra em plano" % (_number(data), "pergunta" if data.get("tipo") == "pergunta" else "épico"))
    found = _holder(store, items, data["id"])
    if not move and found and (found[0]["id"], found[1]) != (own, number):
        raise ValueError("%s já está no plano %s (%s); use --mover para mudar de plano"
                         % (_number(data), _label(*found), found[0]["nome"]))
    return data["id"]


def _release(store, items, task):
    """Tira o card do plano em que está, sem mexer nele."""
    for item in items:
        if any(card["tarefa"] == task for card in item["cards"]):
            item["cards"] = [card for card in item["cards"] if card["tarefa"] != task]
            _write(store, item)
    for plans in _plan_groups(store).values():
        for plan in plans:
            if plan["numero"] > 1 and any(card["tarefa"] == task for card in plan["cards"]):
                _write_plan(store, dict(plan, cards=[card for card in plan["cards"] if card["tarefa"] != task]))


def _staff(store, items, item, agent, developer):
    """Troca os agentes da frente. `developer`: `$n`, `novo` (número criado na gravação) ou `-`, que volta a um agente só."""
    if agent:
        item["agente"] = agents.reference(agents.get(store, agent))
    if developer == "-":
        item["desenvolvedor"], item["pausada"] = None, False
    elif developer and developer != "novo":
        item["desenvolvedor"] = agents.reference(agents.get(store, developer))
    if (developer == "novo" or item["desenvolvedor"]) and not item["agente"]:
        raise ValueError("Informe --agente com o coordenador antes do desenvolvedor")
    if item["agente"] and item["agente"] == item["desenvolvedor"]:
        raise ValueError("Coordenador e desenvolvedor precisam ser agentes diferentes")
    for ref in _crew(item) if agent or developer else ():
        if other := next((entry for entry in items if entry["id"] != item["id"] and ref in _crew(entry)), None):
            raise ValueError("O agente %s já é da frente %s" % (ref, other["nome"]))


def define(store, name, *, agent=None, subject=None, documents=None, plan=None, developer=None, machine=None, color=None,
           cares=None, emoji=None):
    """Cria a frente ou altera só o informado. `plan` é o JSON do plano fechado e substitui os cards do anterior.

    `cares`: a linha `cuida`, com os assuntos da frente, que `quem` procura; "-" apaga.
    `emoji`: a marca da frente no nome do chat do dono, de uma frente só; "-" apaga."""
    plan = plan or {}
    if not isinstance(plan, dict):
        raise ValueError("O plano precisa ser um objeto JSON")
    if plan.get("rascunho"):
        raise ValueError("O plano ainda é rascunho: falta a pessoa fechar. Escreva de novo depois do \"fechado\"")
    name = " ".join(str(name or plan.get("frente") or "").split())
    if not name.strip("+ ") or len(name) > MAX_NAME:
        raise ValueError("O nome da frente precisa ter entre 1 e %d caracteres" % MAX_NAME)
    agent = agent or plan.get("agente")
    developer = str(developer or plan.get("desenvolvedor") or "").strip()
    subject = subject or plan.get("assunto")
    if documents is None and plan.get("documentos"):
        documents = plan["documentos"]
    documents = None if documents is None else [str(item).strip() for item in documents if str(item).strip()]
    cares = None if cares is None else " ".join(str(cares).split())
    if cares and len(cares) > MAX_CARES:
        raise ValueError("O campo cuida tem no máximo %d caracteres" % MAX_CARES)
    emoji = None if emoji is None else str(emoji).strip()
    if emoji not in (None, "", "-"):
        if agents.orchestrates(emoji):
            raise ValueError("A bússola é a marca do Orquestrador; escolha outro emoji")
        if not valid_emoji(emoji):
            raise ValueError("Emoji inválido: informe um emoji só, como em --emoji \U0001F4CA")
    if find_terms("\n".join([name, *(documents or []), cares or ""]), store.terms):
        raise ValueError("Nome, documento ou cuida da frente com termo confidencial; reescreva")
    with store.lock():
        items = listing(store)
        item = _match(items, name)
        if not item and (broken := _broken(store, name)):
            raise ValueError(broken)
        item = item or dict(
            id=_plain(name), nome=name, agente=None, desenvolvedor=None, pausada=False, assunto=None, cuida=None, emoji=None, documentos=[],
            nomes_antigos=[], fechado_em=None, cor=_free_color(items), cards=[])
        identifier = item["id"]
        old = bool(item["nomes_antigos"]) and _plain(name) != _plain(item["nome"])
        if old and plan:  # o plano trocaria os cards de uma frente que quem pediu não vê pelo nome
            raise ValueError("%s é um nome antigo da frente %s; para aplicar um plano, use o nome atual" % (name, item["nome"]))
        if color:
            if color not in COLORS:
                raise ValueError("Cor inválida: %s. Use %s" % (color, ", ".join(COLORS)))
            if other := next((entry for entry in items if entry["id"] != identifier and entry["cor"] == color
                               and (_read(_folder(store) / (entry["id"] + ".json")) or {}).get("cor")), None):  # a cor automática cede
                raise ValueError("A cor %s já é da frente %s" % (color, other["nome"]))
            item["cor"] = color
        if emoji is not None:
            bare = emoji.replace("\uFE0F", "")  # o seletor muda o texto, não o desenho
            if bare not in ("", "-") and (other := next((entry for entry in items if entry["id"] != identifier
                                                         and (entry["emoji"] or "").replace("\uFE0F", "") == bare), None)):
                raise ValueError("O emoji %s já é da frente %s" % (emoji, other["nome"]))
            item["emoji"] = None if bare in ("", "-") else emoji
        _staff(store, items, item, agent, developer)
        if subject:
            item["assunto"] = subjects.resolve(store, subject)
        if documents is not None:
            item["documentos"] = documents
        if cares is not None:
            item["cuida"] = None if cares in ("", "-") else cares
        if "cards" in plan:
            if not isinstance(plan["cards"], list) or not 0 < len(plan["cards"]) <= MAX_CARDS:
                raise ValueError("O plano precisa ter entre 1 e %d cards" % MAX_CARDS)
            cards = []
            for position, entry in enumerate(plan["cards"], 1):
                entry = entry if isinstance(entry, dict) else dict(card=entry)
                if entry.get("card") in (None, ""):
                    raise ValueError("O item %d do plano está sem card: %s" % (position, entry.get("titulo") or "sem título"))
                task = _card(store, items, identifier, entry["card"])
                if any(card["tarefa"] == task for card in cards):
                    raise ValueError("Card repetido no plano: %s" % entry["card"])
                cards.append(dict(tarefa=task, **({"entrou_depois": True} if entry.get("entrou_depois") else {})))
            item["cards"], item["fechado_em"] = cards, plan.get("fechado_em") or now()[:10]
        if developer == "novo" and not item["desenvolvedor"]:  # só depois de todas as validações, para não sobrar número sem frente
            item["desenvolvedor"] = agents.reference(agents.reserve(store, machine))
        if not (_folder(store) / (identifier + ".json")).exists():  # sobra de uma frente apagada pela versão antiga
            _retire(store, identifier)
        _write(store, item)
    notices = ["%s é um nome antigo: a frente alterada é %s" % (name, item["nome"])] if old else []  # só na saída
    if not item.get("cuida"):
        notices.append("Falta o campo cuida: rode frente definir %s --cuida \"<assuntos da frente>\"; sem ele, frente quem não acha a frente"
                       % item["nome"])
    return dict(item, avisos=notices) if notices else item


# `frente quem` (#1103): o coordenador de um assunto, por palavra no nome e no `cuida`, sem modelo.
_STOP = {"de", "do", "da", "dos", "das", "e", "o", "a", "os", "as", "que", "para", "por", "com", "em", "no", "na", "nos",
         "nas", "um", "uma", "ou", "se", "ao", "aos", "quem", "cuida", "frente"}


def _words(text):
    """Palavras sem acento, maiúscula nem plural em "s": "Telas" acha "tela"."""
    plain = "".join(char for char in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(char))
    words = (word for word in re.findall(r"\w+", plain.casefold()) if word not in _STOP and len(word) > 1)
    return {word[:-1] if len(word) > 3 and word.endswith("s") else word for word in words}


def _hits(wanted, words):
    """Peso da busca num texto: palavra inteira vale 2; seis primeiras letras iguais, 1 ("documentação" e "documento")."""
    return sum(2 if word in words else 1 if len(word) >= 6 and any(other[:6] == word[:6] for other in words if len(other) >= 6)
               else 0 for word in wanted)


def _contact(item, here):
    """Uma linha: frente, `$n@máquina` do coordenador e como mandar mensagem."""
    owner = item["agente"] or ""
    number, _, machine = owner.lstrip("$").partition("@")
    line = "%s · %s" % (item["nome"], owner or "sem coordenador")
    if owner and machine and here and machine != agents._machine(here):
        return line + " · outra máquina (%s): use task lembrete add --destino maquina:%s" % (machine, machine)
    return line + (" · mensagem: SendMessage ao chat %%%s" % number if owner else "")


def who(store, subject, machine=None):
    """O coordenador que cuida do assunto; sem um claro, os até três mais prováveis. `machine`: a desta máquina."""
    wanted = _words(subject)
    if not wanted:
        raise ValueError("Informe o assunto: frente quem <assunto>")
    scored = []
    for item in listing(store):
        name, cares = _words(item["nome"]), _words(item.get("cuida"))
        score = 2 * _hits(wanted, name) + _hits(wanted, cares)
        if score:
            scored.append((score, item))
    scored.sort(key=lambda entry: -entry[0])
    if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return dict(linha=_contact(scored[0][1], machine))
    if not scored:
        return dict(linha="Nenhuma frente cuida de \"%s\". Veja todas em frente list." % " ".join(str(subject).split()))
    return dict(provaveis=[_contact(item, machine) for _, item in scored[:3]])


def _roles(store):
    return {column["id"]: column["papel"] for column in store.columns()}


def _current(cards, index, roles):
    """Card atual: o primeiro em andamento; sem nenhum, o primeiro em validação ou o primeiro aberto."""
    role = lambda card: roles.get(index.get(card["tarefa"], {}).get("coluna"))
    for wanted in (("ativo",), ("validacao",), ("entrada", "pronto")):
        if found := next((card for card in cards if role(card) in wanted), None):
            return found
    return None


def include(store, name, ref, position=None, move=False):
    """Põe o card no plano ou muda a posição de um que já está nele. Card novo fica marcado como `entrou_depois`."""
    with store.lock():
        item = find(store, name)
        items = listing(store)
        task = _card(store, items, item["id"], ref, move=move)
        if move and (found := _holder(store, items, task)) and (found[0]["id"], found[1]) != (item["id"], 1):
            _release(store, items, task)
        existing = next((card for card in item["cards"] if card["tarefa"] == task), None)
        cards = [card for card in item["cards"] if card is not existing]
        position = str(position or "fim").strip().casefold()
        if position == "fim":
            target = len(cards)
        elif position in POSITIONS:
            current = _current(cards, tree.index_of(store.view()), _roles(store))
            target = len(cards) if current is None else cards.index(current) + (position == "seguida")
        elif position.isdigit() and int(position) > 0:
            target = min(int(position) - 1, len(cards))
        else:
            raise ValueError("Posição inválida: use um número, " + ", ".join(POSITIONS))
        cards.insert(target, existing or dict(tarefa=task, entrou_depois=True))
        item["cards"] = cards
        _write(store, item)
    return item


def withdraw(tasks, name, ref):
    """Tira o card do plano e o devolve ao Backlog; card encerrado só sai do plano."""
    store = tasks.store
    with store.lock():
        item = find(store, name)
        ref = str(ref).strip()
        task = store.get(store.resolve("@" + ref if ref.isdigit() else ref))
        kept = [card for card in item["cards"] if card["tarefa"] != task["data"]["id"]]
        if len(kept) == len(item["cards"]):
            raise ValueError("%s não está no plano %s" % (_number(task["data"]), item["nome"]))
        # O card primeiro: se a gravação dele for recusada, o plano continua inteiro.
        if _roles(store).get(task["data"]["coluna"]) not in CLOSED + ("entrada",):
            tasks.edit(task["data"]["id"], dict(coluna=tasks.first_column("entrada")),
                       append="Retirado do plano %s; voltou ao Backlog." % item["nome"])
        item["cards"] = kept
        _write(store, item)
    return item


def pause(store, name, paused):
    """Pausa ou libera a fila do desenvolvedor."""
    with store.lock():
        item = find(store, name)
        if not item["desenvolvedor"]:
            raise ValueError("A frente %s não tem desenvolvedor, então não tem fila para pausar" % item["nome"])
        item["pausada"] = paused
        _write(store, item)
    return item


UPDATE_FIRST = "Atualize todos os PCs antes de renomear: numa versão anterior a frente renomeada não abre"


def rename(store, name, new, preview=False):
    """Troca o nome da frente e guarda o anterior, que continua achando. Repetir o comando não muda nada."""
    new = " ".join(str(new or "").split())
    if not new.strip("+ "):
        raise ValueError("Informe o nome novo da frente")
    with store.lock():
        item = find(store, name)
        if item["nome"].startswith("+") and not new.startswith("+"):
            new = "+" + new
        if len(new) > MAX_NAME:
            raise ValueError("O nome da frente precisa ter entre 1 e %d caracteres" % MAX_NAME)
        if find_terms(new, store.terms):
            raise ValueError("Nome da frente com termo confidencial; reescreva")
        plain = _plain(new)
        if other := next((entry for entry in listing(store) if entry["id"] != item["id"] and plain in names(entry)), None):
            raise ValueError("%s já é o nome da frente %s" % (new, other["nome"]) if plain == _plain(other["nome"])
                             else "%s é um nome antigo da frente %s, que continua atendendo por ele" % (new, other["nome"]))
        if broken := _broken(store, new):
            raise ValueError(broken)
        before = item["nome"]
        older = [old for old in item["nomes_antigos"] + [before] if _plain(old) != plain]
        numbers = sorted(plan["numero"] for plan in _plan_groups(store).get(item["id"], ()) if plan.get("situacao") != "descartado")
        result = dict(de=before, nome=new, nomes_antigos=list({_plain(old): old for old in older}.values()),
                      planos=["%s -> %s" % (_label(item, number), _label(dict(item, nome=new), number)) for number in numbers],
                      mantem=dict(agente=item["agente"], desenvolvedor=item["desenvolvedor"], cor=item["cor"], assunto=item["assunto"],
                                  cards=len(item["cards"]), pausada=item["pausada"]),
                      avisos=[UPDATE_FIRST])
        if preview:
            return dict(result, previa=True)
        if new != before:
            _write(store, dict(item, nome=new, nomes_antigos=result["nomes_antigos"]))
    return result


DELETED = "excluidas"


def delete(store, name):
    """Exclui o cadastro da frente; os cards ficam como estão. Uma cópia permite trazer a frente e os planos de volta."""
    with store.lock():
        item = find(store, name)
        path = _folder(store) / (item["id"] + ".json")
        plans = [plan for plan in _plan_files(store) if plan["frente"] == item["id"]]
        _keep(store, item["id"])
        lost = ["plano %d%s: %d card(s)" % (plan["numero"], " · " + plan["titulo"] if plan.get("titulo") else "",
                                             len(plan["cards"] if plan["numero"] > 1 else item["cards"]))
                for plan in sorted(plans, key=lambda plan: plan["numero"]) if plan.get("situacao") != "descartado"]
        _retire(store, item["id"])
        path.unlink()
    return dict(excluida=item["nome"], saiu=lost or ["%d card(s) do plano" % len(item["cards"])],
                recuperar="task frente restaurar " + item["nome"])


def _keep(store, identifier):
    """Guarda a frente e os planos numa cópia nova, sem passar por cima das anteriores."""
    plans = {plan["id"]: _read(_folder(store) / PLANS / (plan["id"] + ".json"))
             for plan in _plan_files(store) if plan["frente"] == identifier}
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    atomic_write(_folder(store) / DELETED / identifier / (stamp + ".json"), json.dumps(
        dict(frente=_read(_folder(store) / (identifier + ".json")), planos=plans), ensure_ascii=False, indent=2) + "\n")


def _copied_names(copy):
    front = (copy or {}).get("frente")
    if not isinstance(front, dict):
        return []
    old = front.get("nomes_antigos")
    return [_plain(name) for name in [front.get("nome"), *(old if isinstance(old, list) else [])] if name and isinstance(name, str)]


def _has_content(frente, plans):
    return bool(frente.get("cards")) or any(
        plan.get("situacao") != "descartado" and (plan.get("cards") or plan.get("titulo") or plan.get("descricao"))
        for plan in plans if plan)


def restore(store, name, copy=None, replace=False):
    """Traz de volta a frente excluída, com os planos; o card que já entrou em outra frente fica onde está."""
    with store.lock():
        identifier = key(store, name)
        if not (_folder(store) / DELETED / identifier).is_dir():  # excluída depois de renomeada: a cópia sabe os nomes dela
            identifier = next((path.parent.name for path in sorted((_folder(store) / DELETED).glob("*/*.json"), reverse=True)
                               if identifier in _copied_names(_read(path))), identifier)
        folder = _folder(store) / DELETED / identifier
        copies = {path.stem: _read(path) for path in sorted(folder.glob("*.json"), reverse=True)} if folder.is_dir() else {}
        copies = {stamp: data for stamp, data in copies.items() if data and data.get("frente")}
        chosen = copy or next((stamp for stamp, data in copies.items() if _has_content(
            data["frente"], (data.get("planos") or {}).values())), next(iter(copies), None))
        if chosen not in copies:
            raise ValueError("Não há cópia da frente %s para restaurar" % name)
        data = copies[chosen]
        path = _folder(store) / (identifier + ".json")
        current = _read(path)
        if broken := _unreadable(path) if path.exists() and not _valid(current) else _broken(store, name):
            raise ValueError(broken)
        if current:
            own = [plan for plan in _plan_files(store) if plan["frente"] == identifier]
            if not replace and _has_content(current, own):
                raise ValueError("Já existe uma frente %s com conteúdo. Para pôr a cópia no lugar, rode task frente "
                                 "restaurar %s --substituir: a atual também fica guardada" % (current["nome"], current["nome"]))
            _keep(store, identifier)
            _retire(store, identifier)
            (_folder(store) / (identifier + ".json")).unlink()
        taken = {card["tarefa"] for item in listing(store) for card in item["cards"]}
        taken |= {card["tarefa"] for plan in _plan_files(store) if plan.get("situacao") != "descartado"
                  and plan["numero"] > 1 and plan["frente"] != identifier for card in plan["cards"]}
        free = lambda content: dict(content, cards=[card for card in content.get("cards") or [] if card.get("tarefa") not in taken])
        atomic_write(_folder(store) / (identifier + ".json"),
                     json.dumps(free(data["frente"]), ensure_ascii=False, indent=2) + "\n")
        for plan, content in (data.get("planos") or {}).items():
            if content:
                atomic_write(_folder(store) / PLANS / (plan + ".json"),
                             json.dumps(free(content) if "cards" in content else content, ensure_ascii=False, indent=2) + "\n")
        (folder / (chosen + ".json")).unlink()
    others = [stamp for stamp in copies if stamp != chosen]
    return dict(restaurada=data["frente"]["nome"], nome=data["frente"]["nome"], copia=chosen, outras=others)


# Planos da frente (#901) -----------------------------------------------------
def _plan_files(store):
    """Um arquivo por plano, fora do alcance da versão antiga, que só lê `frentes/*.json`."""
    folder, found = _folder(store) / PLANS, []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        data = _read(path)
        if not data or not isinstance(data.get("frente"), str) or not isinstance(data.get("numero"), int):
            continue
        cards = [dict(tarefa=card["tarefa"]) for card in data.get("cards") or []
                 if isinstance(card, dict) and isinstance(card.get("tarefa"), str)]
        state = data.get("situacao") if data.get("situacao") in PLAN_STATES else None
        found.append(dict(data, id=path.stem, cards=cards, situacao=state))
    return found


def _plan_groups(store):
    """{frente: planos em ordem de número}. Número repetido por dois PCs: o mais antigo mantém e o outro recebe o seguinte.

    O plano 1 não guarda cards (são os da frente); o arquivo dele só existe para título e descrição, e, se os dois PCs
    criarem um, vale o mais novo."""
    groups = {}
    for plan in sorted(_plan_files(store), key=lambda plan: (str(plan.get("criado") or ""), plan["id"])):
        groups.setdefault(plan["frente"], []).append(plan)
    for front, plans in groups.items():
        top, used, kept = max([1] + [plan["numero"] for plan in plans]), {1}, []
        for plan in plans:
            if plan["numero"] == 1:
                kept = [other for other in kept if other["numero"] != 1]
            elif plan["numero"] in used or plan["numero"] < 1:
                top += 1
                plan["anterior"], plan["numero"] = plan["numero"], top
            used.add(plan["numero"])
            kept.append(plan)
        groups[front] = sorted(kept, key=lambda plan: plan["numero"])
    return groups


def _planned(store):
    """Cards que estão em algum plano. Plano de frente que não existe (apagada pela versão antiga) não conta."""
    items, groups = listing(store), _plan_groups(store)
    cards = {card["tarefa"] for item in items for card in item["cards"]}
    return cards | {card["tarefa"] for item in items for plan in groups.get(item["id"], ())
                    if plan.get("situacao") != "descartado" for card in plan["cards"]}


def _retire(store, front):
    """A frente saiu: os planos 2 em diante ficam descartados, para o número não voltar, e o título do plano 1 sai."""
    for plan in _plan_files(store):
        if plan["frente"] != front:
            continue
        if plan["numero"] == 1:
            (_folder(store) / PLANS / (plan["id"] + ".json")).unlink()
        elif plan.get("situacao") != "descartado":
            _write_plan(store, dict(plan, situacao="descartado"))


def _write_plan(store, plan):
    content = {key: value for key, value in plan.items() if key not in ("id", "anterior") and value not in (None, "")}
    if content["numero"] > 1:
        content.setdefault("cards", [])
    else:
        content.pop("cards", None)
    atomic_write(_folder(store) / PLANS / (plan["id"] + ".json"),
                 json.dumps(dict(content, atualizado=now()), ensure_ascii=False, indent=2) + "\n")


def renumber_plans(store):
    """Grava os números repetidos já resolvidos; devolve os planos que mudaram. Roda depois de sincronizar."""
    with store.lock():
        changed = [plan for plans in _plan_groups(store).values() for plan in plans if "anterior" in plan]
        for plan in changed:
            _write_plan(store, plan)
    return [dict(id=plan["id"], frente=plan["frente"], numero=plan["numero"], anterior=plan["anterior"]) for plan in changed]


def _plan(store, item, number):
    plan = next((plan for plan in _plan_groups(store).get(item["id"], ()) if plan["numero"] == number), None)
    if number == 1:
        return plan or dict(id="%s-%s" % (item["id"], secrets.token_hex(6)), frente=item["id"], numero=1, criado=now(), cards=[])
    if not plan:
        raise KeyError("A frente %s não tem o plano %s" % (item["nome"], number))
    if plan.get("situacao") == "descartado":
        raise ValueError("O plano %s foi descartado" % _label(item, number))
    return plan


def _texts(store, title=None, description=None, document=None):
    values = dict(titulo=None if title is None else " ".join(title.split()),
                  descricao=None if description is None else description.strip(),
                  documento=None if document is None else document.strip())
    if values["titulo"] is not None and not 0 < len(values["titulo"]) <= MAX_TITLE:
        raise ValueError("O título do plano precisa ter entre 1 e %d caracteres" % MAX_TITLE)
    if len(values["descricao"] or "") > MAX_DESCRIPTION:
        raise ValueError("A descrição do plano passa de %d caracteres" % MAX_DESCRIPTION)
    if find_terms("\n".join(filter(None, values.values())), store.terms):
        raise ValueError("Título, descrição ou documento do plano com termo confidencial; reescreva")
    return {key: value for key, value in values.items() if value is not None}


def _shown(item, plan):
    cards = item["cards"] if plan["numero"] == 1 else plan["cards"]
    return dict({key: plan[key] for key in ("numero", "titulo", "descricao", "documento", "situacao", "criado") if plan.get(key)},
                plano=_label(item, plan["numero"]), frente=item["nome"], cards=[card["tarefa"] for card in cards])


def plans(store, name):
    """Todos os planos da frente, inclusive os descartados."""
    item = find(store, name)
    found = _plan_groups(store).get(item["id"], [])
    if not any(plan["numero"] == 1 for plan in found):
        found = [dict(numero=1, cards=[])] + found
    return [_shown(item, plan) for plan in found]


def create_plan(store, name, title, description=None, document=None):
    if not title:
        raise ValueError("Informe --titulo do plano novo")
    texts = _texts(store, title, description, document)
    with store.lock():
        item = find(store, name)
        number = max([1] + [plan["numero"] for plan in _plan_groups(store).get(item["id"], ())]) + 1
        plan = dict(texts, id="%s-%s" % (item["id"], secrets.token_hex(6)), frente=item["id"], numero=number, criado=now(), cards=[])
        _write_plan(store, plan)
    return _shown(item, plan)


def change_plan(store, name, number, title=None, description=None, document=None, state=None):
    """Renomeia ou muda só o informado; `state` `-` tira a situação gravada."""
    texts = _texts(store, title, description, document)
    if state not in (None, "-", "planejando", "pausado"):
        raise ValueError("Situação inválida: use planejando, pausado ou -; descartar tem comando próprio")
    if not texts and state is None:
        raise ValueError("Informe o que mudar: --titulo, --descricao, --documento ou --situacao")
    with store.lock():
        item = find(store, name)
        plan = dict(_plan(store, item, number), **texts)
        if state is not None:
            plan["situacao"] = None if state == "-" else state
        _write_plan(store, plan)
    return _shown(item, plan)


def discard_plan(store, name, number):
    """Muda a situação e mantém o arquivo, para o número não voltar. Nenhuma tarefa muda."""
    with store.lock():
        item = find(store, name)
        if number == 1:
            raise ValueError("O plano 1 é o da própria frente, que a fila usa; ele não é descartado")
        plan = dict(_plan(store, item, number), situacao="descartado")
        _write_plan(store, plan)
    return _shown(item, plan)


def link(store, name, number, ref, move=False):
    """Liga a tarefa a um plano de número 2 em diante; no plano 1 vale `include`."""
    with store.lock():
        item, items = find(store, name), listing(store)
        plan = _plan(store, item, number)
        task = _card(store, items, item["id"], ref, number, move)
        if any(card["tarefa"] == task for card in plan["cards"]):
            return _shown(item, plan)
        if len(plan["cards"]) >= MAX_CARDS:
            raise ValueError("O plano passa de %d cards" % MAX_CARDS)
        _release(store, items, task)
        plan = dict(_plan(store, item, number))
        plan["cards"] = plan["cards"] + [dict(tarefa=task)]
        _write_plan(store, plan)
    return _shown(item, plan)


def unlink(store, name, number, ref):
    """Tira a tarefa de um plano de número 2 em diante, sem mudar a tarefa."""
    with store.lock():
        item = find(store, name)
        plan, data = _plan(store, item, number), _task(store, ref)
        kept = [card for card in plan["cards"] if card["tarefa"] != data["id"]]
        if len(kept) == len(plan["cards"]):
            raise ValueError("%s não está no plano %s" % (_number(data), _label(item, number)))
        plan = dict(plan, cards=kept)
        _write_plan(store, plan)
    return _shown(item, plan)


# Leitura ---------------------------------------------------------------------
def _waits(data, role, asked, stage):
    """O card espera o ok da pessoa: pergunta aberta para ela, `aguardando` dela ou PR à espera na primeira validação."""
    from .commands import DEFAULT_RECIPIENT
    if role in CLOSED:
        return False
    waiting = (data.get("aguardando") or "").strip().casefold()
    if waiting and waiting.split()[0].strip(",.:;") not in (DEFAULT_RECIPIENT.casefold(), "voce"):
        return False
    return bool(waiting) or data["id"] in asked or data.get("coluna") == stage


def _asked(index, roles):
    """Cards com pergunta aberta para a pessoa."""
    from .commands import DEFAULT_RECIPIENT
    return {data["sobre"] for data in index.values() if data.get("tipo") == "pergunta" and data.get("sobre")
            and not data.get("resposta") and roles.get(data.get("coluna")) not in CLOSED
            and (data.get("destinatario") or DEFAULT_RECIPIENT) == DEFAULT_RECIPIENT}


def purposes(docs):
    """{frente: para que ela serve}, de `docs/frentes.json` no Docs; sem o arquivo ou ilegível, nada. Linha ruim fica de fora."""
    try:
        rows = json.loads((Path(docs) / "docs" / "frentes.json").read_text(encoding="utf-8"))["frentes"] if docs else []
        rows = [row for row in rows if isinstance(row, dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {_plain(row["frente"]): row["serve"].strip() for row in rows
            if isinstance(row.get("frente"), str) and isinstance(row.get("serve"), str) and row["serve"].strip()}


def cover(store, docs=None):
    """Todas as frentes, mesmo sem plano, com o que o Mapa mostra no alto do cartão (#922)."""
    found, said = [], purposes(docs)
    for item in listing(store):
        text = next((said[name] for name in names(item) if name in said), None)
        if text and hides(text, store.terms):
            text = None
        found.append(dict(face(item), id=item["id"], pausada=bool(item["pausada"]), **({"para_que": text} if text else {})))
    return sorted(found, key=lambda item: item["numero"] or 0)


def board(store, tasks=None):
    """Planos para o Quadro: ordem, quem entrou depois e quem espera o ok. Card arquivado ou apagado não conta."""
    items = [item for item in listing(store) if item["cards"]]
    if not items:
        return []
    index, roles = tree.index_of(tasks if tasks is not None else store.view()), _roles(store)
    asked, stage = _asked(index, roles), next(iter(store.column_ids("validacao")), None)
    result = []
    for item in items:
        cards = []
        for card in item["cards"]:
            data = index.get(card["tarefa"])
            role = roles.get(data.get("coluna")) if data else None
            if data and role != "arquivado":
                cards.append(dict(id=data["id"], depois=bool(card.get("entrou_depois")), espera=_waits(data, role, asked, stage)))
        if cards:
            result.append(dict(face(item), id=item["id"], cards=cards))
    return result


def board_plans(store, tasks=None):
    """`board` mais os outros planos de cada frente (#901). Frente com um plano só sai como no `board`."""
    fronts_items = listing(store)
    groups = _plan_groups(store)
    tasks = tasks if tasks is not None else store.view()
    first = {entry["id"]: entry for entry in board(store, tasks)}
    if not groups:
        return list(first.values())
    index, roles = tree.index_of(tasks), _roles(store)
    asked, stage = _asked(index, roles), next(iter(store.column_ids("validacao")), None)
    seen = {card["tarefa"] for item in fronts_items for card in item["cards"]}
    result = []
    for item in fronts_items:
        plans = [plan for plan in groups.get(item["id"], ()) if plan.get("situacao") != "descartado"]
        extras = [plan for plan in plans if plan["numero"] > 1]
        own = next((plan for plan in plans if plan["numero"] == 1), {})
        # Plano com título aparece mesmo sem nenhuma tarefa.
        entry = first.get(item["id"]) or (dict(face(item), id=item["id"], cards=[]) if own.get("titulo") else None)
        if entry:
            result.append(dict(entry, **_heading(item, own or dict(numero=1), bool(extras))))
        for plan in extras:
            cards = []
            for card in plan["cards"]:
                data = index.get(card["tarefa"])
                role = roles.get(data.get("coluna")) if data else None
                # Card repetido por dois PCs, ou posto na frente pela versão antiga: vale o primeiro plano.
                if data and role != "arquivado" and card["tarefa"] not in seen:
                    seen.add(card["tarefa"])
                    cards.append(dict(id=data["id"], depois=False, espera=_waits(data, role, asked, stage)))
            result.append(dict(face(item), id="%s:%s" % (item["id"], plan["id"]), cards=cards, **_heading(item, plan, True)))
    return result


def _heading(item, plan, several):
    """Identificador (`Agentes-2`) só quando a frente tem mais de um plano; título e descrição, quando houver."""
    return {key: value for key, value in dict(
        rotulo=_label(item, plan["numero"]) if several or plan["numero"] > 1 else None,
        titulo=plan.get("titulo"), descricao=plan.get("descricao"), situacao=plan.get("situacao")).items() if value}


def without_plan(store, name):
    """Cards abertos do assunto da frente que não estão em nenhum plano."""
    item = find(store, name)
    if not item["assunto"]:
        raise ValueError("A frente %s não tem assunto; informe com task frente definir --assunto" % item["nome"])
    index, roles = tree.index_of(store.view()), _roles(store)
    planned = _planned(store)
    known = {entry["id"] for entry in subjects.listing(store)}
    found = [data for data in index.values() if data["id"] not in planned and data.get("tipo") != "pergunta"
             and data.get("nivel") != "epico" and roles.get(data.get("coluna")) not in CLOSED
             and tree.subject(data, index, known)[0] == item["assunto"]]
    return [{key: data.get(key) for key in ("numero", "titulo", "coluna", "aguardando", "issue") if data.get(key)}
            for data in sorted(found, key=lambda data: data.get("numero") or 0)]


def next_cards(store):
    """O próximo card de cada plano ativo, para pegar agora. É recomendação: o primeiro que ainda não começou, na ordem
    do plano, sem espera nem dependência aberta. Entre os planos vale a prioridade calculada do card."""
    tasks = store.view()
    index, roles = tree.index_of(tasks), _roles(store)
    paused = {item["id"] for item in listing(store) if item["pausada"]}
    role = lambda ref: roles.get(index[ref].get("coluna")) if ref in index else None
    def brief(data):
        value, reason = tree.priority(data, index)
        return dict({key: data[key] for key in ("id", "numero", "titulo") if data.get(key)},
                    **(dict(prioridade=value, prioridade_motivo=reason) if value else {}))
    found = []
    for plan in board(store, tasks):
        if plan["id"] in paused:
            continue
        cards = [index[card["id"]] for card in plan["cards"] if not card["espera"]]
        ready = next((data for data in cards if role(data["id"]) in ("entrada", "pronto") and not data.get("aguardando")
                      and all(role(ref) in (*CLOSED, None) for ref in data.get("dependencias") or [])), None)
        if ready:
            found.append(dict(plano=plan["nome"], card=brief(ready),
                              andamento=[brief(data) for data in cards if role(data["id"]) == "ativo"]))
    return sorted(found, key=lambda item: (item["card"].get("prioridade") or 9, item["plano"].casefold()))


def delivered(store, days=7, today=None):
    """Cards concluídos no período, separados em do plano e fora do plano, para a retrospectiva. Fora do plano não é erro."""
    planned = _planned(store)
    done = finished(store, days, today)
    inside = sum(identifier in planned for identifier in done)
    return dict(dias=days, do_plano=inside, fora_do_plano=len(done) - inside)


def _last(pattern, text):
    found = pattern.findall(text or "")
    return found[-1] if found else None


def detail(store, identifier, stopped):
    """Card com o que o próximo chat precisa: etapa, issue, branch, PR e o que falta."""
    task = store.get(identifier)
    data = task["data"]
    names = {column["id"]: column["nome"] for column in store.columns()}
    branch = (_last(_NOTE_BRANCH, task["body"])
              or next((stop.get("branch") for stop in stopped.get(data["id"], {}).values()), None))
    return {key: value for key, value in dict(
        id=data["id"], numero=data.get("numero"), titulo=data["titulo"], etapa=names.get(data["coluna"]),
        issue=data.get("issue"), branch=branch, pr=_last(_NOTE_PR, task["body"]),
        falta=data.get("proximo_passo")).items() if value}


def stop_warnings(data, stopped, machine=None):
    """Código do card que não saiu do computador onde foi escrito."""
    return ["%s tem %s no computador %s, na branch %s.%s" % (
        _number(data), text, place, stop.get("branch") or "?",
        " Só dá para continuar esse código por lá, ou depois do envio." if machine and place != agents._machine(machine) else
        " Isso não passa para outro computador.")
        for place, stop in stopped.get(data["id"], {}).items() if (text := _stop_text(stop))]


def resume(store, name, machine=None):
    """O necessário para um chat novo seguir o plano: documentos, card atual, o próximo e os avisos.

    Fica de fora o histórico: conversas, testes antigos e a lista dos concluídos, que seguem nos cards."""
    item = find(store, name)
    index, roles = tree.index_of(store.view()), _roles(store)
    names = {column["id"]: column["nome"] for column in store.columns()}
    shown = next((entry for entry in board(store) if entry["id"] == item["id"]), dict(cards=[]))["cards"]
    role = lambda task: roles.get(index[task]["coluna"])
    done = [card for card in shown if role(card["id"]) == "concluido"]
    opened = [card for card in shown if card not in done]
    result = dict(frente=item["nome"], agente=item["agente"], documentos=item["documentos"],
                  progresso="%d de %d" % (len(done), len(shown)), abertos=[], atual=None, proximo=None, avisos=[])
    for position, card in enumerate(shown, 1):
        if card in done:
            continue
        data = index[card["id"]]
        line = dict(posicao=position, numero=data.get("numero"), titulo=data["titulo"], etapa=names.get(data["coluna"]))
        line.update({key: True for key, value in (("espera_seu_ok", card["espera"]), ("entrou_depois", card["depois"])) if value})
        if data.get("aguardando"):
            line["aguardando"] = data["aguardando"]
        result["abertos"].append(line)
    current = _current([dict(tarefa=card["id"]) for card in opened], index, roles)
    stopped = stops(store)
    if current:
        result["atual"] = detail(store, current["tarefa"], stopped)
        result["proximo"] = next((line for line, card in zip(result["abertos"], opened) if card["id"] != current["tarefa"]
                                  and not line.get("aguardando") and role(card["id"]) in ("entrada", "pronto", "ativo")), None)
    for card in opened:
        result["avisos"] += stop_warnings(index[card["id"]], stopped, machine)
    return result


# Ponto de parada -------------------------------------------------------------
def _stops_file(store, machine):
    return _folder(store) / STOPS / (agents._machine(machine) + ".json")


def stops(store):
    """{tarefa: {máquina: {branch, sem_commit, sem_envio, em}}}."""
    found, folder = {}, _folder(store) / STOPS
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        for task, stop in (_read(path) or {}).items():
            if isinstance(stop, dict):
                found.setdefault(task, {})[path.stem] = stop
    return found


def _stop_text(stop):
    return " e ".join(text for key, text in (("sem_commit", "código sem commit"), ("sem_envio", "commit sem envio")) if stop.get(key))


def _git(cwd, *args):
    try:
        result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=3,
                                encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None if result.returncode else result.stdout


def _worktree(cwd, numbers):
    """(pasta, branch) da worktree cuja branch leva o número da issue; a conversa pode estar em outra pasta do repositório."""
    folder = None
    for line in (_git(cwd, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            folder = line[9:]
        elif line.startswith("branch refs/heads/") and line[18:].partition("-")[0] in numbers:
            return folder, line[18:]
    return None


def checkpoint(store, machine, task, cwd, when=None, wait=None):
    """Ao fim da resposta, anota se o card do plano tem código que não saiu deste computador. Só grava mudança."""
    if not cwd or task not in _planned(store):
        return False
    numbers = {ref.rsplit("#", 1)[1] for ref in store.get(task)["data"].get("issue") or [] if "#" in ref}
    place = _worktree(cwd, numbers) if numbers else None
    if not place:
        return False
    folder, branch = place
    status = _git(folder, "status", "--porcelain")
    unsent = _git(folder, "rev-list", "--count", "HEAD", "--not", "--remotes")
    if status is None or unsent is None:
        return False
    stop = dict(branch=branch, sem_commit=bool(status.strip()), sem_envio=unsent.strip() != "0")
    path = _stops_file(store, machine)
    with store.lock(wait):  # só a gravação: o Git acima pode demorar
        data = _read(path) or {}
        if {key: value for key, value in data.get(task, {}).items() if key != "em"} == stop:
            return False
        data[task] = dict(stop, em=when or now())
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True
