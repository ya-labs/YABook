"""Rodadas de agente por tarefa: o que cada conversa fez, para outra conversa retomar.

Cada fim de resposta grava uma linha em `rodadas/<tarefa>/<máquina>.jsonl`, sincronizada com as
tarefas. Um arquivo por máquina evita conflito de merge entre casa e trabalho. O caminho da
transcrição só vale na máquina de origem; resultado e próxima etapa viajam no próprio registro.
"""

import datetime
import functools
import json
import os
import re
from pathlib import Path

from repo_identity import identity
from .tokens import FIELDS

TEXT_LIMIT = 240
TAIL_BYTES = 512 * 1024
TURN_MINUTES = 45  # turno sem fim registrado por mais tempo que isso deixa de contar como em andamento
MESSAGE_LIMIT = 1500
USAGE = FIELDS + ("requisicoes",)  # tokens do turno na rodada (#949)
LIMIT_TAIL = 64 * 1024  # no Codex, depois do fim de turno pelo limite só vêm linhas curtas de estado
LIMIT_WAIT = "limite de uso"
SUBAGENT_IDLE = 15  # minutos sem gravar: a ferramenta mais longa do Claude termina em 10, então ele foi interrompido
SUBAGENT_RECENT = 120  # minutos em que o subagente concluído ainda aparece no chat
SUBAGENT_LIMIT = 5
CODEX_LIMIT = "usage_limit_exceeded"
CODEX_SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)
NEXT_STEP = re.compile(r"^\W*(?:pr[oó]xima\s+etapa|pr[oó]ximo\s+passo|next\s+step)\W*:?\W*(.*)$", re.I)


def _clean(line):
    line = re.sub(r"^[\s#>*\-•|]+", "", line or "")
    line = re.sub(r"[*_`]+", "", line).strip()
    return line if len(line) <= TEXT_LIMIT else line[:TEXT_LIMIT - 1].rstrip() + "…"


def summarize(message):
    """Resultado = primeira linha com conteúdo; próxima etapa = linha marcada como tal."""
    lines = [line for line in (message or "").splitlines() if line.strip()]
    result = next((_clean(line) for line in lines if _clean(line) and not NEXT_STEP.match(_clean(line))), "")
    step = ""
    for index, line in enumerate(lines):
        match = NEXT_STEP.match(_clean(line))
        if match:
            step = _clean(match.group(1)) or (_clean(lines[index + 1]) if index + 1 < len(lines) else "")
    return result, step


def _folder(store, task_id):
    return Path(store.root) / "rodadas" / task_id


def _lines(path, tail=TAIL_BYTES):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(0 if tail is None else max(0, size - tail))
            rows = handle.read().split(b"\n")  # splitlines quebraria a mensagem em U+2028
    except OSError:
        return []
    # Linha a linha: um emoji no texto inteiro faria cada letra dele ocupar quatro bytes.
    rows = [row.decode("utf-8", errors="replace") for row in rows]
    return rows[1:] if tail is not None and size > tail else rows  # A primeira linha pode ter sido cortada.


CHECK = 64  # bytes conferidos antes do ponto em que a leitura continua


def _place(handle, position):
    """Até onde o arquivo foi lido: (qual arquivo é, posição, o que vem logo antes dela)."""
    handle.seek(max(0, position - CHECK))
    return os.fstat(handle.fileno()).st_ino, position, handle.read(min(position, CHECK))


def _continues(handle, place):
    """O arquivo só cresceu desde `place`: não foi trocado, encurtado nem reescrito."""
    return bool(place) and handle.seek(0, 2) >= place[1] and _place(handle, place[1]) == place


def _grown(path, place=None, tail=TAIL_BYTES):
    """(linhas, até onde leu, se continuam as de `place`): só o que foi acrescentado, ou o fim do arquivo quando não dá para continuar.

    A última linha, se ainda está sendo escrita, fica para a próxima leitura."""
    with open(path, "rb", buffering=0) as handle:  # com buffer, conferir 64 bytes leria muito mais
        continued = _continues(handle, place)
        size = handle.seek(0, 2)
        start = place[1] if continued else max(0, size - tail)
        if size - start > tail:
            continued, start = False, size - tail
        handle.seek(start)
        *rows, last = handle.read().split(b"\n")
        read = sum(map(len, rows)) + len(rows)
        if last:
            try:
                json.loads(last)
                rows.append(last)
                read += len(last)
            except ValueError:
                pass
        place = _place(handle, start + read)
    rows = [row.decode("utf-8", errors="replace") for row in rows]
    return rows if continued or not start else rows[1:], place, continued


