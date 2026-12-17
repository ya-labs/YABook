"""Política e metadados do anexo de contexto de épicos."""
from datetime import datetime

from .materials import SAO_PAULO
from .tree import chain, own_code

DEFAULT_DAYS = 7
GUIDANCE = ("Contexto de épico: com duas filhas ou decisão de negócio, mantenha o anexo local "
            "contexto-<N>.md conforme task.md. Revise em decisões, descobertas e ao concluir uma filha.")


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
    if epic.get("numero"):
        suffixes.add(str(epic["numero"]))
    names = {f"contexto-{suffix}.md".casefold() for suffix in suffixes}
    matches = [item for item in epic.get("anexos", []) if item["nome"].casefold() in names]
    return max(matches, key=lambda item: datetime.fromisoformat(item["alterado_em"]).timestamp()
               if item.get("alterado_em") else float("-inf"), default=None)


def standard_name(epic):
    """Nome padrão do anexo: contexto-<número do card>.md."""
    return "contexto-%s.md" % epic["numero"] if epic.get("numero") else None


def loose_attachment(epic):
    """Anexo que parece de contexto, mas com nome que o YABook não reconhece."""
    return next((item for item in epic.get("anexos", []) if item["nome"].casefold().startswith("contexto")), None)


def for_task(data, index):
    epic = next((item for item in chain(data, index) if item.get("nivel") == "epico"), None)
    if epic and (item := attachment(epic)):
        return dict(epico=epic["id"], numero=epic.get("numero"), anexo=item)


def audit(index, roles, day, limit):
    """Épicos elegíveis cujo contexto precisa de ação (ausente, fora do padrão, sem data ou desatualizado)."""
    return ((epic, status) for epic, status in states(index, roles, day, limit) if status["estado"] != "em_dia")


def counts(index, roles, day, limit):
    """Épicos elegíveis por estado do contexto, para o resumo diário de métricas."""
    result = dict(elegiveis=0, em_dia=0, ausente=0, fora_do_padrao=0, sem_data=0, desatualizado=0)
    for _, status in states(index, roles, day, limit):
        result["elegiveis"] += 1
        result[status["estado"]] += 1
    return result


def states(index, roles, day, limit):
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
            loose = loose_attachment(epic)
            yield epic, (dict(estado="fora_do_padrao", anexo=loose, nome_padrao=standard_name(epic))
                         if loose and standard_name(epic) else dict(estado="ausente"))
        elif identifier in with_active_child:
            stamp = item.get("alterado_em")
            if not stamp:
                yield epic, dict(estado="sem_data", anexo=item)
            else:
                age = (day - datetime.fromisoformat(stamp).astimezone(SAO_PAULO).date()).days
                if age > limit:
                    yield epic, dict(estado="desatualizado", anexo=item, dias=age, limite_dias=limit)
                else:
                    yield epic, dict(estado="em_dia", anexo=item)
        else:
            yield epic, dict(estado="em_dia", anexo=item)  # sem filha ativa, o contexto não envelhece


def review_notice(data, index, roles=None):
    """Aviso para revisar o anexo do épico quando uma filha é integrada ou concluída; vazio sem épico."""
    epic = next((item for item in chain(data, index)[1:] if item.get("nivel") == "epico"), None)
    if not epic:
        return ""
    label = lambda item: "@%s" % item["numero"] if item.get("numero") else item["id"]
    item = attachment(epic)
    if item:
        notice = ("YABook Tasks: %s concluída. Revise o contexto do épico %s (anexo %s) com decisões, regras, "
                  "ferramentas e armadilhas novas, conforme task/epicos.md; sem novidade durável, mantenha."
                  % (label(data), label(epic), item["nome"]))
        standard = standard_name(epic)
        if standard and item["nome"].casefold() != standard:
            notice += " Renomeie o anexo para %s com task editar-anexo." % standard
        return notice
    roles = roles or {}
    children = sum(1 for other in index.values() if other.get("pai") == epic["id"]
                   and other.get("tipo") != "pergunta" and roles.get(other.get("coluna")) != "arquivado")
    if children >= 2 or epic.get("contexto_epico_decisao"):
        loose = (loose_attachment(epic) or {}).get("nome")
        if loose and standard_name(epic):
            return ("YABook Tasks: %s concluída. O anexo %s do épico %s não segue o nome padrão; renomeie para %s "
                    "com task editar-anexo e revise-o conforme task/epicos.md."
                    % (label(data), loose, label(epic), standard_name(epic)))
        return ("YABook Tasks: %s concluída e o épico %s não tem anexo de contexto; crie conforme task/epicos.md."
                % (label(data), label(epic)))
    return ""
