"""Edição mecânica pelo site: um salvamento explícito, validado antes de gravar.

Cada salvamento confere revisões e termos de todas as mudanças antes de escrever;
se algo falhar, nada é gravado. Depois aplica pela mesma biblioteca do agente,
com eventos de origem `quadro` (pendentes de análise), faz um commit no
repositório de dados e devolve um resumo em Markdown para a pessoa copiar.

Corpo de POST /api/salvar:
  tarefas: [{id, revision, campos?, unset?, registro?, arquivar?, anotacoes?, anexos?}]
  colunas: [{id, nome}]
  complementos: [{id, texto}]   # texto que vai para a base confidencial local
  criar: [{titulo, prazo?, frente?, pedido?}]   # card novo na entrada; sem `frente`, fica sem dona. `pedido` é a chave do envio: repetida, devolve o card já criado
"""
import datetime
import json
import re
import subprocess
from http import HTTPStatus
from pathlib import Path

from . import dependencies, events, fmt, materials, sheet, subjects
from .commands import Tasks, _append_log, parse_date
from .description import validate_title
from .precommit_hook import find_terms
from .store import NIVEIS, TIPOS_TRABALHO, Conflict, atomic_write, validate_quadro

EDITABLE = ("titulo", "coluna", "ordem", "prazo", "proximo_passo", "projeto", "demanda", "issue", "nivel", "pai", "assunto", "assuntos_secundarios", "tipo_trabalho", "pessoal", "ficha",
            "aguardando", "descricao", "relatorio_conclusao", "prioridade", "size", "links", "dependencias")
TEXT_FIELDS = ("titulo", "descricao", "relatorio_conclusao", "proximo_passo", "ficha", "aguardando", "projeto", "demanda", "issue", "links")
COMMIT_MESSAGE = "chore: salva alterações do quadro"


class TermsFound(ValueError):
    def __init__(self, hits):
        super().__init__("Texto com termo confidencial; mova para o complemento confidencial ou reescreva")
        self.hits = hits


def agent_action(board, body):
    """Ficha do agente (#738): conta a abertura. Os eventos entram analisados: são ações da própria pessoa."""
    from . import agents, events
    if not isinstance(body, dict) or body.get("acao") not in ("abrir", "lista"):
        raise ValueError("Ação de agente inválida")
    if body["acao"] == "lista":  # #739: abertura da visão Agentes e o recorte usado
        recorte = body.get("recorte") if body.get("recorte") in ("trabalho", "pessoal", "tudo", "epicos") else "tudo"
        events.record(board.store.root, board.cfg.get("machine"), "quadro", "agente_lista", analisado=True, recorte=recorte)
        return dict(registrado=True)
    data = agents.by_key(board.store, body.get("agente"))
    machine = board.cfg.get("machine")
    events.record(board.store.root, machine, "quadro", "agente_ficha", analisado=True,
                  alvo=data["numero"], origem_abertura=body.get("origem") or None)
    return dict(registrado=True)


