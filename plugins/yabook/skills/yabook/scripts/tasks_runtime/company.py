"""O que é da empresa e não aparece fora do PC do trabalho: a regra das telas Agentes e Mapa.

Módulo leve de propósito: o `/api/estado` o usa em toda tela, e não pode carregar a tela Agentes junto.
"""
import functools
import re
from pathlib import Path

from . import tree
from .precommit_hook import UNREAD, TermsUnread, hides

WORK_MACHINE = "trabalho"
BLOCKED = "bloqueado"
STAMP = re.compile(r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?")  # data não é texto: um código de quatro dígitos casaria com o ano


def require_terms(store, cfg):
    """Tela que esconderia tudo por causa da lista ilegível responde com o motivo, e não vazia."""
    if cfg.get("machine") != WORK_MACHINE and UNREAD[0] in (store.terms or ()):
        raise TermsUnread()


def local_base(cfg):
    """A pasta do complemento confidencial, quando está neste PC."""
    value = cfg.get("confidential")
    return Path(value).expanduser() if value and Path(value).expanduser().is_dir() else None


def ref_path(base, target):
    if base is None:
        return None
    base = base.resolve()
    targets = [Path(target)]
    # Algumas referências incluem o nome da própria pasta da base.
    if targets[0].parts and targets[0].parts[0] == base.name:
        targets.append(Path(*targets[0].parts[1:]))
    for relative in targets:
        candidate = base / relative
        for path in (candidate, candidate.with_name(candidate.name + ".md")):
            resolved = path.resolve()
            if base not in resolved.parents:
                continue  # inclusive links simbólicos e o fallback com .md
            if resolved.is_file():
                return resolved
    return None


def confidential_state(base, data):
    refs = [r.split(":", 1)[1] for r in data.get("refs", []) if r.startswith("confidencial:")]
    if base is not None and (base / "tarefas" / (data["id"] + ".md")).is_file() or refs and all(ref_path(base, r) for r in refs):
        return "disponivel"
    return BLOCKED if refs else None


def blocked_cards(store, cfg):
    """Ids dos cards bloqueados neste PC e das perguntas sobre eles."""
    base, tasks = local_base(cfg), [task["data"] for task in store.view()]
    found = {data["id"] for data in tasks if data.get("refs") and confidential_state(base, data) == BLOCKED}
    return found | {data["id"] for data in tasks if data.get("sobre") in found}


@functools.lru_cache(maxsize=4096)
def _cites(text, terms):
    """Os mesmos títulos são conferidos a cada leitura do quadro; a resposta só muda com o texto ou com os termos."""
    return hides(text, terms)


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


class Fixed(str):
    """Código que o programa escolhe, nunca texto lido: um termo restrito com a mesma palavra não o apaga."""


def clean(company, value):
    """(o valor sem o que é da empresa, se um texto dele próprio a citava). Item de lista que cita sai inteiro."""
    if isinstance(value, Fixed):
        return value, False
    if isinstance(value, str):
        hit = not STAMP.fullmatch(value) and company.text(value)
        return "" if hit else value, hit
    if isinstance(value, list):
        return [kept for kept, hit in (clean(company, item) for item in value) if not hit], False
    if isinstance(value, dict):
        found = {key: clean(company, item) for key, item in value.items()}
        return {key: kept for key, (kept, _) in found.items()}, any(hit for _, hit in found.values())
    return value, False


def hidden(store, cfg, tasks, fronts):
    """Ids dos cards e planos que a tela Agentes não mostraria neste PC: o Mapa esconde os mesmos."""
    company = Company(tree.index_of(tasks), store.terms, cfg.get("machine"))
    return sorted({card["id"] for front in fronts for card in front["cards"] if company.card(card["id"])}
                  | {front["id"] for front in fronts if company.text(front.get("titulo"), front.get("rotulo"))})
