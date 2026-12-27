"""Passagem dos anexos dos cards para o Docs, em duas aprovações: copiar e, depois, retirar do card (#973).

Nada é copiado sem a pessoa ver a lista, e nada sai do card antes de a cópia publicada abrir. O histórico do
Git guarda o que for apagado; por isso a procura por senha vem antes da cópia, e o que o programa não consegue
ler (imagem, PDF) espera a pessoa abrir. O valor encontrado nunca aparece no aviso.
"""
import hashlib
import html
import io
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from memory_runtime.secrets_filter import KEY, KNOWN, MARK, Filter
import yabook_docs
from . import doc_links, epic_context, general_docs, materials, subjects, tree
from .front_plan import _folders
from .precommit_hook import find_terms
from .store import slug

TEXT = materials.TEXT_EXTENSIONS
OFFICE = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml", ".pptx": "ppt/presentation.xml",
          ".odt": "content.xml", ".ods": "content.xml"}
MAX_UNPACKED = 100_000_000
UNREAD = "não conferido, abra o arquivo: o programa não lê imagem, nem link e nota de PDF"
IMAGES = {".png": rb"\x89PNG\r\n\x1a\n.*IEND", ".jpg": rb"\xff\xd8\xff", ".jpeg": rb"\xff\xd8\xff", ".gif": rb"GIF8[79]a",
          ".webp": rb"RIFF.{4}WEBP"}
# Palavra seguida de valor: pode ser só explicação, então a pessoa abre e decide.
WORD = (r"(?:(?<![^\W_])|(?-i:(?<=[a-z])(?=[A-Z])))(?:senhas?|password|passwd|passphrase|pwd|pass(?=[ \t*_`\"']*(?:[:=|,;]|\r?$))|secret|segredo|token(?!s)"
        r"|credencia(?:l|is)|(?:api|access)[_ -]?key|chave de (?:acesso|api)|" + KEY + ")")
ADDRESS = r"|\bbearer\s+[\w.~+/-]{12,}|://[^\s/:@]*:[^\s@]+@"
GUESS = re.compile(WORD + r"[^\n:=|]{0,40}(?:[:=|]|\s(?:é|eh|is)\s)[\s*_`\"'|:-]*(?![\[\s*_`\"'|:-])\S"
                   r"|^[^\w\n]{0,20}" + KEY + r"[ \t]+\S{4,}[ \t]*\r?$"
                   r"|^#+[ \t]*" + WORD + r"[\W_]*\n\s*\S" + ADDRESS, re.I | re.M)
