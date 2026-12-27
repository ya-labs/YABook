"""Conferência dos commits do Docs antes do envio pelos PCs iguais (#1012): senha, chave e termo restrito.

O filtro da memória tira tudo o que parece suspeito, porque lá a dúvida custa só uma frase. Aqui a dúvida para o
Docs inteiro; por isso, fora os formatos certos de chave, só conta um valor com cara de senha."""
import hashlib
import json
import re
import subprocess
import unicodedata
import uuid
from pathlib import Path

from memory_runtime import secrets_filter
from memory_runtime.secrets_filter import (ANY_KEY, BELOW, COMMON, DOCUMENTS, FORMATS, KNOWN, LONG, MARK, PAIRS, REVERSED,
                                           _document, _strong)
from tasks_runtime import doc_transfer
from tasks_runtime.card_docs import _reason
from tasks_runtime.store import atomic_write

# Só a linha com um destes, e a seguinte, passa pelas buscas mais lentas.
HINT = re.compile(r"senha|pass|pwd|\bpin\b|secret|segredo|token|credenc|credential|key|chave|c[oó]digo|login|sql|://|bearer|basic"
                  r"|-u |-user |\bx-|(?:entr|log|acess|conect|autentic)\w{1,4}\s", re.I)
KEYWORD = re.compile(ANY_KEY, re.I)
# O valor vem logo depois da palavra, de um sinal ou de um verbo: "senha X", "senha do banco: X", "a senha para o painel é X".
VALUE = re.compile(r"""(?:^|[:=]+>?|-+>|→|\||(?<!\w)(?:é|eh|is|será|foi|era|virou|ficou|fica|para|pra|to|com)(?!\w))"""
                   r"""[\s"'`*_:=|(“‘]*(?P<value>[^\s,;"'`|]{4,})""", re.I)
NEAR = 80
# Tem letra e número, mas não é senha: variável, medida, versão, data, nome de padrão, caminho, endereço, arquivo e e-mail.
ORDINARY = re.compile(r"\$\{.*|\$[A-Z_][A-Z0-9_]*|\$env:.*|%\w+%|\{\{.*|<.*|\*+|x{3,}|[@#%]\d+|v?\d+(?:\.\d+)+|\d+(?:[.,]\d+)?[a-zç%]{1,4}|\d+h\d+"
                      r"|(?:sha|rsa?|[eh]s|utf|oauth|aes|base|md|http|ipv|iso|tls|cp|python|node)-?\d+(?:-\d+)?|\d{4}-\d\d-\d\d\S*"
                      r"|https?://\S+|[\w.:~-]*(?:/[\w.{}-]+){2,}/?"
                      r"|[\w./\\-]*\.(?:md|py|js|ts|json|ya?ml|txt|cs|sql|html|css|sh|ps1|docx|xlsx|pdf|png)(?::\d+)?|[\w.+-]+@[\w-]+\.[\w.]+",
                      re.I)
EXAMPLE = re.compile(r"\W*(?:senhas?|password|passwd|pass|pwd|token|secret|segredo|chave|key|usu[aá]rio|user(?:name)?|x+|\.*|\**)\W*", re.I)


# "senha: tigre", "DB_PASSWORD=tigre", "senha do banco: tigre": logo depois do sinal, vale também a palavra só com letras.
PLAIN = re.compile(r"""(?:senhas?|password|passwd|passphrase|pwd)(?:\s+(?:d[aeo]s?|n[ao])\s+[\w-]+)?["'`*_]*\s*[:=]+[\s"'`*_(]*"""
                   r"""(?P<value>[^\W\d_][\w@#$%&!*^+.-]{3,})(?![\w(\[/\\.-])""", re.I)
# Começo de frase ou de código no lugar da senha.
TALK = COMMON | set("""cada campo valor texto pedir pedida pedido definida exigida alterada trocada quem onde como deve pode precisa será veja
                    usar confira conferir manter ficar fica está mínimo minimo máximo string bool boolean true false none null undefined
                    varchar self this process input""".split())
# Formatos em que os bytes não são texto. Termo curto "aparece" por acaso em qualquer imagem grande.
MEDIA = {*doc_transfer.IMAGES, *".bmp .ico .tif .tiff .avif .heic .mp3 .mp4 .m4a .ogg .wav .webm .mov .woff .woff2 .ttf .otf".split()}
# Abrem como o formato comum: com macro, modelo ou apresentação.
ALIKE = {".docm": ".docx", ".dotx": ".docx", ".dotm": ".docx", ".xlsm": ".xlsx", ".xltx": ".xlsx", ".xltm": ".xlsx",
         ".pptm": ".pptx", ".potx": ".pptx", ".potm": ".pptx", ".ppsx": ".pptx", ".ott": ".odt", ".odp": ".odt"}
READABLE = {*doc_transfer.OFFICE, ".pdf", *ALIKE}
CLOSED = set(".zip .7z .rar .gz .tgz .tar .bz2 .xz .doc .xls .ppt .xlsb .msg .rtf".split())


