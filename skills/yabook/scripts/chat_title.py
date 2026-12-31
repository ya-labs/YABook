"""Nome do chat lido do histórico do agente; usado pelo diff, pelas rodadas e pelas conversas."""
import json
import re
import os
from pathlib import Path

TITLE_TAIL = 256 * 1024  # o título automático se repete no histórico; o fim do arquivo basta
_known = {}  # {arquivo: (marca, títulos)}: as telas pedem o nome de todos os chats a cada leitura


# Corações, bolinhas e a bússola identificam o chat no Claude Code e no VS Code. No Tasks, quem identifica a frente é o
# número, nunca a marca: duas frentes podem usar o mesmo coração.
MARKS = re.compile(r"^[\U0001F534\U0001F535\U0001F7E0-\U0001F7EB\u26AA\u26AB\u2B1B\u2B1C"
                   r"\U0001F499\U0001F49A\U0001F49C\U0001F90D\U0001F90E\U0001FA75-\U0001FA77\u2764\uFE0F\U0001F9ED\s]+")
# Um emoji pelo bloco do Unicode, sem lista fixa: tecla (1️⃣), bandeira, ou desenho com cor de pele e junções. As partes
# não se sobrepõem, para um nome cheio de emojis não travar a busca.
_DRAWING = (r"[\u00A9\u00AE\u203C\u2049\u2122\u2139\u2190-\u21FF\u231A-\u23FF\u24C2\u25AA-\u27BF\u2934\u2935\u2B00-\u2BFF"
            r"\u3030\u303D\u3297\u3299\U0001F000-\U0001F1E5\U0001F200-\U0001F3FA\U0001F400-\U0001FAFF]"
            r"\uFE0F?[\U0001F3FB-\U0001F3FF]?")
EMOJI = r"(?:[0-9#*]\uFE0F?\u20E3|[\U0001F1E6-\U0001F1FF]{2}|%s(?:\u200D%s)*)" % (_DRAWING, _DRAWING)
# O emoji da frente (#1294) sai quando vem antes do número do agente; sem o número, pode ser do nome que a pessoa deu.
FRONT_MARK = re.compile(r"^\s*(?:%s\s*)+(?=[$%%>]\d)" % EMOJI)


def is_emoji(text):
    """Um emoji só, sem mais nada."""
    return bool(re.fullmatch(EMOJI, str(text or "")))


def plain_title(title):
    """Nome do chat sem o emoji do começo; um nome só de emoji fica como está."""
    return title and (FRONT_MARK.sub("", MARKS.sub("", title)) or title)


def chat_titles(transcript_path, previous=None):
    """Nome do chat no histórico do agente (Claude Code: `custom-title` renomeado, `ai-title` automático).

    Lê só o fim do arquivo e mantém o último título conhecido, porque o renomeado pode ter sido gravado
    muito antes. Agente sem esse histórico fica sem título e a sessão usa a primeira mensagem."""
    titles = dict(previous or {})
    try:
        path = Path(transcript_path or "")
        if not transcript_path or not path.is_file():
            return titles
        stat = path.stat()
        mark, known = (stat.st_mtime_ns, stat.st_size, stat.st_ino), _known.get(str(path))
        if known and known[0] == mark:
            return dict(titles, **known[1])
        found = {}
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
                found["custom"] = str(entry["customTitle"]).strip()
            elif entry.get("type") == "ai-title" and entry.get("aiTitle"):
                found["ai"] = str(entry["aiTitle"]).strip()
        _known[str(path)] = mark, found
        titles.update(found)
    except OSError:
        pass
    return titles
