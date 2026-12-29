"""Aprendizado por checkpoint; a curadoria semântica continua sendo do agente."""
import re
from pathlib import Path

from .core import COLLECTIONS, INTERRUPTED, MANAGED, digest, project_scope, read_json, write_json
from .gitstore import apply_and_publish, clean, pending_automatic, waiting_push
from . import so_neste_pc
from .lote import LoteError, assessment_problems, learning_problems, personal_data, plan


TRIGGERS = ("agent", "issue", "dev", "pr", "hook", "user", "retrieval", "error", "gravacao")
SEARCH_TERMS = ("triggers", "aliases", "keywords")
SUBJECT_FIELDS = ("title",) + SEARCH_TERMS
# Parcela de termos em comum (Jaccard) a partir da qual o registro novo repete um existente. Numa base
# real com cerca de 490 registros vigentes, as três cópias de um mesmo defeito ficaram entre 0,33 e
# 0,45, e 0,3 apontou 7 dos 120 mil pares; 0,25 apontava 16, a maioria de assuntos vizinhos. O mínimo
# de termos evita que registros curtos pareçam iguais por uma palavra comum.
SIMILAR_SHARE = 0.3
SIMILAR_TERMS = 4
SIMILAR_LIMIT = 3


def policy(config_path, root):
    root = so_neste_pc.shared_root(root)
    path = Path(config_path).expanduser()
    cfg = read_json(path) if path.exists() else {}
    if not cfg.get("memory_root"):
        raise ValueError("Nenhuma base configurada em %s. Rode `bootstrap --configurar` com este --root e repita" % path)
    if Path(cfg["memory_root"]).expanduser().resolve() != root.resolve():
        raise ValueError("Aprendizado exige a base configurada nesta máquina: use --root %s" % cfg["memory_root"])
    mode = cfg.get("learning", {}).get("mode", "manual")
    if mode not in ("automatic", "manual"):
        raise ValueError("Política de aprendizado inválida")
    return cfg, mode


def set_policy(config_path, root, mode):
    if mode not in ("automatic", "manual"):
        raise ValueError("Política de aprendizado inválida")
    cfg, _ = policy(config_path, root)
    cfg.setdefault("learning", {})["mode"] = mode
    write_json(Path(config_path).expanduser(), cfg)
    return dict(status="configured", mode=mode)


ACTORS = {"claude-code": "claude", "claude_code": "claude", "openai-codex": "codex"}
# Mudança só nesses campos não altera o sentido do registro: o resumo do grupo continua válido.
# `errors` guarda o trecho do erro que o registro resolve (#848): também não muda o sentido.
ENRICHMENT = SEARCH_TERMS + ("errors",)
NON_SEMANTIC = ENRICHMENT + ("evidence", "last_verified", "provenance")


def group_updates(snapshot, changes):
    """Encaixa registro no grupo indicado (`group` na mudança) e reconhece no resumo a nova revisão
    de mudanças que não alteram o sentido, para a base não acumular registro solto nem resumo vencido."""
    import copy
    touched = {c["id"] for c in changes if c["collection"] == "groups"}
    groups = {}
    def editable(identifier):
        group = snapshot["groups"][identifier]
        return groups.setdefault(identifier, {k: v for k, v in copy.deepcopy(group).items() if k not in ("id", "revision", "origin")})
    for change in changes:
        if change["collection"] != "records" or change.get("delete"):
            continue
        identifier, value = change["id"], change.get("value", {})
        previous = snapshot["records"].get(identifier)
        revision = (previous or {}).get("revision", 0) + 1
        target = change.get("group")
        if target and target not in touched:
            group = snapshot["groups"].get(target)
            if not group:
                raise ValueError("Grupo indicado não existe: " + target)
            if value.get("scope", [])[:len(group["scope"])] != group["scope"]:
                raise ValueError("Registro fora do escopo do grupo indicado: " + target)
            entry = editable(target)
            if identifier not in entry.get("members", []):
                entry["members"] = entry.get("members", []) + [identifier]
            if entry.get("summary"):
                entry.setdefault("summary_sources", {})[identifier] = revision
        if previous and {k for k in set(previous) | set(value) if k not in ("id", "revision", "origin")
                         and previous.get(k) != value.get(k)} <= set(NON_SEMANTIC):
            for gid, group in snapshot["groups"].items():
                if gid not in touched and group.get("summary_sources", {}).get(identifier) == previous.get("revision"):
                    editable(gid)["summary_sources"][identifier] = revision
    return [dict(collection="groups", id=gid, value=value) for gid, value in groups.items()]


