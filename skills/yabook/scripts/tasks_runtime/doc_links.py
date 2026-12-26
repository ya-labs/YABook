"""Ligação entre card e página do Docs, nos dois sentidos (#973).

O card guarda o endereço em `documentos`; a página guarda número e título do card, logo abaixo do título da
seção. Arquivo que não é Markdown não tem onde guardar a marca: ela fica na linha dele no README da pasta.
A situação do card nunca é copiada para o texto. `check` completa o lado que falta e avisa quando um some. O que a
pessoa desligou fica em `documentos_desligados`: outro computador, com a página antiga, retira a marca e não religa.
"""
import re
from pathlib import Path
from posixpath import dirname, normpath, relpath
from urllib.parse import unquote

import yabook_docs
from .store import atomic_write
from yabook_docs import CARD, FENCE, INDEX, blank, headings, quoted

FIELD = "documentos"
GONE = "documentos_desligados"
MAX = 100
MARK = re.compile(r"^> %s(\d+) · (.+?)[ \t]*(?=\r?$)" % CARD, re.M)
ENTRY = re.compile(r"^- \[[^\]\n]*\]\(([^()\s]+)\) · %s(\d+) · (.+?)[ \t]*(?=\r?$)" % CARD, re.M)
FRONT = re.compile(r"\A\ufeff?(?:---\r?\n.*?\n---[ \t]*(?:\r?\n|\Z))?", re.S)
FILES = "## Arquivos dos cards"


def validate(links):
    if not isinstance(links, list) or len(links) > MAX:
        raise ValueError("Lista de documentos inválida ou acima do limite")
    seen = set()
    for item in links:
        if not isinstance(item, dict) or not {"pagina"} <= set(item) <= {"pagina", "secao", "anexo"}:
            raise ValueError("Documento ligado inválido")
        if any(not isinstance(value, str) or not value or len(value) > 400 or any(ord(ch) < 32 for ch in value)
               for value in item.values()):
            raise ValueError("Endereço de documento inválido")
        page = item["pagina"]
        if normpath(page) != page or page.startswith(("/", "../")) or "\\" in page or re.match(r"[a-z]:", page, re.I):
            raise ValueError("Use o caminho da página dentro do Docs: " + page)
        if _key(item) in seen:
            raise ValueError("Documento repetido no card: " + page)
        seen.add(_key(item))


def _key(item):
    return item["pagina"], item.get("secao") or ""


def _address(key):
    return "#".join(filter(None, key))


def _title(data):
    return " ".join(data["titulo"].split())


def _name(data):
    return "@%s" % data["numero"] if data.get("numero") else data["id"]


def _sections(text):
    """Títulos da página, sem o primeiro quando ele abre a página: esse vale pela página inteira."""
    found, start = headings(text), FRONT.match(text).end()
    whole = found[0][0] if found and not text[start:found[0][0]].strip("\ufeff \t\r\n") else None
    return whole, [item for item in found if item[0] != whole]


def _marks(page, text):
    """Marcas de uma página: `alvo` é a própria página ou o arquivo da linha."""
    clean = FENCE.sub(blank, text)
    sections = _sections(text)[1]
    found = [dict(alvo=page, secao=next((anchor for start, anchor in reversed(sections) if start < m.start()), ""),
                  card=int(m[1]), titulo=m[2], pagina=page, _onde=m.span(), _card=(m.start(1) - 1, m.end()))
             for m in MARK.finditer(clean)]
    for m in ENTRY.finditer(clean):
        if address := yabook_docs.local(m[1]):
            found.append(dict(alvo=yabook_docs.resolve(page, address[0]), secao="", card=int(m[2]), titulo=m[3], pagina=page,
                              _onde=m.span(), _card=(m.start(2) - 1, m.end())))
    return found


def _all_marks(docs):
    return [mark for page, text in docs.pages.items() if CARD in text for mark in _marks(page, text)]


def _write(docs, page, text):
    path = docs.root / page
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, text.encode("utf-8", "surrogateescape"))
    docs.pages[page] = text
    docs.files.add(page)


def _fresh(docs, page):
    """A página como está agora: outro chat pode ter escrito nela depois que o Docs foi lido."""
    if (docs.root / page).is_file():
        docs.pages[page] = docs.read(page)
    return docs.pages.get(page)


def _line_end(text, position):
    end = text.find("\n", position)
    end = len(text) if end < 0 else end
    return end - 1 if text[end - 1:end] == "\r" else end


