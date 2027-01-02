"""Comandos `task`: consulta e escrita sobre o `TaskStore`.

O agente interpreta o texto livre da pessoa e chama estes serviços com campos
estruturados; datas relativas são resolvidas aqui para não depender do modelo.
"""
import datetime
from difflib import SequenceMatcher
import json
import os
import re
import subprocess
import time
import uuid
import unicodedata
from pathlib import Path

from repo_identity import identity

from . import dependencies, epic_context, events, remote, subjects, tree
from .description import SHORT_TEXT, description_issues, description_template
from .materials import SAO_PAULO
from .precommit_hook import find_terms
from .store import Conflict, ORDER, TIPOS, atomic_write, now

WEEKDAYS = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")
CLOSED = ("concluido", "arquivado")
OPEN_WORK = ("pronto", "ativo", "validacao")
# O segundo grupo só existe em parte dos cards e não tem ordem fixa no arquivo; sem ele, o nome valeria num card e daria erro em outro.
SHOW_FIELDS = ORDER + ("body", "revision", "bloqueia", "complemento") + (
    "motivo_conclusao", "repassada_para", "memorias", "memorias_proposito", "contexto_epico_decisao", "maquina")
DEFAULT_RECIPIENT = "Você"


def validate_task_details(fields, *, required=False, location=""):
    prefix = location + "." if location else ""
    errors, template = [], None
    if required or "descricao" in fields:
        description = fields.get("descricao")
        if not isinstance(description, str) or not description.strip():
            errors.append(prefix + "descricao: informe o objetivo e o escopo da tarefa"
                          + (" no contrato Markdown" if required else ""))
            template = description_template("") if required else None
        elif required and (missing := description_issues(description)):
            errors.append(prefix + "descricao: fora do contrato. " + ". ".join(missing))
            template = description_template(description)
    if required or "size" in fields:
        size = fields.get("size")
        if type(size) is not int or not 1 <= size <= 5:
            errors.append(prefix + "size: informe um inteiro de 1 a 5")
    if "prioridade" in fields and (type(fields["prioridade"]) is not int or not 1 <= fields["prioridade"] <= 5):
        errors.append(prefix + "prioridade: informe um inteiro de 1 (mais urgente) a 5")
    if errors:  # uma recusa só, com tudo o que falta e o modelo para completar e repetir
        head = ("Acrescente ao seu texto só o que segue (troque cada comentário); o resto está certo e deve ser mantido"
                if len(str(fields.get("descricao") or "")) > SHORT_TEXT else "Modelo para completar (troque cada comentário pelo texto)")
        tail = f"\n\n{head}:\n\n{template}" if template else ""
        raise ValueError(". ".join(errors) + tail)


def pick_fields(shown, names):
    """Só os campos pedidos de `Tasks.show`, num nível só. O que `show` já resolve (assunto, dependências) vale sobre `data`."""
    card = {**shown["data"], **{key: value for key, value in shown.items() if key != "data"}}
    wanted = [name.strip() for name in names.split(",") if name.strip()]
    valid = list(dict.fromkeys((*SHOW_FIELDS, *card)))
    unknown = [name for name in wanted if name not in valid]
    if unknown or not wanted:
        raise ValueError(("Campo desconhecido: " + ", ".join(unknown) if unknown else "Informe ao menos um campo")
                         + ". Válidos: " + ", ".join(valid))
    return {name: card.get(name) for name in wanted}


def priority_key(data, value=None):
    """Ordem por prioridade e, em seguida, pela última alteração; sem prioridade vai para o fim.

    `value` é a prioridade calculada (`tree.priority`). O quadro repete esta ordem em `byPriority` (site/app.js).
    """
    changed = data.get("atualizada") or data.get("criada")
    recent = -datetime.datetime.fromisoformat(changed).timestamp() if changed else float("inf")
    return value or data.get("prioridade") or 9, recent, data.get("ordem") or 0, data["titulo"].casefold()


