"""Painel Mapa (#1157): a lista do que os agentes mostraram, o conteúdo de um item e as marcas da pessoa.

O conteúdo sai só por id gravado, nunca por caminho. HTML e SVG de agente não são confiáveis: vão com `sandbox`, que
dá a eles uma origem própria, e sem rede. `<img>` e `<iframe>` não mandam o token da página: a lista, que o exige, dá a
cada item um endereço assinado, que abre só aquele arquivo e vence. O texto vai como texto puro: quem o formata é a tela.
"""
import contextlib
import datetime
import functools
import hashlib
import hmac
import html
import os
import re
import socket
import struct
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

from chat_title import plain_title

from . import shown, tree
from .company import Company, require_terms
from .precommit_hook import unread as terms_unread

PORT_WAIT = 0.3
MAX_FILE = 30 * 1024 * 1024
VALID = 3600  # o endereço assinado vale de uma a duas horas e só muda a cada hora: atualizar a lista não recarrega a obra
MIMES = {".svg": "image/svg+xml", ".html": "text/html", ".htm": "text/html", ".png": "image/png", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
         ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8"}
MAX_TEXT = 512 * 1024  # do texto, só o começo vai para a tela
BEYOND = 4096  # lido além do corte só para conferir: o termo partido no fim não deixa um pedaço na tela
CHECK_TIME = 2  # segundos de conferência de textos numa leitura da lista; a tela desiste dela em 10
MAX_SCRIPT = 1024 * 1024  # do que a página não mostra (script, estilo), quanto se confere; mais que isto costuma ser biblioteca
MAX_PAGE = 2 * 1024 * 1024  # texto à vista numa página ou desenho; mais que isto não se confere, e o item não aparece
DATA = re.compile(r"(data:[\w/+.;=-]{0,100},)[\w+/=%-]+", re.I)
UNSEEN = re.compile(r"<(script|style)\b[^>]*>.*?(?:</\1\s*>|\Z)|<!--.*?(?:-->|\Z)", re.I | re.S)
SPOKEN = re.compile(r"\b(?:title|alt|aria-label|placeholder|value|content)\s*=\s*(?:\"([^\"<>]*)\"|'([^'<>]*)')", re.I)
INLINE = re.compile(r"</?(?:a|b|i|u|s|em|strong|span|mark|small|sub|sup|code|font|wbr|tspan)\b[^<>]*>", re.I)
TAG = re.compile(r"<[^<>]*>")
FENCE = re.compile(r"^[ \t>]*(?:`{3,}|~{3,})[ \t]*[\w+#.-]*[ \t]*(?:\r?\n|\Z)", re.M)
# Só no Mapa, onde a dúvida custa um item da lista; a conferência do Docs, que para o envio inteiro, não usa estas.
PASSWORD = r"(?:senhas?|password|passwd|pwd)"
LOOSE = (
    # "usuario joao" e, depois dele ou na linha de baixo, "senha tigre".
    re.compile(r"(?:^|[^\w\n])(?:usu[aá]rio|user(?:name)?|login|acesso|conta|e-?mail)\b[ \t:=]*(?!(?:e|ou|com|sem|d[aeo]|and|or|with)\b)\S{1,80}\s{1,20}\W{0,5}%s\b[ \t:=]{0,5}(?P<value>\S{4,80})[ \t]*$" % PASSWORD, re.I | re.M),
    # "A senha é tigre", até o fim da frase.
    re.compile(r"\b%s(?:[ \t]+d[aeo]s?[ \t]+[\w-]{1,40})?[ \t]+(?:é|eh|is|será)[ \t]*:?[ \t]*[\"'“‘]?(?P<value>[^\s\"'”’,;]{4,80}?)[\"'”’]?(?=[.!,;]?[ \t]*$|[.!,;][ \t])" % PASSWORD, re.I | re.M),
    # "acesso: joao / Tigre#2031".
    re.compile(r"\b(?:acessos?|login|usu[aá]rio|user(?:name)?|conta|credencia(?:l|is))[ \t]*[:=][ \t]*[^\s/|]{1,80}[ \t]*[/|][ \t]*(?P<value>(?=\S{0,80}[\d@#$%&!*^+=])[^\s/|]{4,80})(?=[\s,;.]|$)", re.I),
)
# "Senha provisória: Tigre#2031", "Password (admin) = Tigre#2031" e, só com símbolo no valor, "senha - Tigre#2031".
QUALIFIED = re.compile(r"\b%s(?:[ \t]*[(\[]|[ \t]+)[^\n:=|.,;]{1,40}?[:=][\s\"'`*_(“‘]{0,12}(?P<value>[^\s,;\"'`|<”’]{4,80})"
                       r"|\b%s[^\n:=|.,;]{0,40}?[ \t][-–—]+>?[ \t]+[\"'`*_]{0,3}(?P<dashed>(?=[^\s,;\"'`|<]{0,80}[@#$%%&!*^+=])[^\s,;\"'`|<]{4,80})" % (PASSWORD, PASSWORD), re.I)
# Coluna de tabela ou título de lista que diz "Senha": o valor vem em outra linha.
HEAD = re.compile(r"[^\n:=]{0,30}\b%s\b[^\n:=]{0,30}" % PASSWORD, re.I)
BULLET = re.compile(r"[ \t>]*(?:[-*+•–]|\d{1,3}[.)])[ \t]+(?:[^\n:=]{1,60}?[ \t]*(?:[:=/–]|-[ \t])[ \t]*)?(?P<value>\S{4,80})[ \t]*")
NAMED = re.compile(r"\w+(?:\.\w+)+|\w*(?:senha|password|passwd|pwd|token|key)\w*_\w*|\w+_\w*(?:senha|password|passwd|pwd|token|key)\w*|(?:argon|bcrypt|pbkdf|(?:var)?char)\S*", re.I)
TABLE = re.compile(r"<t[dh]\b", re.I)
# O que se diz de uma senha sem dizer qual é: "a senha é obrigatória", "a senha é gerada", "a senha é diferente".
SAID = re.compile(r"\w*(?:[aeiou]d[ao]s?|[íi]d[ao]s?|[óoáa]ri[ao]s?|[aei]nte|[áaíi]ve(?:l|is)|[ui]ta|onal|curta|longa|fraca|forte|nova|velha|antiga|secreta|cert[ao]s?|errad[ao]s?"
                  r"|(?:in)?corret[ao]s?|(?:in)?v[áa]lid[ao]s?|vazi[ao]s?|[úu]nica|outra|mesma|simples|aberta|feita|vista|required|optional|wrong|weak|strong|empty|invalid|stored|sent|hashed)", re.I)
# O que a tela tira do Markdown (`lo**ja**`) e o sinal do byte que não se lê.
MARKS = re.compile(r"[*`~\\\ufffd]|_{2,}")
LINK = re.compile(r"!?\[([^\[\]\n]*)\]\([^()\s]*\)")
CLOSED = "default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; "
END = "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
POLICIES = {"tela": "sandbox allow-scripts; " + CLOSED + "script-src 'unsafe-inline'; media-src data: blob:; " + END}
STILL = "sandbox; " + CLOSED + END  # desenho e imagem não rodam script
ID = re.compile(r"[0-9a-f]{32}")
_sizes = {}  # {caminho: (data e tamanho, medidas)}
_texts = {}  # {caminho: (data, tamanho e termos, se o conteúdo não pode aparecer, a marca do conteúdo conferido)}


def _signature(key, identifier, until):
    return hmac.new(key, ("mostras|%s|%s" % (identifier, until)).encode(), hashlib.sha256).hexdigest()[:32]


def address(key, identifier, now=None):
    """Endereço do conteúdo de um item, assinado com a chave deste servidor. Não leva o token nem serve a outra rota."""
    until = (int(time.time() if now is None else now) // VALID + 2) * VALID
    return "/api/mostras/arquivo?id=%s&ate=%d&sinal=%s" % (identifier, until, _signature(key, identifier, until))


def signed(key, query, now=None):
    until, sent = query.get("ate", ""), query.get("sinal", "")
    if not re.fullmatch(r"[0-9]{1,12}", until) or int(until) <= (time.time() if now is None else now):
        return False
    return hmac.compare_digest(_signature(key, query.get("id", ""), until).encode(), sent.encode("utf-8", "replace"))


# O que pode aparecer -------------------------------------------------------------------------------------------------
def _words(value):
    """Nome de arquivo, de pasta e endereço com as palavras separadas: `cliente_x-Tela.png` cita "cliente"."""
    text = re.sub(r"(?<=[a-zà-ÿ0-9])(?=[A-ZÀ-Ý])", " ", unquote(str(value or "")))
    return re.sub(r"[\W_]+", " ", text)


def _hidden_terms(cfg):
    """`tasks.documentos_ocultos` é escrito à mão: como na tela Documentos, o que não for texto numa lista é ignorado."""
    terms = cfg.get("documentos_ocultos")
    return tuple(term for term in terms if isinstance(term, str) and term.strip()) if isinstance(terms, list) else ()


def _unseen(char):
    """Letra que não aparece: de formato, de controle (menos quebra e tabulação) e seletor de variação."""
    kind = unicodedata.category(char)
    return kind == "Cf" or kind == "Cc" and char not in "\t\n\r\v\f\x85" or kind == "Mn" and "VARIATION SELECTOR" in unicodedata.name(char, "")


def _versions(text):
    """O texto como a pessoa o lê: sem caractere invisível nem letra de largura cheia, com e sem a formatação."""
    plain = unicodedata.normalize("NFKC", text)
    plain = plain.translate({ord(char): None for char in set(plain) if _unseen(char)})
    return dict.fromkeys((plain, MARKS.sub("", LINK.sub(r"\1", plain))))


def _forms(text):
    """O que se confere: também sem trocar os códigos de HTML. `&cent` vale sem o ponto e vírgula, e trocá-lo comeria o começo de "&central"."""
    text = str(text)
    versions = dict.fromkeys(version for source in dict.fromkeys((html.unescape(text), text)) for version in _versions(source))
    return [form for version in versions for form in (version, _words(version))]


@functools.lru_cache(maxsize=8)
def _restricted(kind, terms):
    return kind(dict(documentos_ocultos=[unicodedata.normalize("NFKC", term) for term in terms]))


def _matcher(terms, without=lambda texts: True):
    """Se algum dos textos tem um dos termos, pela comparação da tela Documentos: sem acento, maiúscula nem separador.
    `without`: a conta nos plugins separados, sem a parte que compara. Na dúvida, nada aparece."""
    if not terms:
        return lambda texts: False
    try:
        from .docs_screen import Restricted
    except ImportError:
        return without
    restricted = _restricted(Restricted, terms)
    return lambda texts: restricted.match(*(form for text in texts if text for form in _forms(text)))


def _company_matcher(company):
    return _matcher(company.terms, lambda texts: company.text(*texts, *map(_words, texts)))


def cites(store, cfg, texts):
    """Para a gravação: os textos que o filtro de segredo vai anular têm termo que não pode aparecer neste PC?"""
    company = Company(tree.index_of(store.view()), store.terms, cfg.get("machine"))
    unread = company.hide and bool(cfg.get("terms")) and terms_unread(store.terms)
    return unread or _matcher(_hidden_terms(cfg))(texts) or _company_matcher(company)(texts)


def _hidden(cfg, index):
    """O que `tasks.documentos_ocultos` tira neste PC."""
    match = _matcher(_hidden_terms(cfg))

    def hidden(item):
        cards = tree.chain(index.get(item.get("card")) or {}, index)
        texts = [item["fonte"], item.get("titulo"), item.get("chat"), item.get("pasta"), item.get("card"),
                 (item.get("agente") or {}).get("nome"), *(card.get(key) for card in cards for key in ("titulo", "demanda", "projeto"))]
        return match(texts)
    return hidden


def _is_text(path):
    return shown.TYPES.get(Path(path).suffix.lower()) == "texto"


def _codec(data):
    """UTF-8, UTF-16 com a marca do começo ou a codificação antiga do Windows. Um byte estragado não muda o resto do arquivo."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    text = data.decode("utf-8", "replace")
    bad = text.count("\ufffd") - data.count("\ufffd".encode())
    return "utf-8-sig" if not bad or bad <= len(re.findall(r"[^\x00-\x7f\ufffd]", text)) else "cp1252"


def _text(path):
    """(o começo do texto, se foi cortado, o que se confere: o começo e um pouco depois do corte)."""
    with path.open("rb") as stream:
        data = stream.read(MAX_TEXT + BEYOND)
    cut, codec, start = len(data) > MAX_TEXT, _codec(data), data[:MAX_TEXT]
    if cut and codec != "utf-16":  # em fim de linha; numa linha só, sem o caractere que ficou pela metade
        start = start[:start.rfind(b"\n") + 1] or re.sub(rb"[\xc0-\xff][\x80-\xbf]{0,2}\Z", b"", start)
    whole = data.decode(codec, "replace").replace("\0", "")
    return (start.decode(codec, "replace").replace("\0", "") if cut else whole), cut, whole


def _known(text):
    """Se há um formato que só existe em chave de verdade."""
    from memory_runtime.secrets_filter import KNOWN
    return any(pattern.search(text) for pattern in KNOWN)


def _strong(word):
    """Seis ou mais números, ou letra com número ou símbolo no meio, fora medida, caminho, nome de variável e de padrão. `Senha@123` conta."""
    from docs_guard import EXAMPLE, ORDINARY, TALK
    from memory_runtime.secrets_filter import _strong as strong
    word = word.strip("\"'`*_()[]“”‘’.,;:")
    return bool(re.fullmatch(r"\d{6,}", word)) or strong(word, False) and not (
        EXAMPLE.fullmatch(word) or ORDINARY.fullmatch(word) or word.casefold() in TALK or NAMED.fullmatch(word))


def _listed(text):
    """Se há senha numa coluna "Senha" (tabela ou CSV) ou na lista logo abaixo de "Senhas:"."""
    column, before = None, ""  # (separador, colunas); separador vazio é lista
    for line in text.split("\n"):
        clean, inside, before = line.strip(), "|" in before and "|" in line, line
        if not inside and len(clean) < 2000 and re.search(PASSWORD, clean, re.I):  # numa tabela, só a primeira linha é cabeçalho
            for sign in "|;\t,":
                cells = line.split(sign)
                found = [number for number, cell in enumerate(cells) if len(cells) > 1 and HEAD.fullmatch(cell.strip()) and (sign != "," or len(cell.split()) == 1)]
                if found:
                    column = sign, found
                    break
            else:
                if HEAD.fullmatch(clean.rstrip(":*_ ")):
                    column = "", []
                elif column and not column[0] and not BULLET.fullmatch(line):
                    column = None
        if not column:
            continue
        sign, numbers = column
        if not sign:
            item = BULLET.fullmatch(line)
            if item and _strong(item["value"]):
                return True
            if clean and not item and not HEAD.fullmatch(clean.rstrip(":*_ ")):
                column = None
        elif sign not in line:
            column = None
        else:
            cells = line.split(sign)
            words = [cells[number].replace("/", " ").split() for number in numbers if number < len(cells)]
            if any(len(cell) < 4 and any(map(_strong, cell)) for cell in words):
                return True
    return False


def _loose(text):
    from docs_guard import EXAMPLE, _plain_password
    if any(_strong(found["value"] or found["dashed"]) for found in QUALIFIED.finditer(text)) or _listed(text):
        return True
    return any(not EXAMPLE.fullmatch(word) and not SAID.fullmatch(word) and _plain_password(word)
               for pattern in LOOSE for found in pattern.finditer(text) for word in [found["value"].strip(".*_!-()")] if len(word) > 3)


def _guarded_list(text):
    """`_listed`, que não vale nos plugins separados."""
    try:
        return _listed(text)
    except ImportError:
        return False


def _secret(text):
    """Se o conteúdo é senha ou chave, pela conferência que já segura o envio do Docs, no texto como a pessoa o lê e sem a
    linha que abre um bloco de código, e pelas formas soltas daqui."""
    try:
        from docs_guard import _secret as found
    except ImportError:  # plugins separados: ficam os formatos certos de chave
        return _known(text)
    return any(found(version) or _loose(version) for version in dict.fromkeys(FENCE.sub("", form) for form in _versions(html.unescape(text))))


@functools.lru_cache(maxsize=2048)
def secret(text):
    """A mesma conferência, para título e nome de chat."""
    return _secret(text)


def _page_parts(data):
    """(o texto à vista, o arquivo quase todo) de uma página ou de um desenho. O segundo não leva as figuras embutidas e serve
    para procurar termo e formato certo de chave: num script, a conferência de senha acharia código comum."""
    whole = DATA.sub(r"\1", data.decode(_codec(data), "replace").replace("\0", ""))
    page = UNSEEN.sub("\n", whole)
    said = "\n".join(first or second for first, second in SPOKEN.findall(page))
    # Com e sem espaço no lugar da formatação: `lo<b>ja</b>` é uma palavra; `<tspan>loja</tspan><tspan>azul</tspan>`, duas.
    views = dict.fromkeys(TAG.sub("\n", INLINE.sub(gap, page)) for gap in ("", " "))
    return re.sub(r"[ \t]*\n\s*", "\n", "\n".join((*views, said))), whole


def _rows(data):
    """As tabelas de uma página, uma linha do texto por linha da tabela e as colunas separadas por "|"."""
    page = UNSEEN.sub(" ", data.decode(_codec(data), "replace").replace("\0", ""))
    if not TABLE.search(page):
        return ""
    lines = re.sub(r"<table\b[^<>]*>", "\n.\n", re.sub(r"\s+", " ", page), flags=re.I)  # a linha do meio separa uma tabela da outra
    lines = re.sub(r"<tr\b[^<>]*>|</t(?:r|able)\s*>", "\n", lines, flags=re.I)
    lines = TAG.sub("", re.sub(r"<t[dh]\b[^<>]*>", "|", lines, flags=re.I))
    return html.unescape(re.sub(r"\n\s+", "\n", lines))


def _is_page(path):
    return Path(path).suffix.lower() in (".svg", ".html", ".htm")


def _refusal(cfg, company):
    """(a conta que diz se um texto não pode aparecer neste PC, a dos termos só, os termos dela)."""
    terms = _hidden_terms(cfg), company.terms
    # Numa busca só: preparar um texto grande custa mais do que procurar.
    match = _matcher(sum(terms, ()), lambda texts: bool(terms[0]) or company.text(*texts, *map(_words, texts)))
    return lambda text: match([text]) or _secret(text), match, terms


def _page_refused(data, refused, match):
    seen, whole = _page_parts(data)
    return len(seen) > MAX_PAGE or _known(whole) or refused(seen) or match([whole[:MAX_SCRIPT]]) or any(map(_guarded_list, _versions(_rows(data))))


def _content_filter(cfg, company, pending, barred):
    """Se o conteúdo do texto, da página ou do desenho pode aparecer. Relido só quando o arquivo ou os termos mudam; o que não se lê não aparece,
    nem o que não coube no tempo desta leitura: vai para `pending` e fica para a próxima. Um, pelo menos, é conferido em cada uma.
    O barrado vai para `barred`, que a lista grava: apagado o arquivo, ele não volta como "sumiu"."""
    (refused, match, terms), spent = _refusal(cfg, company), 0

    def allowed(item):
        nonlocal spent
        if not item["alvo"].startswith("arquivo|") or not (_is_text(item["fonte"]) or _is_page(item["fonte"])):
            return True
        path, key = _real(item), os.path.normcase(item["fonte"])
        if not path:
            return not (item.get("barrado") or _texts.get(key, (0, False))[1])
        try:
            stat = path.stat()
            mark, known = (stat.st_mtime_ns, stat.st_size, terms), _texts.get(key)
            if not known or known[0] != mark:
                if spent >= CHECK_TIME:
                    pending.append(item["id"])
                    return False
                started = time.monotonic()
                if _is_text(path):
                    known = mark, refused(_text(path)[2]), None
                elif stat.st_size > MAX_FILE:  # não abre: só o título e o caminho aparecem
                    known = mark, False, None
                else:
                    data = path.read_bytes()
                    known = mark, _page_refused(data, refused, match), hashlib.sha256(data).digest()
                _texts[key] = known
                spent += time.monotonic() - started
        except OSError:
            return False
        if known[1] and not item.get("barrado"):
            barred.append(item["id"])
        return not known[1]
    return allowed


def _allowed(store, cfg, pending, barred):
    """Regra da empresa: fora do PC do trabalho, sai o que a cita no link, no título, no caminho ou no card. Na dúvida, sai.
    Em qualquer PC, sai o que `tasks.documentos_ocultos` esconde."""
    company = Company(tree.index_of(store.view()), store.terms, cfg.get("machine"))
    hidden, readable, cited = _hidden(cfg, company.index), _content_filter(cfg, company, pending, barred), _company_matcher(company)
    listed = bool(cfg.get("terms"))
    unread = listed and terms_unread(store.terms)  # a lista de termos existe na configuração e não pôde ser lida

    def about(item):
        if shown.private(item) or hidden(item):
            return False
        # Nome anulado pelo filtro de segredo, ou cortado: um termo posto depois na lista não teria onde ser achado.
        if item.get("semNome") and (_hidden_terms(cfg) or company.hide and (listed or company.terms)):
            return False
        if not company.hide:
            return True
        if unread:
            return False
        texts = [item["fonte"], item.get("titulo"), item.get("chat"), item.get("pasta"), (item.get("agente") or {}).get("nome")]
        if cited(texts):
            return False
        card = item.get("card")
        if card:
            return card in company.index and not company.card(card)
        # Chat sem card, aberto fora da pasta do YABook, não dá para classificar: a regra da tela Agentes.
        folder = str(item.get("pasta") or "")
        ours = "yabook" in folder.lower() or bool(folder) and Path(folder, "skills/yabook").is_dir()
        return ours or not (listed or company.terms)
    return lambda item: about(item) and readable(item)


def visible(store, cfg, port=None, people=None, only=None, pending=None, barred=None):
    """Itens que a pessoa pode ver, dos mais novos para os mais antigos, também na conferência. `only`: o id do único que interessa.
    `pending` recebe os que faltou conferir, e `barred`, os que a conferência barrou agora."""
    boards = {shown.BOARD_PORT, cfg.get("port"), port} - {None}
    allowed, found = _allowed(store, cfg, [] if pending is None else pending, [] if barred is None else barred), []
    for item in sorted(shown.load().values(), key=lambda item: datetime.datetime.fromisoformat(item["hora"]), reverse=True):
        if (only is None or item["id"] == only) and not item.get("tirado") and item.get("porta") not in boards and allowed(item):
            item = dict(item, agente=_person(item, people or {}))
            if allowed(item):  # a frente pode ter mudado de nome depois
                found.append(item)
    return found


def _people(store):
    try:
        from . import fronts
        return fronts.identities(store)[0]
    except ImportError:  # plugins separados: vale a frente gravada
        return {}


def _find(store, cfg, identifier, port=None):
    found = next(iter(visible(store, cfg, port, _people(store), identifier)), None) if ID.fullmatch(str(identifier or "")) else None
    if not found:
        raise KeyError("Item inexistente no Mapa")
    return found


def _real(item):
    """O arquivo gravado, se ainda é ele: um atalho posto depois no lugar levaria a outro."""
    source = item["fonte"]
    try:
        if re.match(r"[\\/]{2}", source):
            return None
        path = Path(source).resolve(strict=True)
        return path if os.path.normcase(path) == os.path.normcase(source) and path.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None


# Lista ---------------------------------------------------------------------------------------------------------------
def _open_ports(ports):
    """As portas deste PC que atendem. Cada uma é testada uma vez, todas juntas, só nos endereços do próprio PC."""
    def answers(target):
        try:
            with socket.create_connection(target, timeout=PORT_WAIT):
                return target[1]
        except OSError:
            return None
    targets = [(host, port) for port in ports for host in ("127.0.0.1", "::1")]
    if not targets:
        return set()
    with ThreadPoolExecutor(min(len(targets), 64)) as pool:
        return set(pool.map(answers, targets)) - {None}


def _number(value):
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)(?:px)?\s*", value or "")
    return float(match.group(1)) if match and float(match.group(1)) else None


def _svg(data):
    """(largura, altura, menor letra) em pixels do desenho. Letra em outra unidade ou desenho com escala: não se sabe."""
    text = data.decode("utf-8", "replace")
    root = re.search(r"<svg\b[^>]*>", text, re.I)
    if not root:
        return None, None, None
    names = {name.lower(): value for name, _, value in re.findall(r"\s([\w:-]+)\s*=\s*([\"'])(.*?)\2", root.group(0), re.S)}
    box = [_number(part) for part in re.split(r"[\s,]+", names.get("viewbox", "").strip())]
    inner = tuple(box[2:]) if len(box) == 4 and box[2] and box[3] else (None, None)
    width, height = _number(names.get("width")), _number(names.get("height"))
    if inner[0] and not (width and height):  # só uma medida, ou em %, "auto", "em": vale a proporção do desenho
        width, height = (width, width * inner[1] / inner[0]) if width else (height * inner[0] / inner[1], height) if height else inner
    letters = re.findall(r"font-size\s*(?:=\s*[\"']|:)\s*([^;\"'}\s]+)", text)
    sizes = [_number(value) for value in letters]
    sure = letters and all(sizes) and width and "scale(" not in text and "matrix(" not in text and not re.search(r"[;{\s\"']font\s*:", text)
    smallest = min(sizes) * (width / inner[0] if inner[0] else 1) if sure else None
    return width and round(width), height and round(height), smallest and round(smallest, 1)


def _picture(data):
    """(largura, altura) do cabeçalho de PNG, GIF, WebP ou JPEG; nada quando não dá para saber."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", data[6:10])
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        if data[12:16] == b"VP8X":
            return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
        if data[12:16] == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
        if data[12:16] == b"VP8 ":
            width, height = struct.unpack("<HH", data[26:30])
            return width & 0x3FFF, height & 0x3FFF
    position = 2 if data[:2] == b"\xff\xd8" else len(data)
    while position + 9 < len(data) and data[position] == 0xFF:
        mark = data[position + 1]
        if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[position + 5:position + 9])
            return width, height
        position += 1 if mark == 0xFF else 2 + int.from_bytes(data[position + 2:position + 4], "big")
    return None, None


