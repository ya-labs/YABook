"""Leitura da tela Calendário (#1303): um período de até seis semanas, em `GET /api/calendario?inicio=AAAA-MM-DD&fim=AAAA-MM-DD`.

Exige o token da página. Sem datas, vale a semana de hoje, de segunda a domingo. Datas em AAAA-MM-DD, horas em HH:MM ou "".
- `inicio`, `fim`, `hoje`, `agora`.
- `fontes`: {frentes, prazos, rotinas, lembretes, limites, decisoes}, cada uma com `lido`. Com `lido: false`, a lista vem vazia
  por falha, e não por falta de item. `ocultos` conta o que é da empresa e não aparece neste PC. `decisoes` traz também
  `lido_em`, `atualizando` (a releitura corre por trás: peça de novo) e `com_coordenadores`, as que um coordenador responde.
- `frentes`: id, nome, cor, numero, papel e pausada. Todo item traz `frente` (o id) e `sem_dona`; com `frente` nula e `sem_dona`
  falso, a dona não pôde ser lida ou não aparece neste PC.
- `rotinas`: id, nome, quando, quem, quem_nome, onde, situacao, nota, proxima com o `estado` dela, atrasada (o último horário
  sem registro, ou nulo), `agendador` (a última conferência; `em_dia` até 26 h), `ultima` e `ultima_falha`, que fica até haver registro bom.
- `vezes`: rotina, `data` e `hora` previstas, `ate` (fim da faixa), estado, vez, rodou_em e resultado. A atrasada fica no dia
  previsto. A rotina `a-cada Nmin` só aparece aqui no dia em que tem registro. Estados:
  rodou, rodou_atrasada, falhou, sem_registro; aguardando (passou da hora, na tolerância), agora (dentro da faixa: "Marcada
  até"); vai ("Vai rodar"), marcada ("Marcada para") e desligada ("Desligada no computador").
- `lembretes`: id, titulo curto, texto, data, hora, atrasado, destino {tipo, valor} e card {id, numero, titulo}. Só os deste PC.
- `prazos`: id, numero, titulo, nivel, papel (da coluna), data e atrasado.
- `limites`: conta, nome, janela ("semana" ou "5h"), data, hora e antiga. É "Renovação prevista para", só de conta com leitura.
- `decisoes`: chave (abre direto na tela Decisões), titulo, origem, desde, prazo, card e equipe. Todas as que esperam a
  pessoa, seja qual for o período; só `equipe` entra no contador da tela Decisões. As das rotinas ficam na aba Rotinas.
`lembretes` e `prazos` trazem os do período e também os atrasados de antes dele. As etapas dos planos não são lidas.
"""
import datetime
import re
import sys
import textwrap

from . import decisions, plan, reminders, routines, tree, waiting
from .commands import CLOSED
from .company import Company
from .materials import SAO_PAULO
try:
    from . import front_owner, fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    front_owner = fronts = None

MAX_DAYS = 42
TITLE = 80


def _title(text):
    """A primeira frase, ou o texto todo quando ela é curta demais para dizer algo."""
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return textwrap.shorten(first.rstrip(".") if len(first) > 15 else text, TITLE, placeholder="…")


def _period(first, last, today):
    first = datetime.date.fromisoformat(first) if first else today - datetime.timedelta(days=today.weekday())
    last = datetime.date.fromisoformat(last) if last else first + datetime.timedelta(days=6)
    if last < first:
        raise ValueError("O fim do período vem antes do início")
    if (last - first).days >= MAX_DAYS:
        raise ValueError("O calendário lê até %d dias por vez" % MAX_DAYS)
    return first, last


