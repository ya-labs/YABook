"""Tela Documentos: lista, página e busca do Docs desta máquina, só para leitura (#974).

A tela recebe a lista sem o texto, e o texto só da página aberta. Vale somente o `.md` que `_files` encontra dentro da
pasta do Docs: o caminho pedido é procurado nessa lista e nunca vira caminho do disco por conta própria.
"""
import os
import re
import threading
import unicodedata
from pathlib import Path

from yabook_docs import FENCE, blank
from . import card_docs
try:
    from . import fronts
except ImportError:  # plugins separados: sem a parte de Agentes, as áreas saem sem cor
    fronts = None

MAX_BYTES = 2_000_000
MAX_QUERY = 200
MAX_WORDS = 12
SHOWN = 12  # resultados em cada parte da busca
EXCERPT = 130
MAX_ITEM = 280
RECORDS = "registros"  # registro com data guarda o que valia no dia; o ponto em aberto de lá já não conta
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$", re.M)
OPEN = re.compile(r"(?:\d+(?:\.\d+)*[.)]?\s+)?(?:em aberto|falta decidir)\b")
PLANNING = re.compile(r"(?:^|[^a-z])(?:planos?|rascunhos?)(?:$|[^a-z])")
ITEM = re.compile(r"[-*+][ \t]+|\d+[.)][ \t]+")
SETTLED = re.compile(r"\[[xX]\]|~~|\W*decidid[oa]\b", re.I)
COMMENT = re.compile(r"<!--.*?-->", re.S)
ACCENT = re.compile("[\u0300-\u036f]+")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
SMALL = set("a o e as os de do da dos das em no na nos nas um uma ao para por com que".split())

_cache, _lock = {}, threading.Lock()  # {pasta: dict(paginas={caminho: (chave, dados)}, head=..., datas=...)}


def _simple(text):
    return ACCENT.sub("", unicodedata.normalize("NFD", text)).lower()


def _plain(text):
    text = re.sub(r"[*`]|(?<!\w)__|__(?!\w)", "", LINK.sub(r"\1", text))
    return " ".join(text.split())


def _files(root):
    """{caminho: (alteração, tamanho)} dos `.md`, sem pasta começada com ponto nem atalho que leve para fora."""
    found, pending = {}, [(str(root), "")]
    while pending:
        folder, prefix = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            name = prefix + entry.name
            try:
                if entry.is_dir():
                    # Pasta ligada (link ou junção do Windows) não é seguida, nem para dentro: poderia repetir ou dar volta.
                    if os.path.normcase(os.path.realpath(entry.path)) == os.path.normcase(entry.path):
                        pending.append((entry.path, name + "/"))
                elif entry.name.lower().endswith(".md") and _inside(root, entry):
                    stat = entry.stat()
                    if stat.st_size <= MAX_BYTES:
                        found[name] = (stat.st_mtime_ns, stat.st_size)
            except OSError:  # apagado durante a leitura ou atalho quebrado
                continue
    return found


def _inside(root, entry):
    if not entry.is_symlink():
        return entry.is_file()
    target = Path(os.path.realpath(entry.path))
    if not target.is_relative_to(root) or not target.is_file():
        return False
    parts = target.relative_to(root).parts
    return target.suffix.lower() == ".md" and not any(part.startswith(".") for part in parts)


def _title(name, text):
    found = next((match for match in HEADING.finditer(FENCE.sub(blank, text)) if len(match.group(1)) == 1), None)
    return _plain(found.group(2)) if found else Path(name).stem.replace("-", " ").capitalize()


def open_items(name, title, text):
    """Itens das seções "Em aberto" e "Falta decidir" de um plano ou rascunho: [dict(secao, texto)]."""
    if RECORDS in name.split("/")[:-1] or not PLANNING.search(_simple("%s %s" % (name, title))):
        return []
    items, section, level = [], None, 0
    for line in COMMENT.sub(blank, FENCE.sub(blank, text)).split("\n"):
        heading = HEADING.match(line)
        if heading:
            depth, label = len(heading.group(1)), _plain(heading.group(2))
            if OPEN.match(_simple(label)):
                section, level = label, depth
            elif section and depth <= level:
                section = None
            continue
        if not section:
            continue
        if found := ITEM.match(line):
            items.append(dict(secao=section, linhas=[line[found.end():]]))
        elif line[:1] in (" ", "\t") and line.strip() and items and items[-1]["secao"] == section \
                and not ITEM.match(line.strip()):
            items[-1]["linhas"].append(line)
    result = []
    for item in items:
        raw = " ".join(item["linhas"]).strip()
        value = _plain(re.sub(r"^\[ \]\s*", "", raw))
        if value and not SETTLED.match(raw):
            result.append(dict(secao=item["secao"], texto=value if len(value) <= MAX_ITEM else value[:MAX_ITEM].rstrip() + "…"))
    return result


def _parse(name, text):
    title = _title(name, text)
    return dict(titulo=title, texto=text, pendentes=open_items(name, title, text), busca_titulo=_simple(title), busca_texto=_simple(text))


