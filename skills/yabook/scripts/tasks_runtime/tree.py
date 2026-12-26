"""Leitura da hierarquia épico > história > tarefa: herança de código e trabalho pessoal."""


def index_of(tasks):
    return {t["data"]["id"]: t["data"] for t in tasks}


def index_for(store, *identifiers):
    """Índice só com estas tarefas e os ancestrais delas: o hook roda a cada mensagem e não pode ler o quadro inteiro."""
    index, seen = {}, set()  # `seen` guarda a referência pedida: `pai` editado à mão pode ser `@n`, diferente do id do card
    for current in identifiers:
        while current and current not in seen:
            seen.add(current)
            try:
                data = store.get(current)["data"]
            except (KeyError, ValueError):  # card excluído ou `pai` inválido: a cadeia termina aqui, como em `chain`
                break
            index[data["id"]] = data
            current = data.get("pai")
    return index


def chain(data, index):
    """A própria tarefa seguida dos ancestrais, do pai ao épico."""
    result, seen, current = [], set(), data
    while current and current.get("id") not in seen:
        result.append(current)
        seen.add(current.get("id"))
        current = index.get(current.get("pai")) if current.get("pai") else None
    return result


def inherited(data, index, key):
    return next((d[key] for d in chain(data, index) if d.get(key)), None)


def subject(data, index, known):
    """(assunto, card de onde ele vem): o do próprio card ou o do ancestral mais próximo (#892).

    Assunto que saiu do cadastro (`known`) não conta; sem nenhum, devolve (None, None)."""
    return next(((d["assunto"], d["id"]) for d in chain(data, index) if d.get("assunto") in known), (None, None))


def secondary_subjects(data, primary, known):
    """Outros assuntos em que o próprio card mexe, sem herança; o principal e os que saíram do cadastro não contam."""
    return [item for item in data.get("assuntos_secundarios", []) if item in known and item != primary]


def ticket(data, index):
    """Chamado: demanda na própria tarefa ou acima dela. As colunas dele ficam com o agente (#918)."""
    return bool(inherited(data, index, "demanda"))


DEFECT_PRIORITY = 2  # alta; P1 fica para o que a pessoa marcar


def priority(data, index):
    """(prioridade, motivo) por regra (#917): a do próprio card; defeito nasce alta; os demais herdam do ancestral.

    Calculada na leitura, sem regravar cards. Chamado só usa a do próprio card; sem encaixe, (None, None)."""
    if data.get("prioridade"):
        return data["prioridade"], "definida no card"
    if ticket(data, index):
        return None, None
    source = next((d for d in chain(data, index)[1:] if d.get("prioridade")), None)
    if data.get("tipo_trabalho") == "correcao" and (not source or source["prioridade"] >= DEFECT_PRIORITY):
        return DEFECT_PRIORITY, "defeito"
    if source:
        return source["prioridade"], "herdada de %s" % ("@%s" % source["numero"] if source.get("numero") else source["titulo"])
    return None, None


def personal(data, index):
    """`pessoal` marcado prevalece; sem marca, é pessoal o que não tem demanda nem projeto na cadeia."""
    if isinstance(data.get("pessoal"), bool):
        return data["pessoal"]
    return not any(d.get("demanda") or d.get("projeto") for d in chain(data, index))


def own_code(data):
    """(tipo, código) do próprio nó: o do tipo dele; nos demais tipos, demanda e depois projeto."""
    if data.get("tipo") == "projeto" and data.get("projeto"):
        return "projeto", data["projeto"]
    if data.get("tipo") == "demanda" and data.get("demanda"):
        return "demanda", data["demanda"]
    if data.get("demanda"):
        return "demanda", data["demanda"]
    if data.get("projeto"):
        return "projeto", data["projeto"]
    return None


def mixed_code_warning(data):
    """Aviso (sem recusar) quando o tipo traz o código do outro tipo junto."""
    tipo, other = data.get("tipo"), {"projeto": "demanda", "demanda": "projeto"}.get(data.get("tipo"))
    if other and data.get(tipo) and data.get(other):
        return "%s: tipo %s com %s %s; o código exibido e da ficha será o %s %s" % (
            data.get("id") or data.get("titulo"), tipo, other, data[other], tipo, data[tipo])
    return None


def nearest_code(data, index):
    """(tipo, código) do nó mais próximo da cadeia que tem código: a própria tarefa, depois os ancestrais."""
    return next((c for c in (own_code(d) for d in chain(data, index)) if c), None)


def code(data, index):
    """Código exibido: o do próprio tipo, senão o do ancestral mais próximo; sem eles, a issue própria
    (projeto pessoal não usa a numeração da empresa)."""
    found = nearest_code(data, index)
    if found:
        return found[1]
    issues = data.get("issue")
    return issues[0] if issues else None
