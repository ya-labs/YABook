"""Sugestões observadas e regras versionadas na base privada do Tasks."""
import hashlib
import json
import re
import statistics
import time

from repo_identity import identity

from .estimate import FAIXAS, compare, size_for
from .precommit_hook import find_terms

FACTORS = ("escopo-claro", "validacao-direta", "investigacao", "integracao", "qa", "dependencia-externa")
MIN_SAMPLE = 5
MIN_SIZE_SAMPLE = 10  # concluídas com horas para calibrar um Size inteiro
_SIZE_RULES = {}
_SCOPE = re.compile(r"(?:[a-z0-9_.-]+/[a-z0-9_.-]+|projeto:[0-9]+)")


def scope_for(task):
    refs = task.get("issue", [])
    return identity(refs[0].split("#")[0]) if refs else ("projeto:" + task["projeto"] if task.get("projeto") else "")


def key(scope, factors):
    if not isinstance(scope, str) or not isinstance(factors, (list, tuple)) or any(
            not isinstance(factor, str) for factor in factors):
        raise ValueError("Informe um escopo e uma lista de fatores válidos")
    scope = identity(scope)
    factors = sorted(set(factors))
    if not _SCOPE.fullmatch(scope) or not factors or set(factors) - set(FACTORS):
        raise ValueError("Informe o repositório dono/nome ou projeto:código e fatores válidos")
    return scope, factors


def _path(store, scope, factors):
    identifier = hashlib.sha256(json.dumps([scope, factors]).encode()).hexdigest()[:20]
    return store.root / "calibracao" / (identifier + ".json")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _write(path, rule, change):
    from .store import atomic_write, now
    event = dict(change, em=now())
    rule.setdefault("historico", []).append(event)
    atomic_write(path, json.dumps(rule, ensure_ascii=False, indent=2) + "\n")
    return rule


def _current(rule):
    return next((event for event in reversed(rule.get("historico", [])) if "size" in event), {})


def _delegated(rule):
    return next((event["delegada"] for event in reversed(rule.get("historico", [])) if "delegada" in event), False)


def rules(store):
    return [_read(path) for path in sorted((store.root / "calibracao").glob("*.json"))]


def _matching(rows, scope, factors):
    return [row for row in rows if row["comparavel"] and identity(row["estimativa"].get("escopo") or "") == scope
            and row["estimativa"]["fatores"] == factors]


def _score(rows, candidate):
    tested = [r for r in rows if r["estimativa"].get("sugerido") == candidate]
    errors = lambda r: (abs(r["size"] - r["size_pelas_horas"]), abs(candidate - r["size_pelas_horas"]))
    wins = sum(errors(r)[0] > errors(r)[1] for r in tested)
    losses = sum(errors(r)[0] < errors(r)[1] for r in tested)
    under = sum(candidate < r["size_pelas_horas"] for r in tested)
    previous_under = sum(r["size"] < r["size_pelas_horas"] for r in tested)
    return dict(testadas=len(tested), melhorou=wins, piorou=losses, subestimadas=under,
                subestimadas_original=previous_under)


def _has_gain(score):
    return (score["testadas"] >= MIN_SAMPLE and score["melhorou"] > score["piorou"]
            and score["subestimadas"] <= score["subestimadas_original"])


def suggest(store, scope, factors, *, activate=False, exclude=None, rows=None):
    scope, factors = key(scope, factors)
    source = compare(store)["amostra"] if rows is None else rows
    sample = _matching([row for row in source if row["id"] != exclude], scope, factors)
    path = _path(store, scope, factors)
    rule = _read(path) or dict(escopo=scope, fatores=factors)
    current = _current(rule)
    result = dict(escopo=scope, fatores=factors, amostra=len(sample), evidencias=[r["id"] for r in sample],
                  modo="observacao", em_uso=current.get("size"), sugerido=None)
    if len(sample) >= MIN_SAMPLE:
        median = statistics.median(r["horas"] for r in sample)
        candidate = size_for(median)
        shadow = [row for row in sample if row["estimativa"].get("modo") == "observacao"]
        result.update(sugerido=candidate, mediana=round(median, 2), avaliacao=_score(sample, candidate),
                      avaliacao_observacao=_score(shadow, candidate))
    candidate = result["sugerido"]
    if activate and _delegated(rule) and current.get("origem") != "feedback":
        if current.get("size") and not _has_gain(_score(sample, current["size"])):
            previous = current.get("anterior")
            rule = _write(path, rule, dict(size=previous, origem="retorno",
                                         motivo="A regra perdeu respaldo nos resultados comparáveis."))
        elif candidate and candidate != current.get("size") and _has_gain(result["avaliacao_observacao"]):
            rule = _write(path, rule, dict(size=candidate, origem="aprendizado", anterior=current.get("size"),
                                         avaliacao=result["avaliacao_observacao"], evidencias=result["evidencias"]))
        current = _current(rule)
    result["em_uso"] = current.get("size")
    result["motivo"] = current.get("motivo") or (
        "Resultados comparáveis melhoraram a previsão." if current.get("origem") == "aprendizado" else
        "Mediana de entregas comparáveis." if candidate else "Amostra insuficiente para sugerir outro Size.")
    if result["em_uso"]:
        result["modo"] = "regra"
    return result


