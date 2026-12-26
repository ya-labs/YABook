"""Trabalho pronto que falta na branch principal, lido do Git: branch local, enviada ou não, com commits fora dela.

Só lê o repositório (o que o `merge-tree` grava vai para uma pasta temporária) e não depende do que o agente escreveu. Fica de fora a branch já integrada, também por squash, a já juntada a outra,
a que o remoto apagou, o pedaço de um pacote, que o próprio pacote representa, a que tem arquivo sem commit e a que recebeu
commit há pouco: nessas duas o trabalho segue.
"""
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

DAYS = 14
QUIET = 30 * 60
KEEP = 120
FORMAT = "%(refname:short)%00%(objectname)%00%(committerdate:unix)%00%(upstream:track)%00%(worktreepath)%00%(contents:subject)"
_folders = {}  # {pasta: pasta comum do Git ou None}
_last = {}  # {pastas: (horário, resultado)}
_verdicts = {}  # {(repositório, principal, ponta): integrada?}; só muda quando uma das duas muda
_reading = set()  # pastas com a primeira leitura em andamento
_latest = {}  # {(repositório, ponta): último resultado conhecido}, para quando o Git falha
_prints = {}  # {(repositório, commit): impressão da diferença dele, ou None}; um commit não muda


class GitFailure(Exception):
    """O Git não respondeu: não dá para afirmar nada sobre a branch."""


def _run(folder, *args, feed=None, env=None):
    """(código de saída, texto); código None quando o Git não rodou ou passou do tempo."""
    try:
        result = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8",
                                errors="replace", input=feed, stdin=None if feed is not None else subprocess.DEVNULL, timeout=30,
                                env={**os.environ, **env} if env else None, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return result.returncode, result.stdout


def _git(folder, *args):
    code, output = _run(folder, *args)
    return output if code == 0 else None


def _must(folder, *args, feed=None):
    code, output = _run(folder, *args, feed=feed)
    if code != 0:
        raise GitFailure(args[0])
    return output


def _common(folder):
    if folder not in _folders:
        code, found = _run(folder, "rev-parse", "--path-format=absolute", "--git-common-dir") if os.path.isdir(folder) else (None, "")
        if code != 0:  # falha não fica guardada: senão o repositório some até reiniciar
            return None
        _folders[folder] = found.strip()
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


def _patch_ids(common, diff):
    """{commit: impressão do conteúdo} de uma saída de `git log -p` ou de um diff (`git patch-id`)."""
    if not diff.strip():
        return {}
    return {line.split()[1]: line.split()[0] for line in _must(common, "patch-id", "--stable", feed=diff).splitlines()}


