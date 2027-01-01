"""Leitura da lista de termos restritos que, na dúvida, protege. Só é carregada quando há lista na configuração.

Lista ausente, vazia, só com comentário ou ilegível nunca libera: quem quer desligar tira `tasks.terms` da configuração."""
import time

from . import precommit_hook
from .precommit_hook import UNREAD, unread

STABLE = 5  # segundos que a lista sem algum termo precisa ficar igual para valer: quem grava pode estar no meio


def _load(path):
    try:
        return precommit_hook.load_terms(path) or UNREAD
    except (OSError, ValueError):
        return UNREAD


def first(path):
    """Os termos ao abrir o Tasks. Configuração vazia é sem lista; sem leitura boa, UNREAD."""
    return _load(path) if str(path) else None


def again(path, current, shorter):
    """(termos que valem agora, leitura mais curta em observação). `shorter`: o segundo valor da chamada anterior.

    Sem leitura boa, valem os termos anteriores, e sem eles tudo conta como restrito. Termo retirado de uma lista que ainda
    tem outros só deixa de valer quando a mesma leitura se repete por `STABLE` segundos."""
    terms = _load(path)
    if not current or unread(current):
        return terms, None
    if unread(terms):
        return current, None
    if set(current) <= set(terms):
        return terms, None
    now = time.monotonic()
    if shorter is None or shorter[0] != terms:
        shorter = terms, now
    if now - shorter[1] >= STABLE:
        return terms, None
    return [*current, *(term for term in terms if term not in current)], shorter