def _by_tail(*limits):
    """`read(linhas)` vira uma leitura do fim do arquivo, repetida só quando ele muda. Vai ao limite seguinte enquanto der None."""
    def wrap(read):
        known = {}

        @functools.wraps(read)
        def reader(path):
            try:
                stat = os.stat(path)
            except (OSError, TypeError, ValueError):
                return read([])
            mark, saved = (stat.st_mtime_ns, stat.st_size, stat.st_ino), known.get(str(path))
            if saved and saved[0] == mark:
                return saved[1]
            for limit in limits:
                rows = _lines(path, limit)
                found = read(rows)
                if found is not None or stat.st_size <= limit:
                    break
            if rows:  # a leitura que falhou não fica guardada
                known[str(path)] = mark, found
            return found
        return reader
    return wrap


def _records(path, tail=TAIL_BYTES):
    found = []
    for row in _lines(path, tail):
        try:
            item = json.loads(row)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("ts"):
            found.append(item)
    return found


def record(store, machine, task_id, agent, conversation, transcript, message, when, **details):
    made = entry(machine, agent, conversation, transcript, message, when, **details)
    return append(store, machine, task_id, made) if made else None


def entry(machine, agent, conversation, transcript, message, when, *, epic=None, commands=None,
          agent_id=None, model=None, models=None, usage=None):
    """A linha da rodada, sem gravar; None quando a resposta não tem resultado nem próxima etapa."""
    result, step = summarize(message)
    if not (result or step):
        return None
    entry = dict(ts=when.isoformat(timespec="seconds"), agente=agent or "desconhecido", conversa=conversation or "",
                 maquina=machine or "", transcricao=transcript or "", resultado=result, proxima_etapa=step)
    if epic:
        entry["epico"] = epic
    if agent_id:
        entry["agente_id"] = agent_id  # `$n` da frente (#693)
    if model:
        entry["modelo"] = model
    if models and len(models) > 1:
        entry["modelos"] = list(models)
    if usage is not None:
        # Tokens do turno da rodada (#949); vazio quando o turno não trouxe uso: a ficha mostra "sem dado".
        entry["tokens"] = {field: usage[field] for field in USAGE if field in usage} or None
    if commands:
        entry["comandos"] = list(dict.fromkeys(commands))[-40:]  # hashes curtos, para medir retrabalho após troca
    return entry


def has(store, task_id, machine, ident):
    return any(item.get("id") == ident for item in _records(_folder(store, task_id) / ((machine or "local") + ".jsonl")))


def append(store, machine, task_id, entry):
    folder = _folder(store, task_id)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ((machine or "local") + ".jsonl"), "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def history(store, task_id, limit=None):
    items = []
    for path in sorted(_folder(store, task_id).glob("*.jsonl")):
        items.extend(_records(path))
    items.sort(key=lambda item: item["ts"])
    return items[-limit:] if limit else items


def latest(store, task_id):
    """Último registro entre as máquinas, lendo só o fim de cada arquivo."""
    candidates = [rows[-1] for path in _folder(store, task_id).glob("*.jsonl") if (rows := _records(path, 4096))]
    return max(candidates, key=lambda item: item["ts"]) if candidates else None


def _text(content, kinds):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content
                         if isinstance(part, dict) and part.get("type") in kinds and isinstance(part.get("text"), str) and part["text"])
    return ""


def _message(item):
    """(papel, texto) de uma linha de transcrição do Claude ou do Codex; None quando não é fala."""
    if item.get("type") in ("user", "assistant") and isinstance(item.get("message"), dict):
        if item.get("isMeta") or item.get("isSidechain"):
            return None
        role = item["message"].get("role") or item["type"]
        text = _text(item["message"].get("content"), ("text",))
    elif item.get("type") == "response_item" and isinstance(item.get("payload"), dict):
        payload = item["payload"]
        if payload.get("type") != "message" or payload.get("role") not in ("user", "assistant"):
            return None
        role, text = payload["role"], _text(payload.get("content"), ("input_text", "output_text", "text"))
    else:
        return None
    text = (text or "").strip()
    # Contexto injetado por hooks e pelo host não é fala da pessoa.
    if not text or text.startswith(("<system-reminder", "<environment_context", "<user_instructions", "<command-")):
        return None
    return role, text


def messages(transcript, limit=6):
    found = []
    for row in _lines(transcript):
        try:
            item = json.loads(row)
        except ValueError:
            continue
        message = _message(item) if isinstance(item, dict) else None
        if message:
            found.append(message)
    return found[-limit:] if limit else found


