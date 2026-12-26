"""Nome do chat lido do histórico do agente; usado pelo diff, pelas rodadas e pelas conversas."""
import json
import re
import os
from pathlib import Path

TITLE_TAIL = 256 * 1024  # o título automático se repete no histórico; o fim do arquivo basta


# As bolinhas e a bússola identificam o chat no Claude Code e no VS Code; no Tasks, quem identifica é a plaquinha da frente.
MARKS = re.compile(r"^[\U0001F534\U0001F535\U0001F7E0-\U0001F7EB\u26AA\u26AB\u2B1B\u2B1C\uFE0F\U0001F9ED\s]+")


def plain_title(title):
    """Nome do chat sem o emoji do começo; um nome só de emoji fica como está."""
    return title and (MARKS.sub("", title) or title)


def chat_titles(transcript_path, previous=None):
    """Nome do chat no histórico do agente (Claude Code: `custom-title` renomeado, `ai-title` automático).

    Lê só o fim do arquivo e mantém o último título conhecido, porque o renomeado pode ter sido gravado
    muito antes. Agente sem esse histórico fica sem título e a sessão usa a primeira mensagem."""
    titles = dict(previous or {})
    try:
        path = Path(transcript_path or "")
        if not transcript_path or not path.is_file():
            return titles
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - TITLE_TAIL))
            tail = stream.read().decode("utf-8", "ignore").splitlines()
        for line in tail:
            if '"custom-title"' not in line and '"ai-title"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # primeira linha do recorte pode vir cortada
            if entry.get("type") == "custom-title" and entry.get("customTitle"):
                titles["custom"] = str(entry["customTitle"]).strip()
            elif entry.get("type") == "ai-title" and entry.get("aiTitle"):
                titles["ai"] = str(entry["aiTitle"]).strip()
    except OSError:
        pass
    return titles
