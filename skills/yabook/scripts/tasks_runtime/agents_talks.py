"""Conversas entre agentes (@965): os recados que os chats mandaram pelo `SendMessage`, um par por cartão. Só lê.

O texto vem do histórico que o aplicativo já grava neste PC e só sai pela rota com token.
"""
import datetime
import hashlib
import json
import re
from pathlib import Path

from . import agents_screen, decisions, rounds

try:
    from . import fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    fronts = None

HOURS = 24
SENT = b'"name":"SendMessage"'
FAILED = b'"is_error":true'
SOCKET = re.compile(r'from="(uds:[^"]+)"[^>]*?from-name="([^"]+)"')  # de onde o recado veio e o nome do chat
# Recado a um subagente do próprio chat não é conversa entre chats.
HELPER = re.compile(r"a[0-9a-f]{12,}(?:-.*)?")
SUBJECT = re.compile(r"@(\d+)\b|^\W*(\d{3,4})\s*:")
SENT_CAP = 64 * 1024 * 1024  # do trecho novo, só o fim: recado antigo já saiu da janela de horas
LINE_CAP = 8 * 1024 * 1024  # linha maior que isto (imagem, arquivo colado) não é recado
_sent = {}  # {caminho: (bytes já lidos, envios, ids que falharam, {endereço: nome})}: o histórico só cresce no fim


def _envios(path):
    """[(id, quando, destino, texto)] que o chat mandou; só o trecho novo do arquivo é lido."""
    try:
        size = path.stat().st_size
        offset, sent, failed, names = _sent.get(str(path), (0, [], set(), {}))
        if size < offset:
            offset, sent, failed, names = 0, [], set(), {}
        if size > offset:
            sent, failed, names = list(sent), set(failed), dict(names)
            for offset, row in _rows(path, offset, size):
                named = b"uds:" in row and b"from-name=" in row
                if SENT not in row and FAILED not in row and not named:
                    continue
                try:
                    item = json.loads(row)
                except ValueError:
                    continue
                message = item.get("message") if isinstance(item, dict) else None
                if not isinstance(message, dict):
                    continue
                content = message.get("content")
                if named:
                    names.update(SOCKET.findall(content if isinstance(content, str) else
                                                " ".join(str(part.get("text") or "") for part in content or () if isinstance(part, dict))))
                for block in content if isinstance(content, list) else ():
                    if not isinstance(block, dict) or item.get("isSidechain"):
                        continue
                    if block.get("type") == "tool_result" and block.get("is_error"):
                        failed.add(block.get("tool_use_id"))
                    elif block.get("type") == "tool_use" and block.get("name") == "SendMessage":
                        body = block.get("input") or {}
                        to, text = str(body.get("to") or ""), body.get("message")
                        if to and isinstance(text, str) and text.strip():
                            sent.append((block.get("id"), item.get("timestamp") or "", to, text.strip()))
            _sent[str(path)] = offset, sent, failed, names
    except OSError:
        return [], {}
    return [entry for entry in sent if entry[0] not in failed], names


def _rows(path, offset, size):
    """(onde a próxima leitura começa, linha) do trecho novo, uma linha por vez; a que ainda está sendo escrita fica."""
    start = max(offset, size - SENT_CAP)
    with path.open("rb") as handle:
        handle.seek(start)
        skipping = start > offset  # caiu no meio de uma linha
        while handle.tell() < size:
            row = handle.readline(LINE_CAP)
            if not row:
                break
            whole = row.endswith(b"\n")
            if not whole and len(row) < LINE_CAP:
                break
            if whole:
                yield handle.tell(), b"" if skipping else row
            skipping = not whole


def _plain_name(title):
    """O nome sem número, cor e sinais: o mesmo chat é chamado de vários jeitos."""
    return re.sub(r"^(?:[^\w$%@]|[$%]\d+)+", "", str(title or "")).strip().lower()