def last_assistant(transcript):
    for role, text in reversed(messages(transcript, None)):
        if role == "assistant":
            return text
    return ""


def resume(store, task_id, rounds=5, per_conversation=6, conversations=2):
    """Contexto para outro agente: rodadas recentes e o fim das conversas disponíveis nesta máquina."""
    recent = history(store, task_id, rounds)
    seen, chats = set(), []
    for item in reversed(history(store, task_id)):
        key = (item.get("agente"), item.get("conversa"))
        if key in seen:
            continue
        seen.add(key)
        path = item.get("transcricao") or ""
        available = bool(path) and Path(path).is_file()
        chats.append(dict(agente=item.get("agente"), conversa=item.get("conversa"), maquina=item.get("maquina"),
                          ultima_rodada=item["ts"], transcricao=path, disponivel=available,
                          mensagens=[dict(papel=role, texto=text if len(text) <= MESSAGE_LIMIT else text[:MESSAGE_LIMIT] + "…")
                                     for role, text in (messages(path, per_conversation) if available else [])]))
        if len(chats) >= conversations:
            break
    return dict(rodadas=recent, conversas=chats)


def _moment(value):
    try:
        parsed = datetime.datetime.fromisoformat(value[:-1] + "+00:00" if isinstance(value, str) and value.endswith("Z") else value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def _codex_titles():
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "session_index.jsonl"
    titles = {}
    for line in _lines(path):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("thread_name"), str):
            titles[item["id"]] = item["thread_name"]
    return titles


def _codex_events(transcript, kinds, tail=TAIL_BYTES):
    if not transcript:
        return
    for line in reversed(_lines(transcript, tail)):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "event_msg":
            continue
        payload = event.get("payload")
        kind = payload.get("type") if isinstance(payload, dict) else None
        if kind not in kinds:
            continue
        timestamp = _moment(event.get("timestamp"))
        if timestamp is not None:
            yield kind, timestamp, payload


def _codex_turn_end(transcript, started):
    """Reconcilia o marcador local com o último evento de ciclo do Codex."""
    lifecycle = {"task_started", "task_complete", "turn_aborted"}
    for kind, timestamp, _ in _codex_events(transcript, lifecycle):
        return timestamp if timestamp >= started and kind != "task_started" else None
    return None


def _codex_recent_activity(transcript, since, now):
    kinds = {"user_message", "agent_message", "task_complete", "turn_aborted"}
    return next((stamp for _, stamp, _ in _codex_events(transcript, kinds) if since < stamp <= now), None)


def _limit_reached(limits):
    """Leitura de limites do `token_count` do Codex já no teto."""
    if not isinstance(limits, dict):
        return False
    windows = [limits.get(name) for name in ("primary", "secondary")]
    return bool(limits.get("rate_limit_reached_type")) or any(
        isinstance(window, dict) and (window.get("used_percent") or 0) >= 100 for window in windows)


def _codex_limit(transcript, since):
    """Momento do fim de turno do Codex parado pelo limite de uso, quando é o último ciclo e veio depois de `since`.

    O `task_complete` traz `error.codex_error_info`. Sem erro nem resposta, vale a última leitura de limites do turno."""
    ended = None
    kinds = {"task_started", "task_complete", "turn_aborted", "token_count"}
    for kind, timestamp, payload in _codex_events(transcript, kinds, LIMIT_TAIL):
        if ended is None:
            if kind == "token_count":
                continue
            if kind != "task_complete" or timestamp < since:
                return None
            error = payload.get("error")
            if isinstance(error, dict) or payload.get("last_agent_message") is not None:
                return timestamp if isinstance(error, dict) and error.get("codex_error_info") == CODEX_LIMIT else None
            ended = timestamp
        elif kind == "token_count":
            return ended if _limit_reached(payload.get("rate_limits")) else None
        else:
            return None
    return None


@_by_tail(LIMIT_TAIL, TAIL_BYTES)
def _claude_last(rows):
    """(hora, se é o erro de limite de uso) da última resposta da conversa principal."""
    for line in reversed(rows):
        if '"assistant"' not in line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("type") == "assistant" and not item.get("isSidechain"):
            return _moment(item.get("timestamp")), item.get("isApiErrorMessage") is True and item.get("error") == "rate_limit"
    return None


def _claude_limit(transcript, since):
    """Momento do erro de limite de uso do Claude (`error: rate_limit`), quando é a última resposta da conversa
    principal e veio depois de `since`. Uma nova tentativa grava outra resposta ou abre outro turno.

    Só turnos com o marcador aberto passam por aqui: nesse erro não há fim de turno registrado."""
    moment, limited = _claude_last(transcript) or (None, False)
    return moment if limited and moment and moment >= since else None


