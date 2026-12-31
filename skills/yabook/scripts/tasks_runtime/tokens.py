"""Tokens reais de cada turno, lidos dos transcripts do Claude e do Codex.

Só contagens e o modelo: nada do texto da conversa sai do transcript. A leitura é incremental:
o início do turno guarda o tamanho do arquivo e o fim lê só o trecho novo.
Formatos desconhecidos viram zero, sem erro.
"""
import json
import os
from pathlib import Path

FIELDS = ("entrada", "cache_leitura", "cache_escrita", "saida")
MARKS = (b"usage", b"token_count", b"turn_context")
TAIL = 512 * 1024


def offset(transcript):
    try:
        return os.path.getsize(transcript) if transcript else 0
    except OSError:
        return 0


def entries(transcript, start=0, marks=MARKS, partial=True, end=None):
    """(posição depois da linha, registro) do transcript a partir do byte `start`; None nas linhas sem uso.

    Com `partial=False`, a última linha ainda sem quebra fica para a próxima leitura; com `end`, a que passa dele."""
    with open(transcript, "rb") as stream:
        position = start if 0 <= start <= stream.seek(0, 2) else 0
        stream.seek(position)
        for raw in stream:
            if not partial and not raw.endswith(b"\n"):
                return
            if end is not None and position + len(raw) > end:
                return
            entry = None
            if any(mark in raw for mark in marks):
                try:
                    entry = json.loads(raw)
                except ValueError:
                    pass
            if entry is None and not raw.endswith(b"\n"):
                return  # linha cortada: quem lê a partir da posição anterior a encontra inteira
            position += len(raw)
            yield position, entry if isinstance(entry, dict) else None


def parts(usage):
    """Passos da resposta do Claude; sem eles, o uso total."""
    return [item for item in usage.get("iterations") or [] if isinstance(item, dict)] or [usage]


def _model(value):
    """Modelo informado pelo host; `<synthetic>` é mensagem do próprio Claude Code, sem modelo."""
    return value if isinstance(value, str) and value and not value.startswith("<") else None


def _claude(message):
    usage = message.get("usage") or {}
    total = lambda key: sum(part.get(key) or 0 for part in parts(usage))
    return dict(entrada=total("input_tokens"), cache_leitura=total("cache_read_input_tokens"),
                cache_escrita=total("cache_creation_input_tokens"), saida=total("output_tokens"))


def _codex(info):
    last = (info or {}).get("last_token_usage") or {}
    cached = last.get("cached_input_tokens") or 0
    return dict(entrada=max((last.get("input_tokens") or 0) - cached, 0), cache_leitura=cached,
                cache_escrita=last.get("cache_write_input_tokens") or 0, saida=last.get("output_tokens") or 0)


def turn(transcript, start=0):
    """As contagens de `read`, do byte `start` ao fim."""
    return read(transcript, start)[0]


