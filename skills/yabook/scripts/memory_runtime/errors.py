"""Solução gravada para um erro que se repete (#848).

Quando uma ferramenta falha, o hook guarda o trecho estável do erro (`remember_failure`). Se o agente grava
conhecimento logo depois, no mesmo projeto, o `learn` anexa esse trecho ao registro que trata dele
(`about_error`, `take_failure`, campo `errors`); na dúvida, não anexa. Numa falha seguinte, em qualquer
conversa, só o registro cujo trecho aparece no erro é entregue (`matches`). Sem trecho igual, nada é entregue: a busca por palavras do erro foi medida e descartada.
"""
import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path

FIELD = "errors"
MIN_CHARS = 20  # trecho curto casaria por acaso
MAX_CHARS = 160
MAX_PER_RECORD = 5
FAILURE_MINUTES = 30  # falha mais antiga que isso não é a que o agente acabou de resolver
FAILURES = "falhas-recentes.json"
SESSIONS = "erros-sessoes"
SESSION_DAYS = 7
CLUES = 2
ERROR_LINE = re.compile(r"error|erro|fail|falh|exception|not found|não |nao |denied|negad|refused|recus|cannot|"
                        r"can't|unable|invalid|inválid|fatal|abort|missing|ausente|timed? ?out|not support|"
                        r"unsupported|no such|does not|is not|unknown|desconhecid", re.I)
