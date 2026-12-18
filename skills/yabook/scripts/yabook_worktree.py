#!/usr/bin/env python3
"""Confere e remove a worktree e a branch local de uma entrega já integrada (#890).

A prova de entrega é o PR integrado da branch, e não a comparação com a base: depois de um squash, a branch
continua com diferenças contra a base. Na dúvida, a pasta fica, com o motivo. Nunca usa `--force`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Pastas que as ferramentas recriam; qualquer outro arquivo ignorado precisa ser conferido antes.
REGENERABLE = {"__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
REMOTE = re.compile(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$")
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


def delivery(folder, branch, commit):
    """(True, PR) se todo commit local está num PR integrado; (False, motivo) se não; (None, motivo) sem como saber."""
    remote = REMOTE.search(run("git", "-C", str(folder), "remote", "get-url", "origin").stdout.strip())
    if not remote:
        return None, "o remoto não é do GitHub: confira o PR da branch"
    answer = run("gh", "pr", "list", "-R", remote[1], "--head", branch, "--state", "all", "--limit", "50",
                 "--json", "number,state,headRefOid,isCrossRepository")
    try:
        prs = [pr for pr in json.loads(answer.stdout) if not pr["isCrossRepository"]] if not answer.returncode else None
    except (ValueError, KeyError, TypeError):
        prs = None
    if prs is None:
        return None, "não foi possível consultar os PRs da branch"
    opened = [pr for pr in prs if pr["state"] == "OPEN"]
    if opened:
        return False, "o PR #%d ainda está aberto" % opened[0]["number"]
    merged = [pr for pr in prs if pr["state"] == "MERGED"]
    if not merged:
        return False, "a branch não tem PR integrado"
    unreadable = False
    for pr in merged:
        head = pr["headRefOid"]
        if head == commit:
            return True, pr["number"]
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
    return False, "há commit local fora do PR integrado #%d" % merged[0]["number"]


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


def issue_work(folder, branch):
    """Situação da issue da branch nas conversas; None sem Tasks ou sem issue no nome."""
    try:
        from tasks_runtime import capture, issueflow, rounds
        path = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
        store, cfg = capture.open_store(json.loads(path.read_text(encoding="utf-8")))
        ref = issueflow.ref_from_branch(folder, branch)
        return rounds.issue_status(store, ref, machine=cfg.get("machine") or "local") if store and ref else None
    except (ImportError, OSError, ValueError, KeyError):
        return None


def inspect(folder, item, reviewed=False):
    """Confere tudo o que impede a remoção e junta os motivos."""
    result = dict(pasta=item["pasta"], branch=item["branch"], entregue=None, pode_remover=False, motivos=[])
    reasons = result["motivos"]
    if item["principal"]:
        reasons.append("é o checkout principal")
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
        if ignored and not reviewed:
            reasons.append("arquivos ignorados pelo Git a conferir: " + ", ".join(ignored[:LIST_LIMIT]))
        using = users(item["pasta"])
        if using:
            reasons.append("programas usando a pasta: " + ", ".join(using[:LIST_LIMIT]))
        result["uso"] = "nao_verificado" if using is None else "em_uso" if using else "livre"
    if item["branch"] and not item["principal"]:
        result["entregue"], detail = delivery(folder, item["branch"], item["commit"])
        if result["entregue"]:
            result["pr"] = detail
        else:
            reasons.append(detail)
        work = issue_work(folder, item["branch"])
        result["conversas"] = work or dict(situacao="nao_verificado", motivo="sem Tasks ou sem número de issue na branch")
        others = [chat for chat in (work or {}).get("conversas", []) if chat["estado"] == "trabalhando"]
        if others:
            reasons.append("outra conversa está trabalhando na issue")
    result["pode_remover"] = not reasons
    return result


def clean(folder, wanted, apply=False, reviewed=False):
    main = worktrees(folder)[0]["pasta"]
    item = locate(folder, wanted)
    result = inspect(main, item, reviewed)
    result["removida"] = False
    if not apply or not result["pode_remover"]:
        return result
    if item["pasta"]:
        git(main, "worktree", "remove", item["pasta"])
    # Só apaga a branch se ela ainda está no commit conferido.
    git(main, "update-ref", "-d", "refs/heads/" + item["branch"], item["commit"])
    run("git", "-C", str(main), "config", "--remove-section", "branch." + item["branch"])
    result["removida"] = True
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="yabook worktree", description=__doc__.splitlines()[0])
    parser.add_argument("--repo-dir", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("estado", help="Confere todas as worktrees do repositório, sem alterar nada")
    remove = sub.add_parser("limpar", help="Confere uma worktree; com --apply, remove a pasta e a branch local")
    remove.add_argument("alvo", help="Pasta da worktree ou nome da branch")
    remove.add_argument("--apply", action="store_true")
    remove.add_argument("--ignorados-conferidos", action="store_true",
                        help="Use depois de olhar os arquivos ignorados listados e confirmar que podem sair")
    args = parser.parse_args(argv)
    if args.command == "estado":
        items = worktrees(args.repo_dir)
        result = dict(worktrees=[inspect(items[0]["pasta"], item) for item in items[1:]])
    else:
        result = clean(args.repo_dir, args.alvo, args.apply, args.ignorados_conferidos)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if args.command == "estado" or not args.apply or result["removida"] else 1


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    try:
        sys.exit(main())
    except ValueError as error:
        print("yabook worktree: " + str(error), file=sys.stderr)
        sys.exit(1)