def question_recipient(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Informe o destinatário da pergunta")
    return DEFAULT_RECIPIENT if _plain(value) in ("pessoa", "voce") else value.strip()


def group_questions(questions):
    groups = {}
    for question in sorted(questions, key=lambda item: -item["dias"]):
        recipient = question["destinatario"]
        group = groups.setdefault(recipient.casefold(), dict(destinatario=recipient, perguntas=[]))
        group["perguntas"].append(question)
    return [groups[key] for key in sorted(groups)]


def _plain(text):
    return " ".join(unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold().split())


def today():
    return datetime.datetime.now().astimezone().date()


def parse_date(text, base=None, past=False):
    """Aceita AAAA-MM-DD, DD/MM[/AAAA], hoje, amanhã, +Nd e dia da semana.

    Sem ano, DD/MM é a próxima data (prazo); com `past`, a última (horas lançadas, pergunta enviada).
    O dia da semana segue a mesma regra: com `past`, o próprio dia é hoje; como prazo, é o da semana que vem."""
    base = base or today()
    value = _plain(str(text)).replace("-feira", "").replace(" feira", "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return datetime.date.fromisoformat(value).isoformat()
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", value)
    if match:
        day, month, year = int(match[1]), int(match[2]), match[3]
        if year:
            year = int(year) + (2000 if len(year) == 2 else 0)
            return datetime.date(year, month, day).isoformat()
        years = range(base.year, base.year - 9, -1) if past else range(base.year, base.year + 9)
        for candidate_year in years:  # 29/02 só existe em ano bissexto
            try:
                candidate = datetime.date(candidate_year, month, day)
            except ValueError:
                continue
            if candidate <= base if past else candidate >= base:
                return candidate.isoformat()
        raise ValueError("Data inexistente: %r" % text)
    if value == "hoje":
        return base.isoformat()
    if value in ("amanha",):
        return (base + datetime.timedelta(days=1)).isoformat()
    match = re.fullmatch(r"\+(\d+)d", value)
    if match:
        return (base + datetime.timedelta(days=int(match[1]))).isoformat()
    for prefix in ("proxima ", "proximo ", "na ", "no "):
        if value.startswith(prefix):
            value = value[len(prefix):]
    if value in WEEKDAYS:
        delta = -((base.weekday() - WEEKDAYS.index(value)) % 7) if past else (WEEKDAYS.index(value) - base.weekday()) % 7 or 7
        return (base + datetime.timedelta(days=delta)).isoformat()
    raise ValueError("Prazo não reconhecido: %r; use AAAA-MM-DD, DD/MM, hoje, amanhã, +Nd ou dia da semana" % text)


class Tasks:
    def __init__(self, store, cfg=None, origem="agente", merge_checker=None):
        self.store, self.cfg, self.origem = store, cfg or {}, origem
        # Para itens que não são épicos, o fluxo de issue confirma o merge antes da conclusão.
        if merge_checker is None:
            from .merge_check import can_conclude as merge_checker
        self.merge_checker = merge_checker
        self.merge_confirmed = False
        self.dependencies_confirmed = False

    def _caller(self):
        """Conversa que chamou a CLI; None quando não dá para saber ou quem age é a pessoa, no quadro."""
        if self.origem != "agente":
            return None
        from . import agents
        try:
            return agents.caller(self.store)
        except (OSError, ValueError):
            return None

    def front_owner(self, origin=None):
        """`{frente_dona: id}` da frente do chat que cria o card (#1129); vazio quando ele não tem uma."""
        origin = self._caller() if origin is None else origin
        if not origin:
            return {}
        try:
            from . import front_owner
        except ImportError:  # plugins separados: sem a parte de Agentes não há frente
            return {}
        try:
            front = front_owner.of_origin(self.store, origin)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):  # cadastro ilegível não impede criar o card
            return {}
        return {front_owner.FIELD: front} if front else {}

    def plan_warning(self, identifier):
        """Aviso do card criado sem escolha de plano (#1252); vazio quando não há o que decidir."""
        try:
            from . import front_choice
            return front_choice.warning(self.store, identifier)
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError):  # o card já existe: o aviso é extra
            return ""

    def _event(self, acao, origin=None, **fields):
        """Ação do agente entra analisada; a do quadro fica pendente até `analyze`. `origin`: o `_caller` que já foi lido."""
        if self.origem == "agente":
            try:  # autoria: agente `$n`, provedor e conversa que chamaram a CLI (#693)
                from .agents import event_fields
                fields = {**event_fields(self.store, origin), **fields}
            except (OSError, ValueError):
                pass
        return events.record(self.store.root, self.cfg.get("machine"), self.origem, acao, **fields)

    # Apoio ----------------------------------------------------------------
    def roles(self):
        return {c["id"]: c["papel"] for c in self.store.columns()}

    def first_column(self, papel):
        ids = self.store.column_ids(papel)
        if not ids:
            raise ValueError("Quadro sem coluna com papel " + papel)
        return ids[0]

    def next_order(self, column, tasks=None):
        orders = [t["data"].get("ordem", 0) for t in (tasks or self.store.view()) if t["data"].get("coluna") == column]
        return max(orders, default=0) + 1

    def brief(self, task, index=None):
        data = task["data"]
        keys = ("id", "numero", "tipo", "nivel", "titulo", "descricao", "coluna", "pai", "assunto", "assuntos_secundarios", "tipo_trabalho", "projeto", "demanda", "issue", "prioridade", "size", "rodada", "prazo", "proximo_passo", "ficha",
                "aguardando", "aguardando_desde", "aguardando_em", "interrompido", "dependencias", "motivo_conclusao", "repassada_para")
        result = {k: data[k] for k in keys if k in data}
        result["maquina"] = data.get("maquina", "trabalho")
        if data.get("tipo") == "pergunta":
            result["destinatario"] = data.get("destinatario") or DEFAULT_RECIPIENT
            for key in ("sobre", "enviada_em"):
                if data.get(key):
                    result[key] = data[key]
        else:
            index = index if index is not None else {data["id"]: data}
            result["codigo"] = tree.code(data, index)
            if tree.personal(data, index):
                result["pessoal"] = True  # sem numeração da empresa: o código exibido é a issue
        return result

    def epics(self, tasks, index=None):
        """Épicos abertos com o progresso das histórias."""
        index, roles = index or tree.index_of(tasks), self.roles()
        result = []
        for task in tasks:
            data = task["data"]
            if data.get("nivel") != "epico" or roles.get(data.get("coluna")) == "arquivado":
                continue
            stories = [t["data"] for t in tasks if t["data"].get("pai") == data["id"]
                       and roles.get(t["data"].get("coluna")) != "arquivado"]
            done = sum(1 for d in stories if roles.get(d.get("coluna")) == "concluido")
            result.append(dict(self.brief(task, index), historias=len(stories), concluidas=done))
        return result

    def complement(self, identifier):
        base = self.cfg.get("confidential")
        path = Path(base) / "tarefas" / (identifier + ".md") if base else None
        return path.read_text(encoding="utf-8") if path and path.is_file() else None

    def find_terms_in(self, *texts):
        return find_terms("\n".join(t for t in texts if t), self.store.terms)

    def _check_text(self, *texts):
        hits = find_terms("\n".join(t for t in texts if t), self.store.terms)
        if hits:
            raise ValueError("Texto com termo confidencial (%s); mova para o complemento confidencial" % ", ".join(hits))

    # Consulta ---------------------------------------------------------------
    def summary(self, active=None):
        tasks, roles, day = self.store.view(), self.roles(), today()
        columns = {}
        for column in self.store.columns():
            columns[column["id"]] = dict(nome=column["nome"], papel=column["papel"], total=0)
        for task in tasks:
            if task["data"].get("coluna") in columns:
                columns[task["data"]["coluna"]]["total"] += 1
        review, index = self.review(tasks, duplicates=False), tree.index_of(tasks)
        current = [self.brief(t, index) for t in tasks if roles.get(t["data"].get("coluna")) == "ativo"]
        result = dict(hoje=day.isoformat(), ativas=current, epicos=self.epics(tasks, index),
                      prazos=review["atrasadas"] + review["proximas"], perguntas=review["perguntas"], colunas=columns)
        if active:
            result["tarefa_ativa"] = active
            if context := epic_context.for_task(index.get(active.get("id"), {}), index):
                result["contexto_epico"] = context
        return result

    def card_state(self, identifier):
        """O que decide a próxima ação do card, para quem acabou de gravar não precisar reler; vazio em pergunta."""
        task = self.store.get(identifier)
        data, roles = task["data"], self.roles()
        if data.get("tipo") == "pergunta":
            return {}
        questions = [dict(numero=q.get("numero"), titulo=q["titulo"], destinatario=q.get("destinatario") or DEFAULT_RECIPIENT)
                     for entry in self.store.list() if (q := entry["data"]).get("tipo") == "pergunta"
                     and q.get("sobre") == data["id"] and not q.get("resposta") and roles.get(q.get("coluna")) not in CLOSED]
        return dict(id=data["id"], revision=task["revision"], coluna=data["coluna"], proximo_passo=data.get("proximo_passo"),
                    aguardando=data.get("aguardando"), perguntas=questions)

    def show(self, identifier):
        task = self.store.get(identifier)
        result = dict(task, complemento=self.complement(identifier))
        if "anexos" in task["data"]:
            from .materials import attachment_stamp
            attachments = [
                dict(item, alterado_em=attachment_stamp(item["alterado_em"])) if "alterado_em" in item else item
                for item in task["data"]["anexos"]
            ]
            result["data"] = dict(task["data"], anexos=attachments)
        if task["data"].get("documentos_gerais"):
            from .general_docs import FIELD, excerpt, listing
            result[FIELD] = [excerpt(item, identifier) for item in listing(self.store, self.cfg, task)]
            result["data"] = {key: value for key, value in result["data"].items() if key != FIELD}
        data = task["data"]
        if data["tipo"] == "pergunta":
            result["data"] = dict(data, destinatario=data.get("destinatario") or DEFAULT_RECIPIENT)
        else:
            index, roles = tree.index_of(self.store.list()), self.roles()
            result["dependencias"] = [dependencies.describe(ref, index, roles) for ref in data.get("dependencias", [])]
            names = {item["id"]: item["nome"] for item in subjects.listing(self.store)}
            subject, owner = tree.subject(data, index, names)
            if subject:
                result["assunto"] = dict(id=subject, nome=names[subject])
                if owner != data["id"]:
                    result["assunto"]["herdado_de"] = owner
            if others := tree.secondary_subjects(data, subject, names):
                result["assuntos_secundarios"] = [dict(id=item, nome=names[item]) for item in others]
            result["bloqueia"] = [dependencies.describe(item["id"], index, roles) for item in index.values()
                                  if data["id"] in item.get("dependencias", [])]
        if result["complemento"] is None:
            result.pop("complemento")
        return result

    def search(self, query="", tipo=None, coluna=None, projeto=None, limit=20, nivel=None, pai=None, assunto=None,
               tipo_trabalho=None):
        needle = _plain(query)
        found, tasks = [], self.store.list()
        index = tree.index_of(tasks)
        if assunto:  # "-" traz os cards sem assunto próprio nem herdado
            known = {item["id"] for item in subjects.listing(self.store)}
            wanted = None if assunto == "-" else subjects.resolve(self.store, assunto)
        for task in tasks:
            data = task["data"]
            if (assunto or tipo_trabalho) and data.get("tipo") == "pergunta":
                continue
            secondary = False
            if assunto:
                primary = tree.subject(data, index, known)[0]
                secondary = primary != wanted
                if secondary and wanted not in tree.secondary_subjects(data, primary, known):
                    continue
            if tipo_trabalho and data.get("tipo_trabalho", "-") != tipo_trabalho:
                continue
            if tipo and data.get("tipo") != tipo or coluna and data.get("coluna") != coluna:
                continue
            if projeto and tree.inherited(data, index, "projeto") != str(projeto):
                continue
            if nivel and data.get("nivel") != nivel or pai and data.get("pai") != pai:
                continue
            haystack = _plain(" ".join(str(v) for key, v in data.items() if key != "frente_dona") + " " + task["body"])
            if needle in haystack:
                found.append((secondary, self.brief(task, index)))
        found = [item for _, item in sorted(found, key=lambda entry: entry[0])]  # assunto principal antes do secundário
        return dict(total=len(found), tarefas=found[:limit])

    def recent(self, limit=10):
        tasks = sorted(self.store.list(), key=lambda t: t["data"].get("atualizada", ""), reverse=True)
        index = tree.index_of(tasks)
        return [dict(self.brief(t, index), atualizada=t["data"].get("atualizada")) for t in tasks[:limit]]

    def _ready(self, tasks, index, recorte=None):
        """Tarefas que podem começar, na ordem de `priority_key`."""
        roles = self.roles()
        ready = []
        for task in tasks:
            data = task["data"]
            if (roles.get(data.get("coluna")) not in ("entrada", "pronto") or data.get("tipo") == "pergunta"
                    or data.get("nivel") == "epico" or data.get("aguardando")):
                continue
            if recorte and tree.personal(data, index) != (recorte == "pessoal"):
                continue
            if any(dependencies.describe(ref, index, roles).get("papel") != "concluido" for ref in data.get("dependencias", [])):
                continue
            ready.append(task)
        return sorted(ready, key=lambda task: priority_key(task["data"], tree.priority(task["data"], index)[0]))

    def queue(self, limit=3, recorte=None):
        """Próximas tarefas a começar, com a prioridade calculada e o motivo dela."""
        tasks = self.store.list()
        index = tree.index_of(tasks)
        ready = self._ready(tasks, index, recorte)
        keys = ("id", "numero", "titulo", "codigo", "coluna", "prioridade", "prioridade_motivo", "prazo", "size", "pessoal", "proximo_passo")
        shown = []
        for task in ready[:max(0, limit)]:
            value, reason = tree.priority(task["data"], index)
            item = dict(self.brief(task, index), **(dict(prioridade=value, prioridade_motivo=reason) if value else {}))
            shown.append({key: item[key] for key in keys if key in item})
        without = [task["data"] for task in ready if not tree.priority(task["data"], index)[0]]
        # Épicos que dariam prioridade a esses cards: o agente sugere a deles, e a pessoa confirma.
        epics = {}
        for data in without:
            epic = next((d for d in tree.chain(data, index)[1:] if d.get("nivel") == "epico"), None)
            if epic and not tree.ticket(data, index):
                epics.setdefault(epic["id"], dict(numero=epic.get("numero"), titulo=epic["titulo"], na_fila=0))["na_fila"] += 1
        return dict(total=len(ready), sem_prioridade=len(without), tarefas=shown,
                    epicos_sem_prioridade=sorted(epics.values(), key=lambda item: -item["na_fila"])[:5])

    def save_start(self, before, data, body, revision):
        """Grava o card e devolve (revisão, origem da escolha e posição na fila); origem vazia quando ele não está começando."""
        from . import choice
        roles = self.roles()
        if (roles.get(before) not in ("entrada", "pronto") or roles.get(data.get("coluna")) != "ativo"
                or data.get("nivel") == "epico" or data.get("tipo") == "pergunta"):
            return self.store.save(data, body, revision), {}
        chosen = self._choice(data["id"])  # a posição é a de antes de o card sair da fila
        saved = self.store.save(data, body, revision)
        choice.consume(self.store, self.origem)
        return saved, chosen

    def _choice(self, identifier):
        from . import choice
        tasks = self.store.list()
        ids = [task["data"]["id"] for task in self._ready(tasks, tree.index_of(tasks))]
        return dict(escolha=choice.source(self.store, identifier, self.origem),
                    posicao=ids.index(identifier) + 1 if identifier in ids else None)

    def suspected_duplicates(self, tasks, roles):
        by_day = {}
        for task in tasks:
            data = task["data"]
            if data.get("criada") and data["tipo"] != "pergunta" and roles.get(data["coluna"]) != "arquivado":
                day = datetime.datetime.fromisoformat(data["criada"]).astimezone(SAO_PAULO).date()
                by_day.setdefault(day, []).append(data)
        texts = {}
        def text(data, field):
            # Normaliza uma vez por tarefa: o início de sessão compara todos os pares do dia.
            if (data["id"], field) not in texts:
                texts[data["id"], field] = " ".join(re.findall(r"\w+", (data.get(field) or "").casefold()))
            return texts[data["id"], field]
        def similar(a, b, field):
            a, b = text(a, field), text(b, field)
            if min(len(a), len(b)) < 12:
                return False
            matcher = SequenceMatcher(None, a, b)
            # Os limites rápidos nunca ficam abaixo do ratio: só descartam pares que não chegariam a 0,8.
            return matcher.real_quick_ratio() >= .8 and matcher.quick_ratio() >= .8 and matcher.ratio() >= .8
        return [
            {"tarefa": original["id"], "tarefa_issue": linked["id"], "issue": linked["issue"]}
            for entries in by_day.values()
            for original in entries if not original.get("issue")
            for linked in entries if linked.get("issue") and original.get("pai") != linked["id"]
            and linked.get("pai") != original["id"]
            and (similar(original, linked, "titulo") or similar(original, linked, "descricao"))
        ]

    def review(self, tasks=None, stale_days=7, soon_days=2, duplicates=True):
        tasks, roles, day = tasks or self.store.list(), self.roles(), today()
        index = tree.index_of(tasks)
        result = dict(perguntas=[], atrasadas=[], proximas=[], sem_prazo=[], paradas=[], aguardando=[],
                      sem_size=[], sem_descricao=[], dependencias_pendentes=[], urgentes=[])
        for task in tasks:
            data, role = task["data"], roles.get(task["data"].get("coluna"))
            if data.get("tipo") == "pergunta":
                if not data.get("resposta") and role not in CLOSED:
                    sent = data.get("enviada_em")
                    created = data.get("criada")
                    start = (datetime.date.fromisoformat(sent) if sent else
                             datetime.datetime.fromisoformat(created).astimezone(SAO_PAULO).date() if created else day)
                    result["perguntas"].append(dict(self.brief(task, index), dias=max(0, (day - start).days)))
                continue
            if role in CLOSED:
                continue
            if role == "ativo" and data.get("dependencias"):
                pending = [item for ref in data["dependencias"] if (item := dependencies.describe(ref, index, roles)).get("papel") != "concluido"]
                if pending:
                    result["dependencias_pendentes"].append(dict(self.brief(task, index), dependencias=pending))
            if data.get("prioridade") == 1:
                result["urgentes"].append(data)
            if not data.get("size"):
                result["sem_size"].append(self.brief(task, index))
            if not (data.get("descricao") or "").strip():
                result["sem_descricao"].append(self.brief(task, index))
            if role != "validacao" and data.get("aguardando"):
                since = datetime.date.fromisoformat(data.get("aguardando_desde") or day.isoformat())
                result["aguardando"].append(dict(self.brief(task, index), dias=(day - since).days))
            if data.get("prazo"):
                due = datetime.date.fromisoformat(data["prazo"])
                if due < day:
                    result["atrasadas"].append(self.brief(task, index))
                elif (due - day).days <= soon_days:
                    result["proximas"].append(self.brief(task, index))
            else:
                result["sem_prazo"].append(self.brief(task, index))
            updated = data.get("atualizada")
            if role in OPEN_WORK and updated:
                age = day - datetime.datetime.fromisoformat(updated).date()
                if age.days > stale_days:
                    result["paradas"].append(dict(self.brief(task, index), dias=age.days))
        result["urgentes"] = [self.brief(dict(data=data), index) for data in sorted(result["urgentes"], key=priority_key)]
        for key in ("atrasadas", "proximas"):
            result[key].sort(key=lambda t: t["prazo"])
        result["aguardando"].sort(key=lambda t: -t["dias"])
        result["contexto_epicos"] = [
            dict(id=epic["id"], numero=epic.get("numero"), titulo=epic["titulo"], **status)
            for epic, status in epic_context.audit(index, roles, day, epic_context.days_limit(self.cfg))
        ]
        story_parents = {d.get("pai") for d in index.values() if d.get("nivel") == "historia"}  # uma volta só, e não uma por história
        result["historias_candidatas_a_epico"] = [
            self.brief(task, index) for task in tasks
            if task["data"].get("nivel") == "historia" and task["data"]["id"] in story_parents
        ]
        if duplicates:  # compara textos aos pares: caro para quem não usa
            result["possiveis_duplicatas"] = self.suspected_duplicates(tasks, roles)
        result["perguntas_por_destinatario"] = group_questions(result["perguntas"])
        return result

    def focused_questions(self, identifier, questions, index=None):
        index = index if index is not None else tree.index_of(self.store.list())
        identifier = self.store.resolve(identifier)
        if identifier not in index:
            raise KeyError("Tarefa inexistente: " + identifier)
        focus = {item["id"] for item in tree.chain(index[identifier], index)}
        return [q for q in questions if q.get("sobre") in focus or any(
            item["id"] == identifier for item in tree.chain(index.get(q.get("sobre")), index)
        )]

    # Escrita ----------------------------------------------------------------
    def _asker(self, data, before=None):
        """Guarda quem fez a pergunta do card quando o agente cria uma ou muda a espera dele."""
        before = before or {}
        step = data.get("proximo_passo")
        if not (data.get("tipo") == "pergunta" and not before
                or data.get("aguardando") and data.get("aguardando") != before.get("aguardando")
                or step != before.get("proximo_passo") and (data.get("aguardando") or "?" in str(step or ""))):
            return
        if self.origem != "agente":
            if data.get("aguardando") and not before.get("aguardando"):
                data.pop("perguntado_por", None)  # espera nova, escrita pela pessoa; só reescrever o texto mantém o chat
            return
        from . import agents
        try:
            origin = agents.caller(self.store)
            found = agents.find_chat(self.store, origin.get("provedor"), origin.get("conversa")) if origin else None
        except (OSError, ValueError):
            origin = found = None
        if not origin or not origin.get("conversa"):
            data.pop("perguntado_por", None)  # a pergunta é nova: quem fez a anterior não responde por ela
            return
        who = dict(provedor=origin["provedor"], conversa=origin["conversa"])
        data["perguntado_por"] = dict(who, agente=agents.reference(found)) if found else who

    def add(self, tipo, titulo, coluna=None, prazo=None, body="", **fields):
        if tipo not in TIPOS:
            raise ValueError("Tipo inválido: %r" % (tipo,))
        code = (fields.get("demanda") if tipo == "demanda" else fields.get("projeto") if tipo == "projeto"
                else fields.get("demanda") or fields.get("projeto") if tipo == "especificacao" else None)
        if fields.get("assunto"):
            fields["assunto"] = subjects.resolve(self.store, fields["assunto"])
        if fields.get("assuntos_secundarios"):
            fields["assuntos_secundarios"] = subjects.resolve_many(self.store, fields["assuntos_secundarios"])
        identifier = fields.pop("id", None) or self.store.new_id(tipo, code, titulo)
        column = coluna or self.first_column("entrada")
        data = dict(fields, id=identifier, tipo=tipo, titulo=titulo, coluna=column, ordem=self.next_order(column))
        data.setdefault("maquina", events._machine(self.cfg.get("machine")))
        if prazo:
            data["prazo"] = parse_date(prazo)
        self._asker(data)
        origin, request = self._caller(), data.pop("pedido", None)  # a chave do pedido que criou fica no evento, não no card
        if "frente_dona" not in data:  # None, de quem cria sem ser o autor, deixa o card sem dona
            data.update(self.front_owner(origin or {}))
        with self.store.lock():
            if data.get("dependencias"):
                dependencies.validate(tree.index_of(self.store.list()), data)
            revision = self.store.save(data, body)
        self._event("criar", origin, tarefa=identifier, tipo=tipo, coluna=column, **(dict(pedido=request, revisao=revision) if request else {}))
        return dict(id=identifier, revision=revision, coluna=column)

    def moved(self, old, column, **fields):
        """Registra a troca de coluna do card já gravado; `old` são os dados de antes. False quando a coluna não mudou."""
        before, roles = old.get("coluna"), self.roles()
        if before == column:
            return False
        if roles.get(before) == "concluido" and roles.get(column) == "arquivado":
            fields["motivo_conclusao"] = old.get("motivo_conclusao", "entregue")  # some do card arquivado; o histórico guarda
        self._event("mover", tarefa=old["id"], de=before, para=column, **fields)
        return True

    def _adjustment_column(self, task, data, roles):
        """Entrega com PR que o agente devolve da validação vai para Ajustes (#918); None quando nada muda.

        Movimento da pessoa no quadro, chamado e issue com entrega parcial seguem como pedidos."""
        target = next((c["id"] for c in self.store.columns() if c["id"] == "ajustes" and c["papel"] == "ativo"), None)
        if (not target or data.get("coluna") == target or self.origem == "quadro" or not data.get("issue")
                or roles.get(task["data"].get("coluna")) != "validacao" or roles.get(data.get("coluna")) != "ativo"
                or "— Entrega parcial: PR" in task["body"] or tree.ticket(data, tree.index_of(self.store.list()))):
            return None
        return target

    def edit(self, identifier, changes=None, unset=(), append=None, expected_revision=None, *, cascade=True, chosen=True):
        if {"anotacoes", "anotacoes_seq", "anexos", "documentos_gerais"} & set(unset):
            raise ValueError("Use os comandos de anotação e anexos para alterar materiais da tarefa")
        with self.store.lock():
            task = self.store.get(identifier)
            if expected_revision and expected_revision != task["revision"]:
                raise Conflict("Tarefa mudou depois da leitura; recarregue antes de gravar: " + identifier)
            data = dict(task["data"])
            for key, value in (changes or {}).items():
                if key in ("id", "criada", "atualizada"):
                    raise ValueError("Campo não editável: " + key)
                if key == "destinatario":
                    value = question_recipient(value)
                elif key == "assunto" and value:
                    value = subjects.resolve(self.store, value)
                elif key == "assuntos_secundarios" and value:
                    value = subjects.resolve_many(self.store, value)
                elif key in ("prazo", "enviada_em") and value:
                    value = parse_date(value, past=key == "enviada_em")
                data[key] = value
            if "aguardando" in (changes or {}) and "aguardando_pergunta" not in changes:
                data.pop("aguardando_pergunta", None)
            if "size" in (changes or {}) and self.origem == "quadro":
                data["size_manual"] = True  # tamanho escolhido pela pessoa prevalece sobre a estimativa
            if "size" in unset:
                data.pop("size_manual", None)
            roles = self.roles()
            redirected = self._adjustment_column(task, data, roles)
            if redirected:
                data["coluna"], changes = redirected, dict(changes, coluna=redirected)
            reason = data.get("motivo_conclusao", "entregue")
            if {"motivo_conclusao", "repassada_para"} & (changes or {}).keys():
                if roles.get(data.get("coluna")) != "concluido":
                    raise ValueError("Motivo de conclusão exige uma coluna concluída")
                if reason != "repassada" and "repassada_para" not in changes:
                    data.pop("repassada_para", None)
            delivered = reason == "entregue"
            if (delivered and roles.get(data.get("coluna")) == "concluido" and roles.get(task["data"].get("coluna")) != "concluido"
                    and (data.get("nivel") != "epico" or "nivel" in unset)
                    and data.get("issue") and not self.merge_confirmed):
                for ref in data["issue"]:
                    state = self.merge_checker(ref)
                    if state is False:
                        raise ValueError("%s: a issue %s tem branch ou PR sem merge; integre o PR para concluir a tarefa"
                                         % (identifier, ref))
                    if state is None:
                        raise ValueError("%s: não foi possível confirmar no GitHub o PR da issue %s; tente de novo com rede"
                                         % (identifier, ref))
            # Retorno da validação ou do Concluído para trabalho abre uma nova rodada de ajuste.
            round_note = None
            if (changes and "rodada" not in changes and roles.get(task["data"].get("coluna")) in ("validacao", "concluido")
                    and roles.get(data.get("coluna")) == "ativo"):
                data["rodada"] = int(data.get("rodada") or 1) + 1
                columns = {c["id"]: c["nome"] for c in self.store.columns()}
                round_note = "Rodada %d: retorno de %s para %s." % (
                    data["rodada"], columns.get(task["data"].get("coluna"), task["data"].get("coluna")),
                    columns.get(data.get("coluna"), data.get("coluna")))
            if changes and "coluna" in changes and "ordem" not in changes and changes["coluna"] != task["data"].get("coluna"):
                data["ordem"] = self.next_order(changes["coluna"])
            for key in unset:
                data.pop(key, None)
            if "dependencias" in (changes or {}) and not self.dependencies_confirmed:
                dependencies.validate(tree.index_of(self.store.list()), data, task["data"].get("dependencias", []))
            body = task["body"]
            closing = roles.get(data["coluna"]) == "concluido" and roles.get(task["data"]["coluna"]) != "concluido"
            confirming = (changes or {}).get("cobertura_estimativa") == "completa"
            warning = None
            if delivered and ((closing and data.get("size")) or confirming):
                from .calibration import coverage_review
                if warning := coverage_review(self.store, data):
                    if data.get("cobertura_estimativa") == "completa":
                        data.pop("cobertura_estimativa")
                    if ("— " + warning) not in body:
                        body = _append_log(body, warning)
            if append:
                self._check_text(append)
                body = _append_log(body, append)
            if round_note:
                body = _append_log(body, round_note)
            self._asker(data, task["data"])
            before = task["data"].get("coluna")
            if chosen:
                revision, choice = self.save_start(before, data, body, task["revision"])
            else:
                revision, choice = self.store.save(data, body, task["revision"]), {}
            if not self.moved(task["data"], data["coluna"], **choice) and data.get("ordem") != task["data"].get("ordem"):
                self._event("reordenar", tarefa=identifier, coluna=data["coluna"], ordem=data.get("ordem"))
            changed = sorted(k for k in set(data) | set(task["data"])
                             if k not in ("coluna", "ordem", "atualizada", "criada") and data.get(k) != task["data"].get(k))
            if changed or append:
                self._event("editar", tarefa=identifier, campos=changed + (["registro"] if append else []))
            started = roles.get(data.get("coluna")) == "ativo" and roles.get(before) != "ativo"
        if started and data.get("pai"):
            self._start_ancestors(data)
        result = dict(id=identifier, revision=revision, coluna=data["coluna"])
        if warning:
            result["aviso_cobertura"] = warning
        if cascade and ("pessoal" in (changes or {}) or "pessoal" in unset):
            propagated = self.cascade_personal(data)
            if propagated:
                result["pessoal_descendentes"] = propagated
        return result

    def cascade_personal(self, data):
        """Leva a marca `pessoal` da tarefa (ou a falta dela) a todos os descendentes.

        Só regrava quem tem valor diferente; sem marca no ancestral, os descendentes voltam ao cálculo."""
        value = data.get("pessoal") if isinstance(data.get("pessoal"), bool) else None
        children = {}
        for task in self.store.list():
            if task["data"].get("pai"):
                children.setdefault(task["data"]["pai"], []).append(task["data"])
        label = ("@%s" % data["numero"]) if data.get("numero") else data["id"]
        note = ("Pessoal: %s, herdado de %s." % ("sim" if value else "não", label) if value is not None
                else "Pessoal volta ao cálculo, como em %s." % label)
        updated, pending, seen = [], [data["id"]], {data["id"]}
        with self.store.lock():
            while pending:
                for child in children.get(pending.pop(), []):
                    if child["id"] in seen:  # ciclo de `pai` não trava
                        continue
                    seen.add(child["id"])
                    pending.append(child["id"])
                    current = child.get("pessoal") if isinstance(child.get("pessoal"), bool) else None
                    if current == value:
                        continue
                    if value is None:
                        self.edit(child["id"], unset=["pessoal"], append=note, cascade=False)
                    else:
                        self.edit(child["id"], dict(pessoal=value), append=note, cascade=False)
                    updated.append(child["id"])
        return updated

    def _start_ancestors(self, data):
        """Item que entra em andamento leva a história e o épico acima, se ainda não começaram.

        Só propaga para frente: pai em teste, concluído ou arquivado fica onde está, e concluir
        as histórias nunca conclui o épico."""
        roles = self.roles()
        label = ("#%s" % data["numero"]) if data.get("numero") else data["id"]
        note = "Em andamento: %s começou (%s)." % (label, data.get("titulo") or data["id"])
        seen, parent = {data["id"]}, data.get("pai")
        while parent and parent not in seen and self.store.exists(parent):  # ciclo de `pai` não trava
            seen.add(parent)
            current = self.store.get(parent)["data"]
            if roles.get(current.get("coluna")) in ("entrada", "pronto"):
                self.edit(current["id"], dict(coluna=self.first_column("ativo")), append=note, chosen=False)
            parent = current.get("pai")

    def update_materials(self, identifier, operations=(), uploads=(), expected_revision=None):
        from . import materials

        with self.store.lock():
            task = self.store.get(identifier)
            identifier = task["data"]["id"]
            if expected_revision is not None and task["revision"] != expected_revision:
                raise Conflict("Tarefa mudou depois da leitura; recarregue antes de gravar: " + identifier)
            uploads = list(uploads)
            fields, blobs = materials.prepare(self.store, self.cfg, task, list(operations), uploads)
            materials.write_blobs(blobs)
            result = self.edit(identifier, fields, expected_revision=task["revision"])
            materials.drop_blobs(blobs)
            subjects.follow(self.store, identifier, subjects.renames(task["data"], uploads))
            return dict(result, anotacoes=fields.get("anotacoes", []), anexos=fields.get("anexos", []),
                        documentos_gerais=fields.get("documentos_gerais", []))

    def move(self, identifier, papel, note=None):
        return self.edit(identifier, dict(coluna=self.first_column(papel)), append=note)

    def forget(self, identifier, reason=None, *, changes=None, unset=(), append=None, expected_revision=None):
        """Arquiva sem apagar o arquivo nem o histórico."""
        note = "Arquivada: " + reason if reason else "Arquivada."
        fields = dict(changes or {}, coluna=self.first_column("arquivado"))
        with self.store.lock():
            result = self.edit(identifier, fields, unset, "\n".join(filter(None, (append, note))), expected_revision)
            self._event("arquivar", tarefa=result["id"], motivo=reason)
        return result

    def _session(self):
        """Conversa que pediu o start, para o hook não ligar a marca a outra (#978)."""
        from . import agents
        found = agents.caller(self.store).get("sessao")
        return dict(sessao=found) if found else {}

    def start(self, identifier, state_path, *, factors=None, reason=None):
        from .calibration import start_fields, start_notice
        fields = start_fields(factors, reason)
        task = self.store.get(identifier)
        if task["data"].get("tipo") == "pergunta":
            raise ValueError("Pergunta não pode ser tarefa ativa")
        role = self.roles().get(task["data"].get("coluna"))
        if task["data"].get("nivel") == "epico":
            if role in CLOSED:
                raise ValueError("Épico fechado não pode receber trabalho geral")
            if fields:
                raise ValueError("Registre fatores de estimativa na história ou tarefa de entrega")
            atomic_write(state_path, json.dumps(dict(epico=identifier, desde=now(), **self._session()), ensure_ascii=False) + "\n")
            result = dict(id=identifier, epico=identifier, movida_para=None)
            self._reminders(result, identifier)
            return result
        moved = None
        if role in ("entrada", "pronto"):
            moved = self.edit(task["data"]["id"], dict(fields, coluna=self.first_column("ativo")),
                              expected_revision=task["revision"])["coluna"]
        elif fields:
            raise ValueError("Registre os fatores antes de iniciar a tarefa")
        elif role in CLOSED:
            raise ValueError("Tarefa fechada não pode ser ativa; reabra movendo de coluna")
        elif task["data"].get("interrompido"):
            self.edit(task["data"]["id"], unset=("interrompido",), expected_revision=task["revision"])
        atomic_write(state_path, json.dumps(dict(id=identifier, desde=now(), **self._session()), ensure_ascii=False) + "\n")
        self._event("iniciar", tarefa=identifier)
        result = dict(id=identifier, movida_para=moved)
        if notice := start_notice(self.store.get(identifier)["data"]):
            result["aviso_estimativa"] = notice
        self._reminders(result, identifier)
        return result

    def _reminders(self, result, identifier):
        """Lembretes da tarefa ou do épico iniciado, mostrados com a origem sem trocar o próximo passo."""
        try:
            from . import reminders
        except ImportError:  # plugins separados: sem a parte do Tasks
            return
        found = reminders.for_task(self.store.root, reminders.chain_ids(self.store, identifier))
        if found:
            reminders.record_shown(self.store.root, self.cfg.get("machine"), found)
            result["lembretes"] = [reminders.line(item, self.store) for item in found]
            result["aviso_lembretes"] = reminders.NOTICE

    def _question_wait(self, task, *, start_wait=False, next_step=None):
        data = task["data"]
        changes = {"proximo_passo": next_step} if next_step is not None else {}
        unset = []
        roles = self.roles()
        marker = data.get("aguardando_pergunta")
        can_wait = roles.get(data["coluna"]) not in (*CLOSED, "validacao")
        if can_wait and (marker or (start_wait and not data.get("aguardando"))):
            questions = [
                q for entry in self.store.list() if (q := entry["data"]).get("tipo") == "pergunta"
                and q.get("sobre") == data["id"] and not q.get("resposta")
                and q.get("destinatario", DEFAULT_RECIPIENT) != DEFAULT_RECIPIENT
                and roles.get(q["coluna"]) not in CLOSED
            ]
            oldest = min(questions, key=lambda q: (q.get("criada", ""), q.get("numero", 0)), default=None)
            if oldest and oldest["id"] != marker:
                summary = " ".join(oldest["titulo"].split())
                if len(summary) > 100:
                    summary = summary[:99].rstrip() + "…"
                changes.update(aguardando=f"{oldest['destinatario']}: {summary}", aguardando_pergunta=oldest["id"])
            elif not oldest and marker:
                unset.extend(("aguardando", "aguardando_pergunta"))
        if changes or unset:
            self.edit(data["id"], changes, unset, expected_revision=task["revision"])

    def ask(self, question, about=None, *, recipient=DEFAULT_RECIPIENT, sent=None):
        fields = dict(destinatario=question_recipient(recipient))
        if sent:
            fields["enviada_em"] = parse_date(sent, past=True)
        with self.store.lock():
            task = self.store.get(about) if about else None
            if task:
                fields["sobre"] = task["data"]["id"]
            result = self.add("pergunta", question, **fields)
            if task and fields["destinatario"] != DEFAULT_RECIPIENT:
                self._question_wait(task, start_wait=True)
            return result

    def answer(self, identifier, text, *, next_step=None, expected_revision=None):
        if not text.strip():
            raise ValueError("Informe a resposta antes de encerrar a pergunta")
        with self.store.lock():
            question = self.store.get(identifier)
            if expected_revision and expected_revision != question["revision"]:
                raise Conflict("Pergunta alterada desde a leitura; atualize antes de responder")
            if question["data"].get("tipo") != "pergunta":
                raise ValueError("Somente perguntas recebem resposta")
            about = question["data"].get("sobre")
            if next_step is not None:
                if not next_step.strip():
                    raise ValueError("Informe a próxima ação confirmada")
                if not about:
                    raise ValueError("A pergunta não está vinculada a uma tarefa para atualizar o próximo passo")
                self._check_text(text, next_step)
            task = self.store.get(about) if about and (next_step is not None or self.store.exists(about)) else None
            result = self.edit(question["data"]["id"], dict(resposta=text), expected_revision=question["revision"])
            if task:
                self._question_wait(task, next_step=next_step.strip() if next_step is not None else None)
            return result

    def log(self, identifier, hours=None, note=None, day=None, machine=None, *, inicio=None, fim=None):
        from .sheet import manual_time

        self.store.get(identifier)
        duration = manual_time(hours, inicio, fim)
        self._check_text(note)
        date = parse_date(day, past=True) if day else today().isoformat()
        machine = machine or self.cfg.get("machine") or "local"
        entry = dict(tipo="manual", data=date, tarefa=identifier, ts=now(), **duration)
        if note:
            entry["obs"] = note
        path = self.store.root / "horas" / ("%s-%s.jsonl" % (date[:7], machine))
        with self.store.lock():
            path.parent.mkdir(exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._event("horas", tarefa=identifier, **duration)
        return entry

    def split_issues(self, apply=False, issue_info=None):
        """Uma issue por tarefa: a tarefa com várias issues vira mãe e cada issue ganha uma tarefa filha.

        A mãe mantém código, horas e histórico e passa a história; cada filha recebe a issue, o título e o
        Size dela no GitHub, e a coluna da mãe. Issue que já tem tarefa própria só sai da mãe."""
        if issue_info is None:
            issue_info = _issue_info
        tasks = [t for t in self.store.list() if t["data"].get("tipo") != "pergunta"]
        roles = self.roles()
        validation = self.store.column_ids("validacao")
        owned = {}
        for task in tasks:
            refs = task["data"].get("issue") or []
            if len(refs) == 1:
                owned[identity(refs[0])] = task["data"]["id"]
        plan = []
        for task in tasks:
            data = task["data"]
            refs = data.get("issue") or []
            if len(refs) < 2:
                continue
            children = []
            for ref in refs:
                if identity(ref) in owned:
                    children.append(dict(issue=ref, existente=owned[identity(ref)]))
                    continue
                title, size = issue_info(ref)
                column = data["coluna"]
                # Mãe concluída não leva filha sem PR integrado a Concluído: ela fica na primeira coluna de validação.
                if roles.get(column) == "concluido" and self.merge_checker(ref) is not True:
                    column = validation[0] if validation else column
                children.append(dict(issue=ref, titulo=title or ref, size=size, coluna=column))
            plan.append(dict(id=data["id"], titulo=data["titulo"], coluna=data["coluna"], filhas=children))
        if not apply:
            return dict(previa=plan, tarefas=len(plan))
        with self.store.lock():
            index = {t["data"]["id"]: t["data"] for t in self.store.list()}
            for item in plan:
                parent_data = self.store.get(item["id"])["data"]
                grand = index.get(parent_data.get("pai")) or {}
                # A mãe vira história, exceto quando já está sob uma história: aí as filhas ficam como irmãs dela.
                if parent_data.get("nivel") in ("epico", "historia") or grand.get("nivel") != "historia":
                    holder, changes = item["id"], ({} if parent_data.get("nivel") in ("epico", "historia") else dict(nivel="historia"))
                else:
                    holder, changes = grand["id"], {}
                child_level = "historia" if index.get(holder, parent_data).get("nivel") == "epico" and holder == item["id"] \
                    and parent_data.get("nivel") == "epico" else "tarefa"
                # A mãe perde as issues antes das filhas nascerem (a regra recusa gravar tarefa com várias issues).
                self.edit(item["id"], changes, ["issue"])
                for child in item["filhas"]:
                    if child.get("existente"):
                        continue
                    fields = dict(issue=[child["issue"]], pai=holder, nivel=child_level)
                    if child.get("size"):
                        fields["size"] = child["size"]
                    created = self.add("issue", child["titulo"], coluna=child.get("coluna") or item["coluna"],
                                       body=_append_log("", "Separada da tarefa %s: uma issue por tarefa." % item["id"]), **fields)
                    child["id"] = created["id"]
                self.edit(item["id"], {}, (), "Issues separadas em tarefas próprias: %s." % ", ".join(
                    c.get("id") or c["existente"] for c in item["filhas"]))
        return dict(aplicado=True, tarefas=len(plan), detalhes=plan)

    def clean(self, days=30, apply=False):
        roles, day, tasks = self.roles(), today(), self.store.list()
        old = []
        for task in tasks:
            data = task["data"]
            if roles.get(data.get("coluna")) == "concluido" and data.get("atualizada"):
                if (day - datetime.datetime.fromisoformat(data["atualizada"]).date()).days > days:
                    old.append(data["id"])
        groups = {}
        for task in tasks:
            data = task["data"]
            if roles.get(data.get("coluna")) == "arquivado":
                continue
            code = data.get("demanda") or (data.get("projeto") if data.get("tipo") == "projeto" else None)
            key = (data["tipo"], code) if code else ("titulo", _plain(data["titulo"]))
            groups.setdefault(key, []).append(data["id"])
        duplicates = [ids for ids in groups.values() if len(ids) > 1]
        archived = [self.move(i, "arquivado", note="Arquivada na faxina.")["id"] for i in old] if apply else []
        return dict(concluidas_antigas=old, duplicatas=duplicates, arquivadas=archived)


def _append_log(body, text):
    stamp = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    line = "- %s — %s" % (stamp, text.strip())
    if "## Registro" not in body:
        return (body.rstrip("\n") + "\n\n" if body.strip() else "") + "## Registro\n\n" + line + "\n"
    return body.rstrip("\n") + "\n" + line + "\n"


class SyncConflict(ValueError):
    """A integração requer revisão antes de uma nova tentativa."""

    def __init__(self, message, code="validacao", files=()):
        super().__init__(message)
        self.code = code
        self.files = list(files)


def sync(root, message="chore: atualiza tarefas", *, repository=None, confidential=None):
    """Commit local, pull com rebase e push; conflito aborta sem descartar nada."""
    from .store import TaskStore
    store = TaskStore(root)
    with store.lock():
        unlocked = _clear_stale_lock(root)
        result = _sync(store, root, message, repository=repository, confidential=confidential)
        return dict(result, trava_removida=True) if unlocked else result


STALE_LOCK_SECONDS = 600


def _git_running():
    """True também na dúvida: sem confirmar que não há Git rodando, a trava fica."""
    command = (["tasklist", "/FI", "IMAGENAME eq git.exe", "/FO", "CSV", "/NH"] if os.name == "nt"
               else ["pgrep", "-x", "git"])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return True
    if os.name == "nt":
        return bool(result.returncode) or "git.exe" in result.stdout.lower()
    return result.returncode != 1


def _clear_stale_lock(root):
    """Remove o `index.lock` de um Git encerrado no meio da gravação; sem isso, toda sincronização falha."""
    lock = Path(root) / ".git" / "index.lock"
    try:
        before = lock.stat()
        if time.time() - before.st_mtime < STALE_LOCK_SECONDS or _git_running():
            return False
        if lock.stat().st_mtime_ns != before.st_mtime_ns:
            return False
        lock.unlink()
        return True
    except OSError:
        return False


def _fix_numbers(store, git, confidential=None):
    """Máquinas que numeraram sem se ver repetem `@n`: corrige antes de publicar."""
    if not store.duplicate_numbers():
        return []
    changed = store.number_all(fix_duplicates=True, cfg=dict(confidential=confidential))
    folders = ["anexos-tasks/" + item["id"] for item in changed]  # o arquivo do anexo renomeado vai no mesmo commit
    git("add", "-A", "--", *["tarefas/%s.md" % item["id"] for item in changed],
        *[folder for folder in folders if (store.root / folder).is_dir()])
    git("commit", "-q", "-m", "chore: renumera tarefas com número repetido")
    return changed


def _fix_plan_numbers(store, git):
    """Como os `@n`: dois PCs que criaram plano sem se ver repetem o número; corrige antes de publicar."""
    try:
        from . import fronts
    except ImportError:  # plugins separados: sem a parte de agentes não há planos
        return []
    changed = fronts.renumber_plans(store)
    if changed:
        git("add", "--", *["frentes/planos/%s.json" % item["id"] for item in changed])
        git("commit", "-q", "-m", "chore: renumera planos com número repetido")
    return changed


STOPPED = ("Há uma integração Git em andamento no Tasks, e nada foi desfeito. Primeiro, guarde uma cópia da pasta do Tasks em outro lugar. "
           "Depois, termine com `git rebase --continue`; `git rebase --abort` também encerra, mas apaga o que foi gravado depois da parada. "
           "Se for uma junção, os comandos são os de `git merge`")


def _git_paths(root, git, *names):
    found = git("rev-parse", *(part for name in names for part in ("--git-path", name))).stdout.splitlines()
    return [Path(root) / path for path in found]


def _check_idle(root, git):
    if any(path.exists() for path in _git_paths(root, git, "rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD",
                                                "REVERT_HEAD")):
        raise SyncConflict(STOPPED)


def _own_rebase(root, git, mark):
    """Se o rebase em andamento é o desta chamada: a marca está na lista de passos que o Git guarda."""
    return any(path.is_file() and mark in path.read_text(encoding="utf-8", errors="replace")
               for path in _git_paths(root, git, "rebase-merge/done", "rebase-merge/git-rebase-todo"))


def _undo_rebase(root, git, mark, merged):
    """Desfaz o rebase desta chamada; com edição ou commit de outra pessoa no meio, nada é desfeito: o `--abort` apagaria.

    `merged` é a árvore que `merge_conflicts` montou. Sem ela, os arquivos têm de estar como o Git os deixou."""
    if not _own_rebase(root, git, mark):
        return
    onto, before = (path.read_text(encoding="utf-8").strip() for path in _git_paths(root, git, "rebase-merge/onto", "rebase-merge/orig-head"))
    commits = lambda tip: set(git("log", "--format=%at %ae %s", onto + ".." + tip).stdout.splitlines())
    conflicts = git("diff", "--name-only", "--diff-filter=U").stdout.strip()
    trees = [merged, "AUTO_MERGE" if conflicts else "HEAD"]
    untouched = any(not found.returncode and not found.stdout.strip()
                    for found in (git("diff", "--name-only", tree, "--", check=False) for tree in trees if tree))
    if not untouched or commits("HEAD") - commits(before) or git("rebase", "--abort", check=False).returncode:
        raise SyncConflict(STOPPED)


def _sync(store, root, message, *, repository=None, confidential=None):
    from . import precommit_hook, sync_data
    from .store import ensure_attributes
    git = lambda *a, check=True: remote.git(root, *a, check=check)
    _check_idle(root, git)  # antes da branch: no meio de um rebase não há branch, e o aviso seria outro
    if repository:
        accepted = remote.accepted_urls(repository)
        fetch_url = git("remote", "get-url", "origin", check=False).stdout.strip()
        push_urls = git("remote", "get-url", "--push", "--all", "origin", check=False).stdout.splitlines()
        if fetch_url not in accepted or len(push_urls) != 1 or push_urls[0] not in accepted:
            raise SyncConflict("Confira o remoto configurado do Tasks")
        if git("rev-parse", "--abbrev-ref", "@{upstream}", check=False).stdout.strip() != "origin/main":
            raise SyncConflict("Sincronização automática requer uma branch rastreando origin/main")
        if git("branch", "--show-current").stdout.strip() != "main":
            raise SyncConflict("Sincronização automática requer a branch main do Tasks")
        if (git("ls-files", "--", "local/").stdout.strip() or
                git("check-ignore", "-q", "local/", check=False).returncode):
            raise SyncConflict("A pasta local do Tasks precisa estar excluída do Git")
    ensure_attributes(root)
    terms = precommit_hook.load_terms(git("config", "--get", "yabook.terms", check=False).stdout.strip())
    held = sync_data.protect_rounds(root, git, confidential, terms)
    if held:
        raise SyncConflict("Rodadas com conteúdo restrito aguardam um complemento confidencial", "validacao")
    git("add", "-A")
    if terms and precommit_hook.staged_hits(terms, lambda *args: git(*args).stdout):
        raise SyncConflict("Há conteúdo restrito aguardando revisão no Tasks", "validacao")
    committed = None
    if git("diff", "--cached", "--name-only").stdout.strip():
        git("commit", "-q", "-m", message)
        committed = git("rev-parse", "--short", "HEAD").stdout.strip()
    if not git("remote").stdout.strip():
        return dict(commit=committed, pulled=False, pushed=False, estado="só neste PC")
    branch = git("branch", "--show-current").stdout.strip()
    upstream = git("rev-parse", "--abbrev-ref", "@{upstream}", check=False)
    if upstream.returncode:
        git("push", "-u", "origin", branch)
        return dict(commit=committed, pulled=False, pushed=True)
    if repository:
        git("fetch", "-q", "origin")
        _check_idle(root, git)  # outra pessoa pode ter começado um rebase enquanto a rede respondia
    held, merged, mark = [], "", "yabook-" + uuid.uuid4().hex
    marked = ("-c", "rebase.backend=merge", "-c", "rebase.instructionFormat=%s " + mark)
    try:
        pulled = (git(*marked, "rebase", "-q", "origin/main", check=False) if repository
                  else git(*marked, "pull", "--rebase", "-q", check=False))
        while pulled.returncode and _own_rebase(root, git, mark):
            joined, held = sync_data.merge_conflicts(root, git)
            if joined:
                merged = git("write-tree").stdout.strip()
            if not joined or (terms and precommit_hook.staged_hits(terms, lambda *args: git(*args).stdout)):
                break
            pulled = git("-c", "core.editor=true", "rebase", "--continue", check=False)
    except ValueError:  # prazo esgotado no meio: um rebase pela metade pararia todas as próximas sincronizações
        _undo_rebase(root, git, mark, merged)
        raise
    if pulled.returncode:
        _undo_rebase(root, git, mark, merged)
        _check_idle(root, git)
        if not held and git("status", "--porcelain").stdout.strip():
            # Um hook gravou sem a trava durante a rede: não há conflito, e a próxima tentativa inclui a gravação.
            raise ValueError("Os dados mudaram durante a sincronização; tente de novo")
        if not held:
            raise SyncConflict("Não foi possível integrar o remoto. Alterações locais preservadas.", "indisponivel")
        raise SyncConflict("Conflito ao integrar o remoto em %s. Alterações locais preservadas." % ", ".join(held),
                           "conflito", held)
    renumbered = _fix_numbers(store, git, confidential)
    plans = _fix_plan_numbers(store, git)
    ahead = git("rev-list", "--count", "@{upstream}..HEAD").stdout.strip()
    if ahead != "0":
        target = ("origin", "HEAD:refs/heads/main") if repository else ()
        git("push", "-q", *target)
    result = dict(commit=committed, pulled=True, pushed=ahead != "0")
    result = dict(result, planos_renumerados=plans) if plans else result
    return dict(result, renumeradas=renumbered) if renumbered else result


def set_policy(config_path, mode):
    from .init import read_config, write_config
    if mode not in ("automatic", "manual"):
        raise ValueError("Política deve ser automatic ou manual")
    full = read_config(config_path)
    if not full.get("tasks"):
        raise ValueError("YABook Tasks não configurado nesta máquina; rode task init")
    full["tasks"]["policy"] = mode
    write_config(config_path, full)
    return dict(policy=mode)


def _issue_info(ref):
    """Título e Size da issue no GitHub; (None, None) sem rede."""
    import subprocess
    match = re.fullmatch(r"([^/]+/[^#]+)#(\d+)", ref or "")
    if not match:
        return None, None
    try:
        result = subprocess.run(["gh", "issue", "view", match.group(2), "-R", match.group(1), "--json", "title"],
                                capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
        title = json.loads(result.stdout).get("title") if not result.returncode else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        title = None
    try:
        from .issueflow import issue_size
    except ImportError:  # plugins separados: sem a parte do Fluxo Git
        return title, None
    return title, issue_size(ref)
