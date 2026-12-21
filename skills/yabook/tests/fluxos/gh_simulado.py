"""`gh` dos fluxos: issues, PRs e Project num arquivo da casa temporária. Nunca usa a rede."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

FILE = Path(os.environ["FLUXO_GITHUB"])
REPO = "org/loja"
URL = "https://github.com/" + REPO


def stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def option(args, *names):
    return next((args[i + 1] for i, part in enumerate(args[:-1]) if part in names), None)


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def closes(body):
    return [int(n) for n in re.findall(r"(?im)^closes:? #(\d+)", body or "")]


def pull(data, number):
    item = data["prs"][str(number)]
    return dict(item, url="%s/pull/%s" % (URL, number), number=int(number))


def issue_pulls(data, number):
    return [pull(data, n) for n, item in data["prs"].items() if int(number) in closes(item["body"])]


def graphql(data, query, values):
    """Só as consultas que o hook faz nos fluxos; qualquer outra falha, como uma consulta sem acesso."""
    number = values.get("n") or values.get("i")
    issue = data["issues"].get(str(number), {})
    if "parent{number}" in query:
        return dict(issue=dict(parent=dict(number=issue["pai"]) if issue.get("pai") else None))
    if "projectItems(first:100)" in query:
        return dict(issue=dict(projectItems=dict(nodes=[dict(project=dict(id="P1"),
                                                             fieldValueByName=dict(name=str(issue.get("size", 2))))])))
    if "pullRequest(number:$n)" in query:
        nodes = [dict(number=n, repository=dict(nameWithOwner=REPO)) for n in closes(data["prs"][str(number)]["body"])]
        return dict(defaultBranchRef=dict(name="main"),
                    pullRequest=dict(baseRefName="main", closingIssuesReferences=dict(nodes=nodes)))
    if "linkedBranches" in query:
        return dict(issue=dict(linkedBranches=dict(totalCount=1), timelineItems=dict(nodes=[]),
                               closedByPullRequestsReferences=dict(nodes=[dict(merged=bool(pr["mergedAt"]))
                                                                          for pr in issue_pulls(data, number)])))
    if "issue(number:$n){closedByPullRequestsReferences" in query:
        return dict(issue=dict(closedByPullRequestsReferences=dict(nodes=issue_pulls(data, number))))
    if aliases := re.findall(r"\bi(\d+):issue\(", query):
        answer = {}
        for n in aliases:
            item = data["issues"].get(n)
            answer["i" + n] = item and dict(state=item["state"], closedByPullRequestsReferences=dict(nodes=issue_pulls(data, n)))
            answer["b" + n] = dict(nodes=[])
        return answer
    return None


def run(args, data):
    kind, action = args[0], args[1] if len(args) > 1 else ""
    if kind == "api" and action == "graphql":
        values = dict(part.split("=", 1) for flag, part in zip(args, args[1:]) if flag in ("-f", "-F"))
        answer = graphql(data, values.pop("query", ""), values)
        return None if answer is None else json.dumps(dict(data=dict(repository=answer)))
    if kind == "issue" and action == "create":
        number = str(data["proximo"])
        data["proximo"] += 1
        data["issues"][number] = dict(title=option(args, "--title", "-t"), body=option(args, "--body", "-b") or "", state="OPEN")
        return "%s/issues/%s" % (URL, number)
    if kind == "issue" and action == "view":
        item = data["issues"].get(args[2])
        return item and json.dumps(dict(id="I_" + args[2], url="%s/issues/%s" % (URL, args[2]), title=item["title"],
                                        body=item["body"], state=item["state"]))
    if kind == "pr" and action == "create":
        number = str(data["proximo"])
        data["proximo"] += 1
        data["prs"][number] = dict(title=option(args, "--title", "-t"), body=option(args, "--body", "-b") or "", state="OPEN",
                                   headRefName=git("branch", "--show-current"), createdAt=stamp(), mergedAt=None)
        return "%s/pull/%s" % (URL, number)
    if kind == "pr" and action == "view":
        return args[2] in data["prs"] and json.dumps(pull(data, args[2])) or None
    if kind == "pr" and action == "merge":
        number = next(part for part in args[2:] if part.isdigit())
        data["prs"][number].update(state="MERGED", mergedAt=stamp())
        for issue in closes(data["prs"][number]["body"]):
            data["issues"][str(issue)]["state"] = "CLOSED"
        return "Merged pull request #" + number
    return None


if __name__ == "__main__":
    lock = FILE.with_suffix(".lock")
    for _ in range(200):  # o segundo plano consulta enquanto a conversa cria issues e PRs
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            break
        except OSError:
            time.sleep(0.05)
    try:
        state = json.loads(FILE.read_text(encoding="utf-8"))
        before = json.dumps(state)
        output = run(sys.argv[1:], state)
        if json.dumps(state) != before:
            FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    finally:
        lock.unlink(missing_ok=True)
    sys.stdout.reconfigure(encoding="utf-8")
    print(output or "")
    sys.exit(0 if output else 1)