def read(transcript, start=0, end=None, skip=(), own=False):
    """(contagens, leitura) do uso gravado do byte `start` até `end`, sem a linha que ainda está sendo escrita.

    `leitura`: `ate`, onde parou; `ids`, a primeira e a última resposta; `comeco`, `fim` e `entrada`, do que foi contado.
    `skip`: respostas já contadas em outro trecho. `own`: sem as linhas de ajudante, contadas nas participações.

    Mensagens repetidas contam uma vez. `modelo` é o que gerou mais saída. Com mais de um modelo, ou com parte das
    requisições sem essa informação, `modelos` traz a contagem de cada um conhecido. Sem informação nenhuma, os dois ficam ausentes."""
    total = dict.fromkeys(FIELDS, 0)
    total["requisicoes"] = 0
    seen, models, current, trail = dict.fromkeys(skip), {}, None, dict(ate=start)
    try:
        for position, entry in entries(transcript, start, end=end):
            trail["ate"] = position
            if entry is None or own and entry.get("isSidechain"):
                continue
            payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
            message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
            if entry.get("type") in ("turn_context", "token_usage_record"):
                # O Codex informa o modelo no início do turno e, nas versões novas, antes de cada contagem.
                current = _model(payload.get("model")) or current
                continue
            if payload.get("type") == "token_count":
                # O Codex repete o evento sem nova requisição; o total acumulado identifica a requisição.
                key = "codex:%s" % ((payload.get("info") or {}).get("total_token_usage") or {}).get("total_tokens")
                if key in seen:
                    continue
                seen[key] = None
                counts, model = _codex(payload.get("info")), current
            elif entry.get("type") == "assistant" and isinstance(message.get("usage"), dict):
                # O Claude grava um registro por bloco da resposta, todos com o mesmo uso.
                key = message.get("id") or entry.get("requestId")
                if key in seen:
                    continue
                seen[key] = None
                counts, model = _claude(message), _model(message.get("model"))
            else:
                continue
            if not any(counts.values()):
                continue
            counts["requisicoes"] = 1
            trail.update(comeco=trail.get("comeco") or entry.get("timestamp"), fim=entry.get("timestamp"),
                         entrada=entry.get("entrypoint"))
            for bucket in (total, models.setdefault(model, dict.fromkeys(total, 0))):
                for field, value in counts.items():
                    bucket[field] += value
    except (OSError, TypeError):
        pass
    known = {model: counts for model, counts in models.items() if model}
    if known:
        total["modelo"] = max(known, key=lambda model: known[model]["saida"])
        if len(models) > 1:
            total["modelos"] = known
    ids = list(seen)[len(dict.fromkeys(skip)):]
    return total, dict(trail, ids=[ids[0], ids[-1]] if ids else [])


def last_model(transcript):
    """Modelo da última resposta, quando o fim do turno não tem contagem própria; None sem essa informação."""
    found = None
    try:
        for _, entry in entries(transcript, max(0, offset(transcript) - TAIL)):
            source = (entry or {}).get("message" if (entry or {}).get("type") == "assistant" else "payload")
            if isinstance(source, dict) and entry.get("type") in ("assistant", "turn_context", "token_usage_record"):
                found = _model(source.get("model")) or found
    except (OSError, TypeError):
        pass
    return found


def current(transcript, subagent=False):
    """(tamanho, compactações): o contexto agora, em tokens, e as compactações achadas no trecho lido.

    O tamanho é a entrada, o cache lido e o cache gravado da última resposta do Claude, sem somar a conversa: 0 quando ela
    foi compactada e ainda não respondeu, None sem resposta reconhecida. Cada compactação já seguida de resposta vira
    (id, hora, antes, depois). Lê só os últimos 4 MB: a primeira resposta depois da compactação costuma ficar a mais de
    512 KB da marca dela. Na gravação do chat, linha de ajudante não conta; na do ajudante (`subagent`), todas são dele."""
    found, falls, open_fall = None, [], None
    try:
        for _, entry in entries(transcript, max(0, offset(transcript) - 8 * TAIL), (b'"usage"', b'"compact_boundary"')):
            if entry is None or not subagent and entry.get("isSidechain"):
                continue
            if entry.get("subtype") == "compact_boundary":
                data = entry.get("compactMetadata")
                before = data.get("preTokens") if isinstance(data, dict) else None
                open_fall = (entry.get("uuid"), entry.get("timestamp"), before if type(before) is int else found)
                found = 0
            elif entry.get("type") == "assistant" and isinstance(entry.get("message"), dict):
                if answer := _context(entry["message"].get("usage")):
                    found = answer
                    if open_fall:
                        falls.append((*open_fall, answer))
                        open_fall = None
    except (OSError, TypeError):
        return None, []
    return found, falls


def _context(usage):
    """Contexto de uma resposta; 0 sem uso legível. Com vários passos, vale o último: o total soma a entrada de todos."""
    if not isinstance(usage, dict):
        return 0
    steps = usage.get("iterations") if isinstance(usage.get("iterations"), list) else []
    steps = [step for step in steps if isinstance(step, dict) and step.get("type") == "message"]
    values = [(steps or [usage])[-1].get(key) or 0
              for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
    return sum(values) if all(type(value) is int for value in values) else 0
