"""Vínculo entre o card e a página do Docs, ou uma seção dela (#973).

O card guarda o endereço (`pasta/pagina.md#secao`), e a página guarda o número e o título do card logo abaixo do título
da seção. PDF, Word e imagem não têm onde guardar isso: o card fica na lista do `README.md` da pasta do arquivo. A situação
do card é sempre lida no Tasks. O programa escreve os dois lados, sem commit no Docs.
"""
import re
from posixpath import dirname

import yabook_docs

FIELD = "documentos"
MAX = 50
LISTED = "## Arquivos ligados a cards"
CARD = r"@(?P<numero>\d+)(?: — (?P<titulo>[^\r\n]+?)|\.)?[ \t]*(?=\r?$)"
MARK = re.compile(r"^\*\*Card:\*\* " + CARD, re.M)
FILE_MARK = re.compile(r"^- \[[^\r\n]*\]\((?P<link>[^()\s]+)\) — \*\*Card:\*\* " + CARD, re.M)


def validate(documents):
    if (not isinstance(documents, list) or len(documents) > MAX or any(not isinstance(item, str) for item in documents)
            or len(documents) != len(set(documents))):
        raise ValueError("Documentos precisam ser uma lista de até %d endereços do Docs, sem repetir" % MAX)
    for item in documents:
        path = (yabook_docs.local(item) or ("",))[0]
        if not path or len(item) > 400 or re.search(r"[\s\\]", item) or path.startswith("/") or ".." in path.split("/"):
            raise ValueError("Endereço do Docs inválido, use pasta/pagina.md#secao: %r" % item)


def open_docs(settings):
    from .front_plan import docs_root
    root = docs_root(settings or {})
    return yabook_docs.Docs(yabook_docs.git(root, "rev-parse", "--show-toplevel").strip())


def _join(page, anchor=""):
    return yabook_docs.quoted(page) + ("#" + anchor if anchor else "")


def split(value):
    """(página, seção) de um endereço; ("", "") quando não é um endereço do Docs."""
    path, anchor = yabook_docs.local(str(value).strip().replace("\\", "/")) or ("", "")
    return (yabook_docs.resolve(yabook_docs.INDEX, path) if path else ""), anchor


def _section(docs, page, anchor):
    """Endereço da seção, ou None. A primeira seção é a página inteira, e o endereço dela fica sem seção."""
    names = [name for name, _, _ in yabook_docs.sections(docs.pages.get(page, ""))]
    wanted = anchor.lower()
    if not anchor or names[:1] == [wanted]:
        return _join(page)
    return _join(page, wanted) if wanted in names else None


def address(docs, value):
    page, anchor = split(value)
    page = docs.follow(page) if page else page
    if page not in docs.files:
        raise ValueError("Página não encontrada no Docs: %s" % value)
    found = _section(docs, page, anchor)
    if not found:
        raise ValueError("A seção não existe em %s: %s. Seções: %s" % (
            page, anchor, ", ".join(name for name, _, _ in yabook_docs.sections(docs.pages.get(page, ""))) or "nenhuma"))
    return found


def marks(docs):
    """Cards citados nas páginas: número, título, endereço, página onde está escrito e posição no texto."""
    found = []
    for page, original in docs.pages.items():
        if "**Card:** @" not in original:
            continue
        text = yabook_docs.FENCE.sub(yabook_docs.blank, original)
        headings = yabook_docs.sections(original)
        for match in MARK.finditer(text):
            above = [name for name, _, end in headings if end <= match.start()]
            found.append(dict(endereco=_join(page, above[-1] if len(above) > 1 else ""), pagina=page, onde=match.span(),
                              numero=int(match["numero"]), titulo=match["titulo"]))
        for match in FILE_MARK.finditer(text):
            if target := yabook_docs.local(match["link"]):
                found.append(dict(endereco=_join(yabook_docs.resolve(page, target[0])), pagina=page, onde=match.span(),
                                  numero=int(match["numero"]), titulo=match["titulo"]))
    return found


def _save(docs, page, text):
    from .store import atomic_write  # o store confere o campo do card por este módulo
    atomic_write(docs.root / page, text.encode("utf-8", "surrogateescape"))
    docs.pages[page] = text
    docs.files.add(page)


