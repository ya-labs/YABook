"""Tela Agentes (@903): Orquestrador, coordenadores, desenvolvedores e quem mais trabalha. Só lê.

`cards` é a parte rápida, que a tela desenha primeiro; `waiting_for_you` lê as decisões e chega depois; `detail` é o
painel de um agente. Fora do PC do trabalho, o que é da empresa não sai daqui, nem o texto.
"""
import datetime
import functools
import hashlib
import json
import re
import subprocess
import threading
import time
from pathlib import Path

from . import agents, authors, conversations, decisions, events, helper_queue, interruptions, participations, rounds, tree, waiting
from .company import WORK_MACHINE, Company as _Company, Fixed, clean, require_terms
from .precommit_hook import unread as terms_unread
from .store import slug

try:
    from . import front_choice, front_owner, fronts, team
except ImportError:  # plugins separados: sem a parte de Agentes
    fronts = None
CLOSED = ("concluido", "arquivado")
ACTIVE_ROLES = ("ativo", "validacao")
FIELDS = ("Resultado", "Mudou", "Prevenção", "Você decide", "Desde a sua última mensagem", "Andando", "Próxima etapa")
_messages = {}  # {caminho: (marca do arquivo, última resposta)}
_lists = {}  # {(quadro, o quê): (quando, lista)}: varrer as pastas do aplicativo é a maior parte do tempo
LISTS_AGE = 30  # segundos até um chat novo aparecer


def company_of(store, cfg):
    return _Company(tree.index_of(store.view()), store.terms, cfg.get("machine"))


def confidential(read):
    """O ponto único por onde sai tudo da tela Agentes: confere todo texto, antes da resposta e do que é guardado."""
    @functools.wraps(read)
    def reader(store, cfg, *args, **kwargs):
        require_terms(store, cfg)
        value, hit = clean(company_of(store, cfg), read(store, cfg, *args, **kwargs))
        if hit:
            raise KeyError("Conteúdo da empresa")
        return value
    return reader


EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]+[ \t]*")
# "Do %57:" e parecidos: quem mandou já aparece na tela.
FROM = re.compile(r"^\s*(?:(?:Do|Da|De) (?:Orquestrador|[%$]\d+)[^:,]{0,40}|\+[^():]{1,30} \([%$]\d+\)|[%$]\d+[^:,]{0,30})[:,]\s*")
TAG = re.compile(r"^(?:\[[^\]\n]{1,20}\]\s*)+")  # "[recado]", "[junta]"
PATH = re.compile(r"`?(?:[A-Za-z]:\\\S+|(?<![\w:/.])(?:[\w.~-]*[\\/])+[\w.-]+\.[A-Za-z]{1,5}\b)`?")
BULLET = re.compile(r"(?:^|\n)\s*(?:[\u2022\u25aa\u25e6*-]|\d+[.)])\s+|\s*[\u2022\u25aa\u25e6]\s*")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[\"\u201cA-Z\u00c0-\u00dd@%$+])")


def capital(text):
    return text[:1].upper() + text[1:]


def headline(text):
    """A primeira frase de um recado ou pedido, sem etiqueta, remetente, emoji nem caminho de arquivo."""
    found = FROM.sub("", TAG.sub("", _plain(EMOJI.sub("", text or "")).strip()).strip().split("\n")[0])
    found = re.sub(r"\(\s*[,;:]?\s*\)", "", re.sub(r"\(\s*[,;:]\s*", "(", PATH.sub("", found)))
    return capital(SENTENCE.split(" ".join(found.split()))[0])[:200]


def asked(text):
    """(o que se pergunta, quantos pedidos a mais): o primeiro item, na frase que termina em "?" quando houver."""
    items = [part.strip(" ;") for part in BULLET.split(text) if part.strip(" ;")]
    items = [part for part in items if not part.endswith(":")] or items or [text]
    first = " ".join(items[0].split())
    question = next((part for part in SENTENCE.split(first) if part.rstrip("\"\u201d)").endswith("?")), None)
    return capital(question or first), len(items) - 1