def _same_merge(common, main, tip):
    """Juntar a branch na principal não mudaria nada. Os objetos que o Git grava para isso vão para uma pasta temporária."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        code, merged = _run(common, "merge-tree", "--write-tree", main, tip,
                            env=dict(GIT_OBJECT_DIRECTORY=scratch, GIT_ALTERNATE_OBJECT_DIRECTORIES=str(Path(common, "objects"))))
    if code in (1, 128, 129):  # conflito, históricos sem relação ou Git sem `--write-tree`: decide a impressão
        return False
    if code != 0:
        raise GitFailure("merge-tree")
    return merged.strip() == _must(common, "rev-parse", main + "^{tree}").strip()


def _squashed(common, main, tip):
    """Um commit da principal é a diferença inteira da branch: integrada por squash."""
    code, base = _run(common, "merge-base", main, tip)
    if code == 1:
        return False  # sem ancestral em comum
    if code != 0:
        raise GitFailure("merge-base")
    base = base.strip()
    mine = set(_patch_ids(common, _must(common, "diff", "--no-ext-diff", base, tip)).values())
    if not mine:
        return False
    paths = [path for path in _must(common, "diff", "--name-only", "--no-renames", "-z", base, tip).split("\0") if path]
    if sum(map(len, paths)) > 20000:  # não cabe na linha de comando: compara com todos os commits
        paths = []
    # Só os commits que tocam os arquivos da branch podem ser iguais a ela; a diferença de cada um é comparada inteira.
    commits = _must(common, "rev-list", "--no-merges", "--full-history", base + ".." + main, "--", *paths).split()
    new = [commit for commit in commits if (common, commit) not in _prints]
    if new:
        found = _patch_ids(common, _must(common, "log", "-p", "--no-ext-diff", "--no-walk=unsorted", "--format=commit %H", *new))
        _prints.update({(common, commit): found.get(commit) for commit in new})
    return any(_prints[common, commit] in mine for commit in commits)


def _integrated(common, main, head, tip):
    """O conteúdo da branch já está na principal. `head` é o commit dela; None quando o Git falha e nada se sabe."""
    key = common, head, tip
    if key not in _verdicts:
        try:
            _verdicts[key] = _same_merge(common, head, tip) or _squashed(common, head, tip)
        except GitFailure:
            return _latest.get((common, tip))
        _latest[common, tip] = _verdicts[key]
    return _verdicts[key]


def branches(common, now=None):
    """[{nomes, assunto, em}] do repositório, uma entrada por commit final."""
    now = now or time.time()
    main = _main(common)
    if not main:
        return []  # sem remoto, não há principal para comparar
    top = (_git(common, "rev-parse", main) or "").strip()
    rows = [row.split("\0") for row in (_git(common, "for-each-ref", "--sort=-committerdate", "--format=" + FORMAT, "refs/heads") or "").splitlines()]
    # Uma consulta só: todos os commits que a principal não tem, com os pais de cada um.
    parents = {row.split()[0]: row.split()[1:] for row in (_git(common, "rev-list", "--parents", "--branches", "--not", main) or "").splitlines()}
    heads = [dict(nome=row[0], ponta=row[1], em=int(row[2]), sumiu=row[3] == "[gone]", pasta=row[4], assunto=row[5])
             for row in rows if len(row) == 6 and row[1] in parents]
    reach = {head["ponta"]: _reach(parents, head["ponta"]) for head in heads}
    found = {}
    for head in heads:
        if head["sumiu"] or now - head["em"] > DAYS * 86400 or now - head["em"] < QUIET:
            continue
        # A branch antiga já integrada não é um pacote: a continuação dela é entrega nova.
        born = _created(common, head["nome"])  # só o nome parecido não diz que uma saiu da outra
        if any(head["nome"].startswith(other["nome"] + "-") and not other["sumiu"] and born in reach[other["ponta"]]
               and _integrated(common, main, top, other["ponta"]) is False for other in heads):
            continue  # nasceu de um pacote ainda não integrado e leva o nome dele
        # Outra branch com este commit só conta como entrega se não nasceu dele.
        if any(head["ponta"] in reach[other["ponta"]] and head["ponta"] != other["ponta"] and
               (head["ponta"] not in _reach(parents, other["ponta"], True) or _created(common, other["nome"]) != head["ponta"]) for other in heads):
            continue
        if head["pasta"] and _git(head["pasta"], "status", "--porcelain") != "":
            continue
        if _integrated(common, main, top, head["ponta"]) is not False:
            continue  # integrada, ou o Git falhou e ainda não se sabe
        found.setdefault(head["ponta"], dict(nomes=[], assunto=head["assunto"], em=head["em"]))["nomes"].append(head["nome"])
    return list(found.values())


def overview(folders, wait=True):
    """[{repositorio, nomes, assunto, em}] das pastas dadas; guarda por dois minutos, porque a tela consulta muito.

    Com `wait=False`, a primeira leitura também vai para segundo plano e a resposta é None até ela terminar."""
    key = tuple(sorted(set(folders)))
    known = _last.get(key)
    if known and time.monotonic() - known[0] < KEEP:
        return known[1]
    if known:  # a tela não espera o Git: fica o resultado anterior enquanto o novo é lido
        _last[key] = time.monotonic(), known[1]
        threading.Thread(target=_read, args=(key,), daemon=True).start()
        return known[1]
    if wait:
        return _read(key)
    if key not in _reading:
        _reading.add(key)
        threading.Thread(target=_first, args=(key,), daemon=True).start()
    return None


def _first(key):
    try:
        _read(key)
    finally:
        _reading.discard(key)  # se falhou, a próxima consulta tenta de novo


def _read(key):
    commons = sorted({common for common in map(_common, key) if common})
    found = []
    for common in commons:
        folder = Path(common).parent.name
        remote = (_git(common, "remote", "get-url", "origin") or "").strip().rstrip("/").removesuffix(".git")
        names = tuple(filter(None, {folder, remote.replace("\\", "/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]}))
        found += [dict(item, repositorio=folder, repositorios=names) for item in branches(common)]
    _last.clear()
    _last[key] = time.monotonic(), found
    return found
