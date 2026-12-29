"""O que é da empresa e não aparece fora do PC do trabalho: a regra das telas Agentes e Mapa.

Módulo leve de propósito: o `/api/estado` o usa em toda tela, e não pode carregar a tela Agentes junto.
"""
import functools

from . import tree
from .precommit_hook import find_terms

WORK_MACHINE = "trabalho"


@functools.lru_cache(maxsize=4096)
def _cites(text, terms):
    """Os mesmos títulos são conferidos a cada leitura do quadro; a resposta só muda com o texto ou com os termos."""
    return bool(find_terms(text, terms))


class Company:
    """O que é da empresa: card com demanda ou projeto na cadeia e texto que cita um código deles ou um termo restrito.

    Os nomes vêm da lista de termos restritos deste PC (`tasks.terms`): o código não cita empresa nem projeto."""

    def __init__(self, index, terms, machine):
        self.index, self.hide = index, machine != WORK_MACHINE
        codes = {str(card.get(key)) for card in index.values() for key in ("demanda", "projeto")
                 if self.hide and card.get(key) and len(str(card.get(key))) >= 4 and not tree.personal(card, index)}
        self.terms = tuple(sorted(codes | set(terms or ()))) if self.hide else ()

    def card(self, identifier):
        data = self.index.get(identifier)
        return bool(self.hide and data and (not tree.personal(data, self.index) or self.text(data.get("titulo"))))

    def text(self, *values):
        return any(value and _cites(str(value), self.terms) for value in values)


def hidden(store, cfg, tasks, fronts):
    """Ids dos cards e planos que a tela Agentes não mostraria neste PC: o Mapa esconde os mesmos."""
    company = Company(tree.index_of(tasks), store.terms, cfg.get("machine"))
    return sorted({card["id"] for front in fronts for card in front["cards"] if company.card(card["id"])}
                  | {front["id"] for front in fronts if company.text(front.get("titulo"), front.get("rotulo"))})
