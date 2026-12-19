#!/usr/bin/env python3
"""Confere e remove a worktree e as branches local e remota de uma entrega já integrada (#890, #901).

A prova de entrega é o PR integrado da branch, e não a comparação com a base: depois de um squash, a branch
continua com diferenças contra a base. Na dúvida, a pasta fica, com o motivo. Nunca usa `--force`; a branch
remota só sai se ainda estiver no commit conferido.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from repo_identity import identity

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Pastas que as ferramentas recriam; qualquer outro arquivo ignorado precisa ser conferido antes.
REGENERABLE = {"__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
REMOTE = re.compile(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$")
# Branches que recebem entregas ou publicam o pacote: nunca saem, mesmo como origem de um PR integrado.
PERMANENT = re.compile(r"(main|master|dev|develop|plugins|release)$|release/|release-v?\d")
PR_FIELDS = "number,state,headRefName,headRefOid,baseRefName,isCrossRepository"
PR_LIMIT = 10000
PUSH_BATCH = 50
LIST_LIMIT = 10


def run(*args, timeout=60):
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(args, 1, "", str(error))


def git(folder, *args):
    result = run("git", "-C", str(folder), *args)
    if result.returncode:
        raise ValueError("git %s falhou: %s" % (args[0], (result.stderr or result.stdout).strip()[-300:]))
    return result.stdout


def worktrees(folder):
    """Worktrees do repositório; a primeira é o checkout principal."""
    found = []
    for block in git(folder, "worktree", "list", "--porcelain").strip().split("\n\n"):
        fields = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines())
        found.append(dict(pasta=fields["worktree"], commit=fields.get("HEAD"), travada="locked" in fields,
                          branch=fields.get("branch", "").replace("refs/heads/", "", 1) or None, principal=not found))
    return found


def locate(folder, wanted):
    """Worktree pela pasta ou pela branch; branch sem worktree vale para completar uma limpeza interrompida."""
    path = os.path.realpath(os.path.join(folder, os.path.expanduser(wanted)))
    for item in worktrees(folder):
        if wanted == item["branch"] or path == os.path.realpath(item["pasta"]):
            return item
    commit = run("git", "-C", str(folder), "rev-parse", "--verify", "-q", "refs/heads/" + wanted)
    if commit.returncode:
        raise ValueError("Nenhuma worktree ou branch local corresponde a " + wanted)
    return dict(pasta=None, commit=commit.stdout.strip(), travada=False, branch=wanted, principal=False)


def pending(folder):
    """Arquivos alterados ou novos, e arquivos ignorados que nenhuma ferramenta recria."""
    output = git(folder, "status", "--porcelain", "-z", "--untracked-files=normal", "--ignored", "--no-renames")
    changed, ignored = [], []
    for entry in filter(None, output.split("\0")):
        path = entry[3:]
        if not entry.startswith("!!"):
            changed.append(path)
        elif not REGENERABLE & set(path.rstrip("/").split("/")) and not path.endswith(".pyc"):
            ignored.append(path)
    return changed, ignored


def remote_state(folder):
    """Branch padrão e commits das branches no remoto, lidos agora; None sem acesso."""
    answer = run("git", "-C", str(folder), "ls-remote", "--symref", "origin", "HEAD", "refs/heads/*")
    if answer.returncode:
        return None
    state = dict(padrao=None, branches={})
    for line in answer.stdout.splitlines():
        value, _, ref = line.partition("\t")
        if value.startswith("ref: refs/heads/"):
            state["padrao"] = value[len("ref: refs/heads/"):]
        elif ref.startswith("refs/heads/"):
            state["branches"][ref[len("refs/heads/"):]] = value
    return state


def pull_requests(folder, branch=None):
    """(PRs, None), da branch ou de todo o repositório; (None, motivo) sem como consultar."""
    remote = REMOTE.search(run("git", "-C", str(folder), "remote", "get-url", "origin").stdout.strip())
    if not remote:
        return None, "o remoto não é do GitHub: confira o PR da branch"
    filters = [("--head", branch, "--state", "all"), ("--base", branch, "--state", "open")] if branch else [("--state", "all")]
    found = []
    for chosen in filters:
        answer = run("gh", "pr", "list", "-R", remote[1], *chosen, "--limit", str(PR_LIMIT), "--json", PR_FIELDS, timeout=300)
        try:
            page = json.loads(answer.stdout) if not answer.returncode else None
            if page is None or len(page) >= PR_LIMIT:
                raise ValueError
            found += page
        except (ValueError, TypeError):
            return None, "não foi possível consultar os PRs"
    return found, None


def permanent(branch, default):
    return branch == default or bool(PERMANENT.match(branch))


def delivery(folder, branch, commit, prs, default):
    """(True, PR) se todo commit está num PR integrado; (False, motivo) se não; (None, motivo) sem como saber."""
    based = [pr for pr in prs if pr["state"] == "OPEN" and pr["baseRefName"] == branch]
    if based:
        return False, "o PR #%d, aberto, tem a branch como base" % based[0]["number"]
    own = [pr for pr in prs if not pr["isCrossRepository"] and (pr["headRefName"] == branch or pr["headRefOid"] == commit)]
    opened = [pr for pr in own if pr["state"] == "OPEN"]
    if opened:
        return False, "o PR #%d ainda está aberto" % opened[0]["number"]
    merged = [pr for pr in own if pr["state"] == "MERGED"]
    if not merged:
        return False, "a branch não tem PR integrado"
    # PR integrado em outra branch de trabalho não prova que o conteúdo chegou à principal.
    landed = [pr for pr in merged if permanent(pr["baseRefName"], default)]
    if not landed:
        return False, "o PR #%d foi integrado em %s, não na principal" % (merged[0]["number"], merged[0]["baseRefName"])
    for pr in landed:
        if pr["headRefOid"] == commit:
            return True, pr["number"]
    if run("git", "-C", str(folder), "cat-file", "-e", commit + "^{commit}").returncode:
        run("git", "-C", str(folder), "fetch", "-q", "origin", "refs/heads/" + branch)
    unreadable = False
    for pr in landed:
        head = pr["headRefOid"]
        if run("git", "-C", str(folder), "cat-file", "-e", head + "^{commit}").returncode:
            run("git", "-C", str(folder), "fetch", "-q", "origin", "pull/%d/head" % pr["number"])
        # `cherry` reconhece o mesmo commit refeito por rebase; merge local não aparece nele e impede a limpeza.
        missing = run("git", "-C", str(folder), "cherry", head, commit)
        merges = run("git", "-C", str(folder), "rev-list", "--merges", head + ".." + commit)
        if missing.returncode or merges.returncode:
            unreadable = True
        elif not merges.stdout.strip() and not any(line.startswith("+") for line in missing.stdout.splitlines()):
            return True, pr["number"]
    if unreadable:
        return None, "não foi possível comparar a branch com o PR integrado"
    return False, "há commit fora do PR integrado #%d" % landed[0]["number"]


def delivered(folder, branch, local, remote, prs, default):
    """Confere os commits local e remoto da branch; os dois precisam estar entregues."""
    if permanent(branch, default):
        return False, "é uma branch permanente"
    result = None, "a branch não existe"
    for place, commit in (("local", local), ("remota", remote)):
        if commit and not (place == "remota" and commit == local):
            result = delivery(folder, branch, commit, prs, default)
            if not result[0]:
                return result[0], "branch %s: %s" % (place, result[1])
    return result


def users(folder, proc="/proc"):
    """Programas com a pasta como diretório atual; None quando o sistema não permite conferir."""
    root = Path(proc)
    if not (root / "self").exists():
        return None
    target, found = os.path.realpath(folder), []
    for entry in root.iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            current = os.readlink(entry / "cwd")
            if current == target or current.startswith(target + os.sep):
                found.append("%s (%s)" % ((entry / "comm").read_text(encoding="utf-8", errors="replace").strip(), entry.name))
        except OSError:
            continue  # programa encerrado ou de outro usuário
    return found


def open_tasks():
    from tasks_runtime import capture
    path = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
    return capture.open_store(json.loads(path.read_text(encoding="utf-8")))


def issue_work(folder, branch):
    """Situação da issue da branch nas conversas; None sem Tasks ou sem issue no nome."""
    try:
        from tasks_runtime import issueflow, rounds
        store, cfg = open_tasks()
        ref = issueflow.ref_from_branch(folder, branch)
        return rounds.issue_status(store, ref, machine=cfg.get("machine") or "local") if store and ref else None
    except (ImportError, OSError, ValueError, KeyError):
        return None


def working_issues():
    """Issues com turno aberto em qualquer conversa, lidas uma vez só para conferir muitas branches."""
    try:
        from tasks_runtime import rounds
        store, _ = open_tasks()
        if not store:
            return set()
        cards = {chat["tarefa"] for chat in rounds.chats(store) if chat["estado"] == "trabalhando"}
        return {identity(ref) for task in store.list() if task["data"]["id"] in cards for ref in task["data"].get("issue", [])}
    except (ImportError, OSError, ValueError, KeyError):
        return set()


def busy(work):
    return any(chat["estado"] == "trabalhando" for chat in (work or {}).get("conversas", []))


def inspect(folder, item, reviewed=False, remote=None):
    """Confere tudo o que impede a remoção e junta os motivos. No checkout principal, só a branch sai."""
    remote = remote or remote_state(folder)
    result = dict(pasta=item["pasta"], branch=item["branch"], entregue=None, pode_remover=False, motivos=[])
    reasons = result["motivos"]
    if not item["branch"]:
        reasons.append("a worktree está sem branch")
    if item["travada"]:
        reasons.append("a worktree está travada no Git")
    if item["pasta"] and not Path(item["pasta"]).is_dir():
        reasons.append("a pasta não existe mais; confira com git worktree prune --dry-run")
    elif item["pasta"]:
        changed, ignored = pending(item["pasta"])
        if changed:
            reasons.append("arquivos alterados ou novos: " + ", ".join(changed[:LIST_LIMIT]))
        if ignored and not reviewed and not item["principal"]:
            reasons.append("arquivos ignorados pelo Git a conferir: " + ", ".join(ignored[:LIST_LIMIT]))
        using = users(item["pasta"])
        if using and not item["principal"]:
            reasons.append("programas usando a pasta: " + ", ".join(using[:LIST_LIMIT]))
        result["uso"] = "nao_verificado" if using is None else "em_uso" if using else "livre"
    if item["branch"]:
        prs, failure = pull_requests(folder, item["branch"])
        result["remota"] = (remote or {}).get("branches", {}).get(item["branch"])
        if remote is None:
            failure = failure or "não foi possível consultar a branch remota"
        if failure:
            reasons.append(failure)
        else:
            result["entregue"], detail = delivered(folder, item["branch"], item["commit"], result["remota"], prs, remote["padrao"])
            if result["entregue"]:
                result["pr"] = detail
            else:
                reasons.append(detail)
        work = issue_work(folder, item["branch"])
        result["conversas"] = work or dict(situacao="nao_verificado", motivo="sem Tasks ou sem número de issue na branch")
        if busy(work):
            reasons.append("outra conversa está trabalhando na issue")
    result["pode_remover"] = not reasons
    return result


def private_file(folder, name):
    """Arquivo do YABook dentro do .git comum a todas as worktrees; nunca entra em commit."""
    path = Path(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "yabook" / name
    path.parent.mkdir(exist_ok=True)
    return path


def erase(main, items):
    """Guarda nome e commits, apaga a remota e depois a local. Devolve {branch: motivo} do que ficou."""
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    with private_file(main, "branches-apagadas.jsonl").open("a", encoding="utf-8") as log:
        for item in items:
            log.write(json.dumps(dict(quando=now, **item), ensure_ascii=False) + "\n")
    pushed, errors = [item for item in items if item["remota"]], []
    for start in range(0, len(pushed), PUSH_BATCH):
        batch = pushed[start:start + PUSH_BATCH]
        # O lease recusa, uma a uma, a branch que saiu do commit conferido.
        answer = run("git", "-C", str(main), "push", "origin",
                     *("--force-with-lease=refs/heads/%s:%s" % (item["branch"], item["remota"]) for item in batch),
                     *(":refs/heads/" + item["branch"] for item in batch), timeout=300)
        if answer.returncode:
            errors.append(answer.stderr.strip()[-300:])
    state = remote_state(main) if pushed else dict(branches={})
    kept = {}
    for item in items:
        branch = item["branch"]
        if state is None or branch in state["branches"]:
            kept[branch] = "a branch remota não foi apagada: " + (errors[0] if errors else "não foi possível conferir")
            continue
        run("git", "-C", str(main), "update-ref", "-d", "refs/remotes/origin/" + branch)
        if not item["local"]:
            continue
        # Só apaga a branch se ela ainda está no commit conferido.
        answer = run("git", "-C", str(main), "update-ref", "-d", "refs/heads/" + branch, item["local"])
        if answer.returncode:
            kept[branch] = "a branch local não foi apagada: " + answer.stderr.strip()[-300:]
        else:
            run("git", "-C", str(main), "config", "--remove-section", "branch." + branch)
    return kept


def leave(main, default):
    """Tira o checkout principal da branch entregue e o deixa na principal atualizada."""
    git(main, "fetch", "-q", "origin", default)
    git(main, "switch", "-q", default)
    run("git", "-C", str(main), "merge", "-q", "--ff-only", "origin/" + default)


def clean(folder, wanted, apply=False, reviewed=False):
    main = worktrees(folder)[0]["pasta"]
    item, remote = locate(folder, wanted), remote_state(main)
    result = inspect(main, item, reviewed, remote)
    result["removida"] = False
    if not apply or not result["pode_remover"]:
        return result
    if item["principal"]:
        leave(main, remote["padrao"] or "main")
    elif item["pasta"]:
        git(main, "worktree", "remove", item["pasta"])
    kept = erase(main, [dict(branch=item["branch"], local=item["commit"], remota=result["remota"], pr=result["pr"])])
    result["motivos"] += kept.values()
    result["removida"] = not kept
    return result


def survey(folder):
    """Separa as branches locais e remotas em entregues e mantidas, com o motivo."""
    remote = remote_state(folder)
    prs, failure = pull_requests(folder)
    if remote is None or failure:
        raise ValueError(failure or "não foi possível consultar as branches remotas")
    local = dict(reversed(line.split(" ", 1)) for line in
                 git(folder, "for-each-ref", "--format=%(objectname) %(refname:lstrip=2)", "refs/heads").splitlines())
    folders = {item["branch"]: item["pasta"] for item in worktrees(folder)}
    repo = REMOTE.search(git(folder, "remote", "get-url", "origin").strip())[1]
    working = working_issues()
    ready, kept = [], []
    for branch in sorted(set(local) | set(remote["branches"])):
        item = dict(branch=branch, local=local.get(branch), remota=remote["branches"].get(branch))
        done, detail = delivered(folder, branch, item["local"], item["remota"], prs, remote["padrao"])
        if done and branch in folders:
            done, detail = False, "entregue, mas aberta em %s: use limpar" % folders[branch]
        elif done and identity("%s#%s" % (repo, branch.split("-")[0])) in working:
            done, detail = False, "outra conversa está trabalhando na issue"
        (ready if done else kept).append(dict(item, **(dict(pr=detail) if done else dict(motivo=detail))))
    return ready, kept


def sweep(folder, apply=False):
    """Prévia das branches entregues; com `apply`, apaga só o que a última prévia mostrou e não mudou."""
    main = worktrees(folder)[0]["pasta"]
    preview = private_file(main, "branches-entregues.json")
    if apply and not preview.exists():
        raise ValueError("Rode a prévia antes: entregues, sem --apply")
    ready, kept = survey(main)
    result = dict(locais=sum(bool(item["local"]) for item in ready), remotas=sum(bool(item["remota"]) for item in ready))
    if not apply:
        preview.write_text(json.dumps(ready, ensure_ascii=False, indent=1), encoding="utf-8")
        return dict(result, lista=str(preview), apagar=ready, manter=kept)
    shown = json.loads(preview.read_text(encoding="utf-8"))
    chosen = [item for item in ready if item in shown]
    failed = erase(main, chosen)
    preview.unlink()
    gone = [item for item in chosen if item["branch"] not in failed]
    return dict(locais=sum(bool(item["local"]) for item in gone), remotas=sum(bool(item["remota"]) for item in gone),
                registro=str(private_file(main, "branches-apagadas.jsonl")), falhas=failed,
                fora_da_previa=[item["branch"] for item in ready if item not in shown])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="yabook worktree", description=__doc__.splitlines()[0])
    parser.add_argument("--repo-dir", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("estado", help="Confere todas as worktrees do repositório, sem alterar nada")
    remove = sub.add_parser("limpar", help="Confere uma entrega; com --apply, remove a pasta e as branches local e remota")
    remove.add_argument("alvo", help="Pasta da worktree ou nome da branch")
    remove.add_argument("--apply", action="store_true")
    remove.add_argument("--ignorados-conferidos", action="store_true",
                        help="Use depois de olhar os arquivos ignorados listados e confirmar que podem sair")
    old = sub.add_parser("entregues", help="Lista as branches já entregues; com --apply, apaga as da última prévia")
    old.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "estado":
        items = worktrees(args.repo_dir)
        remote = remote_state(args.repo_dir)
        result = dict(worktrees=[inspect(items[0]["pasta"], item, remote=remote) for item in items[1:]])
    elif args.command == "entregues":
        result = sweep(args.repo_dir, args.apply)
    else:
        result = clean(args.repo_dir, args.alvo, args.apply, args.ignorados_conferidos)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "entregues":
        return 1 if result.get("falhas") else 0
    return 0 if args.command == "estado" or not args.apply or result["removida"] else 1


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    try:
        sys.exit(main())
    except ValueError as error:
        print("yabook worktree: " + str(error), file=sys.stderr)
        sys.exit(1)