def _face(board, identities, conversation, owners, crews):
    """Quem é o chat na tela; None quando o trabalho dele é da empresa."""
    record = board.app.get(conversation) or {}
    ref = owners.get(conversation)
    data = board.agents.get(ref)
    if data and board.company.card((data.get("tarefas") or [data.get("frente")])[-1]):
        return None
    title = record.get("titulo") or ""
    if board.company.text(title):
        return None
    face = decisions.authors.identity(identities, data, record)
    if not face:
        if board.began_away(ref):  # o nome viria do título do chat, que pode ser daquele trabalho
            return None
        face = dict(nome=re.sub(r"^(?:[^\w$%@]|[$%]\d+)+", "", title) or "Chat sem nome", cor=None,
                    numero=data["numero"] if data else None, papel="desenvolvedor",
                    chamado=board.tickets.get(ref))
    if face.get("papel") == "desenvolvedor" and ref in crews:  # o nome na tela é o da frente, não o do chat
        face = dict(face, nome=crews[ref])
    return face


def _collect(store, cfg, now=None):
    """(pares, contagem). Cada recado das últimas horas cai numa só parcela: na tela, da empresa ou de subagente."""
    board = agents_screen._Board(store, cfg, now)
    identities = fronts.identities(store)[0] if fronts else {}
    owners = {str(chat.get("conversa", "")).lower(): ref for ref, data in board.agents.items() for chat in data.get("chats", [])}
    fronts_of = {front["agente"]: front["nome"] for front in board.fronts if front["agente"]}
    crews = {ref: fronts_of[owner] for ref, owner in agents_screen._opened(board, identities).items() if owner in fronts_of}
    by_chat = {identifier: conversation for conversation, record in board.app.items() for identifier in record.get("ids", ())}
    latest = sorted(board.app.items(), key=lambda item: item[1].get("ativo") or 0)
    by_title = {_plain_name(record.get("titulo")): conversation for conversation, record in latest if record.get("titulo")}
    # a referência traz o PC ("$12@casa") e o recado cita só o número
    by_number = {ref.split("@")[0]: conversation for conversation, ref in owners.items() if conversation in board.app}
    numbers = {card["numero"]: card for card in board.index.values() if card.get("numero")}
    since = board.now - datetime.timedelta(hours=HOURS)
    faces, talks, count = {}, {}, dict(enviados=0, na_tela=0, empresa=0, subagentes=0, si_mesmo=0, arquivados=0)
    # arquivado no aplicativo: chat de teste ou encerrado não entra na tela
    archived = lambda conversation: bool((record := board.app.get(conversation) or {}).get("fora") and record.get("id") and not record.get("fork"))
    sent, names, known = [], {}, set()  # o chat duplicado repete o histórico: cada recado conta uma vez
    for sender, path in board.files.items():
        try:
            if path.stat().st_mtime < since.timestamp():
                continue
        except OSError:
            continue
        found, seen = _envios(path)
        names.update(seen)
        for entry in found:
            if entry[0] not in known:
                known.add(entry[0])
                sent.append((sender, entry))

    def face(conversation):
        if conversation not in faces:
            faces[conversation] = _face(board, identities, conversation, owners, crews)
        return faces[conversation]

    for sender, (_, stamp, to, text) in sent:
        moment = rounds._moment(stamp)
        if not moment or moment < since:
            continue
        count["enviados"] += 1
        target = to.split(" [")[0]
        if HELPER.fullmatch(target) or target == "main":
            count["subagentes"] += 1
            continue
        name = names.get(target, target)
        number = re.search(r"[$%](\d+)", name)
        plain = _plain_name(name)  # "%12" não tem nome: vazio não casa com chat nenhum
        receiver = (by_chat.get(target) or number and by_number.get("$" + number.group(1))
                    or plain and by_title.get(plain))
        if archived(sender) or receiver and archived(receiver):
            count["arquivados"] += 1
            continue
        first = face(sender)
        if receiver:
            second = face(receiver)
        else:  # destino sem chat conhecido neste PC: entra com o nome que foi usado
            shown = "Chat não identificado" if target.startswith(("uds:", "local_")) and name == target else name
            second = None if board.company.text(shown) else dict(nome=shown, cor=None, numero=None, papel="desenvolvedor")
        if not first or not second or board.company.text(text):
            count["empresa"] += 1
            continue
        found = SUBJECT.search(text.splitlines()[0])
        card = numbers.get(int(found.group(1) or found.group(2))) if found else None
        if card and board.company.card(card["id"]):
            count["empresa"] += 1
            continue
        # Pelo agente, não pelo chat: o mesmo agente em dois chats é um lado só.
        sides = tuple(str(side["numero"] or side["nome"]) for side in (first, second))
        if sides[0] == sides[1]:  # o mesmo agente em dois chats
            count["si_mesmo"] += 1
            continue
        count["na_tela"] += 1
        key = hashlib.sha256("\0".join(sorted(sides)).encode()).hexdigest()[:16]
        talk = talks.setdefault(key, dict(chave=key, pares={}, lados={}, mensagens=[]))
        talk["pares"].update({sides[0]: first, sides[1]: second})
        talk["lados"].update({sides[0]: owners.get(sender), sides[1]: owners.get(receiver)})
        talk["mensagens"].append(dict(de=sides[0], em=moment.astimezone().isoformat(timespec="seconds"), texto=text,
                                      card=dict(id=card["id"], numero=card.get("numero"), titulo=card.get("titulo")) if card else None))
    for talk in talks.values():
        talk["mensagens"].sort(key=lambda message: message["em"])
    return sorted(talks.values(), key=lambda talk: talk["mensagens"][-1]["em"], reverse=True), count


