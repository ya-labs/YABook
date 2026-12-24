"""Passagem dos anexos dos cards para o Docs, em etapas (#973).

Copiar: a lista mostra o que vai, o que fica e por quê; com o ok, o arquivo é copiado, aberto e ligado ao card.
Retirar: só o anexo cuja cópia já está no servidor do Docs, com outra lista e outro ok. Nada vai para o commit sozinho.
"""
import hashlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from functools import lru_cache
from html import unescape
from pathlib import Path
from posixpath import splitext

import yabook_docs
from . import doc_links, epic_context, general_docs, materials, subjects, tree
from .store import atomic_write

TEXTS = (".md", ".txt", ".log")
MAX_UNZIPPED = 50_000_000
OFFICE = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml", ".pptx": "ppt/presentation.xml",
          ".odt": "content.xml", ".ods": "content.xml"}
IMAGES = {".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
          ".gif": (b"GIF87a", b"GIF89a"), ".webp": (b"RIFF",)}
# Formato que só credencial tem: nunca é copiado.
CREDENTIALS = (
    ("chave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("token do GitHub ou GitLab", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{22,}|glpat-[\w-]{20,})")),
    ("chave de serviço", re.compile(r"\b(?:sk-[\w-]{20,}|(?:AKIA|ASIA)[0-9A-Z]{16}\b|xox[abeprs]-[\w-]{10,}|AIza[\w-]{35})")),
    ("token JWT", re.compile(r"\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{5,}")),
    ("senha no endereço", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@\[<{$*]+@", re.I)),
    ("token de acesso", re.compile(r"\bBearer\s+[\w.~+/-]{20,}", re.I)),
)
# Palavra que costuma vir com a senha: pode ser só texto sobre senhas, e a pessoa confere.
WORD = (r"(?<![^\W_])(?:senhas?|password|passwd|pwd|secret|segredo|token|api[ _-]?key|credencia(?:l|is)|access[ _-]?key"
        r"|chave de (?:acesso|api))(?![^\W_])")
SUSPECT = (next(pattern for kind, _, pattern in general_docs.CRITICAL if kind == "senha ou token"),
           re.compile(WORD + r"[^\n:=|]{0,30}[:=|][ \t*_`\"']*(?!\[)(?=[^\s|]*\w)[^\s|]{4,}[ \t*_`\"',;.]*(?=$|\|)", re.I | re.M))
HEADER = re.compile(r"[\W_]*" + WORD + r"[\W_]*", re.I)


@lru_cache(maxsize=1)
def _pdftotext():
    """O do sistema ou o que vem com o Git no Windows; sem ele, o conteúdo do PDF fica para a pessoa conferir."""
    if found := shutil.which("pdftotext"):
        return found
    if git := shutil.which("git"):
        folder = subprocess.run([git, "--exec-path"], capture_output=True, text=True).stdout.strip()
        path = Path(folder).parents[1] / "bin/pdftotext.exe" if folder else None
        if path and path.is_file():
            return str(path)
    return None


def _markup(xml):
    """Texto de um XML do Office: parágrafo vira linha, e célula de tabela termina com barra."""
    xml = re.sub(r"</(?:w:p|a:p|text:p|text:h)>|<(?:w:br|a:br|text:line-break)\b[^>]*>", "\n", xml)
    xml = re.sub(r"\n?</(?:w:tc|a:tc|table:table-cell)>", " | ", xml)
    xml = re.sub(r"</(?:w:tr|a:tr|table:table-row)>", "\n", re.sub(r"<(?:w:tab|text:tab)\b[^>]*>", "\t", xml))
    return unescape(re.sub(r"<[^>]*>", "", xml))


def _sheet(xml, shared):
    rows = []
    for row in re.findall(r"<row\b.*?</row>", xml, re.S):
        cells = []
        for attributes, body in re.findall(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
            value = re.search(r"<v[^>]*>(.*?)</v>", body, re.S)
            text = value.group(1) if value else "".join(re.findall(r"<t\b[^>]*>(.*?)</t>", body, re.S))
            if 't="s"' in attributes and text.isdigit() and int(text) < len(shared):
                text = shared[int(text)]
            cells.append(unescape(text))
        rows.append(" | ".join(cells))
    return "\n".join(rows)


def _office(raw, suffix):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            if sum(item.file_size for item in package.infolist()) > MAX_UNZIPPED:
                raise ValueError("o arquivo aberto passa de 50 MB")
            if package.testzip() or OFFICE[suffix] not in package.namelist():
                raise ValueError("o arquivo está incompleto")
            names = package.namelist()
            parts = {name: package.read(name).decode("utf-8", "replace") for name in names if name.endswith((".xml", ".rels"))}
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as error:
        raise ValueError("o arquivo está incompleto ou protegido") from error
    shared = ["".join(re.findall(r"<t\b[^>]*>(.*?)</t>", item, re.S))
              for item in re.findall(r"<si\b.*?</si>", parts.get("xl/sharedStrings.xml", ""), re.S)]
    text = "\n".join(_sheet(xml, shared) if name.startswith("xl/worksheets/") else
                     "\n".join(re.findall(r'Target="([^"]*)"', xml)) if name.endswith(".rels") else _markup(xml)
                     for name, xml in parts.items())
    return text, not any(re.search(r"(?:^|/)(?:media|embeddings|Pictures)/|vbaProject", name) for name in names)


def _pdf(raw):
    if b"%PDF-" not in raw[:1024] or b"%%EOF" not in raw[-2048:]:
        raise ValueError("o PDF está incompleto")
    if not (program := _pdftotext()):
        return "", False
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "anexo.pdf", Path(folder) / "anexo.txt"
        source.write_bytes(raw)
        try:
            code = subprocess.run([program, "-layout", "-enc", "UTF-8", str(source), str(target)], capture_output=True, timeout=60).returncode
        except subprocess.TimeoutExpired:
            return "", False
        if code or not target.is_file():
            raise ValueError("o PDF não abre ou está protegido")
        text = target.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"(?<=\S) {2,}(?=\S)", " | ", text), bool(text.strip()) and not re.search(rb"/Subtype\s*/Image\b", raw)


def opened(name, raw):
    """(texto, o programa leu tudo?). Arquivo que não abre é recusado com o motivo."""
    suffix = Path(name).suffix.lower()
    if suffix in OFFICE:
        return _office(raw, suffix)
    if suffix == ".pdf":
        return _pdf(raw)
    if suffix in IMAGES:
        if not raw.startswith(IMAGES[suffix]) or (suffix == ".png" and b"IEND" not in raw[-16:]) or (
                suffix == ".webp" and raw[8:12] != b"WEBP"):
            raise ValueError("a imagem está incompleta ou não é " + suffix[1:].upper())
        return "", False
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("o texto não está em UTF-8") from error
    return (re.sub(r"[;,\t]", " | ", text) if suffix == ".csv" else text), True


def secrets(text):
    """(credenciais, suspeitas) com a linha e o tipo. O valor encontrado nunca aparece."""
    line = lambda position: text.count("\n", 0, position) + 1
    certain = [(line(match.start()), kind) for kind, pattern in CREDENTIALS for match in pattern.finditer(text)]
    maybe = {line(match.start()) for pattern in SUSPECT for match in pattern.finditer(text)}
    columns = []
    for number, row in enumerate(text.splitlines(), 1):  # tabela com coluna "Senha": o valor fica nas linhas de baixo
        cells = [cell.strip() for cell in row.strip().strip("|").split("|")] if "|" in row else []
        maybe.update(number for column in columns if column < len(cells) and re.search(r"\w", cells[column])
                     and not cells[column].startswith("["))
        found = [column for column, cell in enumerate(cells) if HEADER.fullmatch(cell)]
        columns = found or (columns if cells else [])
    return sorted(set(certain)), sorted(maybe)


def _body(raw):
    """Conteúdo sem a marca do card, sem linha em branco e sem diferença de quebra de linha."""
    lines = raw.replace(b"\r\n", b"\n").split(b"\n")
    return [line for line in lines if line.strip() and not doc_links.MARK.fullmatch(line.decode("utf-8", "replace"))]


def _same(one, other):
    return one == other or (b"\0" not in one and _body(one) == _body(other))


def _versions(docs, page, reference):
    """Conteúdos que a página já teve, do mais novo ao mais antigo, mesmo com outro nome."""
    log = yabook_docs.git(docs.root, "log", "--follow", "--format=%x00%H", "--name-only", reference, "--", page, check=False)
    for entry in log.split("\0")[1:]:
        commit, *names = filter(None, entry.split("\n"))
        for name in names:
            found = subprocess.run(["git", "show", "%s:%s" % (commit, name)], cwd=docs.root, capture_output=True)
            if not found.returncode:
                yield found.stdout


def _copied(docs, data, raw):
    """Página ligada ao card que tem este conteúdo, agora ou numa versão anterior."""
    pages = [docs.follow(doc_links.split(item)[0]) for item in data.get(doc_links.FIELD, [])]
    pages = [page for page in dict.fromkeys(pages) if page in docs.files]
    return next((page for page in pages if _same((docs.root / page).read_bytes(), raw)), None) or next(
        (page for page in pages if any(_same(old, raw) for old in _versions(docs, page, "HEAD"))), None)


def _in_use(store, data, item):
    """Anexo que o Tasks ainda lê pelo nome."""
    if data.get("nivel") == "epico" and item["nome"].casefold().startswith("contexto"):
        return "é o contexto do épico, que o Tasks lê no card"
    for subject in subjects.listing(store):
        if (subject["documento"] or {}) == dict(tarefa=data["id"], nome=item["nome"]):
            return "é o documento do assunto %s, que o Tasks lê no card" % subject["nome"]
    if any(document["anexo"] == item["id"] for document in data.get(general_docs.FIELD, [])):
        return "tem documento geral no card, que sairia junto com ele"
    return None


def _folder(docs, data, index, known, wanted):
    """Pasta do assunto no Docs: a pedida ou a do assunto do card (`memoria-yabook` vai para `memoria`)."""
    folders = sorted(name.partition("/")[0] for name in docs.pages if name.count("/") == 1 and name.endswith("/" + yabook_docs.INDEX))
    if wanted:
        if wanted not in folders:
            raise ValueError("Pasta inexistente no Docs: %s. Use uma destas: %s" % (wanted, ", ".join(folders)))
        return wanted
    subject = tree.subject(data, index, known)[0] or ""
    return next((name for name in folders if subject == name or subject.startswith(name + "-")), None)


def _destination(docs, data, item, folder, raw, plans, taken):
    stem, suffix = splitext(item["nome"])
    stem = re.sub(r"[^\w.-]+", "-", stem).strip("-.") or "anexo"
    place = "arquivos"
    if suffix.lower() in TEXTS:
        place = "planos" if plans else "registros"
        if not plans and not re.match(r"\d{4}-\d{2}-\d{2}", stem):
            stem = (item.get("alterado_em") or data.get("criada") or "")[:10] + "-" + stem
    if stem.lower() == "readme":
        stem = "leia-me"
    for extra in ("", "-%s" % data["numero"], *("-%s-%d" % (data["numero"], number) for number in range(2, 40))):
        name = "%s/%s/%s%s%s" % (folder, place, stem.lstrip("-"), extra, suffix.lower())
        path, key = docs.root / name, name.casefold()
        current = taken.get(key) or (path.read_bytes() if path.is_file() else None)
        if current is None or _same(current, raw):
            taken[key] = raw
            return name
    raise ValueError("Já há arquivos demais com o nome %s no Docs" % item["nome"])


def _plan(store, cfg, docs, identifiers, folder, reviewed, plans, retire):
    """[(linha da lista, card, anexo)] com o que acontece com cada anexo e por quê."""
    tasks = {task["data"]["id"]: task["data"] for task in store.list()}
    index, known = tasks, {item["id"] for item in subjects.listing(store)}
    chosen = [tasks[store.get(item)["data"]["id"]] for item in identifiers] if identifiers else sorted(
        (data for data in tasks.values() if data.get("anexos")), key=lambda data: data.get("numero") or 0)
    items, taken, used = [], {}, set()
    for data in {data["id"]: data for data in chosen}.values():
        for item in data.get("anexos", []):
            entry = dict(card="@%s" % data["numero"], chave=item["id"][:12], anexo=item["nome"], tamanho=item["tamanho"], situacao="fica")
            items.append((entry, data, item))
            if reason := _in_use(store, data, item):
                entry["motivo"] = reason
                continue
            try:
                raw = materials.read_attachment(store, cfg, data["id"], item["id"])[1]
            except (KeyError, ValueError) as error:
                entry["motivo"] = "o arquivo não está nesta máquina" + (
                    "; rode em " + item["maquina"] if item.get("maquina") else "") if isinstance(error, KeyError) or item["local"] else str(error)
                continue
            if page := _copied(docs, data, raw):
                entry.update(situacao="copiado", destino=page)
                if retire:
                    try:
                        opened(page, (docs.root / page).read_bytes())
                        if not any(_same(old, raw) for old in _versions(docs, page, "@{upstream}")):
                            raise ValueError("a cópia ainda não está no servidor; faça commit e push do Docs")
                        entry["situacao"] = "retirar"
                    except ValueError as error:
                        entry["motivo"] = str(error)
                continue
            if retire:
                entry["motivo"] = "ainda não foi copiado para o Docs"
                continue
            try:
                text, complete = opened(item["nome"], raw)
            except ValueError as error:
                entry["motivo"] = "não abre: %s" % error
                continue
            certain, maybe = secrets(item["nome"] + "\n" + text)
            if certain:
                entry["motivo"] = "tem credencial: " + ", ".join("%s na linha %d" % (kind, max(line - 1, 1)) for line, kind in certain[:5])
                continue
            doubts = ["pode ter senha ou token na linha " + ", ".join(str(max(line - 1, 1)) for line in maybe[:5])] if maybe else []
            doubts += [] if complete else ["o programa não lê todo o conteúdo; veja se há senha"]
            doubts += ["é confidencial, e dado de cliente depende da autorização da empresa"] if item["local"] else []
            accepted = {key for key in reviewed if len(key) >= 8 and item["id"].startswith(key)}
            used |= accepted
            if doubts:
                entry["conferido" if accepted else "motivo"] = "; ".join(doubts)
            if doubts and not accepted:
                entry["situacao"] = "conferir"
                continue
            if not (target := _folder(docs, data, index, known, folder)):
                entry["motivo"] = "o card não tem assunto com pasta no Docs; informe --pasta"
                continue
            entry.update(situacao="copiar", destino=_destination(docs, data, item, target, raw, plans, taken))
    if unknown := set(reviewed) - used:
        raise ValueError("Nenhum anexo a copiar tem a chave informada em --conferido: " + ", ".join(sorted(unknown)))
    return items


TITLES = dict(copiar="Vai para o Docs", retirar="Sai do card", conferir="Espera a pessoa olhar", copiado="Já está no Docs", fica="Fica no card")


def _text(items):
    parts = []
    for kind, title in TITLES.items():
        rows = [entry for entry, _, _ in items if entry["situacao"] == kind]
        if rows:
            parts.append("%s (%d)\n%s" % (title, len(rows), "\n".join("- %s %s [%s], %d KB%s%s" % (
                row["card"], row["anexo"], row["chave"], max(row["tamanho"] // 1000, 1), " → " + row["destino"] if "destino" in row else "",
                ". " + (row.get("motivo") or "Conferido: " + row["conferido"]) if row.get("motivo") or row.get("conferido") else "")
                for row in rows)))
    return "\n\n".join(parts) or "Nenhum anexo."


def run(tasks, docs, identifiers=(), *, folder=None, reviewed=(), plans=False, retire=False, apply=False, approval_hash=None):
    """Mostra a lista ou, com o hash dela, copia (ou retira) os anexos aprovados."""
    store, kind = tasks.store, "retirar" if retire else "copiar"
    with store.lock():
        items = _plan(store, tasks.cfg, docs, identifiers, folder, reviewed, plans, retire)
        entries = [entry for entry, _, _ in items]
        expected = hashlib.sha256(json.dumps([str(docs.root), kind, entries], sort_keys=True).encode()).hexdigest()
        chosen = [(entry, data, item) for entry, data, item in items if entry["situacao"] == kind]
        result = dict(lista=_text(items), feito=False)
        if not apply:
            return dict(result, **(dict(approval_hash=expected) if chosen else {}),
                        aviso="Nada mudou. Mostre a lista à pessoa; com o ok dela, repita com --apply --approval-hash.")
        if approval_hash != expected:
            raise ValueError("Mostre a lista à pessoa e aplique com o --approval-hash dela; os anexos ou o Docs mudaram")
        if retire:
            for identifier in dict.fromkeys(data["id"] for _, data, _ in chosen):
                uploads = [dict(acao="excluir", id=item["id"]) for _, data, item in chosen if data["id"] == identifier]
                tasks.update_materials(identifier, uploads=uploads)
            return dict(result, feito=True, retirados=[dict(card=entry["card"], anexo=entry["anexo"], documento=entry["destino"])
                                                       for entry, _, _ in chosen])
        for entry, data, item in chosen:
            path, raw = docs.root / entry["destino"], materials.read_attachment(store, tasks.cfg, data["id"], item["id"])[1]
            if not path.exists():
                atomic_write(path, raw)
            if not _same(path.read_bytes(), raw):
                raise ValueError("A cópia ficou diferente do anexo; ele continua no card: " + entry["destino"])
            opened(path.name, path.read_bytes())
        docs = yabook_docs.Docs(docs.root)  # com os arquivos que acabaram de chegar
        for entry, data, _ in chosen:
            doc_links.link(tasks, docs, data["id"], yabook_docs.quoted(entry["destino"]))
        return dict(result, feito=True, copiados=[dict(card=entry["card"], documento=entry["destino"]) for entry, _, _ in chosen],
                    proximo="Faça commit e push do Docs; depois rode de novo com --retirar para tirar os anexos do card.")