def _measures(path, kind):
    """Medidas do arquivo, relidas só quando ele muda. HTML só se mede desenhado: a tela mede ao carregar."""
    if kind not in ("imagem", "desenho"):
        return None, None, None
    try:
        stat = path.stat()
        mark, known = (stat.st_mtime_ns, stat.st_size), _sizes.get(path)
        if known and known[0] == mark:
            return known[1]
        with path.open("rb") as stream:
            data = stream.read(1024 * 1024)
        if kind == "imagem":
            found = (*_picture(data), None)
        else:
            found = _svg(data) if len(data) == stat.st_size else (*_svg(data)[:2], None)
    except (OSError, struct.error):
        return None, None, None
    _sizes[path] = mark, found
    return found


def _person(item, people):
    """{nome, cor, papel} da frente de quem mostrou, com o nome e a cor de hoje; None quando o chat não tem frente."""
    face = item.get("agente")
    if not face:
        return None
    today = people.get(item.get("referencia")) if face.get("papel") != "orquestrador" else None
    return dict(nome=(today or face).get("nome"), cor=(today or face).get("cor"), papel=face.get("papel"))


def overview(store, cfg, port=None, key=b""):
    require_terms(store, cfg)
    pending, barred = [], []
    items = visible(store, cfg, port, _people(store), pending=pending, barred=barred)
    if barred:
        with contextlib.suppress(OSError), shown.lock(0.2) as target:  # ocupado: a próxima leitura grava
            shown.append(target, [dict(acao="barrar", id=identifier) for identifier in barred])
    alive = _open_ports({item["porta"] for item in items if item.get("porta")})
    found = []
    for item in items:
        path = _real(item) if item["alvo"].startswith("arquivo|") else None
        failure = ("sumiu" if not path else None) if item["alvo"].startswith("arquivo|") else (
            "fora-do-ar" if item.get("porta") and item["porta"] not in alive else None)
        width, height, letter = _measures(path, item["tipo"]) if path else (None, None, None)
        kind = "texto" if item["alvo"].startswith("arquivo|") and _is_text(item["fonte"]) else item["tipo"]
        title, chat = (None if text and secret(text) else text for text in (item.get("titulo"), plain_title(item.get("chat")) or None))
        found.append(dict(id=item["id"], alvo=hashlib.sha256(item["alvo"].encode()).hexdigest()[:32],  # o mesmo quando o arquivo é mandado de novo
                          agente=item["agente"], hora=item["hora"], tipo=kind, titulo=title,
                          fonte=item["fonte"], largura=width, altura=height, menorLetra=letter, miniatura=None, falha=failure,
                          visto=bool(item.get("visto")), quieto=bool(item.get("quieto")), chat=chat, conversa=item.get("conversa"),
                          arquivo=address(key, item["id"]) if path and path.suffix.lower() in MIMES else None))
    return dict(entregas=found, parcial=bool(pending))


