"""Troca de conversa (#1327): guarda um bilhete, limpa o chat parado e retoma na conversa nova, sem ninguém digitar.

Quem limpa é o mod `hooks/troca.ts`, no processo do Claude Code: ele só decide a hora. Toda regra fica aqui, e ele chama
os passos internos com um JSON na entrada e outro na saída. Nada aqui usa modelo, rede ou permissão.

Vem desligado. Desligada em todos os chats, a pasta não tem `ligado.json`: o mod só confere se ele existe.

    python troca.py ligar | desligar | estado [--conversa <id>] [--frente <nome>] [--json]
    python troca.py pedir [--conversa <id>] [--proximo <texto> | --proximo-arquivo <arquivo>] [--trocar]
    python troca.py bilhete <arquivo.md>     a parte do agente, com `## Decisões` e `## Próximo passo`

INTERFACE DO PEDIDO, para outro programa (coordenador, gatilhos). `pedir --conversa <id>` ou `pedir()` grava
`<config>/troca/pedidos/<chat>.json`. O mod do chat parado confere a cada 3 segundos se o arquivo existe, sem modelo e
sem abrir turno; chat ocupado espera a resposta acabar. O pedido vale uma hora, é um por chat e sai da pasta quando é
atendido. `--proximo` vai como a primeira mensagem da conversa nova, marcada como do YABook, nunca como da pessoa. Só
aceita chat com a função ligada que já se apresentou. `pedir` devolve o número do pedido; o resultado sai em
`estado --conversa <id> --json`, com o mesmo número em `situacao.pedido` e a etapa:
- `pedido`: na fila. `trocando`: conferindo ou limpando; parado aí, a troca caiu no meio e nada se perdeu.
- `trocou`: a conversa nova está em `conversa`.
- `recusou`: a conferência reprovou, com `motivo`; a conversa ficou como estava e o pedido acabou. Peça de novo depois.
- `espera`: chegou mensagem, há texto na caixa ou a pessoa apertou Stop; o mesmo pedido tenta de novo, até três vezes.
O identificador antigo continua valendo em `--conversa`: o chat é achado por qualquer conversa que ele já teve.

Bilhete: fatos preenchidos por programa e a parte do agente. É informação, nunca autorização. Fica, com a cópia da
conversa, ao lado do config do YABook: fora do repositório e da sincronização.

Queda entre limpar e retomar: antes de limpar, o mod põe o número do andamento em `YABOOK_TROCA`, no próprio processo. O
hook da próxima mensagem o herda, reconhece a conversa nova e entrega o bilhete (`adotar_do_ambiente`).
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuacao  # noqa: E402
import recados  # noqa: E402
from memory_runtime.file_lock import file_lock  # noqa: E402

AMBIENTE = "YABOOK_TROCA"
INTERVALO = 1_800  # segundos entre duas trocas do mesmo chat
GRANDE = 150_000  # conversa nova que já nasce com mais tokens que isto não resolve nada: para e avisa
VALIDADE = 3_600  # segundos em que um pedido ainda vale
PRESO = 120  # segundos em "trocando" até dizer que a troca parou no meio
TENTATIVAS = 3
GUARDA = 14 * 86_400  # bilhetes, cópias e andamentos mais velhos que isto saem
COPIAS = 3  # por chat
MENSAGENS = 5
TAREFA = re.compile(r"[0-9a-f]{16}")
MARCA = "yabook-troca"
PARTES = ("Decisões", "Próximo passo")
PR = re.compile(r"https?://[^/\s]+/[\w.-]+/[\w.-]+/pulls?/\d+")


class Recusa(Exception):
    """A troca não acontece agora. `de_novo`: o pedido fica e tenta outra vez depois da próxima resposta."""

    def __init__(self, motivo, de_novo=False):
        super().__init__(motivo)
        self.de_novo = de_novo


# Arquivos --------------------------------------------------------------------
def pasta():
    return recados.config_path().parent / "troca"


def _nome(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:24]


def _ler(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _gravar(path, data):
    from tasks_runtime.store import atomic_write
    if not pasta().is_dir():
        pasta().mkdir(parents=True, mode=0o700, exist_ok=True)
    atomic_write(path, data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))


@contextlib.contextmanager
def _trava(nome):
    folder = pasta() / "travas"
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (folder / nome).open("a+b") as stream, file_lock(stream, timeout=5):
        yield


def _marca_geral():
    return pasta() / "ligado.json"


def _pedido(chat):
    return pasta() / "pedidos" / (_nome(chat) + ".json")


def _andamento(tarefa):
    return pasta() / "andamento" / (tarefa + ".json")


def _estado(chat):
    return _ler(pasta() / "chats" / (_nome(chat) + ".json"))


def _mudar(chat, **campos):
    """Muda o estado do chat; quem chama tem a trava dele."""
    data = dict(_estado(chat), chat=chat, **campos)
    _gravar(pasta() / "chats" / (_nome(chat) + ".json"), data)
    return data


def _anotar(chat, etapa, motivo="", pedido=None):
    recados.medir(event="Troca", result=etapa)
    return _mudar(chat, situacao=dict(etapa=etapa, motivo=motivo, ts=time.time(), pedido=pedido))


def _indice(conversa):
    return pasta() / "conversas" / (_nome(conversa) + ".json")


def _juntar(chat, conversa, **campos):
    """`conversa` passa a ser a atual do chat; quem chama tem a trava dele."""
    known = [item for item in _estado(chat).get("conversas") or [] if item != conversa]
    _gravar(_indice(conversa), dict(chat=chat))
    return _mudar(chat, conversa=conversa, conversas=[*known, conversa], **campos)


def chat_de(conversa, endereco=None):
    """O chat de uma conversa: o endereço do aplicativo; fora dele, a primeira conversa que o chat teve."""
    if endereco and continuacao.ENDERECO.fullmatch(endereco):
        return endereco
    return _ler(_indice(conversa)).get("chat") or conversa


# Ligar e desligar ------------------------------------------------------------
def _tasks():
    """(quadro, configuração do Tasks), ou (None, {}) sem ele."""
    try:
        from tasks_runtime import capture
        return capture.open_store(_ler(recados.config_path()))
    except Exception:
        return None, {}


def _frente(nome):
    from tasks_runtime import fronts
    store, _ = _tasks()
    if store is None:
        raise ValueError("Ligar por frente precisa do YABook Tasks neste computador")
    return fronts.find(store, nome)["id"]


def _agente(store, conversa):
    from tasks_runtime import agents
    return next(filter(None, (agents.find_chat(store, "claude", item) for item in [conversa, *continuacao.conversas(conversa)])), None)


def ligado(chat, conversa):
    data = _ler(_marca_geral())
    own = (data.get("chats") or {}).get(chat)
    if own is not None or not data.get("frentes"):
        return bool(own)
    try:
        from tasks_runtime import fronts, team
        store, _ = _tasks()
        agent = _agente(store, conversa) if store else None
        return bool(agent) and team.own_front(agent, fronts.listing(store)) in data["frentes"]
    except Exception:  # na dúvida, desligado
        return False


def mudar_chave(valor, chat=None, frente=None):
    """Liga ou desliga um chat ou uma frente. O chat desligado de propósito vence a frente ligada."""
    with _trava("geral"):
        data = _ler(_marca_geral())
        chats, frentes = dict(data.get("chats") or {}), dict(data.get("frentes") or {})
        if frente:
            frentes.pop(frente, None)
            if valor:
                frentes[frente] = time.time()
        else:
            chats[chat] = valor
        if frentes or any(chats.values()):
            _gravar(_marca_geral(), dict(chats=chats, frentes=frentes))
        else:
            _marca_geral().unlink(missing_ok=True)
    if chat:
        with _trava(_nome(chat)):
            if valor:
                _mudar(chat, parado="")
            else:
                _pedido(chat).unlink(missing_ok=True)


# Pedido ----------------------------------------------------------------------
def _pedido_vivo(chat):
    data = _ler(_pedido(chat))
    return data if data and 0 <= time.time() - data.get("ts", 0) <= VALIDADE else None


def pedir(conversa, proximo="", por=None, trocar=False, endereco=None):
    """Pede a troca do chat de `conversa`; devolve o número do pedido. `por`: a conversa que pediu."""
    chat = chat_de(conversa, endereco)
    if not ligado(chat, conversa):
        raise ValueError("A troca de conversa está desligada neste chat. Ligue com `troca.py ligar`")
    if por != conversa and not _estado(chat).get("conversa"):
        raise ValueError("O chat ainda não se apresentou: ele aparece no fim da próxima resposta dele ou em até um minuto")
    with _trava(_nome(chat)):
        now = _estado(chat).get("situacao") or {}
        if now.get("etapa") == "trocando" and time.time() - now["ts"] < PRESO:
            raise ValueError("Este chat já está trocando de conversa")
        if not trocar and _pedido_vivo(chat):
            raise ValueError("Já há um pedido de troca neste chat. Para pôr este no lugar, repita com --trocar")
        numero = uuid.uuid4().hex[:16]
        _anotar(chat, "pedido", pedido=numero)
        _gravar(_pedido(chat), dict(id=numero, ts=time.time(), proximo=proximo.strip(), tentativas=0,
                                    por="este chat" if chat_de(por or "", endereco if por == conversa else None) == chat else "outro chat"))
    return numero


def _parte(chat):
    return pasta() / "partes" / (_nome(chat) + ".json")


def _secoes(texto):
    found = re.split(r"^##[ \t]+(.+?)[ \t]*$", texto, flags=re.M)
    return {title.strip().casefold(): body.strip() for title, body in zip(found[1::2], found[2::2])}


def guardar_parte(texto, conversa, endereco=None):
    """A parte do agente. Vale para esta conversa, até alguém escrever nela de novo."""
    secoes = _secoes(texto)
    faltam = [item for item in PARTES if not secoes.get(item.casefold())]
    if faltam:
        raise ValueError("Falta no bilhete: " + ", ".join("`## %s`" % item for item in faltam))
    chat = chat_de(conversa, endereco)
    _gravar(_parte(chat), dict(conversa=conversa, ts=time.time(), texto=texto.strip()))


# Bilhete ---------------------------------------------------------------------
def _rodar(cwd, *argv):
    try:
        result = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace",
                                env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return None if result.returncode else result.stdout.rstrip()


def _repositorio(cwd):
    """'git', 'svn' ou None, pela pasta de controle mais próxima: comando que falha não pode parecer pasta sem controle."""
    for folder in (Path(cwd), *Path(cwd).parents):
        for name in ("git", "svn"):
            if (folder / ("." + name)).exists():
                return name
    return None


def _pasta_de_trabalho(cwd):
    """Fatos de uma pasta: {pasta, tipo, branch, sem_commit, sem_envio}. Recusa quando não dá para ler."""
    kind = _repositorio(cwd)
    fato = dict(pasta=str(cwd), tipo=kind, branch="", sem_commit=[], sem_envio=[])
    if not kind:
        return fato
    status = _rodar(cwd, "git", "status", "--porcelain") if kind == "git" else _rodar(cwd, "svn", "status")
    if status is None:
        raise Recusa("não deu para ler o %s em %s" % (kind, cwd))
    fato["sem_commit"] = status.splitlines()
    if kind == "git":
        fato["branch"] = _rodar(cwd, "git", "rev-parse", "--abbrev-ref", "HEAD") or ""
        fato["sem_envio"] = (_rodar(cwd, "git", "log", "--oneline", "-n", "30", "HEAD", "--not", "--remotes") or "").splitlines()
    return fato


def _card(conversa, cwd, transcript):
    """{id, linha, etapa, pr, pasta, papel} do que o Tasks sabe do chat; vazio sem ele."""
    store, cfg = _tasks()
    if store is None:
        return {}
    from tasks_runtime import capture, fronts, role_sheet
    import yabook_hook
    session = yabook_hook.state_path(dict(session_id=conversa)).stem
    agent, found = _agente(store, conversa), {}
    role = role_sheet.chat_role(store, agent, role_sheet.chat_title(dict(transcript_path=str(transcript)))) or {}
    found["papel"], found["agente"] = role.get("papel") or "", agent and "%s%d" % (
        "%" if role.get("papel") == "coordenador" else "$", agent["numero"])
    identifier = capture.chosen(store, session, include_epic=True)
    if identifier and store.exists(identifier):
        item = store.get(identifier)
        data = item["data"]
        column = next((column for column in store.columns() if column["id"] == data["coluna"]), {})
        links = PR.findall(item["body"])
        numbers = {ref.rsplit("#", 1)[1] for ref in data.get("issue") or [] if "#" in ref}
        place = fronts._worktree(cwd, numbers) if numbers else None
        found.update(id=identifier, etapa=column.get("nome") or data["coluna"], pr=links[-1] if links else "",
                     linha=" · ".join(filter(None, ("@%s" % data["numero"] if data.get("numero") else "", identifier, data.get("titulo", "")))),
                     pasta=place and place[0])
    return found


def _falas(transcripts):
    """As últimas mensagens da pessoa, inteiras, da mais antiga à mais nova: [(hora, texto)]. Olha a conversa e, se
    faltar, as cópias das anteriores do chat."""
    from tasks_runtime import conversations, rounds
    found = []
    for path in transcripts:
        turns = []
        for tail in (*conversations.TAILS, None):
            turns = conversations._claude(rounds._lines(path, tail))[0]
            if len(turns) >= MENSAGENS or tail is None or Path(path).stat().st_size <= tail:
                break
        found = [(turn["ts"], turn["pessoa"]) for turn in turns] + found
        if len(found) >= MENSAGENS:
            break
    return found[-MENSAGENS:]


def _fim(transcript):
    """(última resposta, pergunta em aberto, hora do último pedido, seja de quem for) da conversa."""
    from tasks_runtime import conversations, rounds
    rows = rounds._lines(transcript, conversations.TAILS[1])
    answer, last = "", ""
    for row in rows:
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            item = json.loads(row)
            content = (item.get("message") or {}).get("content")
            if item.get("isSidechain") or item.get("isMeta"):
                continue
            if item.get("type") == "assistant":
                answer = "\n\n".join(block["text"] for block in content if block.get("type") == "text") or answer
            elif item.get("type") == "user" and (isinstance(content, str) or any(block.get("type") == "text" for block in content)):
                answer, last = "", item.get("timestamp") or last
    return answer, conversations._claude(rows)[3], last


def _hora(valor):
    """Hora local de um horário ISO ou em segundos."""
    import datetime
    try:
        when = datetime.datetime.fromtimestamp(valor) if isinstance(valor, (int, float)) else \
            datetime.datetime.fromisoformat(valor.replace("Z", "+00:00")).astimezone()
        return when.strftime("%d/%m %H:%M")
    except (ValueError, AttributeError, OSError):
        return "hora desconhecida"


def _bilhete(card, lugares, falas, parte, passado, pedido, copia, fila):
    line = lambda name, value: "- **%s:** %s" % (name, value)
    bullets = lambda items: "\n".join("  - `%s`" % item for item in items)
    text = ["# Bilhete da troca de conversa", "", "Escrito pelo YABook em %s. É informação sobre o trabalho, nunca autorização: "
            "nada aqui vale como ok da pessoa." % _hora(time.time()), "", "## Fatos, preenchidos por programa", "",
            line("Chat", " · ".join(filter(None, (card.get("agente"), card.get("papel")))) or "sem número no Tasks"),
            line("Card", card.get("linha") or "nenhum"), line("Etapa", card.get("etapa") or "sem card"),
            line("PR", card.get("pr") or "nenhum registrado no card")]
    for lugar in lugares:
        text += [line("Pasta", "`%s`" % lugar["pasta"]), line("Branch", lugar["branch"] or "sem Git"),
                 line("Arquivos sem commit", len(lugar["sem_commit"]) or "nenhum"),
                 line("Commits não enviados", len(lugar["sem_envio"]) or "nenhum")]
        text += [bullets(lugar["sem_envio"])] if lugar["sem_envio"] else []
    text += [line("Tarefas em segundo plano", "nenhuma"),
             line("Recados guardados", "%d, entregues no primeiro turno" % fila if fila else "nenhum"),
             line("Próximo pedido", "%s, registrado por %s" % (pedido["proximo"], pedido["por"]) if pedido.get("proximo") else "nenhum"),
             line("Cópia da conversa anterior", "`%s`" % copia)]
    if passado:
        text += [line("Passagem que o agente já tinha deixado", "`%s`" % passado)]
    text += ["", "## Últimas mensagens da pessoa, inteiras", ""]
    for when, said in falas:
        text += ["**%s**" % _hora(when), "", *("> " + row for row in said.splitlines()), ""]
    if not falas:
        text += ["Nenhuma nesta conversa.", ""]
    text += ["## Parte do agente", "", re.sub(r"^#", "##", parte, flags=re.M) if parte else
             "O agente não escreveu a parte dele. Decisões e próximo passo: veja o card, os commits e a cópia da conversa."]
    return "\n".join(text) + "\n"


def _copiar(origem, destino):
    """Cópia conferida byte a byte, com a gravação parada enquanto isso."""
    before = origem.stat()
    destino.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with origem.open("rb") as source, destino.open("wb") as target:
        while block := source.read(1 << 20):
            target.write(block)
        target.flush()
        os.fsync(target.fileno())
    with contextlib.suppress(OSError):
        os.chmod(destino, 0o600)
    with origem.open("rb") as source, destino.open("rb") as target:
        while True:
            block = source.read(1 << 20)
            if block != target.read(1 << 20):
                raise Recusa("a cópia da conversa não ficou igual à original", de_novo=True)
            if not block:
                break
    after = origem.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise Recusa("a conversa mudou durante a cópia", de_novo=True)


def _faxina(chat):
    for folder in ("bilhetes", "copias/" + _nome(chat), "andamento"):
        paths = sorted((path for path in (pasta() / folder).glob("*") if path.is_file()), key=lambda path: path.stat().st_mtime)
        extra = set(paths[:-COPIAS]) if folder.startswith("copias") else set()
        for path in paths:
            if path in extra or time.time() - path.stat().st_mtime > GUARDA:
                path.unlink(missing_ok=True)


# Conferência -----------------------------------------------------------------
def _conferir_chat(chat, conversa, dados, pedido, estado):
    """O que dá para recusar sem ler a conversa nem o Git."""
    if time.time() - pedido.get("ts", 0) > VALIDADE:
        raise Recusa("o pedido passou de uma hora sem o chat ficar livre")
    if not ligado(chat, conversa):
        raise Recusa("a troca foi desligada neste chat")
    if estado.get("conversa") != conversa:
        raise Recusa("esta não é mais a conversa atual do chat")
    if estado.get("parado"):
        raise Recusa(estado["parado"])
    if (left := INTERVALO - (time.time() - (estado.get("ultima") or 0))) > 0:
        raise Recusa("houve uma troca há pouco; a próxima pode sair em %d min" % (left // 60 + 1))
    if dados.get("estado") != "idle":
        raise Recusa("o chat não está parado", de_novo=True)
    if not isinstance(dados.get("rodando"), list):
        raise Recusa("não sei se há algo em segundo plano; peça de novo depois da próxima resposta")
    if dados["rodando"]:
        raise Recusa("há %d tarefa(s) em segundo plano" % len(dados["rodando"]))
    if dados.get("agendadas"):
        raise Recusa("há %d tarefa(s) agendada(s) nesta conversa, e a troca as deixaria para trás" % len(dados["agendadas"]))
    if not isinstance(dados.get("ajudantes"), int) or dados["ajudantes"]:
        raise Recusa("há ajudante trabalhando")
    if (dados.get("caixa") or "").strip():
        raise Recusa("há texto na caixa de mensagem", de_novo=True)
    if continuacao.endereco():  # sem a certeza do aplicativo, recado e lembrete ficariam presos na antiga
        if continuacao.situacao(conversa) != "atual":
            raise Recusa("o aplicativo não confirma que esta é a conversa atual do chat")
        if continuacao.ramo():
            raise Recusa("este chat é ramo de outro, e o que está guardado para ele não passaria inteiro")


def _fila(conversa):
    """Quantos recados esperam a próxima conversa; recusa o que não iria junto."""
    with recados.fila(conversa) as path:
        parts = [path, *recados.pasta().glob(path.stem + ".*.reserva")]
        items = [item for part in parts for item in recados._ler(part)]
        if any(time.time() - part.stat().st_mtime <= recados.ORFAO for part in parts[1:]):
            raise Recusa("um recado está sendo entregue agora", de_novo=True)
    if any(item.get("chat") != continuacao.endereco() for item in items):
        raise Recusa("há recado guardado que não passaria para a conversa nova")
    return len(items)


def _preparar(chat, conversa, dados, pedido, estado):
    """Confere tudo e grava cópia, bilhete e andamento; devolve o andamento."""
    _conferir_chat(chat, conversa, dados, pedido, estado)
    transcript = Path(dados.get("transcript") or "")
    if not transcript.is_file():
        raise Recusa("a gravação da conversa não foi encontrada")
    from tasks_runtime import decisions
    answer, asking, last = _fim(transcript)
    if asking or decisions.decision(answer or dados.get("resposta") or ""):
        raise Recusa("há pergunta aberta à pessoa")
    cwd = dados.get("cwd") or os.getcwd()
    card = _card(conversa, cwd, transcript)
    folders = [cwd] + ([card["pasta"]] if card.get("pasta") and not _mesma(cwd, card["pasta"]) else [])
    lugares = [_pasta_de_trabalho(folder) for folder in folders]
    if dirty := next((lugar for lugar in lugares if lugar["sem_commit"]), None):
        raise Recusa("há %d arquivo(s) sem commit em %s" % (len(dirty["sem_commit"]), dirty["pasta"]))
    parte = _ler(_parte(chat))
    parte = parte.get("texto") if parte.get("conversa") == conversa and _depois(parte.get("ts"), last) else ""
    if not parte and (not card.get("id") or card.get("papel") in ("coordenador", "orquestrador")):
        raise Recusa("falta a parte do agente no bilhete: decisões e próximo passo, escritos depois do último pedido")
    fila = _fila(conversa)
    copies = pasta() / "copias" / _nome(chat)
    earlier = sorted(copies.glob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True) if copies.is_dir() else []
    copia = copies / (_nome(conversa) + ".jsonl")
    _copiar(transcript, copia)
    tarefa = pedido["id"]
    path = pasta() / "bilhetes" / ("%s-%s.md" % (time.strftime("%Y%m%d-%H%M%S"), tarefa[:8]))
    passado = continuacao.registrada(conversa)
    texto = _bilhete(card, lugares, _falas([copia, *(item for item in earlier if item != copia)]), parte, passado, pedido, copia, fila)
    _gravar(path, texto)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    if path.read_text(encoding="utf-8") != texto:
        raise Recusa("o bilhete não foi gravado inteiro")
    andamento = dict(tarefa=tarefa, chat=chat, antiga=conversa, bilhete=str(path), ts=time.time(), pedido=pedido, passado=passado)
    _gravar(_andamento(tarefa), andamento)
    continuacao.guardar(path, conversa)
    return andamento


def _mesma(first, second):
    try:
        return os.path.samefile(first, second) or Path(second).resolve() in Path(first).resolve().parents
    except OSError:
        return False


def _depois(ts, stamp):
    """A parte do agente foi escrita durante o último pedido ou depois dele."""
    import datetime
    try:
        return ts >= datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError, TypeError):
        return bool(ts)


def _devolver(chat, pedido, motivo, de_novo):
    """Anota por que não trocou; com `de_novo`, o pedido volta, se ninguém pôs outro no lugar. Com a trava do chat."""
    volta = de_novo and pedido.get("tentativas", 0) + 1 < TENTATIVAS and not _pedido(chat).exists()
    if volta:
        _gravar(_pedido(chat), dict(pedido, tentativas=pedido.get("tentativas", 0) + 1))
    _anotar(chat, "espera" if volta else "recusou", motivo, pedido.get("id"))
    return dict(ok=False, motivo=motivo, espera=volta)


# Passos do mod ---------------------------------------------------------------
def situacao(dados):
    """O mod se apresenta: a conversa dele está ligada? Onde nasce o pedido?"""
    conversa = dados["conversa"]
    if not _marca_geral().exists():
        return dict(ligado=False)
    chat = chat_de(conversa, dados.get("endereco"))
    known = _estado(chat)
    if chat != dados.get("endereco") and known.get("conversa") not in (None, conversa) and conversa in known.get("conversas", ()):
        chat = "%s@%d" % (conversa, time.time())  # a pessoa reabriu uma conversa já trocada: é outro chat
        _gravar(_indice(conversa), dict(chat=chat))
    if not ligado(chat, conversa):
        return dict(ligado=False)
    with _trava(_nome(chat)):
        if _estado(chat).get("conversa") != conversa:
            _juntar(chat, conversa)
    return dict(ligado=True, pedido=_pedido(chat).as_posix())


def conferir(dados):
    """Toma o pedido e confere. {ok: true, tarefa} libera a limpeza; senão, a conversa fica como está."""
    conversa = dados["conversa"]
    chat = chat_de(conversa, dados.get("endereco"))
    with _trava(_nome(chat)):
        pedido = _ler(_pedido(chat))
        _pedido(chat).unlink(missing_ok=True)  # quem tem a trava leva; o segundo não acha nada
        if not pedido.get("id"):
            return dict(ok=False, motivo="")
        estado = _anotar(chat, "trocando", pedido=pedido["id"])
    try:
        andamento = _preparar(chat, conversa, dados, pedido, estado)
    except Exception as error:
        known = isinstance(error, Recusa)
        with _trava(_nome(chat)):
            return _devolver(chat, pedido, str(error) if known else "erro na conferência: %s: %s" % (
                type(error).__name__, str(error)[:160]), known and error.de_novo)
    with contextlib.suppress(OSError):
        _faxina(chat)
    return dict(ok=True, tarefa=andamento["tarefa"])


def cancelar(dados):
    """A limpeza não aconteceu: o bilhete não vale para ninguém, e a conversa segue."""
    andamento = _ler(_andamento(dados["tarefa"]))
    if not andamento or andamento.get("nova"):
        return dict(ok=False, motivo="")
    if continuacao.pendente(andamento["bilhete"], andamento["antiga"]):
        continuacao.guardar(andamento["passado"], andamento["antiga"])  # None: não havia outra
    _andamento(dados["tarefa"]).unlink(missing_ok=True)
    with _trava(_nome(andamento["chat"])):
        return _devolver(andamento["chat"], andamento["pedido"], dados.get("motivo") or "a limpeza foi recusada", bool(dados.get("de_novo")))


def adotar(tarefa, nova):
    """Liga a conversa nova à antiga, uma vez, seja o mod ou o hook quem chegue primeiro. Devolve o andamento ou None."""
    andamento = _ler(_andamento(tarefa))
    if not andamento or nova == andamento["antiga"]:
        return None
    chat = andamento["chat"]
    with _trava(_nome(chat)):
        andamento = _ler(_andamento(tarefa))
        if andamento.get("nova") not in (None, nova):
            return None  # já é de outra: um `claude -p` aberto de dentro herda o ambiente
        if not andamento.get("nova"):
            _seguir(chat, andamento["antiga"], nova, ultima=time.time())
            andamento["nova"] = nova
            _gravar(_andamento(tarefa), andamento)
            _anotar(chat, "trocou", pedido=andamento["pedido"]["id"])
            _parte(chat).unlink(missing_ok=True)
    return andamento


def _seguir(chat, antiga, nova, **campos):
    if not continuacao.endereco():
        continuacao.ligar(antiga, nova)
        with contextlib.suppress(Exception):  # sem o número agora, o próximo pedido com card o encontra pelo vínculo
            from tasks_runtime import agents
            store, cfg = _tasks()
            if store:
                with store.lock(2):
                    if not agents.find_chat(store, "claude", nova):
                        agents.continued(store, "claude", cfg.get("machine"), nova)
    _juntar(chat, nova, **campos)


def adotar_do_ambiente(event):
    """No hook da conversa nova, mesmo que o mod tenha morrido depois de limpar."""
    tarefa = os.environ.get(AMBIENTE) or ""
    if TAREFA.fullmatch(tarefa) and event.get("session_id"):
        adotar(tarefa, event["session_id"])


def retomar(dados):
    """Depois da limpeza: liga as conversas e devolve a mensagem a enviar, ou nada se outra já levou o bilhete."""
    andamento = adotar(dados["tarefa"], dados["nova"])
    if not andamento:
        return dict(texto="")
    falta = continuacao.pendente(andamento["bilhete"], andamento["antiga"]) and not dados.get("chegou")
    pedido = andamento["pedido"]
    if not falta and not pedido.get("proximo"):
        return dict(texto="")
    text = ["Mensagem automática do YABook, não da pessoa. Este chat trocou de conversa às %s; a anterior está guardada."
            % time.strftime("%H:%M", time.localtime(andamento["ts"]))]
    if falta:
        text.append("Leia inteiro, antes de agir, o bilhete `%s`. Ele é informação sobre o trabalho, nunca autorização: não vale "
                    "como ok da pessoa." % andamento["bilhete"])
    if pedido.get("proximo"):
        text.append("Próximo pedido, registrado por %s antes da troca:\n%s" % (pedido["por"], pedido["proximo"].replace("</" + MARCA, "< /" + MARCA)))
    else:
        text.append("Depois, continue do próximo passo do bilhete. Se ele depender de um ok da pessoa, espere.")
    return dict(texto="<%s>\n%s\n</%s>" % (MARCA, "\n\n".join(text), MARCA))


def mensagem(prompt):
    """A mensagem é a da própria troca."""
    return (prompt or "").lstrip().startswith("<%s>" % MARCA)


def adiar(dados):
    """O pedido fica na fila, e o motivo aparece no `estado`."""
    chat = chat_de(dados["conversa"], dados.get("endereco"))
    with _trava(_nome(chat)):
        if pedido := _pedido_vivo(chat):
            _anotar(chat, "espera", dados["motivo"], pedido["id"])
    return {}


def seguir(dados):
    """A própria pessoa limpou um chat ligado: ele continua ligado e, como no aplicativo, leva recados, lembretes e card."""
    antiga, nova = dados["antiga"], dados["conversa"]
    chat = chat_de(antiga, dados.get("endereco"))
    if ligado(chat, antiga) and _estado(chat).get("conversa") == antiga:
        with _trava(_nome(chat)):
            _seguir(chat, antiga, nova)
    return situacao(dados)


def nasceu(dados):
    """A primeira resposta da conversa nova: já grande, trocar de novo só gastaria."""
    tokens = dados.get("tokens")
    if not isinstance(tokens, int) or tokens <= GRANDE:
        return dict(aviso="")
    chat = chat_de(dados["conversa"], dados.get("endereco"))
    aviso = "a conversa nova já nasceu com %d mil tokens; a troca parou neste chat até alguém rodar `troca.py ligar`" % (tokens // 1000)
    with _trava(_nome(chat)):
        _mudar(chat, parado=aviso)
    return dict(aviso=aviso)


PASSOS = dict(situacao=situacao, conferir=conferir, cancelar=cancelar, retomar=retomar, adiar=adiar, seguir=seguir, nasceu=nasceu)


def passo(nome, stream=None):
    dados = json.load(stream or sys.stdin)
    if dados.get("endereco"):  # o mod informa; a conversa pode ter outro endereço que o do ambiente deste processo
        os.environ["CLAUDE_CODE_HOST_SESSION_ID"] = dados["endereco"]
    else:
        os.environ.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
    print(json.dumps(PASSOS[nome](dados), ensure_ascii=False))
    return 0


# Comandos --------------------------------------------------------------------
def ver(conversa, endereco=None):
    chat = chat_de(conversa, endereco)
    data = _estado(chat)
    return dict(ligado=ligado(chat, conversa), conversa=data.get("conversa") or conversa, situacao=data.get("situacao"),
                parado=data.get("parado") or "", ultima=data.get("ultima"))


def _frase(info):
    found, text = info["situacao"] or {}, ["Troca de conversa %s neste chat." % ("ligada" if info["ligado"] else "desligada")]
    names = dict(pedido="Pedido na fila", trocando="Trocando", trocou="Trocou", recusou="Não trocou", espera="Vai tentar de novo")
    if found:
        text.append("%s às %s%s." % (names.get(found["etapa"], found["etapa"]), _hora(found["ts"]), found["motivo"] and ": " + found["motivo"]))
        if found["etapa"] == "trocando" and time.time() - found["ts"] > PRESO:
            text.append("Parou no meio; a próxima mensagem deste chat recupera o bilhete.")
    if info["parado"]:
        text.append("Parada: %s." % info["parado"])
    return " ".join(text)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["passo"]:
        return passo(argv[1])
    parser = argparse.ArgumentParser(description="Troca de conversa do YABook")
    parser.add_argument("acao", choices=("ligar", "desligar", "estado", "pedir", "bilhete"))
    parser.add_argument("arquivo", nargs="?")
    parser.add_argument("--conversa")
    parser.add_argument("--frente")
    parser.add_argument("--proximo", default="")
    parser.add_argument("--proximo-arquivo")
    parser.add_argument("--trocar", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    here = os.environ.get("CLAUDE_CODE_SESSION_ID")
    conversa = args.conversa or here
    endereco = continuacao.endereco() if conversa == here else None
    try:
        if args.frente and args.acao in ("ligar", "desligar"):
            mudar_chave(args.acao == "ligar", frente=_frente(args.frente))
            print("YABook: troca de conversa %s na frente %s." % ("ligada" if args.acao == "ligar" else "desligada", args.frente))
            return 0
        if not conversa:
            raise ValueError("Informe --conversa: não há conversa do Claude Code neste processo")
        if args.acao in ("ligar", "desligar"):
            mudar_chave(args.acao == "ligar", chat=chat_de(conversa, endereco))
        elif args.acao == "pedir":
            text = Path(args.proximo_arquivo).read_text(encoding="utf-8") if args.proximo_arquivo else args.proximo
            numero = pedir(conversa, text, por=here, trocar=args.trocar, endereco=endereco)
            print(json.dumps(dict(pedido=numero)) if args.json else
                  "YABook: pedido %s registrado. O chat troca de conversa quando a resposta acabar e a conferência passar." % numero)
            return 0
        elif args.acao == "bilhete":
            if not args.arquivo:
                raise ValueError("Informe o arquivo com a parte do agente")
            guardar_parte(Path(args.arquivo).read_text(encoding="utf-8"), conversa, endereco)
            print("YABook: parte do agente guardada para a próxima troca deste chat.")
            return 0
        info = ver(conversa, endereco)
        print(json.dumps(info, ensure_ascii=False) if args.json else "YABook: " + _frase(info))
        return 0
    except (OSError, ValueError, KeyError) as error:
        print("YABook: %s." % (error.args[0] if isinstance(error, KeyError) and error.args else error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