def _kind(name):
    return Path(name.rstrip('"')).suffix.lower()


def ask(git, *args):
    """Saída do Git; falha vira erro, e o repositório fica para a próxima rodada."""
    result = git(*args)
    if result.returncode:
        raise ValueError(_reason(result))
    return result.stdout


def _changes(diff):
    """(arquivo, linhas acrescentadas e retiradas) do diff de um commit. O contexto fica de fora: não é deste commit."""
    files, parents = [], 0
    for line in diff.split("\n"):
        if line.startswith("@@"):
            parents = len(line) - len(line.lstrip("@")) - 1  # a junção tem uma coluna por lado
        elif line.startswith("diff --"):
            name, parents = line.split(" ", 2)[2], 0
            files.append((name[:len(name) // 2] if line.startswith("diff --git") else name, []))
        elif parents and set("+-") & set(line[:parents]):
            files[-1][1].append(line[parents:])
    return [(name, "\n".join(lines)) for name, lines in files]


def _password(word, digits=True):
    word = word.strip(".:!?*_()[]\"'`“”‘’")
    return not ORDINARY.fullmatch(word) and not EXAMPLE.fullmatch(word) and _strong(word, digits)


def _plain_password(word):
    """Fora as frases, o nome de outra variável (`args.senha`, `nova_senha`) também não é senha."""
    return not (word.casefold() in TALK or ORDINARY.fullmatch(word) or KEYWORD.search(word) or re.fullmatch(r"\w+(?:\.\w+)+", word))


def _line_secret(line, after):
    if any(_password(found["value"], not key.group().lower().endswith(("token", "tokens")))
           for key in KEYWORD.finditer(line) for found in VALUE.finditer(line[key.end():key.end() + NEAR])):
        return True
    if any(_plain_password(found["value"].strip(".*_!-")) for found in PLAIN.finditer(line)):
        return True
    if KEYWORD.search(line) and any(re.fullmatch(r"[\w+=]+", found.group()) for found in LONG.finditer(line)):
        return True
    if any(_password(found["value"]) for pattern in (BELOW, REVERSED) for found in pattern.finditer(line + "\n" + after)):
        return True
    _, address, user, header, _ = FORMATS[len(KNOWN):]
    return (any(not EXAMPLE.fullmatch(re.split("[:/]", found.group(name))[-1]) for pattern, name in ((address, 0), (user, 0), (PAIRS[0], "value"))
                for found in pattern.finditer(line))
            or any(_password(found.group(name)) for pattern, name in ((header, 0), (PAIRS[2], "value")) for found in pattern.finditer(line))
            or any(not EXAMPLE.fullmatch(found["value"] or found["other"]) for found in PAIRS[1].finditer(line)))


def _binary(text):
    """Conteúdo que não é texto. O UTF-16 também tem byte nulo, mas quase tudo nele se lê."""
    plain = text.replace("\0", "")
    return "\0" in text and sum(char == "\ufffd" or char < " " and char not in "\t\r\n" for char in plain) * 3 > len(plain)


def _secret(text):
    """Se o texto parece ter senha ou chave. No que não é texto, como imagem, só valem os formatos certos de chave."""
    plain = text.replace("\0", "")
    known = any(pattern.search(plain) for pattern in KNOWN)
    if known or _binary(text):
        return known
    if FORMATS[-1].search(plain) or any(_document(found) == MARK for pattern in DOCUMENTS for found in pattern.finditer(plain)):
        return True
    lines = [line for line in plain.split("\n") if line.strip()]
    return any(HINT.search(line) and _line_secret(line, after) for line, after in zip(lines, [*lines[1:], ""]))


# A letra vale com e sem acento, e com o sinal que sobra no lugar dela quando o arquivo é cp1252.
LETTERS = {letter: "[%s%s\ufffd]" % (letter, forms) for letter, forms in dict(
    a="àáâãä", e="èéêë", i="ìíîï", o="òóôõö", u="ùúûü", c="ç", n="ñ").items()}


def _term_patterns(terms):
    """Buscas dos termos colados em outra palavra: `termo_x`, `TermoCliente`, `cliente@termo.com`.

    Termo curto pede limite de palavra ou troca de maiúscula, para não aparecer dentro de palavra comum."""
    patterns = []
    for term in terms or ():
        plain = "".join(char for char in unicodedata.normalize("NFD", term.casefold()) if not unicodedata.combining(char))
        words = [word for word in re.split(r"[\W_]+", plain) if word]
        body = r"[\W_]{0,3}".join("".join(LETTERS.get(char, re.escape(char)) + "[\u0300-\u036f]*" for char in word) for word in words)
        body = "(?i:%s)" % (body or re.escape(term))
        if len("".join(words)) < 6:
            body = r"(?:(?<![^\W\d_])|(?<=[a-zà-ÿ])(?=[A-Z]))%s(?:(?![^\W\d_])|(?<=[a-zà-ÿ])(?=[A-Z])|(?=[A-Z][a-z]))" % body
        patterns.append(re.compile(body))
    return patterns


def _opens(name, text):
    """Se é preciso abrir o arquivo, porque as linhas mudadas não dizem o que há nele."""
    return _kind(name) in READABLE | CLOSED or _kind(name) not in MEDIA and _binary(text)


def _inside(name, raw):
    """(texto do arquivo, motivo quando ele não pôde ser conferido)."""
    kind = _kind(name)
    if kind not in READABLE:
        return "", "arquivo não conferido"
    name = "arquivo" + ALIKE.get(kind, kind)
    if doc_transfer.broken(name, raw):
        return "", "arquivo que não deu para abrir"
    text = doc_transfer._text(name, raw)[0]
    return text, "PDF não conferido" if kind == ".pdf" and not text.strip() else ""  # falta o pdftotext, ou é só imagem


def _blobs(git, commit, files):
    """(caminho, bytes) dos arquivos do commit que só dá para conferir abrindo."""
    if not any(_opens(name, text) for name, text in files):
        return []
    names = ask(git, "diff-tree", "--root", "-r", "-c", "--no-commit-id", "--no-renames", "--name-only", "-z", commit).split("\0")
    root, blobs = ask(git, "rev-parse", "--show-toplevel").strip(), []
    names = [name for name in names if name]
    texts = [text for _, text in files] if len(files) == len(names) else [None] * len(names)  # None: só o arquivo inteiro diz
    for name, text in zip(names, texts):
        if text is None or _opens(name, text):
            blob = subprocess.run(["git", "cat-file", "blob", commit + ":" + name], cwd=root, capture_output=True, timeout=60)
            if not blob.returncode and _opens(name, text or blob.stdout.decode("utf-8", "replace")):  # falha é arquivo apagado neste commit
                blobs.append((name, blob.stdout))
    return blobs


def _reasons(message, author, files, blobs, patterns):
    """Motivos para não enviar um commit. `files` traz as linhas mudadas e `blobs` os arquivos que é preciso abrir."""
    restricted = lambda text: any(pattern.search(text.replace("\0", "")) for pattern in patterns)
    texts, closed, opaque = [message, *(name for name, _ in files)], set(), []
    for name, raw in blobs:
        text, reason = _inside(name, raw)
        texts.append(text)
        closed.add(reason)
    for name, text in files:
        (opaque if _kind(name) in MEDIA | READABLE | CLOSED or _binary(text) else texts).append(text)
    known = any(pattern.search(text.replace("\0", "")) for pattern in KNOWN for text in opaque)
    found = {"possível senha ou chave": known or any(map(_secret, texts)), "termo restrito": restricted("\n".join(texts)),
             "termo restrito no autor": restricted(author)}
    return [reason for reason, held in found.items() if held] + sorted(closed - {""}, reverse=True)


class Checked:
    """Resultado de cada commit já conferido e os que a pessoa liberou, na pasta `.git` do Docs: nada disso é enviado."""

    def __init__(self, git, root, terms):
        self.path = Path(root) / ask(git, "rev-parse", "--git-path", "yabook-conferidos.json").strip()
        rules = b"".join(Path(name).read_bytes() for name in (__file__, secrets_filter.__file__, doc_transfer.__file__)) + "\n".join(terms or ()).encode()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            data = {}
        self.rules, self.released = hashlib.sha256(rules).hexdigest(), data.get("liberados", [])
        self.found = data.get("commits", {}) if data.get("regras") == self.rules else {}  # regra ou lista nova: confere de novo

    def save(self):
        atomic_write(self.path, json.dumps(dict(regras=self.rules, commits=self.found, liberados=self.released)) + "\n")


def _check(git, commits, terms):
    """Motivo de cada commit para não ser enviado, ou vazio. O valor achado nunca aparece."""
    mark, reasons, patterns = uuid.uuid4().hex, {}, _term_patterns(terms)
    shown = ask(git, "log", "--no-walk=unsorted", "-p", "-c", "-U0", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                "--no-show-signature", "--src-prefix=a/", "--dst-prefix=b/", "--format=%s%%H%%n%%an %%ae %%cn %%ce%%n%%B%s" % (mark, mark), *commits).split(mark)[1:]
    for about, diff in zip(shown[::2], shown[1::2]):
        commit, author, message = about.split("\n", 2)
        files = _changes(diff)
        reasons[commit] = "; ".join(_reasons(message, author, files, _blobs(git, commit, files), patterns))
    return reasons


def leak(git, span, terms, checked=None):
    """Motivo para não enviar estes commits, ou vazio."""
    commits = ask(git, "rev-list", "--reverse", span).split()
    found = dict(checked.found) if checked else {}
    new = [commit for commit in commits if commit not in found]
    for start in range(0, len(new), 50):
        found.update(_check(git, new[start:start + 50], terms))
    if checked:
        checked.found = {commit: found[commit] for commit in commits if commit in found}
    if any(commit not in found for commit in commits):
        return "não deu para conferir todos os commits"
    held = [commit for commit in commits if found[commit] and not (checked and commit in checked.released)]
    return "%s no commit %s" % (found[held[0]], held[0][:10]) if held else ""
