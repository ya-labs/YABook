"""Quem trabalhou em cada card (card @1139): uma linha por turno de ajudante em `participacoes/AAAA-MM-<maquina>.jsonl`.

A linha é gravada quando o ajudante termina (`modelo_sombra.py --fim`) e traz só o gasto daquele turno: a soma dos turnos é o
total dele. O fim relê todos os turnos e troca a linha de cada um, nunca soma: vale a leitura com mais `respostas` e, no
empate, a mais recente (`lido`, a hora em que ela começou). A que falhou não vence uma boa. O mês é o do começo do turno. O que
não se sabe fica null.

`tarefa` é o card em que ele trabalhou no turno (`helper_card.py`) e só vale com prova: `origem_card` diz qual foi.
`pr_visto_em` traz, na ordem de `pr`, a hora em que cada PR apareceu para ele, para conferir com a criação no GitHub.
`card_do_chat` é o ativo na abertura, só informação. A linha antiga, sem `turno`, cobre o ajudante inteiro até ali, se tem
números, e guarda em `tarefa` esse card ativo: não é reescrita e não entra no gasto do card. Sem conseguir ler a gravação, a
linha sai com `turno` null e sem tokens, e some quando os turnos dela são lidos. `motivo` e `prova_do_motivo` ainda não são preenchidos. `acao`, `origem_acao` e `regra` são os da abertura e não mudam mais.

Só no turno de revisor, `resultado` (passou ou barrou), `barram`, `pr_revisado` e `commit_revisado` vêm da linha fixa do relatório
(`verdict.py`), com `origem_resultado` "hook" e `resultado_lido`, a hora da leitura. Origem preenchida e `resultado` null: a linha
veio e não valeu. Sem a linha, só o `commit_revisado` do pedido.

Com a base ocupada, a linha espera em `local/participacoes/` e entra no próximo fim de ajudante ou hook da conversa.
"""
import collections
import contextlib
import datetime
import functools
import hashlib
import json
import re
import uuid
from pathlib import Path

from . import events, helper_card, verdict
from .precommit_hook import find_terms
from .store import atomic_write

DIRECTORY = "participacoes"
PENDING = Path("local", DIRECTORY)
NO_ROLE = "sem cargo"
# Tabela fechada: os agentes do plugin. Fora dela, "sem cargo"; o texto do pedido nunca decide.
ROLES = {"yabook:desenvolvedor": "Desenvolvedor", "yabook:desenhista": "Desenhista de telas", "yabook:pesquisador": "Pesquisador",
         "yabook:revisor-as-cegas": "Revisor", "yabook:critico": "Crítico", "yabook:provador-real": "Provador real",
         "yabook:conferente-de-docs": "Conferente de documentação", "yabook:analista-de-gravacoes": "Analista de gravações"}
# A ação dita no pedido, quando o tipo não diz o cargo. As que não aparecem aqui não são de um cargo só. As três do fim são o
# `tipo_tarefa` das linhas anteriores à ação; "edicao" pode ser programar ou escrever.
ACTION_ROLES = {"programar": "Desenvolvedor", "revisar": "Revisor", "criticar": "Crítico", "provar": "Provador real", "ler": "Pesquisador",
                "revisao": "Revisor", "leitura": "Pesquisador"}
OPENING = ("card_do_chat", "sessao", "tool_use_id_pai", "cargo", "agent_type", "papel", "tipo_tarefa", "comeco")
ACTION = ("acao", "origem_acao", "regra")  # a ação dita na abertura e a versão da regra que a leu (`modelo_sombra.REGRA`)
DECIDED = ("tarefa", "origem_card", "frente", "size")
VERDICT = (*verdict.FIELDS, "origem_resultado", "resultado_lido")
COUNTS = ("respostas", "entrada", "cache_leitura", "cache_escrita", "saida")
# Rótulo do papel genérico que manda procurar a linha do veredito, que tem formato fixo. Não diz a ação dele, que segue "não sei".
REVIEW = re.compile(r"\s*(?:revis|review|audit|confer|cr[ií]tic|valid)", re.I)
LABEL = 60  # tamanho da descrição na abertura (`modelo_sombra.DESCRICAO`)
APPROVAL_DAYS = 7
UNKNOWN = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)  # horário que não se conhece vem antes
STAGES = ("ativo", "validacao", "concluido")  # papéis que contam: trabalho, revisão e conclusão