ANY = re.compile(WORD + ADDRESS, re.I | re.M)
# O que não é texto corrido no Word e no ODT: endereço de link, descrição de imagem, valor de célula e autor.
ATTRIBUTE = re.compile(r"""[\s:](?:target|href|descr(?:iption)?|title|alt|tooltip|instr|formula|string-value|author)\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def _decode(raw):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        return None if "\0" in text else text
    return None


def broken(name, raw):
    """Motivo de o arquivo não abrir, ou None."""
    kind = Path(name).suffix.lower()
    if kind in TEXT:
        return "o texto não pode ser lido" if _decode(raw) is None else None
    if kind == ".pdf":
        return None if b"%PDF-" in raw[:1024] and b"%%EOF" in raw[-2048:] else "o PDF está incompleto"
    if kind in OFFICE:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as package:
                if sum(item.file_size for item in package.infolist()) > MAX_UNPACKED:
                    return "o arquivo é grande demais ao abrir"
                return None if OFFICE[kind] in package.namelist() and package.testzip() is None else "o arquivo está incompleto"
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, ValueError):
            return "o arquivo está danificado"
    return None if re.match(IMAGES[kind], raw, re.S) else "a imagem está danificada"


def _pdf_text(raw):
    """Texto do PDF pelo pdftotext, que vem com o Git no Windows; vazio quando ele falta ou o PDF é só imagem."""
    program, git = shutil.which("pdftotext"), shutil.which("git")
    if not program and git:
        places = [parent / "mingw64/bin/pdftotext.exe" for parent in Path(git).resolve().parents]
        program = next((str(path) for path in places if path.is_file()), None)
    if not program:
        return ""
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "a.pdf", Path(folder) / "a.txt"
        source.write_bytes(raw)
        try:
            subprocess.run([program, "-enc", "UTF-8", str(source), str(target)], capture_output=True, timeout=30)
            return target.read_text(encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            return ""


def _text(name, raw):
    """(texto, leu tudo?). Imagem dentro de Word conta como não lida; o PDF nunca é lido todo: faltam links e notas."""
    kind = Path(name).suffix.lower()
    if kind in TEXT:
        return _decode(raw), True
    if kind == ".pdf":
        return _pdf_text(raw), False
    if kind in OFFICE:
        parts, whole = [], True
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            for item in package.namelist():
                if item.endswith((".xml", ".rels", ".vml", ".rdf")):
                    content = package.read(item)
                    text = content.decode("utf-16" if content[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
                    text = re.sub(r"</(?:\w+:)?(?:p|si|c|row|h|table-cell|comment)>|<(?:\w+:)?(?:br|tab)\b[^>]*>", "\n", text)
                    links = "\n".join(value for _, value in ATTRIBUTE.findall(text))
                    parts.append(html.unescape(re.sub(r"<[^>]*>", "", text) + "\n" + links))
                elif not re.search(r"/$|^mimetype$|^layout-cache$|^Thumbnails/|^docProps/thumbnail\.", item):
                    whole = False  # imagem, objeto ou texto de outro formato (HTML, RTF)
        return "\n".join(parts), whole
    return "", False


def secret(name, raw, terms=()):
    """(motivo, certeza) quando há ou pode haver senha ou termo confidencial, ou quando não deu para ler tudo;
    (None, False) quando não há. Nunca devolve o valor."""
    text, whole = _text(name, raw)
    text = name + "\n" + text.replace("[senha]", MARK)
    line = lambda position: " na linha %d" % text.count("\n", 0, position) if Path(name).suffix.lower() in TEXT and \
        text.count("\n", 0, position) else ""
    if found := next(filter(None, (pattern.search(text) for pattern in KNOWN)), None):
        return "tem token ou chave" + line(found.start()), True
    reasons = ["tem termo confidencial cadastrado"] if find_terms(text, terms) else []
    table = Path(name).suffix.lower() not in TEXT - {".csv"}  # em tabela, o valor fica em outra célula
    if found := (ANY if table else GUESS).search(text):
        reasons.append("parece ter senha ou token" + line(found.start()))
    elif (masked := Filter().mask(text)) != text:
        reasons.append("parece ter senha ou token" + line(next((at for at, pair in enumerate(zip(text, masked)) if pair[0] != pair[1]), 0)))
    return "; ".join(reasons + ([] if whole else [UNREAD])) or None, False


def _in_use(data, item, subject_documents):
    if (data["id"], item["nome"]) in subject_documents:
        return "é o documento do assunto, que o YABook lê no card"
    if data.get("nivel") == "epico" and item == epic_context.attachment(data):
        return "é o contexto do épico, que o YABook lê no card"
    return None


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _seen(seen, identifier):
    return any(len(key) >= 8 and identifier.startswith(key) for key in seen)


def _cards(store, references):
    """Cards pedidos, ou todos os que têm anexo."""
    tasks = [store.get(reference) for reference in dict.fromkeys(references)] or store.list()
    return [task["data"] for task in tasks if task["data"].get("anexos")]


def _subject_documents(store):
    return {(item["documento"]["tarefa"], item["documento"]["nome"]) for item in subjects.listing(store) if item["documento"]}


def _row(data, item):
    row = dict(card=doc_links._name(data), chave=item["id"][:12], nome=item["nome"], tamanho=item["tamanho"])
    return dict(row, confidencial=True) if item["local"] else row


def folder_of(data, index, names, folders):
    """Pasta do Docs do assunto do card, próprio ou herdado; None quando não há."""
    own = tree.subject(data, index, names)[0]
    return next((name for name in (own, slug(names.get(own) or "-")) if name in folders), None)


def _destination(data, item, folder, taken):
    """Texto em `planos/` ou `registros/`, com data; o resto em `arquivos/`. O número do card evita nomes iguais."""
    path = Path(item["nome"])
    kind, name = path.suffix.lower(), "%s-%s" % (data["numero"], slug(path.stem, 60))
    if kind not in (".md", ".txt"):
        place = "arquivos"
    elif slug(path.stem).startswith("plano"):
        place = "planos"
    else:
        place, name = "registros", "%s-%s" % ((item.get("alterado_em") or data["criada"])[:10], name)
    target = "%s/%s/%s%s" % (folder, place, name, kind)
    if target.casefold() in taken:
        target = "%s/%s/%s-%s%s" % (folder, place, name, item["id"][:6], kind)
    taken.add(target.casefold())
    return target


def place(tasks, docs, card, name, target, raw, attachment=None):
    """Grava o arquivo no Docs, confere a abertura e liga ao card; sem a ligação, o arquivo não fica.

    Devolve um aviso quando o card foi ligado e só faltou a marca na página."""
    path = docs.root / target
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as stream:
        stream.write(raw)
    try:
        saved = path.read_bytes()
        if saved != raw or broken(name, saved):
            raise ValueError("a cópia não abriu")
        docs.files.add(target)
        if target.endswith(".md"):
            docs.pages[target] = docs.read(target)
        doc_links.connect(tasks, docs.root, card, target, attachment, docs)
    except (OSError, KeyError, ValueError):
        if any(link["pagina"] == target for link in tasks.store.get(card)["data"].get(doc_links.FIELD, [])):
            return "falta citar o card na página: rode yabook_docs.py conferir --corrigir"
        path.unlink()
        docs.files.discard(target)
        docs.pages.pop(target, None)
        raise
    return None


def copy(tasks, root, references=(), *, subject=None, confidential=False, seen=(), apply=False, approval_hash=None):
    """Lista do que vai para o Docs e, com a lista aprovada, copia, confere a abertura e liga ao card."""
    store, cfg = tasks.store, tasks.cfg
    with store.lock():
        docs = doc_links._open(root)
        folders, names = _folders(docs.root), {item["id"]: item["nome"] for item in subjects.listing(store)}
        if subject and subject not in folders:
            raise ValueError("Não achei a pasta %s no Docs; use uma destas: %s" % (subject, ", ".join(folders)))
        index, used = tree.index_of(store.list()), _subject_documents(store)
        taken, going, look, staying, done = {name.casefold() for name in docs.files}, [], [], [], []
        for data in _cards(store, references):
            linked = {link["anexo"]: link["pagina"] for link in data.get(doc_links.FIELD, []) if link.get("anexo")}
            folder = subject or folder_of(data, index, names, folders)
            for item in data["anexos"]:
                row = _row(data, item)
                if (page := docs.follow(linked.get(item["id"], ""))) in docs.files:
                    done.append(dict(row, destino=page))
                    continue
                reason, raw = _in_use(data, item, used), None
                if not reason and item["local"] and not confidential:
                    reason = "é confidencial; só vai com o ok da pessoa e --confidenciais"
                if not reason and not data.get("numero"):
                    reason = "o card não tem número; rode task numerar"
                if not reason and not folder:
                    reason = "o assunto do card não tem pasta no Docs; informe --assunto"
                if not reason:
                    try:
                        raw = materials.read_attachment(store, cfg, data["id"], item["id"])[1]
                        reason = broken(item["nome"], raw)
                        reason = reason and "não abre: " + reason
                    except (KeyError, ValueError) as error:
                        reason = str(error).strip("'\"") + ("; está em " + item["maquina"] if item.get("maquina") else "")
                doubt, sure = secret(item["nome"], raw, store.terms) if not reason else (None, False)
                if reason or sure:
                    staying.append(dict(row, motivo=reason or doubt))
                    continue
                row["destino"] = _destination(data, item, folder, taken)
                if yabook_docs.git(docs.root, "check-ignore", "--", row["destino"], check=False).strip():
                    staying.append(dict(row, motivo="o .gitignore do Docs deixa este arquivo fora do envio"))
                    continue
                if doubt and not _seen(seen, item["id"]):
                    look.append(dict(row, motivo=doubt))
                else:
                    going.append(dict(row, _card=data["id"], _anexo=item["id"], **(dict(conferido=doubt) if doubt else {})))
        expected = _digest([str(docs.root), going])
        public = [{key: value for key, value in row.items() if key[0] != "_"} for row in going]
        result = dict(copiar=public, precisam_de_voce=look, ficam=staying, ja_no_docs=done)
        if not apply:
            return dict(result, gravado=False, approval_hash=expected,
                        aviso="Nada foi copiado. Mostre a lista à pessoa. O que está em precisam_de_voce só vai depois de ela "
                              "abrir o arquivo e liberar, com --conferi <chave>.")
        if approval_hash != expected:
            raise ValueError("Mostre a lista à pessoa e aplique com o --approval-hash dela; a lista mudou ou não foi aprovada")
        copied, failed = [], []
        for row, shown in zip(going, public):
            try:
                raw = materials.read_attachment(store, cfg, row["_card"], row["_anexo"])[1]
                notice = place(tasks, docs, row["_card"], row["nome"], row["destino"], raw, row["_anexo"])
                copied.append(dict(shown, aviso=notice) if notice else shown)
            except (OSError, KeyError, ValueError) as error:
                failed.append(dict(shown, motivo=str(error).strip("'\"")))
        return dict(result, copiar=[], copiados=copied, falharam=failed, gravado=bool(copied),
                    aviso="Os anexos continuam nos cards. Depois do commit e do push do Docs, rode documento retirar.")


def _published(root):
    """(leitor das páginas como estão no remoto agora, motivo de não dar para conferir). Commit local não vale como envio."""
    from .card_docs import _git, _reason  # card_docs importa este módulo
    git = _git(root)
    branch = git("symbolic-ref", "-q", "HEAD").stdout.strip()
    remote, _, ref = git("for-each-ref", "--format=%(upstream:remotename) %(upstream:remoteref)", branch or "-").stdout.strip().partition(" ")
    if not ref or remote == ".":
        return None, "a cópia ainda não foi enviada: a branch do Docs não acompanha um repositório remoto; faça o push do Docs"
    if (fetched := git("fetch", "-q", remote, ref)).returncode:
        return None, "não deu para conferir a cópia no remoto (%s)" % _reason(fetched)

    def read(page):
        result = subprocess.run(["git", "show", "@{upstream}:" + page], cwd=root, capture_output=True)
        return result.stdout if result.returncode == 0 else None
    return read, None


def _same(name, original, copy):
    """A página ganhou a marca do card e pode ter crescido; nela, vale não ter perdido nenhuma linha."""
    kind = Path(name).suffix.lower()
    if kind == ".md":
        lines = lambda raw: Counter(filter(None, map(str.strip, (_decode(raw) or "").splitlines())))
        return not lines(original) - lines(copy)
    if kind in TEXT:  # o Git pode trocar a quebra de linha
        original, copy = original.replace(b"\r\n", b"\n"), copy.replace(b"\r\n", b"\n")
    return original == copy


def withdraw(tasks, root, references=(), *, seen=(), apply=False, approval_hash=None):
    """Tira do card, com o ok da pessoa, o anexo cuja cópia publicada no Docs abre e confere."""
    store, cfg = tasks.store, tasks.cfg
    published, unavailable = _published(root)  # vai à rede: fora da trava, para não prender o Tasks
    with store.lock():
        docs, used, ready, staying = doc_links._open(root), _subject_documents(store), [], []
        for data in _cards(store, references):
            linked = {link["anexo"]: link["pagina"] for link in data.get(doc_links.FIELD, []) if link.get("anexo")}
            covered = {document["anexo"] for document in data.get(general_docs.FIELD, [])}
            for item in data["anexos"]:
                if item["id"] not in linked:
                    continue
                row = dict(_row(data, item), destino=docs.follow(linked[item["id"]]))
                reason, copy_ = _in_use(data, item, used), published(row["destino"]) if published else None
                # A chave e a aprovação valem para este anexo e esta versão da cópia: mudou, a pessoa confere de novo.
                version = _digest([item["id"], hashlib.sha256(copy_ or b"").hexdigest()])
                row["chave"] = version[:12]
                if not reason and item["id"] in covered:
                    reason = "tem documento geral no card, que sairia junto e não está no Docs"
                if not reason and row["destino"] not in docs.files:
                    reason = "a cópia não está mais nesta pasta do Docs"
                if not reason and copy_ is None:
                    reason = unavailable or "a cópia ainda não foi enviada: faça o commit e o push do Docs"
                if not reason and broken(item["nome"], copy_):
                    reason = "a cópia não abre: " + broken(item["nome"], copy_)
                if not reason:
                    try:
                        original = materials.read_attachment(store, cfg, data["id"], item["id"])[1]
                        if not _same(item["nome"], original, copy_) and not _seen(seen, version):
                            reason = "a cópia mudou no Docs; compare e libere com --conferi " + row["chave"]
                    except (KeyError, ValueError) as error:
                        reason = str(error).strip("'\"")
                if reason:
                    staying.append(dict(row, motivo=reason))
                    continue
                ready.append((data["id"], item["id"], row, version))
        rows, expected = [row for _, _, row, _ in ready], _digest([str(docs.root), ready])
        if not apply:
            return dict(retirar=rows, ficam=staying, gravado=False, approval_hash=expected,
                        aviso="Nada saiu dos cards. Mostre a lista à pessoa antes de aplicar.")
        if approval_hash != expected:
            raise ValueError("Mostre a lista à pessoa e aplique com o --approval-hash dela; a lista mudou ou não foi aprovada")
        for identifier in dict.fromkeys(card for card, _, _, _ in ready):
            mine = [(key, row) for card, key, row, _ in ready if card == identifier]
            tasks.update_materials(identifier, uploads=[dict(acao="excluir", id=key) for key, _ in mine])
            tasks.edit(identifier, append="Anexos passados para o Docs: %s." % ", ".join(row["destino"] for _, row in mine))
        return dict(retirados=rows, ficam=staying, gravado=bool(rows))
