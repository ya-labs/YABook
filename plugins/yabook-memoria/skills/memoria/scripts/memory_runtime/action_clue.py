"""Regra da memória entregue quando o agente faz a ação em que ela vale.

A busca só olha a fala da pessoa; aqui o registro declara as ações em `actions` e o casamento é exato.
Generaliza os avisos do commit (#939) e do fonte (#905), com o mesmo índice em cache.
"""
import ntpath
import re
from pathlib import Path

from .commit_clue import without_heredocs
from .file_clue import _index, _read
from .padroes import ACTIONS, REMINDERS

LIMIT = 600
RULES = 4  # por ação
INDEX = "acoes-indice-2.json"  # muda junto com o que _declared lê
_JOINED = re.compile(r"[\\`]\r?\n")
_HERE_STRING = re.compile(r"@(['\"])[ \t]*\r?\n.*?\n\1@", re.S)  # texto do PowerShell
_TOKEN = re.compile(r"""(?P<comment>(?<![^\s;&|()])\#[^\n]*)|(?P<redirect>[\d&]?>>?(?:&\d)?)|(?P<end>[;&|()\n]+)|"""
                    r"""(?P<word>(?:"(?:\\.|[^"\\])*(?:"|\Z)|'[^']*(?:'|\Z)|[^\s;&|()<>"'])+)""", re.S)
_QUOTED = re.compile(r"""'[^']*(?:'|\Z)|"((?:\\.|[^"\\])*)""", re.S)
_INNER = re.compile(r"(?<![\\`])\$\(((?:[^()]|\([^()]*\))*)")  # `$(...)` dentro de aspas duplas é comando
_PREFIX = re.compile(r"[$\w:]+=.*|rtk|proxy|sudo|env|time|command|if|then|else|do|!|\{", re.S)
_PYTHON = re.compile(r"(?:python[\d.]*|py)(?:\.exe)?", re.I)
_WRITERS = {"tee-object", "set-content", "add-content", "out-file"}
_SWITCHES = {"-append", "-force", "-nonewline", "-noclobber", "-passthru"}  # as outras opções levam valor
_GH = {("issue", "create"): "criar-issue", ("issue", "new"): "criar-issue", ("pr", "create"): "abrir-pr", ("pr", "new"): "abrir-pr"}

WRITE = REMINDERS[0]  # vale na resposta final: volta a cada turno, só a primeira frase
_INLINE = re.compile(r"""\.write_(?:text|bytes)\(|\bopen\((?:[^\n]{0,200}?,)?\s*(?:mode\s*=\s*)?['"][wax]b?\+?['"]""")
_RUNS_PYTHON = re.compile(r"\bpython[\d.]*(?:\.exe)?[\"']?\s|\bpy\s+-", re.I)  # senão é busca pelo texto
_END = re.compile(r"""(?<![\d\s])(?<!\bex)[.!?]["”*_`)]*(?=\s+["“*_`(\[]*[A-ZÀ-Ý])""")  # abreviação e número não terminam a frase
_FILE = re.compile(r"\.(?!(?:log|tmp|out|err)$)[A-Za-z]\w{0,9}$", re.I)
_GH_EDIT = {("issue", "edit"): "criar-issue", ("pr", "edit"): "abrir-pr"}


def _commands(command, inner=True):
    """(palavras, arquivos de destino) de cada comando executado; corpo de heredoc, aspas e comentário são texto."""
    text = without_heredocs(_HERE_STRING.sub("''", command), lambda opening, size: opening[3] + "\n")
    text = _JOINED.sub(" ", text)
    words, files, target = [], [], False
    for match in _TOKEN.finditer(text + "\n"):
        if match["end"]:
            if words or files:
                yield words, files
            words, files, target = [], [], False
        elif match["redirect"]:
            target = match["redirect"].endswith(">")
        elif match["word"]:
            if inner and "$(" in match["word"]:
                for quoted in _QUOTED.finditer(match["word"]):
                    for call in _INNER.findall(quoted[1] or ""):
                        yield from _commands(call, False)
            (files if target else words).append(re.sub("[\"']", "", match["word"]))
            target = False


def _without(words, *options):
    """Palavras sem as opções iniciais; as de `options` levam o valor junto."""
    while words and words[0].startswith("-"):
        words = words[2 if words[0] in options else 1:]
    return words


def _destination(words):
    """Arquivo que o comando do PowerShell grava: o da opção ou o primeiro posicional; o conteúdo não conta."""
    first = []
    while words:
        name, _, value = words[0].partition(":")
        if not name.startswith("-"):
            first, words = first or words[:1], words[1:]
            continue
        if name.casefold() in ("-path", "-literalpath", "-filepath"):
            return [value] if value else words[1:2]
        words = words[1 if value or name.casefold() in _SWITCHES else 2:]
    return first


def _full(path, folder=""):
    """Caminho inteiro para comparar; `/c/pasta` do Git Bash é `c:/pasta`."""
    return ntpath.normpath(ntpath.join(folder, re.sub(r"^/([A-Za-z])/", r"\1:/", path))).casefold()


def _document(path, folder, root):
    path, root = _full(path, folder), _full(root) + "\\"
    *parents, name = (path[len(root):] if path.startswith(root) else path).split("\\")
    if not name.endswith(".md"):
        return None
    if name in ("readme.md", "agents.md", "contributing.md"):
        return "escrever-readme"
    if re.search("plano|planejamento|semana", name):
        return "escrever-plano"
    return "escrever-doc" if {"docs", "manual"} & set(parents) else None