def _usage_limit(agent, transcript, since):
    if agent == "claude":
        return _claude_limit(transcript, since)
    return _codex_limit(transcript, since) if agent == "codex" else None


def _codex_transcripts():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    files = {}
    for folder in ("sessions", "archived_sessions"):
        for path in (home / folder).rglob("rollout-*.jsonl"):
            identifier = CODEX_SESSION_ID.search(path.stem)
            if identifier:
                files.setdefault(identifier.group().lower(), path)
    return files


def _claude_recent_reply(transcript, since, now):
    if not transcript:
        return None
    try:
        if Path(transcript).stat().st_mtime < since.timestamp():
            return None
    except OSError:
        return None
    for line in reversed(_lines(transcript)):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") != "assistant":
            continue
        moment = _moment(item.get("timestamp"))
        if moment and since <= moment <= now and _message(item):
            return moment
    return None


@_by_tail(TAIL_BYTES)
def _subagent_finished(rows):
    """O subagente termina ao entregar o resultado à conversa principal ou ao responder sem chamar ferramenta."""
    for line in reversed(rows):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") != "assistant":
            continue
        message = item.get("message") if isinstance(item.get("message"), dict) else {}
        content = message.get("content") if isinstance(message.get("content"), list) else []
        return message.get("stop_reason") == "end_turn" or any(
            isinstance(part, dict) and part.get("name") == "SubagentHandback" for part in content)
    return False


def subagents(transcript, now):
    """Subagentes recentes de uma conversa do Claude, que os grava em `<conversa>/subagents` ao lado da transcrição.

    Em andamento primeiro; depois os concluídos e os parados sem terminar, do mais recente ao mais antigo."""
    found = []
    if not transcript:
        return found
    for path in Path(transcript).with_suffix("").glob("subagents/agent-*.jsonl"):
        meta = path.with_suffix(".meta.json")
        try:
            last, since = path.stat().st_mtime, meta.stat().st_mtime
            idle = (now.timestamp() - last) / 60
            if idle > SUBAGENT_RECENT:
                continue
            info = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(info, dict):
            continue
        state = "terminou" if _subagent_finished(path) else "parado" if idle > SUBAGENT_IDLE else "trabalhando"
        at = lambda value: datetime.datetime.fromtimestamp(value, now.tzinfo).isoformat(timespec="seconds")
        found.append(dict(id=path.stem[len("agent-"):], descricao=info.get("description") or info.get("agentType") or "", tipo=info.get("agentType") or "",
                          modelo=info.get("model") or "", estado=state, desde=at(since), ts=at(last)))
    found.sort(key=lambda item: item["ts"], reverse=True)
    working = [item for item in found if item["estado"] == "trabalhando"]
    return working + [item for item in found if item["estado"] != "trabalhando"][:SUBAGENT_LIMIT]


RUNNING_SILENCE = 600  # segundos sem escrever em que um histórico sem fim de turno ainda conta como trabalhando
RUNNING_TAIL = 512 * 1024


# Um aviso por tarefa que ficou, ou um só para várias, com os ids ou os nomes delas depois da frase. O nome pode citar a frase.
LEFT_BEHIND = re.compile(
    r"\A\s*<task-notification>(?:(?!<status>).)*<status>stopped</status>\s*<summary>"
    r"(?:Background (?:shell command|agent \".*?\") didn't finish before the previous session ended</summary>"
    r"|\d+ background (?:shell command tasks|agents) didn't finish before the previous session ended[.:])", re.S)
NO_REPLY = "No response requested."


def automatic(item):
    """A linha que o Claude grava sem o agente trabalhar: `aviso`, `comando`, `resposta` ou None.

    `aviso`: ao reabrir o chat, o comando ou ajudante em segundo plano que não terminou na sessão anterior. O aviso de
    um que terminou agora não entra: esse acorda o agente. `comando`: o do próprio Claude, como /model, que não traz
    origem. `resposta`: a que ele escreve no lugar do agente quando não há o que responder."""
    message = item.get("message") if isinstance(item.get("message"), dict) else {}
    text, origin = _text(message.get("content"), ("text",)).strip(), item.get("origin")
    if item.get("type") == "assistant":
        return "resposta" if message.get("model") == "<synthetic>" and text == NO_REPLY else None
    if isinstance(origin, dict):
        return "aviso" if origin.get("kind") == "task-notification" and LEFT_BEHIND.match(text) else None
    return "comando" if text.startswith(("<command-name>", "<local-command-")) else None


