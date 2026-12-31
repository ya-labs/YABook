"""O card no pedido ao ajudante (@1369): a parte que roda antes de ele abrir, com a conversa esperando.

Por isso não importa `store`, que sozinho custa mais que todo o resto: `store` aqui é qualquer objeto com `root`."""
import contextlib
import datetime
import json
import os
import re
import time
from pathlib import Path

FOLDER = Path("local", "ajudantes")
NUMBERS = Path("local", "numeros-dos-cards.json")
GENERIC = ("general-purpose", "claude", "fork")
DEVELOPERS = ("yabook:desenvolvedor", "yabook:desenhista")
# `tipo_tarefa:` do pedido (`modelo_sombra.TOKEN`) vence o papel.
KINDS = {"codigo-delimitado": True, "codigo-aberto": True, "edicao": True, "mecanico": True,
         "leitura": False, "revisao": False, "decisao": False}
FIELD = "uma linha só com `Card: @123` (ou `Cards: @123, @124`)"
NO_CARD = ("YABook: ajudante de desenvolvimento %s; a fila não acompanha este trabalho. Mande a ele " + FIELD + " e use essa linha "
           "nos próximos pedidos. Se não é desenvolvimento, ponha no pedido `tipo_tarefa: leitura`, `revisao` ou `decisao`.")
_DECLARED = re.compile(r"^[ \t]*Cards?:[ \t]*(@[1-9]\d*(?:[ \t]*,[ \t]*@[1-9]\d*)*)[ \t]*\r?$", re.M | re.I)
_ALMOST = re.compile(r"^[ \t]*Cards?:", re.M | re.I)
_VALUE = re.compile(r"\w+:[ \t]*(.*(?:\n[ \t]*- .*)*)")


def declared(text):
    """(números da linha `Card: @123` ou `Cards: @123, @124`, se há uma linha dessas fora do formato). Vale a primeira certa."""
    found = _DECLARED.search(text or "")
    return (list(dict.fromkeys(map(int, re.findall(r"\d+", found[1])))) if found else []), not found and bool(_ALMOST.search(text or ""))


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def develops(kind, token=None):
    """O pedido é de desenvolvimento? Papel desconhecido só com o `tipo_tarefa:` escrito."""
    return KINDS[token] if token in KINDS else kind in GENERIC + DEVELOPERS


def _path(store, key):
    return store.root / FOLDER / (key + ".json") if re.fullmatch(r"[\w-]+", str(key or "")) else None


def _write(path, text):
    """Troca o arquivo inteiro de uma vez."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name("%s.%d" % (path.name, os.getpid()))
    try:
        draft.write_text(text, encoding="utf-8")
        for left in range(9, -1, -1):
            try:
                return os.replace(draft, path)
            except PermissionError:  # no Windows, quem lê o arquivo segura a troca por um instante
                if not left:
                    raise
                time.sleep(0.02)
    finally:
        draft.unlink(missing_ok=True)


def _save(store, record):
    _write(_path(store, record["chamada"]), json.dumps(record, ensure_ascii=False))
    return record


def _field(head, name):
    """Um campo do cabeçalho do card. Procurar o texto antes da regra é o que deixa a leitura de todos barata."""
    at = head.find("\n%s:" % name)
    return _VALUE.match(head, at + 1)[1].strip("\"' ") if at >= 0 else ""


def _card(path):
    with open(path, "rb", buffering=0) as stream:
        head, _, body = stream.read().decode("utf-8", "replace").replace("\r\n", "\n").partition("\n---")
    return head, body


def _number(store, card):
    """Número escrito no card; 0 na pergunta, no card sem número e no que não dá para ler."""
    try:
        head = _card(str(store.root / "tarefas" / (card + ".md")))[0]
    except OSError:
        return 0
    number = _field(head, "numero")
    return int(number) if number.isdecimal() and _field(head, "tipo") != "pergunta" else 0


def _index(store, whole=False):
    """{id: número} de todos os cards, guardado em `local/`: quem abre o ajudante espera, e só o card novo é lido."""
    path, kept = store.root / NUMBERS, {}
    if not whole:
        with contextlib.suppress(OSError, ValueError):
            kept = json.loads(path.read_text(encoding="utf-8"))
    names = [entry.stem for entry in (store.root / "tarefas").glob("*.md")]
    known = {name: kept[name] if name in kept else _number(store, name) for name in names}
    if known != kept:
        with contextlib.suppress(OSError):
            _write(path, json.dumps(known, ensure_ascii=False))
    return known


def _numbers(store, wanted):
    """{número: id} dos cards pedidos; número repetido ou desconhecido fica de fora. O achado é conferido no próprio card, que
    pode ter mudado de número: se não bate, ou se falta algum, lê todos de novo."""
    for whole in (False, True) if wanted else ():
        known = _index(store, whole)
        found = {number: [card for card, own in known.items() if own == number] for number in wanted}
        if whole or all(cards and all(_number(store, card) == number for card in cards) for number, cards in found.items()):
            return {number: cards[0] for number, cards in found.items() if len(cards) == 1}
    return {}


def _declare(store, text):
    """({cards}, o que há de errado com o campo ou None)."""
    wanted, wrong = declared(text)
    if not wanted:
        return [], "com a linha do card fora do formato" if wrong else "sem card"
    found = _numbers(store, wanted)
    lost = [number for number in wanted if number not in found]
    if lost:  # com um número errado, nenhum vale: o certo volta na linha corrigida
        return [], "com card que não existe (%s)" % ", ".join("@%d" % number for number in lost)
    return list(found.values()), None


def asked(store, event, token=None):
    """PreToolUse do Agent: guarda o pedido e devolve o aviso a quem pediu, ou ''."""
    args = event.get("tool_input") or {}
    kind = args.get("subagent_type") or "general-purpose"
    cards, wrong = _declare(store, args.get("prompt"))
    dev = develops(kind, token)
    _save(store, dict(chamada=event["tool_use_id"], sessao=event.get("session_id"), papel=kind, dev=dev, cards=cards, agente=None,
                      estado="pedido", pedido=now(), inicio=None, fim=None, prs=[], novos=[], issues=[], gravacao=None, aplicado=True, falha=None))
    return NO_CARD % wrong if dev and wrong else ""


def _pending(record):
    """Há card a acertar depois da mudança?"""
    return not (record["dev"] and record["cards"])
