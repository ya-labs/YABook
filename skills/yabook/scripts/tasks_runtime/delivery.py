"""Entrega da task: testa, faz o commit e confere, sem IA.

Só age no card que indica um teste, na subetapa (`subetapas[].teste`) ou na task inteira (`entrega.teste`).
- O commit leva só os arquivos indicados, na branch da task. Outra alteração na pasta interrompe antes do teste:
  ele passaria com um código que o commit não tem.
- Nada aqui faz push, abre PR ou faz merge.
- A conversa fica no computador onde aconteceu; o card guarda só a referência, em `conversas`.
"""
import hashlib
import os
import posixpath
import re
import signal
import subprocess
import tempfile
from pathlib import Path

from . import fronts, substeps
from .precommit_hook import find_terms
from .store import now

TEST_TIMEOUT = 30 * 60
SHOWN = 8  # arquivos citados numa mensagem
MAX_CONVERSATIONS = 20
_PROTECTED = re.compile(r"(main|master|dev|develop|release([/-].*)?)", re.I)
_MESSAGE = re.compile(r"(feat|fix|docs|chore|refactor|ci|test|perf|style|build)(\([^()\s]+\))?!?: \S.*")


# Git -------------------------------------------------------------------------
def _git(cwd, *args, paths=None, lines=None):
    options = {}
    if paths is not None:  # pela entrada: a linha de comando do Windows é curta
        args = ("--literal-pathspecs", *args, "--pathspec-from-file=-", "--pathspec-file-nul")
        options["input"] = "\0".join(paths).encode("utf-8")
    elif lines is not None:
        options["input"] = "\n".join(lines).encode("utf-8")
    else:
        options["stdin"] = subprocess.DEVNULL
    try:
        result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, **options)
    except OSError as error:
        raise ValueError("Não foi possível rodar o Git: %s" % error) from None
    if result.returncode:
        text = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        raise ValueError("git %s falhou: %s" % (next(arg for arg in args if not arg.startswith("--")), text[-600:]))
    return result.stdout.decode("utf-8", "surrogateescape")


def _content(path):
    try:
        if path.is_symlink():
            return os.readlink(path)
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    except OSError:
        return None


