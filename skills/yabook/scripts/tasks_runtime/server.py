"""Site local do YABook Tasks: `task board --serve` e `task board --output`.

Servidor só com biblioteca padrão, escutando em 127.0.0.1. A página recebe o
estado por `/api/estado` e é avisada de mudanças por SSE a partir da verificação
periódica dos arquivos do repositório de dados. Requisições com Host diferente
de 127.0.0.1/localhost são recusadas (proteção contra DNS rebinding); escrita
exige o token da página e a mesma origem.
"""
import base64
import datetime
import hashlib
import itertools
import json
import mimetypes
import os
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import agents, company, events, freed_memory, materials, notes, rounds, saved_filters, screen_cache, sheet, steady, subjects, team_screen, tree
from .commands import Tasks, today
try:
    from . import front_owner, fronts
except ImportError:  # plugins separados: sem a parte de Agentes
    front_owner = fronts = None

SITE = Path(__file__).resolve().parent / "site"
DEFAULT_PORT = 8765
POLL_SECONDS = 2.0
FILES = ("/api/anexo", "/api/documento", "/api/rotinas/documento", "/api/mostras/arquivo")  # não ficam guardados para a junção
PING_SECONDS = 15.0
WATCHED_DIRS = ("tarefas", "eventos", "horas", "fichas", "lembretes", "filtros", "anotacoes", "plano", "assuntos", "frentes", "rotinas", "revisoes")
WATCHED_FILES = ("quadro.yml", "config.yml", "local/ativa.json")
STATE_AGE = 10  # teto da resposta guardada do estado, além da marca
CALENDAR_WAIT = 0.1  # o Calendário não espera a leitura das Decisões: mostra a guardada ou diz que ainda está lendo
RECENT_NS = 2 * 10**9  # gravação mais nova que isto pode se repetir sem mudar data nem tamanho: a resposta não fica
# O que o estado lê dentro do repositório de dados.
STATE_SOURCES = (*(name + "/*" for name in WATCHED_DIRS), "frentes/planos/*", *WATCHED_FILES)
ACTIVITY_HOURS = 12  # conversas sem rodada nem turno nesse período saem do quadro
MAX_REF_BYTES = 20000
MAX_BODY = 2_000_000
PANELS = ("paineis.css", "paineis.js", "painel-decisoes.css", "painel-decisoes.js", "painel-mapa.css", "painel-mapa.js",
          "documentos.css", "documentos.js", "testes.css", "testes.js", "equipe.css", "equipe.js", "calendario.css", "calendario.js", "vscode.js",
          "mini.css", "mini.js")
SHELL = ("index.html", "app.css", "app.js", *PANELS, "sw.js", "icon.svg")  # sw.js só desinstala o service worker antigo


SCREENS = ("agentes", "agentes-esperas", "testes", "decisoes", "agentes-conversas", "agentes-entregas")  # telas caras: a última leitura sai na hora e a nova é feita por trás


def duel_texts(cfg):
    """{id: nome, frase, contra, situacao, card} de `metricas/testes.json` no Docs. Sem o Docs ou o arquivo, vazio."""
    try:
        from .card_docs import root_of
        root = root_of(cfg)
        found = json.loads((Path(root) / "metricas" / "testes.json").read_text(encoding="utf-8"))["testes"] if root else []
        return {item["id"]: item for item in found if isinstance(item, dict) and item.get("id")}
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        return {}


# Quem testa e já deixa registro: a frente que cuida e a rotina que marca as vezes, quando há.
TESTERS = (("metricas", "metricas", None), ("observador", "rotinas", "observador-da-semana"))


def testers(store, cfg):
    """Quem aparece em "Quem testa". Com rotina, só entra se ela estiver cadastrada, com a última e a próxima vez."""
    from . import routines
    from .store import slug
    try:
        from . import fronts
        colors = {slug(front["nome"].lstrip("+")): front.get("cor") for front in fronts.listing(store)}
    except ImportError:  # plugins separados: sem a parte de Agentes
        colors = {}
    known = {item["id"]: item for item in routines.listing(store, cfg)["rotinas"] if item["situacao"] in ("ativa", "desligada")}
    return [dict(chave=key, cor=colors.get(front), **(dict(rotina=known[routine]["nome"], pausado=known[routine]["situacao"] == "desligada",
                 ultima=(known[routine]["ultima"] or {}).get("data"), proxima=known[routine]["proxima"]) if routine else {}))
            for key, front, routine in TESTERS if not routine or routine in known]