def _mark(docs, key, data):
    """Escreve o lado da página. Sem número não há como citar o card."""
    if not data.get("numero"):
        raise ValueError("O card %s ainda não tem número; rode task numerar" % data["id"])
    target, section = key
    label = "%s%s · %s" % (CARD, data["numero"], _title(data))
    there = lambda page, text: any((mark["alvo"], mark["secao"], mark["card"]) == (*key, data["numero"]) for mark in _marks(page, text))
    if not target.lower().endswith(".md"):
        page = normpath(dirname(target) + "/" + INDEX) if dirname(target) else INDEX
        text = _fresh(docs, page) or "# %s\n" % (Path(dirname(target)).name or "Arquivos").capitalize()
        if there(page, text):  # outro chat ligou antes
            return
        end = "\r\n" if "\r\n" in text else "\n"
        entry = "- [%s](%s) · %s" % (re.sub(r"[\[\]]", "", Path(target).name), quoted(relpath(target, dirname(page) or ".")), label)
        clean = FENCE.sub(blank, text)
        entries = list(ENTRY.finditer(clean))
        if entries:
            cut = entries[-1].end()
            text = text[:cut] + end + entry + text[cut:]
        elif title := re.search(r"^%s[ \t]*(?=\r?$)" % FILES, clean, re.M):  # a lista ficou vazia
            text = text[:title.end()] + end * 2 + entry + text[title.end():]
        else:
            text = text.rstrip() + end * 2 + FILES + end * 2 + entry + end
        return _write(docs, page, text)
    text = _fresh(docs, target)
    if there(target, text):
        return
    end = "\r\n" if "\r\n" in text else "\n"
    whole, sections = _sections(text)
    start = next((position for position, anchor in sections if anchor == section), None) if section else whole
    if start is None and section:
        raise ValueError("A seção %s não tem título próprio em %s" % (section, target))
    if start is None:
        cut = FRONT.match(text).end()
        text = text[:cut] + "> " + label + end * 2 + text[cut:]
    else:
        cut = _line_end(text, start)
        while following := re.compile(r"\s*\n(?=> %s\d+ · )" % CARD).match(text, cut):  # depois das marcas que já existem
            cut = _line_end(text, following.end())
        rest = text[cut:]
        text = text[:cut] + end * 2 + "> " + label + (rest if re.match(r"\s*\Z|\r?\n[ \t]*\r?\n", rest) else end + rest)
    _write(docs, target, text)


def _again(docs, mark):
    """A marca na página como está agora: outra gravação pode ter mudado a posição dela."""
    fresh = next((item for item in _marks(mark["pagina"], _fresh(docs, mark["pagina"]) or "")
                  if all(item[key] == mark[key] for key in ("alvo", "secao", "card", "titulo"))), None)
    if fresh is None:
        raise ValueError("%s mudou enquanto era lida; repita" % mark["pagina"])
    return fresh


def _unmark(docs, mark):
    start, stop = _again(docs, mark)["_onde"]
    text = docs.pages[mark["pagina"]]
    before, after = text[:start], text[stop:]
    if mark["alvo"] == mark["pagina"]:
        before = before.rstrip("\r\n")
        after = after if before else after.lstrip("\r\n")
    else:
        after = re.sub(r"\A\r?\n", "", after)
    _write(docs, mark["pagina"], before + after)


def _relabel(docs, mark, data):
    """Número ou título novo do card, na mesma marca."""
    start, stop = _again(docs, mark)["_card"]
    text = docs.pages[mark["pagina"]]
    _write(docs, mark["pagina"], text[:start] + "@%s · %s" % (data["numero"], _title(data)) + text[stop:])


def _open(root):
    return yabook_docs.Docs(yabook_docs.git(root, "rev-parse", "--show-toplevel").strip())


def _locate(docs, address):
    """(página, seção) de um endereço dado pela pessoa: caminho no Docs ou no computador, com título ou âncora."""
    path, _, section = address.replace("\\", "/").partition("#")
    if Path(path).is_absolute():
        try:
            path = Path(path).resolve().relative_to(docs.root.resolve()).as_posix()
        except ValueError:
            raise ValueError("O arquivo não está no Docs: " + path) from None
    path = normpath(path)
    if path not in docs.files:
        path = normpath(unquote(path))
    if path not in docs.files:
        same = [name for name in docs.files if Path(name).name == Path(path).name]
        raise ValueError("Não achei %s no Docs%s" % (path, "; há " + ", ".join(sorted(same)[:3]) if same else ""))
    if not section:
        return path, ""
    whole, sections = _sections(docs.pages.get(path, ""))
    wanted = unquote(section).strip()
    names = {wanted, *(anchor for _, anchor in headings("# " + wanted))}
    if whole is not None and headings(docs.pages[path])[0][1] in names:
        return path, ""
    found = [anchor for _, anchor in sections if anchor in names]
    if not found:
        raise ValueError("Não achei a seção %s em %s. Seções: %s" % (
            wanted, path, ", ".join(anchor for _, anchor in sections) or "nenhuma"))
    return path, found[0]


