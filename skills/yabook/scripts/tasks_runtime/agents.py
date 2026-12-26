"""Agentes `$n` do YABook Tasks (#693): a frente de trabalho de um chat, compartilhada entre provedores.

- `agentes/<máquina>-<n>.json`, versionado. O nome do arquivo inclui a máquina para duas máquinas que criam o
  mesmo número entre sincronizações não colidirem no Git; `lista` aponta números repetidos.
- O agente nasce na primeira rodada de uma conversa sem agente, com a tarefa ativa como frente.
- Claude e Codex se ligam ao mesmo `$n` com `agente vincular`; o agente guarda todos os chats, sem exclusividade.
- `local/chamadas.jsonl` (não versionado) diz à CLI de qual conversa veio o comando: o hook grava a conversa
  antes de cada chamada do Tasks. Com duas conversas na janela, a origem fica em branco, nunca errada.
"""
import datetime
import hashlib
import json
import os
import re
from pathlib import Path

from . import tree
from .store import atomic_write

FOLDER = "agentes"
CALLS = ("local", "chamadas.jsonl")
CALL_WINDOW = 15  # segundos entre o hook e a CLI
CALLS_KEPT = 200
RECENT_TASKS = 20
_SAFE = re.compile(r"[^a-z0-9-]+")
# Sinal do papel: `$n` desenvolvedor, `%n` coordenador e `>n` Orquestrador; o número é o mesmo agente. Na frente pode
# vir o símbolo colorido do nome do chat.
SIGNS = "$%>"
# Inclui ℹ️ e 1️⃣, feitos de letra ou dígito. As alternativas não se sobrepõem: repetição ambígua trava o nome longo.
_SYMBOL = r"(?:[^\w$%>@]|\u2139|\d\uFE0F?\u20E3)*"
# Símbolo na frente só vale junto do sinal: "#12", "+2" e "-2" não são agente.
_NUMBER = re.compile(r"^(?:%s[$%%>])?(\d+)$" % _SYMBOL)
_TAG = re.compile(r"^(?P<symbol>%s)(?P<sign>[$%%>])(?P<number>\d+)(?:@[\w-]+)?(?=$|[\s:·,.;)\-—])" % _SYMBOL)
_ROLE_FOLLOWS = re.compile(r"(?:@[\w-]+)?(?:\s+·|\s*$)")  # só assim o número de outro agente é trocado


def is_ref(text):
    """`$3`, `%3`, `>3` (com ou sem `@máquina`), e não o nome de uma frente."""
    value = str(text or "").strip().partition("@")[0]
    return any(sign in value for sign in SIGNS) and bool(_NUMBER.match(value))


def _now(when=None):
    return (when or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")


def _machine(value):
    return _SAFE.sub("-", (value or "local").lower()).strip("-") or "local"


def parse(ref):
    """`$3`, `%3`, `>3`, `3` ou 3 viram 3."""
    match = _NUMBER.match(str(ref).strip())
    if not match:
        raise ValueError("Agente inválido: %r; use $n" % ref)
    return int(match.group(1))


def _files(store):
    return sorted((Path(store.root) / FOLDER).glob("*.json"))


def all_agents(store):
    found = []
    for path in _files(store):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("numero"), int):
            data["_arquivo"] = path.name
            found.append(data)
    return sorted(found, key=lambda item: (item["numero"], item.get("criado", "")))


def by_key(store, key):
    """Agente pela chave do quadro: o arquivo (`casa-1.json`), que distingue números repetidos, ou `$n[@máquina]`."""
    key = str(key or "").strip()
    if key.endswith(".json"):
        found = next((item for item in all_agents(store) if item.get("_arquivo") == key), None)
        if found is None:
            raise ValueError("Agente inexistente: %s" % key)
        return found
    return get(store, key)


