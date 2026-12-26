#!/usr/bin/env python3
"""Custo e acerto de primeira de cada entrega (PR integrado), somente leitura.

Custo: cada resposta do Claude vai para o PR da branch em que aconteceu; na branch principal, para o PR
cuja branch ou número (`gh pr merge 12`) o turno citar nos comandos. O que não casa fica sem dono e aparece no total.
Acerto de primeira: um PR posterior reescreveu linhas criadas por este (`git blame`)
ou citou o número dele ao falar em correção. É sugestão.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

WINDOW_HOURS = 168
MIN_LINES = 3  # menos que isto é esbarrão, não refação
MAIN_BRANCHES = {"main", "master", "dev", "HEAD", ""}
GENERIC = re.compile(r"(\.md|plugin\.json|package(-lock)?\.json|CHANGELOG[^/]*)$")
FIX = re.compile(r"(?i)^(fix|hotfix|revert)/|^(corrig|revert|desfaz|refaz|fix|evitar|impedir|ajustar)")
FIELDS = "number,title,headRefName,mergedAt,mergeCommit,body"
FIX_NOTE = re.compile(r"(?i)(corrig|refaz|refeit|revert|desfaz|conserta)[^.\n]{0,60}?(?<![\w/])#(\d+)")
PR_COMMAND = re.compile(r"\bgh pr (?:merge|view|checks|edit|ready|diff) (\d+)\b")


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def run(args, cwd):
    return subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", check=True).stdout


def load_prs(repo, path=None, runner=run):
    text = Path(path).read_text(encoding="utf-8") if path else runner(
        ["gh", "pr", "list", "--state", "merged", "--limit", "1000", "--json", FIELDS], repo)
    rows = [row for row in json.loads(text) if row.get("mergedAt") and row.get("mergeCommit")]
    return sorted(rows, key=lambda row: row["mergedAt"])


# --- acerto de primeira ---------------------------------------------------------------------------

def commit_owners(repo, prs):
    """Commit -> PR que o trouxe. Merge commit traz os commits da branch; squash é o próprio commit."""
    parents = {}
    for line in run(["git", "rev-list", "--all", "--parents"], repo).splitlines():
        sha, *rest = line.split()
        parents[sha] = rest
    owners = {}
    for pr in prs:
        oid = pr["mergeCommit"]["oid"]
        if oid not in parents:
            continue
        owners[oid] = pr["number"]
        if len(parents[oid]) > 1:
            for sha in run(["git", "rev-list", "%s^1..%s" % (oid, oid)], repo).split():
                owners.setdefault(sha, pr["number"])
    return owners, parents


def removed_ranges(diff):
    """Arquivo antigo -> [(início, quantidade)] das linhas que o diff apagou ou trocou."""
    ranges, path, header = defaultdict(list), None, True
    for line in diff.splitlines():
        header = line.startswith("diff --git ") or header and not line.startswith("@@")
        if header and line.startswith("--- "):  # depois do cabeçalho, é uma linha apagada que começa com "-- "
            path = line[6:].rstrip("\t") if line.startswith("--- a/") else None
        elif line.startswith("@@") and path and not GENERIC.search(path):
            match = re.match(r"@@ -(\d+)(?:,(\d+))? ", line)
            count = int(match[2] if match[2] is not None else 1)
            if count:
                ranges[path].append((int(match[1]), count))
    return ranges


def rework(repo, prs, window=WINDOW_HOURS):
    """PR -> [{por, horas, linhas, provavel}] dos PRs posteriores que reescreveram linhas dele."""
    owners, parents = commit_owners(repo, prs)
    by_number = {pr["number"]: pr for pr in prs}
    found = defaultdict(list)
    for later in prs:
        oid = later["mergeCommit"]["oid"]
        if not parents.get(oid) or later["headRefName"] in MAIN_BRANCHES:  # a release só repete o que já entrou
            continue
        base = parents[oid][0]
        diff = run(["git", "-c", "core.quotepath=false", "diff", "-U0", "-M", base, oid], repo)
        lines = Counter()
        for path, ranges in removed_ranges(diff).items():
            args = ["git", "blame", "--porcelain"]
            for start, count in ranges:
                args += ["-L", "%d,+%d" % (start, count)]
            for row in run(args + [base, "--", path], repo).splitlines():
                head = re.match(r"([0-9a-f]{40}) \d+ \d+", row)
                if head and head[1] in owners:
                    lines[owners[head[1]]] += 1
        noted = {int(match[1]) for match in FIX_NOTE.findall("%s\n%s" % (later["title"], later.get("body") or ""))
                 if int(match[1]) in by_number}
        for number in set(lines) | noted:
            total, first = lines[number], by_number[number]
            hours = (when(later["mergedAt"]) - when(first["mergedAt"])).total_seconds() / 3600
            if number != later["number"] and (total >= MIN_LINES or number in noted) and 0 <= hours <= window:
                fix = number in noted or bool(FIX.search(later["headRefName"]) or FIX.search(later["title"]))
                found[number].append(dict(por=later["number"], horas=round(hours, 1), linhas=total, provavel=fix))
    return found


# --- custo ----------------------------------------------------------------------------------------

def session_files(projects, pattern, skip):
    for path in sorted(Path(projects).rglob("*.jsonl")):
        name = path.relative_to(projects).parts[0]
        if re.search(pattern, name, re.I) and not re.search(skip, name, re.I):
            yield path


def turns(path):
    """Turnos do arquivo: (respostas do modelo, texto dos comandos do turno)."""
    answers, commands = [], []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            message = row.get("message") or {}
            content = message.get("content")
            if row.get("type") == "user":
                asked = isinstance(content, str) or any(
                    isinstance(item, dict) and item.get("type") == "text" for item in content or [])
                if asked and not row.get("isMeta") and answers:
                    yield answers, "\n".join(commands)
                    answers, commands = [], []
            elif row.get("type") == "assistant":
                if message.get("usage"):
                    answers.append((message.get("id"), row.get("gitBranch") or "", row.get("timestamp"),
                                    message["usage"]))
                for item in content if isinstance(content, list) else []:
                    if isinstance(item, dict) and item.get("type") == "tool_use":
                        commands.append(json.dumps(item.get("input"), ensure_ascii=False))
    if answers:
        yield answers, "\n".join(commands)


def pick(candidates, at):
    """Entre os PRs da mesma branch, o primeiro integrado depois da resposta (ou o último, até 7 dias)."""
    for pr in candidates:
        if when(pr["mergedAt"]) >= at:
            return pr["number"]
    last = candidates[-1]
    return last["number"] if at - when(last["mergedAt"]) <= timedelta(days=7) else None


def cost(prs, files):
    """PR -> contagens, mais o total e o que ficou sem dono. Cada resposta conta uma vez só."""
    heads = defaultdict(list)
    for pr in prs:
        if pr["headRefName"] not in MAIN_BRANCHES:
            heads[pr["headRefName"]].append(pr)
    names = re.compile(r"(?<![\w-])(%s)(?![\w-])" % "|".join(
        map(re.escape, sorted(heads, key=len, reverse=True)))) if heads else None
    head_of = {pr["number"]: pr["headRefName"] for pr in prs if pr["headRefName"] in heads}
    owned, total, unowned, seen = defaultdict(Counter), Counter(), Counter(), set()
    for path in files:
        for answers, commands in turns(path):
            cited = set(names.findall(commands)) if names else set()
            cited |= {head_of[int(n)] for n in PR_COMMAND.findall(commands) if int(n) in head_of}
            cited = sorted(cited)
            for ident, branch, stamp, usage in answers:
                if ident in seen or not stamp:
                    continue
                seen.add(ident)
                at = when(stamp)
                new = sum(usage.get(key, 0) for key in
                          ("input_tokens", "cache_creation_input_tokens", "output_tokens"))
                amount = dict(novos=new, relidos=usage.get("cache_read_input_tokens", 0), respostas=1)
                total.update(amount)
                how = "branch" if branch in heads else "citada"
                chosen = [branch] if branch in heads else cited if branch in MAIN_BRANCHES else []
                numbers = [n for n in (pick(heads[name], at) for name in chosen) if n]
                if not numbers:
                    unowned.update(amount)
                    continue
                for index, number in enumerate(numbers):
                    # divisão inteira sem perder o resto: a soma dos donos fecha com o total
                    part = {key: value // len(numbers) + (index < value % len(numbers))
                            for key, value in amount.items()}
                    owned[number].update(part)
                    owned[number]["novos_por_" + how] += part["novos"]
    return owned, total, unowned


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="clone com o histórico dos PRs")
    parser.add_argument("--prs", help="JSON já baixado do gh, em vez de consultar")
    parser.add_argument("--conversas", default=str(Path.home() / ".claude" / "projects"))
    parser.add_argument("--projetos", default="handbook|yabook", help="pastas de conversa do repositório")
    parser.add_argument("--fora", default="duelo|fila-dev|comparar|teste|prova|scratchpad|sem-tokens")
    parser.add_argument("--janela", type=int, default=WINDOW_HOURS, help="horas para contar a refação")
    parser.add_argument("--saida", help="grava o JSON por entrega")
    args = parser.parse_args(argv)
    prs = load_prs(args.repo, args.prs)
    again = rework(args.repo, prs, args.janela)
    owned, total, unowned = cost(prs, session_files(args.conversas, args.projetos, args.fora))
    rows = [dict(pr=pr["number"], titulo=pr["title"], integrado=pr["mergedAt"], **owned.get(pr["number"], {}),
                 refeito=again.get(pr["number"], [])) for pr in prs]
    if args.saida:
        Path(args.saida).write_text(json.dumps(dict(entregas=rows, total=total, sem_dono=unowned),
                                               ensure_ascii=False, indent=1), encoding="utf-8")
    print("entregas: %d | com custo: %d" % (len(rows), len(owned)))
    print("tokens novos: %d | sem dono: %d (%d%%)" % (
        total["novos"], unowned["novos"], 100 * unowned["novos"] // max(total["novos"], 1)))
    for hours in (72, args.janela):
        likely = sum(any(i["provavel"] and i["horas"] <= hours for i in row["refeito"]) for row in rows)
        touched = sum(any(i["horas"] <= hours for i in row["refeito"]) for row in rows)
        print("até %d h: provável correção %d | alguma reescrita %d" % (hours, likely, touched))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
