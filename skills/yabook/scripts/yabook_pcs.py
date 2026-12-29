#!/usr/bin/env python3
"""Mantém os PCs da pessoa iguais, sem modelo (#1012): faz uma rodada e sai. O agendador chama a cada 5 minutos.

Tasks e memória baixam e enviam pelos caminhos que já existem. O Docs só avança e envia commits prontos.
Nunca força envio, descarta ou esconde alteração, faz commit no Docs, apaga branch ou instala plugin.

Desligado por padrão. Opções em `pcs_iguais`, no config do YABook:
  ligado        true faz a rodada agendada valer
  olhar         true só registra o que faria
  repositorios  quais acompanhar: tasks, memoria e docs; sem a opção, os três
  exigir_termos true só envia o Docs com a lista de termos restritos (`tasks.terms`); sem a opção, avisa e envia.
                No pedido à mão, a lista é sempre exigida
  janela        a rodada automática ligada pela janela do YABook: `partes`, as únicas que ela percorre, e `agendador`.
                Não usa `ligado`: uma versão anterior, que não conhece esta opção, faria a rodada das três partes.
                Só sincroniza; não publica a situação deste PC
"""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scheduler  # noqa: E402
from docs_guard import Checked, _secret, ask as _ask, leak as _leak  # noqa: E402,F401
from memory_runtime import publish_worker  # noqa: E402
from memory_runtime.core import Vault  # noqa: E402
from memory_runtime.file_lock import file_lock  # noqa: E402
from memory_runtime.gitstore import VIEWS_MESSAGE, reconcile  # noqa: E402
from stdio_utf8 import utf8_stdio  # noqa: E402
from tasks_runtime import commands, init as task_init, processes, remote, sync_worker  # noqa: E402
from tasks_runtime.card_docs import DocsBusy, _git, _reason, docs_lock, root_of  # noqa: E402
from tasks_runtime.pc_situation import NAMES, SEM_TERMOS, describe, lines as situation, moment, publish  # noqa: E402
from tasks_runtime.precommit_hook import load_terms  # noqa: E402
from tasks_runtime.store import TaskStore, atomic_write, data_lock  # noqa: E402

OPERATIONS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")
# Ninguém responde a uma pergunta de senha aqui, e olhar não pode regravar o índice do Git.
QUIET_GIT = dict(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="true", GCM_INTERACTIVE="never", SSH_ASKPASS_REQUIRE="never",
                 GIT_OPTIONAL_LOCKS="0")
SCRIPT = Path(__file__).resolve()
LOCK_WAIT = 60
ROUND_LIMIT = 15 * 60
WAIT = dict(parado=timedelta(hours=1), sem_commit=timedelta(minutes=30), ocupado=timedelta(minutes=30))  # antes disso, só tenta de novo
LOG_LINES = 3000
QUIET = 3 * 60  # o Docs só avança com a pasta parada por este tempo
# Motivos de uma parte sair sem sincronizar; a janela do YABook trata estes de forma própria.
TURNED_OFF, ONLY_HERE = "o envio automático do Tasks está desligado", "a base fica só neste PC"
SENDING, FIRST_SEND = "o envio da própria memória está rodando", "falta o primeiro envio, que é feito pela própria memória"


# Git -------------------------------------------------------------------------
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
    return git("-c", "merge.autoStash=false", "merge", "-q", "--ff-only", "--no-overwrite-ignore", target)


# Dados -----------------------------------------------------------------------
def tasks(cfg, root, found, say):
    data = cfg["tasks"]
    if not data.get("repository"):
        return "falta dizer na configuração para qual repositório enviar"
    if data.get("sync_automatico") is False:
        return TURNED_OFF
    store, git = TaskStore(root, data.get("terms")), _git(root)
    with data_lock(store.root, timeout=LOCK_WAIT):
        if _halted(git, root):
            found["interrompido"] = 1
            say("Tasks: " + commands.STOPPED)
            return
        before, request = _ask(git, "rev-parse", "HEAD"), sync_worker._read(store.root / "local", sync_worker.REQUEST)
        try:
            result = commands.sync(store.root, repository=data["repository"], confidential=data.get("confidential"))
        except commands.SyncConflict as conflict:
            found["conflito" if conflict.code == "conflito" else "interrompido" if _halted(git, root) else "revisao"] = 1
            say("Tasks: %s" % conflict)
            return
        sync_worker.settle(store, request)
        if result["pushed"] or _ask(git, "rev-parse", "HEAD") != before:
            say("Tasks: atualizado")


