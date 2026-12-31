"""Chat que parou no meio do trabalho (@1235): quando e por quê, pelo fim da gravação dele.

Só marca o que a gravação prova. Pedido de ferramenta sem resultado e sem o registro de que ela começou pode ser uma
permissão esperando a pessoa, e o aviso que o agente não respondeu pode nem ter aberto um turno: na dúvida, nada sai.
"""
import datetime
import json
import os
from pathlib import Path

from . import conversations, decisions, rounds
from .company import Fixed

_endings = {}  # {caminho: (marca do arquivo, fim)}


def codex_files():
    """Gravações do Codex em uso, por conversa. A pasta das arquivadas fica de fora."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return {found.group().lower(): path for path in (home / "sessions").rglob("rollout-*.jsonl")
            if (found := rounds.CODEX_SESSION_ID.search(path.stem))}


def _clock(epoch):
    try:
        return datetime.datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _end(moment, kind=None, **extra):
    """`tipo` nulo: terminou, espera a pessoa ou não dá para saber."""
    return dict(em=moment, tipo=kind, **extra)


def _items(rows, *marks):
    for row in reversed(rows):
        if any(mark in row for mark in marks):
            try:
                item = json.loads(row)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield item


def claude(rows):
    """Como a conversa do Claude parou, do fim para o começo do último turno; None sem nenhuma fala no trecho."""
    last, tool, seen, answered, started = None, False, False, set(), set()
    for item in _items(rows, '"type":"user"', '"type":"assistant"', '"type":"call-started"'):
        if item.get("type") == "call-started":  # gravado quando a ferramenta começa, já com a permissão dada
            started.add(item.get("toolUseId"))
            continue
        message = item.get("message")
        if item.get("type") not in ("user", "assistant") or item.get("isSidechain") or not isinstance(message, dict):
            continue
        if rounds.automatic(item) or item.get("isMeta") or item.get("isCompactSummary"):
            continue  # reabrir o chat, compactar e o contexto do host não são trabalho do agente
        if str(item.get("entrypoint") or "").startswith("sdk") and not item.get("isApiErrorMessage"):
            return _end(last or item.get("timestamp"))  # execução sem pessoa: quem a abriu pode tê-la encerrado
        content, moment = message.get("content"), item.get("timestamp")
        blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
        if item["type"] == "user":
            if decisions._interrupted(message):
                if last is None:
                    return _end(moment, "pessoa")
                break
            results = {block.get("tool_use_id") for block in blocks if block.get("type") == "tool_result"}
            origin = item.get("origin")
            if not results and last is None and isinstance(origin, dict) and origin.get("kind") != "human":
                continue  # aviso ou recado que o agente ainda não respondeu
            answered |= results
            last = last or moment
            if not results:
                seen = True
                break  # começo do turno
            continue
        if item.get("isApiErrorMessage"):
            if last is not None:
                break
            quota = item.get("quotaLimits") if isinstance(item.get("quotaLimits"), dict) else {}
            return _end(moment, "limite", volta=_clock(quota.get("resetsAt"))) if item.get("error") == "rate_limit" else _end(moment, "erro")
        seen, reason = True, message.get("stop_reason")
        if reason not in (None, "tool_use"):
            if last is None:
                return _end(moment)
            break
        last = last or moment
        for block in blocks:
            if block.get("type") == "tool_use" and block.get("id") not in answered:
                if block.get("name") in conversations.ASKING or block.get("id") not in started:
                    return _end(last)
                tool = True
    if not last:
        return None
    return _end(last, "aberto", ferramenta=tool) if seen else _end(last)  # só resultados no trecho: falta ver o que foi pedido


def codex(rows):
    """O mesmo para o Codex, que grava o começo, o fim e a parada de cada turno."""
    last, tool_results, ended = None, set(), None
    for item in _items(rows, '"event_msg"', '"response_item"'):
        payload, moment = item.get("payload"), item.get("timestamp")
        if not isinstance(payload, dict):
            continue
        kind = str(payload.get("type") or "")
        if ended:  # parou com o limite: a hora da volta está na última leitura de uso do turno
            if kind == "token_count" and isinstance(payload.get("rate_limits"), dict):
                limits = payload["rate_limits"]
                if not (limits.get("primary") or limits.get("secondary") or limits.get("rate_limit_reached_type")):
                    continue  # leitura de outro plano, sem nenhuma janela
                if ended["tipo"] or rounds._limit_reached(limits):
                    full = [window.get("resets_at") for window in (limits.get("primary"), limits.get("secondary"))
                            if isinstance(window, dict) and (window.get("used_percent") or 0) >= 100 and window.get("resets_at")]
                    return _end(ended["em"], "limite", volta=_clock(max(full)) if full else None)
                return ended
            if kind == "task_started":
                return ended
            continue
        if kind in ("task_complete", "turn_aborted"):
            if kind == "turn_aborted":
                return _end(moment, "pessoa" if payload.get("reason") == "interrupted" else "desconhecido")
            error = payload.get("error")
            if isinstance(error, dict) and error.get("codex_error_info") != rounds.CODEX_LIMIT:
                return _end(moment, "erro")
            if not error and payload.get("last_agent_message") is not None:
                return _end(moment)
            ended = _end(moment, "limite" if error else None)
        elif kind == "task_started":
            return _end(last or moment, "aberto", ferramenta=False)
        elif kind.endswith("_output"):
            tool_results.add(payload.get("call_id"))
            last = last or moment
        elif kind.endswith("_call") and payload.get("call_id") and payload["call_id"] not in tool_results:
            return _end(last or moment)  # sem resultado: trabalhando ou esperando permissão, a gravação não diz
        elif kind != "token_count":
            last = last or moment
    return ended


def note(path, mark, rows, read=claude):
    """Guarda o fim lido junto com a última resposta: a gravação não é aberta outra vez."""
    if not rows:  # a leitura falhou: vale o fim anterior
        return
    try:
        end = read(rows)
    except (TypeError, ValueError, AttributeError):  # campo de tipo inesperado: não dá para saber como parou
        end = None
    _endings[str(path)] = mark, end


def ending(path):
    known = _endings.get(str(path))
    return known and known[1]


def codex_ending(path):
    """Relido só quando o arquivo muda."""
    try:
        info = path.stat()
    except OSError:
        return None
    mark = info.st_mtime_ns, info.st_size
    if _endings.get(str(path), (None,))[0] != mark:
        note(path, mark, rounds._lines(path), codex)
    return ending(path)


def public(end, now):
    """`{em, motivo, volta}` para a tela, ou None. O turno aberto só conta como fechado depois do prazo sem gravar."""
    moment = rounds._moment(end["em"]) if end and end["tipo"] else None
    if not moment:
        return None
    reason = end["tipo"]
    if reason == "aberto":
        # a ferramenta em andamento não grava nada até acabar: vale o prazo do turno, maior
        limit = rounds.TURN_MINUTES if end["ferramenta"] else conversations.WORKING_MINUTES
        if now - moment <= datetime.timedelta(minutes=limit):
            return None
        reason = "fechou"
    return dict(em=moment.astimezone().isoformat(timespec="seconds"), motivo=None if reason == "desconhecido" else Fixed(reason),
                volta=end.get("volta"))
