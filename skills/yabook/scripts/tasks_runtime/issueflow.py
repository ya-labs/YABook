"""Fluxo de issue no YABook Tasks: a tarefa ligada a `dono/repo#n` acompanha o `dev`.

- inicio: branch da issue criada ou selecionada -> papel `ativo` e tarefa ativa;
- revisao: fim do `dev` ou PR aberto -> papel `validacao`;
- integrado: PR integrado -> papel `concluido`.

A fase nunca recua a tarefa (abrir a branch de uma tarefa em validação não a
devolve para andamento) e repetir a mesma fase não duplica o registro.

Quando quem move é o sistema (hook ou conciliação, `automatic`), chamado fica fora: a fase só é registrada e a
coluna continua com o agente (#918).
"""
import datetime
import json
import re
import subprocess
import time
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from repo_identity import identity

from . import events, gitea, helper_queue, tree
from .commands import DEFAULT_RECIPIENT, Tasks, _append_log
from .description import open_ai_block, with_summary
from .precommit_hook import find_terms
from .store import Conflict, atomic_write, now

PHASES = ("inicio", "revisao", "integrado")
_RANK = {"entrada": 0, "pronto": 1, "ativo": 2, "validacao": 3, "concluido": 4, "arquivado": 5}
_TARGET = {"inicio": "ativo", "revisao": "validacao", "integrado": "concluido"}
REVIEW_STEP = "Revisar e integrar o PR"
_PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)")
_GITEA_PR_URL = re.compile(r"(https?://[^/\s]+)/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pulls/(\d+)")
_BRANCH = re.compile(r"^(\d+)-")
_CARD_BRANCH = re.compile(r"^card-?(\d+)-")
_REMOTE = re.compile(r"github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?/?$")


def _git(cwd, *args):
    try:
        result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=5, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if not result.returncode else ""


def repo_of(cwd):
    """`dono/repo` da pasta. No lugar dela vale o endereço do PR: a worktree de quem o abriu pode não existir mais."""
    if match := _PR_URL.fullmatch(str(cwd)):
        return match[1]
    match = _REMOTE.search(_git(cwd, "remote", "get-url", "origin"))
    return "%s/%s" % (match.group(1), match.group(2)) if match else None


def ref_from_branch(cwd, branch=None):
    """`dono/repo#n` a partir da branch `n-descricao` e do remoto `origin` do GitHub."""
    branch = branch or _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    match = _BRANCH.match(branch or "")
    repo = repo_of(cwd) if match else None
    if not match:
        return None
    if repo:
        return f"{repo}#{match[1]}"
    forge = gitea.repo_from_remote(_git(cwd, "remote", "get-url", "origin"))
    return f"{forge[0]}/{forge[1]}/issues/{match[1]}" if forge else None


_ISSUE_REF = re.compile(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]*)")
SIMILAR = 0.6  # título parecido o bastante para avisar, nunca para vincular sozinho
_ISSUE_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/([1-9][0-9]*)")


def _issue_info(ref, cache):
    key = ref.lower()
    if key not in cache:
        match = _ISSUE_REF.fullmatch(ref)
        cache[key] = (_gh_json(["issue", "view", match[2], "-R", match[1], "--json", "id,url,title,body,labels"])
                      if match else gitea.issue(ref))
        if "/pull/" in str((cache[key] or {}).get("url")):
            cache[key] = dict(pr=True)  # o gh responde o PR de mesmo número como se fosse issue
    return cache[key] or {}


def _canonical_ref(info):
    match = _ISSUE_URL.fullmatch(info.get("url") or "")
    return "%s#%s" % match.groups() if match else None


def work_type(issue):
    """Tipo de trabalho pelas etiquetas da issue: `bug` é correção e `feature`, feature; sem elas, None."""
    labels = issue.get("labels") or []
    names = {(item.get("name") or "").lower() for item in (_nodes(labels) if isinstance(labels, dict) else labels)}
    return "correcao" if "bug" in names else "feature" if "feature" in names else None


def _fill_work_type(store, task, kind):
    """Grava o tipo só no card que não tem: a escolha da pessoa prevalece. Não conta como alteração do card."""
    if not kind or task["data"].get("tipo_trabalho"):
        return False
    try:
        store.save(dict(task["data"], tipo_trabalho=kind), task["body"], task["revision"], touch=False)
    except (ValueError, FileNotFoundError):  # inclui Conflict: outra operação mudou a tarefa; tenta na próxima
        return False
    return True


def find(store, ref, *, cache=None, offline=False):
    wanted = identity(ref)
    number = wanted.rpartition("#")[2]
    roles = {c["id"]: c["papel"] for c in store.columns()}
    candidates = []
    for task in store.list():
        data = task["data"]
        if roles.get(data.get("coluna")) == "arquivado" or data.get("tipo") == "pergunta":
            continue
        for existing in data.get("issue", []):
            if wanted == identity(existing):
                return task
            if existing.rpartition("#")[2] == number:
                candidates.append((existing, task))

    if not candidates or offline:
        return None
    if cache is None:
        cache = {}
    info = _issue_info(ref, cache)
    node = info.get("id")
    if not node:
        return None
    canonical = _canonical_ref(info)
    for existing, task in candidates:
        if canonical and identity(existing) == identity(canonical):
            return task
        if _issue_info(existing, cache).get("id") == node:
            return task
    return None


def advance(store, cfg, ref, fase, registro=None, pr=None, branch=None, session=None, relatorio=None, *, factors=None,
            reason=None, coverage=None, automatic=False, activate=True, wait=None):
    """Aplica a fase à tarefa da issue; devolve None quando não há tarefa para a referência.

    Sem `activate`, o início só move o card: a tarefa ativa da conversa e a da máquina ficam como estão.
    """
    if fase not in PHASES:
        raise ValueError("Fase inválida: %s; use %s" % (fase, ", ".join(PHASES)))
    task = find(store, ref)
    if task is None:
        return None
    return _advance_task(store, cfg, task, fase, registro, pr, branch, session, relatorio,
                         factors=factors, reason=reason, coverage=coverage, automatic=automatic, activate=activate, wait=wait)


def _pass_stages(tasks, task, role, target):
    """Registra as etapas que o PR já cumpriu e que ninguém viu, para o card não pular coluna (#918)."""
    roles, names = tasks.roles(), {c["id"]: c["nome"] for c in tasks.store.columns()}
    stages = [tasks.first_column(stage) for stage in ("ativo", "validacao")
              if stage in roles.values() and _RANK.get(role, 0) < _RANK[stage] < _RANK[target]]
    for position, column in enumerate(stages):
        note = None if position else ("Etapas registradas junto com o PR: %s." % ", ".join(names[c] for c in stages))
        tasks.edit(task["data"]["id"], dict(coluna=column), append=note)
    return tasks.store.get(task["data"]["id"]) if stages else task