def _manual(git, vault):
    """Commits da memória à espera de envio que não vieram da gravação automática: enviá-los é decisão da pessoa.

    O recibo não basta: `reconcile` cria um automático para qualquer commit que refaz. Vale a mensagem e os arquivos dele."""
    receipt = publish_worker.pending(vault) or {}
    batches = [receipt, *receipt.get("anteriores", ())] if receipt.get("commit") else []
    known = [(batch["message"], {Path(path).as_posix() for path in batch["paths"]}) for batch in batches]
    known += [(VIEWS_MESSAGE, {path for _, paths in known for path in paths})]
    count = 0
    for line in _ask(git, "log", "--format=%H %s", "@{upstream}..HEAD").splitlines():
        commit, _, subject = line.partition(" ")
        files = set(filter(None, _ask(git, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", commit).split("\0")))
        count += not any(subject == message and files <= paths for message, paths in known)
    return count


def memory(cfg, root, found, say):
    vault, git = Vault(root), _git(root)
    if not (vault.root / ".git").exists():
        return ONLY_HERE
    vault.local.mkdir(exist_ok=True)
    with contextlib.ExitStack() as stack:
        stream = stack.enter_context((vault.local / "publish-worker.lock").open("a+", encoding="utf-8"))
        try:
            stack.enter_context(file_lock(stream, blocking=False))
        except BlockingIOError:
            return SENDING
        with vault.lock():
            if _halted(git, root):
                found["interrompido"] = 1
                return
        if not _upstream(git):
            return FIRST_SEND  # ou a base é só deste PC
        if number := _manual(git, vault):
            found["manual"] = number
            return
        before = _ask(git, "rev-parse", "HEAD")
        sent = publish_worker._send(vault)
        state = "conflict" if sent["status"] == "conflict" else reconcile(vault)["status"]
        if state == "rebased":
            sent = publish_worker._send(vault)
        if "conflict" in (state, sent["status"]):
            found["conflito"] = 1
            return
        if state == "refused":
            raise ValueError("O destino da memória foi recusado. Confira o endereço e se o repositório é privado")
        if state in ("offline", "pending_commit") or sent["status"] not in publish_worker.DONE:
            raise ValueError(sent.get("error") or sent.get("motivo") or "sem acesso ao repositório da memória")
        if sent["status"] == "published" or _ask(git, "rev-parse", "HEAD") != before:
            say("Memória: atualizada")


def _slug(address):
    """dono/nome de um endereço do GitHub; vazio para qualquer outro, que não dá para conferir."""
    found = re.fullmatch(r"(?:https://github\.com/|(?:ssh://)?git@github\.com[:/])([\w-]+/[\w.-]+?)(?:\.git)?/?", address)
    return found[1] if found else ""


def _refusal(cfg, git, root, name, span, save=True):
    """(código, motivo) para não enviar o Docs, ou None. Só vale a resposta clara de que o destino é privado."""
    listed = (cfg.get("tasks") or {}).get("terms")
    terms = load_terms(listed)
    if not terms and (listed or (cfg.get("pcs_iguais") or {}).get("exigir_termos")):
        return "falta_termos", "falta a lista de termos restritos neste PC"
    for address in _ask(git, "remote", "get-url", "--push", "--all", name).splitlines():
        slug = _slug(address)
        if not slug or (remote.info(slug) or {}).get("private") is not True:
            return "destino", "não deu para confirmar que o destino é privado"
    checked = Checked(git, root, terms)
    reason = _leak(git, span, terms, checked)
    if save:
        checked.save()
    return ("retido", reason) if reason else None


def release(config, commit):
    """Libera o envio de um commit retido por engano, a pedido da pessoa. Vale só para ele, neste PC."""
    cfg = task_init.read_config(config)
    root = folders(cfg).get("docs")
    if not root:
        raise ValueError("O Docs não está na configuração deste PC")
    git = _git(root)
    checked = Checked(git, root, load_terms((cfg.get("tasks") or {}).get("terms")))
    commit = _ask(git, "rev-parse", "--verify", "--end-of-options", commit + "^{commit}").strip()
    if not checked.found.get(commit):
        raise ValueError("O commit %s não está retido" % commit[:10])
    checked.released.append(commit)
    checked.save()
    return "Liberado o commit %s (%s); vai na próxima rodada" % (commit[:10], checked.found[commit])


def _in_use(git, root):
    """Se alguém gravou página ou fez commit no Docs há pouco. Baixar agora poderia fazer falhar o commit que vem em seguida."""
    pages = _ask(git, "ls-files", "-m", "-o", "--exclude-standard", "-z").split("\0")
    for path in [_ask(git, "rev-parse", "--git-path", "index").strip(), *filter(None, pages)]:
        with contextlib.suppress(OSError):  # página apagada
            if 0 <= time.time() - (Path(root) / path).stat().st_mtime < QUIET:
                return True
    return False


def _without_terms(cfg):
    return not (cfg.get("tasks") or {}).get("terms")


def docs(cfg, root, found, say):
    if _without_terms(cfg):
        found["sem_termos"] = 1  # envia, mas a pessoa precisa saber que ninguém confere nome de empresa ou cliente
    root = Path(_ask(_git(root), "rev-parse", "--show-toplevel").strip())  # a configuração pode apontar uma pasta dentro do Docs
    git = _git(root)
    if _halted(git, root):
        found["interrompido"] = 1
        return
    upstream = _upstream(git)
    if not upstream:
        found["revisao"] = 1
        return
    source, branch = upstream
    _ask(git, "fetch", "-q", "--no-prune", source)
    tip = _ask(git, "rev-parse", "HEAD").strip()  # só vai o que foi conferido, mesmo com um commit novo no meio
    ahead, behind = _count(git, "@{upstream}.." + tip), _count(git, tip + "..@{upstream}")
    if ahead and behind:
        found["divergiu"] = 1  # juntar pediria um commit, e aqui nenhum é feito
        return
    if behind:
        try:
            with docs_lock(root, 0):
                moved = None if _in_use(git, root) else _forward(git, "@{upstream}")
        except DocsBusy:
            moved = None
        if not moved:
            found["ocupado"] = 1
            return
        if moved.returncode:
            names = [line.strip() for line in moved.stderr.splitlines() if line.startswith("\t")]  # os que seriam trocados
            ignored = git("ls-files", "-o", "-i", "--exclude-standard", "--", *names).stdout.splitlines() if names else []
            if ignored:
                found["ignorado"] = 1
                say("Docs: não baixou, porque trocaria arquivo ignorado deste PC: " + ", ".join(ignored))
                return
            if not _ask(git, "status", "--porcelain").strip():
                raise ValueError(_reason(moved))
            found["sem_commit"] = 1
            return
        say("Docs: baixou %d commit(s)" % behind)
    if ahead:
        if refused := _refusal(cfg, git, root, source, "@{upstream}.." + tip):
            found[refused[0]] = 1
            say("Docs: não enviou: " + refused[1])
            return
        _ask(git, "push", "-q", "--no-follow-tags", "--no-recurse-submodules", source, tip + ":" + branch)
        say("Docs: enviou %d commit(s)" % ahead)


# Só olhar --------------------------------------------------------------------
def look(cfg, name, root, found, say):
    """Diz o que a rodada faria. Pergunta ao remoto sem buscar: nem as referências do Git mudam."""
    git = _git(root)
    if _halted(git, root):
        found["interrompido"] = 1
        return
    upstream = _upstream(git)
    if not upstream:
        if name != "memoria":  # a memória pode ficar só neste PC
            found["revisao"] = 1
        return
    tip = _ask(git, "ls-remote", *upstream).split()[:1]
    news = bool(tip) and git("merge-base", "--is-ancestor", tip[0], "HEAD").returncode != 0  # commit desconhecido é novidade
    title = NAMES[name]
    ahead, dirty = _count(git, "@{upstream}..HEAD"), len(_ask(git, "status", "--porcelain").splitlines())
    if name == "docs" and _without_terms(cfg):
        found["sem_termos"] = 1
    if news and ahead and name == "docs":
        found["divergiu"] = 1
        return
    if dirty and name == "tasks":
        say("Tasks: gravaria e enviaria %d arquivo(s) alterado(s)" % dirty)
    if name == "memoria" and (number := _manual(git, Vault(root))):
        found["manual"] = number
        return
    if name == "memoria" and publish_worker.pending(Vault(root)):
        say("Memória: enviaria a gravação pendente")
    if news:
        say("%s: baixaria novidades%s" % (title, ", se as %d alterações sem commit deixarem" % dirty if dirty and name == "docs" else ""))
    if ahead and name == "docs" and (refused := _refusal(cfg, git, root, upstream[0], "@{upstream}..HEAD", save=False)):
        found[refused[0]] = 1
        say("Docs: não enviaria: " + refused[1])
    elif ahead:
        say("%s: enviaria %d commit(s)" % (title, ahead))


# Rodada ----------------------------------------------------------------------
STEPS = dict(memoria=memory, docs=docs, tasks=tasks)


def _notices(state, results, now):
    """Avisos que já passaram da espera. `desde` guarda quando cada problema começou."""
    old, state["desde"], notices = state.get("desde", {}), {}, []
    for name, found in results.items():
        for problem, number in found.items():
            key = name + ":" + problem
            since = old.get(key)
            if not since or moment(since) > now:  # data futura, de um relógio adiantado, esconderia o aviso até lá
                since = now.isoformat(timespec="seconds")
            state["desde"][key] = since
            if now - moment(since) >= WAIT.get(problem, timedelta()):
                notices.append(dict(repositorio=name, codigo=problem, desde=since, quantidade=number))
    return notices


def folders(cfg):
    """Os repositórios escolhidos que existem na configuração; nenhum outro é aberto."""
    mine = cfg.get("pcs_iguais") or {}
    chosen = mine.get("repositorios", list(NAMES))
    if not isinstance(chosen, list) or set(chosen) - set(NAMES):
        raise ValueError("pcs_iguais.repositorios aceita: " + ", ".join(NAMES))
    known = dict(tasks=(cfg.get("tasks") or {}).get("root"), memoria=cfg.get("memory_root"),
                 docs=root_of(dict(plano=cfg.get("plano") or {})))
    return {name: Path(known[name]).expanduser() for name in STEPS if name in chosen and known[name]}


def _folder(config):
    return Path(config).expanduser().parent / "pcs-iguais"


def _progress(path, results, skipped, current):
    """Até onde a rodada foi, para a janela do YABook. Sem conseguir gravar, a rodada segue."""
    with contextlib.suppress(OSError):
        atomic_write(path, json.dumps(dict(em=datetime.now().astimezone().isoformat(), agora=current,
                                           feitas={name: [*sorted(found), *(["pulou"] if name in skipped else [])] for name, found in results.items()})))


def _each(cfg, action, say, skipped=None, step=None):
    """Cada repositório por si: a falha de um vira o motivo dele e não para os outros.

    `skipped` recebe o motivo de quem saiu sem sincronizar. Não é problema, mas também não é estar em dia.
    `step` é chamado antes de cada parte, com o que já terminou."""
    results, skipped = {}, {} if skipped is None else skipped
    for name, root in folders(cfg).items():
        if step:
            step(results, name)
        found = results[name] = {}
        try:
            if reason := action(name, root, found):
                skipped[name] = reason
        except Exception as error:  # noqa: BLE001
            found["parado"] = 1
            say("%s: %s" % (NAMES[name], error))
    return results


def _record(state, results, skipped, lines, now):
    """O que aconteceu com cada repositório na última rodada, para a janela do YABook. Fica só neste PC."""
    state["partes"] = {**(state.get("partes") or {}), **{name: dict(
        em=now.isoformat(timespec="seconds"), codigos=sorted(found), pulou=skipped.get(name),
        linhas=[line.partition(": ")[2] for line in lines if line.startswith(NAMES[name] + ": ")])
        for name, found in results.items()}}


def round_once(config, only_look=False, now=None, asked=None):
    """Uma rodada; devolve as linhas do que foi feito, ou do que seria, e dos avisos.

    `asked` é o pedido da pessoa agora, com os repositórios escolhidos: vale mesmo com a rodada agendada desligada ou só olhando."""
    os.environ.update(QUIET_GIT)
    cfg, now, lines = task_init.read_config(config), now or datetime.now().astimezone(), []
    mine = cfg.get("pcs_iguais") or {}
    window = asked is None and not only_look and mine.get("ligado") is not True and mine.get("janela")
    shared = mine.get("ligado") is True and not mine.get("olhar")
    if window:
        cfg["pcs_iguais"] = mine = dict(mine, ligado=True, olhar=False, repositorios=[name for name in folders(cfg) if name in window["partes"]])
    if asked is not None:
        if cfg.get("tasks"):  # quem desligou o envio automático conta com o pedido à mão
            cfg["tasks"] = dict(cfg["tasks"], sync_automatico=True)
        chosen = [name for name in folders(cfg) if not asked or name in asked]
        cfg["pcs_iguais"] = mine = dict(mine, ligado=True, olhar=False, repositorios=chosen,
                                         exigir_termos=True)  # quem clica pode nem saber que o Docs vai junto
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
        skipped, doing = {}, folder / "andamento.json"
        results = _each(cfg, lambda name, root, found: STEPS[name](cfg, root, found, lines.append), lines.append, skipped,
                        lambda done, name: _progress(doing, done, skipped, name))
        with contextlib.suppress(OSError):
            doing.unlink(missing_ok=True)
        # a rodada agendada que pula uma parte não apaga o resultado que a pessoa viu ao pedir à mão
        before = state.get("partes") or {}
        held = {name for name in skipped if asked is None and name in before and not before[name].get("pulou")}
        _record(state, {name: found for name, found in results.items() if name not in held}, skipped, lines, now)
        keep = held | ((set(NAMES) - set(results)) if asked or window else set())
        kept = {key: since for key, since in (state.get("desde") or {}).items() if key.partition(":")[0] in keep}
        notices = _notices(state, results, now)
        state["desde"].update(kept)
        if asked:  # rodada de uma parte só: não apaga os avisos das outras nem diz que o PC inteiro está em dia
            atomic_write(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
            return lines + [describe(item, now) for item in notices]
        if not any(set(found) - {"sem_termos"} for found in results.values()):
            state["em_dia"] = now.isoformat(timespec="seconds")
        elif state.get("em_dia") and moment(state["em_dia"]) > now:
            state["em_dia"] = None
        atomic_write(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        data = cfg.get("tasks") or {}
        # sem a rodada agendada, a situação envelheceria e os outros PCs veriam este como "sem notícia"
        if shared and data.get("root"):
            try:
                store = TaskStore(data["root"], data.get("terms"))
                if publish(store, data.get("machine"), notices, state.get("em_dia"), now) and results.get("tasks") == {}:
                    tasks(cfg, store.root, {}, lambda text: None)  # leva a situação ao outro PC já nesta rodada
            except (OSError, ValueError) as error:  # sem gravar agora, a próxima rodada tenta de novo
                lines.append("Situação: %s" % error)
        return lines + [describe(item, now) for item in notices]


# Agendador -------------------------------------------------------------------
LAUNCHER = '''"""Gerado por `yabook_pcs.py ligar`. Cada atualização do plugin muda a pasta: chama a versão mais nova que houver."""
import json
import os
import re
import runpy
import sys
from pathlib import Path

if folders := %r:  # o agendador pode não conhecer as pastas do terminal, como a do gh
    os.environ["PATH"] = os.pathsep.join(filter(None, (os.environ.get("PATH"), folders)))
script = Path(%r)
if re.fullmatch(r"\\d+(\\.\\d+)+", script.parents[3].name):
    found = [path for path in script.parents[4].glob("*/skills/yabook/scripts/" + script.name)
             if re.fullmatch(r"\\d+(\\.\\d+)+", path.parents[3].name)]
    script = max(found, key=lambda path: [int(part) for part in path.parents[3].name.split(".")], default=script)
if not script.exists():  # a pasta de onde foi ligado saiu numa atualização: usa a instalação ativa, nunca um pacote guardado
    home = Path.home()
    try:
        listed = json.loads((home / ".agents/plugins/marketplace.json").read_text(encoding="utf-8"))["plugins"]
        roots = [home / item["source"]["path"] for item in listed if item["name"] == "yabook"]
    except (OSError, ValueError, KeyError, TypeError):
        roots = []
    for root in (home / ".local/share/yabook/claude-marketplace/plugins/yabook", *roots):
        if (root / "skills/yabook/scripts" / script.name).exists():
            script = root / "skills/yabook/scripts" / script.name
            break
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
        text, broken = result.stdout + result.stderr, bool(result.returncode)
    except subprocess.TimeoutExpired:
        text, broken = "A rodada passou de %d minutos e foi encerrada" % (ROUND_LIMIT // 60), True
    path, stamp = _folder(config) / "registro.log", datetime.now().strftime("%Y-%m-%d %H:%M ")
    if text.strip():
        old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        atomic_write(path, "\n".join([*old, *(stamp + line for line in text.splitlines())][-LOG_LINES:]) + "\n")
    try:
        alone = (task_init.read_config(config).get("pcs_iguais") or {}).get("janela")
    except (OSError, ValueError):  # sem ler a configuração, a rodada parou: a pessoa precisa saber
        alone = True
    if alone:
        import yabook_automatic
        yabook_automatic.warn(config, broken)


def _in_worktree():
    """Numa worktree ligada, `.git` é um arquivo. A pasta dela some na limpeza, e o agendador ficaria chamando o vazio."""
    return next((mark.is_file() for mark in (parent / ".git" for parent in SCRIPT.parents) if mark.exists()), False)


def turn_on(config, only_look=False, chosen=None, window=None, minutes=scheduler.MINUTES):
    """`window` são as partes da rodada automática da janela, que não liga a rodada comum."""
    if _in_worktree():
        raise ValueError("Este YABook está numa worktree, que pode ser apagada; ligue pela instalação do plugin")
    config = Path(config).expanduser().resolve()
    cfg = task_init.read_config(config)
    mine = dict(cfg.get("pcs_iguais") or {})
    mine.pop("janela", None)
    if window:
        mine["janela"] = dict(partes=window, agendador=scheduler.kind())
    else:
        mine.update(ligado=True, olhar=only_look, **(dict(repositorios=chosen) if chosen else {}))
    cfg["pcs_iguais"] = mine
    found = folders(cfg)
    if not found:
        raise ValueError("Nenhum dos repositórios está na configuração deste PC")
    python, launcher = Path(sys.executable), _folder(config) / "iniciar.py"
    if os.name == "nt":
        python = python.with_name("pythonw.exe")
        if not python.is_file():
            raise ValueError("Falta o pythonw.exe ao lado do Python; sem ele, uma janela piscaria a cada rodada")
    atomic_write(launcher, LAUNCHER % ("" if os.name == "nt" else os.environ.get("PATH", ""), str(SCRIPT)))
    system = scheduler.on([python, launcher, "--config", config, "agendado"], minutes)
    task_init.write_config(config, cfg)
    said = "Ligado no %s, a cada %d minutos%s: %s" % (system, minutes, ", só olhando" if only_look else "",
                                                     ", ".join(NAMES[name] for name in found))
    return said + (". " + SEM_TERMOS % "Docs" if "docs" in found and _without_terms(cfg) else "")


def turn_off(config):
    cfg = task_init.read_config(config)
    if cfg.get("pcs_iguais"):  # primeiro a configuração: se o agendador falhar, a rodada já não faz nada
        cfg["pcs_iguais"].update(ligado=False, olhar=False)
        cfg["pcs_iguais"].pop("janela", None)
        task_init.write_config(config, cfg)
    return "Desligado no %s" % scheduler.off()


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=task_init.default_config())
    sub = parser.add_subparsers(dest="acao", required=True)
    run = sub.add_parser("rodar", help="Faz uma rodada")
    run.add_argument("--olhar", action="store_true", help="Só diz o que faria")
    run.add_argument("--agora", nargs="*", choices=list(NAMES), metavar="PARTE",
                     help="A pedido da pessoa, mesmo com a rodada agendada desligada; sem parte, todas")
    sub.add_parser("situacao", help="Mostra se cada PC está em dia, e desde quando")
    start = sub.add_parser("ligar", help="Agenda a rodada a cada 5 minutos neste PC")
    start.add_argument("--olhar", action="store_true", help="A rodada agendada só registra o que faria")
    start.add_argument("--so", nargs="+", choices=list(NAMES), help="Acompanha só estes repositórios")
    sub.add_parser("liberar", help="Libera o envio de um commit do Docs retido por engano").add_argument("commit")
    sub.add_parser("desligar", help="Tira do agendador")
    sub.add_parser("agendado", help="Usado pelo agendador")
    args = parser.parse_args(argv)
    try:
        if args.acao == "rodar":
            lines = round_once(args.config, args.olhar, asked=args.agora)
        elif args.acao == "situacao":
            cfg = task_init.read_config(args.config)
            if not (cfg.get("tasks") or {}).get("root"):
                raise ValueError("O Tasks não está configurado neste PC")
            lines = situation(Path(cfg["tasks"]["root"]).expanduser())
        elif args.acao == "liberar":
            lines = [release(args.config, args.commit)]
        elif args.acao == "agendado":
            lines = scheduled(args.config) or []
        else:
            lines = [turn_on(args.config, args.olhar, args.so) if args.acao == "ligar" else turn_off(args.config)]
    except (OSError, ValueError) as error:
        print("PCs iguais: %s" % error, file=sys.stderr)
        return 1
    if lines:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