@_by_tail(RUNNING_TAIL)
def _turn_of(rows):
    """(turno sem fim, quando começou, o que o agente está fazendo, última linha de antes) pelo fim do histórico do Claude.

    A última linha de antes só vem quando depois dela há apenas linhas automáticas: elas mudam o arquivo, não o turno."""
    since, step, last, skipped, before = None, "", None, False, None
    for line in reversed(rows):
        if '"type":"assistant"' not in line and '"type":"user"' not in line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("isSidechain") or item.get("type") not in ("assistant", "user"):
            continue
        message = item.get("message") or {}
        if not isinstance(message, dict):
            continue
        kind = automatic(item)
        if kind in ("aviso", "comando") and (last is None or since):  # só abre o turno a que o agente respondeu
            skipped = skipped or last is None
            continue
        content = message.get("content")
        blocks = content if isinstance(content, list) else [dict(type="text", text=content or "")]
        ended = item["type"] == "assistant" and (
            message.get("stop_reason") == "end_turn" or kind == "resposta" or bool(item.get("isApiErrorMessage")))  # o erro do serviço encerra o turno
        if last is None:
            said = " ".join(str(block.get("text") or "") for block in blocks if isinstance(block, dict))
            last = "fim" if ended or said.startswith("[Request interrupted") else "aberto"
            before = _moment(item.get("timestamp")) if skipped else None
        elif ended:
            break  # daqui para trás é o turno anterior
        for block in reversed(blocks):
            if step or item["type"] != "assistant" or not isinstance(block, dict):
                continue
            # Só o que o agente escreveu: a descrição do comando sai em qualquer língua e não diz o que ele faz.
            step = _text([block], ("text",)).strip()
        if item["type"] == "user" and not any(isinstance(block, dict) and block.get("type") == "tool_result" for block in blocks):
            since = item.get("timestamp") or since
    return last == "aberto", since, step, before


def running(store, now, files, machine=None):
    """{conversa: {desde, passo, subagentes}} de quem trabalha agora. Fonte única da tela Agentes e da Fila.

    O turno aberto pelo gancho não basta: o chat acordado por recado de outro não grava um. Por isso vale também o
    histórico que ainda está sendo escrito e não fechou o turno, e o subagente que a conversa abriu."""
    found = {}
    opened = {str(turn.get("conversa", "")).lower(): turn for turn in open_turns(store, now, machine)}
    for conversation, path in files.items():
        try:
            fresh = now.timestamp() - path.stat().st_mtime < RUNNING_SILENCE
        except OSError:
            continue
        inside = path.with_suffix("").is_dir()
        if not fresh and conversation not in opened and not inside:
            continue
        helpers = [item for item in subagents(path, now) if item["estado"] == "trabalhando"] if inside else []
        working, since, step, before = _turn_of(path) if fresh or conversation in opened else (False, None, "", None)
        if before and now.timestamp() - before.timestamp() >= RUNNING_SILENCE:
            fresh = False  # quem mexeu no arquivo foi a reabertura, não o agente
        # parado por limite não grava fim de turno: a mesma regra de open_turns
        if working and _usage_limit("claude", path, _moment(since) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)):
            working = False
        if working and (fresh or conversation in opened) or helpers:
            since = since or (opened.get(conversation) or {}).get("desde") or (helpers[0]["desde"] if helpers else None)
            # `proprio`: o chat trabalha; sem isso, só os ajudantes dele trabalham
            found[conversation] = dict(desde=since, passo=step, subagentes=helpers, transcricao=str(path),
                                       proprio=bool(working and (fresh or conversation in opened)),
                                       tarefa=(opened.get(conversation) or {}).get("tarefa"))
    for conversation, turn in opened.items():  # Codex e histórico fora das pastas lidas
        if conversation not in files:
            found[conversation] = dict(desde=turn.get("desde"), passo="", subagentes=[], transcricao=turn.get("transcricao"), proprio=True,
                                       tarefa=turn.get("tarefa"), agente=turn.get("agente"))
    return found


