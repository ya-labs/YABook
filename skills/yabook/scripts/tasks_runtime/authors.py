"""Qual chat fez um trabalho: o que rodou o comando, pelo histórico do Claude nesta máquina.

Serve ao commit (o assunto dele aparece no comando que o gravou) e ao duelo (o nome aparece no comando que o começou). Só lê, em
segundo plano: a primeira busca pode passar por muitos arquivos, e a resposta de um trabalho pronto não muda.
"""
import json
import threading
import time

from . import conversations

RETRY = 600
_known = {}  # {(palavras, desde): (horário da busca, conversa ou None)}
_lock = threading.Lock()


def search(words, since, skip=()):
    """Primeira conversa, desde `since`, com um comando que tem todas as palavras. `skip`: forks, que repetem o original."""
    needles, found = [json.dumps(word, ensure_ascii=False)[1:-1].encode() for word in words], []
    for conversation, path in conversations._files().items():
        try:
            if conversation in skip or path.stat().st_mtime < since:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        position = data.find(needles[0])
        while position >= 0:
            end = data.find(b"\n", position)
            end = len(data) if end < 0 else end
            row = data[data.rfind(b"\n", 0, position) + 1:end]
            if b'"tool_use"' in row and all(needle in row for needle in needles):
                try:
                    found.append((json.loads(row)["timestamp"], conversation))
                    break
                except (ValueError, KeyError, TypeError):
                    pass
            position = data.find(needles[0], end)
    return min(found)[1] if found else None


def find(words, since, skip=()):
    """Como `search`, sem esperar: None até a busca terminar."""
    key = tuple(words), int(since)
    with _lock:
        known = _known.get(key)
        if known and (known[1] or time.monotonic() - known[0] < RETRY):
            return known[1]
        _known[key] = time.monotonic(), None

    def run():
        found = search(words, since, skip)
        with _lock:
            _known[key] = time.monotonic(), found
    threading.Thread(target=run, daemon=True).start()
    return None