def actions(command, files, folder, root=""):
    """Ações da lista feitas por esta ferramenta, sem repetir e na ordem."""
    return list(dict.fromkeys(action for action, _ in targets_of(command, files, folder, root)))


def _written(name, words, targets):
    """Arquivos que o comando grava: os do redirecionamento e os dos comandos que escrevem."""
    if name in _WRITERS:
        return targets + _destination(words[1:])
    return targets + words[1:] if name == "tee" else targets


def wrote(command, files):
    """O agente gravou algum arquivo que pode citar na resposta; `.log` e temporários não contam."""
    if files or _INLINE.search(command) and _RUNS_PYTHON.search(command):
        return True
    for words, targets in _commands(command):
        while words and _PREFIX.fullmatch(words[0]):
            words = words[1:]
        name = ntpath.basename(words[0]).casefold() if words else ""
        if name == "sed" and any(re.match(r"-[A-Za-z]*i|--in-place", word) for word in words):
            return True
        if any(_FILE.search(path) for path in _written(name, words, targets)):
            return True
    return False


def targets_of(command, files, folder, root="", table=None):
    """(ação, documento gravado) de cada ação; fora de documento, o segundo é vazio. `table`: subcomandos do gh."""
    document = lambda path: (_document(path, folder, root), _full(path, folder))
    found = [document(str(path)) for path in files]
    for words, targets in _commands(command):
        while words and _PREFIX.fullmatch(words[0]) or words[1:2] == ["="]:
            words = words[2 if words[1:2] == ["="] else 1:]
        name = ntpath.basename(words[0]).casefold() if words else ""
        if name == "cd" and words[1:]:
            folder = _full(words[1], folder)
        found += [document(path) for path in _written(name, words, targets)]
        if "--help" in words or "-h" in words:
            continue
        if name in ("gh", "gh.exe"):
            group = _without(words[1:], "-R", "--repo")
            found.append(((_GH if table is None else table).get((*group[:1], *_without(group[1:], "-R", "--repo")[:1])), ""))
        if _PYTHON.fullmatch(name):
            words = _without(words[1:], "-X", "-W")
        if table is not None:
            if ntpath.basename(words[0] if words else "") == "yabook_tasks.py" and _without(words[1:], "--config")[:1] == ["edit"]:
                found.append(("criar-card", ""))
            continue
        script, args = ntpath.basename(words[0]) if words else "", _without(words[1:], "--config")
        given = {word.partition("=")[0] for word in words[1:] if word.startswith("--")}
        if script == "yabook_entregar.py" and {"--publicar", "--titulo", "--corpo"} <= given and not given & {"--pr", "--integrar"}:
            found.append(("abrir-pr", ""))
        if script == "yabook_tasks.py" and args[:2] == ["issue", "criar"] and "--ref" not in given:  # com --ref, a issue já existe
            found.append(("criar-issue", ""))
        elif script == "yabook_tasks.py" and (args[:1] in (["add"], ["capture"]) or args[:1] == ["issue"] and "--criar" in given):
            found.append(("criar-card", ""))
    return [pair for pair in dict.fromkeys(found) if pair[0]]


def redone(waiting, command, files, folder, root=""):
    """Parte de `waiting` ([ação, documento, ids]) que o agente refez depois do aviso: o mesmo documento, ou a edição
    da issue, do PR ou do card. Mostra que ele voltou lá, não que a regra foi a causa: o número do que
    foi editado não é conferido."""
    if not waiting:
        return []
    again = set(targets_of(command, files, folder, root, _GH_EDIT))
    return [item for item in waiting if (item[0], item[1]) in again]


def _declared(entry):
    """Ações e momentos que o registro declara e esta versão conhece."""
    return [name for field, known in (("actions", ACTIONS), ("remind_on", REMINDERS))
            for name in entry.get(field) or [] if name in known]


def find(root, config_dir, done, scopes, delivered):
    """Registros confirmados, do escopo e ainda não entregues, até RULES por ação."""
    index = _index(root, config_dir, INDEX, _declared)
    if not any(index.get(action) for action in done):
        return []
    from .core import scoped
    from .views import covered, on_this_machine, ordered
    found = {}
    for action in done:
        entries = [dict(_read(Path(root) / "records" / (name + ".json")), id=name, collection="records", source="own")
                   for name in index.get(action, []) if name not in found]
        found.update((entry["id"], entry) for entry in ordered(
            entry for entry in entries if entry.get("content") and entry.get("state", "confirmed") == "confirmed"
            and action in _declared(entry) and scoped(entry.get("scope") or [], scopes)
            and on_this_machine(entry) and not covered(delivered, entry, "knowledge"))[:RULES])
    return list(found.values())


def notice(found, done):
    from .views import clip
    lines = ["Memória YABook, regras desta ação (%s). Confira o que acabou de fazer e corrija se preciso:" % ", ".join(done)]
    for entry in found:
        end = " (id %s)" % entry["id"]
        lines.append(clip("- %s: %s" % (entry["title"], " ".join(entry["content"].split())), LIMIT - len(end) - 1) + end)
    return "\n".join(lines)


def reminder(found):
    """Uma linha por registro, com a primeira frase: é o que cabe repetir a cada turno."""
    from .views import clip

    def first(entry):
        text = " ".join(entry["content"].split())
        ends = (match.end() for match in _END.finditer(text))
        return text[:next((end for end in ends if text.count("[", 0, end) == text.count("]", 0, end)), None)]
    return "\n".join("Memória YABook, para a sua resposta: %s (id %s)" % (clip(first(entry), LIMIT), entry["id"])
                     for entry in found)
