"""Tira senhas, chaves e acessos de uma conversa antes de ela ir para o modelo e da lição antes de gravar (#968).

Na dúvida, tira: uma frase comum mascarada custa uma lição; uma senha gravada custa muito mais."""
import re

from .padroes import SECRET

MARK = "[acesso]"
MARKS = (MARK, "[senha]")
HIDDEN = "[fala retirada: parecia ter senha ou acesso]"
# `{0,40}` em vez de `*`: uma linha longa de sublinhados deixava a busca lenta a ponto de parar a passada.
_CORE = (r"\w{0,40}(?:senha|password|passwd|passphrase|secret|credencia[li]s?|credential)\w{0,40}|\w{0,40}token|segredo|palavra[ -]passe|pwd|pin|pass(?:code)?"
         r"|\w{0,40}(?:api|access|private)[ _-]?key|chaves? (?:de |da |do )?(?:api|acesso|secreta|privada|ssh|pix|licen[cç]a|seguran[cç]a)"
         r"|c[oó]digo (?:de |do )?(?:acesso|verifica[cç][aã]o|seguran[cç]a|confirma[cç][aã]o|autentica[cç][aã]o)")
KEY = r"(?<![^\W_])(?:%s)(?![^\W_])" % _CORE
ANY_KEY = r"(?<![^\W_])(?:%s|tokens)(?![^\W_])" % _CORE
# Formato que só existe em chave de verdade; a passagem de anexos para o Docs nunca copia (doc_transfer).
KNOWN = (
    re.compile(r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)", re.S),
    SECRET,
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bxox[abeoprs]-[\w-]{10,}|\bglpat-[\w-]{16,}|\bnpm_\w{20,}"
               r"|\bhf_\w{20,}|\b[spr]k_(?:live|test)_\w{10,}|\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?"),
)
# Formatos que valem como segredo em qualquer lugar.
FORMATS = (
    *KNOWN,
    # Usuário e senha na mesma frase, sem dois-pontos: "entra com user root / senha tigre".
    re.compile(r"\b(?:login|usu[aá]rio|user(?:name)?)\b[^\n]{0,60}\b(?:senha|password)\s+\S{4,}", re.I),
    re.compile(r"(?<=://)[^\s/@:]*:[^\s/@]+(?=@)"),
    re.compile(r"(?<=\s-u )[^\s:]+:\S+|(?<=--user )[^\s:]+:\S+"),  # curl -u usuario:senha
    re.compile(r"(?<=bearer )[\w.~+/=-]{8,}|(?<=basic )[A-Za-z0-9+/=]{12,}", re.I),
    re.compile(r"(?<![\w+/=-])(?=[\w+/=]*\d)(?=[\w+/=]*[a-z])(?=[\w+/=]*[A-Z])(?:[\w+=]{20,}|[\w+/=]{40,})"),
)
# Código longo pode ser chave, mas também id de conversa, commit ou nome de branch: sai ele, e a fala fica.
# Usuário e senha juntos, sem a palavra senha: "entra com admin/tigre", "mysql -uroot -ptigre", cabeçalho de API.
PAIRS = (
    re.compile(r"\b(?:(?:entr|log|acess|conect|autentic)(?:a|ar|e|ei|ou|o|ando|ue|uei)|login)\s+(?:\w+\s+){0,3}?(?:com|como|with|as)\s+"
               r"(?:(?:o|a|usu[aá]rio|user)\s+){0,2}(?P<value>(?:(?:adm\w*|root|user\w*|usu[aá]rio\w*|sa|sys\w*|postgres|oracle|mysql|guest"
               r"|suporte|master|operador|\w+[.@]\w[\w.@-]*|\w*\d\w*)\s?/\s?[^\s/]{4,}|[\w.@-]+\s?/\s?(?=\S*\d)(?=\S*[^\W\d_])[^\s/]{4,}))"
               r"(?=[\s,;.!?)]|$)", re.I),
    re.compile(r"\b(?:mysql|mariadb)\w*\b[^\n]{0,200}?\s-p(?P<value>[^\s-]\S{2,})|\bsshpass\s+-p\s*(?P<other>\S{3,})"),
    re.compile(r"\bx-(?:api|auth)[\w-]{0,30}[\s:=]{1,5}(?P<value>(?!\[acesso\])\S{4,})", re.I),
)
# "Senha" numa linha e o valor sozinho na seguinte, como na cópia de um painel ou gerenciador.
BELOW = re.compile(r"^[^\S\n]*(?:[^\s:]+[^\S\n]+){0,3}?" + KEY + r"(?:[^\S\n]+[^\s:]+){0,2}[^\S\n]{0,5}[:*_`]{0,5}[^\S\n]{0,5}\n\s{0,20}"
                   r"(?P<value>(?!\[acesso\])[^\s,;]{4,80})[^\S\n]*(?=\n|\Z)", re.I | re.M)
# Só os formatos em que se escreve CPF e cartão: o número seguinte (validade, telefone) não entra na conta.
DOCUMENTS = (
    re.compile(r"(?<![\w.-])\d{3}([ .]?)\d{3}\1\d{3}[ -]?\d{2}(?!\w)"),
    re.compile(r"(?<![\w.-])(?:\d{4}([ .-])\d{4}\1\d{4}\1\d{1,7}|\d{4}([ .-])\d{6}\2\d{4,5}|\d{13,19})(?!\w)"),
)
LONG = re.compile(r"(?<![\w+/=-])(?=[\w+=-]*\d)(?=[\w+=-]*[A-Za-z])[\w+=-]{32,}")
# "a senha do banco é X", "DB_PASSWORD=X", "troque a senha para X": tudo até o fim da frase.
ASSIGNED = re.compile(KEY + r"""[^\n:=]{0,60}?(?:[:=]+>?|-+>|→|(?<!\w)(?:é|eh|is|será|foi|era|virou|ficou|fica|para|pra|to)(?!\w))"""
                      r"""[\s"'`*_:=]*(?P<value>(?!\[acesso\])[^\s,;][^\n,;]{0,80}?)(?=[\n,;]|[.!?](?:\s|$)|$|(?<=.{80}))""", re.I)
