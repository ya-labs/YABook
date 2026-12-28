"""Quem trabalhou em cada card (card @1139): uma linha por ajudante em `participacoes/AAAA-MM-<maquina>.jsonl`.

A linha é gravada quando o ajudante termina (`modelo_sombra.py --fim`) e trocada, nunca somada, quando ele é retomado
e termina de novo. O mês é o do começo. Card, frente, cargo e tipo são os da abertura. O que não se sabe fica null.

Com a base ocupada, a linha espera em `local/participacoes/` e entra no próximo fim de ajudante ou hook da conversa.
"""
import contextlib
import datetime
import hashlib
import json
import uuid
from pathlib import Path

from . import events
from .precommit_hook import find_terms
from .store import atomic_write

DIRECTORY = "participacoes"
PENDING = Path("local", DIRECTORY)
NO_ROLE = "sem cargo"
# Tabela fechada: os agentes do plugin. Fora dela, "sem cargo"; o texto do pedido nunca decide.
ROLES = {"yabook:desenvolvedor": "Desenvolvedor", "yabook:desenhista": "Desenhista", "yabook:pesquisador": "Pesquisador",
         "yabook:revisor-as-cegas": "Revisor", "yabook:critico": "Crítico", "yabook:provador-real": "Provador real",
         "yabook:conferente-de-docs": "Conferente de documentação", "yabook:analista-de-gravacoes": "Analista de gravações"}
OPENING = ("tarefa", "sessao", "tool_use_id_pai", "frente", "cargo", "agent_type", "tipo_tarefa", "size", "comeco")
COUNTS = ("entrada", "cache_leitura", "cache_escrita", "saida")
APPROVAL_DAYS = 7
STAGES = ("ativo", "validacao", "concluido")  # papéis que contam: trabalho, revisão e conclusão


