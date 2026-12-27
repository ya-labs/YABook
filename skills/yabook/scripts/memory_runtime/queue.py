"""Fila de aprendizado: o sandbox do agente enfileira; o hook, fora dele, aplica pela mesma validação."""
import contextlib
import getpass
import json
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .core import digest, same_path

POSIX = hasattr(os, "getuid")


def queue_dir():
    if "YABOOK_QUEUE" in os.environ:
        return Path(os.environ["YABOOK_QUEUE"])
    if POSIX:
        # /tmp fixo: o TMPDIR do sandbox pode diferir do ambiente do hook.
        return Path("/tmp/yabook-queue-%d" % os.getuid())
    # Windows não tem /tmp nem uid; o TEMP do perfil já é restrito ao usuário pela ACL.
    return Path(tempfile.gettempdir()) / ("yabook-queue-" + getpass.getuser())


def _private(path):
    """Fila compartilha /tmp: só diretório/arquivo próprio, sem link e sem acesso de terceiros."""
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("Fila de aprendizado com dono ou permissão inválidos: " + str(path))
    # No Windows os bits de modo não refletem a ACL e não há uid; vale o isolamento do TEMP do perfil.
    if POSIX and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("Fila de aprendizado com dono ou permissão inválidos: " + str(path))


def enqueue(root, payload, actor, config_path, workspace):
    directory = queue_dir()
    directory.mkdir(mode=0o700, exist_ok=True)
    _private(directory)
    item = dict(memory_root=str(Path(root).resolve()), config=str(Path(config_path).expanduser().resolve()),
                workspace=str(workspace), actor=actor, payload=payload,
                queued_at=datetime.now(timezone.utc).isoformat())
    item["digest"] = digest(item)
    name = item["queued_at"].replace(":", "").replace("+", "_") + "-" + item["digest"][:12] + ".json"
    path = directory / name
    temporary = path.with_suffix(".tmp")  # o hook só lê *.json: nunca vê o lote pela metade
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(item, stream, ensure_ascii=False)
    os.replace(temporary, path)
    return path


@contextlib.contextmanager
def _locked(directory):
    from .file_lock import file_lock
    with open(directory / ".lock", "a", encoding="utf-8") as stream:
        with file_lock(stream):
            yield


def _blocked(vault):
    """Motivo pelo qual a base não aceita gravação agora; vale para qualquer lote, então eles esperam."""
    from .gitstore import clean, pending_automatic
    with vault.lock():  # sob a trava, uma transação aberta é mesmo interrompida, e não de outro processo
        if (vault.local / "transaction.json").exists():
            return "Transação interrompida na base de memória; rode `recover`"
        try:
            clean(vault, (pending_automatic(vault) or {}).get("paths", ()))
        except ValueError as error:
            return str(error)
    return None


TRIES = 5


def _tries(path):
    """Quantas vezes seguidas o lote não pôde ser lido ou gravado. Na última, a pessoa é avisada; o lote fica."""
    counter = path.with_suffix(".espera")
    with contextlib.suppress(OSError):
        count = int(counter.read_text(encoding="utf-8")) + 1 if counter.is_file() else 1
        counter.write_text(str(count), encoding="utf-8")
        return count
    return 0


def _waits(vault, error):
    """A falha é do momento, e não do lote: outro processo gravava, enviava ou segurava um arquivo."""
    from .gitstore import pending_automatic, waiting_push
    if isinstance(error, OSError) or str(error).startswith("Base mudou"):
        return True
    return bool((vault.local / "publication.json").exists() and not pending_automatic(vault)
                and not waiting_push(vault) or _blocked(vault))


