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
from memory_runtime.secrets_filter import ANY_KEY, BELOW, FORMATS, KNOWN, LONG, PAIRS, REVERSED, _strong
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


def _line_secret(line, after):
    if any(_password(found["value"], not key.group().lower().endswith(("token", "tokens")))
           for key in KEYWORD.finditer(line) for found in VALUE.finditer(line[key.end():key.end() + NEAR])):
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


def _secret(text):
    """Se o texto parece ter senha ou chave. No que não é texto, como imagem, só valem os formatos certos de chave."""
    plain = text.replace("\0", "")
    known = any(pattern.search(plain) for pattern in KNOWN)
    if known or "\0" in text and sum(char == "\ufffd" or char < " " and char not in "\t\r\n" for char in plain) * 10 > len(plain):
        return known
    if FORMATS[-1].search(plain):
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


def _packages(git, commit, files):
    """Texto dos Word, Excel, PowerPoint, ODT e PDF do commit; None quando um deles não abre. Imagem não é lida."""
    kinds = (*doc_transfer.OFFICE, ".pdf")
    if not any(name.lower().rstrip('"').endswith(kinds) for name, _ in files):
        return ""
    names = ask(git, "diff-tree", "--root", "-r", "-c", "--no-commit-id", "--no-renames", "--name-only", "-z", commit).split("\0")
    root, texts = ask(git, "rev-parse", "--show-toplevel").strip(), []
    for name in names:
        if name.lower().endswith(kinds):
            blob = subprocess.run(["git", "cat-file", "blob", commit + ":" + name], cwd=root, capture_output=True, timeout=60)
            if blob.returncode:
                continue  # arquivo apagado neste commit
            if doc_transfer.broken(name, blob.stdout):
                return None
            texts.append(doc_transfer._text(name, blob.stdout)[0])
    return "\n".join(texts)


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
    restricted = lambda text: any(pattern.search(text.replace("\0", "")) for pattern in patterns)
    shown = ask(git, "log", "--no-walk=unsorted", "-p", "-c", "-U0", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                "--no-show-signature", "--src-prefix=a/", "--dst-prefix=b/", "--format=%s%%H%%n%%an %%ae %%cn %%ce%%n%%B%s" % (mark, mark), *commits).split(mark)[1:]
    for about, diff in zip(shown[::2], shown[1::2]):
        commit, author, message = about.split("\n", 2)
        files = _changes(diff)
        inside = _packages(git, commit, files)
        if inside is None:
            reasons[commit] = "arquivo que não deu para abrir"
            continue
        files.append(("", inside))
        if _secret(message) or any(_secret(name) or _secret(text) for name, text in files):
            reasons[commit] = "possível senha ou chave"
        elif restricted("\n".join([message, *(name + "\n" + text for name, text in files)])):
            reasons[commit] = "termo restrito"
        elif restricted(author):
            reasons[commit] = "termo restrito no autor"
        else:
            reasons[commit] = ""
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