def _version():
    """Versão do plugin instalado; fora de uma instalação publicada, None."""
    try:
        found = json.loads((Path(__file__).resolve().parents[4] / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        return found["version"] if found["version"] != "0.0.0" else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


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


def build(store, tool_use_id, session, agent_type, parent, opening, measured, end=None):
    """Linha do ajudante. `opening` é a da sombra ({} sem ela) e `measured`, a leitura do registro do ajudante."""
    agent_type = agent_type or opening.get("papel") or None
    began = measured.get("comeco") or opening.get("ts")
    if began:
        began = datetime.datetime.fromisoformat(began).astimezone().isoformat(timespec="seconds")
    task = opening.get("tarefa")
    return dict(
        tarefa=task, sessao=hashlib.sha256(session.encode()).hexdigest() if session else None,  # a mesma de `tokens/`
        tool_use_id=tool_use_id, tool_use_id_pai=parent, frente=_front(store, task), cargo=ROLES.get(agent_type, NO_ROLE),
        # nome de agente próprio de um projeto pode ter termo restrito, que pararia a sincronização inteira
        agent_type=None if store.terms and find_terms(agent_type or "", store.terms) else agent_type,
        tipo_tarefa=opening.get("tipo_tarefa"), size=opening.get("size"), modelo=measured.get("modelo_completo"),
        esforco=measured.get("esforco") or opening.get("esforco_real"), comeco=began, fim=end,
        como_terminou=measured.get("como_terminou"),
        **{field: measured.get(field) if measured.get("respostas") else None for field in COUNTS}, versao=_version())


def record(store, machine, row):
    """Guarda a linha e tenta gravar na hora, sem esperar a trava: ocupada, a linha fica para depois."""
    atomic_write(store.root / PENDING / (uuid.uuid4().hex + ".json"), json.dumps(row, ensure_ascii=False))
    with contextlib.suppress(BlockingIOError):
        with store.lock(0):
            drain(store, machine)


def drain(store, machine):
    """Leva para a base as linhas guardadas. Pede a trava de quem chama; a que falhar fica para a próxima vez."""
    for path in (store.root / PENDING).glob("*.json"):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            _put(store.root, machine, json.loads(path.read_text(encoding="utf-8")))
            path.unlink()


def newer(left, right):
    """A linha de fim mais recente das duas do mesmo ajudante; no empate, a segunda."""
    at = lambda row: datetime.datetime.fromisoformat(row["fim"])
    return right if at(right) >= at(left) else left


def _put(root, machine, row):
    """Uma linha por ajudante nesta máquina: a que já existe é trocada no lugar e mantém os campos da abertura."""
    folder, machine, key = root / DIRECTORY, events._machine(machine), row["tool_use_id"]
    path = folder / ("%s-%s.jsonl" % ((row["comeco"] or row["fim"])[:7], machine))
    mark = ('"tool_use_id":%s' % json.dumps(key)).encode()  # só a linha dele: quem ele abriu também cita a chamada
    known = next((item for item in folder.glob("????-??-%s.jsonl" % machine) if mark in item.read_bytes()), path)
    lines, found = (known.read_text(encoding="utf-8").split("\n")[:-1] if known.exists() else []), False
    for index, line in enumerate(lines):
        old = _parsed(line)
        if old and old.get("tool_use_id") == key:
            chosen = newer(old, row)
            lines[index], found = _dump(dict(chosen, **{field: old.get(field) for field in OPENING})), True
    if not found:
        lines.append(_dump(row))
    atomic_write(known, "\n".join(lines) + "\n")


def _dump(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"))


def _parsed(line):
    try:
        row = json.loads(line)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def _recorded(store, machine):
    """{tool_use_id: linha} de todas as máquinas, com as que ainda esperam nesta."""
    found = {}
    sources = [(path.stem[8:], path) for path in sorted((store.root / DIRECTORY).glob("*.jsonl"))]
    sources += [(events._machine(machine), path) for path in sorted((store.root / PENDING).glob("*.json"))]
    for origin, path in sources:
        try:
            lines = path.read_text(encoding="utf-8").split("\n")
        except OSError:
            continue
        for row in filter(None, map(_parsed, lines)):
            key = row.get("tool_use_id")
            if key and row.get("fim"):
                old = found.get(key)
                merged = dict(newer(old, row), **{field: old.get(field) for field in OPENING}) if old else row
                found[key] = dict(merged, maquina=origin)
    return found


def of_task(store, task, machine=None):
    """Participações do card, da mais antiga à mais nova.

    O ajudante sem fim gravado (parado, com falha ou ainda trabalhando) aparece com `fim` null e os tokens lidos agora do
    registro dele. Isso só existe no PC em que ele rodou; o que já tem linha gravada não é lido de novo."""
    recorded = _recorded(store, machine)
    rows = [row for row in recorded.values() if row.get("tarefa") == task]
    try:
        import modelo_sombra
    except ImportError:  # plugins separados: sem o registro da abertura
        modelo_sombra = None
    if modelo_sombra:
        from .conversations import _homes
        projects = _homes()
        for key, opening in modelo_sombra.aberturas().items():
            if opening.get("tarefa") != task or key in recorded:
                continue
            # Sem registro do ajudante, nada prova que ele abriu: a chamada pode ter sido recusada.
            with contextlib.suppress(OSError, ValueError, TypeError):  # registro ilegível não esconde os outros ajudantes
                if transcript := modelo_sombra.registro_do_ajudante(projects, opening.get("sessao"), key):
                    meta = modelo_sombra.ficha(transcript)
                    rows.append(dict(build(store, key, opening.get("sessao"), meta.get("agentType"),
                                           modelo_sombra.chamada_do_pai(transcript, meta, opening), opening,
                                           modelo_sombra.medir(transcript, meta)), maquina=events._machine(machine)))
    return sorted(rows, key=lambda row: datetime.datetime.fromisoformat(row["comeco"] or row["fim"]))


def _order(event):
    """Movimentos do mesmo segundo na ordem em que foram gravados: o número do fim do id, não o texto (`-10` < `-9`)."""
    prefix, _, number = str(event.get("id") or "").rpartition("-")
    return str(event.get("ts") or ""), prefix, int(number) if number.isdecimal() else 0


def outcome(store, task, now=None):
    """Refeito e aprovado, calculados do histórico de etapas; nada é gravado.

    Refeito: voltou de revisão (papel `validacao`) ou de `concluido` para o trabalho (`ativo`), com a data de cada volta.
    Entrada, pronto e arquivado não contam: a volta que passa pela fila vale quando o trabalho recomeça. Aprovado: está em
    `concluido`, ou arquivado depois dele, há 7 dias sem voltar.

    None quando o histórico não diz: sem movimento, ou com etapa que saiu do quadro e cujo papel não se conhece."""
    roles = {column["id"]: column["papel"] for column in store.columns()}
    last, done, since, returns, moved, lost = None, False, None, [], False, False
    for event in sorted(events.read_all(store.root), key=_order):
        if event.get("acao") != "mover" or event.get("tarefa") != task:
            continue
        before, after, moved = roles.get(event.get("de")), roles.get(event.get("para")), True
        lost = lost or not before or not after
        last = before if before in STAGES else last
        if after == "ativo" and last in ("validacao", "concluido"):
            returns.append(event["ts"])
        if after == "concluido":
            done, since = True, since if before == "concluido" else event["ts"]
        elif after == "arquivado":
            done = True if before == "concluido" else done if before else None
        else:
            done, since = False if after else None, None
        last = after if after in STAGES else last
    now = now or datetime.datetime.now().astimezone()
    if not moved or done is None or done and not since:
        approved = None
    else:
        approved = done and now - datetime.datetime.fromisoformat(since) >= datetime.timedelta(days=APPROVAL_DAYS)
    return dict(refeito=bool(returns) if returns or moved and not lost else None, voltas=returns, concluido_em=since, aprovado=approved)
