"""Regra do commit entregue antes de o agente escrever a mensagem (#939).

O aviso no próprio `git commit` chega tarde: a mensagem já está escrita. O sinal é o `git add`, `git diff` ou
`git status` executado antes. Cada commit deixa uma linha no log local, para decidir se a entrega fica.
"""
import json
import re
from bisect import bisect_left
from pathlib import Path

RULE = "pref-commit-sem-corpo-issue-individual"
LIMIT = 600
RECENT = 600  # segundos: HEAD mais antigo que isso não é o commit deste comando
_HEREDOC = re.compile(r"<<-?[ \t]*\\?(['\"]?)([\w-]+)\1(?=([^\n]*)\n)")
_CLOSING = re.compile(r"^[ \t]*([\w-]+)", re.M)
_GIT = re.compile(r"""(?:^|[;&|(\n])\s*(?:\w+=\S*\s+)*(?:rtk\s+(?:proxy\s+)?)?(git"""
                  r"""(?:\s+-[Cc]\s+(?:"[^"]*"|'[^']*'|\S+)|\s+--?[A-Za-z][\w-]*(?:=\S+)?)*\s+(add|diff|status|commit))(?![\w-])""")
_TRAILER = re.compile(r"^(?:[A-Z][\w-]*-(?:[Bb]y|Session): .+|🤖 Generated with .+)$")


def without_heredocs(text, replacement):
    """Texto sem os heredocs; `replacement(abertura, tamanho)` diz o que entra no lugar. Passa uma vez só pelo texto: `<<`
    sem fim, como em `cout << x`, não faz procurar o resto inteiro de novo."""
    closings, parts, end = {}, [], 0
    if "<<" in text:
        for line in _CLOSING.finditer(text):
            closings.setdefault(line[1], []).append(line)
    for opening in _HEREDOC.finditer(text):
        lines = closings.get(opening[2], [])
        at = bisect_left(lines, opening.end(3), key=lambda line: line.start())
        if opening.start() < end or at == len(lines):
            continue
        parts += [text[end:opening.start()], replacement(opening, lines[at].end() - opening.start())]
        end = lines[at].end()
    return "".join(parts) + text[end:]


def git_commands(command):
    """(subcomando, posição, trecho `git ... subcomando`) dos comandos Git executados; corpo de heredoc é texto, não comando."""
    masked = without_heredocs(command or "", lambda opening, size: " " * size)
    return [(match[2], match.start(1), match[1]) for match in _GIT.finditer(masked)]


def rule(root):
    """Registro vigente da regra, ou None: se ele mudar ou for retirado, a entrega acompanha."""
    try:
        entry = json.loads((Path(root) / "records" / (RULE + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(entry, dict) or not entry.get("content") or entry.get("state", "confirmed") in ("archived", "superseded"):
        return None
    return dict(entry, id=RULE, collection="records", source="own")


def notice(entry):
    text = "Memória YABook, antes do commit (id %s): %s" % (RULE, entry["content"])
    return text if len(text) <= LIMIT else text[:LIMIT - 1].rstrip() + "…"


def describe(log, now):
    """Resumo do último commit a partir de `git log -1 --format=%H%n%ct%n%D%n%B`; nunca devolve o texto dele."""
    lines = (log or "").split("\n")
    if len(lines) < 4 or not lines[1].isdigit() or abs(now - int(lines[1])) > RECENT:
        return None
    if lines[3].startswith("Merge "):  # mensagem gerada pelo Git, não escrita pelo agente
        return None
    body = [line for line in lines[4:] if line.strip() and not _TRAILER.match(line.strip())]
    branch = re.search(r"HEAD -> ([^,]+)", lines[2])
    issue = re.match(r"(\d+)-", branch[1]) if branch else None
    kind = "bypass" if re.search(r"\bbypass\b", "\n".join(body), re.I) else "issue" if issue else "sem_issue"
    return dict(commit=lines[0][:12], corpo=bool(body), tipo=kind, issue=int(issue[1]) if issue else None)


def summary(rows, packages=()):
    """Commits com corpo, com e sem a regra. Pacote, `bypass` e commit sem issue permitem corpo e saem da conta."""
    groups, seen, sessions = {}, set(), set()
    for row in rows:
        if row.get("event") != "CommitCorpo" or row.get("commit") in seen:
            continue
        seen.add(row.get("commit"))
        kind = "pacote" if row.get("issue") in packages else row.get("tipo")
        name = ("com_regra" if row.get("regra") else "sem_regra") if kind == "issue" else "permitido_" + str(kind)
        group = groups.setdefault(name, dict(commits=0, com_corpo=0))
        group["commits"] += 1
        group["com_corpo"] += bool(row.get("corpo"))
        if kind == "issue":
            sessions.add(row.get("sessao"))
    return dict(medida="commits", conversas=len(sessions), **groups)