class Board:
    """Leitura do repositório de dados para o site; a escrita entra pelo mesmo `Tasks` do agente."""

    config = None  # o config.json deste PC; sem ele, a tela não muda a configuração

    def __init__(self, store, cfg=None):
        self.store, self.cfg = store, cfg or {}
        self.tasks = Tasks(store, self.cfg)
        self.screens = screen_cache.ScreenCache(store.root / "local" / "telas", self.stamp())
        self.steady, self._terms = steady.Steady(store.root), threading.Lock()
        self._slots, self._guard, self._turns, self._writes = {}, threading.Lock(), itertools.count(), 0
        self._shorter = None  # (termos, desde quando) da leitura que tira algum termo
        if isinstance(self.cfg.get("terms"), str) and not store.terms:
            store.terms = None  # ligar com a lista vazia também é dúvida: só a leitura repetida libera
            self.fresh_terms()

    def stamp(self):
        """Só o que muda o conteúdo: o resto da configuração não descarta o guardado."""
        return json.dumps([self.cfg.get("machine"), sorted(self.store.terms or []), str(self.cfg.get("placar_duelos")), self.cfg.get("decisoes_gravadas")])

    def fresh_terms(self):
        """Termo novo na lista vale já, sem religar o Tasks: relê o arquivo e descarta o guardado.

        Na dúvida, protege: sem leitura boa, valem os termos anteriores, e sem eles tudo conta como restrito. Termo que
        saiu do arquivo só deixa de valer quando a mesma leitura se repete por `STABLE` segundos."""
        path = self.cfg.get("terms")
        if not isinstance(path, str):
            return
        from . import precommit_hook
        with self._terms:  # quem chega junto espera o guardado sair, para não receber o que o termo novo esconde
            try:
                terms = precommit_hook.load_terms(path)
            except (OSError, ValueError):
                terms = None
            unknown = precommit_hook.unread(self.store.terms)
            kept = [] if unknown else self.store.terms
            if terms is None:
                self._shorter, terms = None, precommit_hook.UNREAD if unknown else kept
            elif set(kept) - set(terms) or unknown and not terms:
                if self._shorter is None or self._shorter[0] != terms:
                    self._shorter = terms, time.monotonic()
                if time.monotonic() - self._shorter[1] < precommit_hook.STABLE:
                    terms = precommit_hook.UNREAD if unknown and not terms else [*kept, *(term for term in terms if term not in kept)]
                else:
                    self._shorter = None
            else:
                self._shorter = None
            if terms != self.store.terms:
                self.store.terms = terms
                self.screens.restamp(self.stamp())
                self.steady.forget()

    def reading(self, name):
        """O que lê cada tela guardada. Plugins separados: sem a parte, ImportError."""
        store, cfg = self.store, self.cfg
        if name == "decisoes":
            from . import decisions
            return lambda: decisions.overview(store, cfg, wait=False)
        if name == "testes":
            from . import authors, duels

            def tests():
                data = duels.overview(cfg, wait=False)
                authors.sign(store, data["duelos"])
                return dict(data, quem=testers(store, cfg))
            return tests
        if name == "agentes-conversas":
            from . import agents_talks
            return lambda: agents_talks.listing(store, cfg)
        from . import agents_screen
        read = {"agentes": agents_screen.cards, "agentes-esperas": agents_screen.waiting_for_you,
                "agentes-entregas": agents_screen.deliveries}[name]
        return lambda: read(store, cfg)

    def screen(self, name, wait=None):
        """Leitura de tela guardada; a marca junta o quadro, os turnos, os testes e o que ela marcou nas Decisões."""
        if name.startswith("agentes"):
            self.fresh_terms()
        store, cfg = self.store, self.cfg

        def mark():
            from . import decisions, duels, recorded
            marked = ""
            for path in (decisions.STATE, recorded.PATH, *sorted((store.root / decisions.DISCARDS).glob("*.jsonl"))):
                try:  # `task answer` e `task decisao` só gravam aqui; pelo conteúdo, para uma regravação igual não contar
                    marked += hashlib.sha256((store.root / path).read_bytes()).hexdigest()
                except OSError:
                    pass
            return "%s %s %s %s" % (self.fingerprint(), rounds.signature(store), duels.signature(cfg), marked)
        read = self.reading(name)  # a releitura por trás também espera a junção: senão ficaria marcada como falha
        value = self.screens.get(name, lambda: self.steady.read(mark), lambda: self.steady.read(read), wait)
        if value and name in ("decisoes", "agentes-esperas"):  # a leitura guardada pode ser de antes do bloqueio
            hidden = company.blocked_cards(store, cfg)
            if name == "decisoes":
                from . import decisions
                return decisions.visible(value, hidden)
            return dict(value, esperas=[item for item in value.get("esperas", ()) if (item.get("card") or {}).get("id") not in hidden])
        return value

    def tests(self):
        """A tela Testes: o placar guardado com os textos do Docs, lidos a cada pedido."""
        data, texts = dict(self.screen("testes")), duel_texts(self.cfg)
        data["duelos"] = [dict(duel, texto=texts[duel["id"]]) if duel["id"] in texts else duel for duel in data["duelos"]]
        started = {duel["id"] for duel in data["duelos"] if duel["situacao"] in ("rodando", "terminado")}
        data["a_seguir"] = [item for item in texts.values() if item.get("situacao") == "a seguir" and item["id"] not in started]
        return data

    def warm(self):
        """Ao ligar, relê uma por vez as telas que já foram abertas. Nas outras, nada é carregado: o servidor fica leve."""
        for name in filter(self.screens.stored, SCREENS):
            try:
                self.screen(name)
            except Exception as error:  # a tela pede de novo e mostra o erro
                print("tela %s: %s" % (name, error), file=sys.stderr, flush=True)

    # Mudanças ---------------------------------------------------------------
    def fingerprint(self):
        digest = hashlib.sha256()
        root = self.store.root
        for name in WATCHED_DIRS:
            folder = root / name
            if not folder.is_dir():
                continue
            for entry in sorted(os.scandir(folder), key=lambda e: e.name):
                stat = entry.stat()
                digest.update(("%s/%s %d %d\n" % (name, entry.name, stat.st_mtime_ns, stat.st_size)).encode())
        for name in WATCHED_FILES:
            path = root / name
            if path.is_file():
                stat = path.stat()
                digest.update(("%s %d %d\n" % (name, stat.st_mtime_ns, stat.st_size)).encode())
        return digest.hexdigest()[:16]

    # Leitura ----------------------------------------------------------------
    def base(self):
        return company.local_base(self.cfg)

    def _ref_path(self, target):
        return company.ref_path(self.base(), target)

    def confidential_state(self, data):
        return company.confidential_state(self.base(), data)

    def state(self):
        tasks, roles = self.store.view(), self.tasks.roles()
        index = tree.index_of(tasks)
        open_questions = {}
        for task in tasks:
            data = task["data"]
            if data.get("tipo") == "pergunta" and not data.get("resposta") and roles.get(data.get("coluna")) not in ("concluido", "arquivado"):
                open_questions[data.get("sobre")] = open_questions.get(data.get("sobre"), 0) + 1
        moved = {}
        for entry in events.read_all(self.store.root):
            if entry.get("acao") == "mover" and entry.get("tarefa"):
                moved[(entry["tarefa"], entry.get("para"))] = entry.get("ts", "")
        items = []
        for task in tasks:
            data = task["data"]
            item = dict(self.tasks.brief(task, index), ordem=data.get("ordem", 0), revision=task["revision"],
                        atualizada=data.get("atualizada"), criada=data.get("criada"), papel=roles.get(data.get("coluna")))
            for key in ("refs", "sobre", "resposta", "pessoal", "size_manual"):
                if key in data:
                    item[key + ("_marcado" if key == "pessoal" else "")] = data[key]
            if not data.get("prioridade") and data.get("tipo") != "pergunta" and item["papel"] not in ("concluido", "arquivado"):
                value, reason = tree.priority(data, index)
                if value:
                    item["prioridade_regra"] = dict(valor=value, motivo=reason)
            since = moved.get((data["id"], data.get("coluna")))
            if since:
                item["coluna_desde"] = since
                if item["papel"] == "concluido":
                    item["concluida_em"] = since
            item["perguntas_abertas"] = open_questions.get(data["id"], 0)
            item["anexos_total"] = len(data.get("anexos", []))
            item["documentos_total"] = len(data.get("documentos", []))
            item["links_total"] = len(data.get("links", []))
            confidential = self.confidential_state(data)
            if confidential:
                item["confidencial"] = confidential
            items.append(item)
        active_path = self.store.root / "local" / "ativa.json"
        try:
            active = json.loads(active_path.read_text(encoding="utf-8")) if active_path.is_file() else None
        except ValueError:
            active = None
        summary = self.tasks.summary(active)
        cfg = self.store.config()
        planned = fronts.board_plans(self.store, tasks) if fronts else []
        if front_owner:
            front_owner.sign(self.store, items, tasks, self.cfg.get("machine"), planned)
        return dict(
            maquina=self.cfg.get("machine"), hoje=today().isoformat(), revisao=self.fingerprint(),
            base_confidencial=self.base() is not None, colunas=self.store.columns(),
            rotulos=cfg.get("rotulos", {}), tarefas=items, epicos=summary["epicos"], ativa=active,
            prazos=summary["prazos"], perguntas=summary["perguntas"],
            eventos_pendentes=len(events.pending(self.store.root, months=2)),
            filtros_salvos=saved_filters.listing(self.store),
            assuntos=[dict(id=item["id"], nome=item["nome"]) for item in subjects.listing(self.store)],
            frentes=front_owner.every(self.store, planned) if front_owner else planned,
            mapa_ocultos=self.map_hidden(tasks, planned),
            mapa=fronts.cover(self.store, self.docs()) if fronts else [],
            tela_equipe=team_screen.available(),
        )

    def marked(self, sources, outside=()):
        """(marca, data da gravação mais nova) dos arquivos que uma resposta lê. Usa `stat`: a listagem do Windows
        devolve data e tamanho antigos enquanto outro programa mantém o arquivo aberto."""
        root, digest, newest = self.store.root, hashlib.sha256(), 0
        limit = time.time_ns() + RECENT_NS  # data no futuro não conta: seguraria a resposta fora do guardado até chegar
        for path in itertools.chain(*(root.glob(pattern) for pattern in sources), outside):
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if stat.st_mtime_ns <= limit:
                newest = max(newest, stat.st_mtime_ns)
            digest.update(("%s %d %d\n" % (path, stat.st_mtime_ns, stat.st_size)).encode("utf-8", "surrogatepass"))
        return digest.hexdigest(), newest

    def outside_state(self):
        """O que o estado lê fora dos dados: o texto do Docs e, da base confidencial, o que existe em cada pasta."""
        found, base, docs = [], self.base(), self.docs()
        if docs:
            found.append(Path(docs) / "docs" / "frentes.json")
        for folder, inner, _ in os.walk(base) if base else ():
            inner[:] = [name for name in inner if name != ".git"]
            found.append(folder)  # arquivo criado, apagado ou renomeado muda a data da pasta
        return found

    def shared(self, name, build, mark=None):
        """A resposta pronta para enviar. Quem chega junto espera a mesma conta, desde que ela comece depois dele, e
        por isso não recebe nada anterior ao pedido. Com `mark`, ela também é guardada: só se repete quando muda o que a
        marca leu, o filtro, o dia, quando a pessoa grava ou depois de `STATE_AGE` segundos."""
        with self._guard:
            arrived = next(self._turns)
            slot = self._slots.setdefault(name, dict(lock=threading.Lock(), users=0, kept=None))
            slot["users"] += 1
        try:
            with slot["lock"]:
                value, newest = mark() if mark else (None, 0)
                key, kept = (self._writes, self.stamp(), today(), value), slot["kept"]
                if kept and kept["key"] == key and (kept["started"] > arrived or
                        mark and kept["settled"] and time.monotonic() - kept["time"] < STATE_AGE):
                    return kept["data"]
                started, settled = next(self._turns), time.time_ns() - newest > RECENT_NS
                data = json.dumps(build(), ensure_ascii=False).encode("utf-8")
                slot["kept"] = dict(key=key, started=started, settled=settled, time=time.monotonic(), data=data)
                return data
        finally:
            with self._guard:
                slot["users"] -= 1
                if not mark and not slot["users"]:  # sem marca, a resposta só vale para quem estava esperando
                    self._slots.pop(name, None)

    def forget_shared(self):
        """A pessoa gravou: o próximo pedido conta de novo, mesmo que uma conta ainda esteja em andamento."""
        self.steady.forget()
        with self._guard:
            self._writes += 1
            for slot in self._slots.values():
                slot["kept"] = None

    def map_hidden(self, tasks, planned):
        """O que o Mapa não mostra, pela regra da tela Agentes."""
        return company.hidden(self.store, self.cfg, tasks, planned)

    def docs(self):
        """Pasta do Docs desta máquina, ou None. Sem `plano` na configuração, nem procura."""
        from .general_docs import docs_root
        try:
            return docs_root(self.cfg["plano"] or {}) if "plano" in self.cfg else None
        except ValueError:
            return None

    def task(self, identifier):
        task = self.store.get(identifier)
        task["data"].pop("frente_dona", None)  # a dona que vale é a do estado, que conhece o plano e o que fica oculto
        index = tree.index_of(self.store.view())
        result = dict(task, resumo=self.tasks.brief(task, index), confidencial=self.confidential_state(task["data"]))
        from .materials import available
        result["anexos_indisponiveis"] = [item["id"] for item in task["data"].get("anexos", [])
                                          if item["local"] and not available(self.store, self.cfg, task["data"]["id"], item)]
        if task["data"].get("documentos_gerais"):
            from .general_docs import listing
            result["documentos_gerais"] = listing(self.store, self.cfg, task)
        if task["data"].get("tipo") != "pergunta":
            try:
                from . import card_docs
            except ImportError:  # plugins separados: sem a parte Docs, os documentos ligados aparecem sem abrir
                result["docs"] = dict(ligado=False, documentos=[dict(item, nome=Path(item["pagina"]).name, disponivel=False)
                                                                for item in task["data"].get("documentos", [])])
            else:
                result["docs"] = card_docs.shown(self.store, self.cfg, task["data"], index)
        complement = self.tasks.complement(identifier) if self.base() else None
        if complement:
            result["complemento"] = complement
        refs = {}
        for ref in task["data"].get("refs", []):
            if ref.startswith("confidencial:"):
                path = self._ref_path(ref.split(":", 1)[1])
                refs[ref] = path.read_text(encoding="utf-8", errors="replace")[:MAX_REF_BYTES] if path else None
        result["referencias"] = refs
        try:
            from .memory_links import entries, related
        except ImportError:  # plugins separados: sem a parte da Memória, o card só não mostra os registros
            entries = None
        if entries and task["data"].get("memorias"):
            try:
                records = entries(self.cfg["memory_root"]) if self.cfg.get("memory_root") else {}
            except (OSError, ValueError):
                records = {}
            result["memorias"] = related(task["data"], records)
        children = [t for t in self.store.view() if t["data"].get("pai") == identifier]
        result["filhos"] = [self.tasks.brief(t, index) for t in children]
        if task["data"].get("tipo") != "pergunta":
            result["horas"] = sheet.recorded_hours_by_task(self.store.root).get(task["data"]["id"], {})
            result["conversas"] = rounds.task_conversations(self.store, task["data"]["id"])
            from . import model_usage
            result["uso_modelos"] = model_usage.by_task(self.store, task["data"]["id"])
        return result

    def activity(self):
        """Conversas de agente recentes por tarefa: estado (trabalhando, terminou...) e última rodada."""
        return dict(conversas=rounds.by_task(self.store, hours=ACTIVITY_HOURS))

    def resume(self, identifier):
        return dict(texto=rounds.resume_text(self.store, self.store.get(identifier)["data"]))

    def agent_list(self, include_done=False):
        """Visão Agentes (#739)."""
        from . import agents
        return dict(agentes=agents.board_list(self.store, include_done))

    def usage(self):
        """Contas do Claude na visão Agentes (#815)."""
        from . import accounts
        return accounts.overview(self.store, self.cfg.get("machine"))

    def working(self):
        """Quem trabalha agora e quantos cabem, na tela Fila. Uma falha aqui não esconde a fila."""
        from . import working
        try:
            return working.collect(self.store, self.cfg)
        except Exception as error:  # os arquivos lidos são de outros programas
            return dict(ligado=True, erro=str(error))

    def agent(self, key):
        """Ficha do agente `$n` (#738), pela chave do quadro."""
        from . import agents
        return agents.sheet(self.store, key)

    def sheet(self, day=None, week=False):
        day = day or today().isoformat()
        complement = self.tasks.complement if self.base() else None
        return (sheet.week_sheet if week else sheet.day_sheet)(self.store, day, complement)

    def week(self, day=None):
        """Captura sem sobreposição e atividade acumulada por dia, de segunda a domingo."""
        date = datetime.date.fromisoformat(day or today().isoformat())
        monday = date - datetime.timedelta(days=date.weekday())
        return dict(inicio=monday.isoformat(), dias=self._activity(monday))

    def _activity(self, first):
        """Atividade capturada em sete dias seguidos, a partir de `first`."""
        titles = {t["data"]["id"]: t["data"]["titulo"] for t in self.store.view()}
        machine = self.store.config().get("ficha", {}).get("maquina")
        days = []
        for offset in range(7):
            current = (first + datetime.timedelta(days=offset)).isoformat()
            windows, manual, _, intervals = sheet.window_records(self.store.root, current, machine)
            captured, informed, hours, timed = sheet.activity_totals(windows, manual, intervals)
            entries = [dict(tarefa=k, titulo=titles.get(k, k), horas=round(captured.get(k, 0), 6),
                            informado=round(informed.get(k, 0), 6), acumulado=round(hours[k], 6))
                       for k in sorted(hours, key=lambda k: (-captured.get(k, 0), k))]
            days.append(dict(data=current, horas=round(sum(captured.values()), 6),
                             informado=round(sum(informed.values()), 6), informado_com_horario=round(len(timed) / 60, 6),
                             acumulado=round(sum(hours.values()), 6), tarefas=entries))
        return days

    def plan(self, day=None):
        """Aba Limites da Semana (#965): contas, o próximo card de cada plano, o dia `day` (sem ele, hoje) e os sete seguintes."""
        from . import plan
        current = today().isoformat()
        return plan.week(self.store, datetime.date.fromisoformat(day or current).isoformat(), current, self.cfg.get("machine"))

    def calendar(self, first=None, last=None):
        """O período da tela Calendário, lido só quando ela pede. As decisões vêm da mesma leitura guardada da tela Decisões."""
        from . import calendar_data
        self.fresh_terms()
        return calendar_data.reading(self.store, self.cfg, first, last, lambda: self.screen("decisoes", CALENDAR_WAIT),
                                     lambda data: self.confidential_state(data) == "bloqueado")

    def history(self, limit=200):
        entries = events.read_all(self.store.root, months=2)
        pending = {e["id"] for e in events.pending(self.store.root, months=2)}
        shown = entries[-limit:]
        for entry in shown:
            entry["pendente"] = entry["id"] in pending
        return dict(total=len(entries), pendentes=len(pending), eventos=list(reversed(shown)))

    def reminders(self):
        """Lembretes elegíveis para o sino desta máquina, com destino, origem, item vinculado e,
        nos de agente, a frente do `$n`, o autor e a entrega no chat (#730)."""
        from . import agents, reminders
        index = {t["data"]["id"]: t["data"] for t in self.store.view()}
        label = lambda ident: dict(id=ident, numero=index[ident].get("numero"), titulo=index[ident].get("titulo")) \
            if ident in index else None

        everyone = agents.all_agents(self.store)  # uma leitura só, seja qual for o número de lembretes de agente
        numbers = [data["numero"] for data in everyone]
        repeated = {number for number in numbers if numbers.count(number) > 1}

        def agent(value):
            try:
                data = agents.get(self.store, value, everyone)
            except (KeyError, ValueError):
                return None
            return dict(numero=data["numero"], chave=data.get("_arquivo"),
                        referencia=agents.reference(data) if data["numero"] in repeated else "$%d" % data["numero"],
                        frente=label(data["frente"]) if data.get("frente") else None)

        items = []
        for item in reminders.for_board(self.store.root, self.cfg.get("machine")):
            target = item["destino"]
            entry = dict(id=item["id"], texto=item["texto"], destino=target, origem_maquina=item.get("maquina"),
                         origem=item.get("origem"), data=item.get("data"), criado=item["criado"], lido=item["lido"],
                         item=label(target["valor"]) if target["tipo"] in ("tarefa", "epico") else None,
                         tarefa=label(item["tarefa"]) if item.get("tarefa") else None)
            if target["tipo"] == "agente" and target["valor"].startswith("$"):
                entry["agente"] = agent(target["valor"])
                entry["entrega"] = dict(item["entregue_a"], ts=item["entregue"]) if item.get("entregue_a") else None
            if reminders.other_machine(item, self.cfg.get("machine")):
                entry["outra_maquina"] = True
            if item.get("autor"):
                entry["autor"] = item["autor"]
            items.append(entry)
        return dict(maquina=self.cfg.get("machine"), lembretes=sorted(items, key=lambda entry: entry["criado"]),
                    proximo=reminders.next_due(self.store.root, self.cfg.get("machine")))

    def metrics(self, days=7, machine=None):
        """Agregado do painel de métricas (o mesmo do `yabook metricas`) e as máquinas com resumos."""
        from . import flow, metrics, panel, reviews
        try:
            from . import issue_cost
        except ImportError:  # plugins separados: sem a parte do Fluxo Git
            issue_cost = None
        days = max(1, min(int(days), 366))
        files = (self.store.root / "metricas").glob("*.jsonl")
        machines = sorted({path.stem[8:] for path in files if len(path.stem) > 8})
        result = panel.build(metrics.read(self.store.root, days, machine or None))
        try:
            result["issues"] = issue_cost.by_issue(self.store, days) if issue_cost else None
            result["fluxo"] = flow.summarize(self.store, days, result["comandos"]["bypass"])
            result["planos"] = fronts.delivered(self.store, days) if fronts else None
            result["retro"] = reviews.trigger(self.store, self.cfg)
        except (OSError, ValueError):
            result["issues"] = result["fluxo"] = result["planos"] = result["retro"] = None
        return dict(result, periodo=days, maquina=machine or "", maquinas_disponiveis=machines)

    # Exportação -------------------------------------------------------------
    def export(self, output):
        """Página única somente leitura com os dados embutidos, sem servidor."""
        html = (SITE / "index.html").read_text(encoding="utf-8")
        css = (SITE / "app.css").read_text(encoding="utf-8")
        js = (SITE / "app.js").read_text(encoding="utf-8")
        state = self.state()
        completed = {item["id"] for item in state["tarefas"] if item["papel"] == "concluido"}
        reports = {data["id"]: data["relatorio_conclusao"] for task in self.store.view()
                   if (data := task["data"])["id"] in completed and data.get("relatorio_conclusao")}
        snapshot = dict(estado=state, semana=self.week(), ficha=self.sheet(), historico=self.history(),
                        horas_por_tarefa=sheet.recorded_hours_by_task(self.store.root), relatorios_conclusao=reports)
        payload = json.dumps(snapshot, ensure_ascii=False).replace("</", "<\\/")
        html = html.replace('<link rel="stylesheet" href="app.css">', "<style>\n%s\n</style>" % css)
        html = html.replace('<script src="app.js" defer></script>',
                            "<script>window.YABOOK_SNAPSHOT = %s;</script>\n<script>\n%s\n</script>" % (payload, js))
        for name in PANELS:
            text = (SITE / name).read_text(encoding="utf-8")
            if name.endswith(".css"):
                html = html.replace('<link rel="stylesheet" href="%s">' % name, "<style>\n%s\n</style>" % text)
            else:
                html = html.replace('<script src="%s" defer></script>' % name, "<script>\n%s\n</script>" % text)
        html = html.replace("{{TOKEN}}", "")
        icon = base64.b64encode((SITE / "icon.svg").read_bytes()).decode("ascii")
        html = html.replace('"icon.svg"', '"data:image/svg+xml;base64,%s"' % icon)
        path = Path(output).expanduser()
        if path.is_dir() or not path.suffix:
            path = path / "yabook-tasks.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        return dict(arquivo=str(path.resolve()), tarefas=len(snapshot["estado"]["tarefas"]))

