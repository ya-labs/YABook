"""Revisão independente do PR: o pedido pronto e o veredito lido das gravações locais dos ajudantes (#1272).

Só vale no repositório com `.yabook/entregar.json` em `{"ligado": true}`; `false`, ou sem o arquivo, nada disto roda.
A linha do veredito é a de `tasks_runtime/verdict.py`, que a lê; frase livre nunca é interpretada.
"""
import datetime
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

import yabook_worktree as worktree
from aviso_entrega import bare
from repo_identity import identity

CONFIG = ".yabook/entregar.json"
REVIEWER = "revisor-as-cegas"
PASSED, BLOCKED = "passou", "barrou"
WRITES = re.compile(r"\bgit(?:\.exe)?\b(?:\s+(?:(?:-[Cc]|--git-dir|--work-tree|--namespace)\s+\S+|--?[\w-]+(?:=\S+)?))*\s+(?:commit|push)(?![\w-])")
INNER = re.compile(r"\b(?:sh|bash|zsh|pwsh|powershell|cmd)(?:\.exe)?\s[^\n;|&]*?[-/]\w*c\w*\s+['\"]", re.I)  # o comando vem entre aspas
TRIED = re.compile(r"\bVEREDITO\b|\b(?i:veredito)\W+(?i:passou|barrou)\b")  # a linha que quis ser veredito
ELSEWHERE = ("Revisão feita em outro PC ou no Codex não é vista daqui. Para seguir, peça a revisão neste PC com o pedido acima. "
             "Se ela já foi feita e aprovou este commit, junte pelo `gh`, com o ok da pessoa, e registre no corpo do PR quem "
             "revisou, o commit e o motivo")
REQUEST = """Revise o PR {repo}#{number} no commit {commit}.
Só leitura: sem commit, push, comentário ou merge. Não espere os checks do GitHub.
A última linha da resposta é esta, uma vez só, sozinha e sem marcação:
VEREDITO: passou | PR {number} | commit {commit} | barram 0
Se algo impede de juntar, troque `passou` por `barrou` e `0` por quantos apontamentos barram."""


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


def _writes(command, executed):
    return any(WRITES.search(text) for text in (command if INNER.search(command) else bare(command), executed(command)))


