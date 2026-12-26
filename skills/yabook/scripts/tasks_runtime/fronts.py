"""Frentes e seus planos (#964): `frentes/<frente>.json` guarda o agente dono e os cards em ordem.

A etapa não é copiada: o quadro e a continuação leem cada card. Início, PR e integração já chegam ao card pelo
fluxo da issue; aqui só fica o que o card não sabe: código que ainda não saiu do computador, gravado ao fim de
cada resposta em `frentes/paradas/<máquina>.json`. Um arquivo por máquina não disputa o mesmo registro no Git.
"""
import json
import re
import subprocess
from pathlib import Path

from . import agents, events, subjects, tree
from .choice import finished
from .precommit_hook import find_terms
from .store import atomic_write, now, slug

DIRECTORY = "frentes"
STOPS = "paradas"
MAX_NAME = 40
MAX_CARDS = 200
CLOSED = ("concluido", "arquivado")
# Cor da frente, na ordem em que o programa entrega; o tom de cada nome está em `site/app.css`. A décima frente em diante usa as mesmas em um quadrado.
COLORS = ("azul", "verde", "laranja", "roxo", "marrom", "amarelo", "vermelho", "preto", "branco")
COLORS += tuple(color + "-quadrado" for color in COLORS)
POSITIONS = ("agora", "seguida", "fim")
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


def listing(store):
    """Frentes cadastradas; arquivo inválido não derruba as outras."""
    items = []
    folder = _folder(store)
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        data = _read(path)
        if not data or not isinstance(data.get("nome"), str) or not isinstance(data.get("cards"), list):
            continue
        cards = [dict(tarefa=card["tarefa"], **({"entrou_depois": True} if card.get("entrou_depois") else {}))
                 for card in data["cards"] if isinstance(card, dict) and isinstance(card.get("tarefa"), str)]
        items.append(dict(id=path.stem, nome=data["nome"], agente=data.get("agente"), desenvolvedor=data.get("desenvolvedor"),
                          pausada=data.get("pausada") is True, assunto=data.get("assunto"),
                          documentos=[str(item) for item in data.get("documentos") or []],
                          fechado_em=data.get("fechado_em"), cor=data.get("cor") if data.get("cor") in COLORS else None, cards=cards))
    for item in items:  # frente de antes da cor: recebe uma livre, gravada na próxima alteração
        item["cor"] = item["cor"] or _free_color(items)
    return items


def _free_color(items):
    used = {item["cor"] for item in items}
    return next((color for color in COLORS if color not in used), COLORS[0])


def face(item, number=None, role="coordenador"):
    """Como uma frente aparece em toda tela: cor, número e nome. Sem `number`, o do coordenador."""
    owner = re.match(r"\$(\d+)", item["agente"] or "")
    return dict(nome=item["nome"], cor=item["cor"], numero=number or (int(owner.group(1)) if owner else None), papel=role)


def identities(store):
    """Quem é cada agente e de que frente é cada card: (`agente -> {nome, cor, papel}`, `card -> {nome, cor, agente}`).

    O desenvolvedor herda a cor do coordenador: pelo segundo papel da frente ou pelo card dela em que trabalha."""
    items = listing(store)
    cards = {card["tarefa"]: item for item in items for card in item["cards"]}
    crew = {ref: item for item in items for ref in _crew(item)}
    people = {}
    for data in agents.all_agents(store):
        ref = agents.reference(data)
        if item := crew.get(ref) or cards.get(data.get("frente")):
            people[ref] = face(item, data["numero"], "coordenador" if item["agente"] == ref else "desenvolvedor")
    return people, {task: face(item) for task, item in cards.items()}


def _plain(name):
    return slug(str(name).lstrip("+"), limit=60)


def find(store, name):
    """Frente pelo nome (com ou sem `+`) ou pelo `$n` de um agente dela."""
    items, name = listing(store), str(name or "").strip()
    if name.startswith("$"):
        owner = agents.reference(agents.get(store, name))
        found = [item for item in items if owner in _crew(item)]
    else:
        found = [item for item in items if item["id"] == _plain(name)]
    if not found:
        raise KeyError("Frente inexistente: %s. Cadastradas: %s" % (name, ", ".join(item["nome"] for item in items) or "nenhuma"))
    return found[0]


def _crew(item):
    """Agentes da frente: o dono e, na frente com dois papéis, o desenvolvedor. Com ele, o dono é o coordenador."""
    return [ref for ref in (item["agente"], item["desenvolvedor"]) if ref]


def of_agent(store, data):
    """Frente do agente, ou None."""
    return next((item for item in listing(store) if agents.reference(data) in _crew(item)), None)


def _write(store, item):
    content = {key: value for key, value in item.items() if key != "id" and value not in (None, [], False)}
    content.setdefault("cards", [])
    atomic_write(_folder(store) / (item["id"] + ".json"),
                 json.dumps(dict(content, atualizado=now()), ensure_ascii=False, indent=2) + "\n")


def _elsewhere(items, task, own):
    return next((item for item in items if item["id"] != own and any(card["tarefa"] == task for card in item["cards"])), None)


def _number(data):
    return "@%s" % data["numero"] if data.get("numero") else data["id"]


def _card(store, items, own, ref):
    ref = str(ref).strip()
    data = store.get(store.resolve("@" + ref if ref.isdigit() else ref))["data"]
    if data.get("tipo") == "pergunta" or data.get("nivel") == "epico":
        raise ValueError("%s é %s e não entra em plano" % (_number(data), "pergunta" if data.get("tipo") == "pergunta" else "épico"))
    if other := _elsewhere(items, data["id"], own):
        raise ValueError("%s já está no plano %s" % (_number(data), other["nome"]))
    return data["id"]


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


