"""Recuperação progressiva: assuntos -> conhecimento -> experiências -> evidências."""
from .core import digest
from .search import search
from .sources import all_entries
from .views import LEVELS, PERSONAL, bounded, clip, compact, covered, delivery_key, key, kind, on_this_machine, ordered


ENTITY_RECORDS = 2
TOPICS = 3
TOPIC_MEMBERS = 3
FOREIGN_MIN = 4  # nota mínima para registro de outro projeto entrar
SEARCH_BUDGET = 60000
QUERY_CHARS = 200
STRONG_FIELDS = ("title", "triggers", "aliases", "keywords")
WEAK_SHARE = 0.6  # fração da melhor nota abaixo da qual a correspondência direta sai
TOPIC_SHARE = 0.5  # membros de assunto que casou têm um pouco mais de margem
STRONG_SHARE = 0.75  # parcela dos termos da consulta exigida fora do projeto
DIRECT = 8  # correspondências diretas que disputam a ordem
SUBJECT_POOL = 16  # com nome técnico na consulta, candidatos ao assunto do restante da frase
SUBJECT_MIN = 4  # nota mínima do restante da frase para ocupar a vaga do assunto
SHORT_WORDS = 12  # mensagem curta pode depender do contexto recente
EXPLAINED_WORDS = 8  # palavras por registro no motivo gravado no log
CLUE_MIN = 4  # força abaixo da qual pistas de mensagem curta não valem sem o contexto


def delivered_levels(result, evidence=False):
    """Níveis entregues por item, para o hook não reinjetar o mesmo conteúdo na sessão."""
    levels = {}
    for item in result.get("topics", []) + result.get("index", []) + result.get("conditional", []):
        levels.setdefault(delivery_key(item), set()).add("index")
    for item in result.get("knowledge", []) + result.get("experiences", []) + result.get("profile", []) + result.get("preferences", []):
        levels.setdefault(delivery_key(item), set()).add("evidence" if evidence else "knowledge")
    return levels


def strong_match(entry, query):
    """Fora do projeto exige mais termos da consulta no registro que dentro dele."""
    import math, re
    from .search import STOPWORDS, fold, identifiers, text
    body = fold(text(entry))
    # Nome técnico exato vale por si: o mesmo fonte citado em outro projeto é a mesma coisa.
    if any(fold(name) in body for name in identifiers(query)):
        return True
    wanted = {fold(t) for t in re.findall(r"[\w-]+", query) if t.casefold() not in STOPWORDS}
    if len(wanted) < 2:
        return False
    found = sum(1 for t in wanted if re.search(r"\b" + re.escape(t) + r"\b", body))
    return found >= min(4, max(2, math.ceil(len(wanted) * STRONG_SHARE)))


def quality(entry, query, informative=False):
    """Força da correspondência com o problema descrito: nome técnico exato e frase de gatilho
    contida na pergunta pesam mais; depois termo em título, gatilho ou apelido; por último, conteúdo.
    informative: ignora letra solta e número curto, que casam com quase tudo."""
    import re
    from .search import STOPWORDS, fold, identifiers, trivial
    def words(value):
        return fold(" ".join(map(str, value)) if isinstance(value, list) else str(value or ""))
    strong = " ".join(words(entry.get(field)) for field in STRONG_FIELDS)
    body = words(entry.get("content")) + " " + words(entry.get("application"))
    question = fold(query)
    score = sum(5 for name in identifiers(query) if fold(name) in strong + " " + body)
    score += sum(3 for trigger in entry.get("triggers", []) if len(trigger) > 8 and fold(trigger) in question)
    for term in {fold(t) for t in re.findall(r"[\w-]+", query) if t.casefold() not in STOPWORDS}:
        if informative and trivial(term): continue
        pattern = r"\b" + re.escape(term) + r"\b"
        score += 2 if re.search(pattern, strong) else 1 if re.search(pattern, body) else 0
    return score