def _advance_task(store, cfg, task, fase, registro=None, pr=None, branch=None, session=None, relatorio=None,
                  *, factors=None, reason=None, coverage=None, automatic=False, activate=True, wait=None):
    tasks = Tasks(store, cfg)
    roles = tasks.roles()
    data, role = task["data"], roles.get(task["data"].get("coluna"))
    if data.get("nivel") == "epico":
        note = registro or ("Integrado no PR %s. Épico mantido como agrupador." % pr if pr and fase == "integrado" else None)
        if note and ("— " + note) not in task["body"]:
            tasks.edit(data["id"], append=note, expected_revision=task["revision"])
        return dict(id=data["id"], fase=fase, coluna=data["coluna"], movida=False)
    target = _TARGET[fase]
    held = automatic and tree.ticket(data, tree.index_of(store.list()))  # chamado: só registra
    from .calibration import start_fields, start_notice
    changes, unset = start_fields(factors, reason), []
    if changes and (fase != "inicio" or role not in ("entrada", "pronto")):
        raise ValueError("Registre os fatores na fase início, antes de começar a tarefa")
    if coverage and fase != "integrado":
        raise ValueError("Informe cobertura no fechamento da tarefa")
    if fase == "integrado" and data.get("nivel") == "historia" and role != "concluido" and not held:
        open_children = [entry["data"] for entry in store.list()
                         if entry["data"].get("pai") == data["id"]
                         and roles.get(entry["data"]["coluna"]) not in ("concluido", "arquivado")]
        if open_children:
            note = registro or ("Integrado no PR %s." % pr if pr else "Integrado.")
            warning = "História permanece aberta: %d tarefa(s) filha(s) em aberto." % len(open_children)
            entry = note + " " + warning
            if ("— " + entry) not in task["body"]:
                tasks.edit(data["id"], append=entry, expected_revision=task["revision"])
            return dict(id=data["id"], fase=fase, coluna=data["coluna"], movida=False, aviso_filhas_abertas=warning)
    if _RANK.get(role, 0) < _RANK[target] and role != "arquivado" and not held:
        if automatic and pr:
            task = _pass_stages(tasks, task, role, target)
            data = task["data"]
        changes["coluna"] = tasks.first_column(target)
    if fase == "inicio" and data.get("interrompido"):
        unset.append("interrompido")
    if fase == "revisao" and changes:
        changes["proximo_passo"] = REVIEW_STEP if pr else "Revisar a implementação e abrir o PR"
    if fase == "integrado":
        if coverage:
            changes["cobertura_estimativa"] = coverage
        if role != "concluido" and not held:
            unset += [k for k in ("proximo_passo", "aguardando") if k in data]
        if relatorio and not held and not (data.get("relatorio_conclusao") or "").strip() and not find_terms(relatorio, store.terms):
            changes["relatorio_conclusao"] = relatorio
    note = registro or {"inicio": "Desenvolvimento iniciado%s." % (" na branch " + branch if branch else ""),
                        "revisao": "PR aberto: %s." % pr if pr else "Desenvolvimento concluído; aguardando revisão.",
                        "integrado": "Integrado no PR %s." % pr if pr else "Integrado."}[fase]
    if ("— " + note) in task["body"]:
        note = None  # mesma fase repetida não duplica o registro
    result = dict(id=data["id"], fase=fase, coluna=changes.get("coluna", data["coluna"]), movida=bool(changes.get("coluna")))
    # Card e conversa mudam juntos: com a base ocupada, nenhum dos dois (#979).
    with store.lock(wait):
        if changes or unset or note:
            tasks.merge_confirmed = fase == "integrado"  # o merge já foi conferido no GitHub
            updated = tasks.edit(data["id"], changes, unset, note, task["revision"])
            if warning := updated.get("aviso_cobertura"):
                result["aviso_cobertura"] = warning
        if fase == "inicio" and activate:
            if notice := start_notice(store.get(data["id"])["data"]):
                result["aviso_estimativa"] = notice
            atomic_write(store.root / "local" / "ativa.json",
                         json.dumps(dict(id=data["id"], desde=now(), origem="issue"), ensure_ascii=False) + "\n")
            if session:
                from . import capture
                notice = capture.set_active(store, session, data["id"], cfg)
                if notice:
                    result["aviso_retroativo"] = notice
    return result


def issue_description(body, title):
    """Corpo da issue como descrição do card: o texto fica como foi escrito, e o livre ganha o resumo."""
    text = open_ai_block((body or "").replace("\r\n", "\n").strip())
    text = re.sub(r"^- (Tarefa|Entrega esperada|Limite|Objetivo|Entrega): ", r"- **\1** — ", text, flags=re.M)
    text = re.sub(r"^- \*\*(.+?):\*\* ", r"- **\1** — ", text, flags=re.M).strip()
    for alias, field in (("Objetivo", "Tarefa"), ("Entrega", "Entrega esperada")):
        text = re.sub(r"^- \*\*" + alias + r"\*\*(?: *[—–:] *)?", f"- **{field}** — ", text, flags=re.M)
    return with_summary(text, title)


def _gh_json(args, timeout=6, partial=False):
    """JSON do `gh`; com `partial`, aceita a resposta GraphQL que traz dados e também erros."""
    try:
        result = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode and not partial:
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return None


def issue_parent(store, owner, name, number):
    query = ("query($o:String!,$n:String!,$i:Int!){repository(owner:$o,name:$n){issue(number:$i){parent{number}}}}")
    parent = _gh_json(["api", "graphql", "-f", "query=" + query, "-f", "o=" + owner, "-f", "n=" + name, "-F", "i=" + number])
    parent_number = (((parent or {}).get("data") or {}).get("repository") or {}).get("issue") or {}
    parent_number = (parent_number.get("parent") or {}).get("number")
    return find(store, "%s/%s#%s" % (owner, name, parent_number)) if parent_number else None


def _scope_text(text):
    return " ".join(re.findall(r"\w+", (text or "").casefold()))


def _reusable(tasks, data):
    return (data["tipo"] in ("tarefa", "especificacao", "projeto") and not data.get("issue")
            and tasks.roles().get(data["coluna"]) not in ("concluido", "arquivado"))


def _same_scope(data, title, description):
    if _scope_text(data["titulo"]) == _scope_text(title):
        return True
    own = _scope_text(data.get("descricao"))
    return bool(own and own == _scope_text(description))


def _linkable_active(data):
    """Tarefa ativa que pode receber a issue mesmo com outro título: épico e planejamento geram várias issues."""
    return data.get("nivel") != "epico" and data["tipo"] not in ("projeto", "especificacao")


def _repository(ref):
    """dono/repositório da issue, no GitHub (`dono/repo#n`) ou no Gitea (endereço completo)."""
    forge = gitea.parse_issue(ref)
    return identity(forge[1] if forge else ref.rsplit("#", 1)[0])


def _session_parent(data, index, roles, repository):
    """Pai da issue nova pela conversa: a história aberta certa ou, sem ela, o épico.

    História concluída não recebe issue nem reabre. Vale a história aberta da conversa; depois, a única aberta do
    repositório no épico que já reúne issues dele. Nos demais casos é o épico, se o repositório for o principal
    (o que tem mais cards ali) ou se o épico ainda não tiver issues."""
    chain = tree.chain(data, index)
    story = next((item for item in chain if item.get("nivel") == "historia"), None)
    closed = ("concluido", "arquivado")
    if story and roles.get(story["coluna"]) not in closed:
        return story
    epic = next((item for item in chain if item.get("nivel") == "epico"), None)
    if not epic or roles.get(epic["coluna"]) == "arquivado":
        return None
    repository = identity(repository)
    cards, stories, groups = Counter(), set(), set()
    for item in index.values():
        repositories = {_repository(ref) for ref in item.get("issue", [])}
        if not repositories or epic["id"] not in (parent["id"] for parent in tree.chain(item, index)):
            continue
        cards.update(repositories)
        parent = index.get(item.get("pai")) or {}
        owner = item if item.get("nivel") == "historia" else parent
        if (repository in repositories and owner.get("nivel") == "historia" and owner.get("pai") == epic["id"]
                and roles.get(owner["coluna"]) not in closed):
            stories.add(owner["id"])
            if owner is parent:
                groups.add(owner["id"])
    if len(stories) == 1 and groups:
        return index[next(iter(groups))]
    return epic if not cards or cards[repository] == max(cards.values()) else None