def handle(board, path, body):
    """Despachante de escrita registrado no servidor."""
    if path == "/api/memorias":
        from .memory_links import update
        try:
            return HTTPStatus.OK, update(board.store, board.cfg.get("memory_root"), body["tarefa"],
                                         body["memoria"], body["acao"], body["revision"])
        except Conflict as error:
            return HTTPStatus.CONFLICT, dict(error=str(error))
    if path == "/api/documentos":
        try:
            from . import card_docs
        except ImportError:  # plugins separados
            return HTTPStatus.NOT_FOUND, dict(error="Parte Docs não instalada")
        return HTTPStatus.OK, card_docs.handle(board.store, board.cfg, body)
    if path == "/api/calibracao/regra":
        from .calibration import update_rule
        if not isinstance(body, dict) or body.get("acao") not in ("desativar", "reverter"):
            raise ValueError("Ação de calibração inválida")
        return HTTPStatus.OK, update_rule(board.store, body["acao"], body["escopo"], body["fatores"])
    if path == "/api/lembretes":
        from . import reminders
        if not isinstance(body, dict):
            raise ValueError("Ação de lembrete inválida")
        machine, action = board.cfg.get("machine"), body.get("acao")
        if action in ("ler", "concluir"):
            mark = reminders.read if action == "ler" else reminders.conclude
            return HTTPStatus.OK, mark(board.store.root, machine, str(body.get("id") or ""), channel="quadro")
        return HTTPStatus.OK, reminders.board_event(board.store.root, machine, action,
                                                    [str(i) for i in body.get("ids") or []])
    if path == "/api/agente":
        return HTTPStatus.OK, agent_action(board, body)
    if path == "/api/conversas":
        from . import conversations
        return HTTPStatus.OK, conversations.action(board, body)
    if path == "/api/decisoes":
        from . import decisions
        answer = decisions.handle(board.store, body, machine=board.cfg.get("machine"))
        board.screens.drop("decisoes")  # a próxima leitura é nova: o guardado ainda mostraria o que ela marcou
        return HTTPStatus.OK, answer
    if path == "/api/avisos/decisoes":
        from . import decision_alert
        return HTTPStatus.OK, decision_alert.handle(board.store, board.config, body)
    if path == "/api/mostras":
        from . import shown_screen
        return HTTPStatus.OK, shown_screen.handle(board.store, board.cfg, body)
    if path == "/api/fila":
        from . import work_queue
        return HTTPStatus.OK, work_queue.request(work_queue.folder(board.cfg), body)
    if path == "/api/plano/contas":
        from . import plan
        return HTTPStatus.OK, plan.handle(board.store, board.cfg.get("machine"), body)
    if path == "/api/rotinas":
        from . import routines
        return HTTPStatus.OK, routines.handle(board.store, board.cfg.get("machine"), body)
    if path == "/api/filtros":
        from . import saved_filters
        return HTTPStatus.OK, saved_filters.handle(board.store, body)
    if path == "/api/anotacoes":
        from . import notes
        try:
            return HTTPStatus.OK, notes.handle(board.store, board.cfg.get("machine"), body)
        except Conflict as error:
            return HTTPStatus.CONFLICT, dict(error=str(error))
    if path != "/api/salvar":
        return HTTPStatus.NOT_FOUND, dict(error="Rota de escrita desconhecida")
    try:
        return HTTPStatus.OK, save(board.store, board.cfg, body)
    except Conflict as error:
        return HTTPStatus.CONFLICT, dict(error=str(error), conflitos=getattr(error, "ids", []))
    except TermsFound as error:
        return HTTPStatus.UNPROCESSABLE_ENTITY, dict(error=str(error), termos=error.hits,
                                                      base_confidencial=bool(board.base()))