def update_rule(store, action, scope, factors, *, size=None, reason=None):
    scope, factors = key(scope, factors)
    if reason and find_terms(reason, store.terms):
        raise ValueError("Use uma justificativa genérica sem termos confidenciais")
    path = _path(store, scope, factors)
    with store.lock():
        rule = _read(path) or dict(escopo=scope, fatores=factors)
        if action == "definir":
            if type(size) is not int or not 1 <= size <= 5 or not (reason or "").strip():
                raise ValueError("Informe Size 1–5 e uma justificativa para o feedback")
            return _write(path, rule, dict(size=size, origem="feedback", motivo=reason.strip()))
        if action == "delegar":
            return _write(path, rule, dict(delegada=True))
        if action == "desativar":
            return _write(path, rule, dict(size=None, origem="usuario", delegada=False, motivo="Regra desativada"))
        if action != "reverter":
            raise ValueError("Ação de regra inválida")
        versions = [event for event in rule.get("historico", []) if "size" in event]
        if len(versions) < 2:
            raise ValueError("Não há regra anterior para restaurar")
        previous = versions[-2]
        return _write(path, rule, dict(size=previous["size"], origem="feedback", delegada=False,
                                      motivo="Versão anterior restaurada"))


def proposal(store):
    """Rascunho de contrato montado com sugestões comprovadas em dois escopos."""
    rows = compare(store)["amostra"]
    scopes = {(identity(row["estimativa"]["escopo"]), tuple(row["estimativa"]["fatores"])) for row in rows
              if row["comparavel"] and row["estimativa"].get("escopo")}
    groups = {}
    for scope, factors in sorted(scopes):
        result = suggest(store, scope, factors, rows=rows)
        if result.get("avaliacao_observacao") and _has_gain(result["avaliacao_observacao"]):
            groups.setdefault((factors, result["sugerido"]), []).append(result)
    proposals = []
    for (factors, size), evidence in groups.items():
        if len(evidence) >= 2:
            proposals.append(dict(fatores=factors, size=size, evidencias=evidence,
                                  texto=f"Sugerir Size {size} quando os fatores forem: {', '.join(factors)}."))
    return proposals


def by_size(rows):
    """Calibração por Size, sem ação manual: com 10+ concluídas com horas e a maioria fora da faixa
    no mesmo sentido, a mediana das horas sugere outro Size para quem estima aquele Size."""
    result = {}
    for size in FAIXAS:
        group = [row for row in rows if row["size"] == size]
        below = sum(row["size_pelas_horas"] < size for row in group)
        above = sum(row["size_pelas_horas"] > size for row in group)
        if len(group) < MIN_SIZE_SAMPLE or max(below, above) * 2 <= len(group):
            continue
        median = statistics.median(row["horas"] for row in group)
        if size_for(median) != size:
            # Minutos inteiros: o frontmatter da tarefa grava número decimal como texto.
            result[str(size)] = dict(sugerido=size_for(median), mediana_min=round(median * 60), amostra=len(group),
                                     dentro=len(group) - below - above)
    return result