# Quadro dentro da página: só do Tasks (`blob:` é o PDF do visualizador) e deste PC. Página de agente não leva o dela para a rede.
FRAMES = "frame-src 'self' blob: http://127.0.0.1:* http://localhost:*"


class Handler(BaseHTTPRequestHandler):
    server_version = "YABookTasks/1"
    board = None
    token = ""
    signing_key = b""  # assina só os endereços de `/api/mostras/arquivo`; sorteada a cada início, como o token
    port = DEFAULT_PORT
    held = None  # lista que recebe a resposta em vez da rede, enquanto `do_GET` confere se ela vale
    writer = None  # rotas de escrita registradas pela edição do site

    def log_message(self, *args):  # sem ruído no terminal
        pass

    def _allowed_host(self):
        host = (self.headers.get("Host") or "").lower()
        return host in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port)

    def _send(self, status, body, content_type="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else (
            json.dumps(body, ensure_ascii=False).encode("utf-8") if not isinstance(body, str) else body.encode("utf-8"))
        if self.held is not None:
            self.held.append((status, data, content_type, extra))
            return
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status, message):
        self._send(status, dict(error=message))

    def _strange_frame(self):
        """A recusa a uma página de agente que troca o próprio endereço (`?x`): em vez do erro, sai para um endereço que a política
        do Mapa barra, e ele põe a página de volta."""
        self._send(HTTPStatus.FORBIDDEN, '<script>location.replace("https://tasks.invalid/")</script>', "text/html; charset=utf-8",
                   {"Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'"})

    def _reject(self, status, message):
        # Lê o corpo antes de recusar: fechar o socket com dados não lidos envia RST,
        # e o navegador recebe erro de rede no lugar da mensagem.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if 0 < length <= MAX_BODY:
            self.rfile.read(length)
        return self._error(status, message)

    def do_GET(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/") or path == "/api/stream" or not self._allowed_host():
            return self._answer()

        def build():
            self.held = []
            try:
                self._answer()
                return self.held[0]
            finally:
                self.held = None
        self.board.fresh_terms()  # antes do guardado: na junção, a resposta sai sem passar pela rota
        # o acesso entra na chave: a resposta de quem tem o token não sai para quem não tem; arquivo baixado não fica guardado
        key = None if path in FILES else (self.path, self._valid_token())
        self._send(*self.board.steady.read(build, key, lambda answer: answer[0] != HTTPStatus.OK))

    def _answer(self):
        if not self._allowed_host():
            return self._error(HTTPStatus.FORBIDDEN, "Host não permitido")
        url = urlparse(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            if url.path in ("/memoria", "/api/map", "/api/query", "/api/memorias"):
                try:
                    from memory_runtime.core import Vault
                    from memory_runtime.map import html, map_data, query_map
                    from .memory_links import entries, origins
                except ImportError:  # plugins separados
                    return self._error(HTTPStatus.NOT_FOUND, "Parte Memória não instalada")
                root = self.board.cfg.get("memory_root")
                if not root:
                    return self._error(HTTPStatus.NOT_FOUND, "Memória não configurada")
                if url.path == "/api/memorias":
                    if not self._valid_token():
                        return self._error(HTTPStatus.FORBIDDEN, "Token da página inválido")
                    return self._send(HTTPStatus.OK, [dict(id=item["id"], titulo=item["title"])
                                                     for item in entries(root).values()])
                vault = Vault(root)
                if url.path == "/api/query":
                    return self._send(HTTPStatus.OK, query_map(vault, query.get("q", "")))
                data = map_data(vault, origins=origins(self.board.store), tasks_url="/")
                if url.path == "/api/map":
                    return self._send(HTTPStatus.OK, data)
                return self._send(HTTPStatus.OK, html(data).encode("utf-8"), "text/html; charset=utf-8",
                                  extra={"Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"})
            if url.path == "/api/anexo":
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                item, data = materials.read_attachment(self.board.store, self.board.cfg, query["tarefa"], query["id"])
                return self._send(HTTPStatus.OK, data, "application/octet-stream", extra={
                    "Content-Disposition": "attachment; filename*=UTF-8''" + quote(item["nome"], safe=""),
                })
            if url.path == "/api/documento":
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                try:
                    from . import card_docs
                except ImportError:  # plugins separados
                    return self._error(HTTPStatus.NOT_FOUND, "Parte Docs não instalada")
                name, data = card_docs.read(self.board.store, self.board.cfg, query["tarefa"], query["pagina"])
                return self._send(HTTPStatus.OK, data, "application/octet-stream", extra={
                    "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")})
            if url.path == "/api/docs" or url.path.startswith("/api/docs/"):
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                try:
                    from . import docs_screen
                except ImportError:  # plugins separados
                    return self._error(HTTPStatus.NOT_FOUND, "Parte Docs não instalada")
                return self._send(HTTPStatus.OK, docs_screen.answer(self.board.store, self.board.cfg, url.path, query))
            if url.path == "/api/estado":
                return self._send(HTTPStatus.OK, self.board.shared(
                    "estado", self.board.state, lambda: self.board.marked(STATE_SOURCES, self.board.outside_state())))
            if url.path == "/api/materiais":
                return self._send(HTTPStatus.OK, materials.listing(self.board.store, self.board.cfg))
            if url.path == "/api/lembretes":
                return self._send(HTTPStatus.OK, self.board.reminders())
            if url.path == "/api/anotacoes":
                return self._send(HTTPStatus.OK, dict(anotacoes=notes.listing(self.board.store)))
            if url.path.startswith("/api/anotacao/"):
                return self._send(HTTPStatus.OK, notes.get(self.board.store, unquote(url.path[len("/api/anotacao/"):])))
            if url.path == "/api/conversas":
                return self._send(HTTPStatus.OK, self.board.shared("conversas", self.board.activity))
            if url.path in ("/api/conversas/lista", "/api/conversas/mensagens"):  # #859: trechos das transcrições locais
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                from . import conversations
                if url.path.endswith("lista"):
                    return self._send(HTTPStatus.OK, dict(conversas=conversations.listing(self.board.store, self.board.cfg.get("machine"))))
                return self._send(HTTPStatus.OK, conversations.messages(query.get("agente"), query.get("conversa")))
            if url.path == "/api/fila":
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                from . import work_queue
                folder = work_queue.folder(self.board.cfg)
                return self._send(HTTPStatus.OK, self.board.shared(
                    "fila", lambda: dict(work_queue.overview(folder), agora=self.board.working())))
            if url.path == "/api/avisos/decisoes":
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                from . import decision_alert
                return self._send(HTTPStatus.OK, decision_alert.read(self.board.config))
            if url.path == "/api/decisoes":
                if not self._valid_token():  # traz trechos das conversas locais
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                return self._send(HTTPStatus.OK, self.board.screen("decisoes"))
            if url.path.startswith("/api/decisoes/"):  # a resposta inteira de uma decisão
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                from . import decisions
                self.board.fresh_terms()
                read = self.board.screen("decisoes")
                return self._send(HTTPStatus.OK, decisions.answer(self.board.store, self.board.cfg, read["decisoes"] + read["talvez_resolvidas"],
                                                                  unquote(url.path[len("/api/decisoes/"):])))
            if url.path == "/api/mostras":  # o que os agentes mostraram, para o painel Mapa (#1157)
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                from . import shown_screen
                self.board.fresh_terms()
                return self._send(HTTPStatus.OK, self.board.shared(
                    "mostras", lambda: shown_screen.overview(self.board.store, self.board.cfg, self.port, self.signing_key)))
            if url.path == "/api/mostras/arquivo":  # `<img>` e `<iframe>` não mandam o token: vale o endereço assinado da lista
                if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
                    return self._strange_frame() if self.headers.get("Sec-Fetch-Dest") == "iframe" else self._error(HTTPStatus.FORBIDDEN, "Origem não permitida")
                from . import shown_screen
                if not self._valid_token() and not shown_screen.signed(self.signing_key, query):
                    return self._error(HTTPStatus.FORBIDDEN, "Endereço vencido ou inválido; atualize a lista")
                self.board.fresh_terms()
                mime, data, extra = shown_screen.content(self.board.store, self.board.cfg, query.get("id"), self.port)
                return self._send(HTTPStatus.OK, data, mime, extra)
            if url.path == "/api/tela-agentes" or url.path.startswith("/api/tela-agentes/"):
                if not self._valid_token():  # traz trechos das conversas locais
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                try:
                    from . import agents_screen
                except ImportError:  # plugins separados: sem a parte de Agentes
                    return self._error(HTTPStatus.NOT_FOUND, "Parte Agents não instalada")
                part = url.path[len("/api/tela-agentes"):].strip("/")
                self.board.fresh_terms()
                if part.startswith("conversa/"):
                    from . import agents_talks
                    return self._send(HTTPStatus.OK, agents_talks.exchange(self.board.store, self.board.cfg, part.split("/", 1)[1]))
                if part.startswith("concluidas/"):  # só quando a pessoa abre a seção no painel Agentes
                    return self._send(HTTPStatus.OK, agents_screen.done(self.board.store, self.board.cfg, unquote(part.split("/", 1)[1])))
                name = "agentes-" + part if part else "agentes"
                if name in SCREENS:
                    return self._send(HTTPStatus.OK, self.board.screen(name))
                return self._send(HTTPStatus.OK, agents_screen.detail(self.board.store, self.board.cfg, unquote(part)))
            if url.path == "/api/equipe":  # nunca pelo guardado em disco: parte do que os cargos trazem só existe neste PC
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                if not fronts:
                    return self._error(HTTPStatus.NOT_FOUND, "Parte Agents não instalada")
                self.board.fresh_terms()
                return self._send(HTTPStatus.OK, team_screen.reading(self.board.store, self.board.cfg))
            if url.path == "/api/testes":
                if not self._valid_token():  # o resultado cita projetos deste computador
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                return self._send(HTTPStatus.OK, self.board.tests())
            if url.path.startswith("/api/retomar/"):
                if not self._valid_token():  # traz o fim das transcrições locais
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                return self._send(HTTPStatus.OK, self.board.resume(unquote(url.path[len("/api/retomar/"):])))
            if url.path == "/api/agentes":
                return self._send(HTTPStatus.OK, self.board.agent_list(query.get("concluidos") == "1"))
            if url.path == "/api/uso":
                return self._send(HTTPStatus.OK, self.board.usage())
            if url.path.startswith("/api/agente/"):
                return self._send(HTTPStatus.OK, self.board.agent(unquote(url.path[len("/api/agente/"):])))
            if url.path.startswith("/api/tarefa/"):
                return self._send(HTTPStatus.OK, self.board.task(unquote(url.path[len("/api/tarefa/"):])))
            if url.path == "/api/ficha":
                return self._send(HTTPStatus.OK, self.board.sheet(query.get("data"), query.get("semana") == "1"))
            if url.path == "/api/semana":
                return self._send(HTTPStatus.OK, self.board.week(query.get("data")))
            if url.path == "/api/plano":
                return self._send(HTTPStatus.OK, self.board.plan(query.get("data")))
            if url.path == "/api/calendario":
                if not self._valid_token():  # traz perguntas das conversas locais
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                first, last = query.get("inicio"), query.get("fim")
                return self._send(HTTPStatus.OK, self.board.shared("calendario %s %s" % (first, last), lambda: self.board.calendar(first, last)))
            if url.path == "/api/rotinas":
                from . import routines
                return self._send(HTTPStatus.OK, routines.week(self.board.store, self.board.cfg, query.get("data")))
            if url.path == "/api/rotinas/documento":
                if not self._valid_token():
                    return self._error(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
                from . import routines
                name, data = routines.document(self.board.store, self.board.cfg, query.get("vez"))
                return self._send(HTTPStatus.OK, data, "application/octet-stream", extra={
                    "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")})
            if url.path == "/api/estimativa":
                from . import calibration, estimate
                result = estimate.compare(self.board.store)
                result["regras"] = calibration.rules(self.board.store)
                return self._send(HTTPStatus.OK, result)
            if url.path == "/api/revisoes":
                from . import reviews
                return self._send(HTTPStatus.OK, reviews.listing(self.board.store))
            if url.path.startswith("/api/revisao/"):
                from . import reviews
                return self._send(HTTPStatus.OK, reviews.detail(self.board.store, unquote(url.path[len("/api/revisao/"):])))
            if url.path == "/api/metricas":
                days, machine = query.get("dias", 7), query.get("maquina")
                return self._send(HTTPStatus.OK, self.board.shared(
                    "metricas %s %s" % (days, machine), lambda: self.board.metrics(days, machine)))
            if url.path == "/api/historico":
                return self._send(HTTPStatus.OK, self.board.history(int(query.get("limite", 200))))
            if url.path == "/api/stream":
                return self._stream()
        except KeyError as error:
            return self._error(HTTPStatus.NOT_FOUND, str(error).strip("'\""))
        except ValueError as error:
            return self._error(HTTPStatus.BAD_REQUEST, str(error))
        except PermissionError:
            if not url.path.startswith("/api/mostras"):
                raise
            return self._error(HTTPStatus.SERVICE_UNAVAILABLE, "O registro do Mapa está em uso; tente de novo")
        return self._static(url.path)

    def _valid_token(self):
        return bool(self.token) and secrets.compare_digest(self.headers.get("X-YABook-Token", ""), self.token)

    def do_POST(self):
        if not self._allowed_host():
            return self._reject(HTTPStatus.FORBIDDEN, "Host não permitido")
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in ("http://127.0.0.1:%d" % self.port, "http://localhost:%d" % self.port):
            return self._reject(HTTPStatus.FORBIDDEN, "Origem não permitida")
        if not self._valid_token():
            return self._reject(HTTPStatus.FORBIDDEN, "Token da página ausente ou inválido; recarregue")
        if self.writer is None:
            return self._reject(HTTPStatus.NOT_FOUND, "Escrita indisponível")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Requisição grande demais")
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            self.board.steady.wait()
            try:
                status, result = self.writer(self.board, urlparse(self.path).path, body)
            finally:
                self.board.forget_shared()
        except (ValueError, KeyError) as error:
            return self._error(HTTPStatus.BAD_REQUEST, str(error).strip("'\""))
        except Exception as error:  # nunca derruba a conexão sem resposta
            return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "%s: %s" % (type(error).__name__, error))
        if status == HTTPStatus.OK and self.schedule_sync and urlparse(self.path).path != "/api/avisos/decisoes":  # só deste PC
            self.schedule_sync()
        return self._send(status, result)

    def _static(self, path):
        name = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
        if name not in SHELL:
            return self._error(HTTPStatus.NOT_FOUND, "Não encontrado")
        file = SITE / name
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type.endswith(("javascript", "json")):
            content_type += "; charset=utf-8"
        data = file.read_bytes()
        if name == "index.html":
            if self.schedule_sync:
                self.schedule_sync()
            data = data.replace(b"{{TOKEN}}", self.token.encode())
        extra = {"Service-Worker-Allowed": "/"} if name == "sw.js" else {"Content-Security-Policy": FRAMES} if name == "index.html" else None
        return self._send(HTTPStatus.OK, data, content_type, extra)

    def _stream(self):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        from . import duels, pc_situation, work_queue, working
        from .sync_worker import status
        firm = self.board.steady
        last, last_activity = firm.read(lambda: (self.board.fingerprint(), rounds.signature(self.board.store)))
        last_ping, last_served = time.monotonic(), firm.served
        if firm.served_lately():  # a página abriu com o guardado de antes da junção: recebe o aviso para reler
            last_served -= 1
        last_sync, last_pcs = None, dict(linhas=[], alerta=False)  # é assim que a página começa: vazio não é novidade
        queue = work_queue.folder(self.board.cfg)
        last_queue = (work_queue.signature(queue), working.marks(self.board.cfg))
        last_tests = duels.signature(self.board.cfg)
        watch = getattr(self.server, "decisions", None)
        last_decisions = watch and watch.mark
        try:
            self.wfile.write(("event: pronto\ndata: %s\n\n" % last).encode())
            self.wfile.flush()
            while not getattr(self.server, "stopping", False):
                time.sleep(getattr(self.server, "poll_seconds", POLL_SECONDS))
                if firm.merging():  # o aviso sai quando a junção acabar: antes, a página releria o guardado e não voltaria
                    continue
                sync_status = status(self.board.store) if self.schedule_sync else None
                if sync_status != last_sync:
                    last_sync = sync_status
                    self.wfile.write(("event: sync\ndata: %s\n\n" % sync_status).encode())
                    self.wfile.flush()
                pcs = pc_situation.panel(self.board.store.root)
                if pcs != last_pcs:
                    last_pcs = pcs
                    self.wfile.write(("event: pcs\ndata: %s\n\n" % json.dumps(pcs, ensure_ascii=False)).encode())
                    self.wfile.flush()
                queue_state = (work_queue.signature(queue), working.marks(self.board.cfg))
                if queue_state != last_queue:
                    last_queue = queue_state
                    self.wfile.write(b"event: fila\ndata: \n\n")
                    self.wfile.flush()
                tests_state = duels.signature(self.board.cfg)
                if tests_state != last_tests:
                    last_tests = tests_state
                    self.wfile.write(b"event: testes\ndata: \n\n")
                    self.wfile.flush()
                if watch and watch.mark != last_decisions:
                    last_decisions = watch.mark
                    self.wfile.write(b"event: decisoes\ndata: \n\n")
                    self.wfile.flush()
                served, current = firm.served, firm.read(self.board.fingerprint)
                if current != last or served != last_served:
                    last, last_served = current, served
                    self.wfile.write(("event: mudou\ndata: %s\n\n" % current).encode())
                    self.wfile.flush()
                    continue
                activity = rounds.signature(self.board.store)
                if activity != last_activity:
                    last_activity = activity
                    self.wfile.write(b"event: conversas\ndata: \n\n")
                    self.wfile.flush()
                elif time.monotonic() - last_ping >= PING_SECONDS:
                    last_ping = time.monotonic()
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


