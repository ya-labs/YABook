"""Subetapas do card: `subetapas: [{numero, titulo, estado}]`, no próprio frontmatter da tarefa."""
STATES = ("pendente", "andamento", "feita")
MAX_ITEMS, MAX_TITLE = 30, 160


def validate(items):
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError("Subetapas precisam ser uma lista de até %d itens" % MAX_ITEMS)
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"numero", "titulo", "estado"}:
            raise ValueError("Subetapa inválida")
        number, title = item["numero"], item["titulo"]
        if type(number) is not int or number < 1 or number in seen:
            raise ValueError("Número de subetapa inválido ou repetido")
        if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE or any(ord(ch) < 32 for ch in title):
            raise ValueError("O título da subetapa precisa ter entre 1 e %d caracteres" % MAX_TITLE)
        if item["estado"] not in STATES:
            raise ValueError("Estado da subetapa inválido; use " + ", ".join(STATES))
        seen.add(number)


def progress(data):
    """`2 de 3`, ou None em card sem subetapas."""
    items = data.get("subetapas") or []
    return "%d de %d" % (sum(item["estado"] == "feita" for item in items), len(items)) if items else None


def change(tasks, identifier, action, *, titles=(), number=None, state=None):
    """Inclui, marca ou exclui subetapas. A gravação do card valida a lista inteira."""
    with tasks.store.lock():
        task = tasks.store.get(identifier)
        items = [dict(item) for item in task["data"].get("subetapas", [])]
        if action == "incluir":
            if not titles:
                raise ValueError("Informe --titulo da subetapa")
            for title in titles:
                items.append(dict(numero=max((item["numero"] for item in items), default=0) + 1,
                                  titulo=" ".join(title.split()), estado=STATES[0]))
        else:
            found = next((item for item in items if item["numero"] == number), None)
            if found is None:
                raise ValueError("Subetapa inexistente: %s" % number if number else "Informe --numero da subetapa")
            if action == "excluir":
                items.remove(found)
            elif not state:
                raise ValueError("Informe --estado: " + ", ".join(STATES))
            else:
                found["estado"] = state
        validate(items)
        result = tasks.edit(task["data"]["id"], dict(subetapas=items), expected_revision=task["revision"])
    return dict(result, subetapas=items)