def save(store, cfg, body):
    if not isinstance(body, dict):
        raise ValueError("Salvamento precisa ser um objeto JSON")
    changes = body.get("tarefas") or []
    columns = body.get("colunas") or []
    complements = body.get("complementos") or []
    if body.get("ficha"):
        raise ValueError("Confirmação de ficha não é mais suportada")
    if body.get("apontamentos"):
        raise ValueError("Lançamentos de atividades não são suportados na Ficha")
    corrections = body.get("correcoes") or []
    created = body.get("criar") or []
    if not (changes or columns or complements or corrections or created):
        raise ValueError("Nada para salvar")
    tasks = Tasks(store, cfg, origem="quadro")
    with store.lock():
        plan = _validate(store, cfg, tasks, changes, columns, complements)
        created = [_new_card(store, item) for item in created]
        # Sob a mesma trava que grava: dois pedidos iguais ao mesmo tempo também criam um card só.
        sent = {e["pedido"]: (e["tarefa"], e.get("revisao")) for e in events.read_all(store.root, months=2) if e.get("pedido")} if any(item["pedido"] for item in created) else {}
        tasks.merge_confirmed = True  # a validação acima já conferiu o PR de cada conclusão
        tasks.dependencies_confirmed = True
        by_day = {}
        machine = store.config().get("ficha", {}).get("maquina") if corrections else None
        for item in corrections:
            day = parse_date(item["data"])
            key = (item.get("janela"), item.get("tarefa"))
            available = {(r["janela"], r["tarefa"]) for r in sheet.window_records(store.root, day, machine)[0]}
            if key not in available or not isinstance(item.get("ignorar", False), bool) or any((x["janela"], x["tarefa"]) == key for x in by_day.get(day, [])):
                raise ValueError("Correção de janela inválida ou desatualizada")
            by_day.setdefault(day, []).append(item)
        applied, seen = [], {e["id"] for e in events.read_all(store.root, months=1)}
        for entry in plan["complementos"]:
            _write_complement(cfg, entry["id"], entry["texto"])
            applied.append(dict(acao="complemento", id=entry["id"], titulo=entry["titulo"]))
        for item in plan["tarefas"]:
            materials.write_blobs(item["blobs"])
            # O plano foi revisado sob o mesmo lock. Uma promoção anterior no
            # lote pode ter acrescentado histórico e atualizado esta revisão.
            current = store.get(item["id"])
            before = current["data"]
            if item["arquivar"]:
                result = tasks.forget(item["id"], item["arquivar"], changes=item["campos"], unset=item["unset"],
                                      append=item["registro"], expected_revision=current["revision"])
            else:
                result = tasks.edit(item["id"], item["campos"], item["unset"], item["registro"], current["revision"])
            materials.drop_blobs(item["blobs"])
            subjects.follow(store, item["id"], item["renomeados"])
            applied.append(dict(acao="tarefa", id=item["id"], titulo=item["campos"].get("titulo", before["titulo"]),
                                de=before.get("coluna"), para=result["coluna"],
                                campos=sorted(set(item["campos"]) | set(item["unset"]) - {"coluna", "ordem"}),
                                registro=bool(item["registro"] or item["arquivar"])))
        for item in created:
            identifier, revision = sent.get(item["pedido"], (None, None))
            if identifier and store.exists(identifier):  # a revisão é a da criação: Desfazer não passa por cima de quem editou depois
                item["titulo"] = store.get(identifier)["data"]["titulo"]
            else:
                identifier, revision = (added := tasks.add("tarefa", **item))["id"], added["revision"]
                if item["pedido"]:
                    sent[item["pedido"]] = (identifier, revision)
            applied.append(dict(acao="criada", id=identifier, titulo=item["titulo"], revision=revision))
        if plan["colunas"]:
            quadro = fmt.loads((store.root / "quadro.yml").read_text(encoding="utf-8"))
            for column in quadro["colunas"]:
                if column["id"] in plan["colunas"]:
                    old, column["nome"] = column["nome"], plan["colunas"][column["id"]]
                    applied.append(dict(acao="coluna", id=column["id"], de=old, para=column["nome"]))
                    tasks._event("renomear-coluna", coluna=column["id"], de=old, para=column["nome"])
            validate_quadro(quadro)
            atomic_write(store.root / "quadro.yml", fmt.dumps(quadro, ["formato", "colunas"]))
        for day, items in by_day.items():
            sheet.correct_windows(store, cfg.get("machine"), day, items)
            tasks._event("corrigir-janelas", data=day, quantidade=len(items))
            applied.append(dict(acao="correcao", data=day, quantidade=len(items)))
        event_ids = [e["id"] for e in events.read_all(store.root, months=1)
                     if e["id"] not in seen and e.get("origem") == "quadro"]
        commit, warning = _commit(store.root)
    result = dict(aplicadas=applied, commit=commit, eventos=event_ids)
    if warning:
        result["aviso"] = warning
    result["resumo"] = summary(store, applied, commit, event_ids)
    return result


