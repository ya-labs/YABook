"""Tira senhas, chaves e acessos de uma conversa antes de ela ir para o modelo e da lição antes de gravar (#968).

Na dúvida, tira: uma frase comum mascarada custa uma lição; uma senha gravada custa muito mais."""
import re

from .core import SECRET

MARK = "[acesso]"
MARKS = (MARK, "[senha]")
HIDDEN = "[fala retirada: parecia ter senha ou acesso]"
# `{0,40}` em vez de `*`: uma linha longa de sublinhados deixava a busca lenta a ponto de parar a passada.
_CORE = (r"\w{0,40}(?:senha|password|passwd|passphrase|secret|credencia[li]s?|credential)\w{0,40}|\w{0,40}token|segredo|pwd|pin|pass(?:code)?"
         r"|\w{0,40}(?:api|access|private)[ _-]?key|chaves? (?:de |da |do )?(?:api|acesso|secreta|privada|ssh|pix|licen[cç]a|seguran[cç]a)"
         r"|c[oó]digo (?:de |do )?(?:acesso|verifica[cç][aã]o|seguran[cç]a|confirma[cç][aã]o|autentica[cç][aã]o)")
KEY = r"(?<![^\W_])(?:%s)(?![^\W_])" % _CORE
ANY_KEY = r"(?<![^\W_])(?:%s|tokens)(?![^\W_])" % _CORE
# Formatos que valem como segredo em qualquer lugar.
FORMATS = (
    re.compile(r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)", re.S),
    SECRET,
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bxox[abeoprs]-[\w-]{10,}|\bglpat-[\w-]{16,}|\bnpm_\w{20,}"
               r"|\bhf_\w{20,}|\b[spr]k_(?:live|test)_\w{10,}|\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?"),
    # Usuário e senha na mesma frase, sem dois-pontos: "entra com user root / senha tigre".
    re.compile(r"\b(?:login|usu[aá]rio|user(?:name)?)\b[^\n]{0,60}\b(?:senha|password)\s+\S{4,}", re.I),
    re.compile(r"(?<=://)[^\s/@:]*:[^\s/@]+(?=@)"),
    re.compile(r"(?<=\s-u )[^\s:]+:\S+|(?<=--user )[^\s:]+:\S+"),  # curl -u usuario:senha
    re.compile(r"(?<=bearer )[\w.~+/=-]{8,}|(?<=basic )[A-Za-z0-9+/=]{12,}", re.I),
    re.compile(r"(?<![\w+/=-])(?=[\w+/=]*\d)(?=[\w+/=]*[a-z])(?=[\w+/=]*[A-Z])(?:[\w+=]{20,}|[\w+/=]{40,})"),
)
# Código longo pode ser chave, mas também id de conversa, commit ou nome de branch: sai ele, e a fala fica.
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
        self._keep(match.group("value"))
        start, end = (match.start("value") - match.start(), match.end("value") - match.start())
        return match.group()[:start] + MARK + match.group()[end:]

    def mask(self, text):
        for pattern in (*FORMATS, LONG):
            text = pattern.sub(MARK, text)
        for pattern in (ASSIGNED, QUOTED, REVERSED, LOGIN):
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