def sheet(store, key, now=None):
    """Ficha do agente para o quadro (#738): o contexto do `retomar`, os chats com o aviso de uso
    concorrente e os lembretes do agente que já valem e ainda não foram concluídos."""
    from . import model_usage, reminders
    data = by_key(store, key)
    ref = reference(data)
    result = resume(store, ref)
    chats = sorted(data.get("chats", []), key=lambda chat: chat.get("ultimo") or chat.get("desde") or "", reverse=True)
    recent = [chat for chat in chats if _recent(chat.get("ultimo") or chat.get("desde"), now, 7200)]
    targets = ("$%d" % data["numero"], ref)  # sem a máquina nos lembretes anteriores à #820
    pending = [item for item in reminders.pending(store.root)
               if item["destino"]["tipo"] == "agente" and item["destino"]["valor"] in targets and reminders.is_due(item)]
    return dict(result, chave=data.get("_arquivo"), referencia=ref, chats=chats,
                aviso_concorrente=len(recent) > 1, lembretes=sorted(pending, key=lambda item: item["criado"]),
                uso_modelos=model_usage.by_agent(store, data))


def board_list(store, include_done=False):
    """Agentes para a visão Agentes do quadro (#739): frente resolvida com `pessoal` e a cadeia de
    ancestrais (para o recorte por épico), provedores, última atividade, achados pendentes e
    lembretes do agente que já valem e não foram entregues. Ordem: última atividade primeiro."""
    from . import reminders, tree
    index = tree.index_of(store.list())
    waiting = {}
    for item in reminders.pending(root=store.root):
        if item["destino"]["tipo"] == "agente" and not item.get("entregue_a") and reminders.is_due(item):
            waiting[item["destino"]["valor"]] = waiting.get(item["destino"]["valor"], 0) + 1
    numbers = {}
    for data in all_agents(store):
        numbers[data["numero"]] = numbers.get(data["numero"], 0) + 1
    result = []
    for data in all_agents(store):
        if not include_done and data.get("estado") != "ativo":
            continue
        front = index.get(data.get("frente"))
        chats = data.get("chats", [])
        last = max([data.get("atualizado") or ""] + [chat.get("ultimo") or chat.get("desde") or "" for chat in chats])
        result.append(dict(
            chave=data.get("_arquivo"), numero=data["numero"], maquina=data.get("maquina"), estado=data.get("estado"),
            referencia=reference(data) if numbers[data["numero"]] > 1 else "$%d" % data["numero"],
            provedores=sorted({chat.get("provedor") for chat in chats if chat.get("provedor")}),
            ultima_atividade=last or None,
            frente=dict(id=front["id"], numero=front.get("numero"), titulo=front.get("titulo"),
                        pessoal=tree.personal(front, index),
                        cadeia=[item["id"] for item in tree.chain(front, index)]) if front else None,
            achados_pendentes=sum(1 for item in _numbered(data.get("achados", [])) if item["estado"] == "pendente"),
            lembretes_aguardando=waiting.get("$%d" % data["numero"], 0) + waiting.get(reference(data), 0)))
    return sorted(result, key=lambda item: item["ultima_atividade"] or "", reverse=True)


def reference(data):
    return "$%d@%s" % (data["numero"], _machine(data.get("maquina")))


def get(store, number):
    value, _, machine = str(number).strip().partition("@")
    number = parse(value)
    matches = [item for item in all_agents(store) if item["numero"] == number
               and (not machine or _machine(item.get("maquina")) == machine)]
    if not matches:
        raise KeyError("Agente inexistente: $%d" % number)
    if len(matches) > 1:
        raise ValueError("Agente ambíguo: use " + " ou ".join(reference(item) for item in matches))
    return matches[0]


