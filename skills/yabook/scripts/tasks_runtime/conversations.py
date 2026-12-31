"""Tela Conversas do site (#859): lista as conversas recentes desta máquina e lê as últimas mensagens.

Só lê o histórico local dos agentes: nenhuma sessão é iniciada nem encerrada e nenhum texto vai para o
repositório de tarefas. `rounds.chats` dá o estado das conversas com tarefa; as demais vêm do próprio
histórico do Claude, porque só aparecem em `rounds` enquanto o turno está aberto.
"""

import datetime
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from notices import CLOSED, SYSTEM, VOICE

from . import agents, events, rounds, tree

HOURS = 12
TURNS = 3
TEXT_LIMIT = 20000
TAILS = (512 * 1024, 4 * 1024 * 1024, 16 * 1024 * 1024)  # amplia só quando o trecho não tem mensagens suficientes
WORKING_MINUTES = 15  # sem gravar por mais tempo que isso, o turno sem fim foi interrompido
ASKING = ("AskUserQuestion", "ExitPlanMode")
SCOPES = ("trabalho", "pessoal", "tudo")
INJECTED = r"<(?P<host>ide_opened_file|ide_selection|system-reminder|browser_instruction)\b[^>]*>.*?</(?P=host)>"
PASTE = r"<pasted_content\b[^>]*>.*?</pasted_content\b[^>]*>"
# Vale o trecho que abre primeiro: marca dentro de colagem, seleção, argumentos ou outro aviso não conta sozinha.
# Bloco de código e colagem, mesmo sem fechamento, ficam como estão; o [SYSTEM NOTIFICATION não alcança o comando seguinte.
KEEP = r"^```.*?^```|<pasted_content\b[^>]*>.*?(?:</pasted_content\b[^>]*>|\Z)|<command-args>.*?</command-args>"
MESSAGE = re.compile(r"(?P<keep>%s)|(?P<notice>%s|%s(?:</system-reminder>|(?=^<command-name>)|\Z))|%s" % (
    KEEP, CLOSED, SYSTEM, INJECTED), re.S | re.M)
COMMAND_TEXT = re.compile(r"(?P<keep>%s)|(?P<notice>%s)|%s" % (PASTE, CLOSED, INJECTED), re.S | re.M)
NOT_SPEECH = ("[Request interrupted", "<local-command", "<task-notification")
PASTED = re.compile(r"</?pasted_content\b[^>]*>")
COMMAND = re.compile(r"<command-name>(.*?)</command-name>", re.S)
ARGUMENTS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
CODEX_REQUEST = "## My request for Codex:"
_cache = {}


