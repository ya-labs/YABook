"""Formato do lote de `learn` e `prepare`: exemplo da ajuda e conferência que aponta todos os erros de uma vez."""
import json

from .core import (COLLECTIONS, EVIDENCE_LEVELS, EVIDENCE_TYPES, MANAGED, RECORD_KINDS, STATES, evidence_problems,
                   filled, snapshot_problems, texts)
from .dados_pessoais import ADVICE, find, problems as personal_problems
from .padroes import ACTIONS, ID, REMINDERS

VERDICTS = ("add", "update", "relate", "archive", "delete")
SOURCES = ("development", "user_statement")
ASSESSMENT = ("verdict", "reason", "utility", "application", "evidence_status")
CHANGE_FIELDS = ("collection", "id", "value", "group", "delete", "remove_fields")
EXAMPLE = {
    "assessment": {"verdict": "add", "reason": "Causa confirmada e não óbvia",
                   "utility": "Evitar repetir a investigação", "application": "Ao ver envio parado",
                   "evidence_status": "Código lido e teste executado"},
    "learning": {"source": "development", "conflicts": []},
    "changes": [{"collection": "records", "id": "kn-envio-pendente", "value": {
        "title": "Envio fica pendente quando o token expira", "scope": ["Organização", "Projeto"],
        "kind": "knowledge", "state": "confirmed",
        "content": "O envio para sem aviso quando o token expira; renovar o token libera a fila.",
        "application": "Conferir a validade do token antes de investigar a fila.",
        "triggers": ["envio fica pendente"], "keywords": ["token", "fila"],
        "evidence": [{"type": "code", "ref": "src/envio.py:42", "level": "static"}]}}],
}


class LoteError(ValueError):
    """Lote recusado, com todos os problemas na mesma mensagem."""
    def __init__(self, problems):
        self.problems = list(dict.fromkeys(problems))
        super().__init__(self.problems[0] if len(self.problems) == 1 else "Corrija os %d pontos e repita: %s" % (
            len(self.problems), "; ".join("%d) %s" % item for item in enumerate(self.problems, 1))))


def help_text(learn):
    example = EXAMPLE if learn else {k: v for k, v in EXAMPLE.items() if k != "learning"}
    lines = ["Exemplo completo de --input:", "", json.dumps(example, ensure_ascii=False, indent=2), "", "Valores aceitos:",
             "  assessment.verdict: " + ", ".join(VERDICTS), "  collection: " + ", ".join(COLLECTIONS),
             "  kind (records): " + ", ".join(RECORD_KINDS), "  actions (records, opcional): " + ", ".join(ACTIONS),
             "  remind_on (records, opcional): " + ", ".join(REMINDERS), "  state: " + ", ".join(STATES),
             "  evidence.type: " + ", ".join(EVIDENCE_TYPES), "  evidence.level: " + ", ".join(EVIDENCE_LEVELS)]
    if learn:
        lines += ["  learning.source: " + ", ".join(SOURCES), "",
                  "Use em scope o escopo do projeto configurado; outro escopo vira proposta para revisão."]
    return "\n".join(lines + ["Para atualizar, repita o id com o value completo. Para excluir, use delete: true no lugar de value."])


def assessment_problems(assessment):
    if not isinstance(assessment, dict):
        return ["Avaliação (assessment) %s: informe um objeto com texto em %s" % (
            "ausente" if assessment is None else "em formato errado", ", ".join(ASSESSMENT))]
    problems = []
    missing = [field for field in ASSESSMENT if not filled(assessment.get(field))]
    if missing:
        problems.append("Avaliação (assessment) incompleta: informe texto em " + ", ".join(missing))
    if "verdict" not in missing and assessment["verdict"] not in VERDICTS:
        problems.append("Veredito não executável em assessment.verdict: use %s; para manter ou rejeitar, não envie o lote"
                        % ", ".join(VERDICTS))
    return problems