EMOJI = agents_screen.EMOJI
_line = agents_screen.headline


_listed = {}  # {quadro: pares da última lista}: o painel abre com o que a seção já leu


@agents_screen.confidential
def listing(store, cfg, now=None):
    talks, count = _collect(store, cfg, now)
    talks = agents_screen.clean(agents_screen.company_of(store, cfg), talks)[0]  # o que vai para local/telas já vai limpo
    talks = [talk for talk in talks if talk["mensagens"]]  # a limpeza pode tirar todos os recados do par
    _listed[str(store.root)] = {talk["chave"]: talk for talk in talks}
    try:  # o painel abre também logo depois de religar
        saved = Path(store.root) / "local" / "telas" / "pares.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(_listed[str(store.root)], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    found = []
    for talk in talks:
        last = talk["mensagens"][-1]
        order = sorted(talk["pares"], key=lambda side: side != talk["mensagens"][0]["de"])
        sides = [talk["pares"][side] for side in order]
        card = next((message["card"] for message in reversed(talk["mensagens"]) if message["card"]), None)
        found.append(dict(chave=talk["chave"], recados=len(talk["mensagens"]), em=last["em"],
                          assunto=card["titulo"] if card else _line(last["texto"]), ultimo=_line(last["texto"]),
                          card=last["card"], agentes=[talk["lados"][side] for side in order],
                          entre=sides if len(sides) == 2 else sides * 2))
    return dict(horas=HOURS, conversas=found, contagem=count)


@agents_screen.confidential
def exchange(store, cfg, key, now=None):
    """A troca completa de um par, agrupada por assunto; o assunto mais recente primeiro."""
    if str(store.root) not in _listed:
        try:
            saved = json.loads((Path(store.root) / "local" / "telas" / "pares.json").read_text(encoding="utf-8"))
            if isinstance(saved, dict):  # arquivo em outro formato: lê os chats de novo
                _listed[str(store.root)] = saved
        except (OSError, ValueError):
            pass
    talk = _listed.get(str(store.root), {}).get(key) or next((talk for talk in _collect(store, cfg, now)[0] if talk["chave"] == key), None)
    if not talk:
        raise KeyError("Conversa fora das últimas %d horas: %s" % (HOURS, key))
    subjects = {}
    for message in talk["mensagens"]:
        card = message["card"]
        subject = subjects.setdefault(card["id"] if card else "", dict(card=card, mensagens=[]))
        subject["mensagens"].append(dict(quem=talk["pares"][message["de"]], em=message["em"], texto=EMOJI.sub("", message["texto"]).strip()))
    return dict(assuntos=sorted(subjects.values(), key=lambda subject: subject["mensagens"][-1]["em"], reverse=True))
