"""Dependências direcionais entre tarefas do mesmo quadro."""


def validate(index, data, previous=()):
    identifier = data["id"]
    targets = data.get("dependencias", [])
    if not isinstance(targets, list) or any(not isinstance(ref, str) for ref in targets):
        raise ValueError("Dependências precisam ser uma lista de ids de tarefas")
    for target in targets:
        if target == identifier:
            raise ValueError("Uma tarefa não pode depender de si mesma: " + identifier)
        if target not in previous and (target not in index or index[target].get("tipo") == "pergunta"):
            raise ValueError("Dependência inexistente ou inválida: " + target)
    if len(set(targets)) != len(targets):
        raise ValueError("Dependência repetida")
    pending, visited = list(targets), set()
    while pending:
        target = pending.pop()
        if target == identifier:
            raise ValueError("Dependência formaria um ciclo: " + identifier)
        if target not in visited:
            visited.add(target)
            pending.extend(index.get(target, {}).get("dependencias", []))


def describe(ref, index, roles):
    task = index.get(ref)
    if not task:
        return dict(id=ref, indisponivel=True)
    role = roles.get(task.get("coluna"))
    return dict(id=ref, numero=task.get("numero"), titulo=task["titulo"], papel=role,
                indisponivel=role == "arquivado")
