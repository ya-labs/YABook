"""Se a revisão liberou ou barrou o PR, pela linha fixa que o revisor escreve no fim do relatório (#1282):

    VEREDITO: passou | PR 1278 | commit <40 hexadecimais> | barram 0

Leitura estrita: a linha é a última da entrega, sozinha, sem marcação e fora de bloco de código e de citação. O texto livre
nunca decide, e na dúvida não há veredito. Daqui saem só o resultado, números e identificadores.

Vale o fim do turno: a linha tem de estar na última entrega ao chat pai (SubagentHandback) ou, sem entrega, na última mensagem.
A mensagem depois da entrega é só encerramento, que o chat pai não recebe: não traz a linha que faltou nem anula a que veio. Se
antes dela o revisor voltou a trabalhar, a linha da entrega só vale repetida.
"""
import re

from . import helper_card

FIELDS = ("resultado", "barram", "pr_revisado", "commit_revisado")
VOID = dict.fromkeys(FIELDS)

_LINE = re.compile(r"VEREDITO: (passou|barrou) \| PR ([1-9][0-9]{0,8}) \| commit ([0-9a-f]{40}) \| barram (0|[1-9][0-9]{0,3})")
_TRIED = re.compile(r"\W*VEREDITO\b")
_FENCE = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)?(`{3,}(?!.*`)|~{3,})(.*)")
_ISSUE = re.compile(r"\bissues?\s+[\w.-]+/[\w.-]+#\d+", re.I)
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


def _refs(text):
    """([(repositório, número)] escritos, números que o texto chama de PR). O que ele chama de issue fica de fora."""
    text = helper_card._URL.sub(lambda match: " " if "/issues/" in match[0].lower() else match[0], text)
    return helper_card._keys(_ISSUE.sub(" ", text)), _pulls(text)


def place(title, request, before, seen, first):
    """Repositório que segue para o próximo turno, e anota em `seen` os de cada número citado: {número: repositórios}. `before` é o
    que valia, e o do PR citado só pelo número. O PR de outro repositório pode ser só comparação: None, não dá para saber. Ele só
    vale para os próximos no primeiro turno em pasta sem repositório. `dono/repo#n` sem dizer que é PR não troca o repositório."""
    keys, pulls = _refs(title + "\n" + request)
    for number in pulls - {number for _, number in keys}:
        seen.setdefault(number, {before})
    for owner, number in keys:
        seen.setdefault(number, set()).update({owner} if number in pulls else {owner, before})
    cited = {owner for owner, number in keys if number in pulls}
    if before or not first or pulls - {number for _, number in keys}:
        cited.add(before)
    return before if not cited else cited.pop() if len(cited) == 1 else None


def read(deliveries, title, request, before, seen):
    """Os `FIELDS` do turno; None quando nenhuma entrega traz a linha, e `VOID` quando ela veio mas não vale: fora do fim do
    turno, linhas diferentes, outra tentativa torta, incoerência ou PR e commit que não são os do pedido. `deliveries`, em
    ordem: (foi ao chat pai?, texto), ou None no lugar da resposta quando ele voltou a trabalhar. `before` e
    `seen`: o repositório que vale e os já citados com cada número (`place`), para o turno que não escreve o do PR."""
    found, valid, ended, handed = set(), True, False, False  # `ended`: o fim do turno, até aqui, traz a linha
    given = True  # a última entrega ao chat pai, se houve, traz a linha
    for origin, text in deliveries:
        lines, here = list(_own(text)), False
        last = len(text.replace("\r\n", "\n").rstrip().split("\n")) - 1
        for index, line in enumerate(lines):
            if match := _LINE.fullmatch(line):
                found.add(match.groups())
                here = True
                valid = valid and index == last
            elif _TRIED.match(line):
                valid = False
        if here or origin is not False or not handed:
            ended = here
        given = here if origin else given
        handed = origin or handed and origin is False
    if not found:
        return None
    result, number, commit, blocking = next(iter(found))
    asked = set(helper_card._SHA.findall(request))
    if not valid or not ended or not given or len(found) > 1 or (result == "passou") != (blocking == "0") or asked and commit not in asked:
        return VOID
    number = int(number)
    if any(cited and number not in cited for cited in map(_pulls, (title, request))):
        return VOID
    # o repositório escrito junto do número vence o que já valia
    places = {owner for owner, cited in _refs(title + "\n" + request)[0] if cited == number}
    if len(places) > 1:
        return VOID
    places = places or seen.get(number) or {before}
    owner = next(iter(places)) if len(places) == 1 else None
    return dict(resultado=result, barram=int(blocking), pr_revisado="%s#%d" % (owner or "", number), commit_revisado=commit)