def _dates(root, known):
    """HEAD e {caminho: (primeiro, último commit)} em segundos. Só relê o histórico quando o HEAD muda."""
    git = card_docs._git(root)
    head = git("rev-parse", "HEAD")
    head = head.stdout.strip() if not head.returncode else None
    if head == known.get("head"):
        return head, known.get("datas") or {}
    dates, moment = {}, 0
    log = git("log", "--format=>%ct", "--name-only", "--no-renames", "--relative") if head else None
    for line in log.stdout.splitlines() if log and not log.returncode else ():
        if re.fullmatch(r">\d+", line):
            moment = int(line[1:])
        elif line:
            dates[line] = (moment, dates[line][1] if line in dates else moment)
    return head, dates


def _load(root):
    """{caminho: dados} e {caminho: (criada, alterada)}, relendo só o arquivo que mudou."""
    with _lock:
        saved = _cache.setdefault(str(root), dict(paginas={}))
        files, pages = _files(root), {}
        for name, key in files.items():
            old = saved["paginas"].get(name)
            if not old or old[0] != key:
                try:
                    text = (root / name).read_text(encoding="utf-8-sig", errors="replace")
                except OSError:
                    continue
                old = (key, _parse(name, text))
            pages[name] = old
        saved["paginas"] = pages
        saved["head"], saved["datas"] = _dates(root, saved)
        # Página que nunca entrou em commit vale pela data do arquivo.
        dates = {name: saved["datas"].get(name) or (key[0] // 10**9,) * 2 for name, (key, _) in pages.items()}
        return {name: data for name, (_, data) in pages.items()}, dates


def listing(store, root):
    pages, dates = _load(root)
    return dict(
        ligado=True,
        paginas=[dict(caminho=name, titulo=data["titulo"], criada=dates[name][0], alterada=dates[name][1])
                 for name, data in sorted(pages.items())],
        pendentes=[dict(item, caminho=name) for name, data in sorted(pages.items()) for item in data["pendentes"]],
        frentes={item["id"]: fronts.face(item) for item in fronts.listing(store)} if fronts else {},
    )


def page(root, name):
    parts = name.split("/") if isinstance(name, str) else [""]
    if any(part.startswith(".") or not part for part in parts) or re.search(r"[\\:\0]", name) or not name.lower().endswith(".md"):
        raise ValueError("Página inválida")
    pages, dates = _load(root)
    if name not in pages:
        raise KeyError("Esta página não existe mais no Docs")
    return dict(caminho=name, titulo=pages[name]["titulo"], texto=pages[name]["texto"], alterada=dates[name][1])


def _word(word):
    return re.compile(r"(?<![^\W_])" + re.escape(word))


def _excerpt(text, rules):
    """Linha com mais palavras da busca, com a seção dela."""
    section, best = "", None
    for line in COMMENT.sub(blank, text).split("\n"):
        if heading := HEADING.match(line):
            section = _plain(heading.group(2))
            continue
        if not any(rule.search(_simple(line)) for rule in rules):
            continue
        value = " ".join(re.sub(r"^\s*[-+]\s|[*`#>|_]+", " ", LINK.sub(r"\1", line)).split())
        count = sum(bool(rule.search(_simple(value))) for rule in rules)
        if count and (not best or count > best[0]):
            best = (count, value, section)
    if not best:
        return None
    _, value, section = best
    # NFC: uma letra acentuada conta um caractere só, e a posição achada sem acento vale no texto original.
    value = unicodedata.normalize("NFC", value)
    first = min(found.start() for rule in rules if (found := rule.search(_simple(value))))
    start = value.rfind(" ", 0, first - 30) + 1 if first > 40 else 0
    cut = value[start:start + EXCERPT]
    return dict(secao=section, texto=("…" if start else "") + cut + ("…" if len(value) > start + EXCERPT else ""))


def search(root, query):
    """Todas as palavras, sem acento, em qualquer ordem e do começo da palavra; "do", "para" e afins não contam."""
    everything = _simple(query[:MAX_QUERY]).split()[:MAX_WORDS]
    words = [word for word in everything if word not in SMALL] or everything
    if not words:
        return dict(palavras=[], titulo=dict(total=0, itens=[]), texto=dict(total=0, itens=[]))
    rules, phrase, found = [_word(word) for word in words], " ".join(everything), []
    pages, dates = _load(root)
    for name, data in pages.items():
        title, text = data["busca_titulo"], data["busca_texto"]
        hits = [bool(rule.search(title)) for rule in rules]
        if not all(hit or rule.search(text) for hit, rule in zip(hits, rules)):
            continue
        score = 10000 if title == phrase else 5000 if title.startswith(phrase) else 3000 if phrase in title else 0
        score += 100 * sum(hits) + 60 * (phrase in text) - 50 * (RECORDS in name.split("/")[:-1]) - len(title) / 10
        found.append((-score, -dates[name][1], name, all(hits)))
    found.sort()

    def part(in_title):
        names = [name for _, _, name, hit in found if hit == in_title]
        return dict(total=len(names), itens=[dict(caminho=name, trecho=_excerpt(pages[name]["texto"], rules)) for name in names[:SHOWN]])
    return dict(palavras=words, titulo=part(True), texto=part(False))


def answer(store, cfg, path, query):
    """Resposta das rotas `/api/docs`, `/api/docs/pagina` e `/api/docs/busca`."""
    root = card_docs.root_of(cfg)
    if not root:
        return dict(ligado=False)
    root = Path(os.path.realpath(root))
    if path == "/api/docs":
        return listing(store, root)
    if path == "/api/docs/pagina":
        return page(root, query.get("caminho", ""))
    if path == "/api/docs/busca":
        return search(root, query.get("q", ""))
    raise KeyError("Não encontrado")