def subject_terms(entry):
    from .search import STOPWORDS, fold
    words = " ".join(" ".join(map(str, value)) if isinstance(value, list) else str(value or "")
                     for value in (entry.get(field) for field in SUBJECT_FIELDS))
    return {term for term in re.findall(r"\w[\w.-]*\w|\w", fold(words)) if term not in STOPWORDS}


def similar_records(snapshot, changes, distinct):
    """Registros novos cujo título, gatilhos e palavras-chave repetem os de um registro vigente.

    Texto idêntico só pega a cópia literal; o mesmo defeito gravado por outra sessão vem com outras
    palavras. O lote vale como estado final: registro arquivado ou superado nele não conta."""
    final = dict(snapshot["records"])
    for change in changes:
        if change["collection"] == "records":
            if change.get("delete"):
                final.pop(change["id"], None)
            else:
                final[change["id"]] = change.get("value", {})
    existing = [(identifier, subject_terms(value)) for identifier, value in final.items()
                if identifier in snapshot["records"] and identifier not in distinct
                and value.get("state") not in ("archived", "superseded")]
    found = []
    for change in changes:
        if change["collection"] != "records" or change.get("delete") or change["id"] in snapshot["records"]:
            continue
        terms = subject_terms(change.get("value", {}))
        scored = sorted(((len(terms & other) / len(terms | other), identifier)
                         for identifier, other in existing if len(terms & other) >= SIMILAR_TERMS), reverse=True)
        matches = [dict(id=identifier, title=final[identifier].get("title", ""), scope=final[identifier].get("scope"),
                        similarity=round(share, 2))
                   for share, identifier in scored[:SIMILAR_LIMIT] if share >= SIMILAR_SHARE]
        if matches:
            found.append(dict(id=change["id"], title=change.get("value", {}).get("title", ""), matches=matches))
    return found


def project_names(cfg, snapshot):
    """Nome de cada projeto cadastrado na configuração ou na base e o escopo dele.

    Nome que também é palavra comum ("fontes", "Estudos") fica de fora: só vale o composto, com dígito ou
    com maiúscula interna, que não aparece numa frase por acaso."""
    names = {}
    for path, scope in (cfg.get("projects") or {}).items():
        for name in (re.split(r"[\\/]", str(path).rstrip("\\/"))[-1], scope[-1] if scope else ""):
            names.setdefault(name, scope)
    for group in snapshot["groups"].values():
        if group.get("kind") == "project" and group.get("state") not in ("archived", "superseded"):
            for name in [group.get("title", "")] + (group.get("aliases") or []):
                names.setdefault(name, group["scope"])
    return {name: list(scope) for name, scope in names.items()
            if scope and list(scope)[:1] != ["Pessoa"] and re.search(r"[\W\d_]|(?<=\w)[A-Z]", name)}


def cited_project(entry, names):
    """(nome, escopo) do primeiro projeto citado na preferência pessoal; título antes do conteúdo."""
    from .search import fold
    if entry.get("kind") != "preference" or entry.get("scope") != ["Pessoa"]:
        return None
    for field in ("title", "content", "application"):
        text = fold(entry.get(field) or "")
        found = [(match.start(), -len(name), name) for name in names
                 if (match := re.search(r"(?<![\w$-])%s(?![\w-])" % re.escape(fold(name)), text))]  # `$nome` é comando
        if found:
            name = min(found)[2]
            return name, names[name]
    return None


