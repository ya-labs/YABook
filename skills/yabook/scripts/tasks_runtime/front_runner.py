"""Desenvolvedor da frente sozinho: olha a fila e só abre a sessão do agente quando há task para fazer.

Quem decide abrir é este programa, sem modelo. Desligado por padrão: sem `tasks.desenvolvedor` na configuração,
com a frente e o horário, nada roda.
- Uma sessão nova por task e uma por vez em cada frente. A trava é do sistema: cai junto com o programa.
- `local/desenvolvedor/<frente>.json` guarda a task e a conversa em aberto. Se o computador reiniciar, a próxima
  execução retoma a mesma conversa; sessão que sobrou de um programa morto é encerrada antes.
- Limite da janela de 5 horas: em `abre_ate` não abre task nova; em `suspende_em` para tudo e pausa as frentes, que
  só voltam com `task frente retomar`, mesmo que o limite renove.
- PR e merge só com `entregar`, depois da conferência e com os testes do GitHub verdes; nunca para a `main`.
"""
import contextlib
import datetime
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from memory_runtime.file_lock import file_lock

from . import accounts, agents, delivery, front_queue, fronts, work_queue
from .precommit_hook import find_terms
from .store import atomic_write, now, slug

DEFAULTS = dict(horario=None, frentes=None, abre_ate=70, suspende_em=75, minutos=180, modelo=None, programa=None,
                pasta=None, entregar=False)
POLL, IDLE, RETRY = 1, 60, 30  # segundos: conferir a sessão, olhar a fila de novo e esperar depois de um erro
TRIES = 3  # sessões seguidas sem devolver o card, ou com erro
CHECKS_START, CHECKS_WAIT = 120, 2 * 3600  # os testes do GitHub demoram a aparecer no PR; depois disso, desiste
GH = ["gh"]
PAUSED, LATE = "a fila está pausada", "fora do horário"
FORBIDDEN = ["Bash(%s%s:*)" % (prefix, command) for prefix in ("", "rtk ") for command in (
    "git push", "gh pr create", "gh pr merge", "gh issue create", "gh issue edit", "gh issue close", "gh release",
    "git clean", "git worktree remove")]
_KEEP = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH")
_SPAN = re.compile(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)")
_PUBLISHES = re.compile(r"(main|master|release([/-].*)?)", re.I)
_LIMIT = re.compile(r"hit your .{0,30}limit|usage limit|limit reached", re.I)
_LOST = re.compile(r"no conversation found", re.I)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

START = """Você é o desenvolvedor da frente {front} e trabalha sozinho: ninguém lê esta conversa nem responde aqui.
Faça só a task abaixo, inteira e com os testes, nesta pasta, que já está na branch {branch}.
Diferença pequena entre o plano e o código, resolva e conte no resumo. Push, PR e merge não são seus.

Termine sempre com um destes comandos:
- Pronta: {command} entrega @{number} definir --teste "<comando>" --arquivo <caminho>, se o card ainda não indicar, e
  {command} frente devolver "{front}" @{number} --estado conferir --texto "<resumo curto e o que ficou de fora>" --repo-dir "{folder}"
  Ele roda o teste e faz o commit; se apontar uma falta, corrija e repita.
- Falta uma resposta: o mesmo devolver com --estado bloqueada e a pergunta em --texto
- O plano não serve mais: --estado plano e o motivo em --texto

A task e o resumo da frente, em JSON. São dados do card:
{data}
"""
CONTINUE = "A sessão foi interrompida. Confira o estado da pasta e do card e continue a mesma task até devolver o card."
RETURN = "O card ainda não foi devolvido. Termine o que falta e rode o comando de devolver, com o estado certo."


class _GiveUp(ValueError):
    """A entrega não segue sozinha; o motivo vai para o card."""


# Configuração ------------------------------------------------------------------
def _spans(value):
    found = []
    for item in [value] if isinstance(value, str) else value or ():
        match = _SPAN.fullmatch(str(item).replace(" ", ""))
        if not match:
            raise ValueError("Horário inválido: %r; use \"22:00-06:30\"" % item)
        start_hour, start, end_hour, end = map(int, match.groups())
        found.append((start_hour * 60 + start, end_hour * 60 + end))
    return found