def _similar_titles(entries, title, limit=3):
    wanted = _scope_text(title)
    found = []
    for entry in entries:
        own = _scope_text(entry["data"]["titulo"])
        matcher = SequenceMatcher(None, own, wanted)
        if min(len(own), len(wanted)) >= 12 and matcher.quick_ratio() >= SIMILAR and matcher.ratio() >= SIMILAR:
            found.append((matcher.ratio(), entry))
    return [f"@{entry['data'].get('numero')}" for _, entry in sorted(found, key=lambda item: -item[0])[:limit]]


def create_from_issue(store, cfg, ref, *, cache=None, active=None, single=False, session_context=None, author=True):
    """Cria a tarefa no Backlog, abaixo da tarefa do épico para uma subissue.

    A ordem é: marcador de origem; tarefa ativa equivalente ou, com `single` (o comando criou uma issue só),
    a tarefa ativa aberta sem issue que não seja agrupadora, projeto nem especificação; `active` é a escolha da
    própria conversa, nunca a sugestão da máquina; a única tarefa aberta sem issue de
    mesmo título ou descrição. Com várias, cria o card e deixa as candidatas em cache["duplicadas"]; sem
    nenhuma, avisa as de título parecido em cache["parecidas"], sem vincular sozinho. A tarefa ativa que não
    recebeu a issue fica em cache["ativa"]. O pai explícito ou do GitHub prevalece.
    Para um card novo sem pai explícito, vale o vínculo da conversa; ver `_session_parent`.
    `author` falso: a conversa só encontrou a issue, e o card fica sem frente dona."""
    if cache is None:
        cache = {}
    forge = gitea.parse_issue(ref)
    if not (forge or _ISSUE_REF.fullmatch(ref or "")) or find(store, ref, cache=cache):
        return None
    info = _issue_info(ref, cache)
    if not info.get("title"):
        return None
    canonical = _canonical_ref(info) or ref
    repository, number = forge[1:] if forge else _ISSUE_REF.fullmatch(canonical).groups()
    owner, name = repository.split("/")
    body = info.get("body") or ""
    child = re.search(r"^YABook-Tasks-Pai:[ \t]*(@[1-9][0-9]*)[ \t]*\r?$", body, re.M)
    reuse = re.search(r"^YABook-Tasks-Origem:[ \t]*(@[1-9][0-9]*)[ \t]*\r?$", body, re.M)
    parent = None if reuse or forge else issue_parent(store, owner, name, number)
    fields = dict(issue=[canonical], descricao=issue_description(body, info["title"]))
    if not author:
        fields["frente_dona"] = None
    kind = work_type(info)
    if kind:
        fields["tipo_trabalho"] = kind

    def link(data):
        """Campos do card que recebe a issue; o tipo que ele já tem prevalece."""
        return dict(issue=[canonical], **({"tipo_trabalho": kind} if kind and not data.get("tipo_trabalho") else {}))

    if parent:
        fields["pai"] = parent["data"]["id"]
    with store.lock():
        if find(store, ref, cache=cache) or (canonical != ref and find(store, canonical, cache=cache)):
            return None
        tasks = Tasks(store, cfg)
        if reuse:
            if child:
                raise ValueError("Informe apenas um marcador YABook-Tasks-Origem ou YABook-Tasks-Pai.")
            try:
                origin = store.get(reuse[1])
            except KeyError as error:
                raise ValueError("Tarefa de origem inexistente: " + reuse[1]) from error
            data = origin["data"]
            if (data["tipo"] == "pergunta" or data.get("issue")
                    or tasks.roles().get(data["coluna"]) in ("concluido", "arquivado")):
                raise ValueError("Origem %s precisa ser uma tarefa aberta e sem issue." % reuse[1])
            tasks.edit(data["id"], link(data), expected_revision=origin["revision"])
            return None
        entries = store.list()
        index = tree.index_of(entries)
        origin = index.get(active, {})
        if origin and _reusable(tasks, origin):
            number = f"@{origin.get('numero')}"
            if child and child[1] == number and not parent and origin.get("nivel") in ("epico", "historia"):
                fields["pai"] = active
            elif not child and not parent:
                if (_same_scope(origin, info["title"], fields["descricao"])
                        or single and _linkable_active(origin) and origin.get("nivel") != "historia"):
                    tasks.edit(active, link(origin))
                    return None
                if origin.get("nivel") not in ("epico", "historia"):
                    cache["ativa"] = number
        if not child and not parent:
            matches = [entry for entry in entries if entry["data"]["id"] != active and _reusable(tasks, entry["data"])
                       and _same_scope(entry["data"], info["title"], fields["descricao"])]
            if len(matches) == 1:
                tasks.edit(matches[0]["data"]["id"], link(matches[0]["data"]), expected_revision=matches[0]["revision"])
                return None
            cache["duplicadas"] = sorted(f"@{entry['data'].get('numero')}" for entry in matches)
            if not matches:
                candidates = [entry for entry in entries if entry["data"]["id"] != active and _reusable(tasks, entry["data"])]
                cache["parecidas"] = _similar_titles(candidates, info["title"])
        roles = tasks.roles()
        inherited = None
        context = index.get(session_context)
        if not child and not fields.get("pai") and context:
            inherited = _session_parent(context, index, roles, repository)
            if inherited:
                fields["pai"] = inherited["id"]
            elif any(item.get("nivel") in ("epico", "historia") for item in tree.chain(context, index)):
                cache["sem_pai_sessao"] = True
        return tasks.add("issue", info["title"], **fields)["id"]


def register_issue(store, cfg, ref, *, active=None, source="cli_issue_create", terminal=False):
    """Garante o card e tenta complementar metadados que chegam depois da criação."""
    cache = {}
    created = create_from_issue(store, cfg, ref, cache=cache, active=active, author=source != "conciliacao")
    canonical = _canonical_ref(cache.get(ref.lower()) or {}) or ref
    task = find(store, canonical, cache=cache)
    if task is None:
        raise ValueError("O GitHub não retornou a issue " + ref)
    data = task["data"]
    if not gitea.parse_issue(canonical) and not created and data["tipo"] == "issue" and not any(data.get(key) for key in ("pai", "nivel")):
        owner, name, number = re.fullmatch(r"([^/#]+)/([^/#]+)#(\d+)", canonical).groups()
        parent = issue_parent(store, owner, name, number)
        if parent:
            tasks = Tasks(store, cfg)
            tasks.edit(data["id"], dict(pai=parent["data"]["id"]), expected_revision=task["revision"])
            current = store.get(data["id"])["data"]
            if tasks.roles().get(current["coluna"]) == "ativo":
                tasks._start_ancestors(current)
    result = sync_size(store, cfg, canonical, cache=cache)
    if result.get("status") == "sincronizado":
        status = "sincronizado"
    else:
        status = result.get("status") or "pendente"
    if status == "pendente" and terminal:
        status = "falhou"
    result.update(status=status, origem=source, concluido=status == "sincronizado",
                  mensagem=size_sync_message(status, result.get("motivo"), canonical))
    record_size_sync(store, cfg, canonical, source, result)
    return dict(result, criada=created, coluna=store.get(data["id"])["data"]["coluna"])


def size_sync_message(status, reason, ref):
    if gitea.parse_issue(ref):
        if status == "sincronizado":
            return f"Size da etiqueta do Gitea confirmado no card de {ref}."
        return f"Size de {ref} ainda não confirmado. Confira a etiqueta exclusiva size/1 a size/5 e o Size do card."
    causes = {
        "size_indisponivel": "o Size não está disponível ou o Project não pôde ser consultado",
        "size_manual_divergente": "o Size escolhido manualmente no card difere do Project; alinhe os valores",
        "worker_indisponivel": "não foi possível iniciar as tentativas automáticas",
    }
    if status == "sincronizado":
        return f"Size do GitHub Project confirmado no card de {ref}."
    detail = causes.get(reason, "o Size do GitHub Project ainda não foi confirmado no card")
    if status == "falhou" and reason == "size_manual_divergente":
        return f"Sincronização do Size de {ref} requer ajuste: {detail}. Depois rode task issue --criar --ref {ref} para confirmar."
    if status == "falhou":
        return f"Sincronização do Size de {ref} falhou: {detail}. Confira o Project e rode task issue --criar --ref {ref} para tentar novamente."
    return f"Sincronização do Size de {ref} pendente: {detail}; novas tentativas estão em andamento."