def scope_notices(cfg, snapshot, changes):
    """Aviso, sem impedir a gravação, de preferência pessoal que talvez seja regra de um projeto."""
    names = project_names(cfg, snapshot)
    notices = []
    for change in changes:
        value = change.get("value", {})
        if change["collection"] != "records" or change.get("delete") or value.get("state") in ("archived", "superseded"):
            continue
        if cited := cited_project(value, names):
            notices.append(dict(id=change["id"], projeto=cited[0], escopo_sugerido=cited[1],
                                next="Se a regra só vale nesse projeto, repita o learn com o mesmo id e o escopo sugerido, "
                                     "com --workspace na pasta dele. Se vale em qualquer projeto, mantenha."))
    return notices


def unchanged(snapshot, change):
    """A mudança traz o mesmo conteúdo do registro vigente."""
    if not isinstance(change, dict) or change.get("delete") or change.get("collection") not in COLLECTIONS \
            or not isinstance(change.get("id"), str) or not isinstance(change.get("value", {}), dict):
        return False
    previous = snapshot[change["collection"]].get(change["id"])
    def content(entry):
        return {k: v for k, v in entry.items() if k not in MANAGED}
    return previous is not None and content(previous) == content(change.get("value", {}))


def learn(vault, payload, actor, config_path, workspace, queue=True, publish=True):
    """Uma gravação por vez: a conferência da base não pode ver a gravação de outro processo pela metade."""
    base, (cfg, _) = vault, policy(config_path, vault.root)
    with base.writing():
        vault, routed = so_neste_pc.route(base, cfg, workspace, payload)
        if vault is base:
            return _learn(vault, payload, actor, config_path, workspace, queue, publish)
        with vault.writing():
            result = _learn(vault, routed, actor, config_path, workspace, queue, publish, base, payload)
            cut = sorted({old["group"] for old, new in zip(payload["changes"], routed["changes"]) if isinstance(old, dict) and "group" in old and "group" not in new})
            if cut:
                result = dict(result, aviso_assunto="O registro não entrou em %s: esse assunto é enviado e não pode citar um projeto só neste PC" % ", ".join(cut))
            return dict(result, so_neste_pc=True, base=str(vault.root))


