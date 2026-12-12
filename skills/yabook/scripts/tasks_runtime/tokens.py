"""Tokens reais de cada turno, lidos dos transcripts do Claude e do Codex.

Só contagens: nada do texto da conversa sai do transcript. A leitura é incremental:
o início do turno guarda o tamanho do arquivo e o fim lê só o trecho novo.
Formatos desconhecidos viram zero, sem erro.
"""
import json
import os
from pathlib import Path

FIELDS = ("entrada", "cache_leitura", "cache_escrita", "saida")


def offset(transcript):
    try:
        return os.path.getsize(transcript) if transcript else 0
    except OSError:
        return 0


def _claude(message):
    usage = message.get("usage") or {}
    parts = [item for item in usage.get("iterations") or [] if isinstance(item, dict)] or [usage]
    total = lambda key: sum(part.get(key) or 0 for part in parts)
    return dict(entrada=total("input_tokens"), cache_leitura=total("cache_read_input_tokens"),
                cache_escrita=total("cache_creation_input_tokens"), saida=total("output_tokens"))


def _codex(info):
    last = (info or {}).get("last_token_usage") or {}
    cached = last.get("cached_input_tokens") or 0
    return dict(entrada=max((last.get("input_tokens") or 0) - cached, 0), cache_leitura=cached,
                cache_escrita=last.get("cache_write_input_tokens") or 0, saida=last.get("output_tokens") or 0)


def turn(transcript, start=0):
    """Soma o uso de tokens do transcript a partir do byte `start`; mensagens repetidas contam uma vez."""
    total = dict.fromkeys(FIELDS, 0)
    total["requisicoes"] = 0
    try:
        stream = Path(transcript).open("rb")
    except (OSError, TypeError):
        return total
    seen = set()
    with stream:
        stream.seek(start if 0 <= start <= offset(transcript) else 0)
        for raw in stream:
            if b"usage" not in raw and b"token_count" not in raw:
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
            message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
            if payload.get("type") == "token_count":
                # O Codex repete o evento sem nova requisição; o total acumulado identifica a requisição.
                key = ("codex", ((payload.get("info") or {}).get("total_token_usage") or {}).get("total_tokens"))
                if key in seen:
                    continue
                seen.add(key)
                counts = _codex(payload.get("info"))
            elif entry.get("type") == "assistant" and isinstance(message.get("usage"), dict):
                # O Claude grava um registro por bloco da resposta, todos com o mesmo uso.
                key = message.get("id") or entry.get("requestId")
                if key in seen:
                    continue
                seen.add(key)
                counts = _claude(message)
            else:
                continue
            if not any(counts.values()):
                continue
            total["requisicoes"] += 1
            for field in FIELDS:
                total[field] += counts[field]
    return total