def record_size_sync(store, cfg, ref, source, result):
    """Registra a pendência e o desfecho no próprio card, sem duplicar avisos de retry."""
    task = find(store, ref)
    if task is None:
        return
    status = result.get("status")
    size = result.get("size")
    reason = result.get("motivo")
    if status == "sincronizado":
        note = f"SizeSync[{source}]: Size {size} confirmado no GitHub Project e sincronizado no card."
    elif status == "falhou":
        if reason == "size_manual_divergente":
            note = f"SizeSync[{source}]: o Size manual diverge do Project; alinhe os valores e execute task issue --criar --ref {ref} para confirmar."
        else:
            note = f"SizeSync[{source}]: falhou ({reason or 'size_indisponivel'}); confira o Project e execute task issue --criar --ref {ref} para retomar."
    else:
        note = f"SizeSync[{source}]: pendente ({reason or 'size_indisponivel'}); novas tentativas automáticas em andamento."
    previous = task.get("body") or ""
    marker = f"SizeSync[{source}]:"
    latest = next((line.rsplit(" — ", 1)[-1].strip() for line in reversed(previous.splitlines()) if marker in line), "")
    if latest == note or status == "pendente" and latest.startswith(marker) and "pendente" in latest:
        return
    Tasks(store, cfg).edit(task["data"]["id"], {}, append=note, expected_revision=task["revision"])


def _report_from_pr(info):
    body = open_ai_block((info.get("body") or "").replace("\r\n", "\n").strip())
    link = "[PR #%s](%s)" % (info["number"], info["url"])
    return with_summary(body, info["title"]) + "\n\nPR integrado — " + link


