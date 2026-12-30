"""Criação de issue do GitHub já no Project, com Size, Status, épico e card, num comando só.

Tudo que pode ser recusado é conferido antes de criar a issue. Depois dela, cada falha vira uma
pendência na resposta, e `--ref` completa a mesma issue sem criar outra.
"""
import json
import re
import shlex
import subprocess
from pathlib import Path

from repo_identity import identity

from . import issueflow, mirror

_PREFIX = re.compile(r"^(?:feat|fix|docs|chore|refactor|ci|test|style|perf|build)(?:\([^)]*\))?!?:", re.I)
_PROJECT = """query($p:ID!){node(id:$p){... on ProjectV2{title
status:field(name:"Status"){... on ProjectV2SingleSelectField{id options{id name}}}
size:field(name:"Size"){... on ProjectV2SingleSelectField{id options{id name}}}}}}"""
_ISSUE = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){id url title body parent{id}
labels(first:20){nodes{name}}}}}"""
_ADD = """mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c}){item{id
statusValue:fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name}}}}}"""
_CHILD = "mutation($e:ID!,$s:ID!){addSubIssue(input:{issueId:$e,subIssueId:$s}){subIssue{number}}}"
_ERRORS = (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def project_id(repo_dir):
    path = Path(repo_dir) / ".yabook" / "issue-project.json"
    return json.loads(path.read_text(encoding="utf-8")).get("project_id") if path.is_file() else None


def _issue(ref):
    match = issueflow._ISSUE_REF.fullmatch(ref)
    owner, name = match[1].split("/")
    found = (mirror.gh_graphql(_ISSUE, o=owner, r=name, n=int(match[2])).get("repository") or {}).get("issue")
    if not found:
        raise ValueError("Issue não encontrada: " + ref)
    return found


def _option(field, wanted, label):
    names = {mirror._plain(option["name"]): option for option in (field or {}).get("options") or []}
    if mirror._plain(wanted) not in names:
        raise ValueError("O Project não tem a opção %s em %s; use: %s" % (
            wanted, label, ", ".join(option["name"] for option in names.values()) or "nenhuma"))
    return names[mirror._plain(wanted)]


def _parent(store, value):
    """(card, issue) do épico ou história informado por tarefa ou por issue."""
    if not value:
        return None, None
    if issueflow._ISSUE_REF.fullmatch(value):
        return issueflow.find(store, value), value
    task = store.get(value)
    refs = [ref for ref in task["data"].get("issue", []) if issueflow._ISSUE_REF.fullmatch(ref)]
    return task, refs[0] if refs else None


def create(store, cfg, repo_dir, *, title=None, body=None, labels=(), size=None, parent=None, task=None,
           repo=None, project=None, status=None, assignee=None, ref=None, plan=None, register=issueflow.register_issue):
    if size is None:
        raise ValueError("Informe --size de 1 a 5")
    if ref:
        if title or body or labels or assignee:
            raise ValueError("Com --ref a issue já existe: informe só Size, Status, pai e tarefa")
        if not issueflow._ISSUE_REF.fullmatch(ref):
            raise ValueError("Informe --ref como dono/repo#n")
    else:
        title = (title or "").strip()
        if not title or not (body or "").strip():
            raise ValueError("Informe --titulo e --corpo com o arquivo da descrição")
        if _PREFIX.match(title):
            raise ValueError("Use o título sem prefixo de tipo")
        repo = repo or issueflow.repo_of(repo_dir)
        if not repo:
            raise ValueError("Informe --repo dono/nome ou rode num checkout do GitHub; no Gitea, siga git/gitea.md")
    project = project or project_id(repo_dir)
    if not project:
        raise ValueError("Informe --projeto ou grave project_id em .yabook/issue-project.json")
    from .commands import Tasks
    tasks = Tasks(store, cfg)
    origin = store.get(store.resolve(task)) if task else None
    if plan:
        from . import front_choice
        choice = front_choice.check(tasks, plan)
    if origin and not (ref and identity(ref) in map(identity, origin["data"].get("issue", []))) and (
            origin["data"]["tipo"] == "pergunta" or origin["data"].get("issue")
            or tasks.roles().get(origin["data"]["coluna"]) in ("concluido", "arquivado")):
        raise ValueError("A tarefa %s precisa estar aberta e sem issue" % task)
    card, parent_ref = _parent(store, parent)
    try:
        board = mirror.gh_graphql(_PROJECT, p=project).get("node") or {}
        parent_id = _issue(parent_ref)["id"] if parent_ref else None
        current = _issue(ref) if ref else None
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        raise ValueError("Nada foi criado: não foi possível consultar o GitHub (%s)" % error) from error
    size_option = _option(board.get("size"), str(size), "Size")
    if status:
        status_option = _option(board.get("status"), status, "Status")
    else:
        options = (board.get("status") or {}).get("options") or []
        names = labels if not ref else [label["name"] for label in current["labels"]["nodes"]]
        status_option = ("epic" in names and mirror.epic_option(options, None, None)
                         or mirror.status_option(options, "entrada", None, {}))
        if not status_option:
            raise ValueError("O Project não tem coluna de entrada; informe --status")

    if not ref:
        args = ["gh", "issue", "create", "-R", repo, "--title", title, "--body-file", "-"]
        for flag, values in (("--label", labels), ("--assignee", [assignee] if assignee else [])):
            for value in values:
                args += [flag, value]
        try:
            made = subprocess.run(args, input=body, capture_output=True, text=True, encoding="utf-8", timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Confira no GitHub se a issue foi criada antes de repetir: %s" % error) from error
        url = issueflow._ISSUE_URL.search(made.stdout)
        if made.returncode or not url:
            raise ValueError("A issue não foi criada: " + (made.stderr or made.stdout).strip()[:300])
        ref = "%s#%s" % url.groups()

    pending = []

    def attempt(label, action):
        try:
            return action()
        except _ERRORS as error:
            pending.append("%s: %s" % (label, str(error)[:200]))

    def fill():
        item = mirror.gh_graphql(_ADD, p=project, c=current["id"])["addProjectV2ItemById"]["item"]
        placed = (item.get("statusValue") or {}).get("name")
        values = [("Size", board["size"], size_option)]
        if status or not placed:  # Status que já existe só muda a pedido
            values.append(("Status", board["status"], status_option))
        for label, field, option in values:
            done = attempt(label, lambda: mirror.gh_graphql(mirror._MUTATION, p=project, i=item["id"], f=field["id"], v=option["id"]))
            if label == "Status" and done is not None:
                placed = option["name"]
        return placed

    current = current or attempt("Issue", lambda: _issue(ref))
    placed = None
    if current:
        placed = attempt("Project", fill)
        if parent_id and (current.get("parent") or {}).get("id") != parent_id:
            attempt("Sub-issue", lambda: mirror.gh_graphql(_CHILD, e=parent_id, s=current["id"]))
    else:
        pending.append("Project: a issue não pôde ser lida")
    if origin and not origin["data"].get("issue"):
        attempt("Tarefa", lambda: tasks.edit(origin["data"]["id"], dict(issue=[ref])))
    linked = attempt("Card", lambda: register(store, cfg, ref)) or {}
    found = attempt("Card", lambda: issueflow.find(store, ref))
    if found and card and not found["data"].get("pai") and found["data"]["id"] != card["data"]["id"]:
        attempt("Pai do card", lambda: tasks.edit(found["data"]["id"], dict(pai=card["data"]["id"])))
        found = store.get(found["data"]["id"])
    if linked and linked.get("status") != "sincronizado":
        pending.append("Size no card: " + (linked.get("mensagem") or "ainda não confirmado"))
    if found and plan:
        attempt("Plano", lambda: front_choice.place(tasks, found["data"]["id"], choice))
    result = dict(ref=ref, url="https://github.com/%s/issues/%s" % tuple(ref.split("#")), concluido=not pending,
                  size=size, status=placed, pendencias=pending)
    if found:
        result.update(tarefa="@%s" % found["data"]["numero"], pai=found["data"].get("pai"))
        if not found["data"].get("pai"):
            result["aviso"] = "Card sem épico; se houver, indique com task edit %s --pai @N" % result["tarefa"]
        if warning := tasks.plan_warning(found["data"]["id"]):
            result["aviso_plano"] = warning
    if pending:
        options = (("--ref", ref), ("--size", str(size)), ("--pai", parent), ("--tarefa", task), ("--status", status), ("--plano", plan),
                   ("--projeto", project if project != project_id(repo_dir) else None))
        result["completar"] = "task issue criar " + shlex.join(part for pair in options if pair[1] for part in pair)
    return result
