"""Se a revisão liberou ou barrou o PR, pela linha fixa que o revisor escreve no fim do relatório (#1282):

    VEREDITO: passou | PR 1278 | commit <40 hexadecimais> | barram 0

Leitura estrita: a linha é a última da entrega, sozinha, sem marcação e fora de bloco de código e de citação. O texto livre
nunca decide, e na dúvida não há veredito. Daqui saem só o resultado, números e identificadores.
"""
import re

from . import helper_card

FIELDS = ("resultado", "barram", "pr_revisado", "commit_revisado")
VOID = dict.fromkeys(FIELDS)

_LINE = re.compile(r"VEREDITO: (passou|barrou) \| PR ([1-9][0-9]{0,8}) \| commit ([0-9a-f]{40}) \| barram (0|[1-9][0-9]{0,3})")
_TRIED = re.compile(r"\W*VEREDITO\b")
_FENCE = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)?(`{3,}(?!.*`)|~{3,})(.*)")
_PULLS = re.compile(r"/pulls?/(\d+)|\b(?:PRs?|pull requests?)\s+((?:[\w.-]+/[\w.-]+)?#?\d+(?:\s*(?:,|/|\be\b|\band\b)\s*#?\d+\b)*)", re.I)


def _own(text):
    """As linhas do próprio revisor: sem as de bloco de código nem as de citação, que vai até a linha em branco."""
    fence, quoted = None, False
    for line in text.replace("\r\n", "\n").split("\n"):
        mark = _FENCE.fullmatch(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
            yield ""
            continue
        fence = mark[1] if mark else None
        quoted = bool(line.strip()) and (quoted or line.lstrip().startswith(">"))
        yield "" if fence or quoted else line.rstrip()


def _pulls(text):
    """Números que o texto chama de PR."""
    return {int(number) for url, listed in _PULLS.findall(text) for number in re.findall(r"(?<![\w.-])\d+\b(?!/)", url or listed)}


def read(deliveries, title, request, folder):
    """Os `FIELDS` do turno; None quando nenhuma entrega traz a linha, e `VOID` quando ela veio mas não vale: linhas diferentes,
    outra tentativa torta, incoerência ou PR e commit que não são os do pedido."""
    found, valid = set(), True
    for text in deliveries:
        lines = list(_own(text))
        last = len(text.replace("\r\n", "\n").rstrip().split("\n")) - 1
        for index, line in enumerate(lines):
            if match := _LINE.fullmatch(line):
                found.add(match.groups())
                valid = valid and index == last
            elif _TRIED.match(line):
                valid = False
    if not found:
        return None
    result, number, commit, blocking = next(iter(found))
    asked = set(helper_card._SHA.findall(request))
    if not valid or len(found) > 1 or (result == "passou") != (blocking == "0") or asked and commit not in asked:
        return VOID
    number = int(number)
    if any(cited and number not in cited for cited in map(_pulls, (title, request))):
        return VOID
    # o repositório escrito junto do número vence o da pasta da conversa
    places = {place for place, cited in helper_card._keys(title + "\n" + request) if cited == number} or {helper_card.place_of(folder)}
    if len(places) > 1:
        return VOID
    return dict(resultado=result, barram=int(blocking), pr_revisado="%s#%d" % (places.pop() or "", number), commit_revisado=commit)