class _Reading:
    def __init__(self, store, cfg, first, last, now, waiting_list, blocked):
        self.store, self.cfg, self.now, self.waiting_list, self.blocked = store, cfg, now, waiting_list, blocked
        self.first, self.last, self.today = first.isoformat(), last.isoformat(), now.date().isoformat()
        self.start, self.count = first, (last - first).days + 1
        self.sources, self.fronts, self.names = {}, {}, {}
        self.tasks, self.index = None, {}

    def source(self, name, read, empty=()):
        """Uma fonte com erro sai vazia e marcada; as outras seguem."""
        self.sources[name] = dict(lido=True, ocultos=0)
        try:
            return read()
        except Exception as error:  # o motivo pode citar caminho ou texto: fica só no registro do servidor
            print("calendario %s: %s" % (name, error), file=sys.stderr, flush=True)
            self.sources[name] = dict(lido=False, ocultos=0)
            return list(empty)

    def read_cards(self):
        self.tasks = self.store.view()
        self.index = tree.index_of(self.tasks)

    def check(self):
        """Sem os cards ou a lista de termos, não dá para saber o que é da empresa: nada que possa citá-la sai."""
        if self.tasks is None or self.company.hide and self.cfg.get("terms") and self.store.terms is None:
            raise ValueError("sem como conferir o que é da empresa")

    def hidden(self, source, card, *texts):
        """A barreira das telas Agentes e Decisões: card da empresa ou bloqueado aqui, e texto que cita um código ou termo."""
        data = self.index.get(card)
        found = bool(data and (self.company.card(card) or self.blocked(data)) or self.company.text(*texts))
        self.sources[source]["ocultos"] += found
        return found

    def shown(self, date):
        """Está no período, ou ficou para trás e continua aberto."""
        return self.first <= date <= self.last or date < self.today and date < self.first

    def card(self, identifier):
        data = self.index.get(identifier)
        return dict(id=identifier, numero=data.get("numero"), titulo=data["titulo"]) if data else None

    def owned(self, item, front):
        item["frente"] = front if front in self.fronts else None
        item["sem_dona"] = self.sources["frentes"]["lido"] and not front
        return item

    # Fontes ---------------------------------------------------------------
    def read_fronts(self):
        if not fronts:
            raise ValueError("parte Agents não instalada")
        items = fronts.listing(self.store)
        self.names = front_owner._names(self.store, items)
        found = [dict(fronts.face(item), id=item["id"], pausada=item["pausada"]) for item in items if not self.hidden("frentes", None, item["nome"])]
        self.fronts = {item["id"]: item for item in found}
        return found

    def deadlines(self):
        """Os mesmos da tela de prazos: abertos, e sem repetir o filho que tem a data do pai."""
        self.check()
        roles = {column["id"]: column["papel"] for column in self.store.columns()}
        closed, found = lambda data: roles.get(data.get("coluna")) in CLOSED, []
        for data in self.index.values():
            date = data.get("prazo")
            if not date or data.get("tipo") == "pergunta" or closed(data) or not self.shown(date):
                continue
            above = next((item for item in tree.chain(data, self.index)[1:] if closed(item) or item.get("prazo")), None)
            if above and not closed(above) and above["prazo"] == date or self.hidden("prazos", data["id"], data["titulo"]):
                continue
            found.append(dict(id=data["id"], numero=data.get("numero"), titulo=data["titulo"], nivel=data.get("nivel"),
                              papel=roles.get(data.get("coluna")), data=date, atrasado=date < self.today))
        return sorted(found, key=lambda item: (item["data"], item["numero"] or 0))

    def routines(self):
        rows = [row for row in routines.listing(self.store, self.cfg, self.now)["rotinas"] if not self.hidden("rotinas", None, row["nome"])]
        clear = lambda text: "" if self.company.text(text) else text
        brief = lambda run: dict(vez=run["id"], data=run["data"], estado=run["estado"], resultado=clear(run["resultado"]))
        found = []
        for row in rows:
            last = brief(row["ultima"]) if row["ultima"] else None
            item = {field: row[field] for field in ("id", "nome", "quando", "quem", "quem_nome", "situacao", "estado", "proxima", "atrasada", "agendador")}
            item.update(onde=clear(row["onde"]), nota=clear(row["nota"]), ultima=last, ultima_falha=last if last and last["estado"] == "falhou" else None)
            found.append(self.owned(item, self.names.get(row["frente"], "")))
        times = [dict(rotina=entry["rotina"], data=date.isoformat(), hora=entry["previsto"] or entry["hora"], ate=entry["ate"], estado=entry["estado"],
                      vez=run and run["id"], rodou_em=run and run["data"], resultado=clear(run["resultado"]) if run else "")
                 for date, entries in routines.days(rows, self.start, self.count, self.now).items() for entry in entries for run in [entry["vez"]]]
        return found, sorted(times, key=lambda item: (item["data"], item["hora"] or "99"))

    def reminders(self):
        self.check()
        people, found = None, []
        for item in reminders.dated(self.store.root, self.cfg.get("machine")):
            moment = datetime.datetime.fromisoformat(item["data"])
            moment = moment.astimezone(SAO_PAULO) if moment.tzinfo else moment
            date, target = moment.date().isoformat(), item["destino"]
            card = target["valor"] if target["tipo"] in ("tarefa", "epico") else item.get("tarefa")
            if not self.shown(date) or self.hidden("lembretes", card, item["texto"]):
                continue
            front = None
            if target["tipo"] == "agente" and self.fronts:
                people = people or fronts.identities(self.store)[0]
                front = self.front_named((people.get(target["valor"]) or {}).get("nome"))
            found.append(self.owned(dict(id=item["id"], titulo=_title(item["texto"]), texto=item["texto"], data=date, atrasado=date < self.today,
                                         hora=moment.strftime("%H:%M") if len(item["data"]) > 10 else "", destino=target, card=self.card(card)), front))
        return sorted(found, key=lambda item: (item["data"], item["hora"]))

    def limits(self):
        found = []
        for account in plan.usage(self.store, self.now.replace(tzinfo=SAO_PAULO)):
            if self.hidden("limites", None, account["nome"]):
                continue
            for name, window in (("semana", account), ("5h", account["curta"])):
                if window["estado"] != "atual" or not window.get("renova"):  # sem leitura, não há o que prever
                    continue
                moment = datetime.datetime.fromisoformat(window["renova"]).astimezone(SAO_PAULO)
                if self.first <= moment.date().isoformat() <= self.last:
                    found.append(dict(conta=account["conta"], nome=account["nome"], janela=name, data=moment.date().isoformat(),
                                      hora="" if window.get("sem_hora") else moment.strftime("%H:%M"), antiga=bool(window.get("antiga"))))
        return sorted(found, key=lambda item: (item["data"], item["hora"]))

    def decisions(self):
        self.check()
        read, found, relayed = self.waiting_list(), [], 0
        for item in read["decisoes"]:
            if item["origem"] not in ("chat", "card") or item.get("marca"):
                continue
            if self.hidden("decisoes", item["tarefa"], item["texto"], item.get("resumo"), item.get("nome"), item.get("tarefa_titulo"), *(item.get("campos") or {}).values()):
                continue
            if waiting.relayed(item):
                relayed += 1
                continue
            entry = dict(chave=item["chave"], titulo=_title(item["resumo"]), origem=item["origem"], desde=item["em"], prazo=item.get("prazo"),
                         card=self.card(item["tarefa"]), equipe=item["equipe"])
            found.append(self.owned(entry, self.front_named((item.get("frente") or {}).get("nome"))))
        self.sources["decisoes"].update({key: read[key] for key in ("lido_em", "atualizando", "falhou") if key in read}, com_coordenadores=relayed)
        return found

    def front_named(self, name):
        return self.names.get(fronts._plain(name)) if fronts and name else None

    def owners(self, deadlines, reminders_):
        """A dona de cada card, pela mesma regra do Quadro."""
        wanted = {item["id"] for item in deadlines} | {item["card"]["id"] for item in reminders_ if item["card"]}
        cards = [dict(id=identifier) for identifier in wanted]
        if cards and self.fronts:
            front_owner.sign(self.store, cards, self.tasks, self.cfg.get("machine"), fronts.board_plans(self.store, self.tasks))
        owner = {card["id"]: card.get("dono") for card in cards}
        for item in deadlines:
            self.owned(item, owner[item["id"]])
        for item in reminders_:
            if item["card"] and not item["frente"]:
                self.owned(item, owner[item["card"]["id"]])


