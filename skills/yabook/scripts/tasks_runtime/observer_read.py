"""Leitura das conversas para o Observador (#941): turnos do Claude e do Codex e o que pode ser analisado.

Só lê. Conversa ou turno de outro projeto, de card do trabalho ou de pasta não identificada fica de fora;
do que foi pulado sai apenas a contagem por motivo.
"""
import json
import re
import time
from pathlib import Path

from repo_identity import ADDRESSES, identity

from . import conversations, remote, rounds, tree

HOME = identity(ADDRESSES[0])
IDLE_HOURS = 24  # turno sem fim parado por mais tempo que isso foi abandonado e já pode ser lido
OWN_RUN = re.compile(r"yabook_observador\.py\W+(?:separar|fechar)")
REPO_REF = re.compile(r"(?<![\w/.-])([\w.-]+/[\w.-]+)#(\d+)")
CARD = re.compile(r"(?<![\w./])@(\d{1,5})\b")
MEMORY = re.compile(r"\b(?:kn|proc|dec|ep|pref|ent|top)-[a-z0-9]+(?:-[a-z0-9]+)+\b")
CLAUDE_MARKS = ('"type":"user"', '"type":"assistant"', '"queued_command"', 'knowledge')
MEMORY_FOLDERS = ("records", "episodes", "entities", "groups")


def _turn(start, when):
    return dict(inicio=start, ts=when, pessoa="", falas=[], chamadas=[], erros=[], memorias=set(), pastas=set(), fim=False)


def _body(content):
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def _claude(rows, meta):
    """Turnos do Claude. Recado de outra sessão abre o turno, mas não conta como fala da pessoa."""
    turn, names = None, {}
    for start, raw in rows:
        if not any(mark in raw for mark in CLAUDE_MARKS):
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("isSidechain"):
            continue
        meta.setdefault("entrada", item.get("entrypoint"))
        message = item.get("message") if isinstance(item.get("message"), dict) else {}
        content = message.get("content")
        blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
        results = [block for block in blocks if block.get("type") == "tool_result"]
        person = conversations._person(item)
        if person or (item.get("type") == "user" and not results and not item.get("isMeta")):
            if turn:
                yield turn
            turn = None
        if turn is None:
            turn = _turn(start, item.get("timestamp"))
            turn["pessoa"] = person or ""
        if item.get("cwd"):
            turn["pastas"].add(item["cwd"])
        if item.get("type") == "attachment" and "knowledge" in raw:
            # Registros que o YABook entregou; só os ids interessam.
            turn["memorias"] |= {name for name in re.findall(r'\\*"id\\*":\s*\\*"([a-z0-9-]+)\\*"', raw) if MEMORY.fullmatch(name)}
        for block in results:
            if block.get("is_error"):
                turn["erros"].append(dict(ts=item.get("timestamp"), chamada=names.get(block.get("tool_use_id"), ""),
                                          texto=_body(block.get("content"))))
        if item.get("type") == "assistant":
            for block in blocks:
                if block.get("type") == "text" and block.get("text"):
                    turn["falas"].append((item.get("timestamp"), block["text"]))
                elif block.get("type") == "tool_use":
                    names[block.get("id")] = "%s %s" % (block.get("name"), json.dumps(block.get("input") or {}, ensure_ascii=False))
                    turn["chamadas"].append(names[block.get("id")])
            turn["fim"] = message.get("stop_reason") in ("end_turn", "stop_sequence")
    if turn:
        yield turn


def _codex(rows, meta):
    turn, names = None, {}
    folder = meta.get("pasta")
    for start, raw in rows:
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        payload = item.get("payload") if isinstance(item, dict) and isinstance(item.get("payload"), dict) else {}
        kind = payload.get("type")
        if item.get("type") in ("session_meta", "turn_context"):
            folder = payload.get("cwd") or folder
            if payload.get("source") == "exec" or isinstance(payload.get("source"), dict):
                meta["entrada"] = "sdk"  # execução automática ou subagente
            if turn and folder:
                turn["pastas"].add(folder)
            continue
        message = rounds._message(item)
        if message and message[0] == "user":
            text = message[1].split(conversations.CODEX_REQUEST, 1)[-1].strip()
            if text.startswith(("# AGENTS.md", "<")):
                continue
            if turn:
                yield turn
            turn = _turn(start, item.get("timestamp"))
            turn["pessoa"] = text
            turn["pastas"] |= {folder} if folder else set()
        if turn is None:
            continue
        if message and message[0] == "assistant":
            turn["falas"].append((item.get("timestamp"), message[1]))
        elif kind in ("function_call", "custom_tool_call"):
            names[payload.get("call_id")] = "%s %s" % (payload.get("name"), payload.get("arguments") or payload.get("input") or "")
            turn["chamadas"].append(names[payload.get("call_id")])
        elif kind in ("function_call_output", "custom_tool_call_output"):
            output = _body(payload.get("output"))
            if re.search(r"(?i)exit(?:ed with)? code:? [1-9]|script failed", output[:400]):
                turn["erros"].append(dict(ts=item.get("timestamp"), chamada=names.get(payload.get("call_id"), ""), texto=output))
        elif kind in ("task_complete", "turn_aborted"):
            turn["fim"] = True
    if turn:
        yield turn