def matched_words(entry, query):
    """Palavras da consulta que estão nos campos que dão nota ao registro (título, gatilhos e conteúdo)."""
    import re
    from .search import STOPWORDS, fold, identifiers
    values = [entry.get(field) for field in (*STRONG_FIELDS, "content", "application")]
    body = fold(" ".join(" ".join(map(str, v)) if isinstance(v, list) else str(v or "") for v in values))
    names = [name for name in map(fold, identifiers(query)) if name in body]
    terms = [fold(t) for t in re.findall(r"[\w-]+", query) if t.casefold() not in STOPWORDS]
    return list(dict.fromkeys(names + [t for t in terms if re.search(r"\b" + re.escape(t) + r"\b", body)]))


def explained(direct, by_key, query, by_score, order, items, fresh, sent, muted):
    """Motivo de cada entrega ou recusa, para o log local (#925): nota, palavras que casaram e a etapa que decidiu."""
    scores = {}
    for score, _, identifier in direct:
        scores[identifier] = max(score, scores.get(identifier, 0))
    found, fresh = {key(e) for e in items}, {key(e) for e in fresh}
    rows = []
    for identifier in dict.fromkeys([*sorted(scores, key=lambda i: -scores[i]), *(key(e) for e in items)]):
        entry = by_key.get(identifier)
        if not entry or entry["collection"] != "records": continue
        if identifier in found:
            if identifier not in fresh: reason = "ja_entregue"
            elif identifier not in sent: reason = "orcamento"
            else:  # pela nota; pelo assunto que casou; ou vizinho de um registro escolhido
                reason = "entregue" if identifier in by_score else "assunto" if identifier in order else "relacao"
        else:
            reason = "perfil" if kind(entry) == "profile" else "piso" if muted else "corte"
        rows.append(dict(id=entry["id"], nota=round(scores.get(identifier, quality(entry, query)), 2),
                         palavras=matched_words(entry, query)[:EXPLAINED_WORDS], motivo=reason))
    return rows


def other_projects(vault, query, includes, limit, model=None):
    """Registros próprios fora dos escopos da sessão que casam fortemente com a consulta."""
    from .core import scoped
    found = search(vault, query, (), limit=12, budget=SEARCH_BUDGET, level="knowledge", model=model, expand=False)["results"]
    result = []
    for entry in found:
        if entry["collection"] != "records" or entry.get("source", "own") != "own" or scoped(entry["scope"], includes):
            continue
        if kind(entry) in PERSONAL or not on_this_machine(entry) or not strong_match(entry, query):
            continue
        result.append(entry)
        if len(result) == limit: break
    return result


