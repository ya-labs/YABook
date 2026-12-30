"""Revisão independente do PR: o pedido pronto e o veredito lido das gravações locais dos ajudantes (#1272).

Só vale no repositório com `.yabook/entregar.json` em `{"ligado": true}`; `false`, ou sem o arquivo, nada disto roda.
O veredito é a última linha da mensagem final de um revisor, num formato fixo; frase livre nunca é interpretada.
"""
import datetime
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

import yabook_worktree as worktree
from aviso_entrega import bare

CONFIG = ".yabook/entregar.json"
REVIEWER = "revisor-as-cegas"
APPROVED, REJECTED = "aprovado", "reprovado"
VERDICT = re.compile(r"VEREDITO: (%s|%s) ([0-9a-f]{40})" % (APPROVED, REJECTED))
WRITES = re.compile(r"\bgit\b(?:\s+(?:(?:-[Cc]|--git-dir|--work-tree|--namespace)\s+\S+|--?[\w-]+(?:=\S+)?))*\s+(?:commit|push)(?![\w-])")
INNER = re.compile(r"\b(?:sh|bash|zsh|pwsh|powershell)(?:\.exe)?\s[^\n;|&]*?-\w*c\w*\s+['\"]", re.I)  # o comando vem entre aspas
ELSEWHERE = ("Revisão feita em outro PC ou no Codex não é vista daqui. Para seguir, peça a revisão neste PC com o pedido acima. "
             "Se ela já foi feita e aprovou este commit, junte pelo `gh`, com o ok da pessoa, e registre no corpo do PR quem "
             "revisou, o commit e o motivo")
REQUEST = """Revise o PR #{number} de {repo} no commit {commit}.
Só leitura: sem commit, push, comentário ou merge. Não espere os checks do GitHub.
Aprovado quer dizer que dá para juntar. Termine a resposta com uma destas linhas, sozinha, sem nada depois:
VEREDITO: aprovado {commit}
VEREDITO: reprovado {commit}"""


def _published(repo, ref):
    """O arquivo publicado na referência, lido do GitHub; None só quando ele não existe lá. Outra falha sobe."""
    shown = worktree.run("gh", "api", "-H", "Accept: application/vnd.github.raw",
                         "repos/%s/contents/%s?ref=%s" % (repo, CONFIG, quote(ref, safe="")))
    if shown.returncode and "HTTP 404" not in shown.stderr:
        raise ValueError("não foi possível ler %s em %s: %s" % (CONFIG, ref, (shown.stderr or shown.stdout).strip()[-300:]))
    return None if shown.returncode else shown.stdout


def _committed(folder, ref):
    shown = worktree.run("git", "-C", folder, "show", "%s:%s" % (ref, CONFIG))
    return None if shown.returncode else shown.stdout


def settings(main, folder, repo, base, head):
    """Configuração ligada, ou {}: a da base do PR ou, se ela ainda não tem o arquivo, a do commit entregue.

    A base vem do GitHub: a cópia local pode estar atrás, e a revisão se desligaria sem aviso. Se o GitHub não responde,
    só para quem mostra usar a configuração: o arquivo no commit, na pasta de trabalho ou na cópia local da base."""
    delivered, ref = _committed(main, head), base
    try:
        text = _published(repo, base)
        if text is None:
            ref = head
            missing = worktree.run("git", "-C", main, "cat-file", "-e", head + "^{commit}").returncode
            text = _published(repo, head) if missing else delivered
    except ValueError:
        top = worktree.run("git", "-C", folder, "rev-parse", "--show-toplevel").stdout.strip()
        if delivered is None and _committed(main, "refs/remotes/origin/" + base) is None and not (Path(top or folder) / CONFIG).exists():
            return {}
        raise
    if text is None:
        return {}
    try:
        found = json.loads(text)
        return found if found["ligado"] is True else {}
    except (ValueError, KeyError, TypeError):
        raise ValueError('%s está ilegível em %s; o esperado é {"ligado": true} ou {"ligado": false}' % (CONFIG, ref)) from None


