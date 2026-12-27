"""Entregar a regra inteira do registro achado (#750); opção `memory_whole` da configuração, desligada por padrão.

A busca é a de `memory_focus`. Muda a entrega: até quatro registros, nada quando a pista é fraca, e um tamanho fixo por
mensagem dividido entre eles. Registro curto vai inteiro e cede a sobra; o longo vai do começo até um fim de frase, e o
corte sempre aparece no texto: um "nunca" ou uma exceção não pode sumir sem aviso."""
import json
import re

from .focus import focus
from .retrieval import CLUE_MIN
from .views import clip, clue_text

RECORDS = 4
TOTAL = 1900  # caracteres das pistas por mensagem, com id e título
FIELDS = ("content", "conditions", "application")
FULL = 8000  # por campo, antes de dividir o espaço
TITLE = 200
ROOM = 200  # texto mínimo por registro; sem isso, o mais fraco sai
KEY = len('"": "", ')  # o que cerca cada campo no JSON
# Fim de frase, de linha ou de passo numerado ("1) ..."). Ponto de nome de arquivo não tem espaço depois.
END = re.compile(r"(?<=[.!?])\s(?=[^a-zà-ú])|\n|\s(?=\d{1,2}\)\s)")


def size(text):
    """Tamanho no JSON entregue, onde aspas, barras e quebras de linha ocupam mais."""
    return len(json.dumps(text, ensure_ascii=False)) - 2


def cut(text, room, mark):
    """O texto do começo até o último fim de frase que cabe, com a marca de corte; frase única grande perde o fim."""
    if size(text) <= room:
        return text
    room -= size(mark) + 1
    if room < 0:
        return ""

    def last(ends):  # busca binária: o tamanho só cresce com a posição
        low, high = 0, len(ends)
        while low < high:
            middle = (low + high) // 2
            if size(text[:ends[middle]]) <= room: low = middle + 1
            else: high = middle
        return text[:ends[low - 1]].rstrip() if low else ""
    kept = last([found.start() for found in END.finditer(text)]) or last([n for n, c in enumerate(text) if c.isspace()])
    return (kept + " " + mark).strip()


def need(item):
    return sum(size(item[field]) + len(field) + KEY for field in FIELDS if item.get(field))


def fit(item, room):
    """Os campos dentro do espaço. `conditions` tem lugar reservado antes de os outros crescerem."""
    texts = {field: item[field] for field in FIELDS if item.get(field)}
    if need(item) <= room:
        return texts
    marks = dict.fromkeys(FIELDS, "… [cortado]")
    marks["conditions"] = f"… [cortado; abra com show {item['id']}]"
    room -= sum(len(field) + KEY for field in texts)
    least = {field: min(size(text), size(marks[field]) + 1) for field, text in texts.items()}
    result = {}
    for field in ("conditions", "content", "application"):
        if field not in texts: continue
        least.pop(field)
        free = room - sum(least.values())  # a marca dos campos seguintes já tem lugar
        if field == "conditions" and "content" in texts:
            free = min(free, max(free // 2, free - size(texts["content"]), size(marks[field]) + 1))
        result[field] = cut(texts[field], free, marks[field])
        room -= size(result[field])
    return {field: result[field] for field in FIELDS if result.get(field)}


def share(needs, space):
    """Divide o espaço por igual; quem precisa de menos cede a sobra aos outros."""
    parts, left = [0] * len(needs), space
    for count, n in enumerate(sorted(range(len(needs)), key=needs.__getitem__)):
        parts[n] = min(needs[n], left // (len(needs) - count))
        left -= parts[n]
    return parts


def trim(result, total=TOTAL):
    """O resultado com o texto dos registros dividido no espaço fixo."""
    short = lambda item: dict(item, title=clip(item["title"], TITLE))
    items = [short(item) for item in result["knowledge"]]
    result = dict(result, topics=[short(item) for item in result["topics"]])
    while items:
        bare = [{k: v for k, v in item.items() if k not in FIELDS} for item in items]
        space = total - len(clue_text(dict(result, knowledge=bare)))
        if space >= ROOM * len(items) or space >= sum(map(need, items)): break
        items.pop()
    if not items:
        return dict(result, knowledge=[])
    needs = [need(item) for item in items]
    given = share(needs, space)
    fields = [fit(item, room) for item, room in zip(items, given)]
    left = space - sum(map(need, fields))
    for n, item in enumerate(items):  # o que sobrou dos cortes em fim de frase vai primeiro ao mais forte
        used = need(fields[n])
        if used < needs[n] and used + left > given[n]:
            fields[n] = fit(item, used + left)
            left -= need(fields[n]) - used
    return dict(result, knowledge=[dict(b, **f) for b, f in zip(bare, fields)])


def whole(vault, prompt, includes=(), **options):
    """`focus` com a entrega desta opção; `memory_limit` e `memory_floor` não valem aqui."""
    options.update(limit=RECORDS, floor=CLUE_MIN, excerpt=FULL, budget=100000)
    result = focus(vault, prompt, includes, **options)
    result.pop("others", None)
    if result["strength"] < CLUE_MIN:
        result.update(knowledge=[], topics=[])
    return trim(result)
