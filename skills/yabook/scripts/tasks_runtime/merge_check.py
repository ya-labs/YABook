"""Conclusão de tarefa com issue: exige PR integrado quando a issue tem branch ou PR.

Consulta no GitHub as branches vinculadas, os PRs que fecham a issue e os PRs
ligados ou que a citam. Regras:
- algum PR integrado (em qualquer base; há repositórios que integram em `dev`): pode concluir;
- sem branch vinculada e sem PR: a issue não passa por código, pode concluir;
- com branch ou PR, mas nenhum integrado: não pode concluir.
Devolve True (pode), False (não pode) ou None (não foi possível consultar).
"""
import json
import re
import subprocess

from . import gitea

_REF = re.compile(r"([^/]+)/([^#]+)#(\d+)")
_QUERY = """query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){
linkedBranches(first:5){totalCount}
closedByPullRequestsReferences(first:20,includeClosedPrs:true){nodes{merged}}
timelineItems(first:50,itemTypes:[CONNECTED_EVENT,CROSS_REFERENCED_EVENT]){nodes{
... on ConnectedEvent{subject{... on PullRequest{merged}}}
... on CrossReferencedEvent{source{... on PullRequest{merged}}}}}}}}"""


def evaluate(issue):
    """Regra aplicada ao resultado da consulta (separada para teste)."""
    prs = [n or {} for n in (issue.get("closedByPullRequestsReferences") or {}).get("nodes") or []]
    for item in (issue.get("timelineItems") or {}).get("nodes") or []:
        pr = ((item or {}).get("subject") or (item or {}).get("source")) or {}
        if "merged" in pr:  # citação por issue (não PR) não conta
            prs.append(pr)
    if any(pr.get("merged") for pr in prs):
        return True
    has_branch = ((issue.get("linkedBranches") or {}).get("totalCount") or 0) > 0
    return not (has_branch or prs)


def can_conclude(ref, timeout=20):
    if target := gitea.parse_issue(ref):
        origin, repository, number = target
        pulls = gitea.issue_pulls(ref, timeout=timeout)
        if pulls is None:
            return None
        if pulls:
            return any(pull.get("merged") for pull in pulls)
        branches = gitea.request(origin, f"/repos/{repository}/branches?limit=50&page=1", timeout=timeout)
        if not isinstance(branches, list):
            return None
        if any(branch.get("name", "").startswith(number + "-") for branch in branches):
            return False
        return True if len(branches) < 50 else None
    match = _REF.fullmatch(ref or "")
    if not match:
        return None
    try:
        result = subprocess.run(["gh", "api", "graphql", "-f", "query=" + _QUERY, "-f", "o=" + match.group(1),
                                 "-f", "r=" + match.group(2), "-F", "n=" + match.group(3)],
                                capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    issue = (((json.loads(result.stdout).get("data") or {}).get("repository") or {}).get("issue")) or {}
    return evaluate(issue) if issue else None


def check_failed(entry):
    """Um check do PR (`statusCheckRollup`) que terminou sem passar."""
    return _state(entry) not in ("SUCCESS", "NEUTRAL", "SKIPPED", "PENDING", "EXPECTED")


def _state(entry):
    return entry.get("state") or (entry.get("conclusion") if entry.get("status") == "COMPLETED" else "PENDING")


def checks(rollup):
    """`verde` só quando todos terminaram e algum passou; None sem teste nenhum."""
    if any(map(check_failed, rollup)):
        return "falhou"
    states = [_state(entry) for entry in rollup]
    if any(state in ("PENDING", "EXPECTED") for state in states):
        return "rodando"
    return "verde" if "SUCCESS" in states else None


def latest(rollup):
    """A execução mais recente de cada check: a cancelada por outra mais nova não conta."""
    found = {}
    run = lambda item: (re.search(r"/actions/runs/(\d+)", item.get("detailsUrl") or "") or [None, None])[1]
    # A que está na fila ainda não tem hora de início, e é a mais nova.
    for entry in sorted(rollup or [], key=lambda item: (checks([item]) == "rodando", item.get("startedAt") or "")):
        key = entry.get("workflowName"), entry.get("name") or entry.get("context")
        same = run(entry) and found.get(key) and run(found[key][0]) == run(entry)  # dois jobs de mesmo nome na mesma execução
        found[key] = [*found[key], entry] if same else [entry]
    return [entry for entries in found.values() for entry in entries]