def _entry(key, **extra):
    return dict(dict(pagina=key[0]), **(dict(secao=key[1]) if key[1] else {}), **extra)


def connect(tasks, root, card, address, attachment=None, docs=None):
    """Liga os dois lados. O card vai primeiro: se a página falhar, `check` completa."""
    docs = docs or _open(root)
    key = _locate(docs, address)
    with tasks.store.lock():
        task = tasks.store.get(card)
        data = task["data"]
        if data.get("tipo") == "pergunta":
            raise ValueError("Ligue o documento ao card, e não à pergunta")
        links = [dict(item) for item in data.get(FIELD, [])]
        current = next((item for item in links if _key(item) == key), None)
        extra = dict(anexo=attachment) if attachment else {}
        if current is None:
            links.append(_entry(key, **extra))
        else:
            current.update(extra)
        gone = [item for item in data.get(GONE, []) if _key(item) != key]
        if links != data.get(FIELD, []) or gone != data.get(GONE, []):
            tasks.edit(data["id"], {FIELD: links, GONE: gone}, expected_revision=task["revision"])
        if not any((mark["alvo"], mark["secao"], mark["card"]) == (*key, data.get("numero")) for mark in _all_marks(docs)):
            _mark(docs, key, data)
    return dict(card=_name(data), documento=_address(key), novo=current is None)


def disconnect(tasks, root, card, address):
    docs = _open(root)
    with tasks.store.lock():
        task = tasks.store.get(card)
        data = task["data"]
        links = data.get(FIELD, [])
        path, _, section = address.replace("\\", "/").partition("#")
        key = (normpath(path), section)  # página que sumiu também pode ser desligada
        if key not in map(_key, links):
            key = _locate(docs, address)
        marks = [mark for mark in _all_marks(docs) if (mark["alvo"], mark["secao"], mark["card"]) == (*key, data.get("numero"))]
        kept = [item for item in links if _key(item) != key]
        if kept == links and not marks:
            raise ValueError("%s não está ligado a %s" % (_name(data), _address(key)))
        gone = [*(item for item in data.get(GONE, []) if _key(item) != key), _entry(key)][-MAX:]
        if kept != links or gone != data.get(GONE, []):
            tasks.edit(data["id"], {FIELD: kept, GONE: gone}, expected_revision=task["revision"])
        for mark in marks:
            _unmark(docs, mark)
    return dict(card=_name(data), documento=_address(key), desligado=True)


def _site(root):
    """Início do endereço das páginas no GitHub, sem levar credencial que esteja no remoto; vazio em outro servidor."""
    remote = yabook_docs.git(root, "remote", "get-url", "origin", check=False).strip()
    found = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", remote)
    branch = yabook_docs.git(root, "branch", "--show-current", check=False).strip()
    return "https://github.com/%s/blob/%s/" % (found[1], branch) if found and branch else ""


def of_card(data, root, docs=None):
    """Do card ao documento: caminho nesta máquina, endereço no GitHub e aviso do que não abre."""
    docs, result = docs or _open(root), []
    site = _site(docs.root)
    for item in data.get(FIELD, []):
        page = docs.follow(item["pagina"])
        entry = dict(item, pagina=page)
        if page not in docs.files:
            entry["aviso"] = "a página não está nesta cópia do Docs"
        else:
            entry["caminho"] = str(docs.root / page)
            if item.get("secao") and item["secao"] not in yabook_docs.anchors(docs.pages.get(page, "")):
                entry["aviso"] = "a seção não existe mais"
            if site:
                entry["url"] = site + _address((quoted(page), item.get("secao")))
        result.append(entry)
    return result


def of_page(store, root, address):
    """Do documento ao card, com a situação lida agora no Tasks."""
    docs = _open(root)
    page, section = _locate(docs, address)
    index = {task["data"].get("numero"): task["data"] for task in store.list()}
    names = {column["id"]: column["nome"] for column in store.columns()}
    result = []
    for mark in _all_marks(docs):
        if mark["alvo"] != page or section and mark["secao"] != section:
            continue
        data = index.get(mark["card"])
        entry = dict(card="@%s" % mark["card"], secao=mark["secao"], titulo=data["titulo"] if data else mark["titulo"])
        entry.update(dict(id=data["id"], situacao=names.get(data["coluna"], data["coluna"])) if data else dict(aviso="o card não existe"))
        result.append(entry)
    return dict(pagina=page, cards=result)