def retrieve(vault, query, includes=(), budget=6000, experiences=False, evidence=False, model=None, delivered=None,
             excerpt=None, other=0, floor=0, authority=0.0, usage=None, explain=False):
    """excerpt limita content/application por item (pistas do hook); show/retrieve aprofundam.
    other: quantos registros de outros projetos podem entrar, marcados com a origem.
    floor: força mínima (melhor nota sem letra solta nem número curto); abaixo dela nada é entregue.
    O resultado traz essa força em `strength`, para o hook decidir se busca com o contexto recente.
    explain: acrescenta `explanation`, o motivo por registro, fora do orçamento; é para o log, não para o agente.
    authority/usage: peso do multiplicador de autoridade e dias de uso por id (#599); peso 0 é neutro."""
    if not 512 <= budget <= 100000: raise ValueError("Orçamento inválido")
    if evidence and not experiences: raise ValueError("Evidências exigem nível de experiência")
    entries = [e for e in all_entries(vault, includes) if on_this_machine(e)]
    by_key = {key(e): e for e in entries}
    # A busca devolve resultados completos (com evidências); com o orçamento das pistas
    # caberia só o primeiro candidato. O corte final por orçamento é feito abaixo.
    import re
    from .authority import factor
    from .search import STOPWORDS, fold, identifiers, remainder, text, trivial
    weighted = dict(authority=authority, usage=usage)
    topics = search(vault, query, includes, budget=SEARCH_BUDGET, level="index", model=model, expand=False, **weighted)
    names = [fold(n) for n in identifiers(query)]
    knowledge = search(vault, query, includes, budget=SEARCH_BUDGET, level="knowledge", model=model, expand=False,
                       limit=SUBJECT_POOL if names else DIRECT, **weighted)
    # Só o que casou com a consulta, na ordem da busca. Entidade não tem conteúdo:
    # vale pelos registros que a citam. Perfil já chega no início da sessão.
    order = []
    def add(identifier):
        entry = by_key.get(identifier)
        if entry and identifier not in order and kind(entry) != "profile":
            order.append(identifier)
    # Correspondências diretas em ordem de força; as bem abaixo da melhor não completam a lista.
    direct = []
    for rank, entry in enumerate(knowledge["results"][:DIRECT]):
        full = by_key.get(key(entry), entry)
        if entry["collection"] == "entities":
            citing = [e for e in entries if e["collection"] == "records" and entry["id"] in e.get("entities", [])
                      and e.get("source", "own") == entry.get("source", "own")]
            direct += [(quality(full, query), rank, key(record)) for record in ordered(citing)[:ENTITY_RECORDS]]
        else:
            direct.append((quality(full, query), rank, key(entry)))
    # Outros projetos disputam a mesma ordem pela nota, poucos, com piso próprio e origem marcada.
    foreign = []
    if other and includes:
        local = {identifier for _, _, identifier in direct}
        for entry in other_projects(vault, query, includes, other, model):
            score = quality(entry, query)
            if key(entry) not in local and score >= FOREIGN_MIN:
                by_key[key(entry)] = entry; foreign.append(key(entry))
                direct.append((score, len(direct), key(entry)))
    best = max((score for score, _, _ in direct), default=0)
    # Força: a melhor nota sem letra solta e número curto. "1 - pode. 2 - pode" casava pelos números.
    strength = max((quality(by_key.get(identifier, {}), query, informative=True) for _, _, identifier in direct), default=0)
    # Assunto que casou por apelido ou gatilho é correspondência forte, mesmo com nota baixa nos registros;
    # consulta só de letras soltas e números curtos não casa assunto nenhum.
    informative = any(not trivial(fold(t)) for t in re.findall(r"[\w-]+", query) if t.casefold() not in STOPWORDS)
    muted = bool(floor) and strength < floor and not (informative and any(e["collection"] == "groups" for e in topics["results"]))
    if authority:  # o piso usa a força, sem autoridade; a ordem e o corte relativo usam a nota com autoridade
        direct = [(score * factor(by_key.get(identifier, {}), authority, usage), rank, identifier)
                  for score, rank, identifier in direct]
        best = max((score for score, _, _ in direct), default=0)
    for score, _, identifier in sorted(direct, key=lambda item: (-item[0], item[1])):
        if not muted and score >= best * WEAK_SHARE: add(identifier)
    by_score = set(order)
    # O nome de um fonte soma muito na nota e o corte relativo escondia o assunto do resto da frase:
    # a melhor correspondência do restante, se relevante, fica logo após a primeira.
    if names and not muted:
        rest = remainder(query)
        subject = []
        for rank, entry in enumerate(knowledge["results"]):
            full = by_key.get(key(entry))
            if full and full["collection"] == "records" and kind(full) != "profile" \
                    and not any(name in fold(text(full)) for name in names):
                score = quality(full, rest, informative=True)
                if score >= SUBJECT_MIN: subject.append((score, rank, key(full)))
        if subject and not any(identifier in order for _, _, identifier in subject):
            order.insert(1, min(subject, key=lambda item: (-item[0], item[1]))[2])
    # Assunto que casou (apelido, gatilho) vale pelos seus registros, em número limitado.
    for found in (e for e in topics["results"] if e["collection"] == "groups" and not muted):
        group = by_key.get(key(found), found)  # resultado da busca vem sem a lista de membros
        namespace = group.get("source", "own") + ":"
        members = [by_key.get(namespace + m) for m in group.get("members", [])]
        # Mesmo corte das correspondências diretas; sem elas, o apelido do assunto basta.
        candidates = [m for m in members if m and m["collection"] == "records" and quality(m, query) >= best * TOPIC_SHARE]
        for member in candidates[:TOPIC_MEMBERS]:
            add(key(member))
    # No máximo um vizinho direto por item, logo após a origem para sobreviver ao
    # orçamento: a relação explícita mais próxima. Preferência condicional relacionada
    # vale como vizinho; perfil não (já chega no início da sessão).
    chosen = []
    for identifier in order:
        chosen.append(identifier)
        entry = by_key[identifier]
        namespace = entry.get("source", "own") + ":"
        for target in (namespace + r["target"] for r in entry.get("relations", []) if not r.get("suggested")):
            related = by_key.get(target)
            if related and related["collection"] == "records" and kind(related) != "profile" \
                    and target not in order and target not in chosen:
                chosen.append(target); break
    # Assuntos que casaram com a pergunta e o do melhor resultado, para orientar; os grupos
    # de cada registro encontrado viravam recheio.
    groups = [] if muted else [key(e) for e in topics["results"] if e["collection"] == "groups"]
    for identifier in order[:1]:
        entry = by_key[identifier]
        parents = [g for g in entries if g["collection"] == "groups" and entry["id"] in g.get("members", [])]
        if entry.get("parent"): parents += [by_key.get(entry.get("source", "own") + ":" + entry["parent"])]
        groups += [key(g) for g in parents if g]
    selected = chosen + list(dict.fromkeys(groups))[:TOPICS]
    if experiences:
        for entry in entries:
            if entry["collection"] == "episodes" and any(entry.get("source", "own") + ":" + r in selected for r in entry.get("learnings", [])):
                selected.append(key(entry))
    items = [by_key[i] for i in dict.fromkeys(selected) if i in by_key]
    def content(entry):
        fields = ("id", "revision", "source", "source_revision", "title", "scope", "kind", "state", "origin",
                  "content", "application", "conditions", "summary_stale", "authority", "activation", "triggers", "origin_updates")
        if entry["collection"] == "episodes":
            fields += ("objective", "context", "actions", "outcome", "validation", "learnings")
        value = {k: entry[k] for k in fields if k in entry}
        if excerpt:
            # Pista compacta: identidade, revisão e o que aplicar; metadados ficam para show/retrieve.
            value = {k: v for k, v in value.items() if k in ("id", "revision", "title", "state", "content",
                     "application", "conditions", "objective", "outcome", "learnings", "origin_updates")
                     or (k == "source" and v != "own")}
            if value.get("state") == "confirmed": value.pop("state")
            for field in ("content", "application", "conditions"):
                if isinstance(value.get(field), str) and len(value[field]) > excerpt:
                    value[field] = value[field][:excerpt].rsplit(" ", 1)[0] + "…"
        if key(entry) in foreign:
            value["project"] = " / ".join(entry["scope"][:2])  # pista de outro projeto
        if evidence and entry.get("evidence"): value["evidence"] = entry["evidence"]
        return value
    delivered = delivered or {}
    level = "evidence" if evidence else "knowledge"
    fresh = [e for e in items if not covered(delivered, e, "index" if e["collection"] == "groups" else level)]
    # A consulta volta resumida: o prompt inteiro (ex.: texto colado) estourava o orçamento.
    result = bounded(dict(revision=digest(vault.snapshot()), query=clip(query, QUERY_CHARS),
                          degraded=topics["degraded"] or knowledge["degraded"], strength=strength,
                          already_delivered=len(items) - len(fresh),
                          # Conhecimento ocupa o orçamento antes do índice de assuntos.
                          knowledge=[content(e) for e in fresh if e["collection"] in ("records", "entities")],
                          topics=compact((e for e in fresh if e["collection"] == "groups"), summary=200),
                          experiences=[content(e) for e in fresh if e["collection"] == "episodes" and experiences]), budget)
    if explain:
        sent = {e.get("source", "own") + ":" + e["id"] for e in result["knowledge"]}
        result["explanation"] = explained(direct, by_key, query, by_score, order, items, fresh, sent, muted)
    return result


def with_recent(prompt, result, recent, again):
    """Mensagem curta com pistas fracas refaz a busca somando o contexto recente: decide a força
    (`strength`), não a quantidade, porque três pistas sem relação também barravam a nova busca.
    again(consulta) repete o `retrieve` com as mesmas opções. Devolve (resultado, usou_contexto)."""
    if not recent or len(prompt.split()) > SHORT_WORDS or result.get("strength", 0) >= CLUE_MIN:
        return result, False
    retry = again(prompt + "\n" + recent)
    if retry["knowledge"] or (retry["already_delivered"] and not result["knowledge"]):
        return retry, True
    return result, False