_CLOSING_ISSUES_QUERY = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){
defaultBranchRef{name} pullRequest(number:$n){baseRefName
closingIssuesReferences(first:50){nodes{number repository{nameWithOwner}}}}}}"""
_CLOSES_LINE = re.compile(r"(?im)^\s*(?:[-*]\s+)?closes:?\s+#[1-9][0-9]*\b.*$")
_CLOSES = re.compile(r"(?i)\bcloses:?\s+#([1-9][0-9]*)\b")


def _closing_refs(repo, number):
    """(issues encerradas, sabe), em que `sabe` diz que o GitHub respondeu e o PR é da branch padrão.

    Fora da branch padrão, o merge não encerra nenhuma. Sem resposta do GitHub, as issues são None."""
    owner, name = repo.split("/")
    for wait in (2, 5, 0):  # fora da branch padrão a conciliação não acha o PR: uma falha da rede perderia o merge
        result = _gh_json(["api", "graphql", "-f", "query=" + _CLOSING_ISSUES_QUERY,
                           "-f", "o=" + owner, "-f", "r=" + name, "-F", "n=%s" % number], timeout=20, partial=True)
        repository = ((result or {}).get("data") or {}).get("repository") or {}
        pull = repository.get("pullRequest") or {}
        if pull:
            break
        time.sleep(wait)
    else:
        return None, False
    if pull.get("baseRefName") != (repository.get("defaultBranchRef") or {}).get("name"):
        return [], False
    return ["%s#%d" % (item["repository"]["nameWithOwner"], item["number"])
            for item in (pull.get("closingIssuesReferences") or {}).get("nodes") or [] if item], True


def merged_pr(cwd, number):
    """Fatos de um PR integrado, com as issues que ele encerra e o relatório; None se não integrado ou sem resposta."""
    if not repo_of(cwd):
        forge = gitea.repo_from_remote(_git(cwd, "remote", "get-url", "origin"))
        if forge and str(number).isdigit():
            origin, repository = forge
            info = gitea.request(origin, f"/repos/{repository}/pulls/{number}")
            if not info or not info.get("merged"):
                return None
            body, base = info.get("body") or "", info.get("base") or {}
            closed = [f"{origin}/{repository}/issues/{issue}" for line in _CLOSES_LINE.findall(body)
                      for issue in _CLOSES.findall(line)]
            facts = dict(number=number, url=info.get("html_url"), title=info.get("title"), body=body, closed=closed,
                         headRefName=(info.get("head") or {}).get("ref") or "", baseRefName=base.get("ref"),
                         stable=base.get("ref") in (*_STABLE, (base.get("repo") or {}).get("default_branch")))
            return dict(facts, report=_report_from_pr(facts)) if facts["url"] and facts["title"] else None
    try:
        place = dict(cwd=str(cwd)) if not _PR_URL.fullmatch(str(cwd)) else {}
        result = subprocess.run(["gh", "pr", "view", str(number) if place else str(cwd), "--json", _PR_JSON],
                                **place, capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    info = json.loads(result.stdout)
    if info.get("state") != "MERGED":
        return None
    closed, _ = _closing_refs(repo_of(cwd), info["number"])
    if closed is None:
        return None
    head = (_git(cwd, "rev-parse", "--abbrev-ref", "origin/HEAD") or "").strip().partition("/")[2]
    return dict(info, closed=closed, report=_report_from_pr(info),
                stable=bool(closed) or info.get("baseRefName") in (*_STABLE, head))


_PR_JSON = "state,headRefName,baseRefName,url,number,title,body,author"
WAIT_STEP = 30  # segundos entre as consultas de um merge automático


def pull(url):
    """O PR do GitHub por endereço, aberto ou não; None sem resposta e {} fora do GitHub."""
    return _gh_json(["pr", "view", url, "--json", _PR_JSON], timeout=20) if _PR_URL.fullmatch(url) else {}


def opened_pr(store, cfg, url, *, info=None, cards=()):
    """PR aberto: leva para validação os cards da linha `Conclui o card N` e os das issues que ele cita ou vai encerrar,
    além do da branch, que vem do GitHub: a pasta do comando pode ser outra. Sem nenhum, `cards`, os de quem abriu."""
    tasks = []
    if match := _PR_URL.fullmatch(url):
        refs = _closing_refs(match[1], int(match[2]))[0] or []
        if info := info or pull(url):
            info = dict(info, closed=refs)
            entries = [entry for entry in store.list() if entry["data"].get("tipo") != "pergunta"]
            tasks, refs = _said(store, entries, url, info), _refs_of(url, info)
    elif match := _GITEA_PR_URL.fullmatch(url):
        info = gitea.request(match[1], f"/repos/{match[2]}/pulls/{match[3]}") or {}
        refs = [f"{match[1]}/{match[2]}/issues/{issue}" for line in _CLOSES_LINE.findall(info.get("body") or "")
                for issue in _CLOSES.findall(line)]
    else:
        refs = []
    found = {task["data"]["id"]: task for task in [*tasks, *(find(store, ref) for ref in refs)] if task}
    moved = []
    for task in list(found.values()) or [store.get(card) for card in cards if store.exists(card)]:
        if Tasks(store, cfg).roles().get(task["data"]["coluna"]) not in ("concluido", "arquivado"):
            try:
                moved.append(_advance_task(store, cfg, task, "revisao", pr=url, automatic=True)["id"])
            except (ValueError, FileNotFoundError):  # inclui Conflict: uma falha não impede as outras
                continue
    return moved


def _refs_of(cwd, info):
    """Issues que o PR cita: as que ele encerra e o `Closes` do texto; sem nenhuma, o número `<N>-` da branch."""
    repo = repo_of(cwd)
    cited = [f"{repo}#{issue}" for line in _CLOSES_LINE.findall(info.get("body") or "")
             for issue in _CLOSES.findall(line)] if repo else []
    return _branch_first([*info["closed"], *cited], ref_from_branch(cwd, info.get("headRefName")))


def _branch_first(refs, branch_ref):
    """Issues citadas, com a da branch na frente; sem nenhuma citada, só a da branch."""
    unique = {}
    for ref in refs:
        unique.setdefault(identity(ref), ref)
    refs = list(unique.values())
    if not refs:
        return [branch_ref] if branch_ref else []
    return sorted(refs, key=lambda ref: identity(ref) != identity(branch_ref or ""))


_CARD_LINE = re.compile(r"(?:- )?Conclui o card [@#]?(\d+)(?:: (\S.*?))?\.?", re.I)
_HIDDEN = re.compile(r"<!--.*?(?:-->|\Z)|<(pre|code)\b.*?(?:</\1>|\Z)", re.S | re.I)
_FENCE = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)?(`{3,}(?=[^`]*$)|~{3,})")
_BLOCK = re.compile(r"\s{0,3}#{1,6}\s|\s*(?:[-*+]|\d+[.)])\s")  # título ou item de lista
_STABLE = ("main", "master", "dev")


def _declared(body):
    """{número: títulos escritos, ou None} das linhas inteiras `Conclui o card N`, fora de código e comentário.

    Antes da linha: início, linha vazia, título, item de lista ou outra declaração; senão é o resto de uma frase."""
    found, fence, opened = {}, None, True
    for line in _HIDDEN.sub("§", (body or "").replace("\r\n", "\n")).split("\n"):
        if fence:
            if line.strip().startswith(fence) and set(line.strip()) == {fence[0]}:
                fence = None
        elif mark := _FENCE.match(line):
            fence, opened = mark[1], False
        elif opened and (said := _CARD_LINE.fullmatch(line.rstrip())):
            found.setdefault(int(said[1]), set()).add(said[2])
        else:
            opened = not line.strip() or bool(_BLOCK.match(line))
    return found


def _own(info):
    """O PR é da própria pessoa? None sem resposta; a consulta é feita uma vez por PR."""
    if "mine" not in info:
        author = (info.get("author") or {}).get("login")
        me = author and (_gh_json(["api", "user"]) or {}).get("login")
        info["mine"] = me.casefold() == author.casefold() if me else None
    return info["mine"]


def _in_play(store, data, role):
    """Aberto, ou concluído há no máximo 7 dias: o outro card pode ter fechado minutos antes deste PR. Arquivado, não."""
    if role != "concluido":
        return role != "arquivado"
    moved = [event.get("ts", "") for event in events.read_all(store.root) if event.get("tarefa") == data["id"]
             and event.get("acao") == "mover" and event.get("para") == data["coluna"]]
    when = max(moved, default=data.get("atualizada"))  # nascido concluído não tem movimento
    return not when or datetime.datetime.now().astimezone() - datetime.datetime.fromisoformat(when) <= datetime.timedelta(days=7)


def _doubt(store, entries, repo, entry):
    """Aviso quando o número do card também é a issue, neste repositório, de outro card em jogo; senão None."""
    data, roles = entry["data"], {column["id"]: column["papel"] for column in store.columns()}
    number, title = data.get("numero"), data.get("titulo", "")
    issue = identity("%s#%s" % (repo, number))
    other = next((item["data"] for item in entries if item is not entry
                  and issue in map(identity, item["data"].get("issue", []))
                  and _in_play(store, item["data"], roles.get(item["data"]["coluna"]))), None)
    return other and ("%s é o card «%s» e também a issue #%s do card %s «%s»: o número não valeu. Para o primeiro, "
                      "`Conclui o card %s: %s`; para o outro, `Conclui o card %s`"
                      % (number, title, number, other.get("numero"), other.get("titulo"), number, title, other.get("numero")))


def _lines(store, entries, repo, body):
    """(ids dos cards que a linha `Conclui o card N` aponta, {número: dúvida}).

    Número duvidoso só vale com o título exato."""
    said = _declared(body)
    found, doubts = set(), {}
    for entry in entries:
        data = entry["data"]
        number, title = data.get("numero"), data.get("titulo", "")
        written = said.get(number)
        if written is None:
            continue
        if title.rstrip(".") in {text.rstrip(".") for text in written if text}:
            found.add(data["id"])
        elif None in written:
            if doubt := _doubt(store, entries, repo, entry):
                doubts[number] = doubt
            else:
                found.add(data["id"])
    return found, doubts


def _project_of(store, task, entries):
    """Repositórios do card: os das issues dele ou dos pais; sem nenhuma, o que domina o quadro."""
    for data in tree.chain(task["data"], tree.index_of(entries)):
        if data.get("issue"):
            return {_repository(ref) for ref in data["issue"]}
    found = [_repository(ref) for entry in entries for ref in entry["data"].get("issue", [])]
    return {name for name in set(found) if found.count(name) * 2 > len(found)}


def _numbered(store, entries, repo, number, declared):
    """O card do número, no repositório do projeto dele; declarado no PR, vale também sem projeto conhecido."""
    named = [entry for entry in entries if entry["data"].get("numero") == number]
    if len(named) != 1:
        return []
    project = _project_of(store, named[0], entries)
    return named if (not project and declared) or (repo and identity(repo) in project) else []


def _said(store, entries, cwd, info):
    """Cards da linha `Conclui o card N`, no PR da própria pessoa. Anota em `info` os ditos e as dúvidas."""
    repo = repo_of(cwd)
    info["ditos"], info["duvidas"] = _lines(store, entries, repo, info.get("body"))
    said = sorted((entry for number in _declared(info.get("body")) for entry in _numbered(store, entries, repo, number, True)
                   if entry["data"]["id"] in info["ditos"]), key=lambda entry: entry["data"]["numero"])
    return said if said and _own(info) is not False else []


def _cards_of_pr(store, cwd, info, refs):
    """(cards do PR, issues sem card), pela primeira ligação que servir; (None, []) sem resposta do GitHub (#992).

    Número de card é do quadro de quem escreveu: linha e branch `card<N>-` não valem no PR de outra pessoa.
    Ordem: card com este PR registrado; card da linha `Conclui o card N`; branch `card<N>-`; issue citada, confirmada."""
    entries = [entry for entry in store.list() if entry["data"].get("tipo") != "pergunta"]
    repo = repo_of(cwd)
    said = _said(store, entries, cwd, info)
    marked = [entry for entry in entries if "PR aberto: %s." % info["url"] in entry["body"]]
    if marked:
        return marked + [entry for entry in said if entry not in marked], []
    if said:
        return said, []
    if match := _CARD_BRANCH.match(info.get("headRefName") or ""):
        if (named := _numbered(store, entries, repo, int(match[1]), False)) and _own(info) is not False:
            doubt = named[0]["data"]["id"] not in info["ditos"] and _doubt(store, entries, repo, named[0])
            if not doubt:
                return named, []
            info["duvidas"][int(match[1])] = doubt
    found, alone, cache = [], [], {}
    for ref in refs:
        linked = [entry for entry in entries
                  if identity(ref) in map(identity, entry["data"].get("issue", []))]
        if not linked:
            alone.append(ref)
            continue
        if ref not in info["closed"]:  # as encerradas já vieram do GitHub
            issue = _issue_info(ref, cache)
            if issue.get("pr"):
                continue
            if not issue:
                return None, []
        roles = {column["id"]: column["papel"] for column in store.columns()}
        linked.sort(key=lambda entry: roles.get(entry["data"]["coluna"]) == "arquivado")
        if linked[0]["data"]["id"] not in [entry["data"]["id"] for entry in found]:
            found.append(linked[0])
    return found, alone


def conclude_pr(store, cfg, cwd, number, registro=None, coverage=None, wait=0, sleep=time.sleep):
    """Registra o PR integrado nos cards dele; registro e cobertura valem só para o principal.

    `wait`: segundos para esperar o merge automático, que sai depois dos checks."""
    info = merged_pr(cwd, number)
    while not info and wait > 0:
        sleep(WAIT_STEP)
        wait -= WAIT_STEP
        info = merged_pr(cwd, number)
    if not info:
        return dict(id=None, motivo="PR não integrado ou sem resposta do GitHub; se já foi integrado, rode de novo")
    refs, pr = _refs_of(cwd, info), "#%s" % number
    cards, alone = _cards_of_pr(store, cwd, info, refs)
    if cards is None:
        return dict(id=None, motivo="Sem resposta do GitHub sobre a issue; rode de novo")
    doubts = ". ".join(info["duvidas"].values())
    if not cards:
        if doubts:
            return dict(id=None, motivo=doubts)
        if any(not _issue_info(ref, {}).get("pr") for ref in alone if ref not in info["closed"]):
            return dict(id=None, motivo="Issue sem card e que o PR não encerra")
        return _card_from_pr(store, cfg, cwd, info, pr)
    main = cards[0]["data"]["id"]
    index, failure, results = tree.index_of(store.list()), None, {}
    # Filhas antes da história: a história só fecha sem tarefa aberta.
    for card in sorted(cards, key=lambda item: -len(tree.chain(item["data"], index))):
        task_id = card["data"]["id"]
        try:
            with store.lock():  # repetido ou em paralelo, decide sobre o que já está gravado
                results[task_id] = _apply_pr(store, cfg, store.get(task_id), info, pr,
                                             registro if task_id == main else None,
                                             coverage if task_id == main else None, task_id == main)
        except (ValueError, FileNotFoundError) as error:  # uma falha não impede as outras
            results[task_id] = dict(id=task_id, movida=False, motivo=str(error))
            failure = error if task_id == main else failure
    if failure:
        raise failure
    others = [results[card["data"]["id"]] for card in cards[1:]] + [dict(id=None, ref=ref) for ref in alone]
    result = dict(results[main], outras=others) if others else results[main]
    return dict(result, duvida=doubts) if doubts else result


def _apply_pr(store, cfg, task, info, pr, registro, coverage, main):
    """Conclui o card que o PR encerra; sem isso é entrega parcial, que não apaga espera nem próximo passo."""
    data = task["data"]
    role = {column["id"]: column["papel"] for column in store.columns()}.get(data.get("coluna"))
    kept = dict(id=data["id"], fase="integrado", coluna=data["coluna"], movida=False)
    if role in ("concluido", "arquivado") or data.get("responsavel") not in (None, "", DEFAULT_RECIPIENT):
        return dict(kept, motivo="Card concluído, arquivado ou de outra pessoa não muda")
    reason = _keep_reason(store, task, pr, main)
    if reason:
        return dict(kept, motivo=reason)
    closes = set(map(identity, data.get("issue", []))) & set(map(identity, info["closed"]))
    said = data["id"] in info["ditos"] and _own(info) is True
    if info["stable"] and (closes or said):
        return _advance_task(store, cfg, task, "integrado", registro, pr, relatorio=info["report"], coverage=coverage,
                             automatic=True)
    note = "Entrega parcial: PR %s integrado sem concluir o card." % pr
    if ("— " + note) not in task["body"]:
        empty = data.get("proximo_passo") in (None, "", REVIEW_STEP)  # o de revisão é o programa que escreve
        Tasks(store, cfg).edit(data["id"], dict(proximo_passo="Dizer o que ainda falta depois do PR %s" % pr)
                               if empty else None, append=note, expected_revision=task["revision"])
    return dict(kept, motivo="PR não encerra o card")


def _card_from_pr(store, cfg, cwd, info, pr):
    """Card já concluído para o PR que não tem nenhum, numa gravação só; na dúvida, não cria."""
    none = dict(id=None, motivo="PR sem card")
    repo = repo_of(cwd)
    if not repo or info.get("baseRefName") not in _STABLE or info.get("headRefName") in _STABLE:
        return none
    if not any(identity(repo) == _repository(ref) for entry in store.list() for ref in entry["data"].get("issue", [])):
        return none
    if _own(info) is not True:
        return none
    try:
        from memory_runtime.secrets_filter import Filter
        leaked = Filter().has_secret
    except ImportError:  # sem o filtro, o resumo não entra
        leaked = None
    title, body = info["title"], info.get("body") or ""
    clean = bool(leaked) and not leaked(body)
    text = issue_description(body if clean else "", title)
    if leaked and leaked(title) or find_terms(title + "\n" + text, store.terms):
        return none
    with store.lock():
        entries = store.list()
        if any(entry["data"]["titulo"].casefold() == title.casefold() or "PR aberto: %s." % info["url"] in entry["body"]
               for entry in entries):
            return none
        tasks = Tasks(store, cfg)
        fields = dict(descricao=text, issue=list(info["closed"]))
        if clean:
            fields["relatorio_conclusao"] = info["report"]
        history = _append_log(_append_log("", "PR aberto: %s." % info["url"]), "Integrado no PR %s." % pr)
        made = tasks.add("issue" if info["closed"] else "tarefa", title, coluna=tasks.first_column("concluido"),
                         body=history, **fields)
    return dict(id=made["id"], fase="integrado", coluna=made["coluna"], movida=True)


def _keep_reason(store, task, pr, main):
    """Por que o PR não mexe nesta tarefa; None quando ela deve ser concluída."""
    role = {column["id"]: column["papel"] for column in store.columns()}.get(task["data"].get("coluna"))
    if role != "concluido" and re.search(r"— Integrado no PR %s\.\s*$" % re.escape(pr), task["body"], re.M):
        return "Tarefa reaberta depois deste PR"
    return "Tarefa já concluída" if role == "concluido" and not main else None


_CLOSING_PRS_QUERY = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){
issue(number:$n){closedByPullRequestsReferences(last:20,includeClosedPrs:true){
nodes{number url title body mergedAt}}}}}"""


def _latest_merged_pr(ref):
    if gitea.parse_issue(ref):
        pulls = gitea.issue_pulls(ref)
        pull = max((item for item in (pulls or []) if item.get("merged") and item.get("merged_at")),
                   key=lambda item: item["merged_at"], default=None)
        if pull:
            return dict(pull, url=pull.get("html_url"), mergedAt=pull["merged_at"])
        return None
    match = _ISSUE_REF.fullmatch(ref)
    if not match:
        return None
    repo, number = match.groups()
    owner, name = repo.split("/")
    result = _gh_json(["api", "graphql", "-f", "query=" + _CLOSING_PRS_QUERY,
                       "-f", "o=" + owner, "-f", "r=" + name, "-F", "n=" + number])
    result = result or {}
    if result.get("errors"):
        return None
    repo_data = (result.get("data") or {}).get("repository") or {}
    issue = repo_data.get("issue") or {}
    prs = (issue.get("closedByPullRequestsReferences") or {}).get("nodes") or []
    return max((pr for pr in prs if pr and pr.get("mergedAt")), key=lambda pr: pr["mergedAt"], default=None)


_ISSUES_QUERY = """query($o:String!,$r:String!){repository(owner:$o,name:$r){%s}}"""
_PR_FIELDS = "{nodes{number url title body state createdAt mergedAt}}"
# `bN` acha a branch `N-...` e os PRs dela, mesmo quando o PR não declara encerrar a issue.
_ISSUE_FIELD = ("i%d:issue(number:%d){state labels(first:20){nodes{name}} closedByPullRequestsReferences(last:20,includeClosedPrs:true)" + _PR_FIELDS + "} "
                'b%d:refs(refPrefix:"refs/heads/",query:"%d-",first:10){nodes{name associatedPullRequests(first:10)' + _PR_FIELDS + "}}")
_ISSUES_PER_QUERY = 25


def _nodes(value):
    return [item for item in (value or {}).get("nodes") or [] if item]


def _issue_facts(number, issue, refs):
    """O que já aconteceu com a issue: PR integrado que a encerrou, PR aberto e branch ainda sem merge."""
    prs, branch = _nodes(issue.get("closedByPullRequestsReferences")), None
    merged = [pr for pr in prs if pr.get("mergedAt")] if issue.get("state") == "CLOSED" else []
    for item in _nodes(refs):
        if not item["name"].startswith("%d-" % number):
            continue
        own = _nodes(item.get("associatedPullRequests"))
        if not any(pr.get("mergedAt") for pr in own):  # branch entregue e não apagada não é trabalho novo
            branch = item["name"]
        prs += own
    waiting = [pr for pr in prs if pr.get("state") == "OPEN"] if issue.get("state") == "OPEN" else []
    return dict(merged=max(merged, key=lambda pr: pr["mergedAt"], default=None),
                open=max(waiting, key=lambda pr: pr["createdAt"], default=None), branch=branch,
                tipo_trabalho=work_type(issue))


def _gitea_facts(ref, pulls):
    """No Gitea, a branch sem PR fica com o hook: a listagem não diz se ela já foi entregue."""
    origin, repository, number = gitea.parse_issue(ref)
    issue = gitea.issue(ref) or {}
    state, kind = issue.get("state"), work_type(issue)
    if state == "closed":
        return dict(merged=_latest_merged_pr(ref), tipo_trabalho=kind)
    if state != "open":
        return {}
    key = origin, repository
    if key not in pulls:
        pulls[key] = gitea.open_pulls(origin, repository)
    own = [pull for pull in pulls[key] if gitea.pull_of(pull, number)]
    last = max(own, key=lambda pull: pull["created_at"], default=None)
    return dict(open=last and dict(url=last["html_url"], createdAt=last["created_at"]), tipo_trabalho=kind)


def _facts(refs):
    """Situação de cada issue, com uma consulta por repositório do GitHub."""
    found, groups, pulls = {}, {}, {}
    for ref in refs:
        if match := _ISSUE_REF.fullmatch(ref):
            groups.setdefault(identity(match[1]), set()).add(int(match[2]))
        elif gitea.parse_issue(ref):
            found[identity(ref)] = _gitea_facts(ref, pulls)
    for repo, numbers in groups.items():
        owner, name = repo.split("/")
        numbers = sorted(numbers)
        for start in range(0, len(numbers), _ISSUES_PER_QUERY):
            batch = numbers[start:start + _ISSUES_PER_QUERY]
            # Issue removida ou transferida vem nula, com erro, sem invalidar as outras.
            result = _gh_json(["api", "graphql", "-f", "query=" + _ISSUES_QUERY % " ".join(_ISSUE_FIELD % ((n,) * 4) for n in batch),
                               "-f", "o=" + owner, "-f", "r=" + name], timeout=20, partial=True)
            answer = ((result or {}).get("data") or {}).get("repository") or {}
            for number in batch:
                if issue := answer.get("i%d" % number):
                    found["%s#%d" % (repo, number)] = _issue_facts(number, issue, answer.get("b%d" % number))
    return found


def _last_choices(store, roles):
    """{tarefa: instante} do último movimento da pessoa no quadro ou do último retorno da validação ou do Concluído:
    a conciliação só age por fato posterior. Devolve também as tarefas que já saíram do Concluído."""
    moments, reopened = {}, set()
    for event in events.read_all(store.root):
        if event.get("acao") != "mover":
            continue
        before, after = roles.get(event.get("de")), roles.get(event.get("para"))
        if before == "concluido":
            reopened.add(event.get("tarefa"))
        if before == "concluido" or (before == "validacao" and after in ("entrada", "pronto", "ativo")) or event.get("origem") == "quadro":
            moment = _instant(event["ts"])
            moments[event.get("tarefa")] = max(moment, moments.get(event.get("tarefa"), moment))
    return moments, reopened


def _reconcile_open(store, cfg):
    """Move a tarefa em entrada ou andamento cuja branch, PR ou merge o hook não viu (#808, #918).

    Para concluir, todas as issues dela precisam estar fechadas por PR integrado depois da criação do card. A que
    já foi concluída e voltou é retrabalho: só um PR novo a move.
    """
    roles = {column["id"]: column["papel"] for column in store.columns()}
    cards = store.list()
    index = tree.index_of(cards)
    waiting = [task for task in cards
               if roles.get(task["data"].get("coluna")) in ("entrada", "pronto", "ativo") and task["data"].get("issue")
               and task["data"].get("tipo") != "pergunta" and task["data"].get("nivel") != "epico"
               and not tree.ticket(task["data"], index)]
    if not waiting:
        return False
    facts = _facts({ref for task in waiting for ref in task["data"]["issue"]})
    chosen, reopened = _last_choices(store, roles)
    updated = False
    for task in waiting:
        own = [facts.get(identity(ref)) or {} for ref in task["data"]["issue"]]
        if _fill_work_type(store, task, next((item["tipo_trabalho"] for item in own if item.get("tipo_trabalho")), None)):
            task, updated = store.get(task["data"]["id"]), True
        data = task["data"]
        step = _missed_step(task, own, roles[data["coluna"]], chosen.get(data["id"]), data["id"] in reopened)
        if not step:
            continue
        try:
            _advance_task(store, cfg, task, automatic=True, **step)
            updated = True
        except (ValueError, FileNotFoundError):  # inclui Conflict: outra operação mudou a tarefa
            continue
    return updated


def _missed_step(task, facts, role, chosen, reopened):
    """Argumentos da fase que falta registrar; None quando o card já reflete os fatos."""
    data, body = task["data"], task["body"]
    merged = [item.get("merged") for item in facts]
    if all(merged):
        last = max(merged, key=lambda pr: _instant(pr["mergedAt"]))
        if (_instant(last["mergedAt"]) > max(_instant(data["criada"]), chosen or _instant(data["criada"])) and not reopened
                and not data.get("relatorio_conclusao") and "— Integrado no PR" not in body):
            return dict(fase="integrado", pr="#%s" % last["number"], relatorio=_report_from_pr(last))
        return None
    for pr in [item["open"] for item in facts if item.get("open")]:
        if "PR aberto: %s." % pr["url"] not in body and (not chosen or _instant(pr["createdAt"]) > chosen):
            return dict(fase="revisao", pr=pr["url"])
    branch = next((item["branch"] for item in facts if item.get("branch")), None)
    if branch and role in ("entrada", "pronto") and not chosen and "Desenvolvimento iniciado" not in body:
        return dict(fase="inicio", branch=branch, activate=False)
    return None


def _instant(value):
    moment = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.astimezone()


def reconcile_merges(store, cfg):
    """Conclui tarefas cujo PR vinculado já fechou a issue, quando o aviso do merge não chegou."""
    updated = _reconcile_open(store, cfg)
    chosen, reopened = _last_choices(store, {column["id"]: column["papel"] for column in store.columns()})
    cards = store.list()
    index = tree.index_of(cards)
    for task in cards:
        data = task["data"]
        if data.get("coluna") != "testes" or data.get("tipo") == "pergunta" or data.get("nivel") == "epico" \
                or tree.ticket(data, index):
            continue
        for ref in data.get("issue", []):
            info = _latest_merged_pr(ref)
            if not info or _keep_reason(store, task, "#%s" % info["number"], True):  # PR de antes da reabertura
                continue
            if data["id"] in reopened and _instant(info["mergedAt"]) <= chosen[data["id"]]:
                continue  # o registro da pessoa pode ter tomado o lugar do texto que cita o PR
            try:
                _advance_task(store, cfg, task, "integrado", pr="#%s" % info["number"], relatorio=_report_from_pr(info),
                              automatic=True)
            except (ValueError, FileNotFoundError):
                break  # Mudou durante a consulta ou tem dado antigo inválido: não impede os cards seguintes.
            updated = True
            break
    return _reconcile_opened(store, cfg) or updated


_OPENED = re.compile(r"— PR aberto: (https://github\.com/\S+/pull/(\d+))\.[ \t]*$", re.M)


def _reconcile_opened(store, cfg):
    """Registra o merge do PR anotado no card em validação, quando ninguém o juntou por um comando que o hook viu. Pela issue
    não basta: o card pode não ter nenhuma, e o PR fora da branch padrão não fecha a dele."""
    roles, updated = {column["id"]: column["papel"] for column in store.columns()}, False
    waiting = {}
    for task in store.list():
        opened = _OPENED.findall(task["body"]) if roles.get(task["data"].get("coluna")) == "validacao" else ()
        if opened and not re.search(r"— (?:Entrega parcial: PR|Integrado no PR) #%s\b" % opened[-1][1], task["body"]):
            waiting[opened[-1][0]] = opened[-1][1]
    for url, number in waiting.items():
        if (pull(url) or {}).get("state") != "MERGED":
            continue
        try:
            updated = bool(conclude_pr(store, cfg, url, number).get("id")) or updated
        except (ValueError, FileNotFoundError):  # inclui Conflict: outra operação mudou a tarefa
            continue
    return updated


_OPEN_ISSUES_QUERY = """query($o:String!,$r:String!,$after:String){viewer{login} repository(owner:$o,name:$r){nameWithOwner
object(expression:"HEAD:.yabook/issue-project.json"){... on Blob{text}}
issues(first:100,after:$after,states:OPEN,orderBy:{field:CREATED_AT,direction:ASC}){pageInfo{hasNextPage endCursor}
nodes{number createdAt author{login} assignees(first:20){nodes{login}}
projectItems(first:20){nodes{isArchived project{id}}}}}}}"""
MISSING_MIN_AGE = datetime.timedelta(hours=1)  # o fluxo normal ainda pode estar criando o card
MISSING_PER_RUN = 20


def missing_cards(store, query=None, moment=None):
    """Issues abertas da pessoa no Project configurado pelo repositório que não têm card, nem arquivado.

    O Project vem de `.yabook/issue-project.json` publicado no repositório: sem ele, nada é lido como pendente.
    Issue de outra pessoa, criada e atribuída a terceiros, não entra."""
    from . import flow
    query = query or flow._graphql
    moment = moment or datetime.datetime.now(datetime.timezone.utc)
    known = {identity(ref) for task in store.list() for ref in task["data"].get("issue", [])}
    known |= set(map(identity, helper_queue.loose_issues(store)))
    missing = []
    for repo in sorted({repo.lower() for repo in flow._repos(store, flow.FIRST_DAYS) if repo.count("/") == 1}):
        owner, name = repo.split("/")
        after = None
        try:
            while True:
                data = query(_OPEN_ISSUES_QUERY, o=owner, r=name, after=after)
                repository = data["repository"]
                project = json.loads((repository.get("object") or {}).get("text") or "{}").get("project_id")
                if not project:
                    break
                me = data["viewer"]["login"].lower()
                for issue in repository["issues"]["nodes"]:
                    people = [issue.get("author") or {}, *issue["assignees"]["nodes"]]
                    ref = "%s#%d" % (repository["nameWithOwner"], issue["number"])
                    if (identity(ref) not in known and me in {(person.get("login") or "").lower() for person in people}
                            and any(item["project"]["id"] == project and not item["isArchived"]
                                    for item in issue["projectItems"]["nodes"] if item and item.get("project"))
                            and moment - _instant(issue["createdAt"]) >= MISSING_MIN_AGE):
                        missing.append(ref)
                page = repository["issues"]["pageInfo"]
                if not page["hasNextPage"]:
                    break
                after = page["endCursor"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            continue  # repositório sem acesso ou fora do ar: tenta na próxima conversa
    return missing


def create_missing_cards(store, cfg, sync=None, query=None):
    """Cria o card, com Size e pai, das issues do Project que ficaram sem tarefa; devolve os ids criados.

    `sync` roda antes, só quando há o que criar: traz o card que a outra máquina já tiver. Se falhar, nada é criado."""
    missing = missing_cards(store, query)
    if missing and sync:
        sync()
        known = {identity(ref) for task in store.list() for ref in task["data"].get("issue", [])}
        missing = [ref for ref in missing if identity(ref) not in known]
    created = []
    for ref in missing[:MISSING_PER_RUN]:
        try:
            card = register_issue(store, cfg, ref, source="conciliacao", terminal=True)["criada"]
            if card:
                created.append(card)
                Tasks(store, cfg).edit(card, {}, append="Card criado na conciliação: a issue estava no Project sem tarefa.")
        except (ValueError, KeyError, FileNotFoundError):  # inclui Conflict: outra operação mudou a tarefa
            continue
    return created


_SIZE_QUERY = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){
projectItems(first:100){nodes{project{id} fieldValueByName(name:"Size"){... on ProjectV2ItemFieldSingleSelectValue{name}}}}}}}"""


def issue_project_items(ref, *, timeout=20):
    match = _ISSUE_REF.fullmatch(ref or "")
    if not match:
        return None
    try:
        owner, repo = match[1].split("/")
        result = subprocess.run(["gh", "api", "graphql", "-f", "query=" + _SIZE_QUERY, "-f", "o=" + owner,
                                 "-f", "r=" + repo, "-F", "n=" + match[2]],
                                capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            return None
        response = json.loads(result.stdout)
        issue = ((response.get("data") or {}).get("repository") or {}).get("issue")
        if issue and not response.get("errors"):
            return (issue.get("projectItems") or {}).get("nodes")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def item_size(node):
    name = str((node.get("fieldValueByName") or {}).get("name") or "").strip()
    return int(name) if name in ("1", "2", "3", "4", "5") else None


def issue_size(ref):
    """Size da issue no Project, quando disponível para o espelhamento."""
    if gitea.parse_issue(ref):
        return gitea.size(gitea.issue(ref) or {})
    return next((size for node in (issue_project_items(ref) or []) if (size := item_size(node))), None)


def sync_size(store, cfg, ref, size=None, *, cache=None):
    """Copia o `Size` da issue para a tarefa; tamanho marcado pela pessoa prevalece."""
    task = find(store, ref, cache=cache)
    if task is None:
        return dict(id=None, ref=ref, motivo="Sem tarefa para a issue", status="falhou")
    data = task["data"]
    if size is None:
        size = issue_size(ref)
        reason = None if size else "size_indisponivel"
    else:
        reason = None
    if size is None:
        return dict(id=data["id"], size=data.get("size"), project_size=None, alterada=False,
                    status="pendente", motivo=reason)
    if data.get("size_manual") and data.get("size") != size:
        return dict(id=data["id"], size=data.get("size"), project_size=size, alterada=False,
                    status="falhou", motivo="size_manual_divergente")
    if data.get("size") == size:
        return dict(id=data["id"], size=data.get("size"), project_size=size, alterada=False,
                    status="sincronizado")
    Tasks(store, cfg).edit(data["id"], dict(size=size), append="Size %d copiado da issue %s." % (size, ref),
                           expected_revision=task["revision"])
    return dict(id=data["id"], size=size, project_size=size, alterada=True, status="sincronizado")