class _Place:
    """Pasta, branch, commit e alterações num instante. Igual antes e depois do teste, o testado é o que entra."""

    def __init__(self, folder):
        self.root = Path(_git(folder, "rev-parse", "--show-toplevel").strip())
        self.branch = _git(self.root, "branch", "--show-current").strip()
        self.head = _git(self.root, "rev-parse", "HEAD").strip()
        status = _git(self.root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
        self.changed = {row[3:]: _content(self.root / row[3:]) for row in status.split("\0") if row}

    def same(self, other):
        return (self.branch, self.head, self.changed) == (other.branch, other.head, other.changed)


def protected(branch):
    return _PROTECTED.fullmatch(branch or "") is not None


def _branch_problem(place, task):
    """Por que esta branch não serve para a task, ou None. Sem branch conhecida, vale a atual."""
    expected = (task["data"].get("entrega") or {}).get("branch") or fronts._last(fronts._NOTE_BRANCH, task["body"])
    if not place.branch:
        return "a pasta não está em nenhuma branch"
    if protected(place.branch):
        return "a branch %s é protegida; use a branch da task" % place.branch
    if expected and expected != place.branch:
        return "a pasta está na branch %s, e a da task é %s" % (place.branch, expected)
    return None


def _own_commits(place, data):
    """A branch tem o commit anotado no card ou algum que não está em outra branch, como a do pacote de onde saiu."""
    for item in (data.get("entrega") or {}, *(data.get("subetapas") or [])):
        try:
            if item.get("commit") and _git(place.root, "merge-base", "--is-ancestor", item["commit"], "HEAD") is not None:
                return True
        except ValueError:  # fora desta branch, ou refeito
            pass
    refs = _git(place.root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes").split()
    others = [ref for ref in refs if ref.split("/", 3 if ref.startswith("refs/remotes/") else 2)[-1] != place.branch]
    # Pela entrada: com muitas branches, a linha de comando do Windows não comporta.
    return _git(place.root, "rev-list", "--max-count=1", "--stdin", lines=["HEAD", *("^" + ref for ref in others)]) != ""


# Teste -----------------------------------------------------------------------
def _kill(pid):
    """Encerra o processo e os que ele abriu."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _stop(process):
    _kill(process.pid)
    process.wait()


def _failure(command, cwd):
    """Roda o teste indicado no card. None quando passa; senão, o motivo com o fim da saída."""
    with tempfile.TemporaryFile() as output:  # arquivo, e não pipe: um neto vivo prenderia a leitura
        process = subprocess.Popen(command, shell=True, cwd=cwd, stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        try:
            code = process.wait(TEST_TIMEOUT)
        except subprocess.TimeoutExpired:
            _stop(process)
            return "o teste passou de %d minutos: %s" % (TEST_TIMEOUT // 60, command)
        except BaseException:
            _stop(process)
            raise
        if not code:
            return None
        output.seek(max(output.seek(0, os.SEEK_END) - 4000, 0))
        tail = output.read().decode("utf-8", "replace").splitlines()[-20:]
    return "o teste falhou (saída %d): %s\n%s" % (code, command, "\n".join(tail)[-1500:])


# Commit ----------------------------------------------------------------------
def files(values):
    """Caminhos a partir da raiz do repositório; pasta vale para o que está dentro dela."""
    result = []
    for value in values or ():
        path = posixpath.normpath(str(value).strip().replace("\\", "/"))
        if path in (".", "..") or path.startswith(("/", "../")) or re.match(r"[A-Za-z]:", path) or path.split("/")[0] == ".git":
            raise ValueError("Arquivo inválido: %r; use o caminho a partir da raiz do repositório" % value)
        result.append(path)
    return list(dict.fromkeys(result))


def _some(names):
    names = sorted(names)
    return ", ".join(names[:SHOWN]) + (" e mais %d" % (len(names) - SHOWN) if len(names) > SHOWN else "")


def _message(store, title, given, changed):
    text = " ".join((given or "").split())
    if not text:
        title = re.sub(r"(?<!\w)@(?=\w)", "", " ".join(title.split()))  # `@n` do card viraria menção no GitHub
        kind = "docs" if all(name.lower().endswith(".md") for name in changed) else "feat"
        text = title if _MESSAGE.fullmatch(title) else "%s: %s" % (kind, title if title[1:2].isupper() else title[:1].lower() + title[1:])
    if not _MESSAGE.fullmatch(text):
        raise ValueError("A mensagem do commit segue `tipo: descrição curta`")
    if find_terms(text, store.terms):
        raise ValueError("A mensagem do commit tem termo confidencial; informe outra com --mensagem")
    return text


def commit(store, identifier, folder, *, title, test, paths, message=None):
    """Testa e faz o commit dos arquivos indicados. Sem alteração nenhuma, só testa."""
    task, scope, place = store.get(identifier), files(paths), _Place(folder)
    if problem := _branch_problem(place, task):
        raise ValueError("Commit não feito: " + problem)
    if place.changed and not scope:
        raise ValueError("Informe com --arquivo o que entra no commit. Alterados: " + _some(place.changed))

    def check(state):
        others = [name for name in state.changed if not any(name == path or name.startswith(path + "/") for path in scope)]
        if others:
            raise ValueError("Commit não feito: há alteração fora dos arquivos indicados: %s. "
                             "Se for desta entrega, inclua com --arquivo" % _some(others))

    check(place)
    text = _message(store, title, message, place.changed) if place.changed else None
    if failure := _failure(test, place.root):
        raise ValueError("Commit não feito: " + failure)
    after = _Place(place.root)
    check(after)
    if not place.same(after):
        raise ValueError("Commit não feito: a pasta mudou durante o teste; rode de novo")
    if not place.changed:
        return dict(branch=place.branch, commit=None)
    _git(place.root, "add", "-A", paths=list(place.changed))
    changed = list(_Place(place.root).changed)  # o que se anulou ao preparar, como arquivo criado e apagado, sai da lista
    if not changed:
        return dict(branch=place.branch, commit=None)
    _git(place.root, "commit", "-q", "--only", "-m", text, paths=changed)
    return dict(branch=place.branch, commit=_git(place.root, "rev-parse", "--short=10", "HEAD").strip(), mensagem=text)


# Card ------------------------------------------------------------------------
def tests(data):
    """Testes da entrega: o da task ou, sem ele, os das subetapas."""
    own = (data.get("entrega") or {}).get("teste")
    return [own] if own else list(dict.fromkeys(item["teste"] for item in data.get("subetapas") or [] if item.get("teste")))


def conversation(data, origin, machine):
    """`conversas` do card com a referência desta conversa, a mais recente no fim; o texto dela nunca entra."""
    origin, known = origin or {}, data.get("conversas") or []
    entry = dict(provedor=origin.get("provedor"), conversa=origin.get("conversa"), em=now(), **(dict(maquina=machine) if machine else {}))
    if not substeps.reference(entry):  # sem conversa identificada; o commit já feito não pode falhar por isso
        return {}
    key = (entry["provedor"], entry["conversa"])
    kept = [item for item in known if (item["provedor"], item["conversa"]) != key]
    return dict(conversas=(kept + [entry])[-MAX_CONVERSATIONS:])


def define(tasks, identifier, *, test=None, paths=None, branch=None):
    """Indica o teste, os arquivos ou a branch da task inteira."""
    if not (test or paths or branch):
        raise ValueError("Informe --teste, --arquivo ou --branch")
    if protected(branch):
        raise ValueError("A branch %s é protegida; informe a branch da task" % branch)
    with tasks.store.lock():
        delivery = dict(tasks.store.get(identifier)["data"].get("entrega") or {})
        delivery.update({key: value for key, value in (("teste", test), ("arquivos", files(paths)), ("branch", branch)) if value})
        result = tasks.edit(identifier, dict(entrega=delivery))
    return dict(result, entrega=delivery)


def _single(data):
    """Um commit só para a task: nenhuma subetapa tem teste, então nenhuma faz commit."""
    return not any(item.get("teste") for item in data.get("subetapas") or [])


def _open(data):
    return [str(item["numero"]) for item in data.get("subetapas") or [] if item["estado"] != "feita"]


def close(tasks, identifier, folder, *, message=None, origin=None):
    """Commit único da task, quando o teste dela passa."""
    data = tasks.store.get(identifier)["data"]
    delivery = data.get("entrega") or {}
    if not _single(data):
        raise ValueError("Este card tem subetapas com teste; o commit sai ao marcar cada uma como feita")
    if opened := _open(data):
        raise ValueError("Commit não feito: subetapas abertas: " + ", ".join(opened))
    if not delivery.get("teste"):
        raise ValueError("Informe o teste da task com task entrega definir --teste")
    done = commit(tasks.store, identifier, folder, title=data["titulo"], test=delivery["teste"],
                  paths=delivery.get("arquivos"), message=message)
    with tasks.store.lock():
        data = tasks.store.get(identifier)["data"]
        delivery = dict(data.get("entrega") or {}, branch=done["branch"], **(dict(commit=done["commit"]) if done["commit"] else {}))
        tasks.edit(identifier, dict(conversation(data, origin, tasks.cfg.get("machine")), entrega=delivery),
                   append="Commit %s na branch %s, com o teste passando." % (done["commit"], done["branch"]) if done["commit"] else None)
    return done


def check(store, identifier, folder, *, tested=False):
    """Conferência antes da caixa do coordenador: subetapas, branch ou PR, nada sem commit e testes passando."""
    task, missing = store.get(identifier), []
    data, commands, place = task["data"], tests(task["data"]), _Place(folder)
    pr = fronts._last(fronts._NOTE_PR, task["body"])
    if opened := _open(data):
        missing.append("subetapas abertas: " + ", ".join(opened))
    if problem := _branch_problem(place, task):
        missing.append(problem)
    elif not pr and not _own_commits(place, data):
        missing.append("a branch %s não tem commit próprio nem PR" % place.branch)
    if place.changed:
        missing.append("alterações sem commit: " + _some(place.changed))
    if not commands:
        missing.append("nenhum teste indicado no card")
    if not missing and not tested:
        missing += [failure for command in commands if (failure := _failure(command, place.root))]
        if not missing and not place.same(_Place(place.root)):
            missing.append("a pasta mudou durante o teste; rode de novo")
    return {key: value for key, value in dict(ok=not missing, branch=place.branch, commit=place.head[:10], pr=pr,
                                              testes=commands, faltas=missing).items() if value is not None}


def deliver(tasks, identifier, folder, *, message=None, origin=None):
    """O que roda antes de o card ir para a caixa. None no card sem teste indicado, que segue como sempre."""
    data = tasks.store.get(identifier)["data"]
    if not tests(data):
        return None
    tested = _single(data)
    if tested:
        close(tasks, identifier, folder, message=message, origin=origin)
    result = check(tasks.store, identifier, folder, tested=tested)
    if not result["ok"]:
        raise ValueError("O card não foi para a caixa. A conferência achou: " + "; ".join(result["faltas"]))
    return result