def size_rules(store, rows=None):
    """Regras por Size em vigor, recalculadas das horas e versionadas em calibracao/por-size/regras.json.

    Num lote de tarefas novas, o cálculo vale por um minuto no mesmo processo."""
    from .store import atomic_write, now
    cached = _SIZE_RULES.get(str(store.root))
    if rows is None and cached and time.monotonic() - cached[0] < 60:
        return cached[1]
    current = by_size(compare(store)["amostra"] if rows is None else rows)
    _SIZE_RULES[str(store.root)] = (time.monotonic(), current)
    path = store.root / "calibracao" / "por-size" / "regras.json"
    saved = _read(path)
    if saved.get("regras") != current:
        path.parent.mkdir(parents=True, exist_ok=True)
        history = saved.get("historico", []) + [dict(em=now(), regras=current)]
        atomic_write(path, json.dumps(dict(regras=current, historico=history), ensure_ascii=False, indent=2) + "\n")
    return current


def size_notice(task):
    hint = (task.get("estimativa") or {}).get("calibracao_size")
    if hint and task.get("size") != hint["sugerido"]:
        return ("Pelas horas reais, tarefas de Size %s levaram mediana de %s h em %s concluídas (faixa do Size %s); "
                "confira o Size antes de executar." % (task["size"], ("%.1f" % (hint["mediana_min"] / 60)).replace(".", ","),
                                                       hint["amostra"], hint["sugerido"]))


def start_fields(factors, reason):
    if not factors and reason is None:
        return {}
    if not factors or not (reason or "").strip():
        raise ValueError("Informe os fatores e o motivo do Size antes de iniciar")
    return dict(fatores_estimativa=factors, motivo_estimativa=reason.strip())


def coverage_review(store, task):
    from .estimate import comparable_hours
    if task.get("tipo") == "pergunta" or task.get("nivel") == "epico":
        return None
    if task.get("cobertura_estimativa") == "parcial":
        return None
    if comparable_hours(store, task["id"]) <= 0:
        return "Sem horas elegíveis registradas para confirmar a cobertura."
    if not task.get("cobertura_estimativa"):
        return "Há horas registradas, mas falta conferir se cobrem o trabalho."


def start_notice(task):
    notices = []
    # Sem issue nem projeto não há escopo para calibrar, e os fatores ficam só no campo do card (#984).
    if task.get("size") and not ((task.get("estimativa") or {}).get("fatores") or task.get("fatores_estimativa")):
        code = "@%s" % task["numero"] if task.get("numero") else task.get("id")
        notices.append('Faltam fatores na estimativa inicial (campo fatores_estimativa). Registre com '
                       'task edit %s --fator-size <fator> --motivo-size "<motivo>".' % code)
    if notice := size_notice(task):
        notices.append(notice)
    return " ".join(notices) or None


def record_estimate(store, task, previous, stamp):
    """Congela a estimativa antes da execução e conserva reestimativas separadas."""
    size = task.get("size")
    if task["tipo"] == "pergunta" or not size:
        return
    initial = previous.get("estimativa")
    factors = sorted(set(task.get("fatores_estimativa", [])))
    scope = scope_for(task)
    roles = {column["id"]: column["papel"] for column in store.columns()}
    before_work = roles.get(previous.get("coluna", task["coluna"])) in ("entrada", "pronto")
    if initial:
        task["estimativa"] = initial
    if not initial and (not previous.get("size") or (before_work and factors)):
        task["estimativa"] = dict(size=size, em=stamp, motivo=task.get("motivo_estimativa", ""))
    if (not previous or before_work) and factors and _SCOPE.fullmatch(scope) and not (initial or {}).get("fatores") and task.get("estimativa"):
        result = suggest(store, scope, factors, activate=True, exclude=task["id"])
        baseline = dict(task["estimativa"], escopo=scope, fatores=factors, em=stamp,
                        motivo=task.get("motivo_estimativa", ""), sugestao_motivo=result["motivo"])
        suggestion = result["em_uso"] or result["sugerido"]
        if suggestion is not None:
            baseline.update(sugerido=suggestion, evidencias=result["evidencias"], modo=result["modo"])
        task["estimativa"] = baseline
    if task.get("estimativa") and not initial and (not previous or before_work):
        hint = size_rules(store).get(str(size))
        if hint:
            task["estimativa"] = dict(task["estimativa"], calibracao_size=hint)
    if previous.get("size") not in (None, size):
        revisions = list(task.get("reestimativas", []))
        if revisions == previous.get("reestimativas", []):
            revisions.append(dict(size=size, em=stamp, motivo=task.get("motivo_estimativa") or "Size alterado"))
        task["reestimativas"] = revisions