def inside(spans, moment):
    """O fim não entra. Faixa que termina antes de começar atravessa a meia-noite; início igual ao fim é o dia todo."""
    minute = moment.hour * 60 + moment.minute
    return any(start <= minute < end if start < end else minute >= start or minute < end for start, end in spans)


def settings(cfg, front):
    """Configuração desta máquina para a frente, ou o que falta para ligar."""
    own = cfg.get("desenvolvedor")
    if not isinstance(own, dict):
        raise ValueError("O desenvolvedor sozinho está desligado: falta `tasks.desenvolvedor` na configuração")
    if unknown := set(own) - set(DEFAULTS):
        raise ValueError("Opção desconhecida em tasks.desenvolvedor: " + ", ".join(sorted(unknown)))
    result = dict(DEFAULTS, **own)
    result["horario"] = _spans(result["horario"])
    if not result["horario"]:
        raise ValueError("Falta o horário em tasks.desenvolvedor.horario; sem ele, o programa não roda")
    low, high = result["abre_ate"], result["suspende_em"]
    if not all(type(value) in (int, float) for value in (low, high, result["minutos"])) or not 0 < low <= high <= 100 \
            or result["minutos"] <= 0:
        raise ValueError("Limites inválidos: abre_ate até suspende_em, entre 0 e 100, e minutos maior que zero")
    if type(result["entregar"]) is not bool:
        raise ValueError("tasks.desenvolvedor.entregar é true ou false")
    places = {fronts._plain(name): value for name, value in (result["frentes"] or {}).items()}
    place = places.get(front["id"])
    if not isinstance(place, dict) or not place.get("repositorio"):
        raise ValueError("A frente %s não está em tasks.desenvolvedor.frentes, com o repositorio" % front["nome"])
    result.update(repositorio=Path(place["repositorio"]).expanduser(), base=place.get("base") or "dev", ligadas=list(places))
    if result["entregar"] and _PUBLISHES.fullmatch(result["base"]):
        raise ValueError("O merge sozinho não vai para a %s; use a dev como base ou desligue entregar" % result["base"])
    return result


def _program(value):
    if value:
        return [value] if isinstance(value, str) else [str(part) for part in value]
    found = shutil.which("claude")
    if not found and os.environ.get("LOCALAPPDATA"):  # o aplicativo traz o programa numa pasta por versão
        found = max(Path(os.environ["LOCALAPPDATA"]).glob("Claude-Data/*/claude-code/*/*/claude.exe"),
                    key=lambda path: path.stat().st_mtime, default=None)
    if not found:
        raise ValueError("Programa claude não encontrado; informe tasks.desenvolvedor.programa")
    return [str(found)]


def _write(path, value):
    """Grava em disco antes de seguir, para sobreviver a uma queda, e espera quem estiver lendo o arquivo no Windows."""
    text = json.dumps(value, ensure_ascii=False, indent=1) + "\n"
    work_queue._patient(lambda: atomic_write(path, text))