def _new_card(store, item):
    """Campos do card criado pelo quadro, conferidos antes de qualquer gravação."""
    title = " ".join(item["titulo"].split()) if isinstance(item, dict) and isinstance(item.get("titulo"), str) else ""
    if not title:
        raise ValueError("Informe o título do card novo")
    validate_title(dict(titulo=title))
    found = find_terms(title, store.terms)
    if found:
        raise TermsFound([dict(id=None, campo="titulo", termos=found, texto=title)])
    front = item.get("frente") or None
    if front:
        from . import fronts  # só aqui: o servidor não carrega mais nada ao ligar
        if front not in {entry["id"] for entry in fronts.listing(store)}:
            raise ValueError("Frente não encontrada")
    request = item.get("pedido")
    if request is not None and not (isinstance(request, str) and re.fullmatch(r"[0-9a-f-]{8,64}", request)):
        raise ValueError("Chave do pedido inválida")
    return dict(pedido=request, titulo=title, prazo=parse_date(item["prazo"]) if item.get("prazo") else None, frente_dona=front)


def _validate(store, cfg, tasks, changes, columns, complements):
    conflicts, hits, plan_tasks = [], [], []
    known_columns = {c["id"]: c for c in store.columns()}
    seen = set()
    for change in changes:
        identifier = change.get("id")
        try:
            current = store.get(identifier)
        except KeyError:
            conflicts.append(identifier)
            continue
        if change.get("revision") != current["revision"]:
            conflicts.append(identifier)
            continue
        identifier = current["data"]["id"]
        if identifier in seen:
            raise ValueError("Tarefa repetida no salvamento")
        seen.add(identifier)
        fields = dict(change.get("campos") or {})
        unknown = set(fields) - set(EDITABLE)
        if unknown:
            raise ValueError("%s: campos não editáveis %s" % (identifier, ", ".join(sorted(unknown))))
        report = fields.get("relatorio_conclusao")
        if report is not None:
            if not isinstance(report, str):
                raise ValueError("%s: relatório de conclusão precisa ser texto" % identifier)
            fields["relatorio_conclusao"] = report.strip()
        unset = [k for k, v in fields.items() if v in (None, "", [])] + list(change.get("unset") or [])
        fields = {k: v for k, v in fields.items() if v not in (None, "", [])}
        if set(unset) - set(EDITABLE):
            raise ValueError("%s: campos não removíveis" % identifier)
        if "titulo" in unset:
            raise ValueError("%s: título obrigatório" % identifier)
        proposed = dict(current["data"], **fields)
        for key in unset:
            proposed.pop(key, None)
        validate_title(store.normalize(proposed), current["data"], location=identifier)
        if "coluna" in fields and fields["coluna"] not in known_columns:
            raise ValueError("%s: coluna inexistente %s" % (identifier, fields["coluna"]))
        if "ordem" in fields:
            fields["ordem"] = int(fields["ordem"])
        if "prazo" in fields:
            fields["prazo"] = parse_date(fields["prazo"])
        if "issue" in fields and isinstance(fields["issue"], str):
            fields["issue"] = [i.strip() for i in fields["issue"].split(",") if i.strip()]
        if "nivel" in fields and fields["nivel"] not in NIVEIS:
            raise ValueError("%s: nível inválido" % identifier)
        if "assunto" in fields:
            fields["assunto"] = subjects.resolve(store, fields["assunto"])
        if "assuntos_secundarios" in fields:
            fields["assuntos_secundarios"] = subjects.resolve_many(store, fields["assuntos_secundarios"])
        if "tipo_trabalho" in fields and fields["tipo_trabalho"] not in TIPOS_TRABALHO:
            raise ValueError("%s: tipo de trabalho inválido" % identifier)
        if "pessoal" in fields and not isinstance(fields["pessoal"], bool):
            raise ValueError("%s: pessoal precisa ser verdadeiro ou falso" % identifier)
        if "size" in fields:
            try:
                fields["size"] = int(fields["size"])
            except (TypeError, ValueError):
                raise ValueError("%s: size precisa ser de 1 a 5" % identifier)
            if not 1 <= fields["size"] <= 5:
                raise ValueError("%s: size precisa ser de 1 a 5" % identifier)
        if "prioridade" in fields:
            if str(fields["prioridade"]) not in ("1", "2", "3", "4", "5"):
                raise ValueError("%s: prioridade precisa ser de 1 a 5" % identifier)
            fields["prioridade"] = int(fields["prioridade"])
        if "links" in fields:
            materials.validate_links(fields["links"])
        for key in TEXT_FIELDS:
            value = fields.get(key)
            for text in (value if isinstance(value, list) else [value]):
                found = find_terms(str(text), store.terms) if text not in (None, "") else []
                if found:
                    hits.append(dict(id=identifier, campo=key, termos=found, texto=str(text)))
        note = (change.get("registro") or "").strip()
        if note:
            found = find_terms(note, store.terms)
            if found:
                hits.append(dict(id=identifier, campo="registro", termos=found, texto=note))
        reason = change.get("arquivar")
        current_role = known_columns[current["data"]["coluna"]]["papel"]
        if reason is not None:
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("%s: informe o motivo do arquivamento" % identifier)
            reason = reason.strip()
            if current_role == "arquivado":
                raise ValueError("%s: tarefa já arquivada" % identifier)
            found = find_terms(reason, store.terms)
            if found:
                hits.append(dict(id=identifier, campo="arquivar", termos=found, texto=reason))
            fields["coluna"] = tasks.first_column("arquivado")
            fields.pop("ordem", None)
            unset = [key for key in unset if key not in ("coluna", "ordem")]
        elif current_role != "arquivado" and known_columns.get(fields.get("coluna"), {}).get("papel") == "arquivado":
            raise ValueError("%s: informe o motivo do arquivamento" % identifier)
        # Confere a integração dos itens com código antes de gravar o salvamento.
        target = fields.get("coluna")
        level = fields.get("nivel", current["data"].get("nivel"))
        if (target and known_columns.get(target, {}).get("papel") == "concluido"
                and known_columns.get(current["data"].get("coluna"), {}).get("papel") != "concluido"
                and (level != "epico" or "nivel" in unset)):
            for ref in fields.get("issue") or current["data"].get("issue") or []:
                state = tasks.merge_checker(ref)
                if state is not True:
                    raise ValueError(("%s: a issue %s tem branch ou PR sem merge; integre o PR para concluir a tarefa" if state is False
                                      else "%s: não foi possível confirmar no GitHub o PR da issue %s; tente de novo com rede")
                                     % (identifier, ref))
        material_fields, blobs = materials.prepare(store, cfg, current, change.get("anotacoes", []), change.get("anexos", []))
        final = dict(current["data"], **fields, **material_fields)
        store.check_final({key: value for key, value in final.items() if key not in unset})
        plan_tasks.append(dict(id=identifier, revision=current["revision"], campos=dict(fields, **material_fields),
                               unset=sorted(set(unset)), registro=note or None, arquivar=reason, blobs=blobs,
                               renomeados=subjects.renames(current["data"], change.get("anexos", []))))
    if conflicts:
        error = Conflict("Tarefas mudaram depois da leitura; a tela será recarregada: " + ", ".join(conflicts))
        error.ids = conflicts
        raise error
    renames = {}
    for column in columns:
        if column.get("id") not in known_columns:
            raise ValueError("Coluna inexistente: %s" % column.get("id"))
        name = (column.get("nome") or "").strip()
        if not name:
            raise ValueError("Nome de coluna vazio")
        found = find_terms(name, store.terms)
        if found:
            hits.append(dict(id=column["id"], campo="coluna", termos=found, texto=name))
        renames[column["id"]] = name
    if hits:
        raise TermsFound(hits)
    plan_complements = []
    for entry in complements:
        if not cfg.get("confidential") or not Path(cfg["confidential"]).expanduser().is_dir():
            raise ValueError("Base confidencial ausente nesta máquina; reescreva o texto sem o termo")
        task = store.get(entry["id"])
        plan_complements.append(dict(id=entry["id"], texto=str(entry["texto"]).strip(), titulo=task["data"]["titulo"]))
    _simulate_tree(store, plan_tasks)
    _simulate_dependencies(store, plan_tasks)
    return dict(tarefas=plan_tasks, colunas=renames, complementos=plan_complements)