def chats(store, now=None, hours=12, *, machine=None):
    """Última rodada de cada conversa e turno em andamento. Com hours=0, inclui todo o histórico.

    Estado: trabalhando, precisa de você, aguardando outra pessoa ou o limite de uso, ou terminou.
    """
    now = now or datetime.datetime.now().astimezone()
    since = now - datetime.timedelta(hours=hours or 24 * 7)
    root = Path(store.root)
    found = {}
    for path in (root / "rodadas").glob("*/*.jsonl"):
        for item in _records(path, 8192 if hours else None):
            if machine is not None and (item.get("maquina") or path.stem) != machine:
                continue
            moment = _moment(item["ts"])
            key = (item.get("agente"), item.get("conversa"))
            if moment and (key not in found or moment > _moment(found[key]["ts"])):
                found[key] = dict(item, tarefa=path.parent.name)
    working = set()
    for path in (root / "local" / "turnos").glob("*.json"):
        try:
            turn = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        started = _moment(turn.get("desde") if isinstance(turn, dict) else None)
        if not started:
            continue
        # Turno parado pelo limite de uso continua na lista depois do prazo do turno.
        if (now - started > datetime.timedelta(minutes=TURN_MINUTES)
                and not _usage_limit(turn.get("agente"), turn.get("transcricao"), started)):
            continue
        if machine is not None and (turn.get("maquina") or machine) != machine:
            continue
        key = (turn.get("agente"), turn.get("conversa"))
        entry = found.get(key)
        if entry is None:
            found[key] = entry = dict(ts=turn["desde"], agente=key[0], conversa=key[1], resultado="", proxima_etapa="",
                                      tarefa=turn.get("tarefa"), epico=turn.get("epico"))
        elif _moment(entry["ts"]) > started:
            continue
        entry.update(tarefa=turn.get("tarefa"), epico=turn.get("epico"),
                     transcricao=turn.get("transcricao") or entry.get("transcricao"),
                     maquina=turn.get("maquina") or entry.get("maquina"))
        ended = _codex_turn_end(entry.get("transcricao"), started) if key[0] == "codex" else None
        if ended:
            entry["ts"] = ended.isoformat(timespec="seconds")
        else:
            working.add(key)
            entry["turno_desde"] = turn["desde"]
    from chat_title import chat_titles, plain_title
    from . import tree
    from .commands import CLOSED, DEFAULT_RECIPIENT
    index = tree.index_of(store.view())
    roles = {column["id"]: column["papel"] for column in store.columns()}
    recipients = {}
    for data in sorted(index.values(), key=lambda item: (item.get("criada", ""), item.get("numero", 0))):
        if (data.get("tipo") == "pergunta" and data.get("sobre") and not data.get("resposta")
                and roles.get(data["coluna"]) not in CLOSED):
            recipients.setdefault(data["sobre"], []).append(data.get("destinatario") or DEFAULT_RECIPIENT)
    codex_titles = _codex_titles()
    from collections import Counter
    from .agents import all_agents, reference, tickets
    agents = all_agents(store)
    codes = tickets(store, agents, index)
    owners = {(chat.get("provedor"), chat.get("conversa")): agent for agent in agents
              if agent.get("estado") != "mesclado" for chat in agent.get("chats", [])}
    if machine is not None:  # #805: número repetido só em outra máquina não é ambíguo nesta lista
        agents = {owners[key]["_arquivo"]: owners[key] for key in found if key in owners}.values()
    counts = Counter(agent["numero"] for agent in agents)
    result, workers = [], {}
    codex_transcripts = None
    for key, entry in found.items():
        task = index.get(entry.get("tarefa"), {})
        moment = _moment(entry["ts"])
        closed = roles.get(task.get("coluna")) in ("concluido", "arquivado")
        activity, transcript = None, entry.get("transcricao")
        if key[0] == "codex":
            if CODEX_SESSION_ID.fullmatch(key[1] or "") and (not transcript or not Path(transcript).is_file()):
                if codex_transcripts is None:
                    codex_transcripts = _codex_transcripts()
                transcript = codex_transcripts.get(key[1].lower())
            activity = _codex_recent_activity(transcript, moment, now)
        elif key[0] == "claude" and closed and key not in working:
            activity = _claude_recent_reply(transcript, max(since, moment), now)
        if activity and activity > moment:
            moment = activity
            entry.update(ts=activity.isoformat(), resultado="", proxima_etapa="")
        started = _moment(entry.get("turno_desde")) if key in working else None
        limited = _usage_limit(key[0], transcript, started or moment) if key[0] == "codex" or started else None
        if limited:
            working.discard(key)
            moment = max(moment, limited)
            entry["ts"] = moment.isoformat()
        elif started and started > moment:
            # A posição no painel segue a última atividade; no turno em andamento, o início dele.
            moment = started
            entry["ts"] = entry["turno_desde"]
        if hours and key not in working and moment < since:
            continue
        epic = index.get(entry.get("epico"), {})
        if not epic and task.get("nivel") == "epico":
            epic = task
        display = task
        if task == epic and epic:
            children = [item for item in index.values() if item.get("pai") == epic["id"]
                        and roles.get(item.get("coluna")) == "ativo" and item.get("nivel") != "epico"]
            # A única filha ativa só representa a conversa que já trabalhou nela (#799).
            if len(children) == 1:
                child = children[0]["id"]
                if child not in workers:
                    workers[child] = {(item.get("agente"), item.get("conversa"))
                                      for path in _folder(store, child).glob("*.jsonl") for item in _records(path, None)}
                if key in workers[child]:
                    display = children[0]
        pending = [] if closed else recipients.get(task.get("id"), [])
        waiting = LIMIT_WAIT if limited else pending[0] if pending else (None if closed else task.get("aguardando"))
        state = ("trabalhando" if key in working else "aguardando" if limited
                 else "precisa de voce" if DEFAULT_RECIPIENT in pending else "aguardando" if waiting else "terminou")
        titles = chat_titles(entry.get("transcricao")) if key[0] == "claude" else {}
        title = plain_title(titles.get("custom") or titles.get("ai")) or (codex_titles.get(key[1]) if key[0] == "codex" else None)
        owner = owners.get(key, {})
        number = owner.get("numero") or entry.get("agente_id")
        label = owner and codes.get(reference(owner)) or (reference(owner) if owner and counts[number] > 1 else None)
        ambiguous = not owner and counts[number] > 1
        result.append(dict(agente=key[0], conversa=key[1], maquina=entry.get("maquina", ""),
                           agente_id=None if ambiguous else number, agente_chave=owner.get("_arquivo"), agente_rotulo=label,
                           ts=entry["ts"], estado=state, aguardando=waiting if state == "aguardando" else None,
                           tarefa=display.get("id"), numero=display.get("numero"),
                           demanda=tree.inherited(display, index, "demanda"),
                           titulo=display.get("titulo"), titulo_chat=title, epico=epic.get("numero"),
                           resultado=entry.get("resultado", ""), proxima_etapa=entry.get("proxima_etapa", ""),
                           turno_desde=entry.get("turno_desde") if key in working else None,
                           subagentes=subagents(transcript, now) if key[0] == "claude" else []))
    return sorted(result, key=lambda item: _moment(item["ts"]), reverse=True)


