"""Captura pelo hook: cópia antes de `Edit`/`Write`/`apply_patch` e backup de comandos de edição.

Edições por comando (ex.: script que preserva encoding) não informam o alvo de forma confiável.
Para elas o hook compara os metadados dos backups no `PreToolUse` e no `PostToolUse`. O backup traz a versão anterior, então não há cópia extra.

Em repositório Git, qualquer comando de shell também é comparado: o hook tira um retrato do worktree
antes e depois (árvore gravada por um índice temporário, sem tocar no índice real nem no stash) e
registra a versão anterior de cada arquivo que o comando alterou, criou ou removeu.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from chat_title import chat_titles  # noqa: F401  (o hook usa por aqui)
from . import store

STARTED = "diff_command_started"
GIT_SNAPSHOT = "diff_git_snapshot"
GIT_TIMEOUT = 4
GITLINK = "160000"
OBJECTS = "yabook-objetos-"
# Comandos Git que trocam o conteúdo do worktree por decisão da pessoa, não por edição do agente.
GIT_WORKTREE = re.compile(r"\bgit\b[^;&|]*\b(switch|checkout|pull|merge|rebase|reset|stash|cherry-pick|revert|restore|"
                          r"apply|am|clone)\b")


def _git(cwd, *args, env=None, input=None):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=GIT_TIMEOUT, env=env, input=input)


def _contents(top, tree, paths, env):
    """Conteúdo de cada caminho na árvore, com um processo só para todos."""
    paths = [path for path in paths if "\n" not in path]  # a quebra de linha separa os pedidos
    if not paths:
        return {}
    request = "".join("%s:%s\n" % (tree, path) for path in paths).encode("utf-8", "surrogateescape")
    output, found, position = _git(top, "cat-file", "--batch", env=env, input=request).stdout, {}, 0
    for path in paths:
        end = output.find(b"\n", position)
        if end < 0:
            break
        header = output[position:end].rsplit(b" ", 2)
        position = end + 1
        if header[-1] == b"missing":
            continue
        size = int(header[-1])
        found[path] = output[position:position + size]
        position += size + 1
    return found


def _disk_contents(top, objects, env):
    """Conteúdo de {caminho: objeto} como fica no disco, com as quebras de linha que o Git aplicaria."""
    objects = {path: name for path, name in objects.items() if "\n" not in path}
    if not objects:
        return {}
    # O tamanho do cabeçalho é o de antes da conversão: um objeto inexistente depois de cada pedido marca o fim.
    mark = "yabook-" + uuid.uuid4().hex
    request = "".join("%s %s\n%s fim\n" % (name, path, mark) for path, name in objects.items())
    output = _git(top, "cat-file", "--batch", "--filters", env=env,
                  input=request.encode("utf-8", "surrogateescape")).stdout
    answers = output.split(("\n%s missing\n" % mark).encode())[:-1]  # o resto depois da última marca está incompleto
    found = {}
    for path, answer in zip(objects, answers):
        header, separator, content = answer.partition(b"\n")
        if separator:
            found[path] = content
    return found


def _discard(folder):
    """Apaga a pasta de objetos; o Git os grava só para leitura, e o Windows recusa apagar assim."""
    for path in Path(folder).rglob("*"):
        try:
            path.chmod(0o700)
        except OSError:
            pass
    shutil.rmtree(folder, ignore_errors=True)


def _objects_folder():
    """Pasta temporária dos objetos do retrato; as que sobraram de comandos que falharam saem depois de um dia."""
    for old in Path(tempfile.gettempdir()).glob(OBJECTS + "*"):
        try:
            if old.stat().st_mtime < time.time() - 86400:
                _discard(old)
        except OSError:
            continue
    return tempfile.mkdtemp(prefix=OBJECTS)


def _objects_env(folder, real):
    """Grava objetos em `folder` e lê também os do repositório."""
    others = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
    return dict(os.environ, GIT_OBJECT_DIRECTORY=str(folder),
                GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join(filter(None, (str(real), others))))


def _layout(root):
    """(raiz, índice, objetos) lidos do disco no caso simples, sem abrir o Git; None deixa a resposta para ele."""
    if any(os.environ.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                                             "GIT_OBJECT_DIRECTORY")):
        return None
    top, mark = Path(root), Path(root) / ".git"
    try:
        if mark.is_dir():
            folder = common = mark
        else:  # worktree ligada; submódulo não tem `commondir` e fica para o Git
            folder = top / mark.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            common = folder / (folder / "commondir").read_text(encoding="utf-8").strip()
        # `core.worktree` e a configuração por worktree podem levar a raiz para outra pasta.
        simple = "worktree" not in (common / "config").read_text(encoding="utf-8", errors="replace").casefold()
        if simple and (folder / "HEAD").is_file() and (common / "objects").is_dir():
            return top.as_posix(), Path(os.path.abspath(folder / "index")), Path(os.path.abspath(common / "objects"))
    except (OSError, ValueError):
        pass
    return None


def git_snapshot(root, objects=None, known=None):
    """Árvore com o estado atual do worktree (rastreados e novos não ignorados); None fora do Git ou em falha.

    Os objetos vão para `objects`, uma pasta temporária que quem chama apaga: no repositório, ficariam soltos.
    `known` é o retrato anterior do mesmo worktree: os caminhos dele valem, sem perguntar de novo ao Git."""
    created = result = None
    try:
        if known and known.get("indice"):
            top, index, real = known["top"], Path(known["indice"]), Path(known["reais"])
        elif found := _layout(root):
            top, index, real = found
        else:
            found = _git(root, "rev-parse", "--show-toplevel", "--git-path", "index", "--git-path", "objects")
            if found.returncode:
                return None
            top, *paths = found.stdout.decode().splitlines()
            index, real = (Path(os.path.abspath(Path(root) / line)) for line in paths)  # relativos à pasta da consulta
        if objects is None:
            objects = created = _objects_folder()
        with tempfile.TemporaryDirectory() as folder:
            temporary = Path(folder) / "index"
            if index.exists():
                shutil.copy2(index, temporary)  # parte do índice real: o cache de stat deixa o add rápido
            env = dict(_objects_env(objects, real), GIT_INDEX_FILE=str(temporary))
            if _git(top, "-c", "core.compression=0", "add", "-A", env=env).returncode:
                return None
            tree = _git(top, "write-tree", env=env)
        if tree.returncode == 0:
            result = dict(top=top, tree=tree.stdout.decode().strip(), objetos=str(objects), reais=str(real),
                          indice=str(index))
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    finally:
        if created and result is None:
            _discard(created)


def shell_command(cfg, command):
    options = store.settings(cfg)
    return bool(command) and options["enabled"] and options["shell"] and not GIT_WORKTREE.search(command)


def before_shell(cfg, root, command, state):
    if shell_command(cfg, command):
        left = state.pop(GIT_SNAPSHOT, None)  # comando que falhou não passa pelo after_shell
        if left and left.get("objetos"):
            _discard(left["objetos"])
        snapshot = git_snapshot(root)
        if snapshot:
            state[GIT_SNAPSHOT] = snapshot


def _windows_lines(path):
    """O arquivo atual usa CRLF, ou não existe mais para dizer."""
    try:
        return b"\r\n" in path.read_bytes()
    except OSError:
        return True


def after_shell(cfg, root, event, state):
    """Registra a versão anterior dos arquivos que o comando de shell mudou no repositório."""
    before = state.pop(GIT_SNAPSHOT, None)
    if not before or not before.get("objetos"):
        return 0
    try:  # com outro nome, o before_shell de outro agente da mesma sessão não apaga os objetos em uso
        before["objetos"] = str(Path(before["objetos"]).rename(before["objetos"] + "-uso"))
    except OSError:
        return 0  # outro comando já descartou este retrato
    try:
        return _record_changes(cfg, root, event, state, before)
    finally:
        _discard(before["objetos"])


def _record_changes(cfg, root, event, state, before):
    after = git_snapshot(before["top"], before["objetos"], before)
    if not after or after["tree"] == before["tree"]:
        return 0
    env = _objects_env(before["objetos"], before["reais"])
    listing = _git(before["top"], "diff", "--raw", "--no-abbrev", "-z", "--no-renames", before["tree"], after["tree"], env=env)
    fields = listing.stdout.decode("utf-8", "surrogateescape").split("\0")
    changes, objects = [], {}
    for header, rel in zip(fields[0::2], fields[1::2]):
        old_mode, new_mode, old_object, _, status = header.lstrip(":").split(" ")
        if GITLINK not in (old_mode, new_mode):  # worktree ou submódulo dentro do projeto é pasta, não arquivo
            changes.append((status, rel))
            objects[rel] = old_object
    if not changes:
        return 0
    current, _ = session(cfg, root, event, state.get("diff_round"))
    # Versão anterior vem da árvore do retrato; arquivo criado não tem.
    previous = [rel for status, rel in changes if status != "A"]
    contents = _contents(before["top"], before["tree"], previous, env)
    # Com core.autocrlf, a árvore guarda LF: comparado ao arquivo em CRLF, o .patch marcaria todas as linhas.
    windows = [rel for rel in previous if b"\r\n" not in contents.get(rel, b"") and _windows_lines(Path(before["top"]) / rel)]
    contents.update(_disk_contents(before["top"], {rel: objects[rel] for rel in windows}, env))
    pairs = []
    with tempfile.TemporaryDirectory() as folder:
        for number, (status, rel) in enumerate(changes):
            source = None
            if status != "A":
                if rel not in contents:
                    continue  # sem a versão anterior, o registro diria que o arquivo é novo
                source = Path(folder) / str(number)
                source.write_bytes(contents[rel])
            pairs.append((Path(before["top"]) / rel, source))
        return current.record_all(pairs, state.get("diff_round"), origin="shell")


def session(cfg, root, event, round_info=None):
    options = store.settings(cfg)
    current = store.Session(options["base"], root, store.session_key(event), event.get("agent", ""),
                            title=(round_info or {}).get("titulo"))
    if not current.folder.exists():
        store.prune(options["base"], options["retention"], keep=current.folder)
    return current, options


def new_round(prompt, titles=None):
    """Rodada aberta por uma mensagem da pessoa; o trecho ajuda a reconhecê-la na lista."""
    text = re.sub(r"<([\w-]+)[^>]*>.*?</\1>", " ", prompt or "", flags=re.S)
    text = " ".join(text.split())
    titles = titles or {}
    return dict(chave="%.6f" % time.time(), pedido=text[:80] + ("…" if len(text) > 80 else ""),
                titulo=titles.get("custom") or titles.get("ai"))


def is_scratchpad(path):
    for base in {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()}:
        try:
            relative = path.resolve().relative_to(base).as_posix()
        except ValueError:
            continue
        if re.fullmatch(r"claude(?:-\d+)?/s/[^/]+/scratchpad/.+", relative):
            return True
    return False


def before_edit(cfg, root, event, targets, round_info=None):
    """Guarda a versão de cada alvo antes da primeira edição na sessão e na rodada."""
    if not targets or not store.settings(cfg)["enabled"]:
        return 0
    current, _ = session(cfg, root, event, round_info)
    recorded = 0
    for target in targets:
        target = Path(target)
        if target.is_dir() or is_scratchpad(target):
            continue
        source = target if target.exists() else None
        recorded += current.record(target, source)
        current.record_round(round_info, target, source)
    return recorded


def edit_command(cfg, command):
    options = store.settings(cfg)
    return options["enabled"] and any(pattern in command for pattern in options["commands"])


def before_command(cfg, root, command, state):
    if command and edit_command(cfg, command):
        state[STARTED] = {str(path): fingerprint
                          for _, path, fingerprint in backup_files(root, store.settings(cfg)["backups"])}
        return True
    return False


def backup_files(root, rules):
    for rule in rules:
        folder = Path(rule.get("dir", "backup")).expanduser()
        folder = folder if folder.is_absolute() else Path(root) / folder
        origin = Path(rule.get("origin")).expanduser() if rule.get("origin") else folder.parent
        pattern = re.compile(rule.get("pattern") or store.BACKUP_PATTERN)
        for current, _, files in os.walk(folder):
            for name in files:
                match = pattern.search(name)
                if not match:
                    continue
                path = Path(current) / name
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
                rel = path.relative_to(folder).as_posix()[: -len(match.group(0))]
                yield origin / rel, path, [stat.st_ctime_ns, stat.st_mtime_ns, stat.st_ino, stat.st_size]


def after_command(cfg, root, event, state):
    """Registra o backup mais antigo de cada arquivo alterado pelo comando de edição, na sessão e na rodada."""
    previous = state.pop(STARTED, None)
    if not isinstance(previous, dict):
        return 0
    pairs = sorted(
        ((original, path, fingerprint[0])
         for original, path, fingerprint in backup_files(root, store.settings(cfg)["backups"])
         if previous.get(str(path)) != fingerprint),
        key=lambda item: (item[2], item[1]),
    )
    if not pairs:
        return 0
    current, _ = session(cfg, root, event, state.get("diff_round"))
    recorded = 0
    for original, backup, _ in pairs:
        recorded += current.record(original, backup, origin="backup")
        current.record_round(state.get("diff_round"), original, backup, origin="backup")
    return recorded