def _read(path, title, repo, number):
    """Vereditos de uma gravação sobre o PR, por turno, cada um com os commits a que se refere (nenhum: qualquer um).

    Na dúvida, não libera: o `barrou` vale para o commit que a linha diz, e a linha torta ou contraditória vira `problema`,
    peça a retomada o que pedir. Só o `passou` precisa de um pedido desta gravação que cite o PR e o commit."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if "VEREDITO" not in text and "eredito" not in text:
        return []
    from modelo_sombra import como_terminou
    from tasks_runtime import helper_card, verdict
    turns, times, said, problem, found, asked = helper_card.Turns(como_terminou), {}, {}, "", [], ""
    seen, untied = "", "o pedido ao revisor não cita o PR e o commit"
    for line in filter(str.strip, text.split("\n")):  # o JSON pode trazer U+2028, que splitlines quebraria
        try:
            item = json.loads(line)
            turns.feed(item)
            turn = len(turns.all)
            seen = item.get("timestamp") or seen
            if item.get("type") != "assistant":
                continue
            content = item["message"].get("content")
            parts = [dict(type="text", text=content)] if isinstance(content, str) else content or []
            for part in parts:
                given = part["input"] if part.get("type") == "tool_use" else {}
                handback = "handback" in str(part.get("name")).lower()
                said.setdefault(turn, []).append(str(part.get("text") or handback and given.get("message") or ""))
                # a hora é a da entrega com a linha: recado, anexo e resposta sem ela não renovam um veredito antigo
                delivered = handback or item["message"].get("stop_reason") == "end_turn"
                if TRIED.search(said[turn][-1]) and (turn not in times or delivered and any(
                        map(verdict._TRIED.match, said[turn][-1].split("\n")))):
                    times[turn] = seen
                if _writes(str(given.get("command") or ""), helper_card._executed):
                    problem = "o revisor fez commit ou push"
        except (ValueError, AttributeError, KeyError, TypeError):
            problem = problem or "a gravação do revisor está corrompida"
            said.setdefault(len(turns.all), []).append(line)
            if TRIED.search(line):
                times[len(turns.all)] = seen
    for turn in turns.all:
        request, spoken = turn["pedido"] or "", said.get(turn["turno"], [])
        asked += request + "\n"
        lines = [line for text in spoken for line in verdict._own(text)]
        strict = [match.groups() for match in map(verdict._LINE.fullmatch, lines) if match and int(match[2]) == number]
        places = {place for place, cited in helper_card._keys(title + "\n" + asked) if cited == number} or {helper_card.place_of(turns.folder)}
        if not strict and number not in verdict._pulls(title + "\n" + asked) or identity(repo) not in places and places != {None}:
            continue  # de outro PR
        add = lambda result, commits, reason="": found.append(
            dict(quando=times.get(turn["turno"], ""), resultado=result, commits=commits, problema=reason))
        blocked = {commit for result, _, commit, count in strict if result == BLOCKED and count != "0"}
        read = verdict.read(turn["entregas"].values(), title, asked, turns.folder)
        tried = [line for text in spoken for line in text.split("\n") if TRIED.search(line)]
        if blocked:
            add(BLOCKED, blocked)
        elif read and read["resultado"]:
            if read["resultado"] == PASSED and read["pr_revisado"].endswith("#%d" % number):
                tied = read["commit_revisado"] in asked and number in verdict._pulls(asked)
                add(PASSED, {read["commit_revisado"]}, problem or ("" if tied else untied))
        elif tried:
            exact = verdict.read(turn["entregas"].values(), "", "", turns.folder)  # a linha está certa; o pedido é que não bate
            add(None, set(helper_card._SHA.findall("\n".join([*tried, request]))),
                untied if exact and exact["resultado"] else "a linha do veredito está fora do formato ou é contraditória")
    return found


def verdicts(repo, number, since):
    """Vereditos dos revisores deste PC sobre o PR, do mais antigo ao mais novo. `since`: a abertura do PR, em ISO."""
    opened = datetime.datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    found = []
    for path in projects.glob("*/*/subagents/*.jsonl"):
        try:
            if path.stat().st_mtime < opened:
                continue
            card = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
            if str(card.get("agentType")).split(":")[-1] == REVIEWER:
                found += _read(path, str(card.get("description") or ""), repo, number)
        except ImportError as error:  # plugins separados sem a parte que lê: nunca libera
            raise ValueError("a leitura do veredito não está instalada: %s" % error) from None
        except (OSError, ValueError, AttributeError):
            continue  # sem a ficha não se sabe se é revisor
    return sorted(found, key=lambda item: (item["quando"], (PASSED, None, BLOCKED).index(item["resultado"])))  # no empate, barra


def judge(found, commit):
    """("passou" | "barrou" | "", motivo) para o commit: vale o veredito mais novo. A linha torta não libera, mesmo depois
    de um que passou; o `passou` que não vale é só ignorado."""
    same = [item for item in found if commit in item["commits"] or not item["commits"]]
    valid = [item for item in same if not (item["problema"] and item["resultado"] == PASSED)]
    if valid and valid[-1]["resultado"]:
        return valid[-1]["resultado"], "a última revisão %s o commit %s" % (
            "liberou" if valid[-1]["resultado"] == PASSED else "barrou", commit[:7])
    if same:
        return "", "o veredito do commit %s não vale: %s" % (commit[:7], (valid or same)[-1]["problema"])
    if found:
        return "", "a última revisão neste PC é do commit %s e não vale para o %s. %s" % (
            sorted(found[-1]["commits"])[0][:7], commit[:7], ELSEWHERE)
    return "", "nenhuma revisão do commit %s foi encontrada neste PC. %s" % (commit[:7], ELSEWHERE)
