"""Captura pelo hook: cópia antes de `Edit`/`Write`/`apply_patch` e backup de comandos de edição.

Edições por comando (ex.: script que preserva encoding) não informam o alvo de forma confiável.
Para elas o hook compara os metadados dos backups no `PreToolUse` e no `PostToolUse`. O backup traz a versão anterior, então não há cópia extra.

Em repositório Git, qualquer comando de shell também é comparado: o hook tira um retrato do worktree
antes e depois (um `git add -A` num índice temporário, sem tocar no índice real nem no stash) e
registra a versão anterior de cada arquivo que o comando alterou, criou ou removeu. Índices iguais byte
a byte encerram a comparação, sem abrir o Git de novo.

Cada ação tem uma marca em disco, que guarda o retrato até o registro. A que sobra mostra ao próximo hook o que o
aplicativo cancelou ou o que o Git lento deixou por registrar.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from chat_title import chat_titles  # noqa: F401  (o hook usa por aqui)
from . import process, store

STARTED = "diff_command_started"
# Prazos, em segundos, somadas as chamadas Git. Antes do comando a espera é maior, porque depois não há como recuperar;
# o registro pode esperar o próximo comando. Um hook tem ainda até 8 da raiz do projeto, 3 do estado da sessão e 5 da
# trava do diff: 46 no total, antes dos 60 em que o aplicativo o cancela (hooks.json).
GIT_TIMEOUT = 25  # com o PC cheio, um retrato já levou 19 s; no caso normal, menos de 1 s
RECORD_TIMEOUT = 5
PAUSE = 60  # depois de um registro que falhou, até tentar de novo
STALE = 40  # marca de cópia ou registro mais velha que isto é de hook que não vai concluir
ORPHAN = 900  # comando sem fim avisado: a pessoa o interrompeu
ATTEMPTS = 3
GITLINK = "160000"
OBJECTS = "yabook-objetos-"
# Comandos Git que trocam o conteúdo do worktree por decisão da pessoa, não por edição do agente.
GIT_WORKTREE = re.compile(r"\bgit\b[^;&|]*\b(switch|checkout|pull|merge|rebase|reset|stash|cherry-pick|revert|restore|"
                          r"apply|am|clone)\b")
# Comando único que só lê: sem retrato e sem esperar pelo que ficou pendente.
READ_ONLY = re.compile(r"(?!.*--(?:output|pre))[ \t]*(?:rtk[ \t]+)?(?:ls|dir|pwd|cat|head|tail|wc|grep|rg|git[ \t]+(?:status|log|show|rev-parse))"
                       r"(?:[ \t][^;&|<>`$(){}\r\n]*)?")


class SnapshotFailed(Exception):
    """O projeto está no Git, mas a cópia não saiu. `notice` é o aviso ao agente, uma vez por rodada."""
    result = "erro"
    notice = ("YABook: a cópia antes desta ação falhou; a versão anterior dos arquivos que ela mudar não está guardada. "
              "Pode acontecer de novo nesta rodada, sem outro aviso.")


class Cancelled(SnapshotFailed):
    result = "cancelado"
    notice = ("YABook: o aplicativo cancelou a cópia antes de uma ação; a versão anterior dos arquivos que ela mudou "
              "não está guardada. Pode acontecer de novo nesta rodada, sem outro aviso.")


class Lost(SnapshotFailed):
    result = "perdido"
    notice = ("YABook: a versão anterior dos arquivos mudados por um comando estava guardada e se perdeu antes de entrar no "
              "`$yabook diff`.")


class Postponed(SnapshotFailed):
    notice = ("YABook: a versão anterior dos arquivos que este comando mudou está guardada, mas ainda não entrou no "
              "`$yabook diff`; um dos próximos comandos a registra.")


class Incomplete(SnapshotFailed):
    """O registro saiu, menos os arquivos cuja versão anterior sumiu."""
    result = "perdido"

    def __init__(self, paths):
        super().__init__("%d sem a versão anterior" % len(paths))
        self.paths = paths
        names = ", ".join("`%s`" % " ".join(path.split())[:120] for path in paths[:3])
        more = " e mais %d" % (len(paths) - 3) if len(paths) > 3 else ""
        self.notice = ("YABook: a versão anterior de %s%s se perdeu e não está no `$yabook diff`; a dos outros arquivos que o "
                       "comando mudou está. Pode acontecer de novo nesta rodada, sem outro aviso." % (names, more))


def _git(cwd, *args, env=None, input=None, until=None):
    timeout = GIT_TIMEOUT if until is None else max(0.05, until - time.monotonic())
    # Arquivo em vez de pipe: no Windows, o prazo só valeria quando os processos que o Git abriu fechassem o pipe.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() if input else open(os.devnull, "rb") as source:
        if input:
            source.write(input)
            source.seek(0)
        program, env = process.git(dict(os.environ if env is None else env))
        command = [program, "-C", str(cwd), *args]
        code = process.run(command, stdin=source, stdout=output, timeout=timeout, env=env)
        output.seek(0)
        return subprocess.CompletedProcess(command, code, output.read())


def _checked(result):
    if result.returncode:
        raise RuntimeError("git %s terminou com %d" % (result.args[3], result.returncode))
    return result.stdout


def _contents(top, objects, env, until=None):
    """Conteúdo de {caminho: objeto} como o Git guarda, com um processo só para todos; o objeto que sumiu fica de fora."""
    if not objects:
        return {}
    output = _checked(_git(top, "cat-file", "--batch", env=env, input="\n".join([*objects.values(), ""]).encode(), until=until))
    found, position = {}, 0
    for path in objects:
        end = output.index(b"\n", position)
        header = output[position:end].rsplit(b" ", 2)
        if header[-1] == b"missing":
            position = end + 1
            continue
        position = end + 1 + int(header[-1])
        found[path] = output[end + 1:position]
        position += 1
    return found


def _disk_contents(top, objects, env, until=None):
    """Conteúdo de {caminho: objeto} como fica no disco, com as quebras de linha que o Git aplicaria."""
    objects = {path: name for path, name in objects.items() if "\n" not in path}
    if not objects:
        return {}
    # O tamanho do cabeçalho é o de antes da conversão: um objeto inexistente depois de cada pedido marca o fim.
    mark = "yabook-" + uuid.uuid4().hex
    request = "".join("%s %s\n%s fim\n" % (name, path, mark) for path, name in objects.items())
    output = _git(top, "cat-file", "--batch", "--filters", env=env,
                  input=request.encode("utf-8", "surrogateescape"), until=until).stdout
    answers = output.split(("\n%s missing\n" % mark).encode())[:-1]  # o resto depois da última marca está incompleto
    found = {}
    for path, answer in zip(objects, answers):
        header, separator, content = answer.partition(b"\n")
        if separator:
            found[path] = content
    return found


def _discard(folder):
    """Apaga a pasta de objetos; o Git os grava só para leitura, e o Windows recusa apagar assim."""
    for _ in range(5):
        for path in Path(folder).rglob("*"):
            try:
                path.chmod(0o700)
            except OSError:
                pass
        shutil.rmtree(folder, ignore_errors=True)
        if not Path(folder).exists():
            return
        time.sleep(0.05)  # processo recém-encerrado ainda solta os arquivos


def _clean_leftovers(cfg, marks):
    """Apaga os objetos sem marca há mais de um dia e as marcas de conversas que não voltaram no prazo de guarda.

    Depois do registro e poucos por vez: centenas de uma vez passariam do prazo do hook."""
    now, old = time.time(), []
    for folder in Path(tempfile.gettempdir()).glob(OBJECTS + "*"):
        try:
            if folder.stat().st_mtime < now - 86400:
                old.append(folder)
        except OSError:
            continue
    if not old:
        return
    kept = set()
    for mark in marks.glob("*.json"):
        try:
            if mark.stat().st_mtime < now - store.settings(cfg)["retention"] * 86400:
                mark.unlink()
                continue
        except OSError:
            pass
        kept.add(Path(((_read(mark) or {}).get("retrato") or {}).get("objetos", "")).name)
    for folder in [folder for folder in old if folder.name not in kept][:5]:
        _discard(folder)


def _objects_env(folder, real, *more):
    """Grava objetos em `folder` e lê também os do repositório e os das pastas em `more`."""
    others = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
    return dict(os.environ, GIT_OBJECT_DIRECTORY=str(folder),
                GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join(filter(None, (str(real), *more, others))))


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


def git_snapshot(root, objects=None, known=None, until=None):
    """Índice com o estado atual do worktree (rastreados e novos não ignorados); None fora do Git.

    No Git, sem conseguir até `until`, levanta SnapshotFailed.

    Os objetos vão para `objects`, uma pasta temporária que quem chama apaga: no repositório, ficariam soltos.
    `known` é o retrato anterior do mesmo worktree: os caminhos dele valem, sem perguntar de novo ao Git."""
    created = result = top = None
    until = time.monotonic() + GIT_TIMEOUT if until is None else until
    try:
        if known and known.get("indice"):
            top, index, real = known["top"], Path(known["indice"]), Path(known["reais"])
        elif found := _layout(root):
            top, index, real = found
        else:
            found = _git(root, "rev-parse", "--show-toplevel", "--git-path", "index", "--git-path", "objects",
                         until=until)
            if found.returncode:
                return None
            top, *paths = found.stdout.decode().splitlines()
            index, real = (Path(os.path.abspath(Path(root) / line)) for line in paths)  # relativos à pasta da consulta
        if objects is None:
            objects = created = tempfile.mkdtemp(prefix=OBJECTS)
        # Junto dos objetos: se o hook for encerrado no meio, sai com eles.
        temporary = Path(objects) / ("indice-" + uuid.uuid4().hex)
        if index.exists():
            # Parte do índice real: o cache de stat deixa o add rápido. Do retrato anterior seria mais rápido, mas um arquivo
            # já alterado que mude sem trocar tamanho nem data passaria por igual.
            shutil.copy2(index, temporary)
        env = dict(_objects_env(objects, real), GIT_INDEX_FILE=str(temporary))
        if _git(top, "-c", "core.compression=0", "add", "-A", env=env, until=until).returncode:
            raise SnapshotFailed("git add recusou o worktree")
        result = dict(top=top, arquivo=str(temporary), objetos=str(objects), reais=str(real),
                      indice=str(index))
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        folder = Path(root)
        if top is None and not any((parent / ".git").exists() for parent in (folder, *folder.parents)):
            return None
        late = isinstance(error, subprocess.TimeoutExpired)
        raise SnapshotFailed("Git passou do prazo" if late else type(error).__name__ + ": " + str(error)[:120]) from error
    finally:
        if created and result is None:
            _discard(created)


def shell_command(cfg, command):
    options = store.settings(cfg)
    return bool(command) and options["enabled"] and options["shell"] and not (GIT_WORKTREE.search(command)
                                                                              or READ_ONLY.fullmatch(command))


def begin(mark, **data):
    """Grava a marca da ação; sem retrato, ela diz que a cópia começou."""
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(json.dumps(data), encoding="utf-8")


def _read(mark):
    try:
        return json.loads(mark.read_text(encoding="utf-8"))
    except ValueError:
        return {}  # gravação cortada
    except OSError:
        return None


def finish(mark, data=None):
    """Encerra a ação; falso se outro hook já a encerrou."""
    try:
        mark.unlink()
    except OSError:
        return False
    if data:
        _discard(data["retrato"]["objetos"])
    return True


def unfinished(mark):
    """O que as outras ações desta conversa deixaram: (falhas a avisar, marcas ainda por registrar)."""
    failures, pending, paused, now = [], [], False, time.time()
    for path in mark.parent.glob(mark.name.partition("-")[0] + "-*"):
        try:
            age = now - path.stat().st_mtime
        except OSError:
            continue
        data = _read(path)
        if path == mark or data is None:
            continue
        if not data.get("retrato"):
            if age > STALE and finish(path):
                failures.append(Cancelled("cópia não terminou"))
        elif data.get("pendente") or age > (STALE if data.get("registrando") else ORPHAN):
            if Path(data["retrato"]["objetos"]).is_dir():
                pending.append((path, data))
                paused = paused or data.get("pausa", 0) > now
            elif finish(path):
                failures.append(Lost("objetos do retrato sumiram"))
    return failures, [] if paused else sorted(pending, key=lambda item: item[1]["quando"])


def before_shell(cfg, root, command, state, mark):
    """Tira o retrato antes do comando e o guarda na marca; SnapshotFailed se não conseguir."""
    if not shell_command(cfg, command):
        return None
    late, snapshot = time.monotonic() + STALE, None
    if mark.exists():  # sem o id da ferramenta, o mesmo comando repetido tem a mesma marca
        mark.replace(mark.with_name(mark.stem + "-" + uuid.uuid4().hex[:8] + ".json"))
    try:
        repository = (Path(root) / ".git").exists()
        if repository:
            begin(mark)
        snapshot = git_snapshot(root)
        if snapshot:
            # Hook cancelado pode continuar rodando: o retrato que termina com o comando em curso não é o de antes.
            if (repository and not mark.exists()) or time.monotonic() > late:
                raise SnapshotFailed("retrato terminou depois do prazo")
            begin(mark, quando=time.time(), retrato=snapshot, raiz=str(root), rodada=state.get("diff_round"))
        return snapshot
    except Exception:
        finish(mark)
        if snapshot:
            _discard(snapshot["objetos"])
        raise


def _windows_lines(path):
    """O arquivo atual usa CRLF, ou não existe mais para dizer."""
    try:
        return b"\r\n" in path.read_bytes()
    except OSError:
        return True


def after_shell(cfg, event, mark):
    """Registra a versão anterior dos arquivos que o comando mudou; em falha, ela continua guardada na marca."""
    data = _read(mark)
    if data is None or data.get("pendente"):
        return 0
    if not data.get("retrato"):
        finish(mark)
        raise Cancelled("cópia não terminou")
    if not Path(data["retrato"]["top"]).is_dir():  # o comando removeu o próprio projeto
        finish(mark, data)
        return 0
    if not Path(data["retrato"]["objetos"]).is_dir():
        finish(mark)
        raise Lost("objetos do retrato sumiram")
    data["registrando"] = True
    begin(mark, **data)
    recorded = _settle(cfg, event, mark, data, None, time.monotonic() + RECORD_TIMEOUT)
    _clean_leftovers(cfg, mark.parent)
    return recorded


def postpone(mark):
    """O comando terminou com erro: o próximo comando registra o que ele mudou."""
    data = _read(mark)
    if data and data.get("retrato"):
        begin(mark, **dict(data, pendente=True))


def settle_pending(cfg, event, pending, after):
    """Registra o que ficou pendente, do mais antigo ao mais novo, com o retrato do comando atual se houver."""
    until, lost = time.monotonic() + RECORD_TIMEOUT, []
    for mark, data in pending:
        try:
            _settle(cfg, event, mark, data, after, until)
        except Incomplete as error:  # não atrasa os seguintes
            lost += error.paths
    if lost:
        raise Incomplete(lost)


def _settle(cfg, event, mark, data, after, until):
    before = data["retrato"]
    try:
        if not after or after["top"] != before["top"]:
            after = git_snapshot(before["top"], before["objetos"], before, until)
        recorded = _record_changes(cfg, event, data, after, until)
    except Incomplete:  # tentar de novo não traz o objeto de volta, e o resto já está registrado
        finish(mark, data)
        raise
    except Exception as error:
        # Demora, trava e retrato recusado passam; outro erro que se repete não pode ficar para sempre.
        if not isinstance(error, (SnapshotFailed, subprocess.TimeoutExpired, BlockingIOError)):
            data["erros"] = data.get("erros", 0) + 1
        reason = type(error).__name__ + ": " + str(error)[:120]
        if data.get("erros", 0) >= ATTEMPTS and finish(mark, data):
            raise Lost(reason) from error
        if mark.exists():  # sem ela, outro hook já registrou
            begin(mark, **dict(data, pendente=True, pausa=time.time() + PAUSE))
        raise Postponed(reason) from error
    finish(mark, data)
    return recorded


def _index(snapshot):
    """Conteúdo do índice do retrato; None no retrato de uma versão anterior, que só tem a árvore."""
    if not snapshot.get("arquivo"):
        return None
    path = Path(snapshot["arquivo"])
    return path.read_bytes() if path.exists() else b""


def _files(snapshot, env, until):
    """{caminho: (modo, objeto)} do retrato."""
    if snapshot.get("arquivo"):
        args, env = ("ls-files", "--stage", "-z"), dict(env, GIT_INDEX_FILE=snapshot["arquivo"])
    else:
        args = ("ls-tree", "-r", "-z", "--full-tree", snapshot["tree"])
    listing = _checked(_git(snapshot["top"], *args, env=env, until=until)).decode("utf-8", "surrogateescape")
    found = {}
    for line in listing.split("\0")[:-1]:
        header, _, path = line.partition("\t")
        fields = header.split(" ")
        found[path] = fields[0], fields[1 if snapshot.get("arquivo") else 2]
    return found


def _record_changes(cfg, event, data, after, until):
    """Compara o retrato da marca com `after` e guarda as versões anteriores na rodada em que o comando rodou."""
    before = data["retrato"]
    if _index(after) == _index(before):
        return 0
    env = _objects_env(before["objetos"], before["reais"], after["objetos"])
    old, new = _files(before, env, until), _files(after, env, until)
    # Worktree ou submódulo dentro do projeto é pasta, não arquivo.
    changes = [path for path in sorted({*old, *new}) if old.get(path) != new.get(path)
               and GITLINK not in (old.get(path, " ")[0], new.get(path, " ")[0])]
    if not changes:
        return 0
    current, options = session(cfg, data["raiz"], event, data["rodada"])
    objects = {path: old[path][1] for path in changes if path in old}  # arquivo criado não tem versão anterior
    # Com core.autocrlf, o Git guarda LF: comparado ao arquivo em CRLF, o .patch marcaria todas as linhas.
    windows = {path: name for path, name in objects.items() if _windows_lines(Path(before["top"]) / path)}
    contents = _disk_contents(before["top"], windows, env, until)
    contents.update(_contents(before["top"], {path: name for path, name in objects.items() if path not in contents}, env, until))
    pairs = []
    with tempfile.TemporaryDirectory(dir=before["objetos"]) as folder:
        for number, rel in enumerate(changes):
            if rel in objects and rel not in contents:
                continue  # sem a versão anterior, o registro diria que o arquivo é novo
            source = None
            if rel in objects:
                source = Path(folder) / str(number)
                source.write_bytes(contents[rel])
            pairs.append((Path(before["top"]) / rel, source))
        recorded = current.record_all(pairs, data["rodada"], origin="shell", since=data["quando"])
    _prune(current, options)
    if lost := [rel for rel in objects if rel not in contents]:
        raise Incomplete(lost)
    return recorded


def session(cfg, root, event, round_info=None):
    options = store.settings(cfg)
    current = store.Session(options["base"], root, store.session_key(event), event.get("agent", ""),
                            title=(round_info or {}).get("titulo"))
    current.fresh = not current.folder.exists()
    return current, options


def _prune(current, options):
    """Sessões vencidas saem quando uma nova começa, só depois de a cópia estar guardada."""
    if current.fresh:
        try:
            store.prune(options["base"], options["retention"], keep=current.folder)
        except OSError:
            pass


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
    current, options = session(cfg, root, event, round_info)
    recorded, failure = 0, None
    for target in targets:
        try:  # um alvo que falha não tira a cópia dos outros
            target = Path(target)
            if target.is_dir() or is_scratchpad(target):
                continue
            source = target if target.exists() else None
            recorded += current.record_all([(target, source)], round_info)
        except Exception as error:
            failure = failure or error
    if failure:
        raise failure
    _prune(current, options)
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
    current, options = session(cfg, root, event, state.get("diff_round"))
    recorded = 0
    for original, backup, _ in pairs:
        recorded += current.record(original, backup, origin="backup")
        current.record_round(state.get("diff_round"), original, backup, origin="backup")
    _prune(current, options)
    return recorded
