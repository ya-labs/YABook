"""Política e metadados do anexo de contexto de épicos."""
from datetime import datetime

from .materials import SAO_PAULO
from .tree import chain, own_code

DEFAULT_DAYS = 7
GUIDANCE = ("Contexto de épico: com duas filhas ou decisão de negócio, mantenha o anexo local "
            "conforme task.md. Revise em decisões, descobertas e ao concluir uma filha.")


def days_limit(cfg):
    value = cfg.get("contexto_epico_dias", DEFAULT_DAYS)
    if type(value) is not int or value < 1:
        raise ValueError("tasks.contexto_epico_dias precisa ser um inteiro positivo")
    return value


def attachment(epic):
    suffixes = {epic["id"]}
    code = own_code(epic)
    if code:
        suffixes.add(str(code[1]))
    names = {f"contexto-{suffix}.md".casefold() for suffix in suffixes}
    matches = [item for item in epic.get("anexos", []) if item["nome"].casefold() in names]
    return max(matches, key=lambda item: datetime.fromisoformat(item["alterado_em"]).timestamp()
               if item.get("alterado_em") else float("-inf"), default=None)


def for_task(data, index):
    epic = next((item for item in chain(data, index) if item.get("nivel") == "epico"), None)
    if epic and (item := attachment(epic)):
        return dict(epico=epic["id"], numero=epic.get("numero"), anexo=item)


def audit(index, roles, day, limit):
    child_counts, with_active_child = {}, set()
    for item in index.values():
        parent = item.get("pai")
        role = roles.get(item.get("coluna"))
        if not parent or item.get("tipo") == "pergunta" or role == "arquivado":
            continue
        child_counts[parent] = child_counts.get(parent, 0) + 1
        if role == "ativo":
            with_active_child.update(ancestor["id"] for ancestor in chain(item, index)[1:])
    for epic in index.values():
        identifier = epic["id"]
        if (epic.get("nivel") != "epico" or roles.get(epic.get("coluna")) in ("concluido", "arquivado")
                or not (epic.get("contexto_epico_decisao") or child_counts.get(identifier, 0) >= 2)):
            continue
        item = attachment(epic)
        if not item:
            yield epic, dict(estado="ausente")
        elif identifier in with_active_child:
            stamp = item.get("alterado_em")
            if not stamp:
                yield epic, dict(estado="sem_data", anexo=item)
            else:
                age = (day - datetime.fromisoformat(stamp).astimezone(SAO_PAULO).date()).days
                if age > limit:
                    yield epic, dict(estado="desatualizado", anexo=item, dias=age, limite_dias=limit)