def _learn(vault, payload, actor, config_path, workspace, queue, publish, base=None, original=None):
    """publish=False (hook): grava e deixa commit e envio pendentes para o processo de publicação.
    publish="background" (comando): grava e faz o commit; só o envio vai para esse processo.
    base: a base principal, quando o lote ficou na que mora só neste PC; `original` é o lote como o agente escreveu."""
    background = publish == "background"
    actor = ACTORS.get(actor.strip().casefold(), actor.strip())  # um nome por agente no histórico
    original = original or payload
    cfg, mode = policy(config_path, vault.root)
    if not isinstance(payload, dict):
        raise LoteError(["O lote precisa ser um objeto JSON com assessment, learning e changes"])
    snapshot, shared = vault.snapshot(), base.snapshot() if base else None
    learning = payload.get("learning")
    problems = learning_problems(learning, TRIGGERS)
    requested = payload.get("changes")
    # Mudança que repete o registro vigente não grava nada e por isso não é conferida.
    repeated = {index for index, change in enumerate(requested) if unchanged(snapshot, change)} if isinstance(requested, list) else set()
    if not isinstance(requested, list) or len(repeated) < len(requested):
        problems += assessment_problems(payload.get("assessment"))
        problems += plan(snapshot, requested, repeated, learn=True, known=so_neste_pc.shared_ids(vault))[2]
        problems += personal_data(snapshot, requested, [payload.get("assessment"), learning], actor)
    if problems:
        raise LoteError(problems)
    source, conflicts = learning["source"], learning["conflicts"]
    # IDs que o agente comparou e confirmou como outro assunto; ficam no histórico do lote.
    distinct = learning.get("distinct", [])
    # Origem da decisão de gravar: permite medir o efeito do pedido do hook.
    learning = dict(learning, trigger=learning.get("trigger", "agent"))
    from .errors import repository_root
    workspace = repository_root(workspace).as_posix()  # a mesma raiz e grafia do Git, sem abrir processo
    scope = project_scope(cfg, workspace)
    changes = []
    reasons = []
    rewritten = []  # mudou o sentido, não só termos de busca
    for index, change in enumerate(requested):
        collection, identifier = change["collection"], change["id"]
        vault.path(collection, identifier)
        previous = snapshot[collection].get(identifier) or (shared[collection].get(identifier) if base else None)
        value = change.get("value", {})
        ignored = {"id", "revision", "origin"}
        if index in repeated:
            continue
        changes.append(change)
        # Só termos de busca mudaram: enriquecimento não altera fato, estado nem preferência.
        enrichment = previous is not None and not change.get("delete") and {
            k for k in set(previous) | set(value) if k not in ignored and previous.get(k) != value.get(k)} <= set(ENRICHMENT)
        if change.get("delete"):
            reasons.append("Exclusão definitiva exige revisão")
            continue
        personal = collection == "records" and value.get("kind") in ("profile", "preference")
        # Só o trecho do erro (#848): a solução vale onde o erro aparecer, inclusive fora do projeto atual.
        error_only = enrichment and {k for k in set(previous) | set(value)
                                     if k not in ignored and previous.get(k) != value.get(k)} == {"errors"}
        if enrichment:
            if not personal and not error_only and (not scope or value.get("scope", [])[:len(scope)] != scope):
                reasons.append("Conhecimento fora do projeto configurado exige revisão")
            continue
        rewritten.append(change)
        origin = value.get("origin", previous.get("origin", {}) if previous else {})
        if previous and origin != previous.get("origin", {}):
            reasons.append("Alterar a identidade de origem exige revisão")
        incorporated = previous is not None and origin == previous.get("origin") and any(
            item.get("target") == identifier and item.get("collection") == collection
            and item.get("origin") == origin and item.get("remote_hash")
            for item in snapshot["metadata"].get("source_sync", {}).get("entries", {}).values())
        if origin.get("vault_id", snapshot["metadata"]["vault_id"]) != snapshot["metadata"]["vault_id"] and not incorporated:
            reasons.append("Incorporação de fonte externa exige revisão")
        if collection == "records":
            normalized = " ".join(value.get("content", "").casefold().split())
            others = list(snapshot["records"].items()) + [
                (c["id"], c.get("value", {})) for c in payload["changes"]
                if c["collection"] == "records" and not c.get("delete")]
            if any(other_id != identifier and other.get("scope") == value.get("scope")
                   and other.get("kind", "knowledge") == value.get("kind", "knowledge")
                   and " ".join(other.get("content", "").casefold().split()) == normalized
                   for other_id, other in others):
                reasons.append("Possível duplicação exige agrupamento/revisão")
        if personal:
            # Preferência da pessoa pode valer só no projeto do workspace; perfil é sempre da pessoa (#872).
            def allowed(place):
                return place == ["Pessoa"] or bool(scope) and value["kind"] == "preference" and place[:len(scope)] == scope
            if source != "user_statement":
                reasons.append("Perfil/preferência exige declaração da pessoa")
            if not allowed(value.get("scope", [])) or previous and not allowed(previous["scope"]):
                reasons.append("Perfil fora do escopo Pessoa exige revisão" if value["kind"] == "profile"
                               else "Preferência fora do escopo Pessoa e do projeto configurado exige revisão")
            if value.get("kind") == "preference" and value.get("authority") != "explicit":
                reasons.append("Preferência inferida exige revisão")
        elif not scope or value.get("scope", [])[:len(scope)] != scope:
            reasons.append("Conhecimento fora do projeto configurado exige revisão")
        if collection in ("records", "episodes"):
            if value.get("state") != "confirmed":
                # Arquivar/superar exige registro existente e evidência do novo veredito.
                if not (previous and value.get("state") in ("archived", "superseded") and value.get("evidence")):
                    reasons.append("Hipótese ou mudança de estado sem evidência exige revisão")
            if not value.get("evidence"):
                reasons.append("Aprendizado automático exige evidência")
            if value.get("activation") == "always" and source != "user_statement":
                reasons.append("Comportamento permanente exige declaração da pessoa")
    if not changes:
        return dict(status="unchanged")
    similar = similar_records(snapshot, changes, set(distinct))
    if similar:
        return dict(status="similar_found", changed=False, similar=similar,
                    next="Se o registro existente já dizia isso, a falha é de entrega: use learn-triggers com a frase da "
                         "pessoa ou corrija o escopo dele, sem gravar outro. Mesmo assunto com conteúdo novo: repita o "
                         "learn com o id existente e o conteúdo consolidado, somando gatilhos e evidências. Outro "
                         "assunto: repita com learning.distinct listando os ids apontados.")
    notices = scope_notices(cfg, snapshot, rewritten)
    extra = dict(aviso_escopo=notices) if notices else {}
    changes += group_updates(snapshot, changes)
    if not any(c["collection"] in ("records", "episodes") for c in changes):
        reasons.append("Agrupamento isolado exige revisão")
    if conflicts:
        reasons.append("Conflitos não resolvidos exigem revisão")
    if mode != "automatic":
        reasons.append("Política de aprendizado manual")
    # Uma transação interrompida ou uma publicação manual sem commit não permite novas escritas.
    stuck = ""
    # Publicação já commitada e presa (ex.: outra máquina publicou antes) é resolvida aqui.
    sending = waiting_push(vault)  # commit feito, só o envio falta: este lote segue junto
    if publish and not sending and (vault.local / "publication.json").exists() and not pending_automatic(vault):
        from .gitstore import publish as commit
        try:
            commit(vault, push=False)
        except (OSError, ValueError) as error:
            stuck = str(error)  # sandbox ou commit feito por fora: segue para a regra abaixo
    # Lote automático sem commit (sandbox) não impede o próximo; manual pendente, sim.
    accumulated = pending_automatic(vault)
    if (vault.local / "transaction.json").exists():
        raise ValueError(INTERRUPTED)
    if (vault.local / "publication.json").exists() and not accumulated and not waiting_push(vault):
        raise ValueError(stuck or "Publicação pendente, sem commit: rode `publish` e repita o learn")
    clean(vault, accumulated["paths"] if accumulated else ())
    assessment = dict(payload["assessment"], learning=dict(learning, mode=mode,
                      execution="manual_review" if reasons else "automatic", review_reasons=sorted(set(reasons))))
    try:
        proposal = vault.prepare(changes, assessment, actor, expected_base_hash=digest(snapshot))
    except OSError as error:
        from .sandbox import hint, is_read_only
        if not is_read_only(error): raise
        if queue:
            # Base somente leitura no sandbox: valida tudo agora (o agente ainda pode corrigir)
            # e o hook aplica fora dele, revalidando o lote.
            vault.prepare(changes, assessment, actor, expected_base_hash=digest(snapshot), dry_run=True)
            from .queue import enqueue
            try:
                path = enqueue((base or vault).root, original, actor, config_path, workspace)
                return dict(status="queued", changed=False, queue=str(path),
                            apply="O hook YABook aplica fora do sandbox ao concluir esta ferramenta; o resultado final "
                                  "(aplicado ou revisão) aparece no próximo início de sessão. Informe "
                                  "'Memória enviada para atualização', não 'Memória atualizada'.", **extra)
            except OSError:
                pass
        return dict(status="sandbox_read_only", changed=False, hint=hint(vault.root))
    if reasons:
        if not scope and any(reason.startswith("Conhecimento fora do projeto") for reason in reasons):
            place = next((c["value"]["scope"] for c in changes if c.get("value", {}).get("kind") not in ("profile", "preference")
                          and c.get("value", {}).get("scope")), ["Org", "Projeto"])
            extra["proximo"] = ("A pasta %s não está cadastrada como projeto. Rode `bootstrap --projeto \"%s\" --pasta \"%s\"`, "
                                "`discard %s` e repita o learn." % (workspace, "/".join(place[:2]), workspace, proposal["id"]))
        return dict(status="pending_review", proposal=proposal["id"], reasons=sorted(set(reasons)),
                    stale_summaries=proposal["stale_summaries"], **extra)
    current, _ = policy(config_path, vault.root)
    if current != cfg:
        return dict(status="pending_review", proposal=proposal["id"], reasons=["Política/configuração mudou durante a curadoria"])
    try:
        result = apply_and_publish(vault, proposal["id"], proposal["approval_hash"], automatic=True, publish_now=publish,
                                   background=config_path if background else None)
    except ValueError as error:
        if str(error).startswith(("Base mudou", "Publicação pendente")):  # nada foi gravado: a proposta ficaria sem dono em revisão
            vault.discard(proposal["id"])
        raise
    # Resumos invalidados pedem atualização do grupo em novo lote, sem bloquear este.
    return dict(status="memory_updated", proposal=result["proposal"], paths=result["paths"],
                publication=result["publication"], stale_summaries=result["stale_summaries"], **extra)