# "senha (X)", "senha “X”": o que vem entre aspas ou parênteses logo depois.
QUOTED = re.compile(KEY + r"""\s+["'“‘`(](?P<value>(?!\[acesso\])[^\s"'”’`)][^\n"'”’`)]{3,80})""", re.I)
# "X é a senha", "usa X como senha".
REVERSED = re.compile(r"(?<![^\s,;:])(?P<value>[^\s,;:]{4,})\s+(?:é|eh|is|como|as)\s+(?:(?:a|o|the|minha|my|sua|nossa|nova)\s+)*" + KEY, re.I)
LOGIN = re.compile(r"(?<!\w)(?:login|usu[aá]rio|user(?:name)?|chave|acesso)[\s\"'`*_]*[:=][\s\"'`*_]*(?P<value>(?!\[acesso\])[^\s,;]{2,})", re.I)
ASKS = re.compile(KEY + r"[^\n]{0,80}\?|" + KEY + r"\W*(?:é|eh|is)?\W*$", re.I)
NEAR = 60
WORD = re.compile(r"[^\s,;\"'`()\[\]<>]{4,}")
COMMON = set("sempre quando apenas somente depois antes aquela aquele mesma mesmo outra outro nunca preciso precisa usada usado "
             "gravada gravado obrigatória obrigatório opcional diferente fraca forte segura seguro inválida válida igual porque "
             "melhor aqui agora ainda então alguma algum todas todos trocar guardar gravar pessoa projeto arquivo dentro".split())


def _strong(word, digits=True):
    """Palavra com cara de senha: letra com número ou símbolo no meio, ou só números."""
    word = word.strip(".:!?*_")
    if len(word) < 4 or word in MARKS:
        return False
    letter, digit = re.search(r"[^\W\d_]", word), re.search(r"\d", word)
    return bool(letter and digit or letter and re.search(r"[@#$%&!*^+=]", word) or digits and re.fullmatch(r"\d{4,}", word))


def _document(match):
    """CPF ou número de cartão, conferidos pelos dígitos: outro número comprido fica no texto."""
    digits = [int(char) for char in match.group() if char.isdigit()]
    if len(digits) == 11 and len(set(digits)) > 1:
        check = lambda size: sum(value * (size + 1 - index) for index, value in enumerate(digits[:size])) * 10 % 11 % 10
        found = check(9) == digits[9] and check(10) == digits[10]
    else:
        doubled = [value if index % 2 == 0 else sum(divmod(value * 2, 10)) for index, value in enumerate(reversed(digits))]
        found = 13 <= len(digits) <= 19 and digits[0] in (2, 3, 4, 5, 6) and sum(doubled) % 10 == 0
    return MARK if found else match.group()


class Filter:
    """Mascara fala por fala e guarda, só na memória do processo, os valores achados, para tirá-los do resto."""

    def __init__(self):
        self.values = set()

    def _keep(self, text):
        words = [word.strip(".:!?*_\"'`") for word in text.split()]
        for index, word in enumerate(words):
            if _strong(word) or index < 2 and len(word) >= 5 and word.casefold() not in COMMON:
                self.values.add(word)

    def _value(self, match):
        name = "value" if match.group("value") else "other"
        self._keep(match.group(name))
        start, end = (match.start(name) - match.start(), match.end(name) - match.start())
        return match.group()[:start] + MARK + match.group()[end:]

    def mask(self, text):
        for pattern in (*FORMATS, LONG):
            text = pattern.sub(MARK, text)
        for pattern in DOCUMENTS:
            text = pattern.sub(_document, text)
        for pattern in (*PAIRS, BELOW, ASSIGNED, QUOTED, REVERSED, LOGIN):
            text = pattern.sub(self._value, text)
        return self._near(text)

    def _near(self, text):
        """Palavra com cara de senha perto de "senha", "chave de acesso" e afins, na mesma linha."""
        spans = []
        for key in re.finditer(ANY_KEY, text, re.I):
            start = max(text.rfind("\n", 0, key.start()) + 1, key.start() - NEAR)
            end = min([place for place in (text.find("\n", key.end()), key.end() + NEAR) if place >= 0])
            for word in WORD.finditer(text, start):
                if word.start() >= end:
                    break
                inside = word.start() < key.end() and word.end() > key.start()
                if not inside and _strong(word.group(), digits=not key.group().lower().endswith("tokens")):
                    spans.append(word.span())
        for start, end in sorted(set(spans), reverse=True):
            self._keep(text[start:end])
            text = text[:start] + MARK + text[end:]
        return text

    def everywhere(self, text):
        for value in sorted(self.values, key=len, reverse=True):
            text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(value), MARK, text, flags=re.I)
        return text

    def clean(self, text):
        """A fala com senha ou acesso sai inteira: o que sobra em volta costuma entregar o resto."""
        kept = LONG.sub(MARK, text)
        return kept if self.mask(text) == kept else HIDDEN

    def answer(self, asked, text):
        """Resposta a "qual é a senha?" não traz a palavra senha: sai inteira, e o valor some das outras falas."""
        if not ASKS.search(asked):
            return text
        self.values.update(word for word in (word.strip(".:!?*_\"'`,;") for word in text.split()) if _strong(word))
        return HIDDEN

    def has_secret(self, text):
        return any(mark in text for mark in MARKS) or Filter().mask(text) != text or self.everywhere(text) != text
