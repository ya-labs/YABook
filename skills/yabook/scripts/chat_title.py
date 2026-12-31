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
# Um emoji: tecla (1️⃣), bandeira, ou desenho com cor de pele e junções. As partes não se sobrepõem, para um nome cheio de
# emojis não travar a busca. Até o U+3030 só o que o Unicode marca como emoji, porque seta, bolinha e número em círculo
# ficam nos mesmos blocos; ©, ™ e letra em círculo ficam de fora de propósito. Acima, os blocos de emoji inteiros.
_DRAWING = (r"[\u2139\u2194-\u2199\u21A9\u21AA\u231A\u231B\u2328\u23CF\u23E9-\u23F3\u23F8-\u23FA\u25AA\u25AB\u25B6\u25C0\u25FB-\u25FE"
            r"\u2600-\u2604\u260E\u2611\u2614\u2615\u2618\u261D\u2620\u2622\u2623\u2626\u262A\u262E\u262F\u2638-\u263A\u2640\u2642"
            r"\u2648-\u2653\u265F\u2660\u2663\u2665\u2666\u2668\u267B\u267E\u267F\u2692-\u2697\u2699\u269B\u269C\u26A0\u26A1\u26A7"
            r"\u26AA\u26AB\u26B0\u26B1\u26BD\u26BE\u26C4\u26C5\u26C8\u26CE\u26CF\u26D1\u26D3\u26D4\u26E9\u26EA\u26F0-\u26F5"
            r"\u26F7-\u26FA\u26FD\u2702\u2705\u2708-\u270D\u270F\u2712\u2714\u2716\u271D\u2721\u2728\u2733\u2734\u2744\u2747\u274C"
            r"\u274E\u2753-\u2755\u2757\u2763\u2764\u2795-\u2797\u27A1\u27B0\u27BF\u2934\u2935\u2B05-\u2B07\u2B1B\u2B1C\u2B50\u2B55"
            r"\u3030\U0001F300-\U0001F3FA\U0001F400-\U0001F64F\U0001F680-\U0001F6FF\U0001F7E0-\U0001F7F0\U0001F900-\U0001F9FF"
            r"\U0001FA70-\U0001FAFF]\uFE0F?[\U0001F3FB-\U0001F3FF]?")
EMOJI = r"(?:[0-9#*]\uFE0F?\u20E3|[\U0001F1E6-\U0001F1FF]{2}|%s(?:\u200D%s)*)" % (_DRAWING, _DRAWING)
# O emoji da frente (#1294) só sai na forma que o YABook gera, `📊 %96 · +Frente`: em "💰 $500 de comissão" ele é do nome.
FRONT_MARK = re.compile(r"^\s*(?:%s\s*)+(?=[%%>]\d+ · )" % EMOJI)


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