def learn_triggers(vault, identifier, phrases, actor, config_path, workspace, publish=True):
    """Acrescenta a frase da pessoa como gatilho de um registro achado fora das pistas."""
    phrases = [" ".join(p.split()) for p in phrases if isinstance(p, str) and p.strip()]
    if not 1 <= len(phrases) <= 3 or any(len(p) > 160 for p in phrases):
        raise ValueError("Informe de 1 a 3 frases de até 160 caracteres")
    current = so_neste_pc.records(vault).get(identifier)
    if current is None:
        raise ValueError("Registro inexistente: " + identifier)
    value = {k: v for k, v in current.items() if k not in ("id", "revision", "origin")}
    value["triggers"] = list(dict.fromkeys(value.get("triggers", []) + phrases))
    payload = {"learning": {"source": "development", "conflicts": [], "trigger": "retrieval"},
               "assessment": {"verdict": "update", "reason": "Pergunta da pessoa não recuperou este registro pelas pistas.",
                              "utility": "Recuperar o registro na próxima pergunta com a mesma formulação.",
                              "application": "Pistas de memória por sintoma.",
                              "evidence_status": "Somente gatilho de busca acrescentado; fato e evidências inalterados."},
               "changes": [{"collection": "records", "id": identifier, "value": value}]}
    result = learn(vault, payload, actor, config_path, workspace, publish=publish)
    try:  # a frase que a pista não pegou vira candidato a caso do avaliador, para a pessoa aprovar
        from .cases import add_candidate
        candidates = not result.get("so_neste_pc") and [key for phrase in phrases if (key := add_candidate(vault.root, phrase, identifier, "learn-triggers"))]
        if candidates:
            result = dict(result, candidatos_avaliador=candidates)
    except OSError:
        pass
    return result