def reading(store, cfg, first=None, last=None, waiting_list=None, blocked=lambda data: False, now=None):
    """`waiting_list` devolve a leitura das Decisões; sem ela, é feita na hora. `blocked` diz se o texto do card não está neste PC."""
    now = now or datetime.datetime.now(SAO_PAULO).replace(tzinfo=None)
    first, last = _period(first, last, now.date())
    read = _Reading(store, cfg, first, last, now, waiting_list or (lambda: decisions.overview(store, cfg, wait=False, entregas=False)), blocked)
    read.source("cards", read.read_cards)
    del read.sources["cards"]
    read.company = Company(read.index, store.terms, cfg.get("machine"))
    result = dict(inicio=read.first, fim=read.last, hoje=read.today, agora=now.isoformat(sep=" ", timespec="minutes"), fontes=read.sources)
    result["frentes"] = read.source("frentes", read.read_fronts)
    result["prazos"] = read.source("prazos", read.deadlines)
    result["rotinas"], result["vezes"] = read.source("rotinas", read.routines, ([], []))
    result["lembretes"] = read.source("lembretes", read.reminders)
    result["limites"] = read.source("limites", read.limits)
    result["decisoes"] = read.source("decisoes", read.decisions)
    try:
        read.owners(result["prazos"], result["lembretes"])
    except Exception as error:
        print("calendario donas: %s" % error, file=sys.stderr, flush=True)
        read.sources["frentes"]["lido"] = False
        for item in result["prazos"] + result["lembretes"]:
            read.owned(item, item.get("frente"))
    return result
