"""Trabalho pronto que falta na branch principal, lido do Git: branch local, enviada ou não, com commits fora dela.

Só lê, e não depende do que o agente escreveu. Fica de fora a branch já integrada, também por squash, a já juntada a outra,
a que o remoto apagou, o pedaço de um pacote, que o próprio pacote representa, a que tem arquivo sem commit e a que recebeu
commit há pouco: nessas duas o trabalho segue.
"""
import os
import subprocess
import threading
import time
from pathlib import Path

DAYS = 14
QUIET = 30 * 60
KEEP = 120
FORMAT = "%(refname:short)%00%(objectname)%00%(committerdate:unix)%00%(upstream:track)%00%(worktreepath)%00%(contents:subject)"
_folders = {}  # {pasta: pasta comum do Git ou None}
_last = {}  # {pastas: (horário, resultado)}


def _git(folder, *args):
    try:
        result = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8",
                                errors="replace", stdin=subprocess.DEVNULL, timeout=30,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if not result.returncode else None


def _common(folder):
    if folder not in _folders:
        found = _git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir") if os.path.isdir(folder) else None
        _folders[folder] = found.strip() if found else None
    return _folders[folder]


def _created(common, name):
    """Commit em que a branch nasceu, pela primeira linha do histórico dela."""
    try:
        with open(Path(common, "logs/refs/heads", name), encoding="utf-8", errors="replace") as handle:
            return handle.readline().split()[1]
    except (OSError, IndexError):
        return None


def _reach(parents, tip, first=False):
    seen, todo = set(), [tip]
    while todo:
        commit = todo.pop()
        if commit in parents and commit not in seen:
            seen.add(commit)
            todo.extend(parents[commit][:1] if first else parents[commit])
    return seen


def _main(common):
    """Branch principal do remoto (`origin/main`, `origin/dev`...), ou None sem remoto."""
    remotes = sorted((_git(common, "remote") or "").split(), key=lambda name: name != "origin")
    for remote in remotes:
        head = (_git(common, "symbolic-ref", "-q", "refs/remotes/%s/HEAD" % remote) or "").strip()
        if head:
            return head[len("refs/remotes/"):]
        for name in ("main", "master"):
            if _git(common, "rev-parse", "-q", "--verify", "refs/remotes/%s/%s" % (remote, name)):
                return "%s/%s" % (remote, name)
    return None


def _patches(common, *args):
    """Impressão do conteúdo de cada diferença (`git patch-id`), sem escrever no repositório."""
    diff = _git(common, *args)
    if not diff:
        return set()
    try:
        result = subprocess.run(["git", "patch-id", "--stable"], input=diff, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=30, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.split()[0] for line in result.stdout.splitlines()}


def _integrated(common, main, tip):
    """O conteúdo da branch já está na principal: juntar não mudaria nada ou um commit de lá é a diferença inteira dela."""
    tree = (_git(common, "rev-parse", main + "^{tree}") or "").strip()
    if (_git(common, "merge-tree", "--write-tree", main, tip) or "").strip() == tree:
        return True
    base = (_git(common, "merge-base", main, tip) or "").strip()
    mine = _patches(common, "diff", base, tip) if base else set()
    return bool(mine and mine & _patches(common, "log", "-p", "--format=commit %H", base + ".." + main))


def branches(common, now=None):
    """[{nomes, assunto, em}] do repositório, uma entrada por commit final."""
    now = now or time.time()
    main = _main(common)
    if not main:
        return []  # sem remoto, não há principal para comparar
    rows = [row.split("\0") for row in (_git(common, "for-each-ref", "--sort=-committerdate", "--format=" + FORMAT, "refs/heads") or "").splitlines()]
    # Uma consulta só: todos os commits que a principal não tem, com os pais de cada um.
    parents = {row.split()[0]: row.split()[1:] for row in (_git(common, "rev-list", "--parents", "--branches", "--not", main) or "").splitlines()}
    heads = [dict(nome=row[0], ponta=row[1], em=int(row[2]), sumiu=row[3] == "[gone]", pasta=row[4], assunto=row[5])
             for row in rows if len(row) == 6 and row[1] in parents]
    names = {head["nome"] for head in heads}
    reach = {head["ponta"]: _reach(parents, head["ponta"]) for head in heads}
    found = {}
    for head in heads:
        if head["sumiu"] or now - head["em"] > DAYS * 86400 or now - head["em"] < QUIET:
            continue
        if any(head["nome"].startswith(name + "-") for name in names):
            continue  # nasceu de um pacote ainda não integrado e leva o nome dele
        # Outra branch com este commit só conta como entrega se não nasceu dele.
        if any(head["ponta"] in reach[other["ponta"]] and head["ponta"] != other["ponta"] and
               (head["ponta"] not in _reach(parents, other["ponta"], True) or _created(common, other["nome"]) != head["ponta"]) for other in heads):
            continue
        if head["pasta"] and _git(head["pasta"], "status", "--porcelain") != "":
            continue
        if _integrated(common, main, head["ponta"]):
            continue
        found.setdefault(head["ponta"], dict(nomes=[], assunto=head["assunto"], em=head["em"]))["nomes"].append(head["nome"])
    return list(found.values())


def overview(folders):
    """[{repositorio, nomes, assunto, em}] das pastas dadas; guarda por dois minutos, porque a tela consulta muito."""
    key = tuple(sorted(set(folders)))
    known = _last.get(key)
    if known and time.monotonic() - known[0] < KEEP:
        return known[1]
    if known:  # a tela não espera o Git: fica o resultado anterior enquanto o novo é lido
        _last[key] = time.monotonic(), known[1]
        threading.Thread(target=_read, args=(key,), daemon=True).start()
        return known[1]
    return _read(key)


def _read(key):
    commons = sorted({common for common in map(_common, key) if common})
    found = [dict(item, repositorio=Path(common).parent.name) for common in commons for item in branches(common)]
    _last.clear()
    _last[key] = time.monotonic(), found
    return found