def learn_errors(vault, identifier, texts, actor, config_path, workspace, normalized=False, publish=True):
    """Acrescenta ao registro o trecho do erro que ele resolve (#848); a pista só sai com trecho igual."""
    from .errors import MAX_PER_RECORD, MIN_CHARS, normalize_line, take_failure, with_error
    texts = [text if normalized else normalize_line(text) for text in texts or () if isinstance(text, str)]
    if not texts:  # sem trecho digitado: a falha recente do projeto, sem risco de errar a linha (#869)
        recent_failure = take_failure(Path(config_path).expanduser().parent, workspace)
        if not recent_failure:
            raise ValueError("Sem falha recente neste projeto: rode logo após o erro ou informe --error com a linha exata")
        texts = [recent_failure]
    if not 1 <= len(texts) <= MAX_PER_RECORD or any(len(text) < MIN_CHARS for text in texts):
        raise ValueError("Informe de 1 a %d trechos de erro com pelo menos %d caracteres úteis"
                         % (MAX_PER_RECORD, MIN_CHARS))
    current = so_neste_pc.records(vault).get(identifier)
    if current is None:
        raise ValueError("Registro inexistente: " + identifier)
    value = {k: v for k, v in current.items() if k not in ("id", "revision", "origin")}
    for text in texts:
        value = with_error(value, text) or value
    if value.get("errors") == current.get("errors"):
        return dict(status="unchanged")
    payload = {"learning": {"source": "development", "conflicts": [], "trigger": "error"},
               "assessment": {"verdict": "update", "reason": "Registro resolve um erro de ferramenta.",
                              "utility": "Entregar a solução quando o mesmo erro se repetir.",
                              "application": "Pista na falha da ferramenta.",
                              "evidence_status": "Somente trecho do erro acrescentado; fato e evidências inalterados."},
               "changes": [{"collection": "records", "id": identifier, "value": value}]}
    return learn(vault, payload, actor, config_path, workspace, publish=publish)


