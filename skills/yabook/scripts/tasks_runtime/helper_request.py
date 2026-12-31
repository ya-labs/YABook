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
STALE = 200  # cards a ler no máximo enquanto a conversa espera; com mais, quem roda em segundo plano lê
# Só estes papéis desenvolvem; a ação do pedido (`modelo_sombra.acao_da_chamada`) só serve para dizer que não é o caso.
DEVELOPERS = ("general-purpose", "claude", "fork", "yabook:desenvolvedor", "yabook:desenhista")
OTHER_WORK = ("ler", "revisar", "provar", "decidir", "planejar", "criticar")
FIELD = "uma linha só com `Card: @123` (ou `Cards: @123, @124`)"
NO_CARD = ("YABook: ajudante de desenvolvimento %s; a fila não acompanha este trabalho. Mande a ele " + FIELD + " e use essa linha "
           "nos próximos pedidos. Se não é desenvolvimento, comece o pedido com a linha `tipo_tarefa: ler`, `revisar` ou `decidir`, "
           "antes ou depois da linha do card.")
_HIDDEN = re.compile(r"<!--.*?(?:-->|\Z)|<(pre|code)\b.*?(?:</\1>|\Z)", re.S | re.I)
_FENCE = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)?(`{3,}(?=[^`]*$)|~{3,})")
_BLOCK = re.compile(r"\s{0,3}#{1,6}\s|\s*(?:[-*+]|\d+[.)])\s")  # título ou item de lista
_LINE = re.compile(r" {0,3}Cards?:[ \t]*(.*)", re.I)
_CARDS = re.compile(r"@[1-9]\d*(?:[ \t]*,[ \t]*@[1-9]\d*)*")
_VALUE = re.compile(r"\w+:[ \t]*(.*(?:\n[ \t]*- .*)*)")


def own_lines(text, pattern):
    """[(achado, se abre um bloco)] das linhas inteiras que seguem a regra, fora de código e comentário.

    Abre um bloco: início, linha vazia, título, item de lista ou outra linha achada antes; senão pode ser o resto de uma frase."""
    found, fence, opened = [], None, True
    for line in _HIDDEN.sub("§", (text or "").replace("\r\n", "\n")).split("\n"):
        if fence:
            if line.strip().startswith(fence) and set(line.strip()) == {fence[0]}:
                fence = None
            continue
        if mark := _FENCE.match(line):
            fence, opened = mark[1], False
            continue
        if said := pattern.fullmatch(line.rstrip()):
            found.append((said, opened))
            if opened:
                continue
        opened = not line.strip() or bool(_BLOCK.match(line))
    return found


def declared(text):
    """(números da linha `Card: @123` ou `Cards: @123, @124`, o que há de errado ou None). Duas linhas com cards diferentes não
    dizem qual é o do ajudante: nenhuma vale."""
    lines = [said[1] for said, _ in own_lines(text, _LINE)]
    right = {tuple(dict.fromkeys(map(int, re.findall(r"\d+", line)))) for line in lines if _CARDS.fullmatch(line)}
    if len(right) == 1:
        return list(*right), None
    return [], "com linhas de cards diferentes" if right else "com a linha do card fora do formato" if lines else "sem card"


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def develops(kind, action=None):
    return kind in DEVELOPERS and action not in OTHER_WORK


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


def _index(store, limit=None):
    """{id: número} de todos os cards, guardado em `local/`; só o arquivo que mudou é lido. None quando há mais que `limit` a ler."""
    path, kept = store.root / NUMBERS, {}
    with contextlib.suppress(OSError, ValueError):
        kept = json.loads(path.read_text(encoding="utf-8"))
    with os.scandir(store.root / "tarefas") as entries:
        stamps = {entry.name[:-3]: entry.stat().st_mtime_ns for entry in entries if entry.name.endswith(".md")}
    stale = [name for name, stamp in stamps.items() if name not in kept or kept[name][1] != stamp]
    if limit is not None and len(stale) > limit:
        return None
    known = dict({name: kept[name] for name in stamps if name in kept}, **{name: [_number(store, name), stamps[name]] for name in stale})
    if known != kept:
        with contextlib.suppress(OSError):
            _write(path, json.dumps(known, ensure_ascii=False))
    return {name: number for name, (number, _) in known.items()}


def cards_of(store, numbers, limit=None):
    """(cards dos números, o que há de errado ou None); (None, None) se a lista precisa ser lida em segundo plano.

    Com um número errado, nenhum vale: o certo volta na linha corrigida."""
    known = _index(store, limit) if numbers else {}
    if known is None:
        return None, None
    found = {number: [card for card, own in known.items() if own == number] for number in numbers}
    lost = ["@%d" % number for number, cards in found.items() if len(cards) != 1]
    return ([], "com card que não existe (%s)" % ", ".join(lost)) if lost else ([cards[0] for cards in found.values()], None)


def _closed(store, cards):
    """Números dos cards já fechados, pelo papel da coluna em `quadro.yml`."""
    with contextlib.suppress(OSError):
        columns = re.findall(r"\bid: *[\"']?([\w-]+).*?\bpapel: *[\"']?(\w+)", (store.root / "quadro.yml").read_text(encoding="utf-8"), re.S)
        closed = [column for column, role in columns if role in ("concluido", "arquivado")]
        heads = [_card(str(store.root / "tarefas" / (card + ".md")))[0] for card in cards]
        return ["@" + _field(head, "numero") for head in heads if _field(head, "coluna") in closed]
    return []


def asked(store, event, action=None):
    """PreToolUse do Agent: guarda o pedido e devolve o aviso a quem pediu, ou ''."""
    args = event.get("tool_input") or {}
    kind = args.get("subagent_type") or "general-purpose"
    numbers, wrong = declared(args.get("prompt"))
    dev, cards = develops(kind, action), []
    if numbers:
        cards, wrong = cards_of(store, numbers, STALE)
        if cards and dev and (closed := _closed(store, cards)):
            wrong = "com card já concluído ou arquivado (%s)" % ", ".join(closed)
    _save(store, dict(chamada=event["tool_use_id"], sessao=event.get("session_id"), papel=kind, nome=args.get("name"), dev=dev,
                      cards=cards or [], numeros=numbers if cards is None else [], acao=action, agora=None, agente=None, estado="pedido", pedido=now(),
                      inicio=None, fim=None, prova=False, fazer=None, prs=[], novos=[], issues=[], gravacao=None, falha=None))
    return NO_CARD % wrong if dev and wrong else ""