def request(repo, number, commit):
    return ("Peça a revisão agora, sem esperar os checks, a um ajudante `yabook:%s`, com este pedido:\n\n%s\n"
            % (REVIEWER, REQUEST.format(repo=repo, number=number, commit=commit)))


def _texts(content, kind="text"):
    if isinstance(content, str):
        return [content]
    return [part.get(kind) or "" for part in content or [] if isinstance(part, dict) and part.get("type") == kind]


def _read(path, number):
    """Vereditos de uma gravação sobre o PR. `problema` diz por que um aprovado não vale."""
    cited = re.compile(r"(?:\bPR\s*#?|/pull/|#)%d(?!\d)" % number, re.I)
    asked, problem, found = "", "", []
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.split("\n") if "VEREDITO: " in text else ():  # o JSON pode trazer U+2028, que splitlines quebraria
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            message, extra = item.get("message") or {}, item.get("attachment") or {}
            content, author = message.get("content"), item.get("type")
            if author == "user":
                asked += "\n".join(_texts(content)) + "\n"
            elif (extra.get("origin") or {}).get("kind") == "coordinator":  # recado de quem pediu, no meio do trabalho
                asked += "\n".join(_texts(extra.get("prompt"))) + "\n"
            if author != "assistant":
                continue
            calls = [part for part in content if part.get("type") == "tool_use"] if isinstance(content, list) else []
            commands = [str(call["input"].get("command") or "") for call in calls]
            if any(WRITES.search(command if INNER.search(command) else bare(command)) for command in commands):
                problem = "o revisor fez commit ou push"
            final = [call["input"].get("message") for call in calls if call["name"] == "SubagentHandback"]
            if not final and message.get("stop_reason") == "end_turn":
                final = _texts(content)
            lines = "\n".join(map(str, final)).strip().splitlines()
            verdict = VERDICT.fullmatch(lines[-1].strip(" `*")) if lines else None
            if verdict and cited.search(asked) and verdict[2] in asked:
                found.append(dict(quando=str(item.get("timestamp") or ""), resultado=verdict[1], commit=verdict[2]))
        except (ValueError, AttributeError, KeyError, TypeError):
            problem = problem or "a gravação do revisor está corrompida"
    return [dict(item, problema=problem if item["resultado"] == APPROVED else "") for item in found]


def verdicts(number, since):
    """Vereditos dos revisores deste PC sobre o PR, do mais antigo ao mais novo. `since`: a abertura do PR, em ISO."""
    opened = datetime.datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    found = []
    for path in projects.glob("*/*/subagents/*.jsonl"):
        try:
            if path.stat().st_mtime < opened:
                continue
            kind = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8")).get("agentType")
            if str(kind).split(":")[-1] == REVIEWER:
                found += _read(path, number)
        except (OSError, ValueError, AttributeError):
            continue  # sem a ficha não se sabe se é revisor
    return sorted(found, key=lambda item: item["quando"])


def judge(found, commit):
    """("aprovado" | "reprovado" | "", motivo) para o commit: vale o veredito mais novo."""
    same = [item for item in found if item["commit"] == commit]
    valid = [item for item in same if not item["problema"]]
    if valid:
        return valid[-1]["resultado"], "a última revisão do commit %s deu %s" % (commit[:7], valid[-1]["resultado"])
    if same:
        return "", "o aprovado do commit %s não vale: %s" % (commit[:7], same[-1]["problema"])
    if found:
        return "", "a última revisão neste PC é do commit %s e não vale para o %s. %s" % (
            found[-1]["commit"][:7], commit[:7], ELSEWHERE)
    return "", "nenhuma revisão do commit %s foi encontrada neste PC. %s" % (commit[:7], ELSEWHERE)