def learning_problems(learning, triggers):
    if not isinstance(learning, dict):
        return ['Informe learning como objeto, ex.: {"source": "development", "conflicts": []}']
    problems = []
    if learning.get("source") not in SOURCES:
        problems.append("Informe learning.source: development, ou user_statement quando a pessoa declarou")
    if not isinstance(learning.get("conflicts"), list):
        problems.append("Informe learning.conflicts: lista dos conflitos achados na comparação com a base, [] se não houver")
    distinct = learning.get("distinct", [])
    if not isinstance(distinct, list) or not all(isinstance(item, str) for item in distinct):
        problems.append("learning.distinct deve listar IDs de registros")
    if learning.get("trigger", "agent") not in triggers:
        problems.append("learning.trigger inválido: use " + ", ".join(triggers))
    return problems


def _metadata_problem(change, repeated):
    # Manutenção e ledger de incorporação compartilham o journal dos registros.
    value = change.get("value")
    if change.get("id") != "memory" or not isinstance(value, dict) or not value \
            or set(value) - {"maintenance", "source_sync"} or repeated:
        return "Metadados aceitam só maintenance/source_sync em metadata/memory"
    sync = value.get("source_sync", {"version": 1, "entries": {}})
    if not isinstance(sync, dict) or sync.get("version") != 1 or not isinstance(sync.get("entries"), dict):
        return "Ledger de incorporação inválido"
    return None


def _update_problems(change, value, old):
    """Valor completo: omitir campo existente exige declaração explícita."""
    removed = change.get("remove_fields", [])
    if not isinstance(removed, list) or not all(isinstance(field, str) for field in removed):
        yield "remove_fields precisa ser lista de campos"
        removed = []
    if set(removed) & (set(value) | set(MANAGED)):
        yield "Campo declarado para remoção continua no valor ou é controlado pelo runtime"
    if set(removed) - set(old):
        yield "Campo declarado para remoção não existe: " + ", ".join(sorted(set(removed) - set(old)))
    omitted = set(old) - set(value) - set(MANAGED) - set(removed)
    if omitted:
        yield "Atualização omite campos existentes sem remove_fields: " + ", ".join(sorted(omitted))


def _moment_problems(value, old):
    """Nome desconhecido em `actions` ou `remind_on`; o que já estava no registro veio de versão mais nova e fica."""
    for field, known in (("actions", ACTIONS), ("remind_on", REMINDERS)):
        if field in value and not (texts(value[field]) and set(value[field]) <= {*known, *(old.get(field) or [])}):
            yield "Valor inválido em %s: use uma lista com %s" % (field, ", ".join(known))


def _personal_id(identifier):
    return find(identifier.replace("-", " ").replace("_", " "))


def personal_data(before, changes, assessment, actor):
    """Dado de cliente que este lote acrescentaria à base ou ao histórico, uma frase por dado, sem repetir o dado."""
    changes = [(index, c) for index, c in enumerate(changes) if isinstance(c, dict)] if isinstance(changes, list) else []
    old = [before["metadata"]]  # juntar ou mover registros não acrescenta dado: vale o que qualquer registro do lote já tinha
    for _, change in changes:
        if change.get("collection") in COLLECTIONS and isinstance(change.get("id"), str):
            old.append(before[change["collection"]].get(change["id"]))
    problems = personal_problems(dict(assessment=assessment, actor=actor), old)
    for index, change in changes:
        if change.get("delete"):
            continue
        identifier, label = change.get("id"), "changes[%d]" % index
        if isinstance(identifier, str) and all(identifier not in before[name] for name in COLLECTIONS):
            problems += ["%s: %s em id não entra na memória. %s" % (label, kind, ADVICE) for kind, _ in sorted(_personal_id(identifier))]
        rest = {k: v for k, v in change.items() if k not in ("id", "collection", "value")}
        problems += ["%s: %s" % (label, text) for text in personal_problems([change.get("value"), rest], old)]
    return problems