def define(store, name, *, agent=None, subject=None, documents=None, plan=None, developer=None, machine=None, color=None):
    """Cria a frente ou altera só o informado. `plan` é o JSON do plano fechado e substitui os cards do anterior."""
    plan = plan or {}
    if not isinstance(plan, dict):
        raise ValueError("O plano precisa ser um objeto JSON")
    name = " ".join(str(name or plan.get("frente") or "").split())
    if not name.strip("+ ") or len(name) > MAX_NAME:
        raise ValueError("O nome da frente precisa ter entre 1 e %d caracteres" % MAX_NAME)
    agent = agent or plan.get("agente")
    developer = str(developer or plan.get("desenvolvedor") or "").strip()
    subject = subject or plan.get("assunto")
    if documents is None and plan.get("documentos"):
        documents = plan["documentos"]
    documents = None if documents is None else [str(item).strip() for item in documents if str(item).strip()]
    if find_terms("\n".join([name, *(documents or [])]), store.terms):
        raise ValueError("Nome ou documento da frente com termo confidencial; reescreva")
    with store.lock():
        items = listing(store)
        identifier = _plain(name)
        item = next((entry for entry in items if entry["id"] == identifier), None) or dict(
            id=identifier, nome=name, agente=None, desenvolvedor=None, pausada=False, assunto=None, documentos=[],
            fechado_em=None, cor=_free_color(items), cards=[])
        if color:
            if color not in COLORS:
                raise ValueError("Cor inválida: %s. Use %s" % (color, ", ".join(COLORS)))
            if other := next((entry for entry in items if entry["id"] != identifier and entry["cor"] == color
                               and (_read(_folder(store) / (entry["id"] + ".json")) or {}).get("cor")), None):  # a cor automática cede
                raise ValueError("A cor %s já é da frente %s" % (color, other["nome"]))
            item["cor"] = color
        _staff(store, items, item, agent, developer)
        if subject:
            item["assunto"] = subjects.resolve(store, subject)
        if documents is not None:
            item["documentos"] = documents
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
        _write(store, item)
    return item


def _roles(store):
    return {column["id"]: column["papel"] for column in store.columns()}


def _current(cards, index, roles):
    """Card atual: o primeiro em andamento; sem nenhum, o primeiro em validação ou o primeiro aberto."""
    role = lambda card: roles.get(index.get(card["tarefa"], {}).get("coluna"))
    for wanted in (("ativo",), ("validacao",), ("entrada", "pronto")):
        if found := next((card for card in cards if role(card) in wanted), None):
            return found
    return None


def include(store, name, ref, position=None):
    """Põe o card no plano ou muda a posição de um que já está nele. Card novo fica marcado como `entrou_depois`."""
    with store.lock():
        item = find(store, name)
        task = _card(store, listing(store), item["id"], ref)
        existing = next((card for card in item["cards"] if card["tarefa"] == task), None)
        cards = [card for card in item["cards"] if card is not existing]
        position = str(position or "fim").strip().casefold()
        if position == "fim":
            target = len(cards)
        elif position in POSITIONS:
            current = _current(cards, tree.index_of(store.list()), _roles(store))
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


def delete(store, name):
    """Exclui o cadastro da frente; os cards ficam como estão."""
    with store.lock():
        item = find(store, name)
        (_folder(store) / (item["id"] + ".json")).unlink()
    return dict(excluida=item["nome"])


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


def board(store, tasks=None):
    """Planos para o Quadro: ordem, quem entrou depois e quem espera o ok. Card arquivado ou apagado não conta."""
    items = [item for item in listing(store) if item["cards"]]
    if not items:
        return []
    index, roles = tree.index_of(tasks if tasks is not None else store.list()), _roles(store)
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


def without_plan(store, name):
    """Cards abertos do assunto da frente que não estão em nenhum plano."""
    item = find(store, name)
    if not item["assunto"]:
        raise ValueError("A frente %s não tem assunto; informe com task frente definir --assunto" % item["nome"])
    index, roles = tree.index_of(store.list()), _roles(store)
    planned = {card["tarefa"] for entry in listing(store) for card in entry["cards"]}
    known = {entry["id"] for entry in subjects.listing(store)}
    found = [data for data in index.values() if data["id"] not in planned and data.get("tipo") != "pergunta"
             and data.get("nivel") != "epico" and roles.get(data.get("coluna")) not in CLOSED
             and tree.subject(data, index, known)[0] == item["assunto"]]
    return [{key: data.get(key) for key in ("numero", "titulo", "coluna", "aguardando", "issue") if data.get(key)}
            for data in sorted(found, key=lambda data: data.get("numero") or 0)]


def next_cards(store):
    """O próximo card de cada plano ativo, para pegar agora. É recomendação: o primeiro que ainda não começou, na ordem
    do plano, sem espera nem dependência aberta. Entre os planos vale a prioridade calculada do card."""
    tasks = store.list()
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
    planned = {card["tarefa"] for item in listing(store) for card in item["cards"]}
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
    index, roles = tree.index_of(store.list()), _roles(store)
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


def checkpoint(store, machine, task, cwd, when=None):
    """Ao fim da resposta, anota se o card do plano tem código que não saiu deste computador. Só grava mudança."""
    if not cwd or not any(card["tarefa"] == task for item in listing(store) for card in item["cards"]):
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
    with store.lock():  # só a gravação: o Git acima pode demorar
        data = _read(path) or {}
        if {key: value for key, value in data.get(task, {}).items() if key != "em"} == stop:
            return False
        data[task] = dict(stop, em=when or now())
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True