# Um item -------------------------------------------------------------------------------------------------------------
def content(store, cfg, identifier, port=None):
    """(tipo do conteúdo, bytes, cabeçalhos) do arquivo de um item gravado."""
    item = _find(store, cfg, identifier, port)
    path = _real(item) if item["alvo"].startswith("arquivo|") else None
    if not path:
        raise KeyError("O arquivo não está mais aqui" if item["alvo"].startswith("arquivo|") else "Este item não é um arquivo")
    mime = MIMES.get(path.suffix.lower())
    if not mime:
        raise ValueError("Tipo de arquivo que o Mapa não abre")
    extra = {"Content-Security-Policy": POLICIES.get(item["tipo"], STILL), "Cross-Origin-Resource-Policy": "same-origin"}
    refused, match, terms = _refusal(cfg, Company(tree.index_of(store.view()), store.terms, cfg.get("machine")))
    if _is_text(path):
        try:
            text, cut, whole = _text(path)
        except OSError as error:
            raise KeyError("O arquivo não pôde ser lido") from error
        if refused(whole):  # mudou depois da lista: confere o que vai sair
            raise KeyError("Item inexistente no Mapa")
        return mime, text.encode("utf-8", "replace"), dict(extra, **{"X-YABook-Cortado": "1"} if cut else {})
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE + 1)
    except OSError as error:
        raise KeyError("O arquivo não pôde ser lido") from error
    if len(data) > MAX_FILE:
        raise ValueError("Arquivo grande demais para o Mapa")
    if _is_page(path):  # o mesmo conteúdo que a lista conferiu não se confere de novo
        known = _texts.get(os.path.normcase(item["fonte"]))
        same = known and known[0][2] == terms and known[2] == hashlib.sha256(data).digest()
        if known[1] if same else _page_refused(data, refused, match):
            raise KeyError("Item inexistente no Mapa")
    if mime == "text/html":
        try:
            data.decode("utf-8")
            mime += "; charset=utf-8"
        except UnicodeDecodeError:  # a própria página diz a codificação
            pass
    return mime, data, extra


def handle(store, cfg, body, port=None):
    """Marca como visto ou tira da lista. O arquivo nunca é tocado."""
    if not isinstance(body, dict) or body.get("acao") not in ("visto", "tirar"):
        raise ValueError("Ação do Mapa inválida")
    item = _find(store, cfg, body.get("id"), port)
    if body["acao"] == "tirar" or not item.get("visto"):
        with shown.lock(5) as target:
            shown.append(target, [dict(acao=body["acao"], id=item["id"], em=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))])
    return dict(id=item["id"], acao=body["acao"])