def _version():
    """Versão do plugin instalado; fora de uma instalação publicada, None."""
    try:
        found = json.loads((Path(__file__).resolve().parents[4] / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        return found["version"] if found["version"] != "0.0.0" else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def role_of(kind, action=None):
    """Cargo do ajudante para as telas, pelo tipo dele ou, no genérico, pela ação do pedido; "" quando nenhum dos dois diz."""
    kind = kind or ""
    if kind in ROLES:
        return ROLES[kind]
    try:
        from modelo_sombra import CARGOS, GENERICOS
    except ImportError:  # plugins separados
        CARGOS, GENERICOS = {}, ("", "general-purpose", "claude", "fork")
    if kind not in CARGOS and kind not in GENERICOS:  # tipo próprio de um projeto: o nome dele é o cargo
        name = kind.rpartition(":")[2].replace("-", " ").strip()
        return name[:1].upper() + name[1:]
    return ACTION_ROLES.get(CARGOS.get(kind) or action, "")


def shown_role(company, kind, action=None):
    """`role_of` com a barreira das telas (`company.Company`), no tipo como foi gravado e no nome pronto. None: não aparece."""
    role = role_of(kind, action)
    return None if company.text(kind, role) else role


def instant(value):
    """O instante de um horário com fuso; None quando ele é inválido ou não diz o fuso."""
    try:
        found = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return found if found.utcoffset() is not None else None


def _front(store, task):
    """Nome da frente do card, ou None. A regra de `fronts.identities`, sem ler os agentes: isto roda num hook."""
    if not task:
        return None
    try:
        from . import fronts
        items, groups = fronts.listing(store), fronts._plan_groups(store)
        planned = [(item, item["cards"]) for item in items]
        planned += [(item, plan["cards"]) for item in items for plan in groups.get(item["id"], ())
                    if plan["numero"] > 1 and plan.get("situacao") != "descartado"]
        return next((item["nome"] for item, cards in planned if task in [card["tarefa"] for card in cards]), None)
    except (ImportError, OSError, ValueError, KeyError, TypeError):  # plugins separados: sem a parte de Agentes
        return None


def proven(row, inherited=False):
    """O card da linha tem prova. Só essas entram no gasto por card; a herdada do turno anterior, só com `inherited`."""
    return bool(row.get("tarefa")) and row.get("origem_card") in helper_card.STEPS + (helper_card.INHERITED,) * inherited


def _decide(store, title, folder, turn, before, known):
    """O card e os PRs do turno; `before` é o card do anterior."""
    signals = dict(titulo=title if turn.get("turno") in (None, 1) else None, pasta=folder, anterior=before,
                   pedido=turn.get("pedido"), prs=turn.get("prs"))
    try:
        found = helper_card.decide(store, signals, known)
    except (OSError, ValueError, TypeError):  # sem decisão: a participação é gravada mesmo assim
        found = dict(tarefa=None, origem_card=None, size=None)
    pulls = {name: seen for name, seen in zip(helper_card.names(signals["prs"]), (signals["prs"] or {}).values())
             if not (store.terms and find_terms(name, store.terms))}
    return dict(found, pr=list(pulls) or None, pr_visto_em=list(pulls.values()) or None, frente=_front(store, found["tarefa"]))


def build_turns(store, tool_use_id, session, agent_type, parent, opening, measured, end=None, known=None, recorded=None):
    """Linhas do ajudante, uma por turno. `opening` é a da sombra ({} sem ela) e `measured`, a leitura do registro dele; `end`
    é a hora do fim do último turno; `recorded`, {turno: linha já gravada}, de onde o turno seguinte também herda. Sem os
    turnos (gravação que não abriu, ou fork), uma linha só."""
    fork = "fork" in (agent_type, opening.get("papel"))
    known = known or functools.lru_cache(maxsize=None)(functools.partial(helper_card.links, store))
    # Fork: só o título; a gravação dele pode repetir os pedidos, os PRs e os turnos do pai.
    turns = [dict(turno=1)] if fork else measured.get("turnos") or [dict(turno=None)]
    title = measured.get("titulo") or opening.get("descricao") or ""
    if title == opening.get("descricao") and len(title) >= LABEL:
        title = title.rpartition(" ")[0]  # a abertura corta o título: o último número pode estar pela metade
    if recorded is None:
        recorded = _recorded(store, None, tool_use_id).get(tool_use_id, {}) if len(turns) > 1 else {}
    rows, before = [], None
    place = helper_card.place_of(measured.get("pasta")) if _reviews(agent_type or opening.get("papel"), opening) else None
    seen = {}  # {PR: repositórios já citados com ele}
    for turn in turns:
        decided = _decide(store, title, measured.get("pasta"), turn, before, known)
        rows.append(build(store, tool_use_id, session, agent_type, parent, opening, dict(measured, **turn, titulo=title if turn.get("turno") == 1 else "",
                          repositorio=place, repositorios=seen), end if turn is turns[-1] else turn["fim"], decided))
        # o turno retomado fica no repositório do anterior: o da pasta é o da conversa e só vale no primeiro
        first = turn.get("turno") == 1
        place = verdict.place(title if first else "", turn.get("pedido") or "", place, seen, first)
        owner, _, number = (rows[-1]["pr_revisado"] or "").rpartition("#")
        if owner:  # o do veredito é certo
            place, seen[int(number)] = owner, {owner}
        before = joined(recorded.get(turn["turno"], rows[-1]), rows[-1])["tarefa"]
    return rows


def _reviews(agent_type, opening):
    return (agent_type == "yabook:revisor-as-cegas" or opening.get("tipo_tarefa") == "revisao"
            or not ROLES.get(agent_type) and bool(REVIEW.match(opening.get("descricao") or "")))


def build(store, tool_use_id, session, agent_type, parent, opening, measured, end=None, decided=None):
    """Uma linha. `measured` traz os números do turno, ou os do ajudante quando `turno` é null."""
    agent_type = agent_type or opening.get("papel") or None
    # Fork: não sabemos se o registro dele repete o histórico do pai, e os tokens e o começo do pai contariam de novo.
    fork = "fork" in (agent_type, opening.get("papel"))
    turn, began = measured.get("turno"), None if fork else measured.get("comeco")
    with contextlib.suppress(ValueError, TypeError):
        began = datetime.datetime.fromisoformat(began or opening.get("ts")).astimezone().isoformat(timespec="seconds")
    if end:
        end = datetime.datetime.fromisoformat(end).astimezone().isoformat(timespec="milliseconds")
    # nome de agente próprio de um projeto pode ter termo restrito, que pararia a sincronização inteira
    shown, role = None if store.terms and find_terms(agent_type or "", store.terms) else agent_type, ROLES.get(agent_type, NO_ROLE)
    reviews = _reviews(agent_type, opening)
    reviewed = dict(dict.fromkeys(VERDICT), commit_revisado=helper_card.commit(measured.get("pedido")) if reviews else None)
    if reviews and (found := verdict.read((measured.get("entregas") or {}).values(), measured.get("titulo") or "",
                                          measured.get("pedido") or "", measured.get("repositorio"), measured.get("repositorios") or {})):
        reviewed = dict(found, origem_resultado="hook", resultado_lido=measured.get("lido"))
        if store.terms and find_terms(reviewed["pr_revisado"] or "", store.terms):  # sem o nome do repositório, fica o número
            reviewed["pr_revisado"] = "#" + reviewed["pr_revisado"].rpartition("#")[2]
    return dict(
        **{field: (decided or {}).get(field) for field in (*DECIDED, "pr", "pr_visto_em")}, card_do_chat=opening.get("tarefa"), motivo=None, prova_do_motivo=None,
        sessao=hashlib.sha256(session.encode()).hexdigest() if session else None,  # a mesma de `tokens/`
        tool_use_id=tool_use_id, turno=turn, tool_use_id_pai=parent, cargo=role, agent_type=shown, papel=shown,
        **reviewed, tipo_tarefa=opening.get("tipo_tarefa"),
        **{field: opening.get(field) for field in ACTION}, modelo=measured.get("modelo_completo"),
        esforco=measured.get("esforco") or opening.get("esforco_real"), comeco=began, fim=end, lido=measured.get("lido"),
        como_terminou=measured.get("como_terminou"), fork=fork, leitura_falhou=bool(measured.get("leitura_falhou")),
        **{field: measured.get(field) if measured.get("respostas") and not fork else None for field in COUNTS}, versao=_version())


def record(store, machine, rows):
    """Guarda as linhas do ajudante e tenta gravar na hora, sem esperar a trava: ocupada, elas ficam para depois."""
    atomic_write(store.root / PENDING / (uuid.uuid4().hex + ".json"), "\n".join(map(_dump, rows)))
    with contextlib.suppress(BlockingIOError):
        with store.lock(0):
            drain(store, machine)


def drain(store, machine):
    """Leva para a base as linhas guardadas. Pede a trava de quem chama; a que falhar fica para a próxima vez."""
    for path in (store.root / PENDING).glob("*.json"):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            _put(store.root, machine, [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n")])
            path.unlink()


def _numbered(row):
    return any(row.get(field) is not None for field in COUNTS)


def _failed(row):
    """Leitura que falhou e não trouxe número nenhum."""
    return row.get("leitura_falhou", True) and not _numbered(row)


def _read(row):
    """Quando a gravação foi lida. A linha sem `lido` leu no fim dela."""
    return instant(row.get("lido")) or instant(row.get("fim")) or UNKNOWN


def _reading(row):
    return not _failed(row), row.get("respostas") or 0, _read(row)


def _decision(row):
    """Card achado ou `ambiguo` vence `nenhum`, que vence a decisão que falhou. Entre os dois primeiros, a leitura com mais
    respostas; no empate, o card."""
    origin, answers = row.get("origem_card"), row.get("respostas") or 0
    rank = 0 if not origin else 1 if origin in (helper_card.NOTHING, helper_card.INHERITED) else 2
    return rank, answers, origin not in (helper_card.AMBIGUOUS, helper_card.NOTHING), _reading(row)


def _verdict(row):
    """A leitura mais nova que achou a linha do veredito; a que não achou não apaga."""
    return bool(row.get("origem_resultado")), instant(row.get("resultado_lido")) or UNKNOWN, row.get("resultado") or ""


def joined(left, right):
    """Das duas linhas do mesmo turno, a melhor leitura (`_reading`) com a melhor decisão do card (`_decision`) e o veredito
    (`_verdict`); no empate, a segunda. A decisão guardada não diz de qual leitura veio: com três versões divergentes, ela pode mudar com a ordem."""
    row, decided, reviewed = (max(right, left, key=key) for key in (_reading, _decision, _verdict))
    return dict(row, **{field: decided[field] for field in DECIDED if field in decided},
                **{field: reviewed.get(field) for field in VERDICT if reviewed.get("origem_resultado")})


def identity(row):
    """O que é uma linha só: ajudante e turno. 0 é a linha antiga, do ajudante inteiro; null, a de gravação que não abriu."""
    return row["tool_use_id"], row.get("turno", 0)


def _combined(rows):
    """{turno: linha} de um ajudante, sem contar duas vezes: a antiga, se tem números, cobre os turnos começados antes do fim
    dela, e a que não abriu some quando os turnos foram lidos depois."""
    found = {}
    for row in rows:
        turn = identity(row)[1]
        old = found.get(turn)
        # a versão anterior do plugin regrava a linha sem a ação: vale a primeira que a trouxe
        known = next((side for side in (old, row) if side and side.get("regra")), {})
        found[turn] = dict(joined(old, row), **{field: old.get(field) for field in OPENING}, **{field: known.get(field) for field in ACTION}) if old else row
    at = lambda row, field: instant(row.get(field)) or UNKNOWN
    if 0 in found and _numbered(found[0]):
        found = {turn: row for turn, row in found.items() if not turn or at(row, "comeco") >= at(found[0], "fim")}
    if None in found and _reread(found, found[None]):
        del found[None]
    return found


def _reread(turns, blank):
    """Algum turno foi lido depois dessa linha sem turno?"""
    return any(turn and _read(row) >= _read(blank) for turn, row in turns.items())


def _put(root, machine, rows):
    """Junta as linhas do ajudante às que ele já tem nesta máquina: cada turno é trocado no lugar e mantém a abertura."""
    folder, machine, key = root / DIRECTORY, events._machine(machine), rows[0]["tool_use_id"]
    mark = ('"tool_use_id":%s' % json.dumps(key)).encode()  # só as linhas dele: quem ele abriu também cita a chamada
    files, places, known = {}, {}, []
    for path in sorted(folder.glob("????-??-%s.jsonl" % machine)):
        if mark in path.read_bytes():
            files[path] = path.read_text(encoding="utf-8").split("\n")[:-1]
            for index, line in enumerate(files[path]):
                if (row := _parsed(line)) and row.get("tool_use_id") == key:
                    places.setdefault(identity(row)[1], []).append((path, index))
                    known.append(row)
    final, changed = _combined(known + rows), set()
    for turn, spots in places.items():
        for path, index in spots:
            line = _dump(final[turn]) if turn in final and final[turn] not in known else None if turn not in final else files[path][index]
            if line != files[path][index]:
                files[path][index] = line
                changed.add(path)
    for turn, row in final.items():
        if turn not in places:
            path = folder / ("%s-%s.jsonl" % ((row["comeco"] or row["fim"])[:7], machine))
            if path not in files:
                files[path] = path.read_text(encoding="utf-8").split("\n")[:-1] if path.exists() else []
            files[path].append(_dump(row))
            changed.add(path)
    for path in changed:
        atomic_write(path, "".join(line + "\n" for line in files[path] if line is not None))


def _dump(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"))


def _parsed(line):
    try:
        row = json.loads(line)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def _recorded(store, machine, only=""):
    """{tool_use_id: {turno: linha}} de todas as máquinas, com as que ainda esperam nesta. `only`: as linhas que citam a chamada."""
    found = {}
    sources = [(path.stem[8:], path) for path in sorted((store.root / DIRECTORY).glob("*.jsonl"))]
    sources += [(events._machine(machine), path) for path in sorted((store.root / PENDING).glob("*.json"))]
    for origin, path in sources:
        try:
            lines = path.read_text(encoding="utf-8").split("\n")
        except OSError:
            continue
        for row in filter(None, map(_parsed, (line for line in lines if only in line))):
            if row.get("tool_use_id") and row.get("fim"):
                found.setdefault(row["tool_use_id"], []).append(dict(row, maquina=origin))
    return {key: _combined(rows) for key, rows in found.items()}


def uses(store, machine=None):
    """{cargo: quantos ajudantes terminaram}. None enquanto nada foi gravado: a conta ainda não começou."""
    return dict(sum(uses_by_machine(store, machine).values(), collections.Counter())) or None


def uses_by_machine(store, machine=None):
    """{máquina: {cargo: quantos ajudantes terminaram}}. Cada ajudante conta uma vez, na máquina em que rodou."""
    found = {}
    for turns in _recorded(store, machine).values():
        first = next(iter(turns.values()))
        found.setdefault(first["maquina"], collections.Counter())[first.get("cargo") or NO_ROLE] += 1
    return found


def by_card(store, company, machine=None):
    """{card: [(cargo ou "", conversa que abriu, em sha256)]} dos ajudantes que terminaram, só com prova do card. O cargo que
    `company` esconde sai ""."""
    found = {}
    for turns in _recorded(store, machine).values():
        for row in turns.values():
            if proven(row):
                who = shown_role(company, row.get("agent_type"), row.get("acao") if row.get("origem_acao") else row.get("tipo_tarefa")) or "", row.get("sessao")
                found.setdefault(row["tarefa"], []).append(who)
    return found


def of_task(store, task, machine=None, inherited=False):
    """Turnos de ajudante no card, com prova (`proven`), do mais antigo ao mais novo. `inherited` inclui os que só herdaram o
    card do turno anterior, que erram mais.

    O ajudante sem fim gravado (parado, com falha ou ainda trabalhando) aparece com o último `fim` null e os tokens lidos agora
    do registro dele. Isso só existe no PC em que ele rodou. O que já tem linha gravada só é lido de novo se aquela leitura
    falhou."""
    recorded = _recorded(store, machine)
    try:
        import modelo_sombra
    except ImportError:  # plugins separados: sem o registro da abertura
        modelo_sombra = None
    if modelo_sombra:
        from .conversations import _homes
        projects, links = _homes(), functools.lru_cache(maxsize=None)(functools.partial(helper_card.links, store))
        for key, opening in modelo_sombra.aberturas().items():
            known = recorded.get(key, {})
            failed = next((row for turn, row in known.items() if not turn and _failed(row) and not row.get("fork")
                           and not _reread(known, row)), None)  # fork fica sem tokens de propósito
            if known and not failed:
                continue
            # Sem registro do ajudante, nada prova que ele abriu: a chamada pode ter sido recusada.
            with contextlib.suppress(OSError, ValueError, TypeError, AttributeError):  # ficha estragada só esconde o próprio
                if transcript := modelo_sombra.registro_do_ajudante(projects, opening.get("sessao"), key):
                    meta = modelo_sombra.ficha(transcript)
                    rows = build_turns(store, key, opening.get("sessao"), meta.get("agentType"),
                                       modelo_sombra.chamada_do_pai(transcript, meta, opening), opening,
                                       modelo_sombra.medir(transcript, meta), failed and failed["fim"], links, known)
                    recorded[key] = _combined([*known.values(), *(dict(row, maquina=events._machine(machine)) for row in rows)])
    rows = [row for turns in recorded.values() for row in turns.values() if proven(row, inherited) and row["tarefa"] == task]
    return sorted(rows, key=lambda row: instant(row.get("comeco")) or instant(row.get("fim")) or UNKNOWN)


def _order(event):
    """Pelo instante, com fuso; os do mesmo segundo, na ordem em que foram gravados: o número do fim do id, não o texto (`-10` < `-9`)."""
    prefix, _, number = str(event.get("id") or "").rpartition("-")
    return instant(event.get("ts")) or UNKNOWN, prefix, int(number) if number.isdecimal() else 0


def _reason(store, task, roles):
    """Motivo da conclusão gravado no card; sem o campo, `entregue`, como no resto do Tasks. None quando o card não está
    mais em concluído: o motivo saiu dele, e o histórico não registrou a saída."""
    try:
        data = store.get(task)["data"]
    except (KeyError, ValueError, OSError):
        return None
    return data.get("motivo_conclusao", "entregue") if roles.get(data.get("coluna")) == "concluido" else None


def outcome(store, task, now=None):
    """Refeito e aprovado, calculados do histórico de etapas; nada é gravado.

    Refeito: voltou de revisão (papel `validacao`) ou de `concluido` para o trabalho (`ativo`), com a data de cada volta.
    Entrada, pronto e arquivado não contam: a volta que passa pela fila vale quando o trabalho recomeça. Aprovado: está em
    `concluido`, ou arquivado depois dele, há 7 dias sem voltar. O encerrado com motivo `cancelada` não conta.

    None quando o histórico não diz: sem movimento, com horário inválido, com etapa que saiu do quadro ou, no arquivado
    antes de o histórico guardar o motivo, sem saber se foi cancelado. Volta sem horário válido entra como None."""
    roles = {column["id"]: column["papel"] for column in store.columns()}
    last, done, since, reason, returns, moved, lost, unordered = None, False, None, None, [], False, False, False
    moves = [event for event in events.read_all(store.root) if event.get("acao") == "mover" and event.get("tarefa") == task]
    for event in sorted(moves, key=_order):
        at = event["ts"] if instant(event.get("ts")) else None
        unordered = unordered or not at
        before, after, moved = roles.get(event.get("de")), roles.get(event.get("para")), True
        lost = lost or not before or not after
        last = before if before in STAGES else last
        if after == "ativo" and last in ("validacao", "concluido"):
            returns.append(at)
        if after == "concluido":
            done, since = True, since if before == "concluido" else at
            reason = _reason(store, task, roles)
        elif after == "arquivado":
            done = True if before == "concluido" else done if before else None
            reason = event.get("motivo_conclusao") if before == "concluido" else reason
        else:
            done, since = False if after else None, None
        last = after if after in STAGES else last
    now = now or datetime.datetime.now().astimezone()
    if not moved or unordered or done is None or done and not since:
        approved = None
    else:
        approved = done and now - instant(since) >= datetime.timedelta(days=APPROVAL_DAYS)
        if approved and reason != "entregue" and reason != "repassada":
            approved = False if reason == "cancelada" else None
    return dict(refeito=bool(returns) if returns or moved and not lost and not unordered else None, voltas=returns, concluido_em=since, aprovado=approved)