def _simulate_dependencies(store, plan_tasks):
    edits = [item for item in plan_tasks if "dependencias" in item["campos"] or "dependencias" in item["unset"]]
    if not edits:
        return
    index = {task["data"]["id"]: task["data"] for task in store.list()}
    before = {item["id"]: index[item["id"]].get("dependencias", []) for item in edits}
    for item in edits:
        index[item["id"]]["dependencias"] = [] if "dependencias" in item["unset"] else item["campos"]["dependencias"]
    for item in edits:
        identifier = item["id"]
        dependencies.validate(index, index[identifier], before[identifier])


def _simulate_tree(store, plan_tasks):
    """Recusa antes de gravar a combinação de mudanças que quebraria a árvore."""
    if not any({"nivel", "pai"} & (set(t["campos"]) | set(t["unset"])) for t in plan_tasks):
        return
    from .store import check_tree, infer_level, promote_story_parent
    index = {t["data"]["id"]: dict(t["data"]) for t in store.list()}
    for item in plan_tasks:
        data = index[item["id"]]
        data.update(item["campos"])
        for key in item["unset"]:
            data.pop(key, None)
    for _ in range(3):
        for item in plan_tasks:
            infer_level(index[item["id"]], index)
    ids = [t["id"] for t in plan_tasks]
    affected = set(ids)
    for identifier in ids:
        if promoted := promote_story_parent(index[identifier], index):
            affected.update(promoted)
    check_tree(index, affected | {i for i, d in index.items() if d.get("pai") in affected})


