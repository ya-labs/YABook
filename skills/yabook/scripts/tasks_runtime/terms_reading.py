"""Leitura da lista de termos restritos que, na dúvida, protege. Só é carregada quando há lista na configuração."""
import os
import time

from . import precommit_hook
from .precommit_hook import UNREAD, unread

STABLE = 5  # segundos que um arquivo mais curto precisa ficar igual para valer: quem grava pode estar no meio


def first(path):
    """Os termos ao abrir o Tasks. Sem o arquivo, None; ilegível ou esvaziado agora há pouco, UNREAD."""
    try:
        terms = precommit_hook.load_terms(path)
        return UNREAD if terms == [] and abs(time.time() - os.path.getmtime(path)) < STABLE else terms
    except (OSError, ValueError):
        return UNREAD


def again(path, current, shorter):
    """(termos que valem agora, leitura mais curta em observação). `shorter`: o segundo valor da chamada anterior.

    Sem leitura boa, valem os termos anteriores, e sem eles tudo conta como restrito. Termo que saiu do arquivo só deixa de
    valer quando a mesma leitura se repete por `STABLE` segundos."""
    try:
        terms = precommit_hook.load_terms(path)
    except (OSError, ValueError):
        terms = None
    unknown = unread(current)
    kept = [] if unknown else current
    if terms is None:
        return UNREAD if unknown else kept, None
    if not set(kept) - set(terms) and (terms or not unknown):
        return terms, None
    now = time.monotonic()
    if shorter is None or shorter[0] != terms:
        shorter = terms, now
    if now - shorter[1] >= STABLE:
        return terms, None
    return UNREAD if unknown and not terms else [*kept, *(term for term in terms if term not in kept)], shorter