def read(path, agent, start=0, now=None, folder=None):
    """(turnos completos, posição para a próxima leitura, execução automática). O turno em andamento fica para depois."""
    path = Path(path)
    stat = path.stat()
    end = start = start if 0 <= start <= stat.st_size else 0

    def rows():
        nonlocal end
        with open(path, "rb") as stream:
            stream.seek(start)
            for raw in stream:
                if not raw.endswith(b"\n"):  # linha ainda sendo gravada
                    return
                position, end = end, end + len(raw)
                yield position, raw.decode("utf-8", errors="replace")

    meta = dict(pasta=folder)
    turns = list((_codex if agent == "codex" else _claude)(rows(), meta))
    idle = (now or time.time()) - stat.st_mtime > IDLE_HOURS * 3600
    if turns and not turns[-1]["fim"] and not idle:
        end = turns.pop()["inicio"]
    return turns, end, str(meta.get("entrada") or "").startswith("sdk")


def first_folder(path, agent):
    """Pasta em que a conversa começou, lida antes de qualquer fala."""
    if agent == "claude":
        return conversations._working_folder(path)
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            return json.loads(stream.readline())["payload"].get("cwd")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


class Memory:
    """Registros da memória, só para leitura."""

    GENERIC = {"prj-yabook", "prj-ferramentas", "prj-estudos"}

    def __init__(self, root):
        self.root = Path(root)

    def record(self, identifier):
        for folder in MEMORY_FOLDERS:
            try:
                return json.loads((self.root / folder / (identifier + ".json")).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return None

    def projects(self):
        return [path.stem[4:] for path in (self.root / "groups").glob("prj-*.json") if path.stem not in self.GENERIC]

    def ours(self, record):
        return any(str(name).lower() == "yabook" for name in (record or {}).get("scope") or ())

    def foreign(self, identifier):
        record = self.record(identifier)
        return bool(record and record.get("scope")) and not self.ours(record)

    def existed(self, identifier):
        """Registro que já esteve na memória, mesmo que tenha sido apagado."""
        paths = [folder + "/" + identifier + ".json" for folder in MEMORY_FOLDERS]
        return bool(remote.git(self.root, "log", "-1", "--format=%h", "--", *paths, check=False).stdout.strip())


class Scope:
    """Decide se uma conversa ou um turno é do YABook. Na dúvida, fica de fora."""

    def __init__(self, store, config, memory=None):
        self.memory, self._repos = memory, {}
        self.index = tree.index_of(store.list())
        self.cards = {data.get("numero"): data for data in self.index.values()}
        projects = {str(root): self.repo(root) for root in config.get("projects") or {}}
        self.roots = [Path(root) for root, repo in projects.items() if repo == HOME]
        words = {Path(root).name for root, repo in projects.items() if repo != HOME}
        words |= {str(data[key]) for data in self.index.values() for key in ("demanda", "projeto") if data.get(key)}
        words |= set(memory.projects() if memory else ()) | set(store.terms or ())
        # Nomes com hífen, espaço ou sublinhado valem em qualquer grafia.
        names = sorted({"[-_ ]?".join(re.escape(part) for part in re.split(r"[-_ ]+", word) if part)
                        for word in words if len(word) >= 4})
        self.foreign = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(names), re.I) if names else None

    def repo(self, folder):
        """Repositório da pasta; worktree já apagada vale pela pasta mais próxima que ainda existe."""
        folder = str(folder)
        if folder not in self._repos:
            path = Path(folder)
            while not path.is_dir() and path != path.parent:
                path = path.parent
            found = None
            if path.is_dir():
                result = remote.git(path, "remote", "get-url", "origin", check=False)
                found = re.search(r"[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", result.stdout.strip()) if not result.returncode else None
            self._repos[folder] = identity(found.group(1)) if found else None
        return self._repos[folder]

    def refusal(self, turn):
        """Motivo para o turno ficar de fora, ou None."""
        if not turn["pastas"] or any(self.repo(folder) != HOME for folder in turn["pastas"]):
            return "outra pasta"
        text = "\n".join([turn["pessoa"], *(text for _, text in turn["falas"]), *turn["chamadas"],
                          *(error["texto"] for error in turn["erros"])])
        if OWN_RUN.search(text):
            return "rodada do próprio Observador"
        if any(identity(repo) != HOME for repo, _ in REPO_REF.findall(text)) or self.foreign and self.foreign.search(text):
            return "cita outro projeto"
        cards = [self.cards.get(int(number)) for number in CARD.findall(text)]
        if any(card and not tree.personal(card, self.index) for card in cards):
            return "cita card do trabalho"
        if self.memory and any(self.memory.foreign(name) for name in set(MEMORY.findall(text))):
            return "cita memória de outro projeto"
        return None
