"""Migração avaliada e publicação restrita ao repositório próprio de memória."""
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from urllib.parse import quote
from pathlib import Path
from .core import Vault, COLLECTIONS, digest, read_json, write_json, INTERRUPTED, SECRET
from .file_lock import file_lock


LOCAL = "Salvo neste PC, com histórico de versões. Sem repositório remoto ligado, nada fica pendente."
NO_GIT = "Salvo neste PC, sem histórico de versões. Para passar a ter, com o Git instalado, rode `bootstrap` nesta mesma base."
UNSENT = ("Salvo neste PC. O primeiro envio para %s só sai com `publish`, porque o aprendizado está no modo manual.")
LOST = ("A memória deixou de ser enviada: esta base ia para %s e hoje não tem remoto. A gravação ficou salva neste PC. Para voltar a "
        "enviar, `git remote add origin <endereço>` em %s e `publish`. Se foi de propósito, `publish --so-neste-pc`.")
UNSURE = ("Não consegui conferir agora se %s é privado, e a última resposta foi que ele era %s. A memória ficou salva neste PC. Confira se o "
          "`gh` está instalado, com internet e na conta que acessa esse repositório, e rode `publish`")
UNCHECKED = "Não consegui conferir se %s é privado: confirme no site dele antes de guardar algo sensível."
REMOTE = "remoto.json"  # destino já conferido, na pasta local: não vai no commit
CREATED = {"memory.json", ".gitignore"}  # o que o bootstrap cria
CONFLICT = ("Este PC e o remoto mudaram a mesma memória. Isso não se resolve sozinho: as gravações continuam salvas aqui, mas "
            "nada mais é enviado. Avise a pessoa: `sync` mostra os ids em own.records; na pasta da base, `git pull --rebase`, escolha o "
            "conteúdo em records/<id>.json (em views/ serve qualquer lado), `git push` e, por fim, `publish`.")