def _write_complement(cfg, identifier, text):
    path = Path(cfg["confidential"]).expanduser() / "tarefas" / (identifier + ".md")
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    if ("— " + text) not in current:
        atomic_write(path, _append_log(current, text))


def _commit(root):
    try:
        return _git_commit(root)
    except subprocess.TimeoutExpired:  # os arquivos já estão gravados: erro aqui faria a pessoa repetir o envio
        return None, "Arquivos gravados, mas o commit falhou: o Git demorou demais para responder"


def _git_commit(root):
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
    if git("rev-parse", "--is-inside-work-tree").returncode:
        return None, None
    git("add", "-A")
    if not git("diff", "--cached", "--quiet").returncode:
        return None, None
    result = git("commit", "-q", "-m", COMMIT_MESSAGE)
    if result.returncode:
        return None, "Arquivos gravados, mas o commit falhou: " + (result.stderr or result.stdout).strip()[:300]
    return git("rev-parse", "--short", "HEAD").stdout.strip(), None


def summary(store, applied, commit, event_ids):
    names = {c["id"]: c["nome"] for c in store.columns()}
    stamp = datetime.datetime.now().astimezone().strftime("%d/%m %H:%M")
    lines = ["## Salvamento do quadro — %s" % stamp, ""]
    for item in applied:
        if item["acao"] == "tarefa":
            parts = []
            if item["de"] != item["para"]:
                parts.append("%s → %s" % (names.get(item["de"], item["de"]), names.get(item["para"], item["para"])))
            if item["campos"]:
                parts.append("campos: " + ", ".join(item["campos"]))
            if item["registro"]:
                parts.append("registro acrescentado")
            lines.append("- `%s` %s: %s" % (item["id"], item["titulo"], "; ".join(parts) or "ordem ajustada"))
        elif item["acao"] == "criada":
            lines.append("- `%s` %s: card criado" % (item["id"], item["titulo"]))
        elif item["acao"] == "coluna":
            lines.append("- Coluna `%s` renomeada: %s → %s" % (item["id"], item["de"], item["para"]))
        elif item["acao"] == "complemento":
            lines.append("- `%s` %s: texto movido para o complemento confidencial local" % (item["id"], item["titulo"]))
        elif item["acao"] == "correcao":
            lines.append("- Janelas de %s corrigidas: %d" % (item["data"], item["quantidade"]))
    lines += ["", "Commit: %s" % (commit or "sem commit"),
              "Ações para o agente analisar: %s" % (", ".join(event_ids) or "nenhuma"),
              "", "Peça ao agente: `task review` para analisar as ações do quadro."]
    return "\n".join(lines) + "\n"
