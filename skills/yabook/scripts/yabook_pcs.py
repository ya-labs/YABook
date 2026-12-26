#!/usr/bin/env python3
"""Mantém os PCs da pessoa iguais, sem modelo (#925): faz uma rodada e sai. O agendador chama a cada 5 minutos.

Tasks e memória baixam e enviam pelos caminhos que já existem. O Docs só avança e envia commits prontos. No código,
busca, avança a branch principal com a pasta livre, guarda numa cópia privada as branches que só existem neste PC e
avisa. Nunca força envio, descarta ou esconde alteração, faz commit no Docs ou no código, apaga branch ou instala plugin.

Desligado por padrão. Opções em `pcs_iguais`, no config do YABook:
  ligado        true faz a rodada agendada valer
  olhar         true só registra o que faria
  repositorios  quais acompanhar: tasks, memoria, docs e codigo; sem a opção, os quatro
  codigo        pasta do repositório do YABook
  copia         repositório privado, dono/nome, que recebe as branches que só existem neste PC; sem ele, só avisa
  exige_termos  true não envia código sem a lista de termos restritos (`tasks.terms`)
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scheduler  # noqa: E402
import yabook_worktree  # noqa: E402
from memory_runtime import publish_worker  # noqa: E402
from memory_runtime.core import Vault  # noqa: E402
from memory_runtime.file_lock import file_lock  # noqa: E402
from memory_runtime.gitstore import reconcile  # noqa: E402
from memory_runtime.secrets_filter import FORMATS  # noqa: E402
from stdio_utf8 import utf8_stdio  # noqa: E402
from tasks_runtime import commands, conversations, init as task_init, processes, remote, rounds, sync_worker  # noqa: E402
from tasks_runtime.card_docs import _git, _reason, root_of  # noqa: E402
from tasks_runtime.doc_transfer import KEYS  # noqa: E402
from tasks_runtime.events import _machine  # noqa: E402
from tasks_runtime.precommit_hook import find_terms, load_terms  # noqa: E402
from tasks_runtime.store import TaskStore, atomic_write, data_lock  # noqa: E402
from tasks_runtime.working import duration  # noqa: E402

CONFIG = os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))
NAMES = dict(tasks="Tasks", memoria="Memória", docs="Docs", codigo="YABook")
OPERATIONS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")
# Ninguém responde a uma pergunta de senha aqui, e olhar não pode regravar o índice do Git.
QUIET_GIT = dict(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true", GCM_INTERACTIVE="never", SSH_ASKPASS_REQUIRE="never",
                 GIT_OPTIONAL_LOCKS="0")
LOCK_WAIT = 60
ROUND_LIMIT = 15 * 60
SLOW = 5 * 60  # segundos para enviar ou ler muitos commits
IDLE = 10 * 60  # segundos sem mudança para a pasta de código contar como livre
FORGOTTEN = 24 * 3600
WAIT = dict(parado=timedelta(hours=1), sem_commit=timedelta(minutes=30))  # antes disso, só tenta de novo
EVERY, STALE = timedelta(minutes=30), timedelta(minutes=45)
LOG_LINES = 3000
CWD = re.compile(rb'(?<!\\)"cwd":\s*("(?:[^"\\]|\\.)*")')


# Git -------------------------------------------------------------------------
def _ask(git, *args):
    """Saída do Git; falha vira erro, e o repositório fica para a próxima rodada."""
    result = git(*args)
    if result.returncode:
        raise ValueError(_reason(result))
    return result.stdout


def _halted(git, root):
    """Operação do Git pela metade, como a que fica quando o PC desliga no meio."""
    paths = _ask(git, "rev-parse", *(part for name in OPERATIONS for part in ("--git-path", name))).splitlines()
    return any((Path(root) / path).exists() for path in paths)


def _upstream(git):
    """(remoto, branch remota) que a branch atual acompanha, ou None."""
    head = git("symbolic-ref", "-q", "HEAD").stdout.strip()
    parts = _ask(git, "for-each-ref", "--format=%(upstream:remotename) %(upstream:remoteref)", head).split() if head else []
    return parts if len(parts) == 2 and parts[0] != "." else None


def _count(git, span):
    return int(_ask(git, "rev-list", "--count", span))


def _forward(git, target):
    """Só avanço simples. Um `merge.autoStash` ligado esconderia a alteração de quem usa a pasta."""
    return git("-c", "merge.autoStash=false", "merge", "-q", "--ff-only", target)


# Dados -----------------------------------------------------------------------
def tasks(cfg, root, found, say):
    data = cfg["tasks"]
    if not data.get("repository") or data.get("sync_automatico") is False:
        return
    store, git = TaskStore(root, data.get("terms")), _git(root)
    with data_lock(store.root, timeout=LOCK_WAIT):
        if _halted(git, root):
            found["interrompido"] = 1
            return
        before, request = _ask(git, "rev-parse", "HEAD"), sync_worker._read(store.root / "local", sync_worker.REQUEST)
        try:
            result = commands.sync(store.root, repository=data["repository"], confidential=data.get("confidential"))
        except commands.SyncConflict as conflict:
            found["conflito" if conflict.code == "conflito" else "revisao"] = 1
            say("Tasks: %s" % conflict)
            return
        sync_worker.settle(store, request)
        if result["pushed"] or _ask(git, "rev-parse", "HEAD") != before:
            say("Tasks: atualizado")


def memory(cfg, root, found, say):
    vault, git = Vault(root), _git(root)
    if not (vault.root / ".git").exists():
        return
    vault.local.mkdir(exist_ok=True)
    with contextlib.ExitStack() as stack:
        stream = stack.enter_context((vault.local / "publish-worker.lock").open("a+", encoding="utf-8"))
        try:
            stack.enter_context(file_lock(stream, blocking=False))
        except BlockingIOError:
            return  # o envio da própria memória está rodando
        with vault.lock():
            if _halted(git, root):
                found["interrompido"] = 1
                return
        before = _ask(git, "rev-parse", "HEAD")
        sent = publish_worker._send(vault)
        state = "conflict" if sent["status"] == "conflict" else reconcile(vault)["status"]
        if state == "rebased":
            sent = publish_worker._send(vault)
        if "conflict" in (state, sent["status"]):
            found["conflito"] = 1
            return
        if state in ("offline", "pending_commit") or sent["status"] not in publish_worker.DONE:
            raise ValueError(sent.get("error") or "sem acesso ao repositório da memória")
        if _count(git, "@{upstream}..HEAD"):
            found["revisao"] = 1  # commit feito à mão: o envio dele é da pessoa
        if sent["status"] == "published" or _ask(git, "rev-parse", "HEAD") != before:
            say("Memória: atualizada")


def docs(cfg, root, found, say):
    git = _git(root)
    if _halted(git, root):
        found["interrompido"] = 1
        return
    upstream = _upstream(git)
    if not upstream:
        found["revisao"] = 1
        return
    remote, branch = upstream
    _ask(git, "fetch", "-q", "--no-prune", remote)
    ahead, behind = _count(git, "@{upstream}..HEAD"), _count(git, "HEAD..@{upstream}")
    if ahead and behind:
        found["divergiu"] = 1  # juntar pediria um commit, e aqui nenhum é feito
        return
    if behind:
        moved = _forward(git, "@{upstream}")
        if moved.returncode:
            if not _ask(git, "status", "--porcelain").strip():
                raise ValueError(_reason(moved))
            found["sem_commit"] = 1
            return
        say("Docs: baixou %d commit(s)" % behind)
    if ahead:
        _ask(git, "push", "-q", remote, "HEAD:" + branch)
        say("Docs: enviou %d commit(s)" % ahead)


# Código ----------------------------------------------------------------------
def _same(path):
    return os.path.normcase(os.path.realpath(path))


def _chatting(folder):
    """Conversa recente do Claude ou do Codex que passou por esta pasta, pelo registro da própria conversa."""
    target, since = _same(folder), time.time() - conversations.HOURS * 3600
    recent = [path for path in (*conversations._files().values(), *rounds._codex_transcripts().values())
              if path.stat().st_mtime >= since]
    for path in recent:
        with path.open("rb") as stream:
            for line in stream:
                for raw in CWD.findall(line):
                    if (_same(json.loads(raw)) + os.sep).startswith(target + os.sep):
                        return True
    return False


def _touched(git, folder):
    limit = time.time() - IDLE
    marks = _ask(git, "rev-parse", "--git-path", "index", "--git-path", "HEAD", "--git-path", "logs/HEAD").splitlines()
    for name in [*marks, *filter(None, _ask(git, "ls-files", "-z").split("\0"))]:
        with contextlib.suppress(FileNotFoundError):
            if (Path(folder) / name).lstat().st_mtime > limit:
                return True
    return False


def busy(folder):
    """Motivo para não mexer nos arquivos desta pasta, ou vazio. O que não der para conferir também é motivo."""
    git = _git(folder)
    try:
        if _halted(git, folder):
            return "operação do Git pela metade"
        if _ask(git, "status", "--porcelain").strip():
            return "alteração sem commit"
        if _touched(git, folder):
            return "arquivo mudado há pouco"
        if yabook_worktree.users(folder):
            return "programa usando a pasta"
        return "conversa aberta na pasta" if _chatting(folder) else ""
    except (OSError, ValueError) as error:
        return "não deu para conferir (%s)" % error


def _principal(git):
    return git("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD").stdout.strip().removeprefix("origin/") or "main"


def _advance(git, places, say):
    name = _principal(git)
    local, remote = "refs/heads/" + name, "refs/remotes/origin/" + name
    if git("merge-base", "--is-ancestor", local, remote).returncode or not _count(git, local + ".." + remote):
        return
    place = next((item["pasta"] for item in places if item["branch"] == name), None)
    if place:
        if reason := busy(place):
            say("YABook: %s não foi atualizada: %s" % (name, reason))
            return
        moved = _forward(_git(place), remote)
    elif any(not item["branch"] and _halted(_git(item["pasta"]), item["pasta"]) for item in places):
        return  # uma pasta no meio de um rebase não diz de qual branch ele é
    else:  # nenhuma pasta aberta nela: só a referência anda, e o `fetch` recusa o que não for avanço simples
        moved = git("fetch", "-q", ".", remote + ":" + local)
    if moved.returncode:
        raise ValueError(_reason(moved))
    say("YABook: %s atualizada" % name)


def _forgotten(folder):
    """Alguma alteração sem commit parada há mais de um dia."""
    for entry in filter(None, _ask(_git(folder), "status", "--porcelain", "-z", "--no-renames").split("\0")):
        with contextlib.suppress(OSError):  # arquivo apagado não tem data
            if time.time() - (Path(folder) / entry[3:]).lstat().st_mtime > FORGOTTEN:
                return True
    return False


def _slow(root, *args, text=None):
    result = processes.run(["git", "-c", "core.quotepath=off", "-c", "log.showRoot=true", *args], cwd=root, timeout=SLOW, text=text)
    if result.returncode:
        raise ValueError(_reason(result))
    return result.stdout


# Cópia privada ---------------------------------------------------------------
def unsaved(root, known=()):
    """{branch: commit} das que têm commit fora de todos os remotos e dos commits de `known`, que já estão na cópia."""
    alone = set(_slow(root, "rev-list", "--ignore-missing", "--stdin", "--branches", "--not", "--remotes",
                      text="".join("^%s\n" % commit for commit in known)).split())
    tips = (line.split(" ", 1) for line in
            _slow(root, "for-each-ref", "--format=%(objectname) %(refname:lstrip=2)", "refs/heads").splitlines())
    return {name: tip for tip, name in tips if tip in alone}


def _changed(diff):
    """(linhas acrescentadas e retiradas, cabeçalhos) do diff. O contexto fica de fora: já existia e não é deste commit."""
    lines, headers, parents = [], [], 0
    for line in diff.split("\n"):
        if line.startswith("@@"):
            parents = len(line) - len(line.lstrip("@")) - 1  # a junção tem uma coluna por lado
        elif line.startswith("diff --"):
            parents = 0
        if not parents:
            headers.append(line)
        elif set("+-") & set(line[:parents]) and not line.startswith("@@"):
            lines.append(line[parents:])
    return "\n".join(lines), "\n".join(headers)


def _verdicts(root, tip, known, terms):
    """{commit: motivo para não enviar, ou vazio} de cada commit novo até `tip`. O valor achado nunca aparece."""
    mark = uuid.uuid4().hex
    shown = _slow(root, "log", "-p", "-c", "-U0", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--ignore-missing",
                  "--format=%s%%H%%n%%B%s" % (mark, mark), "--stdin", tip, "--not", "--remotes",
                  text="".join("^%s\n" % commit for commit in known)).replace("\0", "").split(mark)[1:]
    found = {}
    for about, diff in zip(shown[::2], shown[1::2]):
        commit, _, message = about.partition("\n")
        lines, headers = _changed(diff)
        text = message + "\n" + lines
        kind = "possível senha ou chave" if any(pattern.search(text) for pattern in (KEYS, *FORMATS)) else \
            "termo restrito" if find_terms(headers + "\n" + text, terms) else ""
        found[commit] = kind and "%s no commit %s" % (kind, commit[:10])
    return found


def _refusal(repository, listed, terms, required):
    """Motivo para não enviar código nenhum, ou vazio. Só vale a resposta clara de que o destino é privado."""
    if (listed or required) and not terms:
        return "falta a lista de termos restritos neste PC"
    try:
        private = (remote.info(repository) or {}).get("private") is True
    except (OSError, ValueError, subprocess.TimeoutExpired):
        private = False
    return "" if private else "não deu para confirmar que o repositório é privado"


def _target(git, heads, name, tip, now):
    """Nome na cópia: o que já existe e avança até `tip`, ou um novo. A branch reescrita ganha a data, e a antiga fica."""
    dated = re.compile(re.escape(name) + r"(-\d{4}-\d{2}-\d{2}(-\d{6})?)?")
    for head, commit in heads.items():
        if dated.fullmatch(head) and not git("merge-base", "--is-ancestor", commit, tip).returncode:
            return head
    return next(item for item in (name, name + now.strftime("-%Y-%m-%d"), name + now.strftime("-%Y-%m-%d-%H%M%S"))
                if item not in heads)


def keep(cfg, root, found, say, send=True):
    """Guarda na cópia privada as branches que só existem neste PC; sem cópia na configuração, só conta."""
    git, mine, data = _git(root), cfg.get("pcs_iguais") or {}, cfg.get("tasks") or {}
    repository, state = mine.get("copia"), cfg.get("_estado", {})
    if not repository:
        if alone := unsaved(root):
            found["so_aqui"] = len(alone)
        return
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("pcs_iguais.copia precisa estar no formato dono/nome")
    address = remote.url(repository)
    heads = {ref[len("refs/heads/"):]: commit for commit, ref in
             (line.split("\t") for line in _slow(root, "ls-remote", "--heads", address).splitlines())}
    alone, old, state["retidas"] = unsaved(root, heads.values()), state.get("retidas", {}), {}
    if not alone:
        return
    terms = load_terms(data.get("terms"))
    if reason := _refusal(repository, data.get("terms"), terms, mine.get("exige_termos")):
        found.update(copia=1, so_aqui=len(alone))
        say("YABook: nada foi guardado: " + reason)
        return
    known, verdicts, kept, held = list(heads.values()), {}, 0, 0
    # Uma branch retida só é lida de novo quando ela, os termos ou os filtros mudam.
    rules = repr((terms, [pattern.pattern for pattern in (KEYS, *FORMATS)]))
    for name, tip in alone.items():
        key = hashlib.sha256((tip + rules).encode()).hexdigest()
        reason = old[name][1] if old.get(name, [""])[0] == key else ""
        if not reason and find_terms(name, terms):
            reason = "termo restrito no nome"
        if not reason:
            verdicts.update(_verdicts(root, tip, [*known, *verdicts], terms))
            commits = _slow(root, "rev-list", "--ignore-missing", "--stdin", tip, "--not", "--remotes",
                            text="".join("^%s\n" % commit for commit in known)).split()
            # Commit sem conferência não sai: a falta dele em `verdicts` também segura a branch.
            reason = next(filter(None, (verdicts.get(commit, "commit sem conferência") for commit in reversed(commits))), "")
        if reason:
            held += 1
            state["retidas"][name] = [key, reason]
            say("YABook: %s não foi guardada: %s" % (name, reason))
            continue
        if send:
            head = _target(git, heads, "%s/%s" % (_machine(data.get("machine")), name), tip, datetime.now())
            try:
                _slow(root, "push", "-q", "--no-follow-tags", address, "%s:refs/heads/%s" % (tip, head))
            except ValueError as error:
                say("YABook: %s não foi guardada: %s" % (name, error))
                continue
            heads[head] = tip
        kept += 1
    if kept:
        say("YABook: %s %d %s na cópia privada" % ("guardou" if send else "guardaria", kept, "branch" if kept == 1 else "branches"))
    found.update({code: number for code, number in dict(retida=held, so_aqui=len(alone) - held - (kept if send else 0)).items() if number})


def _survey(git, root, found):
    """Avisos do código, só com leitura. Devolve as pastas do repositório."""
    if not (Path(root) / "skills/yabook/SKILL.md").is_file():
        raise ValueError("a pasta de `pcs_iguais.codigo` não é a do YABook")
    places = [item for item in yabook_worktree.worktrees(root) if Path(item["pasta"]).is_dir()]
    found.update({code: number for code, number in dict(
        interrompido=int(_halted(git, root)), esquecido=sum(_forgotten(item["pasta"]) for item in places)).items() if number})
    return places


def code(cfg, root, found, say):
    git = _git(root)
    fetched = git("fetch", "-q", "--no-prune", "origin")
    places = _survey(git, root, found)  # sem rede, os avisos deste PC continuam valendo
    if fetched.returncode:
        raise ValueError(_reason(fetched))
    try:
        keep(cfg, root, found, say)
    finally:  # a cópia parada não segura a atualização da principal
        _advance(git, places, say)


# Só olhar --------------------------------------------------------------------
def look(cfg, name, root, found, say):
    """Diz o que a rodada faria. Pergunta ao remoto sem buscar: nem as referências do Git mudam."""
    git = _git(root)
    if name == "codigo":
        places, branch = _survey(git, root, found), _principal(git)
        remote, target, local = "origin", "refs/heads/" + branch, "refs/heads/" + branch
    elif _halted(git, root):
        found["interrompido"] = 1
        return
    elif upstream := _upstream(git):
        (remote, target), local = upstream, "HEAD"
    else:
        found["revisao"] = 1
        return
    tip = _ask(git, "ls-remote", remote, target).split()[:1]
    news = bool(tip) and git("merge-base", "--is-ancestor", tip[0], local).returncode != 0  # commit desconhecido é novidade
    title = NAMES[name]
    if name == "codigo":
        if news:
            place = next((item["pasta"] for item in places if item["branch"] == branch), None)
            reason = busy(place) if place else ""
            say("%s: %s" % (title, "não atualizaria %s: %s" % (branch, reason) if reason else "atualizaria %s, se for avanço simples" % branch))
        keep(cfg, root, found, say, send=False)
        return
    ahead, dirty = _count(git, "@{upstream}..HEAD"), len(_ask(git, "status", "--porcelain").splitlines())
    if news and ahead and name == "docs":
        found["divergiu"] = 1
        return
    if dirty and name == "tasks":
        say("Tasks: gravaria e enviaria %d arquivo(s) alterado(s)" % dirty)
    if name == "memoria" and publish_worker.pending(Vault(root)):
        say("Memória: enviaria a gravação pendente")
    if news:
        say("%s: baixaria novidades%s" % (title, ", se as %d alterações sem commit deixarem" % dirty if dirty and name == "docs" else ""))
    if ahead:
        say("%s: enviaria %d commit(s)" % (title, ahead))


# Situação --------------------------------------------------------------------
def _moment(value):
    return datetime.fromisoformat(value)


def _minutes(since, now):
    return max(0, int((now - since).total_seconds() // 60))


def describe(item, now):
    """Texto do aviso. O arquivo sincronizado leva só o código dele: nome de branch ou de arquivo poderia ter termo restrito."""
    name, number = NAMES.get(item["repositorio"], item["repositorio"]), item.get("quantidade", 1)
    since = duration(_minutes(_moment(item["desde"]), now))
    return dict(
        conflito="%s com conflito para resolver" % name,
        divergiu="%s mudou nos dois PCs e falta juntar" % name,
        interrompido="%s com uma operação do Git pela metade" % name,
        parado="%s sem enviar nem receber %s" % (name, since),
        sem_commit="%s parado %s: alteração sem commit" % (name, since),
        esquecido="trabalho sem commit há mais de um dia em %d %s" % (number, "pasta" if number == 1 else "pastas"),
        so_aqui="falta guardar %d %s" % (number, "branch" if number == 1 else "branches"),
        retida="%d %s sem guardar: possível senha ou termo restrito" % (number, "branch" if number == 1 else "branches"),
        copia="cópia privada precisa de conferência",
    ).get(item["codigo"], "%s precisa de conferência" % name)


def _notices(state, results, now):
    """Avisos que já passaram da espera. `desde` guarda quando cada problema começou."""
    old, state["desde"], notices = state.get("desde", {}), {}, []
    for name, found in results.items():
        for problem, number in found.items():
            key = name + ":" + problem
            since = state["desde"][key] = old.get(key) or now.isoformat(timespec="seconds")
            if now - _moment(since) >= WAIT.get(problem, timedelta()):
                notices.append(dict(repositorio=name, codigo=problem, desde=since, quantidade=number))
    return notices


def publish(store, machine, notices, complete, now):
    """Grava `situacao/<maquina>.json` quando muda ou a cada 30 minutos. As outras chaves do arquivo são de outros programas."""
    path = store.root / "situacao" / (_machine(machine) + ".json")
    with data_lock(store.root, timeout=LOCK_WAIT):
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            content = {}
        old = content.get("sincronizacao") or {}
        if old.get("avisos") == notices and now - _moment(old["em"]) < EVERY:
            return False
        content["sincronizacao"] = dict(em=now.isoformat(timespec="seconds"), em_dia=complete, avisos=notices)
        text = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
        if find_terms(path.name + "\n" + text, store.terms):
            raise ValueError("a situação deste PC tem um termo restrito e não foi gravada")
        atomic_write(path, text)
    return True


def _clock(moment, now):
    moment = moment.astimezone(now.tzinfo)
    day = {0: "", 1: " de ontem"}.get((now.date() - moment.date()).days, moment.strftime(" de %d/%m"))
    return moment.strftime("às %Hh%M") + day


def situation(root, now=None):
    """A linha da situação e, abaixo dela, os PCs sem notícia."""
    now, parts, silent = now or datetime.now().astimezone(), [], []
    for path in sorted((Path(root) / "situacao").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))["sincronizacao"]
            last, name = _moment(data["em"]), path.stem.capitalize()
            if data["avisos"]:
                parts.append("%s: %s" % (name, "; ".join(describe(item, now) for item in data["avisos"])))
            else:
                parts.append("%s em dia %s" % (name, _clock(_moment(data["em_dia"]), now)) if data["em_dia"]
                             else name + " ainda não completou uma rodada")
        except (OSError, ValueError, KeyError, TypeError):
            continue  # arquivo de outro programa ou de outra versão
        if now - last > STALE:
            silent.append("%s sem notícia %s" % (name, duration(_minutes(last, now))))
    return [" · ".join(parts) or "Nenhum PC gravou a situação ainda", *silent]


# Rodada ----------------------------------------------------------------------
STEPS = dict(memoria=memory, docs=docs, codigo=code, tasks=tasks)


def folders(cfg):
    """Os repositórios escolhidos que existem na configuração; nenhum outro é aberto."""
    mine = cfg.get("pcs_iguais") or {}
    chosen = mine.get("repositorios", list(NAMES))
    if not isinstance(chosen, list) or set(chosen) - set(NAMES):
        raise ValueError("pcs_iguais.repositorios aceita: " + ", ".join(NAMES))
    known = dict(tasks=(cfg.get("tasks") or {}).get("root"), memoria=cfg.get("memory_root"),
                 docs=root_of(dict(plano=cfg.get("plano") or {})), codigo=mine.get("codigo"))
    return {name: Path(known[name]).expanduser() for name in STEPS if name in chosen and known[name]}


def _folder(config):
    return Path(config).expanduser().parent / "pcs-iguais"


def _each(cfg, action, say):
    """Cada repositório por si: a falha de um vira o motivo dele e não para os outros."""
    results = {}
    for name, root in folders(cfg).items():
        found = results[name] = {}
        try:
            action(name, root, found)
        except Exception as error:  # noqa: BLE001
            found["parado"] = 1
            say("%s: %s" % (NAMES[name], error))
    return results


def round_once(config, only_look=False, now=None):
    """Uma rodada; devolve as linhas do que foi feito, ou do que seria, e dos avisos."""
    os.environ.update(QUIET_GIT)
    cfg, now, lines = task_init.read_config(config), now or datetime.now().astimezone(), []
    mine = cfg.get("pcs_iguais") or {}
    if only_look or mine.get("olhar"):
        results = _each(cfg, lambda name, root, found: look(cfg, name, root, found, lines.append), lines.append)
        return lines + [describe(dict(repositorio=name, codigo=problem, desde=now.isoformat(), quantidade=number), now)
                        for name, found in results.items() for problem, number in found.items() if problem != "parado"]
    if mine.get("ligado") is not True:
        return ["Desligado neste PC."]
    folder = _folder(config)
    folder.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        stream = stack.enter_context((folder / "trava").open("a+", encoding="utf-8"))
        try:
            stack.enter_context(file_lock(stream, blocking=False))
        except BlockingIOError:
            return ["Outra rodada está em andamento."]
        path = folder / "estado.json"
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            state = {}
        cfg["_estado"] = state  # só nesta rodada: `keep` lembra o que já conferiu
        results = _each(cfg, lambda name, root, found: STEPS[name](cfg, root, found, lines.append), lines.append)
        notices = _notices(state, results, now)
        if not any(set(found) - {"esquecido", "so_aqui", "retida", "copia"} for found in results.values()):
            state["em_dia"] = now.isoformat(timespec="seconds")
        atomic_write(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        data = cfg.get("tasks") or {}
        if data.get("root"):
            try:
                store = TaskStore(data["root"], data.get("terms"))
                if publish(store, data.get("machine"), notices, state.get("em_dia"), now) and results.get("tasks") == {}:
                    tasks(cfg, store.root, {}, lambda text: None)  # leva a situação ao outro PC já nesta rodada
            except (OSError, ValueError) as error:  # sem gravar agora, a próxima rodada tenta de novo
                lines.append("Situação: %s" % error)
        return lines + [describe(item, now) for item in notices]


# Agendador -------------------------------------------------------------------
LAUNCHER = '''"""Gerado por `yabook_pcs.py ligar`. Cada atualização do plugin muda a pasta: chama a versão mais nova que houver."""
import re
import runpy
import sys
from pathlib import Path

script = Path(%r)
if re.fullmatch(r"\\d+(\\.\\d+)+", script.parents[3].name):
    found = [path for path in script.parents[4].glob("*/skills/yabook/scripts/" + script.name)
             if re.fullmatch(r"\\d+(\\.\\d+)+", path.parents[3].name)]
    script = max(found, key=lambda path: [int(part) for part in path.parents[3].name.split(".")])
sys.path.insert(0, str(script.parent))
runpy.run_path(str(script), run_name="__main__")
'''


def scheduled(config):
    """Chamada do agendador: roda com prazo e guarda o resultado. O `pythonw` não tem janela, mas os `git` abertos por ele
    teriam; por isso a rodada é de um `python` com a janela escondida, que os `git` herdam."""
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    try:
        result = processes.run([str(python), str(Path(__file__).resolve()), "--config", str(config), "rodar"],
                               timeout=ROUND_LIMIT, creationflags=scheduler.NO_WINDOW)
        text = result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        text = "A rodada passou de %d minutos e foi encerrada" % (ROUND_LIMIT // 60)
    path, stamp = _folder(config) / "registro.log", datetime.now().strftime("%Y-%m-%d %H:%M ")
    if text.strip():
        old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        atomic_write(path, "\n".join([*old, *(stamp + line for line in text.splitlines())][-LOG_LINES:]) + "\n")


def turn_on(config, only_look=False, chosen=None, code_folder=None, copy=None, terms=False):
    config = Path(config).expanduser().resolve()
    cfg = task_init.read_config(config)
    mine = dict(cfg.get("pcs_iguais") or {}, ligado=True, olhar=only_look)
    if chosen:
        mine["repositorios"] = chosen
    if code_folder:
        mine["codigo"] = str(Path(code_folder).expanduser().resolve())
    if copy:
        mine["copia"] = copy
    if terms:
        mine["exige_termos"] = True
    cfg["pcs_iguais"] = mine
    found = folders(cfg)
    if not found:
        raise ValueError("Nenhum dos repositórios está na configuração deste PC")
    python, launcher = Path(sys.executable), _folder(config) / "iniciar.py"
    if os.name == "nt":
        python = python.with_name("pythonw.exe")
        if not python.is_file():
            raise ValueError("Falta o pythonw.exe ao lado do Python; sem ele, uma janela piscaria a cada rodada")
    atomic_write(launcher, LAUNCHER % str(Path(__file__).resolve()))
    system = scheduler.on([python, launcher, "--config", config, "agendado"])
    task_init.write_config(config, cfg)
    return "Ligado no %s, a cada %d minutos%s: %s" % (system, scheduler.MINUTES, ", só olhando" if only_look else "",
                                                     ", ".join(NAMES[name] for name in found))


def turn_off(config):
    cfg = task_init.read_config(config)
    if cfg.get("pcs_iguais"):  # primeiro a configuração: se o agendador falhar, a rodada já não faz nada
        cfg["pcs_iguais"].update(ligado=False, olhar=False)
        task_init.write_config(config, cfg)
    return "Desligado no %s" % scheduler.off()


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=CONFIG)
    sub = parser.add_subparsers(dest="acao", required=True)
    sub.add_parser("rodar", help="Faz uma rodada").add_argument("--olhar", action="store_true", help="Só diz o que faria")
    sub.add_parser("situacao", help="Mostra se cada PC está em dia, e desde quando")
    start = sub.add_parser("ligar", help="Agenda a rodada a cada 5 minutos neste PC")
    start.add_argument("--olhar", action="store_true", help="A rodada agendada só registra o que faria")
    start.add_argument("--so", nargs="+", choices=list(NAMES), help="Acompanha só estes repositórios")
    start.add_argument("--codigo", help="Pasta do repositório do YABook")
    start.add_argument("--copia", help="Repositório privado, dono/nome, para as branches que só existem neste PC")
    start.add_argument("--exigir-termos", action="store_true", help="Sem a lista de termos restritos, não envia código")
    sub.add_parser("desligar", help="Tira do agendador")
    sub.add_parser("agendado", help="Usado pelo agendador")
    args = parser.parse_args(argv)
    try:
        if args.acao == "rodar":
            lines = round_once(args.config, args.olhar)
        elif args.acao == "situacao":
            cfg = task_init.read_config(args.config)
            if not (cfg.get("tasks") or {}).get("root"):
                raise ValueError("O Tasks não está configurado neste PC")
            lines = situation(Path(cfg["tasks"]["root"]).expanduser())
        elif args.acao == "agendado":
            lines = scheduled(args.config) or []
        else:
            lines = [turn_on(args.config, args.olhar, args.so, args.codigo, args.copia, args.exigir_termos)
                     if args.acao == "ligar" else turn_off(args.config)]
    except (OSError, ValueError) as error:
        print("PCs iguais: %s" % error, file=sys.stderr)
        return 1
    if lines:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
