"""Rodadas de agente por tarefa: o que cada conversa fez, para outra conversa retomar.

Cada fim de resposta grava uma linha em `rodadas/<tarefa>/<máquina>.jsonl`, sincronizada com as
tarefas. Um arquivo por máquina evita conflito de merge entre casa e trabalho. O caminho da
transcrição só vale na máquina de origem; resultado e próxima etapa viajam no próprio registro.
"""

import datetime
import json
import re
from pathlib import Path

TEXT_LIMIT = 240
TAIL_BYTES = 512 * 1024
TURN_MINUTES = 45  # turno sem fim registrado por mais tempo que isso deixa de contar como em andamento
MESSAGE_LIMIT = 1500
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
            handle.seek(max(0, size - tail))
            data = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    rows = data.splitlines()
    return rows[1:] if size > tail else rows  # A primeira linha pode ter sido cortada.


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


def record(store, machine, task_id, agent, conversation, transcript, message, when):
    result, step = summarize(message)
    if not (result or step):
        return None
    entry = dict(ts=when.isoformat(timespec="seconds"), agente=agent or "desconhecido", conversa=conversation or "",
                 maquina=machine or "", transcricao=transcript or "", resultado=result, proxima_etapa=step)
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
                         if isinstance(part, dict) and part.get("type") in kinds and part.get("text"))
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
        parsed = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def chats(store, now=None, hours=12):
    """Conversas de agente recentes: última rodada de cada uma e se há turno em andamento.

    Estado: trabalhando (turno aberto), precisa de você (pergunta aberta ou espera na tarefa) ou terminou.
    """
    now = now or datetime.datetime.now().astimezone()
    since = now - datetime.timedelta(hours=hours)
    root = Path(store.root)
    found = {}
    for path in (root / "rodadas").glob("*/*.jsonl"):
        for item in _records(path, 8192)[-3:]:
            moment = _moment(item["ts"])
            key = (item.get("agente"), item.get("conversa"))
            if moment and moment >= since and (key not in found or item["ts"] > found[key]["ts"]):
                found[key] = dict(item, tarefa=path.parent.name)
    working = set()
    for path in (root / "local" / "sessoes").glob("*.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        turn = state.get("turno") if isinstance(state, dict) else None
        started = _moment((turn or {}).get("desde"))
        if not started or now - started > datetime.timedelta(minutes=TURN_MINUTES):
            continue
        key = (turn.get("agente"), turn.get("conversa"))
        entry = found.get(key)
        if entry is None:
            found[key] = entry = dict(ts=turn["desde"], agente=key[0], conversa=key[1], resultado="", proxima_etapa="",
                                      tarefa=state.get("ativa"))
        elif entry["ts"] > turn["desde"]:
            continue
        entry["tarefa"] = entry.get("tarefa") or state.get("ativa")
        working.add(key)
    open_questions = {}
    for item in store.list():
        data = item["data"]
        if data.get("tipo") == "pergunta" and not data.get("resposta"):
            open_questions[data.get("sobre")] = open_questions.get(data.get("sobre"), 0) + 1
    result = []
    for key, entry in found.items():
        task = store.get(entry["tarefa"])["data"] if entry.get("tarefa") and store.exists(entry["tarefa"]) else {}
        state = ("trabalhando" if key in working
                 else "precisa de voce" if open_questions.get(entry.get("tarefa")) or task.get("aguardando") else "terminou")
        result.append(dict(agente=entry.get("agente"), conversa=entry.get("conversa"), maquina=entry.get("maquina", ""),
                           ts=entry["ts"], estado=state, tarefa=entry.get("tarefa"), numero=task.get("numero"),
                           titulo=task.get("titulo"), resultado=entry.get("resultado", ""),
                           proxima_etapa=entry.get("proxima_etapa", "")))
    return sorted(result, key=lambda item: item["ts"], reverse=True)