def _title(data):
    return " ".join(data["titulo"].split())


def _write_mark(docs, data, where):
    page, anchor = split(where)
    label = "**Card:** @%d — %s" % (data["numero"], _title(data))
    if page not in docs.pages:  # arquivo: o card entra na lista da pasta dele
        folder = dirname(page)
        name = page.rpartition("/")[2]
        page = (folder + "/" if folder else "") + yabook_docs.INDEX
        text = docs.pages.get(page) or "# %s\n" % (folder.rpartition("/")[2].capitalize() or "Docs")
        end = "\r\n" if "\r\n" in text else "\n"
        line = "- [%s](%s) — %s" % (re.sub(r"[\[\]]", "", name), yabook_docs.quoted(name), label)
        heading = re.search(r"^%s[ \t]*(?=\r?$)" % LISTED, yabook_docs.FENCE.sub(yabook_docs.blank, text), re.M)
        if heading:
            rest = text[heading.end():].lstrip("\r\n")
            text = text[:heading.end()] + end * 2 + line + end + (end if rest and not rest.startswith("- ") else "") + rest
        else:
            text = text.rstrip() + end * 2 + LISTED + end * 2 + line + end
        return _save(docs, page, text)
    text = docs.pages[page]
    end = "\r\n" if "\r\n" in text else "\n"
    headings = yabook_docs.sections(text)
    if headings:
        cut = next((last for name, _, last in headings if name == anchor), headings[0][2])
        cut -= text[:cut].endswith("\r")
        rest = text[cut:]
        after = rest[len(end):] if rest.startswith(end) else rest
        text = text[:cut] + end * 2 + label + (rest if after.startswith(end) else end + (end + after if after else ""))
    else:
        cut = front.end() if (front := re.match(r"\ufeff?(?:---\r?\n.*?^---[ \t]*\r?\n)?", text, re.S | re.M)) else 0
        text = text[:cut] + label + end * 2 + text[cut:]
    _save(docs, page, text)


def _find(docs, number, where):
    return next((mark for mark in marks(docs) if (mark["numero"], mark["endereco"]) == (number, where)), None)


def _retitle(docs, data, where):
    mark = _find(docs, data["numero"], where)
    start, stop = mark["onde"]
    text = docs.pages[mark["pagina"]]
    label = text[start:stop].partition("**Card:** ")[0] + "**Card:** @%d — %s" % (data["numero"], _title(data))
    _save(docs, mark["pagina"], text[:start] + label + text[stop:])


def _erase(docs, number, where):
    if mark := _find(docs, number, where):
        text, (start, stop) = docs.pages[mark["pagina"]], mark["onde"]
        rest = re.sub(r"\A\r?\n", "", text[stop:])
        if not text[start:].startswith("- "):  # a linha em branco que veio com a marca
            rest = re.sub(r"\A\r?\n", "", rest)
        _save(docs, mark["pagina"], text[:start] + rest)


def _set(tasks, data, documents):
    tasks.edit(data["id"], {FIELD: documents})


def link(tasks, docs, identifier, value):
    """Liga os dois lados. O card vem primeiro: ele recusa termo confidencial, e a página se completa depois."""
    where = address(docs, value)
    with tasks.store.lock():
        data = tasks.store.get(identifier)["data"]
        if data["tipo"] == "pergunta":
            raise ValueError("Vínculos são destinados a cards de tarefas")
        documents = data.get(FIELD, [])
        if where not in documents:
            _set(tasks, data, [*documents, where])
        if not _find(docs, data["numero"], where):
            _write_mark(docs, data, where)
    return dict(card="@%d" % data["numero"], documento=where, arquivo=str(docs.root / split(where)[0]))


def unlink(tasks, docs, identifier, value):
    with tasks.store.lock():
        data = tasks.store.get(identifier)["data"]
        documents = data.get(FIELD, [])
        where = value if value in documents else address(docs, value)  # a página pode não existir mais
        if where not in documents and not _find(docs, data["numero"], where):
            raise ValueError("@%d não está ligado a %s" % (data["numero"], where))
        if where in documents:
            _set(tasks, data, [item for item in documents if item != where])
        _erase(docs, data["numero"], where)
    return dict(card="@%d" % data["numero"], desligado=where)