_EXIT = re.compile(r"exit code \d+", re.I)
_URL = re.compile(r"\b\w+://\S+")
_PATH = re.compile(r"(?:[a-z]:)?[\w.~@$-]*(?:[\\/][\w.~@$-]*)+", re.I)
_QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|`[^`\n]*`")
_HEX = re.compile(r"\b[0-9a-f]{7,}\b", re.I)
_NUMBER = re.compile(r"\d+")
_EDGES = " .,:;-|>*#()[]{}"
# Mensagens com muitas causas: sozinhas não identificam o erro e ligariam a solução de um caso a todos.
GENERIC = re.compile(r"no such file or directory|cannot access|command not found|permission denied|"
                     r"bash returned no output|returned no output|syntax ?error|unterminated string literal|"
                     r"perhaps you escaped the end quote|json\.?decoder|jsondecodeerror|expecting value|\bline\b|\bcolumn\b|\bchar\b|"
                     r"filenotfounderror|errno|exit code|traceback|most recent call last|not a git repository|"
                     r"or any of the parent directories|near unexpected token|is not recognized|"
                     r"o sistema não pode encontrar o (?:arquivo|caminho) especificado|os error|error|erro|fatal|"
                     r"failed|falhou|\bcan\b|\bcannot\b|modulenotfounderror|importerror|no module named")
SPECIFIC_CHARS = 12  # o que sobra do trecho sem as partes genéricas


def normalize_line(line):
    """Linha sem o que muda entre falhas: endereço, caminho, texto entre aspas, hash e número."""
    text = unicodedata.normalize("NFKC", str(line)).casefold()
    for pattern in (_URL, _QUOTED, _PATH, _HEX, _NUMBER):
        text = pattern.sub(" ", text)
    return " ".join(text.split()).strip(_EDGES)


def normalize(text):
    return "\n".join(line for line in map(normalize_line, str(text or "").splitlines()) if line)


def specific(text):
    """Trecho que diz qual é o erro, e não só que houve erro."""
    rest = re.sub(r"[^\w]+", "", GENERIC.sub(" ", text))
    return len(rest) >= SPECIFIC_CHARS


def signature(error):
    """Trecho estável do erro: a última linha que parece erro; em saída curta, a última linha."""
    lines = [line.strip() for line in str(error or "").splitlines() if line.strip()]
    lines = [line for line in lines if not _EXIT.fullmatch(line)]
    lines = [line for line in lines if not line.startswith("raise ")]  # código citado pelo traceback
    picked = [line for line in lines if ERROR_LINE.search(line)] or (lines if len(lines) <= 3 else [])
    for line in reversed(picked):
        text = normalize_line(line)[:MAX_CHARS].strip(_EDGES)
        if len(text) >= MIN_CHARS and specific(text):
            return text
    return ""


def repository_root(folder):
    """Raiz Git sem abrir processo, a mesma chave que o `learn` recebe em --workspace."""
    folder = Path(folder or ".").expanduser().resolve()
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return candidate
    return folder


def _key(folder):
    return str(repository_root(folder)).casefold()


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def remember_failure(config_dir, folder, text, now=None):
    """Guarda só o trecho do erro e a hora, por projeto; a saída completa não é gravada."""
    if not text:
        return
    path = Path(config_dir) / FAILURES
    data = _read(path)
    now = now or time.time()
    data = {key: item for key, item in data.items() if now - item.get("ts", 0) <= FAILURE_MINUTES * 60}
    data[_key(folder)] = dict(errors=text, ts=now)
    _write(path, data)


def take_failure(config_dir, folder, now=None, wanted=None):
    """Trecho da falha recente do projeto, consumido uma vez; None se não houver ou for antigo.
    wanted: condição sobre o trecho; recusado, ele continua guardado."""
    path = Path(config_dir) / FAILURES
    data = _read(path)
    item = data.pop(_key(folder), None)
    if item is None:
        return None
    now = now or time.time()
    if wanted and now - item.get("ts", 0) <= FAILURE_MINUTES * 60 and not wanted(item.get("errors") or ""):
        return None
    _write(path, data)
    return item.get("errors") if now - item.get("ts", 0) <= FAILURE_MINUTES * 60 else None


_TERM = re.compile(r"[^\W\d_][\w-]*[^\W_]")
_SUBJECT = ("title", "content", "application", "triggers", "keywords", "aliases")
# Vocabulário de qualquer mensagem de erro: em comum, não diz que o registro trata deste erro.
_COMMON = frozenset("""error errors erro erros unknown option options invalid failed failure falhou falha fatal warning
exception cannot could unable not found missing does support supported use used using try with from that this the and for
are was has have yes true false none null line file files directory command arquivo pasta comando linha inesperado
inesperada unexpected expected argument arguments argumento value valor""".split())
RELATED_TERMS = 2
# Um termo só basta quando é um código de erro escrito como tal no registro (EADDRINUSE, ERR_TOO_MANY_REDIRECTS).
_CODE = re.compile(r"\b(?:E[A-Z]{2,}[A-Z0-9_]{3,}|[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9])\b")
_BROAD_CODES = {"enoent", "eacces", "eperm", "eexist", "einval", "error", "errors", "exception"}  # muitas causas
CODE_CHARS = 7
# Termo em até 2% dos registros (no mínimo 3) identifica assunto. Na base real de 600 registros, a regra recusou os
# erros alheios dos seis registros conferidos e aceitou o do único que tratava do assunto; com 5%, um deles ainda
# casava com 7 registros.
RARE_SHARE, RARE_MIN = 0.02, 3


def _terms(text):
    from .search import STOPWORDS, fold
    return {term for term in _TERM.findall(fold(text)) if len(term) > 2} - STOPWORDS - _COMMON


def _subject(entry):
    return " ".join(" ".join(map(str, value)) if isinstance(value, list) else str(value or "")
                    for value in map(entry.get, _SUBJECT))


def about_error(entry, text, others):
    """O registro cita o trecho do erro, um código dele ou dois termos dele que são raros nos demais registros."""
    subject = _subject(entry)
    if text and text in normalize(subject):
        return True
    shared = _terms(text) & _terms(subject)
    codes = {code.casefold() for code in _CODE.findall(subject) if len(code) >= CODE_CHARS} - _BROAD_CODES
    if len(shared) < RELATED_TERMS and not shared & codes:
        return False
    limit = max(RARE_MIN, int(RARE_SHARE * len(others)))
    vocabulary = [shared & _terms(_subject(other)) for other in others]
    rare = {term for term in shared if sum(term in words for words in vocabulary) <= limit}
    return len(rare) >= RELATED_TERMS or bool(rare & codes)


def with_error(value, text):
    """Registro com o trecho acrescentado, sem repetir e com no máximo MAX_PER_RECORD."""
    current = [item for item in value.get(FIELD, []) if isinstance(item, str) and item.strip()]
    if text in current:
        return None
    return dict(value, **{FIELD: (current + [text])[-MAX_PER_RECORD:]})


def matches(entries, error, delivered=()):
    """Registros ativos cujo trecho aparece no erro, sem os já entregues na sessão."""
    text = normalize(error)
    if not text:
        return []
    found = []
    for entry in entries:
        if entry.get("collection", "records") != "records" or entry.get("id") in delivered:
            continue
        if entry.get("state", "confirmed") in ("archived", "superseded"):
            continue
        if any(isinstance(item, str) and len(item) >= MIN_CHARS and item in text for item in entry.get(FIELD, [])):
            found.append(entry)
    return found[:CLUES]


ADVICE_CHARS = 300
_WORD = re.compile(r"[^\W\d_]{4,}")


def excerpt(content, error, limit=ADVICE_CHARS):
    """Parte do conteúdo que fala do erro (#869): o registro longo não é cortado antes da solução."""
    text = " ".join(str(content or "").split())
    if len(text) <= limit:
        return text
    # Palavras inteiras, sem tirar o texto entre aspas: no registro a mensagem do erro costuma vir entre crases.
    words = set(_WORD.findall(str(error or "").casefold())) - {"exit", "code"}
    parts = re.split(r"(?<=[.;])\s+", text)
    scored = [(len(words & set(_WORD.findall(part.casefold()))), index) for index, part in enumerate(parts)]
    best, index = max(scored, key=lambda item: (item[0], -item[1])) if scored else (0, 0)
    if not best:
        return text[:limit] + "…"
    chosen = " ".join(parts[index:])
    return ("…" if index else "") + chosen[:limit] + ("…" if len(chosen) > limit else "")


def notice(found, error=""):
    lines = ["Memória YABook já resolveu este erro (confirme as condições antes de aplicar):"]
    for entry in found:
        advice = entry.get("content") or entry.get("application") or ""  # o conteúdo traz a solução
        lines.append("- %s: %s (id %s)" % (entry.get("title", ""), excerpt(advice, error), entry["id"]))
    return "\n".join(lines)


def _session_file(config_dir, session):
    folder = Path(config_dir) / SESSIONS
    path = folder / (hashlib.sha256(str(session).encode("utf-8")).hexdigest()[:24] + ".json")
    if not path.exists() and folder.is_dir():  # sessão nova limpa as antigas
        for old in folder.glob("*.json"):
            try:
                if time.time() - old.stat().st_mtime > SESSION_DAYS * 86400:
                    old.unlink()
            except OSError:
                pass
    return path


def on_failure(cfg, config_dir, event):
    """Tratador do PostToolUseFailure, comum aos plugins yabook e yabook-memoria.

    Devolve (texto, detalhes); detalhes nunca levam o texto do erro."""
    if event.get("is_interrupt"):
        return "", dict(result="interrompido")
    error = str(event.get("error") or "")
    folder = event.get("cwd") or "."
    text = signature(error)
    if text:
        remember_failure(config_dir, folder, text)
    if not cfg.get("memory_root") or not Path(cfg["memory_root"]).expanduser().is_dir():
        return "", dict(result="sem_base", trecho=bool(text))
    from .core import Vault
    path = _session_file(config_dir, event.get("session_id") or "")
    state = _read(path)
    delivered = state.get("delivered", [])
    found = matches(Vault(Path(cfg["memory_root"]).expanduser()).entries(), error, delivered)
    if not found:
        return "", dict(result="sem_registro", trecho=bool(text))
    try:
        _write(path, dict(delivered=delivered + [entry["id"] for entry in found]))
    except OSError:
        pass
    return notice(found, error), dict(result="entregue", ids=[entry["id"] for entry in found])
