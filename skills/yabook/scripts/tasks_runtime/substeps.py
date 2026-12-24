"""Subetapas do card: `subetapas: [{numero, titulo, estado}]`, no próprio frontmatter da tarefa.

A subetapa pode indicar `teste` e `arquivos`. Com o teste, marcá-la como feita testa e faz o commit (`delivery`)."""
import re

STATES = ("pendente", "andamento", "feita")
MAX_ITEMS, MAX_TITLE, MAX_TEST, MAX_FILES = 30, 160, 500, 200
_COMMIT = re.compile(r"[0-9a-f]{7,40}")
_REFERENCE = dict(provedor=re.compile(r"[a-z0-9-]{1,40}"), conversa=re.compile(r"[\w.:-]{1,120}"),
                  maquina=re.compile(r"[\w. -]{1,80}"), em=re.compile(r"[\dT:+.Z-]{10,40}"))


def _text(value, limit):
    return isinstance(value, str) and value.strip() and len(value) <= limit and not any(ord(ch) < 32 for ch in value)


def _validate_work(item):
    """Teste, arquivos e commit, iguais na subetapa e na entrega da task."""
    if "teste" in item and not _text(item["teste"], MAX_TEST):
        raise ValueError("O teste precisa ser um comando de uma linha com até %d caracteres" % MAX_TEST)
    names = item.get("arquivos", [])
    if not isinstance(names, list) or len(names) > MAX_FILES or not all(_text(name, 400) for name in names):
        raise ValueError("Os arquivos precisam ser uma lista de até %d caminhos" % MAX_FILES)
    for key in ("commit", "conferido"):
        if key in item and not (isinstance(item[key], str) and _COMMIT.fullmatch(item[key])):
            raise ValueError("Commit inválido no card")


def validate(items):
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError("Subetapas precisam ser uma lista de até %d itens" % MAX_ITEMS)
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not {"numero", "titulo", "estado"} <= set(item) <= {
                "numero", "titulo", "estado", "teste", "arquivos", "commit"}:
            raise ValueError("Subetapa inválida")
        number, title = item["numero"], item["titulo"]
        if type(number) is not int or number < 1 or number in seen:
            raise ValueError("Número de subetapa inválido ou repetido")
        if not _text(title, MAX_TITLE):
            raise ValueError("O título da subetapa precisa ter entre 1 e %d caracteres" % MAX_TITLE)
        if item["estado"] not in STATES:
            raise ValueError("Estado da subetapa inválido; use " + ", ".join(STATES))
        _validate_work(item)
        seen.add(number)


def reference(chat):
    """A referência de uma conversa é válida: só identificação, sem espaço para texto."""
    return (isinstance(chat, dict) and {"provedor", "conversa"} <= set(chat) <= set(_REFERENCE)
            and all(isinstance(value, str) and _REFERENCE[key].fullmatch(value) for key, value in chat.items()))


def validate_card(data):
    """Tudo o que a entrega grava no card."""
    validate(data.get("subetapas", []))
    delivery = data.get("entrega", {})
    if not isinstance(delivery, dict) or not set(delivery) <= {"teste", "arquivos", "branch", "commit", "conferido"}:
        raise ValueError("Entrega inválida")
    _validate_work(delivery)
    if "branch" in delivery and not _text(delivery["branch"], 250):
        raise ValueError("Branch da entrega inválida")
    chats = data.get("conversas", [])
    if not isinstance(chats, list) or not all(reference(chat) for chat in chats):
        raise ValueError("O card guarda só a referência da conversa: provedor, conversa, máquina e data")


def progress(data):
    """`2 de 3`, ou None em card sem subetapas."""
    items = data.get("subetapas") or []
    return "%d de %d" % (sum(item["estado"] == "feita" for item in items), len(items)) if items else None


def _find(items, number):
    found = next((item for item in items if item["numero"] == number), None)
    if found is None:
        raise ValueError("Subetapa inexistente: %s" % number if number else "Informe --numero da subetapa")
    return found


def _delivery(required):
    """A entrega testada é da parte de Agentes; sem ela, a subetapa simples continua valendo."""
    try:
        from . import delivery
        return delivery
    except ImportError:  # plugins separados
        if required:
            raise
        return None


def change(tasks, identifier, action, *, titles=(), number=None, state=None, test=None, paths=None, message=None,
           folder=".", origin=None):
    """Inclui, marca ou exclui subetapas. A gravação do card valida a lista inteira."""
    delivery = _delivery(test or paths)
    work = {key: value for key, value in (("teste", test), ("arquivos", delivery.files(paths) if paths else None)) if value}
    if action == "excluir" and (work or message):
        raise ValueError("excluir recebe só --numero")
    if action == "incluir" and work and len(titles) > 1:
        raise ValueError("Com --teste ou --arquivo, inclua uma subetapa por vez")
    done = None
    if action == "marcar" and state == "feita":
        data = tasks.store.get(identifier)["data"]
        item = dict(_find(data.get("subetapas", []), number), **work)
        validate([item])
        if item.get("teste"):  # fora da trava: o teste pode demorar
            done = _delivery(True).commit(tasks.store, identifier, folder, title=item["titulo"], test=item["teste"],
                                   paths=item.get("arquivos"), message=message)
    if message and not done:
        raise ValueError("--mensagem vale ao marcar como feita uma subetapa com teste")
    with tasks.store.lock():
        task = tasks.store.get(identifier)
        items = [dict(item) for item in task["data"].get("subetapas", [])]
        changes, note = {}, None
        if action == "incluir":
            if not titles:
                raise ValueError("Informe --titulo da subetapa")
            for title in titles:
                items.append(dict(numero=max((item["numero"] for item in items), default=0) + 1,
                                  titulo=" ".join(title.split()), estado=STATES[0], **work))
        else:
            found = _find(items, number)
            if action == "excluir":
                items.remove(found)
            elif not state:
                raise ValueError("Informe --estado: " + ", ".join(STATES))
            else:
                found.update(work, estado=state)
                if state != "feita":
                    found.pop("commit", None)
                elif delivery:
                    changes = delivery.conversation(task["data"], origin, tasks.cfg.get("machine"))
        if done:
            changes["entrega"] = dict(task["data"].get("entrega") or {}, branch=done["branch"])
            if done["commit"]:
                found["commit"] = done["commit"]
                note = "Subetapa %d: commit %s na branch %s, com o teste passando." % (number, done["commit"], done["branch"])
        validate(items)
        result = tasks.edit(task["data"]["id"], dict(changes, subetapas=items), append=note, expected_revision=task["revision"])
    return dict(result, subetapas=items, **({key: value for key, value in done.items() if value} if done else {}))