def plan(before, changes, skip=(), learn=False, known=None):
    """(base resultante, valores anteriores, problemas) do lote; a base só vale sem problemas.

    Sem `collection`, `id` ou `value`, o resto da mudança ainda é conferido, para a correção caber numa
    tentativa. `skip` traz as posições que não mudam nada; `learn` soma as regras próprias dele;
    `known` traz os ids da outra base que o lote pode citar (#1114)."""
    proposed, previous, problems = json.loads(json.dumps(before)), {}, []
    if not isinstance(changes, list) or not changes:
        return proposed, previous, ["Proposta vazia: informe em changes a lista de mudanças, cada uma com collection, id e value"]
    labels = {}
    for index, change in enumerate(changes):
        if index in skip:
            continue
        label = "changes[%d]" % index
        if not isinstance(change, dict):
            problems.append(label + ": precisa ser objeto com collection, id e value")
            continue
        collection, identifier = change.get("collection"), change.get("id")
        if collection == "metadata" and not learn:
            problem = _metadata_problem(change, ("metadata", "memory") in labels)
            labels["metadata", "memory"] = label
            if problem:
                problems.append(label + ": " + problem)
            else:
                proposed["metadata"].update(change["value"])
            continue
        named = isinstance(identifier, str) and bool(ID.fullmatch(identifier))
        if named:
            label += "" if _personal_id(identifier) else " (%s)" % identifier
        found = []
        if collection not in COLLECTIONS:
            found.append("collection ausente ou inválida: use " + ", ".join(COLLECTIONS))
            collection = next((c for c in COLLECTIONS if named and identifier in before[c]), "records")
        if not named:
            found.append("id ausente ou inválido: use até 96 letras sem acento, números, - ou _, ex.: kn-envio-pendente")
            identifier = "sem-id-%d" % index
        key, old = (collection, identifier), before[collection].get(identifier)
        if key in labels:
            problems.append(label + ": Registro repetido na proposta")
            continue
        labels[key] = label
        previous[collection + "/" + identifier] = old
        if change.get("delete"):
            if old is None and named:
                found.append("Não é possível remover registro ausente")
            proposed[collection].pop(identifier, None)
        else:
            value = change.get("value")
            if not isinstance(value, dict):
                found.append("value ausente ou inválido: ponha dentro de value os campos do registro, como title e scope")
                value = {k: v for k, v in change.items() if k not in CHANGE_FIELDS}
            found += _update_problems(change, value, old or {})
            found += evidence_problems(value)
            if collection == "records":
                found += _moment_problems(value, old or {})
            if learn:
                found += _learn_problems(collection, change, value, before, changes)
            entry = dict(value, id=identifier, revision=(old or {}).get("revision", 0) + 1)
            entry.setdefault("origin", (old or {}).get("origin", {"vault_id": before["metadata"]["vault_id"], "id": identifier}))
            proposed[collection][identifier] = entry
        problems += [label + ": " + problem for problem in found]
    from .so_neste_pc import linked
    for collection, identifier, problem in snapshot_problems(proposed if known is None else linked(proposed, known, before)):
        where = labels.get((collection, identifier)) or identifier and collection + "/" + identifier
        problems.append("%s: %s" % (where, problem) if where else problem)
    return proposed, previous, problems


def _learn_problems(collection, change, value, before, changes):
    if "origin" in value and not isinstance(value["origin"], dict):
        yield "origin é controlado pelo runtime: retire do value"
    if collection != "records":
        return
    if value.get("kind", "knowledge") in ("knowledge", "procedure") and not value.get("triggers"):
        # Recuperação parte do sintoma que a pessoa descreve, não só do termo técnico da solução.
        yield ("Conhecimento/procedimento precisa de triggers com o sintoma como a pessoa o descreveria "
               '(ex.: "checklist não chega no supervisor")')
    target = change.get("group")
    if not target or any(isinstance(c, dict) and c.get("collection") == "groups" and c.get("id") == target for c in changes):
        return
    group = before["groups"].get(target) if isinstance(target, str) else None
    if not group:
        yield "Grupo indicado não existe em group: %s" % target
    elif texts(value.get("scope")) and value["scope"][:len(group["scope"])] != group["scope"]:
        yield "Registro fora do escopo do grupo indicado: " + target