def _log(directory, outcome):
    with open(directory / "results.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(outcome, ensure_ascii=False) + "\n")


def apply_queue(config_path):
    """Aplica lotes enfileirados para a base configurada; resultado fica em results.jsonl.

    Roda no hook: grava sem commit nem push; o envio fica com o processo de publicação."""
    from .core import BUSY, Vault, read_json
    from .gitstore import pending_automatic, waiting_push
    directory = queue_dir()
    if not directory.is_dir():
        return []
    _private(directory)
    if not any(directory.glob("*.json")):
        return []
    config_path = Path(config_path).expanduser().resolve()
    root = Path(read_json(config_path)["memory_root"]).expanduser().resolve()
    results = []
    vault = Vault(root)
    if (vault.local / "publication.json").exists() and not pending_automatic(vault) and not waiting_push(vault):
        return results  # publicação manual sem commit: os lotes esperam na fila, sem falhar
    try:
        with vault.writing(timeout=5):
            return _apply_waiting(vault, directory, config_path, root, results)
    except ValueError as error:
        if str(error) != BUSY:
            raise
        return results  # outra gravação em andamento: os lotes esperam a próxima vez


def _apply_waiting(vault, directory, config_path, root, results):
    from .learning import learn
    with _locked(directory):
        waiting = sorted(directory.glob("*.json"))
        reason = _blocked(vault) if waiting else None
        if reason:
            notice = dict(file=None, workspace=None, status="failed", topic="fila de aprendizado",
                          error=(reason + ". Os lotes continuam na fila.")[:300])
            log = directory / "results.jsonl"
            if not log.is_file() or json.dumps(notice, ensure_ascii=False) not in log.read_text(encoding="utf-8").splitlines():
                _log(directory, notice)  # um aviso por início de sessão, e não um por ferramenta
            return results
        for path in waiting:
            outcome = dict(file=path.name)
            try:
                _private(path)
                item = json.loads(path.read_text(encoding="utf-8"))
                outcome.update(workspace=item.get("workspace"),
                               topic=", ".join(c.get("id", "") for c in item.get("payload", {}).get("changes", []))[:200])
                expected = item.pop("digest", None)
                if digest(item) != expected:
                    raise ValueError("Lote enfileirado alterado")
                # O lote só vale para a base e a configuração em uso; nunca grava em outro destino.
                if Path(item["memory_root"]) != root or Path(item["config"]) != config_path:
                    raise ValueError("Lote enfileirado para outra base/configuração")
                outcome.update(learn(vault, item["payload"], item["actor"], config_path,
                                     item["workspace"], queue=False, publish=False))
            except Exception as error:  # Falha fica registrada e é avisada no início da sessão.
                if _waits(vault, error):  # o lote continua na fila para a próxima vez
                    if not isinstance(error, OSError):
                        break
                    if _tries(path) == TRIES:
                        _log(directory, dict(outcome, status="failed", error=("O lote continua na fila, mas não consigo usá-lo: %s" % error)[:300]))
                    continue  # um arquivo preso não segura os seguintes
                outcome.update(status="failed", error=str(error)[:300])
            if outcome.get("status") == "sandbox_read_only":
                break  # este processo também não grava na base: o lote espera um que grave
            _log(directory, outcome)
            path.unlink(missing_ok=True)
            path.with_suffix(".espera").unlink(missing_ok=True)
            results.append(outcome)
    return results


def _keep(log, entries):
    if not entries:
        log.unlink(missing_ok=True)
        return
    temporary = log.with_suffix(".tmp")  # troca única: o hook pode sair no meio
    temporary.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")
    os.replace(temporary, log)


def _relevant(log):
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [e for e in entries if e.get("status") in ("failed", "pending_review", "similar_found")]


def discard_notices(shown):
    """Tira os avisos que `pending_notices(consume=False)` devolveu e que já foram entregues."""
    log = queue_dir() / "results.jsonl"
    if log.is_file():
        with _locked(queue_dir()):
            if log.is_file():
                _keep(log, [e for e in _relevant(log) if e not in shown])


def pending_notices(workspace=None, consume=True):
    """Falhas/revisões do projeto atual desde o último aviso; avisos de outros projetos ficam."""
    log = queue_dir() / "results.jsonl"
    if not log.is_file():
        return []
    _private(queue_dir())
    with _locked(queue_dir()):
        if not log.is_file():
            return []  # outra sessão leu os avisos enquanto esta esperava
        relevant = _relevant(log)
        # A mesma pasta chega com `/` do Git e com `\` do sistema.
        here = same_path(workspace) if workspace is not None else None
        mine = [e for e in relevant if here is None or e.get("workspace") is None or same_path(e["workspace"]) == here]
        if consume:
            _keep(log, [e for e in relevant if e not in mine])
    return mine
