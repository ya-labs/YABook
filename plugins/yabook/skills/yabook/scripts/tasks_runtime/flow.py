"""Aderência ao fluxo issue → branch → commit → PR → merge, a partir dos PRs integrados no GitHub.

`refresh` consulta o GitHub (só no `--atualizar` das métricas, nunca no hook) e guarda um retrato
incremental em `metricas/fluxo.json` no Tasks, só com números e marcas: nenhum título ou mensagem.
`summarize` lê o retrato e os cards para contar entregas com o fluxo completo e os passos pulados.
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from repo_identity import identity

from .store import atomic_write

FIRST_DAYS = 30
KEEP_DAYS = 120
STEPS = ("pr_sem_issue", "issue_sem_size", "issue_sem_card", "branch_sem_issue", "merge_fora_do_padrao")
LABELS = dict(pr_sem_issue="PR sem issue", issue_sem_size="issue sem Size", issue_sem_card="issue sem card",
              branch_sem_issue="branch sem o número da issue", merge_fora_do_padrao="merge fora do padrão",
              commit_direto="commit direto na branch principal")

_PRS = """query($q:String!,$after:String){search(query:$q,type:ISSUE,first:100,after:$after){
pageInfo{hasNextPage endCursor} nodes{... on PullRequest{number headRefName mergedAt
mergeCommit{message parents{totalCount}}
closingIssuesReferences(first:5){nodes{number repository{nameWithOwner}
projectItems(first:10){nodes{fieldValueByName(name:"Size"){... on ProjectV2ItemFieldSingleSelectValue{name}}}}}}}}}}"""
_COMMITS = """query($o:String!,$r:String!,$since:GitTimestamp!,$after:String){repository(owner:$o,name:$r){nameWithOwner
defaultBranchRef{target{... on Commit{history(since:$since,first:100,after:$after){pageInfo{hasNextPage endCursor}
nodes{oid committedDate associatedPullRequests(first:1){totalCount}}}}}}}}"""


def _path(root):
    return Path(root) / "metricas" / "fluxo.json"


def load(root):
    try:
        return json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(repos={})


def repositories(snapshot):
    """Retrato por repositório na forma de comparação: o mesmo PR gravado nos dois endereços conta uma vez."""
    result = {}
    for name, repo in (snapshot.get("repos") or {}).items():
        group = result.setdefault(identity(name), dict(prs={}, diretos={}, consultado=None))
        group["prs"].update((row["numero"], row) for row in repo.get("prs") or [])
        group["diretos"].update((row["oid"], row) for row in repo.get("diretos") or [])
        group["consultado"] = max(filter(None, (group["consultado"], repo.get("consultado"))), default=None)
    return {name: dict(group, prs=list(group["prs"].values()), diretos=list(group["diretos"].values()))
            for name, group in result.items()}


def merge(ours, theirs):
    """Une os retratos de duas máquinas sem perder nem repetir PR ou commit.

    Fica a consulta mais antiga: a próxima busca recomeça dela e não deixa período sem consultar."""
    repos = {}
    for snapshot in (ours, theirs):
        for name, repo in (snapshot.get("repos") or {}).items():
            repos.setdefault(identity(name), []).append((name, repo))
    result = {}
    for entries in repos.values():
        dates = [repo["consultado"] for _, repo in entries if repo.get("consultado")]
        prs, commits = {}, {}
        for _, repo in sorted(entries, key=lambda entry: entry[1].get("consultado") or ""):  # vale a leitura mais nova
            prs.update((row["numero"], row) for row in repo.get("prs") or [])
            commits.update((row["oid"], row) for row in repo.get("diretos") or [])
        result[entries[0][0]] = dict(dict(consultado=min(dates)) if dates else {},
                                     prs=sorted(prs.values(), key=lambda row: row["numero"]),
                                     diretos=sorted(commits.values(), key=lambda row: (row["data"], row["oid"])))
    updated = max(filter(None, (ours.get("atualizado"), theirs.get("atualizado"))), default=None)
    return dict(dict(ours, repos=result), **(dict(atualizado=updated) if updated else {}))


def _graphql(query, **variables):
    args = ["gh", "api", "graphql", "-f", "query=" + query]
    for key, value in variables.items():
        if value is not None:
            args += ["-f", "%s=%s" % (key, value)]
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=60)
    if result.returncode:
        raise OSError((result.stderr or "gh falhou").strip()[:200])
    data = json.loads(result.stdout)
    if data.get("errors"):
        raise OSError(str(data["errors"])[:200])
    return data["data"]


def _pages(fetch):
    after = None
    while True:
        page = fetch(after)
        yield from page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def _pr_row(node):
    """Marcas de um PR integrado: issues fechadas, Size, branch com o número da issue e merge pelo padrão."""
    issues = [dict(ref="%s#%d" % (item["repository"]["nameWithOwner"], item["number"]),
                   size=any((p.get("fieldValueByName") or {}).get("name") for p in item["projectItems"]["nodes"]))
              for item in node["closingIssuesReferences"]["nodes"]]
    numbers = [ref["ref"].split("#")[1] for ref in issues]
    commit = node.get("mergeCommit") or {}
    first_line = (commit.get("message") or "").split("\n", 1)[0]
    parents = (commit.get("parents") or {}).get("totalCount", 1)
    # Squash com `Título (#PR)` ou merge commit de PR de pacote.
    standard = first_line.rstrip().endswith("(#%d)" % node["number"]) if parents == 1 else parents == 2
    return dict(numero=node["number"], mergeado=node["mergedAt"][:10], issues=[i["ref"] for i in issues],
                size=bool(issues) and all(i["size"] for i in issues),
                branch=any(re.match(r"%s(?:-|$)" % n, node["headRefName"] or "") for n in numbers),
                merge=standard)


def _repos(store, days):
    """Repositórios das issues dos cards mexidos no período: é onde o fluxo da pessoa acontece."""
    since = (date.today() - timedelta(days=days)).isoformat()
    repos = {}
    for item in store.list():
        task = item["data"]
        if str(task.get("atualizada") or "")[:10] >= since:
            for ref in task.get("issue") or []:
                if "#" in str(ref):
                    repo = str(ref).split("#")[0]
                    repos.setdefault(identity(repo), repo)
    return sorted(repos.values())


def refresh(store, days=FIRST_DAYS, query=_graphql, today=None):
    """Atualiza o retrato desde a última consulta (ou `days` na primeira), mantendo `KEEP_DAYS` dias."""
    today = today or date.today()
    snapshot, before = load(store.root), load(store.root)
    repos, errors, queried = snapshot.setdefault("repos", {}), {}, set()
    for repo in _repos(store, days):
        owner, name = repo.split("/")
        saved = next((key for key in repos if identity(key) == identity(repo)), repo)  # continua o retrato já gravado
        current = repos.setdefault(saved, dict(prs=[], diretos=[]))
        last = current.get("consultado")
        since = (date.fromisoformat(last) - timedelta(days=1)) if last else today - timedelta(days=days)
        try:
            stamp = datetime.combine(since, datetime.min.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            address = repo

            def history(after):
                nonlocal address
                found = query(_COMMITS, o=owner, r=name, since=stamp, after=after)["repository"]
                address = found.get("nameWithOwner") or repo
                return found["defaultBranchRef"]["target"]["history"]
            direct = [dict(oid=node["oid"][:10], data=node["committedDate"][:10]) for node in _pages(history)
                      if not node["associatedPullRequests"]["totalCount"]]
            # A busca não segue o redirecionamento do repositório transferido: usa o endereço atual.
            search = "repo:%s is:pr is:merged merged:>=%s" % (address, since.isoformat())
            prs = [_pr_row(node) for node in _pages(lambda after: query(_PRS, q=search, after=after)["search"]) if node]
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            errors[repo] = str(exc)[:200]
            continue
        keep = (today - timedelta(days=KEEP_DAYS)).isoformat()
        merged = {row["numero"]: row for row in current["prs"] + prs if row["mergeado"] >= keep}
        commits = {row["oid"]: row for row in current["diretos"] + direct if row["data"] >= keep}
        repos[saved] = dict(consultado=today.isoformat(), prs=sorted(merged.values(), key=lambda r: r["numero"]),
                           diretos=sorted(commits.values(), key=lambda r: r["data"]))
        queried.add(identity(saved))
    snapshot["atualizado"] = today.isoformat()
    path = _path(store.root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with store.lock():
        received = load(store.root)
        if received != before:  # a sincronização trouxe o retrato da outra máquina durante a consulta
            snapshot = merge(snapshot, received)
            for name, repo in snapshot["repos"].items():
                if identity(name) in queried:
                    repo["consultado"] = today.isoformat()
        atomic_write(path, json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n")
    return dict(repos=sorted(snapshot["repos"]), erros=errors)


def _cards(store):
    return {identity(ref) for item in store.list() for ref in item["data"].get("issue") or []}


def non_delivery_issues(store):
    """Issues cujas tarefas registram encerramento sem entrega."""
    cards = store.list()
    delivery, other = set(), set()
    for item in cards:
        data = item["data"]
        refs = other if data.get("motivo_conclusao", "entregue") != "entregue" else delivery
        refs.update(identity(ref) for ref in data.get("issue") or [])
    return other - delivery


def summarize(store, days=7, bypass=0, today=None):
    """Entregas do período com o fluxo completo e os passos pulados por tipo; bypass conta à parte."""
    snapshot = load(store.root)
    if not snapshot.get("repos"):
        return None
    since = ((today or date.today()) - timedelta(days=days)).isoformat()
    cards = _cards(store)
    non_delivery = non_delivery_issues(store)
    skipped = dict.fromkeys(STEPS + ("commit_direto",), 0)
    total = complete = 0
    for repo in repositories(snapshot).values():
        for row in repo.get("prs") or []:
            if row["mergeado"] < since or (row["issues"] and all(identity(ref) in non_delivery for ref in row["issues"])):
                continue
            total += 1
            misses = []
            if not row["issues"]:
                misses.append("pr_sem_issue")
            else:
                if not row["size"]:
                    misses.append("issue_sem_size")
                if not all(identity(ref) in cards for ref in row["issues"]):
                    misses.append("issue_sem_card")
                if not row["branch"]:
                    misses.append("branch_sem_issue")
            if not row["merge"]:
                misses.append("merge_fora_do_padrao")
            for kind in misses:
                skipped[kind] += 1
            complete += not misses
        skipped["commit_direto"] += sum(1 for row in repo.get("diretos") or [] if row["data"] >= since)
    return dict(entregas=total, completas=complete, completas_pct=round(complete / total, 2) if total else None,
                pulados=[dict(nome=LABELS[kind], total=count) for kind, count in skipped.items() if count],
                bypass=bypass, atualizado=snapshot.get("atualizado"))
