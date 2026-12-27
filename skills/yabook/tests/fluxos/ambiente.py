"""Casa temporária de um fluxo: plugin instalado, projeto, quadro, memória, GitHub simulado e conversas do Claude."""
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from io import BytesIO
from pathlib import Path

from conhecidos import CONHECIDOS

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[3]
PACKAGE = (".claude-plugin", ".codex-plugin", "agents", "assets", "hooks", "output-styles", "skills/yabook", "kilo")
SCOPE = ["Exemplo", "Loja"]
# O Claude entrega ao agente até 10.000 caracteres por hook; acima disso ele recebe só um começo do texto.
TEXT_LIMIT = 10_000
TIME_LIMIT = 8.0  # segundos; o host encerra o hook em 10 ou 15
BACKGROUND_LIMIT = 60
CLOSED = ("validacao", "concluido")
STAGES = ("ativo", "validacao", "concluido")


class Falha(AssertionError):
    """Conferência que não bateu, no formato que o painel mostra."""

    def __init__(self, step, expected, received):
        super().__init__("%s: esperado %s; recebido %s" % (step, expected, received))
        self.data = dict(passo=step, esperado=str(expected), recebido=str(received)[:2000])


def source(origin, destination):
    """Copia o pacote de uma pasta ou de uma revisão do Git; os testes não vão junto."""
    destination = Path(destination)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    if Path(origin).is_dir():
        for name in PACKAGE:
            if (Path(origin) / name).is_dir():
                shutil.copytree(Path(origin) / name, destination / name, ignore=ignore)
        return destination
    raw = subprocess.run(["git", "-C", str(REPOSITORY), "archive", origin], capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory() as folder, tarfile.open(fileobj=BytesIO(raw)) as bundle:
        bundle.extractall(folder, filter="data") if hasattr(tarfile, "data_filter") else bundle.extractall(folder)
        return source(folder, destination)


def version(folder):
    return json.loads((Path(folder) / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]


class Ambiente:
    def __init__(self, package, tasks=(), records=(), new=None):
        self.base = Path(tempfile.mkdtemp(prefix="yabook-fluxo-")).resolve()
        self.home, self.repo = self.base / "casa", self.base / "projetos/loja"
        self.plugin = self.home / ".local/share/yabook/claude-marketplace/plugins/yabook"
        self.package, self.novo, self.records = Path(package), Path(new or package), list(records)
        self.steps, self.hooks, self.delivered, self.known, self.python = [], [], set(), [], sys.executable
        self.step_name, self.step_start = "preparar", time.monotonic()
        self.calls = self.base / "vigia.jsonl"
        self.github = self.base / "github.json"
        self.github.write_text(json.dumps(dict(proximo=1, issues={}, prs={})), encoding="utf-8")
        for folder in (self.home / ".config/yabook", self.home / ".claude", self.repo, self.base / "tmp"):
            folder.mkdir(parents=True)
        self.env = self._environment()
        # Conta inventada: sem ela, a contagem de uso do Claude nem começa.
        (self.home / ".claude.json").write_text(json.dumps(dict(oauthAccount=dict(organizationUuid="org-de-teste"))))
        self.config = dict(memory_root=str(self.home / "memoria"), learning=dict(mode="automatic"),
                           tasks=dict(root=str(self.home / "quadro"), machine="teste", policy="automatic"),
                           projects={str(self.repo): SCOPE})
        (self.home / ".config/yabook/config.json").write_text(json.dumps(self.config), encoding="utf-8")
        for args in (["init", "-q", "-b", "main"], ["remote", "add", "origin", "git@github.com:org/loja.git"],
                     ["commit", "-q", "--allow-empty", "-m", "inicio"]):
            self.run(["git", *args], self.repo)
        self.run([sys.executable, str(self.package / "skills/yabook/scripts/yabook_plugin.py"), "install",
                  "--source", str(self.package), "--output", str(self.plugin)], self.base)
        self.ids = self._base("criar", dict(tarefas=list(tasks), registros=self.records))

    def _environment(self):
        """Ambiente montado do zero: nenhuma variável do YABook, do Claude ou do Codex de quem roda o comando passa."""
        keep = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "LANG", "TZ")
        env = {key: value for key, value in os.environ.items() if key.upper() in keep}
        home = str(self.home)
        system = [str(Path(env.get("SYSTEMROOT", "C:/Windows")) / "System32")] if os.name == "nt" else ["/usr/bin", "/bin"]
        python = {sys.prefix, sys.base_prefix, sys.exec_prefix, str(Path(sys.executable).parent), str(Path(os.__file__).parent)}
        libraries = {str(Path(p).resolve()) for p in python} | python
        roots = [env.get("SYSTEMROOT", "C:/Windows")] if os.name == "nt" else ["/usr", "/etc", "/lib", "/proc", "/dev", "/sys"]
        env.update(HOME=home, USERPROFILE=home, APPDATA=home + "/AppData/Roaming", LOCALAPPDATA=home + "/AppData/Local",
                   TEMP=str(self.base / "tmp"), TMP=str(self.base / "tmp"), TMPDIR=str(self.base / "tmp"),
                   PATH=os.pathsep.join([str(Path(shutil.which("git")).parent), *system]),
                   PYTHONPATH=str(HERE / "vigia"), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file",
                   GIT_CEILING_DIRECTORIES=str(self.base), GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com",
                   FLUXO_VIGIA=str(self.calls), FLUXO_GITHUB=str(self.github), FLUXO_GH=str(HERE / "gh_simulado.py"),
                   FLUXO_PERMITIDO=os.pathsep.join(
                       [str(self.base), str(self.package), str(self.novo), str(HERE), *sorted(libraries), *roots]))
        return env

    def run(self, command, cwd, check=True, **options):
        result = subprocess.run(command, cwd=str(cwd), env=self.env, capture_output=True, text=True, encoding="utf-8",
                                timeout=120, **options)
        if check and result.returncode:
            raise RuntimeError("%s falhou: %s" % (" ".join(map(str, command))[:200], (result.stderr or result.stdout)[-800:]))
        return result

    def _base(self, action, spec=None):
        env = dict(self.env, PYTHONPATH=os.pathsep.join([self.env["PYTHONPATH"], str(self.plugin / "skills/yabook/scripts")]))
        result = subprocess.run([sys.executable, str(HERE / "base_falsa.py"), action], input=json.dumps(spec), env=env,
                                cwd=str(self.base), capture_output=True, text=True, encoding="utf-8", timeout=120)
        if result.returncode:
            raise RuntimeError("base falsa: " + result.stderr[-1500:])
        return json.loads(result.stdout)

    # Passos e conferências ------------------------------------------------------------
    def passo(self, name):
        now = time.monotonic()
        self.steps.append(dict(nome=self.step_name, ms=round((now - self.step_start) * 1000)))
        self.step_name, self.step_start = name, now

    def confere(self, expected, received, ok=None):
        if not (expected == received if ok is None else ok):
            raise Falha(self.step_name, expected, received)

    def contem(self, text, received):
        self.confere("texto com “%s”" % text, received or "(vazio)", text in (received or ""))

    def nao_contem(self, text, received):
        self.confere("texto sem “%s”" % text, received, text not in (received or ""))

    # Quadro --------------------------------------------------------------------------
    def quadro(self):
        """Estado dos cards depois que o segundo plano termina."""
        self.espera()
        return self._base("ler")

    def card(self, key=None, issue=None):
        board = self.quadro()
        for item in board["cards"].values():
            if item["id"] == self.ids.get(key) or issue and "org/loja#%d" % issue in item.get("issue", []):
                return dict(item, caminho=[m["para"] for m in board["movimentos"] if m["tarefa"] == item["id"]])
        raise Falha(self.step_name, "card de %s" % (key or "#%d" % issue), "nenhum card")

    def log(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text(encoding="utf-8").splitlines() if line]

    def espera(self):
        """Espera os processos que o hook deixou em segundo plano, para a conferência não depender da sorte."""
        limit = time.monotonic() + BACKGROUND_LIMIT
        while True:
            log = self.log()
            missing = ({item["token"] for item in log if item["tipo"] == "lancado"}
                       - {item["token"] for item in log if item["tipo"] == "terminado"})
            if not missing:
                return
            if time.monotonic() > limit:
                raise Falha(self.step_name, "segundo plano terminado em %d s" % BACKGROUND_LIMIT, "%d em aberto" % len(missing))
            time.sleep(0.1)

    # Fim do fluxo ---------------------------------------------------------------------
    def stats(self):
        path = self.home / ".config/yabook/hook-stats.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def garantias(self):
        """Vale para todo fluxo: nada fora da casa temporária, nenhum erro engolido, tempo e tamanho no limite."""
        self.passo("garantias")
        self.espera()
        leaks = [item for item in self.log() if item["tipo"] in ("fora", "rede", "programa")]
        self.confere("nada fora da casa temporária", leaks[:5], not leaks)
        errors = []
        for row in self.stats():
            if row.get("result") == "erro":
                known = next((text for event, part, text in CONHECIDOS if row["event"] == event and part in row["error"]), None)
                if not known:
                    errors.append(row)
                elif known not in self.known:
                    self.known.append(known)
        self.confere("nenhum erro registrado pelo hook", errors[:3], not errors)
        slow = [(item["evento"], item["ms"]) for item in self.hooks if item["ms"] > TIME_LIMIT * 1000]
        self.confere("hook em até %g s" % TIME_LIMIT, slow, not slow)

    def indicadores(self):
        """Indicadores da lista da #758 que o fluxo consegue calcular; `None` quer dizer sem dado."""
        times = [item["ms"] for item in self.hooks]
        starts = [item["tokens"] for item in self.hooks if item["evento"] == "SessionStart"]
        prompts = [item["tokens"] for item in self.hooks if item["evento"] == "UserPromptSubmit"]
        used = {i for row in self.stats() if row["event"] == "MemoriaUso" for i in row.get("usados", [])}
        try:
            board = self.quadro()
            cards = [c for c in board["cards"].values() if c.get("issue")]
            paths = {c["id"]: {m["para"] for m in board["movimentos"] if m["tarefa"] == c["id"]} for c in cards}
            skipped = sum(1 for c in cards if c["papel"] in CLOSED
                          for stage in STAGES[:STAGES.index(c["papel"])] if stage not in paths[c["id"]])
            orphans = sum(1 for c in cards if not c.get("pai"))
        except Exception:  # o fluxo que quebrou a base ainda mostra os outros números
            cards, skipped, orphans = [], None, None
        return dict(chamadas_hook=len(times), hook_ms_mediano=round(statistics.median(times)) if times else None,
                    hook_ms_maior=max(times, default=None), tokens_inseridos=sum(item["tokens"] for item in self.hooks),
                    tokens_inicio=max(starts, default=None),
                    tokens_por_mensagem=round(statistics.mean(prompts)) if prompts else None,
                    registros_entregues=len(self.delivered), registros_usados=len(used),
                    etapas_puladas=skipped if cards else None, cards_sem_epico=orphans if cards else None)

    def fecha(self):
        try:
            self.espera()
        except Falha:
            pass
        for _ in range(20):  # no Windows um processo que acabou de sair ainda segura a pasta
            for path in self.base.rglob("*"):
                if path.is_file() and not os.access(path, os.W_OK):  # objetos do Git são somente leitura
                    path.chmod(0o600)
            shutil.rmtree(self.base, ignore_errors=True)
            if not self.base.exists():
                return
            time.sleep(0.25)


class Resposta:
    def __init__(self, output, records=()):
        self.records = records
        hook = output.get("hookSpecificOutput") or {}
        self.text, self.title, self.output = hook.get("additionalContext", ""), hook.get("sessionTitle", ""), output

    def memoria(self):
        """Registros entregues neste texto; memória cortada no meio não passa."""
        found = self._abertura()
        for mark in ("Memória: ", "Pistas de memória para esta tarefa (confirmar condições e fontes atuais): "):
            for match in re.finditer(r"(?m)^" + re.escape(mark), self.text):
                data, _ = json.JSONDecoder().raw_decode(self.text, match.end())
                for section, items in data.items():
                    if isinstance(items, list) and section != "scope":
                        found.update({item["id"]: dict(item, secao=section) for item in items})
        return found

    def _abertura(self):
        """Início da conversa: linhas só com título e conteúdo; o id vem da base falsa, pelo título."""
        start = re.search(r"(?m)^Memória(?: de .*)?:$", self.text)
        if not start:
            return {}
        end = self.text.find("\nUse index", start.end())
        if end < 0:
            raise ValueError("memória do início sem o aviso final")
        sections = {"Preferências permanentes:": "preferences", "Perfil:": "profile", "Assuntos:": "topics"}
        found, section = {}, None
        for line in self.text[start.end():end].splitlines():
            section = sections.get(line, section)
            for item in self.records:
                if line.startswith("- %s: " % item["title"]):
                    found[item["id"]] = dict(id=item["id"], title=item["title"], secao=section,
                                             content=line[len(item["title"]) + 4:])
                elif "só o título" in line.casefold() and item["title"] in line.partition(": ")[2].split("; "):
                    found[item["id"]] = dict(id=item["id"], title=item["title"], secao="index")
        return found


class Conversa:
    """Uma conversa do Claude: manda ao hook os mesmos eventos, com os comandos que o plugin declara."""

    def __init__(self, env, cwd=None):
        self.env, self.cwd, self.id, self.shown = env, Path(cwd or env.repo), str(uuid.uuid4()), {}
        self.transcript = env.home / ".claude/projects/loja" / (self.id + ".jsonl")
        self.transcript.parent.mkdir(parents=True, exist_ok=True)
        self.transcript.write_text("", encoding="utf-8")
        self.load()

    def load(self):
        """O Claude lê os hooks ao abrir a conversa; atualizar o plugin não muda os da conversa aberta."""
        manifest = json.loads((self.env.plugin / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        extra = manifest.get("hooks") or []
        self.hooks = {}
        for name in dict.fromkeys(["hooks/hooks.json", *([extra] if isinstance(extra, str) else extra)]):
            for event, groups in json.loads((self.env.plugin / name).read_text(encoding="utf-8"))["hooks"].items():
                self.hooks.setdefault(event, []).extend((group.get("matcher"), hook) for group in groups
                                                         for hook in group["hooks"])

    def evento(self, name, **fields):
        event = dict(fields, hook_event_name=name, session_id=self.id, cwd=str(self.cwd), transcript_path=str(self.transcript))
        merged = {}
        for matcher, hook in self.hooks.get(name, []):
            if matcher and "tool_name" in fields and fields["tool_name"] not in matcher.split("|"):
                continue  # o Claude nem abre o hook
            words = [hook["command"], *hook["args"]] if "args" in hook else shlex.split(hook["command"])
            command = [word.replace("${CLAUDE_PLUGIN_ROOT}", self.env.plugin.as_posix()) for word in words]
            command[0] = sys.executable if command[0].startswith("python") else command[0]
            started = time.monotonic()
            try:
                result = subprocess.run(command, input=json.dumps(event, ensure_ascii=False), cwd=str(self.cwd),
                                        env=dict(self.env.env, CLAUDECODE="1", CLAUDE_PLUGIN_ROOT=str(self.env.plugin)),
                                        capture_output=True, text=True, encoding="utf-8", timeout=hook["timeout"])
            except subprocess.TimeoutExpired:
                raise Falha(self.env.step_name, "%s em até %d s" % (name, hook["timeout"]), "encerrado pelo host") from None
            spent = round((time.monotonic() - started) * 1000)
            if result.returncode or result.stderr.strip():
                raise Falha(self.env.step_name, "%s sem erro" % name, "saída %d: %s" % (result.returncode, result.stderr[-600:]))
            answer = Resposta(json.loads(result.stdout), self.env.records)
            self.env.hooks.append(dict(evento=name, ms=spent, tokens=(len(answer.text) + 3) // 4))
            self.env.confere("%s com até %d caracteres" % (name, TEXT_LIMIT), len(answer.text), len(answer.text) <= TEXT_LIMIT)
            merged.update(answer.output)
        answer = Resposta(merged, self.env.records)
        self._memoria(answer)
        return answer

    def _memoria(self, answer):
        """Nada sai cortado e nada fica marcado como entregue sem ter saído no texto desta conversa."""
        try:
            records = answer.memoria()
        except ValueError as error:
            raise Falha(self.env.step_name, "registros de memória inteiros", "texto cortado: %s" % error) from None
        for identifier, item in records.items():
            self.env.confere("registro %s com título" % identifier, item, bool(item.get("title")))
            self.shown.setdefault(identifier, set()).add(item["secao"])
        for identifier in re.findall(r"\bREG-[A-Z0-9-]+\b", answer.text):  # avisos que citam o registro fora do JSON
            self.shown.setdefault(identifier, set())
        self.env.delivered |= set(records)
        marked = {key.split(":", 1)[1].rsplit("@", 1)[0] for key in self.estado().get("delivered", {})}
        self.env.confere("marcados como entregues só os que saíram", sorted(marked - set(self.shown)), marked <= set(self.shown))

    def estado(self):
        import hashlib
        path = self.env.home / ".config/yabook/sessions" / (hashlib.sha256(self.id.encode()).hexdigest() + ".json")
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def abre(self, source="startup"):
        return self.evento("SessionStart", source=source)

    def diz(self, prompt):
        self._transcript("user", prompt)
        return self.evento("UserPromptSubmit", prompt=prompt)

    def responde(self, message):
        """Fim da resposta do agente."""
        self._transcript("assistant", message)
        return self.evento("Stop", stop_hook_active=False, last_assistant_message=message)

    def _transcript(self, role, text):
        message = dict(role=role, content=[dict(type="text", text=text)])
        if role == "assistant":
            message.update(id=uuid.uuid4().hex, model="modelo-de-teste", usage=dict(input_tokens=100, output_tokens=20))
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type=role, timestamp=stamp, sessionId=self.id, message=message)) + "\n")

    def edita(self, path, content="x\n"):
        path = Path(path)
        tool = dict(tool_name="Write", tool_input=dict(file_path=str(path), content=content))
        self.evento("PreToolUse", **tool)
        path.write_text(content, encoding="utf-8")
        return self.evento("PostToolUse", **tool, tool_response=dict(filePath=str(path)))

    def comando(self, command):
        """Comando de shell do agente: executa de verdade (o `gh` é o simulado) e entrega o resultado ao hook."""
        tool = dict(tool_name="Bash", tool_input=dict(command=command))
        self.evento("PreToolUse", **tool)
        cwd, output = self.cwd, []
        for part in command.split(" && "):
            words = shlex.split(part)
            if words[0] == "cd":
                cwd = (cwd / words[1]).resolve()
                continue
            program = {"python3": [sys.executable], "gh": [sys.executable, str(HERE / "gh_simulado.py")]}.get(words[0], [words[0]])
            result = self.env.run([*program, *words[1:]], cwd, check=False)
            output.append(result.stdout)
            self.env.confere("comando executado: " + part, result.stderr[-600:], not result.returncode)
        return self.evento("PostToolUse", **tool, tool_response=dict(stdout="".join(output), stderr="", interrupted=False))

    def tasks(self, arguments):
        return self.comando('python3 "%s" %s' % ((self.env.plugin / "skills/yabook/scripts/yabook_tasks.py").as_posix(), arguments))