def _homes():
    """Pastas do Claude nesta máquina: a configurada e as de outras contas, sem repetir as ligadas por link."""
    folders = [Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"), *sorted(Path.home().glob(".claude*"))]
    found = {}
    for folder in folders:
        projects = folder / "projects"
        if projects.is_dir():
            found.setdefault(projects.resolve(), None)
    return list(found)


def _files():
    """Histórico de cada conversa do Claude, por id. Subagentes ficam em subpastas e não entram."""
    found = {}
    for projects in _homes():
        for path in projects.glob("*/*.jsonl"):
            if rounds.CODEX_SESSION_ID.fullmatch(path.stem):
                found.setdefault(path.stem.lower(), path)
    return found


def _clean(pattern, text):
    """Texto sem avisos nem contexto do host; colagem e argumentos de comando ficam como estão."""
    return pattern.sub(lambda found: found["keep"] or "", text.strip()).strip()


def _person(item):
    """Texto que a pessoa escreveu nesta linha, ou None. Contexto do host e recados de agentes não contam."""
    if item.get("type") == "attachment":  # mensagem enviada durante um turno
        extra = item.get("attachment") or {}
        if extra.get("type") != "queued_command" or extra.get("commandMode") != "prompt":
            return None
        origin, content = extra.get("origin"), extra.get("prompt")
        if not isinstance(origin, dict):
            return None
    elif item.get("type") == "user" and isinstance(item.get("message"), dict):
        if item.get("isMeta") or item.get("isCompactSummary"):
            return None
        origin, content = item.get("origin"), item["message"].get("content")
    else:
        return None
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return None
    blocks = content if isinstance(content, list) else [dict(type="text", text=content or "")]
    blocks = [block for block in blocks if isinstance(block, dict)]
    texts = [str(block.get("text") or "").strip() for block in blocks if block.get("type") == "text"]
    cleaned = [VOICE.sub("", _clean(MESSAGE, text)) for text in texts]  # um por um: aviso de um bloco não alcança o seguinte
    text = "\n".join(cleaned)
    command = COMMAND.search(re.sub(PASTE, "", text, flags=re.S))
    if command:
        if not isinstance(origin, dict):  # comando do próprio Claude, como /model
            return None
        arguments = ARGUMENTS.search(text)
        text = (command.group(1) + " " + (_clean(COMMAND_TEXT, arguments.group(1)) if arguments else "")).strip()
    else:
        text = "\n".join(part for part in cleaned if not part.startswith(NOT_SPEECH))
    text = PASTED.sub("", text).strip()
    if text:
        return text
    automatic = any(part.startswith(NOT_SPEECH) for part in cleaned) or any(
        found["notice"] for part in texts for found in MESSAGE.finditer(part))
    # Com origem humana, a imagem é da pessoa mesmo ao lado de um aviso.
    return "[imagem]" if (isinstance(origin, dict) or not automatic) and any(block.get("type") == "image" for block in blocks) else None


def _question(block):
    data = block.get("input") or {}
    if block.get("name") == "ExitPlanMode":
        return str(data.get("plan") or "Plano pronto para a sua aprovação.")
    return "\n\n".join(str(item.get("question") or "") for item in data.get("questions") or [] if isinstance(item, dict))


def _claude(rows):
    """(turnos, entrada, encerrado, pergunta, horário) do trecho lido."""
    turns, entry, ended, asking, stamp = [], None, True, None, None
    for row in rows:
        if '"type":"user"' not in row and '"type":"assistant"' not in row and '"queued_command"' not in row:
            continue
        try:
            item = json.loads(row)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("isSidechain"):
            continue
        entry = item.get("entrypoint") or entry
        if item.get("type") == "assistant" and isinstance(item.get("message"), dict):
            message = item["message"]
            blocks = [block for block in message.get("content") or [] if isinstance(block, dict)]
            text = "\n\n".join(block["text"].strip() for block in blocks if block.get("type") == "text" and block.get("text"))
            question = next((block for block in blocks if block.get("type") == "tool_use" and block.get("name") in ASKING), None)
            if question:
                asking, text = question.get("id"), "\n\n".join(part for part in (text, _question(question)) if part)
            if text and turns:
                turns[-1]["resposta"] = text
            ended, stamp = message.get("stop_reason") in ("end_turn", "stop_sequence"), item.get("timestamp") or stamp
            continue
        text = _person(item)
        if text:
            turns.append(dict(pessoa=text, resposta="", ts=item.get("timestamp")))
            ended, asking, stamp = False, None, item.get("timestamp") or stamp
        elif asking and any(isinstance(block, dict) and block.get("tool_use_id") == asking
                            for block in (item.get("message") or {}).get("content") or []):
            asking = None
        elif "[Request interrupted" in row:
            ended, asking = True, None
    return turns, entry, ended, bool(asking), stamp


def _codex(rows):
    turns, stamp = [], None
    for row in rows:
        try:
            item = json.loads(row)
        except ValueError:
            continue
        message = rounds._message(item) if isinstance(item, dict) else None
        if not message:
            continue
        role, text = message
        stamp = item.get("timestamp") or stamp
        if role == "user":
            text = text.split(CODEX_REQUEST, 1)[-1].strip()
            if text and not text.startswith(("# AGENTS.md", "<")):
                turns.append(dict(pessoa=text, resposta="", ts=item.get("timestamp")))
        elif turns:
            turns[-1]["resposta"] = text
    return turns, "codex", True, False, stamp


def read(path, agent="claude"):
    """Fim da conversa, relido só quando o arquivo muda."""
    try:
        stat = Path(path).stat()
    except (OSError, TypeError):
        return None
    mark = (stat.st_mtime_ns, stat.st_size)
    known = _cache.get(str(path))
    if known and known[0] == mark:
        return known[1]
    for tail in TAILS:
        turns, entry, ended, asking, stamp = (_codex if agent == "codex" else _claude)(rounds._lines(path, tail))
        if len(turns) >= TURNS or stat.st_size <= tail:
            break
    clip = lambda text: text if len(text) <= TEXT_LIMIT else text[:TEXT_LIMIT] + "…"
    result = dict(turnos=[dict(turn, pessoa=clip(turn["pessoa"]), resposta=clip(turn["resposta"])) for turn in turns[-TURNS:]],
                  entrada=entry, encerrado=ended, pergunta=asking, ts=stamp)
    if len(_cache) > 200:
        _cache.clear()
    _cache[str(path)] = (mark, result)
    return result


def _working_folder(path):
    """Pasta em que a conversa começou: é por ela que o Claude a encontra no terminal."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for _, row in zip(range(40), handle):
                found = re.search(r'"cwd":("(?:[^"\\]|\\.)*")', row)
                if found:
                    return json.loads(found.group(1))
    except (OSError, ValueError):
        pass
    return None


def _task(store, index, conversation, owners):
    """Tarefa de uma conversa sem rodada recente: a ativa da sessão ou a frente do agente."""
    from . import capture  # só aqui: a tela e o aviso leem os chats sem carregar a captura
    state = capture._read(capture._session_file(store, conversation), {})
    if state.get("sem_tarefa"):
        return None
    owner = owners.get(("claude", conversation)) or {}
    return index.get(state.get("ativa") or state.get("epico") or owner.get("frente"))


def listing(store, machine=None, now=None):
    """Conversas das últimas horas nesta máquina, com ou sem tarefa, da mais recente para a mais antiga."""
    now = now or datetime.datetime.now().astimezone()
    since = now - datetime.timedelta(hours=HOURS)
    index, files = tree.index_of(store.view()), _files()
    owners = {(chat.get("provedor"), chat.get("conversa")): agent for agent in agents.all_agents(store)
              if agent.get("estado") != "mesclado" for chat in agent.get("chats", [])}
    codes = agents.tickets(store, owners.values(), index)
    result, seen = [], set()
    for chat in rounds.chats(store, now, HOURS, machine=machine):
        conversation = chat.get("conversa") or ""
        seen.add(conversation.lower())
        detail = read(files.get(conversation.lower())) if chat["agente"] == "claude" else None
        task = index.get(chat.get("tarefa"))
        result.append(dict(chat, onde=_place(chat["agente"], detail), pessoal=tree.personal(task, index) if task else True))
        if detail and detail["pergunta"]:
            result[-1]["estado"] = "precisa de voce"
    for conversation, path in files.items():
        try:
            recent = path.stat().st_mtime >= since.timestamp()
        except OSError:
            continue
        detail = read(path) if recent and conversation not in seen else None
        moment = rounds._moment(detail["ts"]) if detail and detail["ts"] else None
        # Execução automática (`claude -p`) não é conversa da pessoa.
        if not moment or moment < since or not detail["turnos"] or str(detail["entrada"] or "").startswith("sdk"):
            continue
        task = _task(store, index, conversation, owners) or {}
        owner = owners.get(("claude", conversation)) or {}
        from chat_title import chat_titles, plain_title
        titles = chat_titles(path)
        done, step = rounds.summarize(detail["turnos"][-1]["resposta"])
        working = not detail["encerrado"] and now - moment <= datetime.timedelta(minutes=WORKING_MINUTES)
        result.append(dict(agente="claude", conversa=conversation, maquina=machine or "", agente_id=owner.get("numero"),
                           agente_chave=owner.get("_arquivo"), agente_rotulo=codes.get(agents.reference(owner)) if owner else None, ts=moment.astimezone().isoformat(timespec="seconds"),
                           estado="precisa de voce" if detail["pergunta"] else "trabalhando" if working else "terminou",
                           aguardando=None, tarefa=task.get("id"), numero=task.get("numero"),
                           demanda=tree.inherited(task, index, "demanda") if task else None, titulo=task.get("titulo"),
                           titulo_chat=plain_title(titles.get("custom") or titles.get("ai")), resultado=done, proxima_etapa=step,
                           onde=_place("claude", detail), pessoal=tree.personal(task, index) if task else True))
    for chat in result:
        chat.pop("subagentes", None)
    return sorted(result, key=lambda chat: rounds._moment(chat["ts"]), reverse=True)


def _place(agent, detail):
    if agent == "codex":
        return "codex"
    entry = (detail or {}).get("entrada")
    return "vscode" if entry == "claude-vscode" else "terminal" if entry == "cli" else None


def _transcript(agent, conversation):
    if agent not in ("claude", "codex") or not rounds.CODEX_SESSION_ID.fullmatch(conversation or ""):
        raise ValueError("Conversa inválida")
    return (_files() if agent == "claude" else rounds._codex_transcripts()).get(conversation.lower())


def messages(agent, conversation):
    """Últimas mensagens da pessoa com a resposta de cada uma."""
    detail = read(_transcript(agent, conversation), agent)
    if detail is None:
        return dict(disponivel=False, turnos=[], motivo="O histórico desta conversa não está nesta máquina.")
    return dict(disponivel=True, turnos=detail["turnos"])


def _running_editor():
    """Executável do VS Code que já está aberto.

    O link `vscode://` abre a instalação registrada no sistema, que pode não ser a que está em uso: nesse
    caso ela sobe uma segunda cópia inteira do VS Code. Por isso, no Linux, o pedido vai direto à que está aberta.
    """
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            target = Path(os.readlink(folder / "exe"))
        except OSError:
            continue
        if target.name in ("code", "code-insiders") and (target.parent / "bin" / target.name).is_file():
            found.append((int(folder.name), target.parent / "bin" / target.name))
    return str(min(found)[1]) if found else None


CHAT_ROUTE = (0, 24, 0)  # primeira versão da extensão do YABook que abre a conversa pelo link


def _claude_link(conversation):
    """O link do Claude abre sempre uma aba; pela extensão do YABook, vale o lugar que a pessoa escolheu (#1220)."""
    versions = []
    for folder in (Path.home() / ".vscode" / "extensions").glob("yalabs.yabook-*"):
        if match := re.fullmatch(r"yalabs\.yabook-(\d+)\.(\d+)\.(\d+)", folder.name):
            versions.append(tuple(map(int, match.groups())))
    if versions and max(versions) >= CHAT_ROUTE:
        return "vscode://yalabs.yabook/conversa?id=" + conversation
    return "vscode://anthropic.claude-code/open?session=" + conversation


def open_chat(agent, conversation):
    """Abre a conversa onde a pessoa a usa. Nunca inicia o VS Code: sem ele aberto, só avisa."""
    path = _transcript(agent, conversation)
    if path is None:
        return dict(modo="aviso", texto="O histórico desta conversa não está nesta máquina.")
    place = _place(agent, read(path, agent))
    if place == "terminal":
        folder, resume = _working_folder(path), "claude --resume " + conversation
        quoted = folder and (shlex.quote(folder) if os.name == "posix" else '"%s"' % folder)
        # O PowerShell 5.1 não aceita `&&`; `pushd` também troca de unidade no cmd.
        joined = "cd %s && %s" if os.name == "posix" else "pushd %s\n%s"
        return dict(modo="comando", texto=joined % (quoted, resume) if folder else resume)
    link = "vscode://openai.chatgpt/local/" + conversation if agent == "codex" else _claude_link(conversation)
    if not sys.platform.startswith("linux"):
        return dict(modo="link", url=link)
    editor = _running_editor()
    if not editor:
        return dict(modo="aviso", texto="O VS Code não está aberto. Abra-o e tente de novo.")
    subprocess.Popen([editor, "--open-url", link], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return dict(modo="editor")


def action(board, body):
    """Ações da tela. Os eventos só contam o uso, sem o id nem o texto da conversa."""
    if not isinstance(body, dict) or body.get("acao") not in ("abertura", "lida", "abrir"):
        raise ValueError("Ação de conversa inválida")
    root, machine = board.store.root, board.cfg.get("machine")
    if body["acao"] == "abertura":
        scope = body.get("recorte") if body.get("recorte") in SCOPES else "trabalho"
        events.record(root, machine, "quadro", "conversas_tela", analisado=True, recorte=scope)
        return dict(registrado=True)
    if body["acao"] == "lida":
        events.record(root, machine, "quadro", "conversas_lida", analisado=True)
        return dict(registrado=True)
    result = open_chat(body.get("agente"), body.get("conversa"))
    if result["modo"] != "aviso":
        events.record(root, machine, "quadro", "conversas_abrir", analisado=True)
    return result