def _kill_tree(process):
    """Encerra o processo aberto por `run` e os que ele abriu; nenhum outro."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    else:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    process.kill()
    process.wait()


def run(*args, check=True, timeout=60):
    # A saída vai para arquivo: com pipe, um processo neto que ficasse vivo segurava a espera além do limite.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=os.name != "nt")
        except FileNotFoundError as exc:
            raise ValueError("`%s` não encontrado no PATH: instale e repita. %s" % (args[0], "Só é preciso para criar o repositório no "
                             "GitHub; para usar a memória só neste PC, rode `bootstrap`." if args[0] == "gh" else "A base usa o Git "
                             "para guardar as versões.")) from exc
        try:
            process.wait(timeout)
        except BaseException as exc:
            _kill_tree(process)
            if isinstance(exc, subprocess.TimeoutExpired):
                raise ValueError("Tempo esgotado em " + args[0] + "; confira a rede e repita o comando") from exc
            raise
        texts = []
        for stream in (out, err):
            stream.seek(0)
            texts.append(stream.read().decode("utf-8", "replace").replace("\r\n", "\n"))
    result = subprocess.CompletedProcess(args, process.returncode, *texts)
    if check and result.returncode:
        if held := re.search(r"'([^']+\.lock)'.*exists", result.stderr):
            raise ValueError(locked(held[1]))
        action = " ".join(args[3:5] if args[1:2] == ("-C",) else args[1:3])
        lines = [line for line in result.stderr.splitlines() if line.strip()]
        raise ValueError("Falha em %s %s: %s" % (args[0], action, lines[-1].strip()[:200] if lines else "sem detalhe; confira acesso e rede"))
    return result


def locked(path):
    return ("O Git desta base está travado por %s. Repita daqui a pouco. Se continuar e nenhum Git estiver aberto nessa pasta, ele sobrou "
            "de um comando interrompido: apague só esse arquivo e rode `publish`." % Path(path).as_posix())


def git(root, *args, check=True, timeout=60):
    return run("git", "-C", str(root), *args, check=check, timeout=timeout)


def clean(vault, allowed=()):
    """allowed: paths de publicação automática pendente que podem continuar sujos."""
    if stopped := unfinished_join(vault):
        raise ValueError(stopped)
    if (vault.root / ".git").exists():
        # Com o repositório indicado, o Git não procura outro nas pastas de cima: uma chamada só confere e lista.
        status = git(vault.root, "--git-dir=" + str(vault.root / ".git"), "--work-tree=" + str(vault.root),
                     "--no-optional-locks", "status", "--porcelain", "-uall", check=False)
        if status.returncode:
            raise ValueError("Base precisa de repositório próprio")
        dirty = {line[3:].strip('"') for line in status.stdout.splitlines() if line.strip()}
        # .writing-*: arquivo que uma gravação ainda está montando, ou sobra dela; nunca entra num commit.
        extra = {path for path in dirty - set(allowed) if not Path(path).name.startswith(".writing-")}
        # Base iniciada sem commit: os arquivos do próprio bootstrap entram no primeiro lote.
        if extra and not (extra <= CREATED and not has_commit(vault.root)):
            raise ValueError("Alterações independentes na base, fora do histórico: %s. Repita o comando. Se continuar, %s." % (
                some(extra), "faça o commit delas em %s" % vault.root if has_commit(vault.root) else "rode `bootstrap` nesta base"))


def some(names):
    return ", ".join(sorted(names)[:3]) + (" e mais %d" % (len(names) - 3) if len(names) > 3 else "")


def has_commit(root):
    log = Path(root) / ".git/logs/HEAD"  # com commit registrado nem abre processo; sem ele, o Git responde
    return log.is_file() and log.stat().st_size > 0 or not git(root, "rev-parse", "--verify", "HEAD", check=False).returncode


def remote_url(vault):
    """Endereço para onde a base envia (pushurl, se houver), sem senha embutida. O arquivo responde sem abrir processo; na
    dúvida, o Git."""
    url = None
    with contextlib.suppress(OSError, UnicodeError):
        section = re.search(r'^\[remote "origin"\]([^\[]*)', (vault.root / ".git/config").read_text(encoding="utf-8"), re.M)
        if section is None:
            url = ""
        elif found := (re.search(r'^\s*pushurl\s*=\s*([^"\s][^"\n]*?)\s*$', section[1], re.M | re.I)
                       or "pushurl" not in section[1].lower()
                       and re.search(r'^\s*url\s*=\s*([^"\s][^"\n]*?)\s*$', section[1], re.M | re.I)):
            url = found[1].replace("\\\\", "\\")
    if not url:  # endereço entre aspas, configuração incluída de outro arquivo ou .git em arquivo
        url = git(vault.root, "remote", "get-url", "--push", "origin", check=False).stdout.strip()
    return _no_password(url)


def _no_password(url):
    return re.sub(r"(?<=://)[^/@]*@", "", url)


def has_remote(vault):
    return bool(remote_url(vault))


def _record(vault, **values):
    """Destino já conferido desta base: url, enviado, privado e so_neste_pc."""
    path = vault.local / REMOTE
    try:
        record = read_json(path)
    except (OSError, ValueError):
        record = {}
    if values:
        record.update(values)
        write_json(path, record)
    return record


def _config(vault):
    """Configuração desta máquina, só quando ela usa esta base."""
    path = Path(os.environ.get("YABOOK_CONFIG") or "~/.config/yabook/config.json").expanduser()
    try:
        cfg = read_json(path)
        return cfg if cfg.get("memory_root") and Path(cfg["memory_root"]).expanduser().resolve() == vault.root else {}
    except (OSError, ValueError, AttributeError):
        return {}


def lost_remote(vault):
    """Aviso de que a base já foi enviada e hoje não tem para onde; None quando não é o caso."""
    if not (vault.root / ".git").exists():
        return None
    record = _record(vault)
    before = record.get("url") if record.get("enviado") else None
    if not before and _config(vault).get("repository"):  # base criada pelo init, antes de existir este registro
        before = "https://github.com/" + _config(vault)["repository"]
    if not before or record.get("so_neste_pc") or has_remote(vault):
        return None
    return LOST % (before, vault.root)


def keep_local(vault):
    """A pessoa confirma que a base fica só neste PC: o aviso de remoto perdido para."""
    if has_remote(vault):
        raise ValueError("Esta base ainda tem remoto: rode `git remote remove origin` em %s e repita" % vault.root)
    _record(vault, so_neste_pc=True)
    return dict(status="local_only", situacao=LOCAL)


def _ref(folder, name):
    """Commit de uma referência, lido dos arquivos do Git."""
    with contextlib.suppress(OSError, UnicodeError):
        return (folder / name).read_text(encoding="utf-8").strip()
    with contextlib.suppress(OSError, UnicodeError):
        for line in (folder / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + name):
                return line.split(" ")[0]
    return ""


def waits_for_person(vault):
    """No modo manual, o primeiro envio a um destino é da pessoa, com `publish`."""
    cfg = _config(vault)
    if not cfg or (cfg.get("learning") or {}).get("mode", "manual") == "automatic":
        return False
    record = _record(vault)
    if record.get("url"):
        return record["url"] != remote_url(vault)
    # Base enviada antes de existir o registro: o remoto conhecido já tem histórico em comum.
    return not related(vault, "origin/" + _ref(vault.root / ".git", "HEAD").removeprefix("ref: refs/heads/"))


def _github(url):
    """dono/nome no GitHub, igual em HTTPS e SSH, com ou sem .git; None em outro lugar."""
    found = re.search(r"(?:^|[/@.])github\.com[:/]+([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url, re.I)
    return found[1].casefold() if found else None


def _private(url):
    """True, False ou None quando não dá para saber. O GitHub responde pelo `gh`; pasta deste PC ou da rede local não é pública."""
    name = _github(url)
    if not name:
        return None if re.match(r"(?!file:)\w[\w+.-]*://|[^/\\:]{2,}:", url) else True
    program = shutil.which("gh")
    if not program:
        return None
    try:
        answer = run(program, "api", "repos/" + name, check=False, timeout=20)
        return bool(json.loads(answer.stdout)["private"]) if not answer.returncode else None
    except (ValueError, KeyError, TypeError):
        return None


def destination(vault, branch, save=True):
    """Confere o destino antes de cada envio ou junção. `ok` com o commit que ele tem nessa branch, se é vazio ou desta base;
    senão, `refused` ou `pending_push` com o motivo.

    Só lê o remoto; os objetos conferidos ficam numa referência temporária e nada muda na base.
    save=False: só recebe; destino já conhecido não passa de novo pela conferência de privado."""
    from .so_neste_pc import unfinished
    if stopped := unfinished(vault):
        return dict(status="refused", motivo=stopped)
    url = remote_url(vault)
    # O endereço que o Git usa de verdade no envio, depois de pushurl e das regras de troca da máquina.
    targets = git(vault.root, "remote", "get-url", "--push", "--all", "origin").stdout.split("\n")[:-1]
    if len(targets) != 1:
        return dict(status="refused", motivo="Esta base envia para %d endereços de uma vez, e a memória confere um só. Nada foi enviado. "
                    "Deixe um em remote.origin.pushurl, em %s, e rode `publish`." % (len(targets), vault.root))
    target = _no_password(targets[0])
    record = _record(vault)
    known = record.get("url") == url and record.get("destino") == target
    private = []
    if save or not known:  # um repositório privado pode virar público depois do primeiro envio
        addresses = list(dict.fromkeys((target, url)))
        private = [_private(address) for address in addresses]
        # A última resposta fica por repositório: sem resposta nova, ela vale, mesmo com o endereço escrito de outro jeito.
        seen = dict(record.get("respostas") or {})
        fresh = {_github(address): answer for address, answer in zip(addresses, private) if _github(address) and answer is not None}
        if fresh.items() - seen.items():
            _record(vault, respostas=seen | fresh)
        if False in private:
            return dict(status="refused", publico=True, motivo="O repositório %s é público, e a memória não pode ir para lá. Nada foi enviado. Torne-o "
                        "privado no GitHub e rode `publish`." % (target if private[0] is False else url))
        for address, answer in zip(addresses, private):
            before = seen.get(_github(address), True if known and record.get("privado") else None)
            if answer is None and before is not None:
                return dict(status="pending_push", motivo=UNSURE % (address, "privado" if before else "público"))
    listed = git(vault.root, "ls-remote", targets[0], check=False)
    if listed.returncode:
        return dict(status="pending_push", motivo=_reason(listed))
    refs = dict(reversed(line.split("\t")) for line in listed.stdout.splitlines() if "\t" in line)
    refs = {ref: commit for ref, commit in refs.items() if ref.startswith(("refs/heads/", "refs/tags/")) and not ref.endswith("^{}")}
    current = refs.get("refs/heads/" + branch, "")
    # Destino já conferido e ainda com a branch: o próprio envio só aceita continuar o histórico dela.
    if refs and not (known and current):
        heads = [ref for ref in refs if ref.startswith("refs/heads/")]
        wanted = ["refs/heads/" + branch] if current else heads[:5]
        checks = ["refs/yabook/conferir/%d" % number for number in range(len(wanted))]
        try:
            if wanted:
                fetched = git(vault.root, "fetch", "--no-tags", "--no-write-fetch-head", targets[0],
                              *("+%s:%s" % pair for pair in zip(wanted, checks)), check=False)
                if fetched.returncode:
                    return dict(status="pending_push", motivo=_reason(fetched))
            if not any(related(vault, ref) for ref in checks):
                return other_history(vault, target, checks[0] if checks else None)
        finally:
            for ref in checks:
                git(vault.root, "update-ref", "-d", ref, check=False)
    if save and not known:
        _record(vault, url=url, destino=target, privado=None if None in private else True, avisado=False, enviado=False, so_neste_pc=False)
    elif save and None not in private and not record.get("privado"):
        _record(vault, privado=True)
    return dict(status="ok", commit=current)


def _push(vault, branch, current):
    """Envia só se o destino continua como foi conferido; quem trocou o remoto nesse meio-tempo não recebe a memória."""
    if current and git(vault.root, "merge-base", "--is-ancestor", current, "HEAD", check=False).returncode:
        return dict(status="pending_push", motivo="o remoto tem gravações que este PC ainda não tem")
    # Com `current` já no histórico daqui, a condição nunca força nada: só exige que o destino ainda esteja nesse commit.
    lease = ["--force-with-lease=refs/heads/%s:%s" % (branch, current)] if current else []
    result = git(vault.root, "push", *lease, "-u", "origin", branch, check=False)
    return dict(status="pending_push", motivo=_reason(result)) if result.returncode else None


def related(vault, ref):
    return not git(vault.root, "merge-base", "HEAD", ref, check=False).returncode


def other_history(vault, url, ref):
    """Destino sem nenhum commit em comum: juntar levaria a memória para dentro de outro projeto."""
    try:
        theirs = json.loads(git(vault.root, "show", ref + ":memory.json", check=False).stdout) if ref else {}
        identity = theirs.get("vault_id")
    except (ValueError, AttributeError):
        identity = None
    if identity and identity == read_json(vault.root / "memory.json")["vault_id"]:
        what = "tem uma cópia desta mesma base com histórico separado"
    elif identity:
        what = "guarda outra base de memória, de %s" % theirs.get("owner", "outro dono")
    else:
        what = "já tem outro conteúdo, sem histórico em comum com esta base"
    return dict(status="refused", motivo="O remoto %s %s. Nada foi enviado nem alterado dos dois lados. Use um repositório privado vazio: "
                "`git remote set-url origin <endereço>` em %s e `publish`.%s" % (url, what, vault.root,
                " Para usar a base do remoto, clone-a em outra pasta." if identity else ""))


def _reason(result):
    lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
    picked = next((line for line in lines if line.startswith(("fatal:", "error:", "! [", "ERROR"))), lines[-1] if lines else "")
    return picked[:200] or "sem detalhe do Git"


def privacy_notice(vault):
    """Uma vez por destino: não foi possível conferir se o repositório é privado."""
    record, url = _record(vault), remote_url(vault)
    if record.get("url") != url or record.get("privado") is not None or record.get("avisado"):
        return None
    _record(vault, avisado=True)
    return UNCHECKED % url


def own_files(root):
    """(arquivos da memória, os demais), relativos à base; pasta local e sobras de gravação ficam fora."""
    ours, others = [], []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        top = name.split("/")[0]
        if path.is_dir() or top in (".git", ".yabook-local") or path.name.startswith(".writing-") or "__pycache__" in name:
            continue
        known = name in CREATED | {"sources.json", "avaliacao/casos.json"} or not path.is_symlink() and (
            re.fullmatch(r"(%s|history)/[^/]+\.json" % "|".join(COLLECTIONS), name)
            or re.fullmatch(r"views/(topics/)?[^/]+\.md", name) and path.read_text(encoding="utf-8", errors="replace").startswith("<!-- YABOOK-VIEW:"))
        (ours if known else others).append(name)
    return ours, others


def start_local(vault, owner=None):
    """Cria a base já versionada neste PC, sem conta, rede nem identidade do Git configurada. Repetir completa um início
    interrompido e dá versões a uma base sem Git. O commit inicial leva só arquivos da memória."""
    root = vault.root
    if owner is None:
        owner = read_json(root / "memory.json")["owner"] if (root / "memory.json").exists() else "local"
    if not (root / "memory.json").exists():
        vault.bootstrap(owner)  # recusa pasta alheia antes de criar qualquer coisa nela
    with vault.writing(), vault.lock():
        metadata = vault.bootstrap(owner)
        if (vault.local / "transaction.json").exists():
            raise ValueError(INTERRUPTED)
        versioned = (root / ".git").exists()
        if shutil.which("git") and (not versioned or not has_commit(root)):
            files, others = own_files(root)
            if others:
                raise ValueError("Para guardar versões, a pasta da base só pode ter arquivos da memória, e há outros: %s. Leve-os para "
                                 "outra pasta e repita o `bootstrap`; até lá a memória continua gravando." % some(others))
            git(root, "init", "-q", "-b", "main")  # repetir num início interrompido não desfaz nada
            git(root, "config", "commit.gpgsign", "false")  # commit em segundo plano não pode pedir senha
            identify(root)
            listing = vault.local / "arquivos.txt"
            listing.write_text("".join(name + "\n" for name in files), encoding="utf-8")
            git(root, "add", "--pathspec-from-file=" + str(listing))
            listing.unlink()
            staged = set(git(root, "-c", "core.quotepath=off", "diff", "--cached", "--name-only").stdout.splitlines())
            if staged - set(files):
                raise ValueError("Há arquivos separados para commit que não são da memória: %s. Desfaça com `git rm --cached <arquivo>` em "
                                 "%s e repita" % (some(staged - set(files)), root))
            git(root, "commit", "-q", "-m", "docs: inicia a memória neste PC")
            (vault.local / "publication.json").unlink(missing_ok=True)  # o que estava por publicar entrou neste commit
            versioned = True
    return dict(metadata, versionada=versioned, situacao=NO_GIT if not versioned else
                "Base ligada a um repositório remoto." if has_remote(vault) else LOCAL)


def identify(root):
    """Autor local, só nesta base, quando a máquina não tem um configurado."""
    for key, variable, value in (("user.name", "GIT_AUTHOR_NAME", "Memória YABook"), ("user.email", "GIT_AUTHOR_EMAIL", "memoria@yabook.invalid")):
        if not os.environ.get(variable) and not git(root, "config", key, check=False).stdout.strip():
            git(root, "config", key, value)


def pending_automatic(vault):
    """Publicação de lote automático gravado sem commit (ex.: sandbox protege .git)."""
    path = vault.local / "publication.json"
    if not path.exists(): return None
    receipt = read_json(path)
    return receipt if receipt.get("automatic") and not receipt.get("commit") else None


def waiting_push(vault):
    """Lote já no commit atual, à espera só do envio: o push do próximo lote leva os dois."""
    path = vault.local / "publication.json"
    try:
        receipt = read_json(path)
    except FileNotFoundError:
        return None  # o processo de envio acabou agora
    if not receipt.get("commit"): return None
    return receipt if git(vault.root, "rev-parse", "HEAD", check=False).stdout.strip() == receipt["commit"] else None


def ready(vault):
    """Antes de gravar: conclui o que a publicação anterior deixou; o envio pendente não impede a gravação."""
    pending = vault.local / "publication.json"
    if not pending.exists() or waiting_push(vault): return
    result = publish(vault, push=False)
    if pending.exists() and not waiting_push(vault):
        raise ValueError("Publicação pendente, sem commit: %s. Rode `publish` fora do sandbox e repita o comando."
                         % (result.get("reason") or result.get("status")))


def inventory(agent, source):
    source = Path(source).expanduser().resolve()
    if not isinstance(agent, str) or not agent.strip() or len(agent) > 80 or any(ord(c) < 32 for c in agent):
        raise ValueError("Identificador do agente inválido")
    result = dict(agent=agent.strip(), source=str(source), accessible=source.is_dir() or source.is_file(), files=[],
                  limitations=["Somente arquivos persistentes acessíveis; não inclui memória oculta ou transcripts"])
    if not result["accessible"]: return result
    paths = [source] if source.is_file() else sorted(source.rglob("*"))
    for path in paths:
        if not path.is_file() or path.suffix.lower() not in (".md", ".txt", ".json", ".yaml", ".yml"): continue
        if path.is_symlink(): continue
        try: text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            result["files"].append(dict(path=str(path), status="unreadable")); continue
        sensitive = bool(SECRET.search(text))
        result["files"].append(dict(path=str(path), hash=digest(text), characters=len(text), lines=len(text.splitlines()),
            status="sensitive" if sensitive else "candidate", excerpt="" if sensitive else text[:3000]))
    return result


def init_plan(root, agent, source, curated=None, repository=None, migration=None):
    if curated is not None and migration is None:
        raise ValueError("Plano final exige checkpoint da migração detalhada (--migration)")
    owner = json.loads(run("gh", "api", "user").stdout)["login"]
    repository = repository or owner + "/YABook-memory-" + owner
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository) or repository.split("/")[1] in (".", ".."):
        raise ValueError("Informe repositório no formato proprietário/nome")
    remote = run("gh", "api", "repos/" + repository, check=False)
    if remote.returncode and "404" not in remote.stderr: raise ValueError("Falha de acesso ao destino")
    if remote.returncode and repository.split("/")[0].lower() != owner.lower():
        raise ValueError("Repositório de outra conta precisa existir e estar acessível")
    if not remote.returncode and not json.loads(remote.stdout).get("private"):
        raise ValueError("Repositório existente não é privado")
    plan = dict(owner=owner, repository=repository, private=True,
                root=str(Path(root).expanduser().resolve()), existing=remote.returncode == 0,
                inventory=inventory(agent, source), curated_hash=digest(curated) if curated else None,
                learning={"mode": "automatic"},
                operations=["create-or-reuse-private-repository", "write-approved-records", "commit", "push", "configure-plugin", "configure-learning-policy"])
    if migration is not None:
        from .migration import coverage
        report = coverage(migration)
        if not report["complete"]:
            raise ValueError("Migração incompleta; avaliar todos os blocos antes do plano final")
        if migration["agent"] != agent or migration["source"] != str(Path(source).expanduser().resolve()):
            raise ValueError("Migração pertence a outra origem/agente")
        plan["migration"] = migration
        plan["coverage"] = report
    baseline = None
    if (Path(root) / "memory.json").exists():
        clean(Vault(root))
        baseline = Vault(root).snapshot()
        address = git(root, "remote", "get-url", "origin", check=False)
        if address.returncode:
            raise ValueError("Esta base existe só neste PC. Para enviá-la, crie um repositório privado vazio, rode `git remote add origin "
                             "<endereço>` em %s e depois `publish`: as gravações feitas vão juntas" % root)
        url = address.stdout.strip()
        if url not in ("https://github.com/" + repository + ".git", "git@github.com:" + repository + ".git"):
            raise ValueError("Remoto local diverge do destino solicitado")
        if remote.returncode:
            raise ValueError("Base local existente exige remoto acessível")
        branch = git(root, "branch", "--show-current").stdout.strip()
        if not branch:
            raise ValueError("Base exige branch ativa para a migração")
        revision = json.loads(run("gh", "api", "repos/" + repository + "/commits/" + quote(branch, safe="")).stdout)["sha"]
        if git(root, "rev-parse", "HEAD").stdout.strip() != revision:
            raise ValueError("Base local diverge do remoto; sincronize antes da comparação")
    elif not remote.returncode:
        with tempfile.TemporaryDirectory(prefix="yabook-init-baseline-") as directory:
            preview = Path(directory) / "base"
            run("gh", "repo", "clone", repository, str(preview))
            baseline = Vault(preview).snapshot()
            revision = git(preview, "rev-parse", "HEAD").stdout.strip()
            branch = git(preview, "branch", "--show-current").stdout.strip()
    if baseline is not None:
        plan["base_hash"] = digest(baseline)
        plan["remote_revision"] = revision
        plan["branch"] = branch
        # A prévia fornece conteúdo para a comparação sem gravar a base definitiva.
        plan["baseline"] = baseline
    if migration is not None and curated is not None:
        from .migration import validate_targets
        validate_targets(migration, curated, baseline)
    plan["approval_hash"] = digest(plan)
    return plan


def init_apply(plan, approval_hash, curated, config_path):
    expected = dict(plan); expected.pop("approval_hash", None)
    if digest(expected) != approval_hash or plan["approval_hash"] != approval_hash:
        raise ValueError("Plano alterado")
    if plan.get("curated_hash") != digest(curated): raise ValueError("Curadoria diferente da aprovada")
    if json.loads(run("gh", "api", "user").stdout)["login"] != plan["owner"]:
        raise ValueError("Conta autenticada mudou")
    for entry in plan["inventory"]["files"]:
        if entry.get("hash") and digest(Path(entry["path"]).read_text(encoding="utf-8")) != entry["hash"]:
            raise ValueError("Origem mudou; atualizar inventário")
    root = Path(plan["root"]); repository = plan["repository"]
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository) or repository.split("/")[1] in (".", ".."):
        raise ValueError("Nome de destino inválido")
    cfg_path = Path(config_path).expanduser()
    cfg = read_json(cfg_path) if cfg_path.exists() else {}
    if cfg.get("memory_root") and cfg["memory_root"] != str(root.resolve()):
        raise ValueError("Configuração já usa outra base")
    if cfg.get("repository") and cfg["repository"] != repository:
        raise ValueError("Configuração já usa outro repositório")
    if root.exists() and any(root.iterdir()) and not (root / "memory.json").exists():
        raise ValueError("Destino local ocupado")
    remote = run("gh", "api", "repos/" + repository, check=False)
    if not remote.returncode and not json.loads(remote.stdout).get("private"):
        raise ValueError("Destino não é privado")
    if remote.returncode and "404" not in remote.stderr:
        raise ValueError("Falha ao consultar destino")
    if plan["existing"] != (remote.returncode == 0):
        raise ValueError("Existência do destino mudou; refazer plano")
    if "remote_revision" in plan:
        revision = json.loads(run("gh", "api", "repos/" + repository + "/commits/" + quote(plan["branch"], safe="")).stdout)["sha"]
        if revision != plan["remote_revision"]:
            raise ValueError("Remoto mudou; atualizar base, comparação e plano")
    if plan["existing"] and not (root / "memory.json").exists():
        if remote.returncode:
            raise ValueError("Repositório existente deixou de estar acessível")
        run("gh", "repo", "clone", repository, str(root))
        if "branch" in plan and git(root, "branch", "--show-current").stdout.strip() != plan["branch"]:
            raise ValueError("Branch remota mudou; atualizar plano")
    if "base_hash" in plan:
        clean(Vault(root))
        if digest(Vault(root).snapshot()) != plan["base_hash"]:
            raise ValueError("Base mudou; refazer comparação e plano de migração")
    if "migration" in plan:
        from .migration import validate_targets, coverage
        if not coverage(plan["migration"])["complete"]:
            raise ValueError("Migração incompleta")
        validate_targets(plan["migration"], curated, Vault(root).snapshot() if (root / "memory.json").exists() else None)
    # Validar estrutura antes de criar qualquer artefato remoto.
    if curated["changes"]:
        with tempfile.TemporaryDirectory(prefix="yabook-init-validation-") as directory:
            validator = Vault(Path(directory) / "vault")
            validator.bootstrap(plan["owner"])
            if (root / "memory.json").exists():
                baseline = Vault(root).snapshot()
                for collection in COLLECTIONS:
                    for identifier, entry in baseline[collection].items():
                        write_json(validator.path(collection, identifier), entry)
            validator.prepare(curated["changes"], curated["assessment"], "validation")
    remote = run("gh", "api", "repos/" + repository, check=False)
    if remote.returncode:
        if "404" not in remote.stderr: raise ValueError("Falha ao consultar destino")
        run("gh", "repo", "create", repository, "--private")
    elif not json.loads(remote.stdout).get("private"):
        raise ValueError("Destino não é privado")
    vault = Vault(root)
    metadata = read_json(root / "memory.json") if (root / "memory.json").exists() else None
    vault.bootstrap(metadata["owner"] if metadata else plan["owner"])
    if not (root / ".git").exists():
        git(root, "init", "-b", "main")
        git(root, "remote", "add", "origin", "https://github.com/" + repository + ".git")
    if git(root, "remote", "get-url", "origin", check=False).returncode:  # base iniciada só neste PC
        git(root, "remote", "add", "origin", "https://github.com/" + repository + ".git")
    url = git(root, "remote", "get-url", "origin").stdout.strip()
    if url not in ("https://github.com/" + repository + ".git", "git@github.com:" + repository + ".git"):
        raise ValueError("Remoto diverge do plano")
    has_head = git(root, "rev-parse", "--verify", "HEAD", check=False).returncode == 0
    if has_head: clean(vault)
    with vault.writing(), vault.lock():
        paths = []
        snapshot = vault.snapshot()
        if "base_hash" in plan and digest(snapshot) != plan["base_hash"]:
            raise ValueError("Base mudou antes da aplicação; refazer plano")
        def effective(change):
            previous = snapshot[change["collection"]].get(change["id"])
            if change.get("delete"): return previous is not None
            ignored = {"id", "revision", "origin"}
            # Leituras do formato antigo expõem knowledge sem exigir regravação.
            if change["collection"] == "records" and "kind" not in change["value"]:
                ignored.add("kind")
            return previous is None or {k:v for k,v in previous.items() if k not in ignored} != {k:v for k,v in change["value"].items() if k not in ignored}
        changes = [c for c in curated["changes"] if effective(c)]
        if changes:
            proposal = vault.prepare(changes, curated["assessment"], "migration:" + plan["inventory"]["agent"])
            paths = vault.apply(proposal["id"], proposal["approval_hash"])["paths"]
        if not has_head: paths += ["memory.json", ".gitignore"]
        result = publish(vault, paths, "feat: inicializa memória YABook avaliada")
    cfg.update(memory_root=str(root.resolve()), repository=repository)
    cfg.setdefault("learning", plan.get("learning", {"mode": "manual"}))
    write_json(cfg_path, cfg)
    return result


def publication_intent(vault, paths, message, automatic=False):
    pending = vault.local / "publication.json"
    previous, earlier = read_json(pending) if pending.exists() else None, []
    if automatic and previous and previous.get("automatic") and not previous.get("commit"):
        # Lotes automáticos sem commit se acumulam numa única publicação.
        paths = set(paths) | set(previous["paths"])
        message = "docs: aplica lotes automáticos de memória"
        previous = None
    elif previous and waiting_push(vault):
        # Quem envia precisa reconhecer também os lotes anteriores que ainda esperam o mesmo envio.
        earlier = previous.get("anteriores", []) + [dict(message=previous["message"], paths=previous["paths"])]
        automatic = automatic or bool(previous.get("automatic"))
        previous = None  # já está no commit atual; o próximo envio leva os dois
    receipt = dict(paths=sorted(set(paths)), message=message, commit=None, automatic=automatic, **(dict(anteriores=earlier) if earlier else {}))
    for path in receipt["paths"]:
        if vault.root not in (vault.root / path).resolve().parents or Path(path).as_posix().startswith(".yabook-local/"):
            raise ValueError("Path fora da proposta")
    receipt["files"] = {p: digest((vault.root / p).read_bytes().hex()) if (vault.root / p).exists() else None for p in receipt["paths"]}
    if previous:
        if previous.get("files") != receipt["files"] or previous["paths"] != receipt["paths"]:
            raise ValueError("Outra publicação já está pendente; rode `publish` e repita o comando")
        return previous
    write_json(pending, receipt)
    return receipt


PUSH_WAIT = 90  # segundos; um envio leva no máximo 60


def publish(vault, paths=None, message=None, push=True, automatic=False, explicit=False):
    """push=False: faz o commit e deixa o envio pendente em publication.json. Sem remoto, o commit conclui.
    explicit: a pessoa pediu este envio; sem isso, o modo manual não faz o primeiro."""
    pending = vault.local / "publication.json"
    with vault.writing(), vault.lock():
        if stopped := unfinished_join(vault):
            raise ValueError(stopped)
        # Com paths, um lote anterior já no commit não ocupa o lugar deste: o mesmo envio leva os dois.
        if pending.exists() and not (paths and waiting_push(vault)):
            receipt = read_json(pending); paths = receipt["paths"]; message = receipt["message"]
        else:
            if not paths: return {"status": "unchanged"}
            if git(vault.root, "diff", "--cached", "--name-only").stdout.strip():
                raise ValueError("Alterações independentes já separadas para commit (git add) em %s; faça o commit ou desfaça com "
                                 "`git restore --staged .` e repita" % vault.root)
            receipt = publication_intent(vault, paths, message, automatic)
        if not receipt["commit"]:
            current = {p: digest((vault.root / p).read_bytes().hex()) if (vault.root / p).exists() else None for p in receipt["paths"]}
            if current != receipt.get("files"):
                raise ValueError("Arquivos aprovados mudaram antes do commit: %s. Desfaça a mudança feita por fora e rode `publish`."
                                 % ", ".join([p for p in current if current[p] != (receipt.get("files") or {}).get(p)][:3]))
            vault.validate(vault._snapshot())
            try:
                # Arquivo criado e apagado antes do primeiro commit não existe em lugar nenhum; o add falharia por ele.
                missing = [p for p in receipt["paths"] if not (vault.root / p).exists()]
                tracked = set(git(vault.root, "ls-files", "-z", "--", *missing).stdout.split("\0")) if missing else ()
                present = [p for p in receipt["paths"] if p in tracked or p not in missing]
                if present: git(vault.root, "add", "--", *present)
            except ValueError as error:
                # Sandbox de agente protege .git: memória local atualizada, commit fica para fora dele.
                return dict(status="pending_commit", retry="publish",
                            reason=str(error) if ".lock" in str(error) else "Commit indisponível neste ambiente; hooks ou publish concluem fora do sandbox")
            staged = set(git(vault.root, "diff", "--cached", "--name-only").stdout.splitlines())
            approved = {Path(p).as_posix() for p in receipt["paths"]}
            if staged - approved:
                raise ValueError("Alterações independentes já separadas para commit (git add): %s. Desfaça com `git restore --staged .` "
                                 "em %s e rode `publish`" % (", ".join(sorted(staged - approved)[:3]), vault.root))
            if staged:
                if git(vault.root, "commit", "-m", message, check=False).returncode:
                    identify(vault.root)  # base sem autor configurado; outro motivo aparece na segunda tentativa
                    git(vault.root, "commit", "-m", message)
            head = receipt["commit"] = git(vault.root, "rev-parse", "HEAD").stdout.strip()
            write_json(pending, receipt)
        else:
            head = git(vault.root, "rev-parse", "HEAD").stdout.strip()
        remote = has_remote(vault)
        branch = git(vault.root, "branch", "--show-current").stdout.strip() if head != receipt["commit"] or remote and push else None
        if head != receipt["commit"]:
            target = "origin/" + branch if remote else "HEAD"
            # Vale o commit do recibo ou o atual: depois de um rebase feito à mão, o do recibo não existe mais no remoto.
            if any(not git(vault.root, "merge-base", "--is-ancestor", commit, target, check=False).returncode
                   for commit in (receipt["commit"], head)):
                pending.unlink()  # já enviado, ou sem para onde enviar: o commit de fora não prende nada
                return dict(status="published" if remote else "local_only", commit=receipt["commit"])
            raise ValueError("Publicação pendente: há commit feito por fora depois dela em %s. Confira com `git log`; se puder ir junto, "
                             "faça `git push` nessa pasta e rode `publish`" % vault.root)
        if not remote:
            pending.unlink()
            lost = lost_remote(vault)
            return dict(status="local_only", commit=receipt["commit"], situacao=lost or LOCAL)
        if not explicit and waits_for_person(vault):
            return dict(status="local_only", commit=receipt["commit"], retry="publish", situacao=UNSENT % remote_url(vault))
        if not push: return dict(status="scheduled", commit=receipt["commit"])  # quem envia confere a branch
        if not branch: raise ValueError("Envio exige uma branch: rode `git switch main` em %s e depois `publish`" % vault.root)
    # Rede fora da trava da base: leitura no hook não espera o push. A trava própria evita dois envios disputando o remoto.
    try:
        with (vault.local / "push.lock").open("a", encoding="utf-8") as stream, file_lock(stream, timeout=PUSH_WAIT):
            target = destination(vault, branch)
            failed = _push(vault, branch, target["commit"]) if target["status"] == "ok" else target
    except BlockingIOError:
        failed = dict(status="pending_push", motivo="outro envio em andamento")
    if failed:
        return dict(failed, commit=receipt["commit"], retry="publish")
    if not _record(vault).get("enviado"):
        _record(vault, enviado=True)
    notice = privacy_notice(vault) if explicit else None
    with vault.lock():
        # Outro processo pode ter concluído ou refeito (rebase) a publicação durante o push.
        if pending.exists() and read_json(pending).get("commit") == receipt["commit"]:
            pending.unlink()
    return dict(status="published", commit=receipt["commit"], **(dict(aviso=notice) if notice else {}))


def apply_and_publish(vault, identifier, approval_hash, automatic=False, publish_now=True, background=None):
    """background: configuração usada pelo processo de envio; faz o commit aqui e deixa só o push para ele."""
    with vault.writing():
        accumulated = pending_automatic(vault) if automatic else None
        if not accumulated:
            ready(vault)
        clean(vault, accumulated["paths"] if accumulated else ())
        result = vault.apply(identifier, approval_hash)
        if not (vault.root / ".git").exists():
            from . import so_neste_pc
            result["publication"] = dict(status="local_only", situacao=so_neste_pc.LOCAL if so_neste_pc.is_private(vault) else NO_GIT)
            return result
        if not publish_now:  # o apply já gravou a intenção de publicação; o envio roda fora do hook
            result["publication"] = dict(status="scheduled")
            return result
        result["publication"] = publish(vault, result["paths"], "docs: aplica memória " + result["proposal"], push=False,
                                        automatic=automatic or bool(background))
    if result["publication"]["status"] != "scheduled":
        return result
    if background:
        from .publish_worker import notice, schedule
        previous = schedule(vault.root, background)
        if previous not in (None, "agendado"):  # segue pendente; a falha fica à vista
            result["publication"].update(falha=previous, aviso=notice(vault, previous))
        elif warning := privacy_notice(vault):
            result["publication"]["aviso"] = warning
    else:
        sent = publish(vault)
        # Outro processo pode ter enviado este commit entre a gravação e aqui.
        result["publication"] = dict(result["publication"], status="published") if sent["status"] == "unchanged" else sent
    return result


def adopt_remote(vault, explicit=False):
    """Commits daqui que o remoto não tem e que nenhuma pendência cobre: pede o envio deles. Lê arquivos e só abre o Git
    quando o remoto conhecido difere do commit atual. Num destino já em uso, esses commits são da pessoa e só vão com explicit."""
    folder, pending = vault.root / ".git", vault.local / "publication.json"
    if not folder.exists() or not has_remote(vault):
        return False
    if _record(vault).get("so_neste_pc"):
        _record(vault, so_neste_pc=False)  # o remoto voltou: se sumir de novo, a pessoa precisa saber
    if pending.exists() or unfinished_join(vault):
        return False
    head = _ref(folder, "HEAD")
    name = head.removeprefix("ref: ")
    if head.startswith("ref: refs/heads/") and _record(vault).get("url") in (None, remote_url(vault)):
        known = _ref(folder, "refs/remotes/origin/" + name.removeprefix("refs/heads/"))
        if known and (known == _ref(folder, name) or
                      not git(vault.root, "merge-base", "--is-ancestor", "HEAD", known, check=False).returncode or
                      not explicit and related(vault, known)):
            return False
    with vault.lock():
        head = git(vault.root, "rev-parse", "--verify", "HEAD", check=False)
        if pending.exists() or head.returncode or (vault.local / "transaction.json").exists() or unfinished_join(vault):
            return False
        write_json(pending, dict(paths=[], files={}, message="docs: envia a memória deste PC", commit=head.stdout.strip(), automatic=True))
    return True


JOIN = "juncao.json"  # junção com o remoto aberta por este programa, na pasta local


def _rebase(vault):
    return next((folder for name in ("rebase-merge", "rebase-apply") if (folder := vault.root / ".git" / name).exists()), None)


def unfinished_join(vault):
    """O que dizer quando uma junção com o remoto parou no meio; None quando não há nenhuma. Chamar sob a trava."""
    rebase, marker = _rebase(vault), vault.local / JOIN
    if marker.exists() and (rebase is None or _own_rebase(vault, rebase)):
        return "A junção com o remoto parou no meio. As gravações continuam salvas: rode `recover` e repita o comando."
    if rebase:
        return ("Há um rebase aberto em %s que não foi iniciado pela memória. Conclua com `git rebase --continue` ou desfaça com "
                "`git rebase --abort` nessa pasta e repita o comando." % vault.root)
    return None


def _own_rebase(vault, rebase):
    """O rebase aberto é o deste programa: a marca dele está na lista de passos que o Git guarda."""
    with contextlib.suppress(OSError, ValueError, KeyError):
        mark = read_json(vault.local / JOIN)["marca"]
        return any(path.is_file() and mark in path.read_text(encoding="utf-8", errors="replace")
                   for path in (rebase / "done", rebase / "git-rebase-todo"))
    return False


def _added_commits(vault, onto, before):
    """O histórico atual tem algo além dos commits daqui reaplicados: outro commit, ou um deles com o conteúdo resolvido à mão."""
    def commits(tip):
        span = onto + ".." + tip
        found = set(git(vault.root, "log", "--format=%at %ae %s", span).stdout.splitlines())
        patches = git(vault.root, "log", "--format=%x00%at %ae %s", "-p", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", span,
                      "--", ".", ":(exclude)views").stdout.split("\0")
        return found | set(map(_changes, patches))
    return bool(commits("HEAD") - commits(before))


def _changes(patch):
    """O que um commit muda: o endereço do trecho difere ao reaplicar; o texto dele, não. Pedir sem as visões, que são geradas."""
    return "\n".join(line for line in patch.splitlines() if not line.startswith(("index ", "@@")))


def _left_out(vault, onto, before):
    """Algum commit de antes da junção ficou sem o conteúdo dele no histórico atual, nem reaplicado nem já vindo do remoto."""
    def patches(span):
        text = git(vault.root, "log", "--format=%x00", "-p", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", span,
                   "--", ".", ":(exclude)views").stdout
        return {_changes(patch).strip() for patch in text.split("\0")}
    start = git(vault.root, "merge-base", onto, before).stdout.strip()
    differ = set(git(vault.root, "diff", "--no-renames", "--name-only", "-z", before, "HEAD", "--", ".", ":(exclude)views").stdout.split("\0")) - {""}
    if not differ:
        return False
    present = patches(start + "..HEAD")
    for commit in git(vault.root, "rev-list", onto + ".." + before).stdout.split():
        files = set(git(vault.root, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", commit).stdout.split("\0"))
        if files & differ and not patches("%s^!" % commit) <= present:
            return True
    return False


def _keep(vault, commit, name=None):
    ref = "refs/yabook/recuperado/" + (name or _stamp())
    git(vault.root, "update-ref", ref, commit)
    return "commits em %s (`git log %s`)" % (ref, ref)


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def _undo_join(vault):
    """Desfaz o rebase deste programa e devolve onde ficou a cópia do que mudou depois da parada; vazio se nada mudou.

    O `--abort` apagaria essas mudanças: sem a cópia pronta, nada é desfeito."""
    rebase = _rebase(vault)
    onto, before = ((rebase / name).read_text(encoding="utf-8").strip() for name in ("onto", "orig-head"))
    # AUTO_MERGE é a pasta como o Git a deixou no conflito; sem ele, o que não está em HEAD conta como mudança.
    tree = "AUTO_MERGE" if (vault.root / ".git/AUTO_MERGE").exists() else "HEAD"
    changed = [path for path in git(vault.root, "diff", "--no-renames", "--name-only", "-z", tree, "--", ".", ":(exclude)views").stdout.split("\0") if path]
    name, copies = _stamp(), []
    present = [path for path in changed if (vault.root / path).exists()]
    if present:
        folder = vault.local / "recuperado" / name
        for path in present:
            source, target = vault.root / path, folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if source.read_bytes() != target.read_bytes():
                raise ValueError("A cópia de %s não ficou igual; nada foi desfeito. Libere espaço no disco e repita `recover`" % path)
        copies.append("arquivos copiados em %s" % folder)
    if gone := set(changed) - set(present):
        copies.append("arquivos apagados, que voltaram: " + some(gone))
    if _added_commits(vault, onto, before):
        copies.append(_keep(vault, "HEAD", name))
    undone = git(vault.root, "rebase", "--abort", check=False)
    if undone.returncode:
        blocking = [line.strip() for line in undone.stderr.splitlines() if line.startswith("\t")]
        raise ValueError(" ".join(filter(None, (
            "A junção com o remoto não pôde ser desfeita: " + (
                "o Git não passa por cima de %s. Leve para outra pasta e repita `recover`." % some(blocking) if blocking else _reason(undone) + "."),
            COPIED % "; ".join(copies) if copies else ""))))
    return "; ".join(copies)


COPIED = "O que mudou depois da parada: %s. Compare e grave de novo o que faltar."


def _resume_join(vault):
    """Desfaz a junção que parou no meio ou conclui a que só faltou registrar; devolve o que dizer."""
    marker = vault.local / JOIN
    copies = _undo_join(vault) if _rebase(vault) else ""
    state = read_json(marker)
    message = "A junção com o remoto que parou no meio foi resolvida; nenhuma gravação se perdeu."
    if copies:
        message = "A junção com o remoto que parou no meio foi desfeita. " + COPIED % copies
    if git(vault.root, "rev-parse", "HEAD").stdout.strip() != state["antes"]:
        left_out = _left_out(vault, state["remoto"], state["antes"])
        joined = not git(vault.root, "merge-base", "--is-ancestor", state["remoto"], "HEAD", check=False).returncode
        if not joined or _added_commits(vault, state["remoto"], state["antes"]):
            message = "O histórico mudou por fora depois que a junção com o remoto parou; nada foi desfeito. Confira com `git log`."
        else:
            try:
                _finish_join(vault)
            except (OSError, ValueError) as error:
                raise ValueError("A junção com o remoto terminou inválida (%s). O estado de antes está no commit %s; nada foi "
                                 "descartado. Avise a pessoa." % (error, state["antes"])) from error
        if left_out:
            message = (message if message.startswith("O histórico") else "A junção com o remoto terminou.") + (
                " Parte do que estava salvo neste PC ficou fora do histórico atual, e foi guardada: %s. Compare e grave de novo o que "
                "faltar." % _keep(vault, state["antes"]))
    marker.unlink()
    return message


def _finish_join(vault):
    """Depois do rebase: confere a base, regenera as visões e aponta a publicação para o novo commit."""
    snapshot = vault._snapshot()
    vault.validate(snapshot)
    from .views import render_views, write_views
    changed = write_views(vault, snapshot)
    # Todas as visões geradas, e não só as de agora: uma tentativa que parou pode ter escrito parte. Outro arquivo não entra.
    git(vault.root, "add", "-A", "--", *sorted({*render_views(snapshot), *changed}), check=False)
    if git(vault.root, "diff", "--cached", "--name-only", "--", "views").stdout.strip():
        git(vault.root, "commit", "-m", VIEWS_MESSAGE, "--", "views")
    pending = vault.local / "publication.json"
    # O rebase muda o hash do commit pendente; o recibo acompanha o novo HEAD para o push.
    receipt = read_json(pending) if pending.exists() else dict(
        paths=[], message=VIEWS_MESSAGE, files={}, automatic=True)
    receipt.update(paths=sorted(set(receipt["paths"]) | set(changed)), commit=git(vault.root, "rev-parse", "HEAD").stdout.strip())
    write_json(pending, receipt)
    return changed


def recover(vault):
    """`recover` do comando: conclui a gravação interrompida e o commit que faltou; diz o que ainda impede."""
    with vault.writing(), vault.lock():
        result = vault.recover()
        lock = vault.root / ".git/index.lock"
        if lock.exists():
            return dict(result, status="locked", mensagem=locked(lock))
        stopped = unfinished_join(vault)
        if stopped and "`recover`" not in stopped:
            return dict(result, status="blocked", mensagem=stopped)
        if stopped:
            try:
                message = _resume_join(vault)
            except (OSError, ValueError) as error:
                return dict(result, status="blocked", mensagem=str(error))
            result = dict(result, status="recovered", mensagem=message)
    if (vault.local / "publication.json").exists():
        try:
            result = dict(result, publication=settle(vault))
        except (OSError, ValueError) as error:  # a resposta acima ainda precisa chegar: é ela que diz onde ficou a cópia
            result = dict(result, publication=dict(status="failed", error=str(error)))
        if result.get("status") == "unchanged":
            result["mensagem"] = "Nenhuma gravação ficou pela metade; havia uma publicação pendente, com o resultado em publication."
    elif result.get("status") != "unchanged":
        result["publication"] = dict(status="local_only", situacao=NO_GIT)
    return result


VIEWS_MESSAGE = "docs: regenera visões após sincronizar memória"


def reconcile(vault):
    """Alinha a base com o remoto quando outra máquina publicou: reaplica commits locais por cima,
    regenera visões geradas e atualiza a publicação pendente. Conflito em registros não é resolvido."""
    if not (vault.root / ".git").exists() or not has_remote(vault):
        return dict(status="local_only")
    with vault.lock():
        if stopped := unfinished_join(vault):
            raise ValueError(stopped)
    branch = git(vault.root, "branch", "--show-current").stdout.strip()
    target = destination(vault, branch, save=False)
    if target["status"] == "refused":
        return dict(status="refused", hint=target["motivo"])
    if git(vault.root, "fetch", "origin", branch, check=False).returncode:
        return dict(status="offline")
    if not related(vault, "origin/" + branch):  # destino já usado, mas trocado por outro conteúdo
        return dict(status="refused", hint=other_history(vault, remote_url(vault), "origin/" + branch)["motivo"])
    counts = git(vault.root, "rev-list", "--left-right", "--count", "HEAD...origin/" + branch, check=False).stdout.split()
    ahead, behind = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (0, 0)
    if not behind:
        return dict(status="up_to_date", ahead=ahead)
    with vault.writing(), vault.lock():
        if stopped := unfinished_join(vault):
            raise ValueError(stopped)
        if (vault.local / "transaction.json").exists():
            raise ValueError("Transação interrompida: uma gravação parou no meio. Rode `recover` e repita o sync")
        if pending_automatic(vault):
            return dict(status="pending_commit", hint="Conclua o publish fora do sandbox antes de sincronizar")
        clean(vault)
        if not ahead:
            git(vault.root, "merge", "--ff-only", "origin/" + branch)
            return dict(status="updated", behind=behind)
        conflicts, before = [], git(vault.root, "rev-parse", "HEAD").stdout.strip()
        marker = vault.local / JOIN
        mark = "yabook-" + uuid.uuid4().hex
        write_json(marker, dict(antes=before, marca=mark, remoto=git(vault.root, "rev-parse", "origin/" + branch).stdout.strip()))  # se este processo morrer daqui em diante, `recover` sabe que a junção é nossa
        rebase = git(vault.root, "-c", "core.editor=:", "-c", "rebase.backend=merge", "-c", "rebase.autoStash=false",
                     "-c", "rebase.instructionFormat=%s " + mark, "rebase", "origin/" + branch, check=False)
        while rebase.returncode:
            conflicts = git(vault.root, "diff", "--name-only", "--diff-filter=U").stdout.split()
            if not conflicts or any(not c.startswith("views/") for c in conflicts):
                copies = _undo_join(vault) if _rebase(vault) else ""
                marker.unlink()
                records = sorted({Path(c).stem for c in conflicts if not c.startswith("views/")})
                return dict(status="conflict", records=records, ahead=ahead, behind=behind,
                            hint="As duas máquinas alteraram os mesmos registros; a base local ficou como estava.",
                            **(dict(copia=COPIED % copies) if copies else {}))
            # Visões são derivadas dos JSON: qualquer lado serve, elas são regeneradas ao final.
            for path in conflicts:
                if git(vault.root, "checkout", "--theirs", "--", path, check=False).returncode:
                    git(vault.root, "rm", "-q", "--", path)  # apagada de um dos lados
            git(vault.root, "add", "-A", "--", *conflicts)
            rebase = git(vault.root, "-c", "core.editor=:", "rebase", "--continue", check=False)
        try:
            vault.validate(vault._snapshot())
        except (OSError, ValueError) as error:
            # Sem conflito de texto, mas inválido junto (ex.: relação para registro apagado na outra máquina).
            if _added_commits(vault, "origin/" + branch, before):
                raise  # commit de outra pessoa no meio: voltar atrás o tiraria do histórico
            git(vault.root, "reset", "--keep", before)
            marker.unlink()
            return dict(status="conflict", records=[], ahead=ahead, behind=behind,
                        hint="A junção com a outra máquina ficou inválida (%s); a base local ficou como estava." % error)
        changed = _finish_join(vault)
        marker.unlink()
    return dict(status="rebased", ahead=ahead, behind=behind, regenerated=changed)


def settle(vault, explicit=False):
    """Conclui publicação pendente; se o remoto divergiu, reconcilia antes de publicar de novo."""
    adopt_remote(vault, explicit)
    if not (vault.local / "publication.json").exists():
        return None
    result = publish(vault, explicit=explicit)
    if result.get("status") == "pending_push":
        reconciled = reconcile(vault)
        if reconciled["status"] in ("rebased", "updated"):
            result = publish(vault, explicit=explicit)
        elif reconciled["status"] == "refused":
            result.update(status="refused", motivo=reconciled["hint"])
        result["reconcile"] = reconciled
    return result