def _numbers(store):
    return {task["data"]["numero"]: task["data"] for task in store.list() if task["data"].get("numero")}


def view(store, docs, value):
    """Cards da página, ou só os da seção, com a situação atual lida no Tasks."""
    where, cards = address(docs, value), _numbers(store)
    columns = {column["id"]: column["nome"] for column in store.columns()}
    found = []
    for mark in marks(docs):
        if mark["endereco"] == where or ("#" not in where and split(mark["endereco"])[0] == split(where)[0]):
            data = cards.get(mark["numero"])
            found.append(dict(card="@%d" % mark["numero"], documento=mark["endereco"],
                              **(dict(id=data["id"], titulo=data["titulo"], situacao=columns.get(data["coluna"], data["coluna"]))
                                 if data else dict(titulo=mark["titulo"], situacao="o card não existe"))))
    return dict(documento=where, cards=found)


def places(docs, data):
    """Documentos do card com o arquivo a abrir nesta máquina."""
    found = []
    for item in data.get(FIELD, []):
        page, _ = split(item)
        page = docs.follow(page)
        found.append(dict(endereco=item, arquivo=str(docs.root / page), existe=page in docs.files))
    return found


def check(tasks, docs, fix=False):
    """Completa o lado que falta, acompanha página e seção que mudaram de nome e mostra o que sumiu."""
    with tasks.store.lock():
        cards, written = _numbers(tasks.store), marks(docs)
        pairs = {(mark["numero"], mark["endereco"]) for mark in written}
        linked = {(number, item) for number, data in cards.items() for item in data.get(FIELD, [])}
        changes, problems, taken = [], [], set()

        def change(number, where, text, run):
            changes.append((dict(card="@%d" % number, documento=where, detalhe=text), run))

        def swap(data, old, new):
            current = tasks.store.get(data["id"])["data"]
            _set(tasks, current, list(dict.fromkeys(new if item == old else item for item in current[FIELD])))

        for number, old in sorted(linked):
            data, (page, anchor) = cards[number], split(old)
            page = docs.follow(page)
            if page not in docs.files:
                problems.append(dict(card="@%d" % number, documento=old, detalhe="a página não existe mais"))
                continue
            where = _section(docs, page, anchor)
            if not where or (number, where) not in pairs:
                same = [item for n, item in pairs if n == number and split(item)[0] == page and (n, item) not in linked | taken]
                if len(same) == 1:  # o título da seção mudou, e a marca continuou abaixo dele
                    where = same[0]
                elif not where:
                    problems.append(dict(card="@%d" % number, documento=old, detalhe="a seção não existe mais"))
                    continue
            taken.add((number, where))
            if where != old:
                change(number, where, "o endereço mudou no card; era " + old, lambda d=data, o=old, w=where: swap(d, o, w))
            if (number, where) not in pairs:
                change(number, where, "falta o card na página", lambda d=data, w=where: _write_mark(docs, d, w))
        for mark in {(item["numero"], item["endereco"]): item for item in written}.values():
            number, where, title = mark["numero"], mark["endereco"], mark["titulo"]
            data = cards.get(number)
            issue = ("o card não existe mais" if not data else "o arquivo não existe mais" if split(where)[0] not in docs.files else
                     "o card tem outro título; confira o número" if (number, where) not in taken and title and title != _title(data) else None)
            if issue:
                problems.append(dict(card="@%d" % number, documento=where, detalhe=issue))
                continue
            if (number, where) not in taken:
                change(number, where, "falta a página no card", lambda d=data, w=where: _set(
                    tasks, d, [*tasks.store.get(d["id"])["data"].get(FIELD, []), w]))
            if title != _title(data):
                change(number, where, "o título do card falta ou mudou na página", lambda d=data, w=where: _retitle(docs, d, w))
        if fix:
            for _, run in changes:
                run()
    return {"corrigido" if fix else "a_corrigir": [item for item, _ in changes], "para_ver": problems}