def _read(path):
    """{texto, em} da última resposta do histórico; relido só quando o arquivo muda."""
    try:
        info = path.stat()
    except OSError:
        return None
    mark = info.st_mtime_ns, info.st_size
    cached = _messages.get(str(path))
    if not cached or cached[0] != mark:
        message = None
        for limit in (128 * 1024, 2 * 1024 * 1024):
            rows = list(rounds._lines(path, limit))
            interruptions.note(path, mark, rows)
            for row in reversed(rows):
                if '"type":"assistant"' not in row:
                    continue
                try:
                    item = json.loads(row)
                except ValueError:
                    continue
                message_ = item.get("message") if isinstance(item, dict) else None
                content = message_.get("content") if isinstance(message_, dict) else None
                if not isinstance(content, list) or item.get("isSidechain") or item.get("type") != "assistant":
                    continue
                text = "\n\n".join(block["text"].strip() for block in content if isinstance(block, dict)
                                   and block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"])
                if text:
                    message = dict(texto=text, em=item["timestamp"] if isinstance(item.get("timestamp"), str) else "")
                    break
            if message:
                break
        cached = _messages[str(path)] = mark, message or cached and cached[1]  # falhou a leitura: vale a anterior
    return cached[1]


def _yabook(folder):
    """A pasta do chat é do próprio YABook."""
    return bool(folder) and ("yabook" in str(folder).lower() or (Path(folder) / "skills/yabook").is_dir())


def _plain(text):
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[*`#]", "", text).strip()


def summary(text):
    """Os campos que o agente escreve no fim da resposta, copiados: nada é resumido."""
    found, current = {}, None
    for line in (text or "").splitlines():
        clean = re.sub(r"^\s*(?:[-*•]\s+|#{1,4}\s*)?", "", line).replace("**", "").strip()
        match = re.match(r"(%s)\s*(?::\s*(.*))?$" % "|".join(FIELDS), clean)
        if match:
            current = match.group(1)
            found[current] = [match.group(2)] if match.group(2) else []
        elif current and clean:
            found[current].append(clean)
        elif current and found[current]:
            current = None
    return [[name, _plain(" ".join(found[name]))[:300]] for name in FIELDS if found.get(name)]


def _sentence(text):
    """A primeira frase da resposta, para o cartão de quem não escreveu os campos."""
    fields = summary(text)
    line = fields[0][1] if fields else _plain((text.strip().splitlines() or [""])[0])
    return re.split(r"(?<=[.?!])\s", line)[0][:200]


def _listed(root, read):
    key, now = (str(root), read.__name__), time.monotonic()
    if key not in _lists:
        _lists[key] = now, read()
    elif now - _lists[key][0] > LISTS_AGE:  # responde com a lista que tem e relê por trás: o pedido não espera
        _lists[key] = now, _lists[key][1]
        threading.Thread(target=lambda: _lists.__setitem__(key, (time.monotonic(), read())), daemon=True).start()
    return _lists[key][1]


class _Board:
    """Leitura única dos agentes, das frentes e dos chats para um pedido da tela."""

    def __init__(self, store, cfg, now=None):
        self.store, self.machine = store, cfg.get("machine")
        self.now = now or datetime.datetime.now().astimezone()
        self.index = tree.index_of(store.view())
        self.roles = {column["id"]: column["papel"] for column in store.columns()}
        self.company = _Company(self.index, store.terms, self.machine)
        self.unread = bool(cfg.get("terms") and terms_unread(store.terms))  # a lista de termos existe e não pôde ser lida
        self.fronts = fronts.listing(store) if fronts else []
        self.files, self.app = _listed(store.root, conversations._files), _listed(store.root, decisions.app_chats)
        self.agents = {agents.reference(data): data for data in agents.all_agents(store) if data.get("estado") != "mesclado"}
        self.tickets = {ref: code for ref, code in agents.tickets(store, self.agents.values(), self.index).items()
                        if not self.began_away(ref) and not self.company.text(code)}  # sai o código, a pessoa fica

    def began_away(self, ref):
        """O primeiro card dele é da empresa? O texto do chat pode ser daquele trabalho, mesmo com outro card agora."""
        data = self.agents.get(ref) or {}
        return self.company.card(data.get("frente") or next(iter(data.get("tarefas") or []), None))

    def silent(self, ref):
        """O texto do chat dele não sai: começou num card da empresa ou o título de um chat dele a cita."""
        records = [self.app.get(str(chat.get("conversa", "")).lower()) or {} for chat in (self.agents.get(ref) or {}).get("chats", [])]
        return self.began_away(ref) or self.company.text(*(record.get("titulo") for record in records if not record.get("fora")))

    @functools.cached_property
    def running(self):  # abre muitas gravações: só quem mostra o que cada um faz agora lê
        return rounds.running(self.store, self.now, self.files, self.machine)

    def card(self, data):
        """O card em que o agente está agora; concluído, arquivado ou da empresa não aparece."""
        found = self.index.get((data.get("tarefas") or [data.get("frente")])[-1])
        if not found or found.get("arquivada") or self.roles.get(found.get("coluna")) not in ACTIVE_ROLES:
            return None
        return dict(id=found["id"], numero=found.get("numero"), titulo=found.get("titulo"))

    def person(self, ref):
        """O agente como a tela mostra; None quando o trabalho dele é da empresa."""
        data = self.agents.get(ref)
        if not data or self.company.card((data.get("tarefas") or [data.get("frente")])[-1]):
            return None
        chats = [(str(chat.get("conversa", "")).lower(), chat.get("ultimo") or chat.get("desde") or "") for chat in data.get("chats", [])]
        card = self.card(data)
        person = self.speaking(chats, data.get("atualizado") or "", bool(card), self.silent(ref))
        return dict(person, chave=data.get("_arquivo"), numero=data["numero"], referencia=ref, card=card,
                               chamado=self.tickets.get(ref), coordena=data.get("coordenador"))

    def hidden(self, ref):
        """`person` esconderia este agente? A mesma regra, sem abrir a gravação dele."""
        data = self.agents[ref]
        return self.company.card((data.get("tarefas") or [data.get("frente")])[-1])

    def speaking(self, chats, last, known, silent=False):
        """O que os chats dizem: em turno e desde quando, o passo de agora, a última resposta e o link.

        Saem só a situação e o tempo com `silent`, com um título da empresa e, fora do PC do trabalho, no chat sem card
        aberto fora da pasta do YABook, que não dá para classificar."""
        turn, message, title, link, ours = None, None, "", None, not silent
        latest, unseen = None, []  # o fim da conversa usada por último: parar um chat antigo não interrompe o agente
        for conversation, stamp in chats:
            record = self.app.get(conversation) or {}
            path = self.files.get(conversation)
            last = max(last, stamp)
            if record.get("fora"):
                unseen.append((conversation, stamp))
                continue
            if path and not last:
                try:
                    last = datetime.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                except OSError:
                    pass
            title = record.get("titulo") or title
            link = decisions._link(record) or link
            if self.company.text(record.get("titulo")) or not known and self.company.hide and not _yabook(record.get("pasta")):
                ours = False
            said = _read(path) if path else None
            turn = self.running.get(conversation) or turn
            end = interruptions.ending(path) if path else self.codex_end(conversation)
            if not end:
                unseen.append((conversation, stamp))
            elif not latest or (rounds._moment(end["em"]) or self.now) > (rounds._moment(latest["em"]) or self.now):
                latest = end
            if said and (not message or said["em"] > message["em"]):
                message = said
        stopped = None if turn else interruptions.public(latest, self.now)
        if stopped and any((used := self.used(*chat)) and used > rounds._moment(latest["em"]) for chat in unseen):
            stopped = None
        if message and (moment := rounds._moment(message["em"])):  # a hora vale mesmo quando o texto não sai
            last = max(last, moment.astimezone().isoformat(timespec="seconds"))
        step = turn["passo"] if turn else ""
        helpers = [self.helper(turn, item) for item in turn["subagentes"]] if turn else []
        if not ours or message and self.company.text(message["texto"]):
            message = None
        if not ours or self.company.text(step):
            step = ""
        hidden = [not ours or item["cargo"] is None or self.company.text(item["descricao"]) for item in helpers]
        return dict(turno=bool(turn), proprio=bool(turn and turn.get("proprio", True)), desde=turn["desde"] if turn else None, passo=_sentence(step) if step else "",
                    interrompido=stopped, ultimo=last or None, frase=_sentence(message["texto"]) if message else "", titulo=title if ours else "",
                    link=link, mensagem=message,
                    abertos=["" if hide else item["descricao"] for item, hide in zip(helpers, hidden)],
                    ajudantes=[dict(tipo="", descricao="", cargo="") if hide else item for item, hide in zip(helpers, hidden)])

    def helper(self, turn, item):
        """O ajudante como a tela mostra: cargo, trabalho, cards com a etapa e se falta o card ou o registro. O retomado vale
        pelo recado que o retomou. Sem os cards para o que começou sem registro. `cargo` None: a tela esconde este ajudante."""
        kind, title, since = item.get("tipo") or "", item.get("descricao") or "", dict(desde=item["desde"]) if item.get("desde") else {}
        record = helper_queue.shown(self.store, turn.get("transcricao"), item.get("id"))
        if not record:
            return dict(tipo=kind, descricao=title, cargo=participations.shown_role(self.company, kind), **since)
        now = record.get("agora")
        known = now["cards"] if now else record["cards"]
        return dict(tipo=kind, descricao=now["descricao"] if now else title, cargo=participations.shown_role(self.company, kind, (now or record).get("acao")),
                    cards=_queue(self, dict(cards=[dict(tarefa=card) for card in known])), **since, falha=bool(record["falha"]),
                    sem_card=record["dev"] and not (known if now else helper_queue.has_card(record)), **(dict(retomado=True) if now and not known else {}))

    def used(self, conversation, stamp):
        """Quando foi usado o chat arquivado ou sem fim conhecido: pela gravação ou, sem ela, pelo cadastro do agente."""
        if path := self.files.get(conversation):
            _read(path)
        end = interruptions.ending(path) if path else self.codex_end(conversation)
        return rounds._moment(end["em"] if end else stamp)

    def codex_end(self, conversation):
        path = _listed(self.store.root, interruptions.codex_files).get(conversation)
        return interruptions.codex_ending(path) if path else None

    def bosses(self):
        """O Orquestrador é o chat com a bússola no nome; não precisa estar ligado a um agente."""
        owners = {str(chat.get("conversa", "")).lower(): ref for ref, data in self.agents.items() for chat in data.get("chats", [])}
        found = {}
        for conversation, record in sorted(self.app.items(), key=lambda item: item[1].get("ativo") or 0, reverse=True):
            if record.get("fora") or not (face := authors.identity({}, None, record)):
                continue
            name = re.sub(r"^[^\w$%]*(?:[$%]\d+\s*·\s*)?", "", record.get("titulo") or "")
            ref, silent = owners.get(conversation), self.silent(owners.get(conversation)) or self.company.text(name)
            name = "Orquestrador" if silent else name
            key = name, ref if silent else None  # com o nome neutro, só o mesmo agente se repete
            if key in found or conversation not in self.files:
                continue
            found[key] = dict(self.speaking([(conversation, "")], "", False, silent), numero=face["numero"], nome=name, referencia=ref)
        return list(found.values())


def _public(person):
    return {key: value for key, value in person.items() if key not in ("mensagem", "coordena")} if person else None


def _opened(board, identities):
    """{agente: coordenador que abriu a conversa dele}, pelo registro do aplicativo."""
    owners = {str(chat.get("conversa", "")).lower(): ref for ref, data in board.agents.items() for chat in data.get("chats", [])}
    by_record = {identifier: owners.get(conversation) for conversation, record in board.app.items() for identifier in record.get("ids", ())}
    coordinators = {front["agente"] for front in board.fronts if front["agente"]}
    return {owners[conversation]: by_record[record["pai"]] for conversation, record in board.app.items()
            if record.get("pai") and conversation in owners and by_record.get(record["pai"]) in coordinators}


OWNER = re.compile(r"\s*\$(\d+)(?:@([\w-]+))?\s*(?:[:·-]\s*(.*))?$", re.S)  # plano com dono: "$8: telas"


def _plan_key(identifier):
    """O plano no que sai para a tela: "1" para o principal e, nos outros, o fim do id, que não traz o nome da frente."""
    return identifier.rpartition("-")[2] if ":" in identifier else "1"


def _teams(board, store):
    """{frente: [plano]}: chave, título, cards e, no plano que começa por `$n`, o agente dono e do que ele cuida."""
    teams = {}
    if not fronts:
        return teams
    owners = {front["id"]: front["agente"] or "" for front in board.fronts}
    # A pergunta que a tela não mostra não faz o card dela aparecer à espera.
    shown = [dict(data=data) for data in board.index.values() if data.get("tipo") != "pergunta" or not (board.company.card(data["id"]) or board.company.text(data.get("titulo")))]
    for plan in fronts.board_plans(store, shown):
        front = plan["id"].partition(":")[0]
        title, ref, area = plan.get("titulo") or "", None, ""
        if (match := OWNER.match(title)) and front in owners:
            machine = match.group(2) or owners[front].partition("@")[2]
            ref = next((ref for ref, data in board.agents.items() if data["numero"] == int(match.group(1))
                        and (not machine or data.get("maquina") == machine)), None)
            area = (match.group(3) or "").strip()
        key = _plan_key(plan["id"])
        teams.setdefault(front, []).append(dict(agente=ref, area=area, titulo=title, chave=key, cards=[
            dict(tarefa=card["id"], plano=key, espera=card["espera"] or bool(plan.get("situacao"))) for card in plan["cards"]]))
    return teams


def _crews(store, board, teams, used):
    """[(frente, dono, equipe)], cada agente numa frente só. `used`: quem já tem lugar, e quem ganha um aqui."""
    people, by_card = fronts.identities(store) if fronts else ({}, {})
    opened, found = _opened(board, people), []
    planned = {plan["agente"]: front for front, plans in teams.items() for plan in plans if plan["agente"]}
    known = {front["id"] for front in board.fronts}
    owned, named = ({front[key]: front["id"] for front in board.fronts if front["agente"]} for key in ("agente", "nome"))

    def home(ref):
        """A frente dele: a do plano com o nome dele, a do cargo gravado, a do card de agora, a de quem abriu o chat e a do
        primeiro card, nesta ordem. Só as duas primeiras valem para frente sem coordenador: ele fica em Outros agentes."""
        if ref in planned:
            return planned[ref]
        data = board.agents[ref]
        own = team.own_front(data, board.fronts)
        if own in known:
            return own
        current = by_card.get((data.get("tarefas") or [None])[-1]) or {}
        return named.get(current.get("nome")) or owned.get(opened.get(ref)) or named.get((people.get(ref) or {}).get("nome"))
    homes = {ref: home(ref) for ref in board.agents} if fronts else {}
    for front in board.fronts:
        if owner := front["agente"]:
            crew = [ref for ref in board.agents if ref not in used and ref not in owned and homes[ref] == front["id"]]
            used.update([owner, *crew])
            found.append((front, owner, crew))
    return found


def _held(board, entry, data):
    """O card ainda não é o próximo de ninguém: espera alguém, o plano não anda ou depende de um card aberto que a tela mostra."""
    return bool(entry.get("espera") or data.get("aguardando") or any(
        board.roles.get((board.index.get(ref) or {}).get("coluna"), "concluido") not in CLOSED and not board.company.card(ref)
        for ref in data.get("dependencias") or ()))


def _queue(board, front):
    """Os cards abertos do plano, na ordem dele."""
    found, names = [], {column["id"]: column.get("nome") or column["id"] for column in board.store.columns()}
    for entry in front["cards"]:
        data = board.index.get(entry["tarefa"])
        if (not data or data.get("arquivada") or data.get("coluna") in CLOSED or board.roles.get(data.get("coluna")) in CLOSED
                or board.company.card(data["id"]) or board.company.text(data.get("titulo"))):
            continue
        role = board.roles.get(data.get("coluna"))
        marks = dict(interrompido=data.get("interrompido"), testes=role == "validacao", espera=role not in ACTIVE_ROLES and _held(board, entry, data))
        found.append(dict(id=data["id"], numero=data.get("numero"), titulo=data.get("titulo"),
                          etapa=names.get(data.get("coluna"), data.get("coluna")), fazendo=role == "ativo" and not data.get("interrompido"),
                          **{mark: True for mark, on in marks.items() if on}, **(dict(plano=entry["plano"]) if entry.get("plano") else {})))
    return found


def _skipped(store, board):
    """(frentes sem coordenador ou com arquivo inválido, quantas daqui não podem aparecer). Vale a regra
    da frente com coordenador: some a que tem o nome da empresa e, aqui, também a que só tem cards dela. O nome fica de fora
    quando o arquivo da frente ou a lista de termos não pôde ser lido."""
    if not fronts:
        return [], 0
    company, found, hidden = board.company, [], 0
    items = [(item, "sem_coordenador") for item in board.fronts if not item["agente"]]
    items += [(dict(id=name, nome=name, nomes_antigos=[], cards=[]), "arquivo") for name in fronts.unread(store)]
    plans, terms = fronts._plan_groups(store) if items else {}, ["-%s-" % slug(term) for term in company.terms]
    for item, reason in items:
        names = fronts.names(item)
        cards_ = {card["tarefa"] for group in (item, *plans.get(item["id"], ())) for card in group["cards"]}
        cards_ |= {card for card, data in board.index.items() if data.get(front_owner.FIELD) in names}
        known = [company.card(card) for card in cards_ if card in board.index]
        if company.text(item["nome"]) or any(term in "-%s-" % slug(item["nome"]) for term in terms) or known and all(known):
            hidden += 1
        else:
            found.append(dict(nome=None if company.hide and (board.unread or reason == "arquivo") else item["nome"], motivo=Fixed(reason)))
    return found, hidden


def _away_bosses(store, board, here):
    """O Orquestrador do outro PC: o agente com o mesmo número do daqui. Só o nome e quando foi visto: o texto
    dele não sai, e o resto só existe lá."""
    numbers = {person["numero"] for person in here}
    found = {}
    for data in agents.all_agents(store):
        machine = data.get("maquina")
        if data["numero"] not in numbers or not machine or machine == board.machine or data.get("estado") == "mesclado":
            continue
        seen = max([data.get("atualizado") or "", *[chat.get("ultimo") or "" for chat in data.get("chats", [])]])
        found[machine] = dict(numero=data["numero"], nome="Orquestrador do trabalho" if machine == WORK_MACHINE else "Orquestrador de " + machine,
                              referencia=agents.reference(data), ultimo=seen or None, turno=False, interrompido=None, desde=None, passo="", frase="",
                              titulo="", link=None, abertos=[], campos=[], mensagem=None, fora=True)
    return list(found.values())


def _version(root=Path(__file__).resolve().parents[4]):
    """A versão do plugin que serve a tela; fora de uma instalação publicada, nada."""
    try:
        found = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None
    return found if found != "0.0.0" else None


@confidential
def cards(store, cfg, now=None):
    """Orquestrador, coordenadores com os desenvolvedores e os demais agentes que estão em turno."""
    board = _Board(store, cfg, now)
    coordinators, bosses = [], [dict(_public(person), mensagem=person["mensagem"], campos=summary((person["mensagem"] or {}).get("texto")))
                                for person in board.bosses()]
    bosses += _away_bosses(store, board, bosses)
    used = {person["referencia"] for person in bosses}
    undecided = front_choice.undecided(store, board.index) if fronts else {}
    teams = _teams(board, store)
    placed = {card["tarefa"] for plans in teams.values() for plan in plans for card in plan["cards"]} | {data["id"] for cards_ in undecided.values() for data in cards_}
    for front, owner, crew in _crews(store, board, teams, used):
        plans, more = teams.get(front["id"], []), []
        developers = [dict(_public(person), area="", cargo=team.shown(board.agents[person["referencia"]], front["id"]), fila=[]) for person in map(board.person, crew) if person and person["ultimo"]]
        queue, free = _queue(board, next((plan for plan in plans if plan["chave"] == "1"), front)), []
        if not any(plan["agente"] for plan in plans):
            more = [card for plan in plans if plan["chave"] != "1" for card in _queue(board, plan)]
        else:
            queue, people = [], {person["referencia"]: person for person in developers}
            for plan in plans:
                cards_, title = _queue(board, plan), "" if board.company.text(plan["titulo"]) else plan["titulo"]
                if plan["agente"] == owner:
                    queue += cards_
                elif person := people.get(plan["agente"]):
                    person["fila"] += cards_
                    person["area"] = person["area"] or (plan["area"] if title else "")
                elif cards_:
                    free.append(dict(titulo=title or "Fila", fila=cards_))
        developers.sort(key=lambda person: (person["turno"], bool(person["card"]), person["ultimo"]), reverse=True)
        face, agent = fronts.face(front), _public(board.person(owner))
        choose = _queue(board, dict(cards=[dict(tarefa=data["id"]) for data in undecided.get(front["id"], ())]))
        # O card em que alguém está e que não é de nenhum plano daqui; o de quem parou, só se não for de outra frente.
        known = {card["id"] for cards_ in (queue, more, choose, *(plan["fila"] for plan in free), *(person["fila"] for person in developers)) for card in cards_}
        current = {person["card"]["id"] for person in (agent, *developers) if person and person["card"]
                   and (person["turno"] or person["interrompido"] or person["card"]["id"] not in placed)}
        more += _queue(board, dict(cards=[dict(tarefa=card) for card in sorted(current - known)]))
        worked = {}
        for person in developers:
            for card in board.agents[person["referencia"]].get("tarefas") or ():
                worked.setdefault(card, []).append(person["referencia"])
        filled = set()  # plano sem nenhum card que a tela mostre não sai
        for card in (card for cards_ in (queue, more, choose, *(plan["fila"] for plan in free), *(person["fila"] for person in developers)) for card in cards_):
            filled.add(card.get("plano"))
            if card["id"] in worked and (card["fazendo"] or card.get("interrompido") or card.get("testes")):
                card["quem"] = worked[card["id"]]
        coordinators.append(dict(frente=front["nome"], referencia=owner, cor=face["cor"], numero=face["numero"], pausada=front["pausada"],
                                 agente=agent, desenvolvedores=developers, fila=queue, filas_livres=free, decidir=choose, avulsos=more,
                                 planos=[dict(chave=plan["chave"], titulo="" if board.company.text(plan["titulo"]) else plan["titulo"], dono=plan["agente"] == owner)
                                         for plan in plans if plan["chave"] in filled]))
    skipped, hidden = _skipped(store, board)
    shown = clean(board.company, coordinators)[0]  # quem cita a empresa sai inteiro aqui, e entra na conta
    hidden, coordinators = hidden + len(coordinators) - len(shown), shown
    others = [_public(person) for ref in board.agents if ref not in used
              for person in [board.person(ref)] if person and person["ultimo"]]
    others.sort(key=lambda person: (person["turno"], person["ultimo"]), reverse=True)
    working = {person["card"]["id"] for item in coordinators for person in [item["agente"], *item["desenvolvedores"]]
               if person and person["turno"] and person["card"]}
    for item in coordinators:
        for card in item["fila"]:
            card["fazendo"] = card["fazendo"] or card["id"] in working
    return dict(aqui=board.machine, versao=_version(), orquestradores=bosses,
                coordenadores=sorted(coordinators, key=lambda item: item["numero"] or 0), outros=others,
                puladas=skipped, escondidas=hidden)


def _ended(store, board):
    """{card: quando foi concluído, ou None sem registro} dos entregues, com os arquivados depois. Cancelado, repassado e o
    arquivado sem motivo no histórico ficam de fora, como pergunta e épico."""
    when, reasons = {}, {}
    moves = [entry for entry in events.read_all(store.root) if entry.get("tarefa") and entry.get("acao") in ("mover", "criar")]
    for entry in sorted(moves, key=participations._order):  # pelo instante: cada máquina grava no fuso dela
        action, card = entry["acao"], entry["tarefa"]
        after = board.roles.get(entry.get("para") if action == "mover" else entry.get("coluna"))
        if after == "concluido":
            if card not in when:  # trocar de coluna concluída ou voltar do arquivo não conclui de novo
                when[card] = entry.get("ts") if participations.instant(entry.get("ts")) else None
        elif after == "arquivado":
            reasons[card] = entry.get("motivo_conclusao")
        else:
            when.pop(card, None)
            reasons.pop(card, None)
    found = {}
    for card, data in board.index.items():
        role = board.roles.get(data.get("coluna"))
        reason = data.get("motivo_conclusao", "entregue") if role == "concluido" else reasons.get(card) if role == "arquivado" else None
        if reason == "entregue" and data.get("tipo") != "pergunta" and data.get("nivel") != "epico":
            found[card] = when.get(card)
    return found


@confidential
def done(store, cfg, reference, now=None):
    """O que a equipe do coordenador `reference` já concluiu, por quem trabalhou em cada card: {total, grupos, planos}.

    Os cards são os da frente (plano ou `frente_dona`) e os sem frente em que alguém da equipe trabalhou. Quem: a rodada
    gravada no card, os últimos cards do agente e, dos ajudantes, as participações com prova. Card de várias pessoas sai em
    cada uma e conta uma vez. Pessoa que a tela esconde não sai; o card que era só dela também não. Tudo é conferido antes
    da conta, para o total e a lista saírem do mesmo conjunto: o dado que não pode aparecer sai vazio, sem levar o card."""
    board = _Board(store, cfg, now)
    teams = _teams(board, store)
    bosses = {ref for ref, data in board.agents.items() for chat in data.get("chats", [])
              if agents.orchestrates((board.app.get(str(chat.get("conversa", "")).lower()) or {}).get("titulo"))}
    front, owner, crew = next((entry for entry in _crews(store, board, teams, set(bosses)) if reference == entry[1]), (None,) * 3)
    if not front:
        raise KeyError("Coordenador inexistente: %s" % reference)
    names, planned, mine = front_owner._names(store, board.fronts), front_owner._planned(store, board.fronts), {owner, *crew}
    ended = {card: moment for card, moment in _ended(store, board).items()
             if not board.company.card(card) and not board.company.text(card, board.index[card].get("titulo"))}
    owners, recent, sessions = {}, {}, set()
    for ref, data in board.agents.items():
        for chat in data.get("chats", []):
            owners[str(chat.get("conversa", "")).lower()] = ref
            if ref in mine and chat.get("conversa"):
                sessions.add(hashlib.sha256(str(chat["conversa"]).encode()).hexdigest())  # como a participação guarda a conversa
        for card in data.get("tarefas") or []:
            recent.setdefault(card, set()).add(ref)
    helpers, groups = participations.by_card(store, board.company, cfg.get("machine")), {}
    people = fronts.identities(store)[0]
    for card, moment in ended.items():
        data = board.index[card]
        home = planned.get(card) or names.get(data.get(front_owner.FIELD))
        if home != front["id"] and (home or not (recent.get(card, set()) & mine or any(session in sessions for _, session in helpers.get(card, ())))):
            continue
        refs = recent.get(card, set()) | {owners.get(str(row.get("conversa", "")).lower()) for row in rounds.history(store, card)} - {None}
        who = [("agente", ref) for ref in refs if not board.hidden(ref)] + [("subagente", role) for role in {role for role, _ in helpers.get(card, ())}]
        if refs and not who:
            continue
        for key in who or [("sem", "")]:
            groups.setdefault(key, []).append(dict(id=card, numero=data.get("numero"), titulo=data.get("titulo"), em=moment))

    def face(kind, value):
        if kind != "agente":
            return dict(tipo=kind, cargo=value)
        data, identity = board.agents[value], people.get(value) or {}
        base = dict(numero=data["numero"], referencia=value, chamado=board.tickets.get(value))
        if value in bosses:
            return dict(base, tipo="orquestrador")
        if value == owner:
            return dict(base, tipo="coordenador")
        if value in crew:
            area = next((plan["area"] for plan in teams.get(front["id"], ()) if plan["agente"] == value and not board.company.text(plan["titulo"])), "")
            return dict(base, tipo="desenvolvedor", cargo=team.shown(data, front["id"]), area=area)
        return dict(base, tipo=identity.get("papel") or "fora", cargo=identity.get("cargo"), frente=identity.get("nome"))
    at = lambda stamp: (moment := rounds._moment(stamp)) and moment.timestamp() or 0
    seen = lambda found: {key: None if key != "tipo" and board.company.text(value) else value for key, value in found.items()}
    result = [dict(seen(face(*key)), cards=sorted(cards_, key=lambda card: at(card["em"]), reverse=True)) for key, cards_ in groups.items()]
    order = lambda group: (group["tipo"] == "sem", -at(group["cards"][0]["em"]), str(group.get("numero") or group.get("cargo")))
    return dict(total=len({card["id"] for group in result for card in group["cards"]}), grupos=sorted(result, key=order),
                planos=_progress(store, board, front, teams, {card["id"] for group in result for card in group["cards"]}))


def _progress(store, board, front, teams, listed):
    """[{chave, prontas, total}] de cada plano: as concluídas da lista (`listed`), com as arquivadas, e as abertas, só com o que
    a tela mostra. Sem nenhuma das duas, o plano não sai."""
    first = {card["tarefa"] for item in board.fronts for card in item["cards"]}  # o principal vale mais, como em `board_plans`
    cards_ = {plan["id"].rpartition("-")[2]: {card["tarefa"] for card in plan["cards"]} - first for plan in fronts._plan_groups(store).get(front["id"], ())}
    cards_["1"], found = {card["tarefa"] for card in front["cards"]}, []
    for plan in teams.get(front["id"], ()):
        ready = len(cards_.get(plan["chave"], set()) & listed)
        if total := ready + len(_queue(board, plan)):
            found.append(dict(chave=plan["chave"], prontas=ready, total=total))
    return found


@confidential
def waiting_for_you(store, cfg, now=None):
    """O que espera a pessoa, pela mesma leitura das Decisões. Pergunta que um coordenador responde fica com ele."""
    board = _Board(store, cfg, now)
    owners, found, relayed = decisions._owners(store), [], 0
    for item in decisions.overview(store, cfg, now, wait=False, entregas=False)["decisoes"]:
        if item.get("marca") or item["origem"] not in ("chat", "card"):
            continue
        if board.company.card(item["tarefa"]) or board.company.text(item["texto"], item.get("nome"), item.get("tarefa_titulo")):
            continue
        if waiting.relayed(item):  # quem responde é o coordenador: conta à parte, para o total bater com as Decisões
            relayed += 1
            continue
        chat = item.get("chat") or {}
        agent = owners.get((chat.get("agente"), chat.get("conversa")))
        face = item.get("frente") or {}
        question, more, when = *asked(item["texto"]), item["em"]
        if (original := item.get("original")) and "?" not in question:  # lembrete: vale a pergunta gravada, com a hora dela
            (question, more), when = asked(original["texto"]), original["em"]
        found.append(dict(pergunta=question, mais=more, parou=item.get("espera") == "interrompido", chave=item["chave"], texto=item["texto"], resumo=item["resumo"], recomendacao=item["recomendacao"],
                          em=when, link=item.get("link"), permissao=item.get("espera") == "permissao", conversa=chat.get("conversa"),
                          card=dict(id=item["tarefa"], numero=item.get("numero"), titulo=item.get("tarefa_titulo")) if item["tarefa"] else None,
                          frente=face.get("nome"), agente=agents.reference(agent) if agent else None, nome=item.get("nome")))
    return dict(esperas=_one_per_chat(found), com_coordenadores=relayed)


def _one_per_chat(waits):
    """Uma pergunta por chat, a mais recente; o mesmo texto sai uma vez só, com a hora da primeira."""
    same = lambda item: " ".join(item["texto"].lower().split())
    first = {}
    for item in waits:
        first[same(item)] = min(filter(None, (first.get(same(item)), item["em"])), default=None)
    latest = {}
    for item in sorted(waits, key=lambda item: item["em"] or "", reverse=True):
        latest.setdefault(item.pop("conversa") or item["chave"], item)
    return list({same(item): dict(item, em=first[same(item)]) for item in latest.values()}.values())


@confidential
def detail(store, cfg, ref, now=None):
    """Painel de um agente: a última resposta e os campos dela. Agente da empresa não tem painel."""
    board = _Board(store, cfg, now)
    person = board.person(ref)
    if not person:
        raise KeyError("Agente inexistente: %s" % ref)
    message = person["mensagem"]
    boss = person["coordena"] and person["coordena"].split("@")[0]
    if boss and any(str(front["agente"] or "").split("@")[0] == boss for front in board.fronts):
        boss = boss.replace("$", "%")  # dono de frente aparece com "%", como no resto da tela
    return dict(mensagem=message, campos=summary(message["texto"]) if message else [], coordenador=boss)


# Entregas: o que já entrou na dev e ainda não chegou ao Tasks instalado ------------------------
PACKAGE = ("skills/yabook/scripts", "skills/yabook/references", "skills/yabook/SKILL.md")
TYPE = re.compile(r"^(?:feat|fix|docs|chore|refactor|ci|test|perf)(?:\([^)]*\))?!?:\s*", re.I)


def _git(folder, *args, stdin=None):
    done = subprocess.run(["git", "-C", str(folder), *args], input=stdin, capture_output=True, encoding="utf-8",
                          errors="replace", timeout=20)
    if done.returncode:
        raise ValueError(done.stderr[:200])
    return done.stdout


def _source(board):
    """O repositório do YABook neste PC, pelas pastas em que os chats foram abertos."""
    folders = sorted({record.get("pasta") for record in board.app.values() if _yabook(record.get("pasta"))}, key=len)
    for folder in folders:
        if (Path(folder) / "skills/yabook/scripts").is_dir():
            return folder
    return None


@confidential
def deliveries(store, cfg, now=None):
    """{entregas: [...]} das integradas na dev depois do que está instalado; `None` quando não dá para saber o
    que está instalado. O pacote publicado não guarda o commit da dev: vale o commit que tem os mesmos arquivos."""
    board = _Board(store, cfg, now)
    folder = _source(board)
    try:
        marker = json.loads((Path.home() / ".local/share/yabook/plugin-sync-state.json").read_text(encoding="utf-8"))
        published = [_git(folder, "rev-parse", "%s:plugins/yabook/%s" % (marker["revision"], path)).strip() for path in PACKAGE]
        log = _git(folder, "log", "origin/dev", "--first-parent", "-120", "--format=%H%x00%cI%x00%s%x00%b%x01")
        commits = [entry.strip("\n").split("\0") for entry in log.split("\x01") if entry.strip()]
        asked = "".join("%s:%s\n" % (commit[0], path) for commit in commits for path in PACKAGE)
        trees = [line.split()[0] for line in _git(folder, "cat-file", "--batch-check", stdin=asked).splitlines()]
        installed = next(at for at in range(len(commits)) if trees[at * len(PACKAGE):(at + 1) * len(PACKAGE)] == published)
        changed = set(_git(folder, "log", "%s..origin/dev" % commits[installed][0], "--first-parent", "--format=%H", "--", *PACKAGE).split())
    except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.TimeoutExpired):
        return dict(entregas=None)
    cards_by_title = {str(card.get("titulo", "")).lower(): card for card in board.index.values()}
    fronts_of = {entry["tarefa"]: front for front in board.fronts for entry in front["cards"]}
    found = []
    for sha, when, subject, body in commits[:installed]:
        if sha not in changed:
            continue
        title = body.strip().split("\n")[0] if subject.startswith("Merge pull request") and body.strip() else subject
        number = re.search(r"#(\d+)", subject)
        title = TYPE.sub("", re.sub(r"\s*\(#\d+\)\s*$", "", title)).strip()
        title = title[:1].upper() + title[1:]
        card = cards_by_title.get(title.lower())
        if title.startswith("Merge ") or board.company.text(title) or card and board.company.card(card["id"]):
            continue
        front = fronts_of.get(card["id"]) if card else None
        face = fronts.face(front) if front else None
        found.append(dict(pr=int(number.group(1)) if number else None, titulo=title, em=when,
                          frente=dict(nome=front["nome"], cor=face["cor"], numero=face["numero"]) if front else None,
                          card=dict(id=card["id"], numero=card.get("numero")) if card else None))
    return dict(entregas=found)
