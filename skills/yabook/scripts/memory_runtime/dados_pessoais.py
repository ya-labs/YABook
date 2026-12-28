"""Dado de cliente com formato fixo não entra na memória: CNPJ, CPF, e-mail e telefone do Brasil.

Só confere o que uma gravação acrescenta: registro antigo continua abrindo e pode ser corrigido. Nome não tem formato e passa."""
import re
from datetime import datetime

ADVICE = 'Descreva sem o dado, como em "um cliente de atacado"'
_START, _END = r"(?<![\w./+-])", r"(?![\w/-]|[.]\d)"
_CNPJ = re.compile(_START + r"(?:[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3}/[0-9A-Z]{4}-\d{2}|[0-9A-Z]{8}/[0-9A-Z]{4}-\d{2}"
                   r"|\d{2}[ .]?\d{3}[ .]?\d{3}[ /]?\d{4}[ -]?\d{2})" + _END)
_CPF = re.compile(_START + r"\d{3}[ .]?\d{3}[ .]?\d{3}[ -]?\d{2}" + _END)
_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-]{1,64})@((?:[a-z0-9-]{1,63}\.){1,5}[a-z]{2,24})(?![\w-])", re.I)
_DDD = r"(?:1[1-9]|2[12478]|3[1-578]|4[1-9]|5[1345]|6[1-9]|7[13-579]|8[1-9]|9[1-9])"
_PHONE = re.compile(_START + r"(?:(?:\+?55[ -]?)?(?:\(0?%s\)[ ]?|0?%s[ -])(?:9[ ]?\d{4}[ -]?\d{4}|[2-5]\d{3}-\d{4})|\+55[ ]?%s9?\d{8}"
                    r"|9[ ]?\d{4}-\d{4})" % (_DDD, _DDD, _DDD) + _END)
# Número sem cara própria só vale como telefone depois de uma palavra que diga isso.
_SAID = re.compile(r"\b(?:telefones?|tel|fones?|celular(?:es)?|whats(?:app)?|zap|ligar para|ligue para)\b[^\w\n]{0,4}(?:(?:do|da|de|é|para|cliente|contato|n[uú]mero)\W{1,3}){0,3}"
                   r"((?:\+?55[ -]?)?(?:\(?0?%s\)?[ -]?)?9?[ ]?\d{4}[ -]?\d{4})(?![\w/-])" % _DDD, re.I)
_YEARS = re.compile(r"(?:19|20)\d{2}[ -]?(?:19|20)\d{2}$")
_IMAGES = ("png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "txt", "js", "ts", "css", "json", "md", "py")
_RESERVED = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|exemplo\.com(?:\.br)?|example|exemplo|invalid|test|local|localhost)$", re.I)
_ROBOTS = ("git", "noreply", "no-reply", "hg", "svn")  # endereço de programa, como git@github.com e a coautoria do commit


def _digit(values, weights):
    rest = sum(value * weight for value, weight in zip(values, weights)) % 11
    return 0 if rest < 2 else 11 - rest


def _valid(code):
    """Dígitos verificadores de CPF (11) ou CNPJ (14, inclusive com letras)."""
    values = [ord(char) - 48 for char in code]
    size = len(code) - 2
    weights = list(range(size + 1, 1, -1)) if size == 9 else [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    first = _digit(values[:size], weights)
    second = _digit(values[:size] + [first], [11, *weights] if size == 9 else [6, *weights])
    return values[size:] == [first, second]


def _date(code):
    """20261228153000 é data e hora, não CNPJ."""
    try:
        return 1990 <= datetime.strptime(code, "%Y%m%d%H%M%S").year <= 2100
    except ValueError:
        return False


def _document(found):
    code = re.sub(r"[^0-9A-Z]", "", found[0])
    if len(set(code)) == 1:  # máscara de campo, como 000.000.000-00
        return None
    written = re.fullmatch(r"\w{3}\.\w{3}\.\w{3}-\d\d|\w{2}\.\w{3}\.\w{3}/\w{4}-\d\d|\w{8}/\w{4}-\d\d", found[0])
    return code if (written and any(char.isdigit() for char in code[:-2])) or _valid(code) and not _date(code) else None


def find(text):
    """{(tipo, valor sem pontuação)} dos dados achados no texto."""
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", re.sub(r"[\u00a0\u2007\u202f]", " ", text))
    result, taken = set(), text
    for kind, pattern in (("CNPJ", _CNPJ), ("CPF", _CPF)):
        for found in pattern.finditer(taken):
            if code := _document(found):
                result.add((kind, code))
                taken = taken[:found.start()] + "x" * len(found[0]) + taken[found.end():]
    for found in _EMAIL.finditer(text):
        user, domain = found[1].casefold(), found[2].casefold()
        if user not in _ROBOTS and domain != "users.noreply.github.com" and not _RESERVED.search(domain) and domain.rsplit(".", 1)[1] not in _IMAGES:
            result.add(("e-mail", user + "@" + domain))
    for number in [found[0] for found in _PHONE.finditer(taken)] + [found[1] for found in _SAID.finditer(taken)]:
        digits = re.sub(r"\D", "", number)
        if len(set(digits[-8:])) > 1 and not _YEARS.search(number.strip()):
            result.add(("telefone", digits[-8:]))
    return result


def _texts(value, path=""):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _texts(item, path + "." + str(key) if path else str(key))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _texts(item, path)


def problems(value, old=()):
    """O que `value` acrescenta em relação aos valores antigos, uma frase por dado, sem repetir o dado."""
    known = {found for entry in old for _, text in _texts(entry) for found in find(text)}
    places = {}
    for path, text in _texts(value):
        for found in find(text) - known:
            places.setdefault((found[0], path), None)
    return ["%s em %s não entra na memória. %s" % (kind, path, ADVICE) for kind, path in places]
