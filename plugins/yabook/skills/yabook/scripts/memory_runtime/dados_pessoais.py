"""Dado de cliente com formato fixo não entra na memória: CNPJ, CPF, e-mail e telefone do Brasil.

Só confere o que uma gravação acrescenta: registro antigo continua abrindo e pode ser corrigido. Nome não tem formato e passa."""
import re
from datetime import datetime

ADVICE = 'Descreva sem o dado, como em "um cliente de atacado"'
_START, _END = r"(?<![\w./+-])", r"(?![\w/-]|[.]\d)"
# Com a pontuação completa o documento é reconhecido em qualquer lugar; sem ela, só solto no texto e com os dígitos certos.
_FULL = re.compile(r"(?:(?<!\d)\d{2}\.\d{3}\.\d{3} ?/ ?\d{4}|(?<![0-9A-Z])[0-9A-Z]{2}\.[0-9A-Z]{3}\.[0-9A-Z]{3} ?/ ?[0-9A-Z]{4}) ?- ?\d{2}(?!\d)|(?<!\d)(?<!\d\.)(?!192\.168\.)\d{3}\.\d{3}\.\d{3} ?- ?\d{2}(?![\d%])", re.I)
_LOOSE = re.compile(_START + r"(?:[0-9A-Z]{8}/[0-9A-Z]{4}-\d{2}|\d{2}[ .]?\d{3}[ .]?\d{3}[ /]?\d{4}[ -]?\d{2}|\d{3}[ .]?\d{3}[ .]?\d{3}[ -]?\d{2})" + _END)
_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-]{1,64})@((?:[a-z0-9-]{1,63}\.){1,5}([a-z]{2,24}))(?![\w-])(?!:[\w/~.])", re.I)
# O fim do endereço separa e-mail de arquivo (img@2x.pdf, main.yml) e de versão; sigla de país que também é extensão fica de fora.
_ENDINGS = set("com org net edu gov mil info biz app dev cloud online site store shop tech agro email xyz".split())
_EXTENSIONS = set("md py js ts sh cs vb rs go so gz rb pl ps db cc hs ml mk tf".split())
_RESERVED = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|exemplo\.com(?:\.br)?|example|exemplo)$", re.I)
_ROBOTS = set("git noreply no-reply hg svn root deploy postgres ubuntu www-data dependabot github-actions".split())
# usuário@servidor de um endereço ou de um comando, em que antes só vêm opções, números e caminhos.
_REMOTE = re.compile(r"://[^\s/?#@]*$|\b(?:ssh|scp|sftp|rsync|ssh-copy-id)(?:\s+(?=[-\d]|\S*[./~\\])\S+)*\s+$", re.I)
_DDD = r"(?:1[1-9]|2[12478]|3[1-578]|4[1-9]|5[1345]|6[1-9]|7[13-579]|8[1-9]|9[1-9])"
_PHONE = re.compile(_START + r"(?:(?:\+?55[ .-]?)?\(0?{d}\)[ .-]?9?[ .]?\d{{4}}[ .-]?\d{{4}}|(?:\+?55[ .-]?)?0?{d}[ /-]{{1,2}}(?:9[ .]?\d{{4}}[ .-]?\d{{4}}|[2-5]\d{{3}}-\d{{4}})"
                    r"|\+55[ .-]?{d}[ .-]?9?[ .]?\d{{4}}[ .-]?\d{{4}}|9[ ]?\d{{4}}-\d{{4}})".format(d=_DDD) + _END)
_LINK = re.compile(r"(?:wa\.me/|tel:|[?&]phone=)\+?(\d{10,13})(?!\d)", re.I)
# Número sem cara própria só vale como telefone depois de uma palavra que diga isso; fixo sem DDD, só depois de "telefone".
_SAID = re.compile(r"\b(?:telefones?|tel|fones?|celular(?:es)?|whats(?:app)?|zap|ligar|ligue)\b[^\d\n]{0,25}?"
                   r"((?:\+?55[ .-]?)?\(?0?%s\)?[ .-]?(?:9[ .]?\d{4}|[2-5]\d{3})[ .-]?\d{4}|9\d{4}[ .-]?\d{4})(?![\w/-])" % _DDD, re.I)
_SAID_HOME = re.compile(r"\b(?:telefones?|tel|fones?)\b[^\d\n]{0,25}?([2-5]\d{3}[ .-]?\d{4})(?![\w/-])", re.I)
_YEARS = re.compile(r"(?:19|20)\d{2}[ .-]?(?:19|20)\d{2}$|(?<!\d)(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])$")
_CODE = re.compile(r"\b(?:c[oó]d(?:igo)?|ref|item|lote|pedido|nota|chamado|vers[aã]o|id|linhas?|portas?|faixa|p[aá]ginas?)\W{0,3}$", re.I)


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


def _document(text, full):
    code = re.sub(r"[^0-9A-Z]", "", text.upper())
    if len(set(code)) == 1 or not any(char.isdigit() for char in code[:-2]):  # máscara de campo, como 000.000.000-00
        return None
    return code if full and code.isdigit() or _valid(code) and not _date(code) else None


def find(text):
    """{(tipo, valor sem pontuação)} dos dados achados no texto."""
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", re.sub(r"[\u00a0\u2007\u202f]", " ", text))
    result = set()
    for pattern in (_FULL, _LOOSE):  # o que já é documento não é lido de novo como telefone
        def hide(found):
            code = _document(found[0], pattern is _FULL)
            if not code:
                return found[0]
            result.add(("CNPJ" if len(code) == 14 else "CPF", code))
            return "\n" * len(found[0])
        text = pattern.sub(hide, text)
    for found in _EMAIL.finditer(text):
        user, domain, ending = found[1].casefold(), found[2].casefold(), found[3].casefold()
        real = ending in _ENDINGS or len(ending) == 2 and ending not in _EXTENSIONS
        if real and user not in _ROBOTS and domain != "users.noreply.github.com" and not _RESERVED.search(domain) \
                and not _REMOTE.search(text[max(0, found.start() - 120):found.start()]):
            result.add(("e-mail", user + "@" + domain))
    numbers = [found[0] for found in _PHONE.finditer(text) if not _CODE.search(text[max(0, found.start() - 12):found.start()])]
    numbers += [found[1] for pattern in (_SAID, _SAID_HOME, _LINK) for found in pattern.finditer(text)]
    for number in numbers:
        digits = re.sub(r"\D", "", number)
        if len(set(digits[-8:])) > 1 and not _YEARS.search(number.strip()):
            result.add(("telefone", digits[-8:]))
    return result


def _texts(value, path=""):
    """(campo, texto) de tudo o que será gravado: textos, números inteiros e nomes de campo."""
    if isinstance(value, str) or isinstance(value, int) and not isinstance(value, bool):
        yield path, str(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            name = "campo" if find(str(key)) else str(key)  # nome de campo com o dado não volta na resposta
            place = path + "." + name if path else name
            yield place, str(key)
            yield from _texts(item, place)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _texts(item, path)


def problems(value, old=()):
    """O que `value` acrescenta em relação aos valores antigos, uma frase por dado, sem repetir o dado."""
    places = {}
    for path, text in _texts(value):
        for kind, data in find(text):
            places.setdefault((kind, data), path)
    known = {found for entry in old for _, text in _texts(entry) for found in find(text)} if places else ()
    return list(dict.fromkeys("%s em %s não entra na memória. %s" % (found[0], path, ADVICE)
                              for found, path in places.items() if found not in known))