def open_turns(store, now, machine=None):
    """Turnos em andamento desta máquina, sem ler as rodadas: serve a quem pergunta a toda hora (`working.py`)."""
    found = []
    for path in (Path(store.root) / "local" / "turnos").glob("*.json"):
        try:
            turn = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        started = _moment(turn.get("desde") if isinstance(turn, dict) else None)
        if (not started or now - started > datetime.timedelta(minutes=TURN_MINUTES)
                or machine is not None and (turn.get("maquina") or machine) != machine
                or _usage_limit(turn.get("agente"), turn.get("transcricao"), started)
                or turn.get("agente") == "codex" and _codex_turn_end(turn.get("transcricao"), started)):
            continue
        found.append(turn)
    return found


def issue_status(store, ref, *, machine, hours=12, now=None, own=None):
    """Diz se outra conversa trabalha na issue, sem deduzir pela pasta, pela branch ou pela coluna do card.

    Situação: `em_andamento` (turno aberto agora nesta máquina), `parada` (conversa recente, sem turno aberto),
    `sem_conversa` ou `nao_verificado`. O turno aberto em outra máquina não é visível daqui."""
    own = own or os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CODEX_THREAD_ID")
    cards = {task["data"]["id"] for task in store.list()
             if identity(ref) in (identity(item) for item in task["data"].get("issue", []))}
    result = dict(issue=ref, situacao="nao_verificado", conversas=[])
    if not cards:
        return dict(result, motivo="A issue não tem tarefa: as conversas não indicam quem trabalha nela.")
    found = [chat for chat in chats(store, now, hours) if chat["tarefa"] in cards and (not own or chat["conversa"] != own)]
    result["conversas"] = [{key: chat[key] for key in ("agente", "conversa", "maquina", "titulo_chat", "estado", "ts")}
                           for chat in found]
    away = sorted({chat["maquina"] for chat in found if chat["maquina"] and chat["maquina"] != machine})
    if any(chat["estado"] == "trabalhando" for chat in found):
        return dict(result, situacao="em_andamento", motivo="Há turno aberto em outra conversa.")
    if away:
        return dict(result, motivo="Conversa recente em outra máquina (%s): daqui não dá para ver se está ativa."
                    % ", ".join(away))
    if found:
        return dict(result, situacao="parada", motivo="Há conversa recente, sem turno aberto agora.")
    return dict(result, situacao="sem_conversa", motivo="Nenhuma outra conversa na tarefa da issue nas últimas %d h." % hours)