def check(tasks, root, correct=False):
    """Completa o lado que falta e avisa do que sumiu; sem `correct`, só mostra."""
    store, docs = tasks.store, _open(root)
    with store.lock():
        cards = [task["data"] for task in store.list()]
        numbers = {}
        for data in cards:
            numbers.setdefault(data.get("numero"), []).append(data)
        left, changed, todo, problems, writes, waiting = _all_marks(docs), {}, [], [], [], []

        def take(found):
            for mark in found:
                left.remove(mark)

        def retitle(mark, data):
            if mark["titulo"] != _title(data) or mark["card"] != data["numero"]:
                todo.append("%s: marca do card atualizada para %s" % (_address((mark["pagina"], mark["secao"])), _name(data)))
                writes.append(lambda: _relabel(docs, mark, data))

        for data in cards:
            for position, item in enumerate(data.get(FIELD, [])):
                page = docs.follow(item["pagina"])
                if page not in docs.files:
                    problems.append("%s aponta para %s, que não está nesta cópia do Docs" % (_name(data), item["pagina"]))
                    continue
                if page != item["pagina"]:
                    changed.setdefault(data["id"], [dict(entry) for entry in data[FIELD]])[position]["pagina"] = page
                    todo.append("%s: a página mudou para %s" % (_name(data), page))
                key = (page, item.get("secao") or "")
                same = [mark for mark in left if (mark["alvo"], mark["secao"], mark["card"]) == (*key, data.get("numero"))]
                take(same)
                for mark in same:
                    retitle(mark, data)
                if not same:
                    waiting.append((data, position, key))
        for data in cards:  # desligado em outro computador: a marca que ainda está nesta página sai, e o card não religa
            old = [mark for mark in left if data.get(GONE) and mark["card"] == data.get("numero") and mark["titulo"] == _title(data)]
            gone = {(docs.follow(item["pagina"]), item.get("secao") or "") for item in data[GONE]} if old else ()
            for mark in old:
                if (mark["alvo"], mark["secao"]) in gone:
                    take([mark])
                    todo.append("%s: marca de %s retirada, porque foi desligado" % (_address((mark["pagina"], mark["secao"])), _name(data)))
                    writes.append(lambda mark=mark: _unmark(docs, mark))
        for data, position, key in waiting:
            own = [mark for mark in left if mark["alvo"] == key[0] and mark["card"] == data.get("numero")]
            renumbered = [mark for mark in left if (mark["alvo"], mark["secao"]) == key and mark["titulo"] == _title(data)]
            if len(own) == 1:  # a seção mudou de nome, ou a marca foi levada para outra
                take(own)
                entry = changed.setdefault(data["id"], [dict(entry) for entry in data[FIELD]])[position]
                entry.pop("secao", None)
                entry.update(_entry((key[0], own[0]["secao"])))
                todo.append("%s: a seção passou a ser %s" % (_name(data), _address((key[0], own[0]["secao"]))))
                retitle(own[0], data)
            elif len(renumbered) == 1 and data.get("numero"):  # o Tasks renumera card com número repetido
                take(renumbered)
                retitle(renumbered[0], data)
            elif key[1] and key[1] not in {anchor for _, anchor in _sections(docs.pages.get(key[0], ""))[1]}:
                problems.append("%s aponta para a seção %s, que não existe mais" % (_name(data), _address(key)))
            elif not data.get("numero"):
                problems.append("%s não tem número; rode task numerar" % data["id"])
            else:
                todo.append("%s: falta citar %s" % (_address(key), _name(data)))
                writes.append(lambda key=key, data=data: _mark(docs, key, data))
        for mark in left:
            where, found = _address((mark["pagina"], mark["secao"])), numbers.get(mark["card"], [])
            if len(found) != 1:
                problems.append("%s cita @%s (%s), que %s" % (where, mark["card"], mark["titulo"],
                                                              "está repetido no Tasks" if found else "não existe no Tasks"))
                continue
            if mark["alvo"] not in docs.files:
                problems.append("%s cita @%s no arquivo %s, que não existe" % (where, mark["card"], mark["alvo"]))
                continue
            data, key = found[0], (mark["alvo"], mark["secao"])
            links = changed.get(data["id"], data.get(FIELD, []))
            if key not in map(_key, links):
                if mark["titulo"] != _title(data):  # número errado ligaria o card de outra atividade
                    problems.append("%s cita @%s com outro título (%s); confira o número" % (where, mark["card"], mark["titulo"]))
                    continue
                changed[data["id"]] = [*map(dict, links), _entry(key)]
                todo.append("%s: falta apontar para %s" % (_name(data), _address(key)))
            retitle(mark, data)
        if correct:
            for identifier, links in changed.items():
                unique = list({_key(item): item for item in links}.values())
                tasks.edit(identifier, {FIELD: unique})
            for write in writes:
                write()
    return dict(completar=todo, para_ver=problems, gravado=bool(correct and todo))