def save(store, data):
    name = data.get("_arquivo") or "%s-%d.json" % (_machine(data.get("maquina")), data["numero"])
    data = {key: value for key, value in data.items() if key != "_arquivo"}
    atomic_write(Path(store.root) / FOLDER / name, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    data["_arquivo"] = name
    return data


def find_chat(store, provider, conversation):
    """Agente ligado a esta conversa, ou None."""
    if not conversation:
        return None
    for item in all_agents(store):
        if item.get("estado") == "mesclado":
            continue
        if any(chat.get("provedor") == provider and chat.get("conversa") == conversation for chat in item.get("chats", [])):
            return item
    return None


def create(store, provider, machine, conversation, front, when=None):
    number = max((item["numero"] for item in all_agents(store)), default=0) + 1
    stamp = _now(when)
    data = dict(numero=number, estado="ativo", frente=front, maquina=machine or "", criado=stamp, atualizado=stamp,
                tarefas=[front] if front else [], achados=[],
                chats=[dict(provedor=provider or "desconhecido", maquina=machine or "", conversa=conversation,
                            desde=stamp, ultimo=stamp)])
    return save(store, data)


def reserve(store, machine):
    """Número sem conversa: o papel existe antes de o primeiro chat assumi-lo."""
    return save(store, dict(create(store, None, machine, None, None), chats=[]))


def touch(store, data, provider, conversation, task, when=None):
    """Atualiza o último uso do chat e a lista de tarefas recentes."""
    stamp = _now(when)
    for chat in data.get("chats", []):
        if chat.get("provedor") == provider and chat.get("conversa") == conversation:
            chat["ultimo"] = stamp
    if task:
        recent = [item for item in data.get("tarefas", []) if item != task] + [task]
        data["tarefas"] = recent[-RECENT_TASKS:]
        data["frente"] = data.get("frente") or task  # criado pela mensagem, antes de haver tarefa ativa (#919)
    data["atualizado"] = stamp
    return save(store, data)


def ensure(store, provider, machine, conversation, task, when=None):
    """Agente desta conversa; cria na primeira rodada, com a tarefa como frente."""
    data = find_chat(store, provider, conversation)
    if data is None:
        return create(store, provider, machine, conversation, task, when)
    return touch(store, data, provider, conversation, task, when)


def bind(store, number, provider, machine, conversation, when=None):
    """Liga esta conversa ao agente `$n`; o agente criado sozinho para ela é mesclado."""
    target = get(store, number)
    stamp = _now(when)
    previous = find_chat(store, provider, conversation)
    if previous and previous["_arquivo"] != target["_arquivo"]:
        previous["chats"] = [chat for chat in previous.get("chats", [])
                             if not (chat.get("provedor") == provider and chat.get("conversa") == conversation)]
        if not previous["chats"] and not previous.get("achados"):
            previous["estado"], previous["mesclado_em"] = "mesclado", target["numero"]
        previous["atualizado"] = stamp
        save(store, previous)
        for task in previous.get("tarefas", []):
            if task not in target.setdefault("tarefas", []):
                target["tarefas"].append(task)
    if not any(chat.get("provedor") == provider and chat.get("conversa") == conversation for chat in target.get("chats", [])):
        target.setdefault("chats", []).append(dict(provedor=provider or "desconhecido", maquina=machine or "",
                                                   conversa=conversation, desde=stamp, ultimo=stamp))
    target["estado"], target["atualizado"] = "ativo", stamp
    others = [chat for chat in target["chats"] if chat.get("conversa") != conversation and _recent(chat.get("ultimo"), when, 7200)]
    saved = save(store, target)
    aviso = None
    if others:
        aviso = "Outro chat usou $%d nas últimas 2 horas (%s); os dois podem editar as mesmas tarefas." % (
            target["numero"], ", ".join(chat.get("provedor", "?") for chat in others))
    return saved, aviso


def _recent(value, when, seconds):
    try:
        moment = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    reference = when or datetime.datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return (reference - moment).total_seconds() <= seconds


TRIAGE = ("tarefa", "anexado", "descartado")


def update(store, number, *, front=None, finding=None, task=None, conclude=False, when=None,
           impact=None, target=None, author=None):
    data = get(store, number)
    stamp = _now(when)
    if front:
        data["frente"] = front
        if front not in data.setdefault("tarefas", []):
            data["tarefas"].append(front)
    if finding:
        found = data.setdefault("achados", [])
        entry = dict(id=max([item.get("id", 0) for item in found] + [len(found)]) + 1, ts=stamp, texto=finding,
                     tarefa=task or data.get("frente"), estado="pendente")
        for key, value in (("impacto", impact), ("destino", target), ("por", author)):
            if value:
                entry[key] = value
        found.append(entry)
    if conclude:
        data["estado"] = "concluido"
    data["atualizado"] = stamp
    return save(store, data)


def _numbered(findings):
    """Achados antigos, sem id, recebem o número da posição; sem estado, estão pendentes."""
    for position, item in enumerate(findings, 1):
        item.setdefault("id", position)
        item.setdefault("estado", "pendente")
    return findings


def triage(store, number, finding, result, reason, task=None, when=None):
    """Registra a decisão da pessoa sobre um achado: virou tarefa, foi anexado a um item ou descartado (#729)."""
    if result not in TRIAGE:
        raise ValueError("Resultado inválido; use " + ", ".join(TRIAGE))
    if not (reason or "").strip():
        raise ValueError("Informe --motivo da triagem")
    if result in ("tarefa", "anexado") and not task:
        raise ValueError("Informe --tarefa com o item que recebeu o achado")
    data = get(store, number)
    item = next((entry for entry in _numbered(data.get("achados", [])) if str(entry["id"]) == str(finding)), None)
    if item is None:
        raise ValueError("Achado inexistente em $%s: %s" % (data["numero"], finding))
    if item["estado"] != "pendente":
        raise ValueError("Achado já triado em %s" % item["triagem"]["ts"])
    item["estado"] = "triado"
    item["triagem"] = dict(ts=_now(when), resultado=result, motivo=" ".join(reason.split()))
    if task:
        item["triagem"]["tarefa"] = task
    data["atualizado"] = item["triagem"]["ts"]
    return save(store, data)


def pending_findings(store, number=None):
    """Achados à espera de triagem, de um agente ou de todos os ativos, do mais antigo."""
    agents = [get(store, number)] if number else [a for a in all_agents(store) if a.get("estado") == "ativo"]
    found = [dict(item, agente=data["numero"]) for data in agents
             for item in _numbered(data.get("achados", [])) if item["estado"] == "pendente"]
    return sorted(found, key=lambda item: item.get("ts", ""))


def finding_counts(root, machine, day):
    """Contagens do dia dos achados dos agentes desta máquina (#733): registrados, triados por resultado e
    horas até a triagem. Só números; o texto dos achados não entra nas métricas."""
    own, registered, results, hours = _machine(machine), 0, {}, []
    for data in all_agents(type("Raiz", (), {"root": root})):
        if _machine(data.get("maquina")) != own:
            continue
        for item in _numbered(data.get("achados", [])):
            if str(item.get("ts", ""))[:10] == day:
                registered += 1
            triaged = item.get("triagem") or {}
            if str(triaged.get("ts", ""))[:10] == day:
                results[triaged["resultado"]] = results.get(triaged["resultado"], 0) + 1
                try:
                    delta = datetime.datetime.fromisoformat(triaged["ts"]) - datetime.datetime.fromisoformat(item["ts"])
                    hours.append(round(max(delta.total_seconds(), 0) / 3600, 1))
                except (KeyError, ValueError):
                    pass
    if not (registered or results):
        return None
    return dict(registrados=registered, triados=results,
                horas_ate_triagem=sorted(hours)[len(hours) // 2] if hours else None)


def listing(store, include_all=False):
    items = [item for item in all_agents(store) if include_all or item.get("estado") == "ativo"]
    counts = {}
    for item in all_agents(store):
        counts[item["numero"]] = counts.get(item["numero"], 0) + 1
    return dict(agentes=sorted(items, key=lambda item: item.get("atualizado", ""), reverse=True),
                numeros_repetidos=sorted(number for number, total in counts.items() if total > 1))


# Origem das chamadas da CLI ------------------------------------------------
def _calls(store):
    return Path(store.root).joinpath(*CALLS)


def mark_call(store, session, provider, conversation, number, when=None, subagent=False, actions=()):
    """O hook registra a conversa logo antes de um comando do Tasks.

    `acoes`: as que o subagente não pode rodar, com `sub` dizendo quem rodou. A última de cada ação, por conversa, fica por
    um dia mesmo depois do corte do arquivo: o comando pode demorar."""
    path = _calls(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(item, ensure_ascii=False) for item in _marked(store)]
    old, lines = lines[:-CALLS_KEPT], lines[-CALLS_KEPT:]
    held = {}
    for line in old:
        item = json.loads(line)
        if _recent(item.get("ts"), when, 86400):
            held.update({(item.get("conversa"), action): line for action in item.get("acoes", ())})
    lines = list(dict.fromkeys(held.values())) + lines
    row = dict(ts=_now(when), sessao=session, provedor=provider, conversa=conversation, agente_id=number)
    if actions or subagent:
        row.update(sub=bool(subagent), acoes=list(actions))
    atomic_write(path, "\n".join(lines + [json.dumps(row, ensure_ascii=False)]) + "\n")


def _marked(store):
    """Chamadas que o hook registrou, da mais antiga para a mais nova."""
    try:
        lines = _calls(store).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


# Comandos que mudam quem o chat é ou o que ele faz: o subagente chega como o chat principal e não os roda (#978).
_CLI = re.compile(r"""yabook_tasks\.py["']?(?:\s+--(?:config|root)(?:=|\s+)(?:"[^"]*"|'[^']*'|\S+))*"""
                  r"""[ \t]+([a-z][a-z-]*)(?:[ \t]+([a-z][a-z-]*))?""")
_AGENT_IDENTITY = {"vincular", "retomar", "concluir", "frente"}
_FRONT_READ = {"list", "mostrar", "sem-plano", "escrever", "fila", "caixa"}


def restricted(action, sub=None):
    """Nome da ação que o subagente não roda; None quando ela é livre."""
    if (action in ("start", "fila", "retomar") or action == "agente" and sub in _AGENT_IDENTITY):
        return "agente " + sub if action == "agente" else action
    if action == "frente" and sub and sub not in _FRONT_READ:
        return "frente " + sub
    return None


def restricted_actions(command):
    return list(filter(None, (restricted(action, sub) for action, sub in _CLI.findall(command or ""))))


def refuse_subagent(store, action, sub=None):
    """A CLI recusa quando a última marca desta conversa para a mesma ação é de subagente.

    Sem janela de tempo, porque o comando pode demorar. Limite: principal e subagente na mesma ação ao mesmo tempo."""
    label = restricted(action, sub)
    conversation = caller(store).get("conversa") if label else None
    if not conversation:
        return
    for item in reversed(_marked(store)):
        if item.get("conversa") == conversation and label in item.get("acoes", ()):
            if item.get("sub"):
                raise ValueError("Subagente não roda `%s` pelo chat principal; peça ao chat principal" % label)
            return


def recent_callers(store, when=None, window=CALL_WINDOW):
    """Conversas que chamaram a CLI na janela, por sessão."""
    return {item.get("sessao"): item for item in _marked(store) if _recent(item.get("ts"), when, window)}

# O comando recebe o id da conversa no ambiente. O Codex primeiro: aberto de dentro do Claude, ele traz os dois.
OWN_CONVERSATION = (("CODEX_THREAD_ID", "codex"), ("CLAUDE_CODE_SESSION_ID", "claude"))


def caller(store, when=None, window=CALL_WINDOW):
    """Conversa que chamou a CLI: a do ambiente; sem ela, só quando uma única conversa chamou na janela.

    Com as duas variáveis (um agente aberto dentro do outro), vale a conversa que o hook marcou por último."""
    present = [(os.environ[variable], provider) for variable, provider in OWN_CONVERSATION if os.environ.get(variable)]
    if present:
        marked = _marked(store)
        last = {item.get("conversa"): position for position, item in enumerate(marked)}
        conversation, provider = max(present, key=lambda found: last.get(found[0], -1))  # empate: a primeira da lista
        latest = marked[last[conversation]] if conversation in last else {}
        found = find_chat(store, provider, conversation)  # o vínculo de agora vale mais que o número da marca
        number = found["numero"] if found else latest.get("agente_id")
        session = latest.get("sessao") or hashlib.sha256(conversation.encode()).hexdigest()  # o nome que o hook dá
        return dict(sessao=session, provedor=provider, conversa=conversation, agente_id=number)
    found = recent_callers(store, when, window)
    if len(found) != 1:
        return {}
    item = next(iter(found.values()))
    return {key: item[key] for key in ("sessao", "provedor", "conversa", "agente_id") if key in item}


def event_fields(store):
    """Campos de autoria para os eventos do quadro."""
    origin = caller(store)
    fields = dict(agente_id=origin.get("agente_id"), provedor=origin.get("provedor"), conversa=origin.get("conversa"))
    return {key: value for key, value in fields.items() if value}


TITLE_LIMIT = 40
OLD_TITLE = re.compile(r"^\$\d+(?:@[\w-]+)? (?:@\d+(?:\s|$)|·(?!\s+\+)(?:\s|$))")  # até a 0.33.0: `$n @n ...` ou `$n · ...`


def title(store, data, task_id=None):
    """Título automático do chat: `<código> <atividade>` da tarefa em andamento; sem ela, da frente."""
    index = tree.index_for(store, task_id, data.get("frente"))
    task = index.get(task_id) or index.get(data.get("frente"), {})
    code = tree.nearest_code(task, index)
    label = " ".join((task.get("titulo") or "").split())
    if len(label) > TITLE_LIMIT:
        label = label[:TITLE_LIMIT - 1].rstrip() + "…"
    return " ".join(filter(None, (str(code[1]) if code else "", label)))


def numbered(store, data, name):
    """Nome do chat com o número do agente, para o aplicativo do Claude (#919).

    Nome que já traz o número, com qualquer sinal e símbolo na frente, volta igual. Com o número de outro agente, só o
    número muda. O `$n` posto antes de um número que já estava no nome é retirado. `$100 de desconto`, sem agente 100,
    é nome e ganha o número na frente.
    """
    numbers = {item["numero"] for item in all_agents(store)}
    own, name = data["numero"], name.strip()

    def tag(text):
        found = _TAG.match(text)
        return found if found and int(found.group("number")) in numbers else None

    found = tag(name)
    while found and found.group("sign") == "$" and not found.group("symbol"):
        rest = name[found.end():].lstrip()
        inner = tag(rest)
        # Depois de um prefixo, "$5 de desconto" é texto; número de agente é o próprio, o com símbolo ou o seguido de " · ".
        if not inner or not (int(inner.group("number")) == own or inner.group("symbol")
                             or _ROLE_FOLLOWS.match(rest, inner.end("number"))):
            break
        name, found = rest, inner
    # `$n` sem símbolo é o prefixo que o próprio YABook põe; nos demais, o que segue o número diz se é nome.
    ours = found and found.group("sign") == "$" and not found.group("symbol")
    if found and not ours and int(found.group("number")) != own and not _ROLE_FOLLOWS.match(name, found.end("number")):
        found = None  # ">3 dias sem resposta" é nome
    if not found:
        return ("$%d %s" % (own, name)).strip()
    return name[:found.start("number")] + str(own) + name[found.end("number"):]


def resume(store, number, rounds_per_task=3):
    """Contexto para retomar a frente do agente em outro chat, sem transcrição."""
    from . import rounds
    data = get(store, number)

    def card(task_id):
        try:
            task = store.get(task_id)
        except KeyError:
            return None
        info = {key: task["data"].get(key) for key in ("id", "numero", "titulo", "coluna", "proximo_passo",
                                                         "aguardando", "issue")}
        info["registro"] = [line for line in task["body"].splitlines() if line.startswith("- ")][-5:]
        info["rodadas"] = [{key: item.get(key) for key in ("ts", "agente", "agente_id", "resultado", "proxima_etapa")}
                           for item in rounds.history(store, task_id, rounds_per_task)]
        return info

    recent = [task for task in reversed(data.get("tarefas", [])) if task != data.get("frente")][:5]
    return dict(agente={key: value for key, value in data.items() if key != "_arquivo"},
                frente=card(data["frente"]) if data.get("frente") else None,
                tarefas_recentes=[item for item in map(card, recent) if item],
                achados=[item for item in _numbered(data.get("achados", [])) if item["estado"] == "pendente"][-10:])