def signature(store):
    """Marca de mudança das rodadas e dos turnos abertos, para o quadro atualizar só a atividade."""
    root, parts = Path(store.root), []
    for pattern in ("rodadas/*/*.jsonl", "local/turnos/*.json"):
        for path in root.glob(pattern):
            try:
                stat = path.stat()
            except OSError:
                continue
            parts.append("%s %d %d" % (path.relative_to(root).as_posix(), stat.st_mtime_ns, stat.st_size))
    return "\n".join(sorted(parts))


def by_task(store, now=None, hours=12):
    """Conversas recentes agrupadas pela tarefa exibida: as que estão trabalhando primeiro, depois a mais recente."""
    grouped = {}
    ordered = sorted(chats(store, now, hours), key=lambda chat: (chat["estado"] == "trabalhando", chat.get("turno_desde") or chat["ts"]),
                     reverse=True)
    for chat in ordered:
        if chat.get("tarefa"):
            grouped.setdefault(chat["tarefa"], []).append(chat)
    return grouped


def task_conversations(store, task_id, per_conversation=3, conversations=3):
    """Rodadas da tarefa por conversa, para a ficha: as conversas mais recentes primeiro."""
    groups = {}
    for item in history(store, task_id):
        key = (item.get("agente"), item.get("conversa"))
        groups.setdefault(key, []).append(item)
    ordered = sorted(groups.items(), key=lambda pair: pair[1][-1]["ts"], reverse=True)[:conversations]
    return [dict(agente=agent, conversa=conversation, maquina=items[-1].get("maquina", ""), ultima_rodada=items[-1]["ts"],
                 rodadas=[dict(ts=item["ts"], resultado=item.get("resultado", ""), proxima_etapa=item.get("proxima_etapa", ""),
                               modelo=item.get("modelo"), tokens=item.get("tokens"))
                          for item in reversed(items[-per_conversation:])])
            for (agent, conversation), items in ordered]


AGENT_NAMES = {"claude": "Claude", "codex": "Codex"}


def resume_text(store, data, rounds=5, per_conversation=6, conversations=2):
    """Contexto de retomada em Markdown, pronto para colar em outro agente."""
    context = resume(store, data["id"], rounds, per_conversation, conversations)
    head = "@%s " % data["numero"] if data.get("numero") else ""
    lines = ["# Retomar %s%s" % (head, data.get("titulo", "")), ""]
    issues = data.get("issue") or []
    for label, value in (("Issue", ", ".join(issues) if isinstance(issues, list) else issues),
                         ("Coluna", data.get("coluna")), ("Próximo passo", data.get("proximo_passo")),
                         ("Aguardando", data.get("aguardando"))):
        if value:
            lines.append("- %s: %s" % (label, value))
    lines.append("- Tarefa no YABook Tasks: `%s` (`task retomar %s` traz o mesmo contexto)" % (data["id"], head.strip() or data["id"]))
    documents = data.get("documentos_gerais") or []
    if documents:
        from . import general_docs
        names = {item["id"]: item["nome"] for item in data.get("anexos", [])}
        lines += ["", "## Documentos gerais dos anexos confidenciais"]
        for document in documents:
            lines += ["", "#" * 2 + general_docs.markdown(
                general_docs.excerpt(document, head.strip() or data["id"]), names.get(document["anexo"])).rstrip()]
    if context["rodadas"]:
        lines += ["", "## Rodadas recentes", ""]
        for item in reversed(context["rodadas"]):
            text = item.get("resultado") or "(sem resultado)"
            if item.get("proxima_etapa"):
                text += " Próxima etapa: " + item["proxima_etapa"]
            lines.append("- %s · %s (%s): %s" % (item["ts"][:16].replace("T", " "), AGENT_NAMES.get(item.get("agente"), item.get("agente")),
                                                  item.get("maquina") or "?", text))
    for chat in context["conversas"]:
        if not chat["mensagens"]:
            continue
        lines += ["", "## Fim da conversa %s (%s)" % (AGENT_NAMES.get(chat["agente"], chat["agente"]), chat["ultima_rodada"][:16].replace("T", " ")), ""]
        for message in chat["mensagens"]:
            lines += ["**%s:** %s" % ("Pessoa" if message["papel"] == "user" else "Agente", message["texto"]), ""]
    return "\n".join(lines).rstrip() + "\n"