def attach_recent_failure(vault, payload, result, actor, config_path, workspace, publish=True):
    """Depois de um learn aplicado, anexa a falha recente do projeto aos registros do lote que tratam dela."""
    if result.get("status") != "memory_updated":
        return result
    targets = [change["id"] for change in payload.get("changes", []) if change.get("collection") == "records"
               and not change.get("delete") and change.get("value", {}).get("kind", "knowledge") in ("knowledge", "procedure")
               and change.get("value", {}).get("state", "confirmed") == "confirmed"]
    if not targets:
        return result
    from .errors import about_error, take_failure
    related, refused = [], []
    def about(text):
        records = so_neste_pc.records(vault)
        related.extend(i for i in targets if i in records and about_error(records[i], text, [
            other for identifier, other in records.items() if identifier not in targets]))
        refused.extend([] if related else [text])
        return bool(related)
    # Sem registro que trate do erro, a falha continua disponível para o próximo learn ou learn-errors.
    text = take_failure(Path(config_path).expanduser().parent, workspace, wanted=about)
    if refused:
        return dict(result, erro_nao_anexado="%s. Se um registro resolve esse erro, rode `learn-errors --id <id>`" % refused[0])
    if not text:
        return result
    attached = []
    for identifier in related:
        try:
            if learn_errors(vault, identifier, [text], actor, config_path, workspace, normalized=True,
                            publish=publish).get("status") == "memory_updated":
                attached.append(identifier)
        except LoteError:
            result = dict(result, erro_nao_anexado="o trecho tem dado que não entra na memória, como e-mail ou telefone")
        except (OSError, ValueError):
            pass  # o lote principal já foi aplicado; o trecho é complemento
    return dict(result, erro_anexado=attached) if attached else result


def recent(vault, limit=10):
    if not 1 <= limit <= 100:
        raise ValueError("Limite de histórico deve estar entre 1 e 100")
    entries = []
    other = so_neste_pc.private(vault)
    for path in [path for base in (vault, other) if base for path in (base.root / "history").glob("*.json")]:
        receipt = read_json(path)
        entries.append(dict(proposal=receipt["proposal"], created_at=receipt.get("created_at", ""),
                            trigger=receipt["assessment"].get("learning", {}).get("trigger"),
                            actor=receipt["actor"], assessment=receipt["assessment"],
                            changes=[dict(collection=c["collection"], id=c["id"], delete=bool(c.get("delete")))
                                     for c in receipt["changes"]]))
    return sorted(entries, key=lambda r: (r["created_at"], r["proposal"]), reverse=True)[:limit]