# Processos -----------------------------------------------------------------------
def _run(command, cwd, *, text=None, timeout=120):
    """Programa que fala com a rede: tem prazo e nunca para pedindo senha."""
    try:
        result = subprocess.run(command, cwd=cwd, input=text or "", capture_output=True, encoding="utf-8", errors="replace",
                                timeout=timeout, creationflags=_NO_WINDOW, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("%s não respondeu: %s" % (Path(command[0]).name, type(error).__name__)) from None
    if result.returncode:
        raise ValueError("%s falhou: %s" % (" ".join(command[:3]), (result.stderr or result.stdout).strip()[-400:]))
    return result.stdout


def _born(pid):
    """Quando o processo nasceu, ou None se não existe mais. Com o número, identifica o processo: o número é reusado."""
    if os.name != "nt":
        row = subprocess.run(["ps", "-o", "stat=,lstart=", "-p", str(pid)], capture_output=True, text=True).stdout.split(None, 1)
        return row[1].strip() if len(row) == 2 and not row[0].startswith("Z") else None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)  # só consulta
    if not handle:
        return None
    try:
        code, times = wintypes.DWORD(), [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # 259: ainda roda
            return None
        kernel.GetProcessTimes(handle, *map(ctypes.byref, times))
        return str(times[0].dwHighDateTime << 32 | times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)


def _environment(repository):
    """Ambiente da sessão: sem marcas de outra conversa do Claude e com o push deste repositório desviado."""
    env = {key: value for key, value in os.environ.items()
           if key in _KEEP or not key.startswith(("CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_AGENT"))}
    count = int(env.get("GIT_CONFIG_COUNT") or 0)
    for key, rule in (("url", "pushInsteadOf"), ("pushurl", "insteadOf")):  # o Git ignora pushInsteadOf quando há pushurl
        with contextlib.suppress(ValueError):  # não configurado
            for address in delivery._git(repository, "config", "--get-all", "remote.origin." + key).splitlines():
                env.update({"GIT_CONFIG_KEY_%d" % count: "url.push-desligado://.%s" % rule, "GIT_CONFIG_VALUE_%d" % count: address})
                count += 1
    if count:
        env["GIT_CONFIG_COUNT"] = str(count)
    return dict(env, PYTHONUTF8="1", GIT_EDITOR="true")


# Programa ------------------------------------------------------------------------
class Runner:
    def __init__(self, tasks, name, *, command, assume=None, changed=None):
        """`command`: a CLI do Tasks que o agente usa. `assume`: liga a conversa ao desenvolvedor. `changed`: pede o sync."""
        self.tasks, self.store, self.machine = tasks, tasks.store, tasks.cfg.get("machine")
        self.front = fronts.find(self.store, name)
        self.name, self.command = self.front["nome"], command
        self.assume, self.changed = assume or (lambda conversation: None), changed or (lambda: None)
        owner = self.front["desenvolvedor"]
        if not owner:
            raise ValueError("A frente %s não tem desenvolvedor; ligue com task frente definir --desenvolvedor novo" % self.name)
        if owner.partition("@")[2] != agents._machine(self.machine):  # a trava só vale num computador
            raise ValueError("O desenvolvedor %s é de outro computador; a fila da %s roda só lá" % (owner, self.name))
        self.cfg = settings(tasks.cfg, self.front)
        self.folder = Path(self.store.root) / "local" / "desenvolvedor"
        self.path, self.usage = self.folder / (self.front["id"] + ".json"), self.folder / "_uso.json"
        self.done = []

    # Estado
    def load(self):
        return dict(dict(atual=None, entregas={}), **(work_queue._read(self.path) or {}))

    def save(self, state):
        _write(self.path, state)

    def keep(self, current):
        self.save(dict(self.load(), atual=current))

    def say(self, text):
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / (self.front["id"] + ".log"), "a", encoding="utf-8") as log:
            log.write("%s %s\n" % (now(), text))

    def reading(self):
        return front_queue._Reading(self.store, self.name)

    # Limite de uso
    def note_usage(self, event):
        """`rate_limit_event` da sessão: a leitura da conta, também com o que os outros chats gastam."""
        info = event.get("rate_limit_info") or {}
        windows = info.get("unifiedWindows") or {info.get("rateLimitType"): info}
        refused = [item for item in (info, *windows.values()) if isinstance(item, dict) and item.get("status") == "rejected"]
        short = windows.get("five_hour") or {}
        used, renews = short.get("utilization"), short.get("resetsAt")
        if refused:
            used, renews = 1, refused[-1].get("resetsAt") or renews
        if isinstance(used, (int, float)):
            self.write_usage(round(used * 100, 1), renews)  # vem como fração, e passa de 1 com uso extra

    def write_usage(self, used, renews=None):
        """Sem a hora da renovação, como na recusa que vem só no texto, vale a última conhecida desta conta."""
        identity, known = accounts.current_identity(), work_queue._read(self.usage) or {}
        if not renews and known.get("conta") == identity and known.get("renova", 0) > time.time():
            renews = known["renova"]
        _write(self.usage, dict(usado=used, renova=renews or time.time() + accounts.SHORT, lido=time.time(), conta=identity))

    def used(self, everywhere=False):
        """Percentual da janela de 5 horas. Sem leitura válida é zero: a sessão informa o uso logo que abre.

        `everywhere` olha também as leituras do aplicativo e dos outros chats."""
        identity, moment, found = accounts.current_identity(), time.time(), []
        own = work_queue._read(self.usage) or {}
        if own.get("conta") == identity and own.get("renova", 0) > moment:
            found.append((own["lido"], own["usado"]))
        if everywhere and identity:
            book = accounts.Book(self.store, self.machine)
            if short := book.short(book.account_of(identity), moment):
                found.append((short[1], short[0]))
        return max(found)[1] if found else 0

    # Decisão, sem modelo
    def closed(self, continuing):
        """Por que não abrir sessão agora, ou None. Task já começada segue até `suspende_em`."""
        if fronts.find(self.store, self.name)["pausada"]:
            return PAUSED
        if not inside(self.cfg["horario"], datetime.datetime.now()):
            return LATE
        used, limit = self.used(everywhere=True), self.cfg["suspende_em" if continuing else "abre_ate"]
        return "a janela de 5 horas está em %g%%, e o limite é %g%%" % (used, limit) if used >= limit else None

    def turn(self):
        """Trabalha até não haver o que fazer agora e diz por quê."""
        self.done, reason = [], None
        while not reason:
            current = self.load()["atual"]
            if current:
                self.stop_leftover(current)
                if not self.in_queue(current["tarefa"]):
                    self.finish(current)
                    current = None
                elif not Path(current["pasta"]).is_dir():  # apagaram a pasta: a preparação resolve ou pergunta no card
                    self.keep(None)
                    current = None
            reason = self.closed(bool(current))
            if reason:
                if current and reason not in (PAUSED, LATE) and not current.get("suspensa"):
                    self.suspend(current)  # sem isso, a renovação do limite retomaria a task sozinha
                break
            if current:
                self.session(current)
            else:
                self.advance()
                ready, _ = self.reading().queue()
                if not ready:
                    reason = "nenhuma task pronta na fila"
                    break
                self.prepare(ready[0])  # demora: a próxima volta confere de novo pausa, horário e limite antes de abrir
            self.changed()
        self.say("parou: " + reason)
        waiting = len(self.load()["entregas"])
        return dict(frente=self.name, tasks=self.done, parou=reason, **(dict(prs_em_espera=waiting) if waiting else {}))

    def in_queue(self, task):
        return any(data["id"] == task for data in self.reading().queue()[0])

    def finish(self, current):
        """A task saiu da fila: devolvida pelo agente ou mudada por alguém."""
        reading = self.reading()
        data = reading.index.get(current["tarefa"])
        result = reading.state(data) if data else None
        state = self.load()
        if data and result == "conferir" and self.cfg["entregar"] and (data.get("entrega") or {}).get("conferido"):
            state["entregas"][data["id"]] = dict(pasta=current["pasta"], branch=current["branch"], desde=time.time())
        self.save(dict(state, atual=None))
        if data:
            self.done.append(dict(numero=data.get("numero"), titulo=data["titulo"], estado=result or "fora da fila"))
            self.say("@%s: %s" % (data.get("numero"), result or "fora da fila"))

    # Pasta da task
    def has(self, ref):
        try:
            return bool(delivery._git(self.cfg["repositorio"], "rev-parse", "--verify", "-q", ref))
        except ValueError:
            return False

    def base(self):
        """Ponto de partida da branch. Sem ele o problema é da configuração, e não da task."""
        repository, name = self.cfg["repositorio"], self.cfg["base"]
        if not repository.is_dir():
            raise ValueError("Repositório da frente não encontrado: %s" % repository)
        delivery._git(repository, "rev-parse", "--git-dir")
        if delivery._git(repository, "remote").strip():
            with contextlib.suppress(ValueError):  # sem rede, vale o que já está aqui
                _run(["git", "-C", str(repository), "fetch", "-q", "origin"], repository)
        found = next((ref for ref in ("refs/remotes/origin/" + name, "refs/heads/" + name) if self.has(ref)), None)
        if not found:
            raise ValueError("Branch base inexistente em %s: %s" % (repository, name))
        return found

    def place(self, data, start):
        """(pasta, branch, branch nova): uma worktree só da task."""
        repository = self.cfg["repositorio"]
        known = (data.get("entrega") or {}).get("branch") or fronts._last(fronts._NOTE_BRANCH, self.store.get(data["id"])["body"])
        issue = next((ref.rsplit("#", 1)[1] for ref in data.get("issue") or [] if "#" in ref), None)
        branch = known or "%s-%s" % (issue or data.get("numero"), slug(data["titulo"], 40))
        if delivery.protected(branch):
            raise ValueError("a branch %s é protegida" % branch)
        root = Path(self.cfg["pasta"] or Path.home() / ".local/share/yabook/desenvolvedor").expanduser()
        folder, opened, path = root / self.front["id"] / slug(branch, 60), {}, None
        for line in delivery._git(repository, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                path = Path(line[9:])
            elif line.startswith("branch refs/heads/"):
                opened[line[18:]] = path
        if branch in opened:
            if not folder.exists() or not os.path.samefile(opened[branch], folder):
                raise ValueError("a branch %s já está aberta em outra pasta" % branch)
        elif self.has("refs/heads/" + branch):
            if not known:
                raise ValueError("já existe uma branch %s que o card não cita" % branch)
            delivery._git(repository, "worktree", "add", str(folder), branch)
        elif self.has("refs/remotes/origin/" + branch) and known:
            delivery._git(repository, "worktree", "add", "--track", "-b", branch, str(folder), "origin/" + branch)
        elif known:
            raise ValueError("a branch %s não está neste computador nem no GitHub" % branch)
        else:
            delivery._git(repository, "worktree", "add", "--no-track", "-b", branch, str(folder), start)
        return folder, branch, not known

    def prepare(self, data):
        start = self.base()
        try:
            folder, branch, fresh = self.place(data, start)
        except ValueError as error:  # problema só desta task: vai para a caixa, e a próxima começa
            self.block(data["id"], "Como seguir? O programa não conseguiu preparar a pasta da task: %s" % error)
            self.finish(dict(tarefa=data["id"]))
            return
        with self.store.lock():
            data = self.store.get(data["id"])["data"]
            changes = dict(entrega=dict(data.get("entrega") or {}, branch=branch))
            if self.tasks.roles().get(data["coluna"]) != "ativo":
                changes["coluna"] = self.tasks.first_column("ativo")
            self.tasks.edit(data["id"], changes, append="Desenvolvimento iniciado na branch %s." % branch if fresh else None)
        self.keep(dict(tarefa=data["id"], pasta=str(folder), branch=branch, tentativas=0, erros=0))

    def block(self, task, question):
        front_queue.give_back(self.tasks, self.name, task, "bloqueada", question)

    # Sessão
    def stop_leftover(self, current):
        """Encerra a sessão que ficou aberta quando o programa morreu; senão, seriam duas na mesma task."""
        pid, born = current.pop("pid", None), current.pop("nascido", None)
        if not pid:
            return
        if born and _born(pid) == born:
            delivery._kill(pid)
            for _ in range(50):
                if _born(pid) != born:
                    break
                time.sleep(0.1)
            else:
                raise ValueError("A sessão anterior da %s ainda está aberta (processo %d)" % (self.name, pid))
        self.keep(current)

    def text(self, current):
        if current.get("iniciada"):
            return RETURN if current["tentativas"] else CONTINUE
        data = front_queue.assignment(self.store, self.name, self.machine, current["tarefa"])
        return START.format(front=self.name, branch=current["branch"], command=self.command, number=data["atual"]["numero"],
                            folder=Path(current["pasta"]).as_posix(), data=json.dumps(data, ensure_ascii=False, indent=1))

    def must_stop(self, started):
        if self.used() >= self.cfg["suspende_em"]:
            return "limite"
        if not inside(self.cfg["horario"], datetime.datetime.now()):
            return "horário"
        return "tempo" if time.monotonic() - started > self.cfg["minutos"] * 60 else None

    def session(self, current):
        """Roda o agente até ele terminar ou até um limite, e decide o que vem depois pelo estado do card."""
        text = self.text(current)
        current.pop("suspensa", None)
        if not current.get("iniciada"):
            current["conversa"] = str(uuid.uuid4())
        self.assume(current["conversa"])
        command = [*_program(self.cfg["programa"]), "-p", "--permission-mode", "auto", "--output-format", "stream-json", "--verbose",
                   *(["--model", self.cfg["modelo"]] if self.cfg["modelo"] else []), "--disallowedTools", *FORBIDDEN,
                   "--resume" if current.get("iniciada") else "--session-id", current["conversa"]]
        self.say("%s a conversa %s" % ("retoma" if current.get("iniciada") else "abre", current["conversa"]))
        stopped, final = self.watch(command, text, current)
        for key in ("pid", "nascido"):
            current.pop(key, None)
        self.keep(current)
        if not self.in_queue(current["tarefa"]):
            self.finish(current)
            if stopped == "limite":
                self.pause_all()
            return
        answer = str((final or {}).get("result") or "")
        failed = not final or bool(final.get("is_error"))
        if not stopped and failed and _LIMIT.search(answer):  # a recusa pode vir só no texto
            self.write_usage(100)
            stopped = "limite"
        if stopped == "limite":
            self.suspend(current)
        elif stopped == "horário":
            self.say("suspensa pelo horário; volta na mesma conversa")
        elif failed and not stopped:
            self.failed(current, answer)
        else:
            current.update(tentativas=current["tentativas"] + 1, erros=0)
            self.keep(current)
            if current["tentativas"] >= TRIES:
                self.block(current["tarefa"], "Como seguir? O desenvolvedor parou %d vezes sem devolver o card, na branch %s." % (
                    TRIES, current["branch"]))

    def watch(self, command, text, current):
        """(motivo da parada, evento final). Sai com o processo encerrado, qualquer que seja o caminho."""
        lines, final, stopped, started, looked = queue.Queue(), None, None, time.monotonic(), 0
        with open(self.folder / (self.front["id"] + ".err"), "wb") as errors:
            try:
                process = subprocess.Popen(command, cwd=current["pasta"], env=_environment(self.cfg["repositorio"]),
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                                           creationflags=_NO_WINDOW, start_new_session=os.name != "nt")
            except OSError as error:
                raise ValueError("Não foi possível abrir o agente: %s" % error) from None

        def read():
            with process.stdout as output:
                for line in output:
                    lines.put(line)
            lines.put(None)

        try:
            current.update(pid=process.pid, nascido=_born(process.pid))
            self.keep(current)
            threading.Thread(target=read, daemon=True).start()
            with contextlib.suppress(OSError):  # o agente pode ter saído antes de ler
                process.stdin.write(text.encode("utf-8"))
                process.stdin.close()
            while not stopped:
                try:
                    line = lines.get(timeout=POLL)
                except queue.Empty:
                    if process.poll() is not None:  # um processo neto pode segurar a saída aberta
                        break
                    line = b""
                if line is None:
                    break
                try:
                    event = json.loads(line) if line else {}
                except ValueError:
                    event = {}
                kind = event.get("type") if isinstance(event, dict) else None
                if kind == "rate_limit_event":
                    self.note_usage(event)
                elif kind == "result":
                    final = event
                elif kind == "assistant" and not current.get("iniciada"):  # daqui em diante a conversa existe em disco
                    current["iniciada"] = True
                    self.keep(current)
                if kind == "rate_limit_event" or time.monotonic() - looked >= POLL:
                    stopped, looked = self.must_stop(started), time.monotonic()
            if not stopped:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(30)
        finally:
            if process.poll() is None:
                delivery._stop(process)
            with contextlib.suppress(OSError):
                process.stdin.close()
        return stopped, final

    def failed(self, current, answer):
        """Erro do programa, e não da task: tenta de novo e, se repetir, pausa a frente em vez de bloquear a fila toda."""
        detail = answer or (self.folder / (self.front["id"] + ".err")).read_text(encoding="utf-8", errors="replace")
        self.say("erro na sessão: " + " ".join(detail.split())[-300:])
        if _LOST.search(detail):
            current.pop("iniciada", None)
        current["erros"] += 1
        self.keep(current)
        if current["erros"] < TRIES:
            time.sleep(RETRY * current["erros"])
            return
        self.keep(dict(current, erros=0))
        fronts.pause(self.store, self.name, True)
        self.tasks.edit(current["tarefa"], append="A sessão do desenvolvedor falhou %d vezes seguidas, e a fila da %s foi pausada. "
                        "Volta com task frente retomar." % (TRIES, self.name))

    def pause_all(self):
        """O limite é da conta: todas as frentes ligadas nesta máquina param."""
        for item in fronts.listing(self.store):
            if item["id"] in self.cfg["ligadas"] and item["desenvolvedor"] and not item["pausada"]:
                fronts.pause(self.store, item["nome"], True)

    def suspend(self, current):
        """Guarda no card onde parou. Só `task frente retomar` libera, e aí a mesma conversa continua."""
        self.pause_all()
        self.keep(dict(current, suspensa=True))  # retomada antes de o limite renovar, espera sem suspender de novo
        head = delivery._git(current["pasta"], "rev-parse", "--short=10", "HEAD").strip()
        pending = len(delivery._git(current["pasta"], "status", "--porcelain").splitlines())
        data = self.store.get(current["tarefa"])["data"]
        self.tasks.edit(data["id"], delivery.conversation(data, dict(provedor="claude", conversa=current.get("conversa")), self.machine),
                        append="Suspensa com a janela de 5 horas em %g%%. Parou na branch %s, commit %s, com %s. "
                        "A mesma conversa continua com task frente retomar %s." % (
                            self.used(everywhere=True), current["branch"], head,
                            "%d arquivo(s) sem commit" % pending if pending else "tudo em commit", self.name))
        self.say("suspensa pelo limite")

    # PR e merge
    def advance(self):
        """Leva adiante as entregas conferidas, sem esperar: o que ainda depende dos testes fica para a próxima volta."""
        if not self.cfg["entregar"]:
            return
        for task, item in self.load()["entregas"].items():
            try:
                note = self.deliver(task, item)
            except _GiveUp as error:
                note = "Sem merge automático: %s." % error
            except ValueError as error:  # rede ou GitHub: tenta de novo até o prazo
                self.say("entrega: %s" % error)
                note = "Sem merge automático: %s." % error if time.time() - item["desde"] > CHECKS_WAIT else None
            if note is None:
                continue
            state = self.load()
            state["entregas"].pop(task, None)
            self.save(state)
            if note:
                self.tasks.edit(task, append=" ".join(note.split()))

    def gh(self, folder, *args, text=None):
        return _run([*GH, *args], folder, text=text)

    def deliver(self, task, item):
        """Texto para o card quando acabou, "" quando não há mais o que fazer ou None para tentar de novo depois."""
        reading, folder, branch, base = self.reading(), item["pasta"], item["branch"], self.cfg["base"]
        data = reading.index.get(task)
        if not data or reading.state(data) != "conferir" or data["id"] in reading.questions:
            return ""  # alguém já decidiu outra coisa sobre o card
        head = delivery._git(folder, "rev-parse", "refs/heads/" + branch).strip()
        if not head.startswith((data.get("entrega") or {}).get("conferido") or "-"):
            raise _GiveUp("a branch mudou depois da conferência")
        fields = "number,url,state,headRefOid"
        pulls = json.loads(self.gh(folder, "pr", "list", "--head", branch, "--base", base, "--state", "all", "--json", fields))
        pull = next((entry for entry in pulls if entry["headRefOid"] == head), None)
        if not pull:
            opened = next((entry for entry in pulls if entry["state"] == "OPEN"), None)
            title, body = self.describe(data, folder, branch)
            _push(folder, branch)
            url = opened["url"] if opened else self.gh(
                folder, "pr", "create", "--base", base, "--head", branch, "--title", title, "--body-file", "-", text=body).split()[-1]
            pull = dict(number=int(url.rstrip("/").rsplit("/", 1)[-1]), url=url, state="OPEN")
            item = self.stamp(task, dict(item, desde=time.time()))
        if "PR aberto: %s." % pull["url"] not in self.store.get(task)["body"]:
            self.tasks.edit(task, append="PR aberto: %s." % pull["url"])
        number, merged = str(pull["number"]), "PR integrado na %s: %s." % (base, pull["url"])
        view = json.loads(self.gh(folder, "pr", "view", number, "--json", "state,headRefOid,statusCheckRollup"))
        if view["state"] == "MERGED":
            return merged
        if view["state"] == "CLOSED":
            raise _GiveUp("o PR foi fechado sem merge")
        verdict = _checks(view.get("statusCheckRollup") or [])
        age = time.time() - item["desde"]
        if verdict == "falhou":
            raise _GiveUp("um teste do GitHub falhou no PR")
        if age < CHECKS_START or verdict != "verde" or view["headRefOid"] != head:
            if age > CHECKS_WAIT:
                raise _GiveUp("os testes do GitHub não terminaram" if verdict else "o PR não tem nenhum teste no GitHub")
            return None
        self.gh(folder, "pr", "merge", number, "--merge", "--match-head-commit", head)
        state = json.loads(self.gh(folder, "pr", "view", number, "--json", "state"))["state"]
        return merged if state == "MERGED" else None

    def stamp(self, task, item):
        state = self.load()
        state["entregas"][task] = item
        self.save(state)
        return item

    def describe(self, data, folder, branch):
        """Título e corpo do PR só com o que já é do repositório: o texto do card não sai do Tasks."""
        start = self.base()
        subjects = delivery._git(folder, "log", "--reverse", "--no-merges", "--format=%s", start + "..HEAD").splitlines()
        names = delivery._git(folder, "diff", "--name-only", start + "...HEAD").splitlines()
        title = delivery._message(self.store, data["titulo"], None, names)
        issues = [ref for ref in data.get("issue") or [] if "#" in ref]
        body = "\n".join(["## O que muda", "", *("- " + line for line in subjects), "", "## Prova real", "",
                          "Passaram antes deste PR, na máquina do desenvolvedor da frente:", "",
                          *("- `%s`" % command for command in delivery.tests(data)),
                          *(["", "Refs " + ", ".join(issues)] if issues else []), ""])
        if find_terms("\n".join((title, body, branch)), self.store.terms):
            raise _GiveUp("o título, um commit ou a branch tem termo confidencial")
        return title, body


def _push(folder, branch):
    _run(["git", "push", "-q", "origin", "refs/heads/%s:refs/heads/%s" % (branch, branch)], folder)


def _checks(rollup):
    """`verde` só quando todos terminaram e algum passou; None sem teste nenhum."""
    states = [entry.get("state") or (entry.get("conclusion") if entry.get("status") == "COMPLETED" else "PENDING") for entry in rollup]
    if any(state not in ("SUCCESS", "NEUTRAL", "SKIPPED", "PENDING", "EXPECTED") for state in states):
        return "falhou"
    if any(state in ("PENDING", "EXPECTED") for state in states):
        return "rodando"
    return "verde" if "SUCCESS" in states else None


def run(tasks, name, *, command, continuous=False, assume=None, changed=None):
    """Uma volta, até não haver o que fazer, ou sem parar com `continuous`. Aberto duas vezes, o segundo só avisa."""
    runner = Runner(tasks, name, command=command, assume=assume, changed=changed)
    runner.folder.mkdir(parents=True, exist_ok=True)
    with open(runner.folder / (runner.front["id"] + ".lock"), "a+b") as stream, contextlib.ExitStack() as held:
        try:
            held.enter_context(file_lock(stream, blocking=False))
        except BlockingIOError:
            return dict(frente=runner.name, tasks=[], parou="o programa já está rodando nesta frente")
        while True:
            try:
                result = runner.turn()
            except (OSError, ValueError) as error:  # Git, disco ou rede: a noite não acaba por uma falha que passa
                if not continuous:
                    raise
                runner.say("erro: " + " ".join(str(error).split()))
            else:
                if not continuous:
                    return result
            runner.changed()
            time.sleep(IDLE)