def make_server(store, cfg=None, port=None, poll_seconds=POLL_SECONDS, writer=None, schedule_sync=None, config=None):
    """Cria o servidor sem iniciá-lo; porta 0 escolhe uma livre (testes)."""
    cfg = cfg or {}
    board = Board(store, cfg)
    board.config = config
    handler = type("BoundHandler", (Handler,), dict(board=board, token=secrets.token_urlsafe(24), signing_key=secrets.token_bytes(32),
                                                    writer=staticmethod(writer) if writer else None,
                                                    schedule_sync=staticmethod(schedule_sync) if schedule_sync else None))
    server = ThreadingHTTPServer(("127.0.0.1", DEFAULT_PORT if port is None else port), handler)
    server.daemon_threads = True
    server.poll_seconds = poll_seconds
    handler.port = server.server_address[1]
    return server


def serve(store, cfg=None, port=None, writer=None, schedule_sync=None, config=None):
    # O quadro aberto por um chat herdaria o id dele, e o que a pessoa faz na tela sairia como do agente.
    for variable, _ in agents.OWN_CONVERSATION:
        os.environ.pop(variable, None)
    libc = freed_memory.library()
    freed_memory.limit(libc)
    server = make_server(store, cfg, port or (cfg or {}).get("port") or DEFAULT_PORT,
                         writer=writer, schedule_sync=schedule_sync, config=config)
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print(json.dumps(dict(url=url, pid=os.getpid()), ensure_ascii=False), flush=True)
    from . import decision_alert
    screens = server.RequestHandlerClass.board.screens
    server.decisions = decision_alert.Watch(store, cfg, url, changed=lambda: screens.drop("decisoes"), config=config)
    threading.Thread(target=server.decisions.run, args=(server,), daemon=True).start()
    threading.Thread(target=server.RequestHandlerClass.board.warm, daemon=True).start()
    threading.Thread(target=freed_memory.run, args=(libc, server), kwargs=dict(release=store.release), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stopping = True
        server.server_close()
    return dict(url=url, encerrado=True)


def start_background(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread
