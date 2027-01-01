"""Troca de conversa (#1327): guarda um bilhete, limpa o chat parado e retoma na conversa nova, sem ninguém digitar.

Quem limpa é o mod `hooks/troca.ts`, no processo do Claude Code: ele só decide a hora. Toda regra fica aqui, e ele chama
os passos internos com um JSON na entrada e outro na saída. Nada aqui usa modelo, rede ou permissão.

Vem desligado. Desligada em todos os chats, a pasta não tem `ligado.json`: o mod só confere se ele existe.

    python troca.py ligar | desligar | estado [--para <chat>] [--frente <nome>] [--json]
    python troca.py pedir [trocar | acordar] [--para <chat>] [--texto <texto> | --texto-arquivo <arquivo>] [--trocar]
    python troca.py bilhete <arquivo.md>          a parte do agente, com `## Decisões` e `## Próximo passo`
    python troca.py pendencias <arquivo.json> [--para <chat>]     o que espera resposta da pessoa

`<chat>` é o número (`%96`, `$12`) ou qualquer conversa que o chat já teve: quem pede não precisa saber a de hoje.

CAIXA DE PEDIDOS, para outro programa. `pedir()` devolve um identificador único e grava o pedido em
`<config>/troca/pedidos/<chat>/`. O mod do chat parado confere a cada 3 segundos se há sinal, sem modelo e sem abrir
turno; chat ocupado espera a resposta acabar. Só aceita chat com a função ligada que já se apresentou. Dois tipos:
- `trocar`: confere, limpa e abre a conversa nova com o bilhete e, se houver, `texto`. Vale uma hora; um por chat.
- `acordar`: só abre um turno com `texto`. Não vence.
Tipo que este programa não conhece fica na caixa, sem travar os outros, e aparece em `estado`.

Os pedidos saem um por vez, em ordem; só o `trocar` que espera uma resposta completa (conversa reaberta, turno cortado)
deixa passar à frente o `acordar`, cuja resposta o destrava. Trava geral: `TURNOS` turnos automáticos por hora em cada chat,
sem mensagem da pessoa nem tarefa nova no meio; daí em diante o pedido espera na caixa, sem abrir turno. Cada um só deixa a caixa depois de o turno dele começar. O texto vai marcado
como do YABook, nunca como da pessoa, com o identificador: se tudo cair depois do envio, é a gravação da conversa que
diz se o turno começou, e só o que não começou sai de novo.

Sozinha, sem fila, frente nem card, a troca ligada num chat ainda se pede (`gatilho`): conversa parada há 50 minutos com mais
de 125 mil tokens, ou com mais de 250 mil ao concluir uma etapa, que é commit, PR aberto ou juntado (`etapa`, chamada pelo
hook) ou evento da fila.

`estado --json` traz `caixa` (o que falta) e `historico` (os últimos, por `pedido`), com a etapa:
- `espera`: chegou mensagem, há texto na caixa de texto ou a pessoa apertou Stop. Continua na caixa; `trocar` desiste na
  terceira tentativa.
- `trocou` e `acordou`: o turno começou. `recusou`: a conferência reprovou, com `motivo`; a conversa ficou como estava e
  o pedido, com o texto dele, acabou.

Pendências: lista de `{"texto", "card", "imagem", "aberta", "respondida"}`, só `texto` obrigatório, trocada inteira a cada
gravação. As sem resposta vão no bilhete. `aberta`: a pergunta foi feita neste chat; sem resposta, segura a limpeza do
coordenador.

Bilhete: fatos preenchidos por programa e a parte do agente. No turno que o `gatilho` pede, ela é a própria resposta, com as
duas seções, e o programa a recolhe da gravação; a mensagem da conversa nova leva o bilhete no texto. Nenhum dos dois depende
de ferramenta, que num chat comum pararia à espera de permissão. É informação, nunca autorização. Fica, com a cópia da
conversa, ao lado do config do YABook: fora do repositório e da sincronização.

Queda entre limpar e retomar: antes de limpar, o mod põe o número do andamento em `YABOOK_TROCA`, no próprio processo. O
hook da próxima mensagem o herda, reconhece a conversa nova e entrega o bilhete (`adotar_do_ambiente`).

O rascunho só é visto onde o próprio Claude Code desenha a caixa de texto. Na extensão do VS Code e no aplicativo quem a
desenha é o host, e o mod lê vazio: ali a conferência não protege o rascunho, só a mensagem já enviada.
"""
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
FRIO, CHEIO = 125_000, 250_000  # tokens que pedem a troca: parado há 50 min e em etapa concluída
GRANDE = 150_000  # conversa nova que já nasce com mais tokens que isto não resolve nada: para e avisa
VALIDADE = 3_600  # segundos em que um pedido de troca ainda vale
PRESO = 180  # segundos sem notícia de um passo até dar por certo que ele caiu
TENTATIVAS = 3
GUARDA = 14 * 86_400  # bilhetes, cópias e andamentos mais velhos que isto saem
COPIAS = 3  # por chat
MENSAGENS = 5
NOVOS = 20  # arquivos não rastreados citados no bilhete
TIPOS = ("trocar", "acordar")
VENCIDO = "o pedido passou de uma hora sem o chat ficar livre"
HISTORICO = 30
HORA = 3_600
# Turnos automáticos por hora num chat, sem fala da pessoa nem tarefa nova. Três desenvolvedores com uma dúvida cada, uma tela, um
# resumo e um chat parado dão 6; mais que isso sem ninguém ler é repetição.
TURNOS = 6
LIMITE = "este chat já abriu %d turnos automáticos na última hora, sem mensagem da pessoa nem tarefa nova; escreva nele para continuar já" % TURNOS
TAREFA = re.compile(r"[0-9a-f]{16}")
DESLIGADA = "a troca foi desligada neste chat"
MARCA = "yabook-pedido"
PARTES = ("Decisões", "Próximo passo")
PEDE_PARTE = "Responda só com duas seções curtas, `## Decisões` e `## Próximo passo`"
NA_MENSAGEM = 16_000  # caracteres do bilhete que vão no texto da retomada; maior que isto, só a parte do agente
FORA = re.compile(r"^[ \t]*(```+|~~~+).*?^[ \t]*\1[ \t]*$|`[^`\n]+`|^[ \t]*>[^\n]*$|(?<=\])\([^)\n]*\)|https?://[^\s)>]+", re.M | re.S)  # código, citação e endereço
# Pedido de ok, confirmação, escolha ou espera sem "?". Largo de propósito: só segura a limpeza, e segurar à toa não perde nada.
PEDE = re.compile(r"""\b(?:
    (?:seu|sua|teu|tua)\s+(?:\w+\s+)?(?:ok|aval|autoriza\w+|aprova\w+|confirma\w+|resposta|decis\w+|escolha|permiss\w+|retorno|sinal|libera\w+|prefer\w+|opini\w+)
  | (?:um|de|do|com|dê|dá|d[ao]r|o)\s+ok | ok\s+(?:da\s+pessoa|para|pra)
  | aguard(?:o|ando|amos) | no\s+aguardo | esper(?:o|ando) | à\s+espera | espera\s+(?:você|a\s+pessoa|por\s+você)
  | confirm(?:a|e|ar|em) | escolh(?:a|e|er) | decid(?:a|e|ir) | (?:você|se)\s+prefer\w+
  | (?:me|nos)\s+(?:dig[ae]|diz|avis[ae]|fal[ae]|respond[ae]|mand[ae]|indi(?:ca|que)|inform[ae]|dê|dá|pass[ae]|envi[ae]|cont[ae]|mostr[ae])
  | (?:diga|avise|responda|informe|indique|autorize|aprove|libere)
  | (?:só|se|quando|caso|assim\s+que)\s+(?:você\s+)?(?:quiser|preferir|concordar|aprovar|autorizar|confirmar|topar|liberar|puder|mandar|decidir|escolher)
  | (?:depende|falta|preciso|precisa|cabe)\s+(?:só\s+)?(?:de|a|que)?\s*você | preciso\s+(?:saber|de\s+(?:um|uma|autoriza\w+|aprova\w+|permiss\w+|resposta))
  | let\s+me\s+know | your\s+(?:ok|approval|confirmation|answer|call|go-ahead) | waiting\s+(?:for|on)\s+you | please\s+(?:confirm|choose|approve)
)\b""", re.I | re.X)
PR = re.compile(r"https?://[^/\s]+/[\w.-]+/[\w.-]+/pulls?/\d+")


class Recusa(Exception):
    """A troca não acontece agora. `de_novo`: o pedido fica na caixa e tenta outra vez depois."""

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


def _caixa(chat):
    return pasta() / "pedidos" / _nome(chat)


def _sinal(chat):
    """O arquivo que o mod confere: existe quando há pedido que este programa sabe atender."""
    return pasta() / "pedidos" / (_nome(chat) + ".sinal")


def pedidos(chat):
    """Os pedidos da caixa, em ordem. O que não abre fica onde está e não trava os outros."""
    found = []
    for path in sorted(_caixa(chat).glob("*.json")):
        if (data := _ler(path)).get("id"):
            found.append(dict(data, arquivo=path))
    return found


def _marcar(pedido, **campos):
    """Muda um pedido na caixa; quem chama tem a trava do chat."""
    pedido.update(campos)
    _gravar(pedido["arquivo"], {key: value for key, value in pedido.items() if key != "arquivo"})


def _sinalizar(chat):
    if any(item["tipo"] in TIPOS for item in pedidos(chat)):
        _gravar(_sinal(chat), "1")
    else:
        _sinal(chat).unlink(missing_ok=True)


def _andamento(tarefa):
    return pasta() / "andamento" / (tarefa + ".json")


def _estado(chat):
    return _ler(pasta() / "chats" / (_nome(chat) + ".json"))


def _mudar(chat, **campos):
    """Muda o estado do chat; quem chama tem a trava dele."""
    data = dict(_estado(chat), chat=chat, **campos)
    _gravar(pasta() / "chats" / (_nome(chat) + ".json"), data)
    return data


def _anotar(chat, pedido, etapa, motivo=""):
    """O que houve com um pedido; uma linha por pedido, com a última etapa. Com a trava do chat."""
    recados.medir(event="Troca", result=etapa, tipo=pedido.get("tipo"))
    known = [item for item in _estado(chat).get("historico") or [] if item["pedido"] != pedido["id"]]
    _mudar(chat, historico=[*known, dict(pedido=pedido["id"], tipo=pedido["tipo"], etapa=etapa, motivo=motivo, ts=time.time())][-HISTORICO:])


def _tirar(chat, pedido, etapa, motivo="", turno=True):
    """O pedido acabou. Anota antes de apagar: caindo no meio, sobra pedido, nunca silêncio. `turno`: abriu um turno, que
    conta para a trava geral; a tarefa nova recomeça a conta."""
    _anotar(chat, pedido, etapa, motivo)
    if turno and etapa in ("trocou", "acordou"):
        _mudar(chat, automaticos=[] if pedido.get("nova") else [*(_estado(chat).get("automaticos") or []), time.time()][-TURNOS:])
    pedido["arquivo"].unlink(missing_ok=True)
    _andamento(pedido["id"]).unlink(missing_ok=True)
    _sinalizar(chat)


def _no_limite(chat, dados):
    """Este chat já abriu turnos automáticos demais nesta hora. A fala da pessoa vem da gravação, lida só quando a conta enche."""
    feitos = [ts for ts in _estado(chat).get("automaticos") or [] if ts > time.time() - HORA]
    if len(feitos) < TURNOS:
        return False
    fala = 0
    with contextlib.suppress(Exception):  # sem a gravação, vale a trava
        copias = sorted((pasta() / "copias" / _nome(chat)).glob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)
        fala = max((_segundos(quando) for quando, _ in _falas([Path(dados["transcript"]), *copias])), default=0)
    return sum(ts > fala for ts in feitos) >= TURNOS


def _indice(conversa):
    return pasta() / "conversas" / (_nome(conversa) + ".json")


def _juntar(chat, conversa, **campos):
    """`conversa` passa a ser a atual do chat; quem chama tem a trava dele."""
    known = [item for item in _estado(chat).get("conversas") or [] if item != conversa]
    _gravar(_indice(conversa), dict(chat=chat))
    return _mudar(chat, conversa=conversa, conversas=[*known, conversa], **campos)


def conversa_de(quem):
    """A conversa por onde achar o chat de `quem`: um número do Tasks ou a própria conversa. Número com mais de um chat
    só vale se um único se apresentou e ele for o último usado: na dúvida, quem pede diz a conversa."""
    from tasks_runtime import agents
    if not agents.is_ref(quem):
        return quem if _indice(quem).exists() else agents.current_conversations([quem]).get(quem, quem)
    store, cfg = _tasks()
    if store is None:
        raise ValueError("Achar o chat pelo número precisa do YABook Tasks neste computador")
    chats = [item for item in agents.get(store, quem).get("chats", ()) if item.get("provedor") == "claude" and item.get("conversa")
             and item.get("maquina") in (None, "", cfg.get("machine"))]
    chats = [item["conversa"] for item in sorted(chats, key=lambda item: str(item.get("ultimo") or ""), reverse=True)]
    if not chats:
        raise ValueError("%s não tem chat do Claude neste computador" % quem)
    today = agents.current_conversations(chats)
    found = {}  # chat: conversa, do usado por último ao mais antigo
    for item in chats:
        item = today.get(item, item)
        found.setdefault(chat_de(item), item)
    known = [chat for chat in found if _estado(chat).get("conversa")]
    if len(found) > 1 and known != [next(iter(found))]:
        raise ValueError("%s tem mais de um chat neste computador. Informe a conversa exata: %s" % (quem, ", ".join(found.values())))
    return next(iter(found.values()))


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
    chats = data.get("chats") or {}
    own = chats.get(chat)
    if own is None and not _indice(conversa).exists():  # ligado pela conversa, antes de o chat dizer o endereço
        own = chats.get(conversa)
    if own is not None or not data.get("frentes"):
        return bool(own)
    try:
        from tasks_runtime import fronts, team
        store, _ = _tasks()
        agent = _agente(store, conversa) if store else None
        return bool(agent) and team.own_front(agent, fronts.listing(store)) in data["frentes"]
    except Exception:  # na dúvida, desligado
        return False


def _desligado(chat):
    """Desligado de propósito, e não só por ninguém ter ligado."""
    return (_ler(_marca_geral()).get("chats") or {}).get(chat) is False


def _passar_chave(chat, conversa):
    """A chave posta pela conversa passa ao endereço do chat, ligada ou desligada: a conversa muda no próximo /clear."""
    if chat == conversa or _indice(conversa).exists():
        return
    if conversa in (_ler(_marca_geral()).get("chats") or {}):
        with _trava("geral"):
            data = _ler(_marca_geral())
            if conversa in (data.get("chats") or {}):
                own = data["chats"].pop(conversa)
                data["chats"].setdefault(chat, own)
                _gravar(_marca_geral(), data)
    if _desligado(chat):  # para quem o ligar de fora pela conversa achar o endereço
        _gravar(_indice(conversa), dict(chat=chat))


def mudar_chave(valor, chat=None, frente=None):
    """Liga ou desliga um chat ou uma frente. O chat desligado de propósito vence a frente ligada, mesmo a que for ligada
    depois; None esquece a escolha, e o chat volta a seguir a frente."""
    with _trava("geral"):
        data = _ler(_marca_geral())
        chats, frentes = dict(data.get("chats") or {}), dict(data.get("frentes") or {})
        if frente:
            frentes.pop(frente, None)
            if valor:
                frentes[frente] = time.time()
        else:
            chats.pop(chat, None)
            if valor is not None:
                chats[chat] = valor
        if frentes or chats:
            _gravar(_marca_geral(), dict(chats=chats, frentes=frentes))
        else:
            _marca_geral().unlink(missing_ok=True)
    if chat:
        with _trava(_nome(chat)):
            if valor:
                _mudar(chat, parado="")
            elif valor is False:
                _esvaziar(chat)


def _esvaziar(chat):
    """Tira tudo da caixa; quem chama tem a trava do chat."""
    for pedido in pedidos(chat):  # tipo desconhecido inclusive: desligado, nada fica para depois
        if pedido.get("fase") in (None, "na_caixa") and not _ler(_andamento(pedido["id"])).get("nova"):
            _tirar(chat, pedido, "recusou", DESLIGADA)
        else:  # no meio: `liberar` para antes da limpeza; se já limpou, a retomada termina
            _marcar(pedido, cancelado=DESLIGADA)


def esvaziar(chat):
    with _trava(_nome(chat)):
        _esvaziar(chat)


def chats():
    """Os chats que já se apresentaram neste PC."""
    return [data["chat"] for path in (pasta() / "chats").glob("*.json") if (data := _ler(path)).get("chat")]


def apagar(path):
    """Apaga mesmo com outro processo lendo: no Windows isso recusa por um instante."""
    for _ in range(20):
        try:
            return path.unlink(missing_ok=True)
        except OSError:
            time.sleep(0.05)
    path.write_text("{}", encoding="utf-8")


def apagar_chaves(frentes=None):
    """Desliga estas frentes ou, sem elas, tudo. Só mexe no arquivo da chave: não abre o quadro nem depende da trava. O
    chat desligado de propósito continua assim."""
    def mudar():
        data = _ler(_marca_geral())
        left = {key: value for key, value in (data.get("frentes") or {}).items() if frentes is not None and key not in frentes}
        chats = {key: value for key, value in (data.get("chats") or {}).items() if frentes is not None or not value}
        if left or chats:
            _gravar(_marca_geral(), dict(chats=chats, frentes=left))
        else:
            apagar(_marca_geral())
    if not pasta().is_dir():
        return
    try:
        with _trava("geral"):
            mudar()
    except BlockingIOError:
        mudar()


# Pedido ----------------------------------------------------------------------
def pedir(quem, texto="", por=None, tipo="trocar", trocar=False, endereco=None, numero=None, card=None, nova=False):
    """Põe um pedido na caixa do chat de `quem` (número ou conversa); devolve o identificador. `por`: a conversa que
    pediu. `trocar`: no lugar do pedido de troca que ainda esperava. `endereco`: o do aplicativo, só para o próprio chat.
    `numero`: o identificador que quem pede já guardou; repetir com o mesmo não põe outro. `card`: a tarefa em que o turno
    começa; como cada uma só sai da fila uma vez, não espera o intervalo entre trocas. `nova`: é tarefa nova, e a trava geral
    não a segura."""
    conversa, texto = conversa_de(quem), texto.strip()
    if tipo == "acordar" and not texto:
        raise ValueError("Acordar um chat precisa de um texto")
    chat = chat_de(conversa, endereco)
    if not ligado(chat, _estado(chat).get("conversa") or conversa):
        raise ValueError("A troca de conversa está desligada neste chat. Ligue com `troca.py ligar`")
    if por != conversa and not _estado(chat).get("conversa"):
        raise ValueError("O chat ainda não se apresentou: ele aparece no fim da próxima resposta dele ou em até um minuto")
    with _trava(_nome(chat)):
        if numero and (_achar(chat, numero) or any(item["pedido"] == numero for item in _estado(chat).get("historico") or [])):
            return numero
        for antigo in pedidos(chat) if tipo == "trocar" else ():
            if antigo["tipo"] != "trocar" or time.time() - antigo["ts"] > VALIDADE:
                continue
            if not trocar or antigo["fase"] != "na_caixa":
                raise ValueError("Já há um pedido de troca neste chat. Para pôr este no lugar, repita com --trocar")
            _tirar(chat, antigo, "recusou", "outro pedido entrou no lugar")
        pedido = dict(id=numero or uuid.uuid4().hex[:16], tipo=tipo, texto=texto, card=card, nova=nova, ts=time.time(), fase="na_caixa", em=0, tentativas=0,
                      por="este chat" if chat_de(por or "", endereco if por == conversa else None) == chat else "outro chat")
        _gravar(_caixa(chat) / ("%020d-%s.json" % (time.time_ns(), pedido["id"])), pedido)
        _sinalizar(chat)
    return pedido["id"]


def retirar(chat, numero, motivo):
    """Tira da caixa o pedido cujo turno ainda não começou. Devolve a etapa em que ele ficou: `recusou` ou, se já tinha
    começado, `acordou` ou `trocou`; None quando não está mais lá. No meio da limpeza ele fica até o fim dela, cancelado:
    sem ele, a conversa nova perderia o vínculo com a antiga."""
    with _trava(_nome(chat)):
        if not (pedido := _achar(chat, numero)):
            return None
        if pedido["fase"] in ("conferindo", "limpando"):
            _marcar(pedido, cancelado=motivo)
            return "recusou"
        etapa = "recusou" if pedido["fase"] != "enviado" or not _comecou(pedido) else "trocou" if pedido["tipo"] == "trocar" else "acordou"
        _tirar(chat, pedido, etapa, motivo if etapa == "recusou" else "")
    return etapa


def _pendencias(chat):
    """As que ainda esperam resposta da pessoa, com as telas que a fila mandou para este chat."""
    found = list(_ler(pasta() / "pendencias" / (_nome(chat) + ".json")).get("itens") or [])
    if (pasta() / "fila").is_dir():
        import fila
        found += fila.pendencias(chat)
    return [item for item in found if not item.get("respondida")]


def guardar_pendencias(itens, quem, endereco=None):
    """Troca a lista de pendências da pessoa deste chat. Ela segue o chat de uma conversa para a outra."""
    if not isinstance(itens, list) or not all(isinstance(item, dict) and str(item.get("texto") or "").strip() for item in itens):
        raise ValueError("As pendências são uma lista de objetos com `texto`")
    _gravar(pasta() / "pendencias" / (_nome(chat_de(conversa_de(quem), endereco)) + ".json"), dict(itens=itens, ts=time.time()))


def _parte(chat):
    return pasta() / "partes" / (_nome(chat) + ".json")


def _secoes(texto):
    found = re.split(r"^##[ \t]+(.+?)[ \t]*$", texto, flags=re.M)
    return {title.strip(" \t:*").casefold(): body.strip() for title, body in zip(found[1::2], found[2::2])}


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
    fato = dict(pasta=str(cwd), tipo=kind, branch="", sem_commit=[], novos=[], sem_envio=[])
    if not kind:
        return fato
    status = _rodar(cwd, "git", "status", "--porcelain") if kind == "git" else _rodar(cwd, "svn", "status")
    if status is None:
        raise Recusa("não deu para ler o %s em %s" % (kind, cwd))
    for row in status.splitlines():  # arquivo não rastreado continua no lugar depois da limpeza: só é contado no bilhete
        fato["novos" if row.startswith("?") else "sem_commit"].append(row)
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


def _pediu_a_parte(item):
    """O id do pedido deste mod que mandou escrever a parte do agente, se é ele que abre este turno; senão, vazio."""
    content = (item.get("message") or {}).get("content")
    text = content if isinstance(content, str) else "\n".join(block.get("text") or "" for block in content or [] if block.get("type") == "text")
    found = re.search(r'<%s id="([0-9a-f]{16})">' % MARCA, text)
    return found[1] if found and PEDE_PARTE in text and (item.get("origin") or {}).get("kind") == "plugin" else ""


def _sem_a_parte(texto):
    """A resposta sem as duas seções do bilhete: o que elas contam já foi decidido ou segue para a conversa nova."""
    pieces = re.split(r"^(?=##[ \t])", texto or "", flags=re.M)
    return "".join(piece for piece in pieces if not set(_secoes(piece)) & {item.casefold() for item in PARTES})


def _fim(transcript):
    """(última resposta, pergunta em aberto, hora do último pedido, seja de quem for, a parte que o agente escreveu na
    resposta e o pedido que a mandou escrever) da conversa. Hora vazia: não achou."""
    from tasks_runtime import conversations, rounds
    for tail in (*conversations.TAILS, None):  # o último pedido de um turno longo fica muito atrás
        found = _fim_do_trecho(rounds._lines(transcript, tail))
        if found[2] or tail is None or Path(transcript).stat().st_size <= tail:
            return found


def _fim_do_trecho(rows):
    from tasks_runtime import conversations
    answer, last, pediu, inteira = "", "", "", False
    for row in rows:
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            item = json.loads(row)
            content = (item.get("message") or {}).get("content")
            if item.get("isSidechain") or item.get("isMeta"):
                continue
            if item.get("type") == "assistant":
                answer = "\n\n".join(block["text"] for block in content if block.get("type") == "text") or answer
                inteira = item["message"].get("stop_reason") in ("end_turn", "stop_sequence")
            elif item.get("type") == "user" and (isinstance(content, str) or any(block.get("type") == "text" for block in content)):
                answer, last, pediu, inteira = "", item.get("timestamp") or "", _pediu_a_parte(item), False
            elif (item.get("attachment") or {}).get("type") == "queued_command":  # mensagem que entrou no meio do turno
                last, pediu = item.get("timestamp") or "", ""
    secoes = _secoes(answer) if pediu and inteira else {}
    parte = "\n\n".join("## %s\n%s" % (item, secoes[item.casefold()]) for item in PARTES) if all(secoes.get(item.casefold()) for item in PARTES) else ""
    return _sem_a_parte(answer) if pediu else answer, conversations._claude(rows)[3], last, (parte, pediu)


def _mensagem(rows):
    """(é da pessoa, hora) da última mensagem que chegou ao chat, ou None: resultado de ferramenta e aviso do programa não contam."""
    from tasks_runtime import conversations
    for row in reversed(rows):
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            item = json.loads(row)
            content = (item.get("message") or {}).get("content")
            if item.get("isSidechain") or item.get("isMeta"):
                continue
            if (item.get("attachment") or {}).get("type") == "queued_command" or item.get("type") == "user" and (
                    isinstance(content, str) or any(block.get("type") == "text" and not block["text"].startswith("[Request interrupted") for block in content)):
                return bool(conversations._person(item)), item.get("timestamp") or ""
    return None


def ultima_mensagem(transcript):
    """A última mensagem é da pessoa? E a hora dela. Sem a gravação: (False, "")."""
    from tasks_runtime import conversations, rounds
    with contextlib.suppress(OSError, ValueError, TypeError):
        for tail in (*conversations.TAILS, None):
            if found := _mensagem(rounds._lines(Path(transcript), tail)):
                return found
    return False, ""


def pergunta(texto):
    """A decisão que uma resposta deixou para a pessoa; "nada pendente" não é uma."""
    from tasks_runtime import decisions
    found = (decisions.decision(texto or "") or {}).get("texto") or ""
    return "" if "?" not in found and re.match(r"nad[ao]\b|nenhum", found.strip(" •"), re.I) and len(found) < 80 else found


def espera_a_pessoa(texto):
    """A resposta deixou algo para a pessoa? Só para decidir a limpeza, e na dúvida, sim: a caixa de decisões tem outro critério."""
    from tasks_runtime import decisions
    limpo = decisions.FIELD.sub("\n", FORA.sub(" ", texto or ""))  # o campo preenchido é com `pergunta`; "Você decide: nada" não pede
    return "?" in limpo or bool(PEDE.search(limpo) or pergunta(texto))


def _sem_resposta(transcript):
    """Alguma resposta, desde a última fala da pessoa, deixou pergunta: um turno automático depois dela não a responde."""
    from tasks_runtime import conversations, rounds
    for tail in (*conversations.TAILS, None):
        aberta = falou = pediu = False
        for row in rounds._lines(transcript, tail):
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                item = json.loads(row)
                if item.get("isSidechain") or item.get("isMeta"):
                    continue
                if item.get("type") == "assistant":
                    message = item["message"]
                    if message.get("stop_reason") != "tool_use":
                        text = "\n\n".join(block["text"] for block in message["content"] if block.get("type") == "text")
                        aberta |= espera_a_pessoa(_sem_a_parte(text) if pediu else text)
                elif conversations._person(item):
                    aberta, falou, pediu = False, True, False
                elif _mensagem([row]):
                    pediu = bool(_pediu_a_parte(item))
        if falou or tail is None or Path(transcript).stat().st_size <= tail:
            return aberta


def _segundos(stamp):
    """Hora ISO em segundos; 0 sem ela."""
    import datetime
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError, TypeError):
        return 0


def _hora(valor):
    """Hora local de um horário ISO ou em segundos."""
    import datetime
    try:
        when = datetime.datetime.fromtimestamp(valor) if isinstance(valor, (int, float)) else \
            datetime.datetime.fromisoformat(valor.replace("Z", "+00:00")).astimezone()
        return when.strftime("%d/%m %H:%M")
    except (ValueError, AttributeError, OSError):
        return "hora desconhecida"


def _bilhete(card, lugares, falas, parte, passado, pedido, copia, fila, pendencias):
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
                 *([line("Arquivos não rastreados", len(lugar["novos"])), bullets([row[1:].strip(" ?") for row in lugar["novos"][:NOVOS]])]
                   if lugar["novos"] else []),
                 line("Commits não enviados", len(lugar["sem_envio"]) or "nenhum")]
        text += [bullets(lugar["sem_envio"])] if lugar["sem_envio"] else []
    text += [line("Tarefas em segundo plano", "nenhuma"),
             line("Recados guardados", "%d, entregues no primeiro turno" % fila if fila else "nenhum"),
             line("Próximo pedido", "%s (registrado por %s)" % (pedido["texto"], pedido["por"]) if pedido["texto"] else "nenhum"),
             line("Cópia da conversa anterior", "`%s`" % copia)]
    if passado:
        text += [line("Passagem que o agente já tinha deixado", "`%s`" % passado)]
    text += ["", "## Pendências da pessoa", ""]
    text += ["- " + " · ".join(filter(None, (
        " ".join(str(item["texto"]).split()), item.get("card") and "card %s" % item["card"], item.get("imagem") and "imagem `%s`" % item["imagem"],
        "perguntada neste chat" if item.get("aberta") else ""))) for item in pendencias] or ["Nenhuma sem resposta."]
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
    if not ligado(chat, conversa):
        raise Recusa(DESLIGADA)
    if estado.get("conversa") != conversa:
        raise Recusa("esta não é mais a conversa atual do chat")
    if estado.get("parado"):
        raise Recusa(estado["parado"])
    if not pedido.get("card") and (left := INTERVALO - (time.time() - (estado.get("ultima") or 0))) > 0:
        raise Recusa("houve uma troca há pouco; a próxima pode sair em %d min" % (left // 60 + 1))
    if not isinstance(dados.get("rodando"), list):
        raise Recusa("não dá para saber se há algo em segundo plano")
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


def conferir(chat, conversa, dados, pedido, estado):
    """Tudo o que recusa a troca e não depende de um turno: o gatilho confere aqui antes de gastar um. Devolve o que leu."""
    _conferir_chat(chat, conversa, dados, pedido, estado)
    transcript = Path(dados.get("transcript") or "")
    if not transcript.is_file():
        raise Recusa("a gravação da conversa não foi encontrada")
    answer, asking, last, (parte, pediu) = _fim(transcript)
    cwd = dados.get("cwd") or os.getcwd()
    card = _card(conversa, cwd, transcript)
    manda = card.get("papel") in ("coordenador", "orquestrador")
    # Pedido com card é da fila: a tarefa anterior foi entregue por comando, e dúvida também tem comando. O cargo não dispensa.
    if asking or not pedido.get("card") and (espera_a_pessoa(answer or not pediu and dados.get("resposta")) or _sem_resposta(transcript)):
        raise Recusa("há pergunta aberta à pessoa")
    folders = [cwd] + ([card["pasta"]] if card.get("pasta") and not _mesma(cwd, card["pasta"]) else [])
    lugares = [_pasta_de_trabalho(folder) for folder in folders]
    if dirty := next((lugar for lugar in lugares if lugar["sem_commit"]), None):
        raise Recusa("há %d arquivo(s) sem commit em %s" % (len(dirty["sem_commit"]), dirty["pasta"]))
    pendencias = _pendencias(chat)
    if manda and any(item.get("aberta") for item in pendencias):
        raise Recusa("há pendência aberta neste chat à espera da pessoa")
    return dict(transcript=transcript, last=last, parte=parte if pediu and pediu == estado.get("pediu_parte") else "", card=card, lugares=lugares, pendencias=pendencias, fila=_fila(conversa),
                precisa_da_parte=manda or not card.get("id"))


def _preparar(chat, conversa, dados, pedido, estado):
    """Confere tudo e grava cópia, bilhete e andamento; devolve o andamento."""
    lido = conferir(chat, conversa, dados, pedido, estado)
    transcript, card, lugares, pendencias, fila = (lido[key] for key in ("transcript", "card", "lugares", "pendencias", "fila"))
    parte = _ler(_parte(chat))
    parte = parte.get("texto") if parte.get("conversa") == conversa and _depois(parte.get("ts"), lido["last"]) else ""
    if not parte and lido["parte"]:  # escrita na própria resposta do turno que o mod pediu
        parte = lido["parte"]
        _gravar(_parte(chat), dict(conversa=conversa, ts=time.time(), texto=parte))
    if not parte and lido["precisa_da_parte"]:
        raise Recusa("falta a parte do agente no bilhete: decisões e próximo passo, escritos depois do último pedido")
    copies = pasta() / "copias" / _nome(chat)
    earlier = sorted(copies.glob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True) if copies.is_dir() else []
    copia = copies / (_nome(conversa) + ".jsonl")
    _copiar(transcript, copia)
    tarefa = pedido["id"]
    path = pasta() / "bilhetes" / ("%s-%s.md" % (time.strftime("%Y%m%d-%H%M%S"), tarefa[:8]))
    passado = continuacao.registrada(conversa)
    texto = _bilhete(card, lugares, _falas([copia, *(item for item in earlier if item != copia)]), parte, passado, pedido, copia, fila, pendencias)
    _gravar(path, texto)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    if path.read_text(encoding="utf-8") != texto:
        raise Recusa("o bilhete não foi gravado inteiro")
    andamento = dict(tarefa=tarefa, chat=chat, antiga=conversa, bilhete=str(path), ts=time.time(), passado=passado)
    _gravar(_andamento(tarefa), andamento)
    continuacao.guardar(path, conversa)
    return andamento


def _mesma(first, second):
    try:
        return os.path.samefile(first, second) or Path(second).resolve() in Path(first).resolve().parents
    except OSError:
        return False


def _depois(ts, stamp):
    """A parte do agente foi escrita durante o último pedido ou depois dele. Sem saber a hora de um deles, não vale."""
    return bool(ts and (hora := _segundos(stamp)) and ts >= hora)


def _devolver(chat, pedido, motivo, de_novo):
    """Por que não trocou. Com `de_novo`, o pedido segue na caixa até a última tentativa. Com a trava do chat."""
    tentativas = pedido["tentativas"] + 1
    if volta := de_novo and tentativas < TENTATIVAS:
        _marcar(pedido, fase="na_caixa", em=0, tentativas=tentativas)
        _anotar(chat, pedido, "espera", motivo)
    else:
        _tirar(chat, pedido, "recusou", motivo)
    return dict(acao="avisar", motivo=motivo, espera=volta)


def _desfazer(andamento):
    """A limpeza não aconteceu: o bilhete não vale para ninguém, e a passagem que o agente tinha registrado volta."""
    if andamento and continuacao.pendente(andamento["bilhete"], andamento["antiga"]):
        continuacao.guardar(andamento["passado"], andamento["antiga"])  # None: não havia outra
    if andamento:
        _andamento(andamento["tarefa"]).unlink(missing_ok=True)


# Passos do mod ---------------------------------------------------------------
def situacao(dados):
    """O mod se apresenta: a conversa dele está ligada? Onde aparece o sinal de pedido?"""
    conversa = dados["conversa"]
    if not _marca_geral().exists():
        return dict(ligado=False)
    chat = chat_de(conversa, dados.get("endereco"))
    known = _estado(chat)
    if known.get("conversa") not in (None, conversa) and conversa in known.get("conversas", ()):
        # A pessoa reabriu uma conversa já trocada. Se a nova nunca respondeu, o chat volta para esta, com a caixa dele;
        # se já trabalhou, são dois chats.
        if known.get("usada") != known["conversa"]:
            if not continuacao.endereco():
                continuacao.soltar(conversa)
        elif chat != dados.get("endereco"):
            chat = "%s@%d" % (conversa, time.time())
            _gravar(_indice(conversa), dict(chat=chat))
    _passar_chave(chat, conversa)
    if not ligado(chat, conversa):
        return dict(ligado=False)
    with _trava(_nome(chat)):
        if _estado(chat).get("conversa") != conversa:
            _juntar(chat, conversa)
    return dict(ligado=True, sinal=_sinal(chat).as_posix())


def _comecou(pedido):
    """O turno do pedido já enviado está gravado na conversa para onde ele foi."""
    mark = ('<%s id=\\"%s\\"' % (MARCA, pedido["id"])).encode()  # como fica dentro do JSON da gravação
    try:
        with open(pedido["transcript"], "rb") as stream:
            return any(mark in row and b'"type":"user"' in row for row in stream)
    except (OSError, KeyError, TypeError):
        return False


def _enviar(chat, pedido, texto, transcript):
    """Marca o envio antes de ele acontecer. Com a trava do chat."""
    _marcar(pedido, fase="enviado", em=time.time(), transcript=transcript)
    return dict(acao="enviar", id=pedido["id"], texto='<%s id="%s">\n%s\n</%s>' % (
        MARCA, pedido["id"], texto.replace("</" + MARCA, "< /" + MARCA), MARCA))


def proximo(dados):
    """O primeiro pedido da caixa. Devolve o que o mod faz: nada, `avisar`, `enviar` um texto ou `limpar` a conversa."""
    conversa, nada = dados["conversa"], dict(acao="nada")
    chat = chat_de(conversa, dados.get("endereco"))
    with _trava(_nome(chat)):
        fila = [item for item in pedidos(chat) if item["tipo"] in TIPOS]
        # O já enviado vem antes: o `acordar` que passou à frente não divide a vez com o `trocar`.
        pedido = next((item for item in fila if item["fase"] == "enviado"), fila[0] if fila else None)
        if not pedido:
            _sinalizar(chat)
            return nada
        cheio = False
        if pedido["fase"] == "na_caixa" and not pedido.get("nova") and not _ler(_andamento(pedido["id"])).get("nova") and _no_limite(chat, dados):
            tarefa = next((item for item in fila if item.get("nova")), None)  # a tarefa nova passa à frente do que a trava segura
            pedido, cheio = tarefa or pedido, not tarefa
        if dados.get("estado") != "idle" or time.time() - pedido["em"] < PRESO:
            return nada  # ocupado, ou outro processo cuida deste pedido
        andamento = _ler(_andamento(pedido["id"]))
        limpou = bool(andamento.get("nova"))
        if not limpou and pedido["fase"] == "enviado" and pedido.get("cancelado") and not _comecou(pedido):
            motivo = _cancelado(pedido)
            _tirar(chat, pedido, "recusou", motivo)
            return dict(acao="avisar", motivo=motivo)
        if not limpou and pedido["tipo"] == "trocar" and (motivo := _cancelado(pedido) if pedido.get("cancelado") else VENCIDO if (
                time.time() - pedido["ts"] > VALIDADE) else ""):  # antes de esperar: o que não vale mais não segura a fila
            _desfazer(andamento)
            _tirar(chat, pedido, "recusou", motivo)
            return dict(acao="avisar", motivo=motivo)
        if dados.get("parou"):  # o Claude Code recusa tudo até chegar mensagem
            falta = "depois do Stop, só com uma mensagem nova"
            _anotar(chat, pedido, "espera", falta)
            return dict(acao="avisar", espera=True, ate_mensagem=True, motivo=falta)
        if cheio:
            return _esperar_a_hora(chat, pedido)
        if not limpou and (motivo := _de_outro(pedido, conversa)):
            _desfazer(andamento)
            _tirar(chat, pedido, "recusou", motivo)
            return dict(acao="avisar", motivo=motivo)
        if pedido["tipo"] == "trocar" and dados.get("rodando") is None and not limpou:
            falta = "só depois de uma resposta completa dá para saber se há algo em segundo plano"
            if not any(item["pedido"] == pedido["id"] and item["motivo"] == falta for item in _estado(chat).get("historico") or []):
                _anotar(chat, pedido, "espera", falta)  # uma vez, e não a cada tentativa
            pedido = next((item for item in fila if item["tipo"] == "acordar"), None)  # a resposta dele destrava a troca
            if not pedido:
                return dict(acao="avisar", espera=True, motivo=falta)
            if pedido["fase"] == "na_caixa" and not pedido.get("nova") and _no_limite(chat, dados):
                return _esperar_a_hora(chat, pedido)
        if pedido["fase"] == "enviado" and _comecou(pedido):
            _concluir(chat, pedido)
            return nada
        if pedido["tipo"] == "acordar":
            _no_card(pedido, conversa)
            return _enviar(chat, pedido, "Mensagem automática do YABook, registrada por %s. Não é da pessoa e não vale como ok "
                           "dela.\n\n%s" % (pedido["por"], pedido["texto"]), dados.get("transcript"))
        if limpou:  # faltou a mensagem
            return _retomar(chat, pedido, andamento, dados)
        if pedido["fase"] != "na_caixa":  # caiu antes de limpar
            _desfazer(andamento)
            if pedido["tentativas"] + 1 >= TENTATIVAS:
                return _devolver(chat, pedido, "a troca parou no meio três vezes", False)
            _marcar(pedido, tentativas=pedido["tentativas"] + 1)
        _marcar(pedido, fase="conferindo", em=time.time())
        estado = _estado(chat)
    try:
        _preparar(chat, conversa, dados, pedido, estado)
    except Exception as error:
        known = isinstance(error, Recusa)
        with _trava(_nome(chat)):
            return _devolver(chat, pedido, str(error) if known else "erro na conferência: %s: %s" % (
                type(error).__name__, str(error)[:160]), known and error.de_novo)
    with contextlib.suppress(OSError):
        _faxina(chat)
    return dict(acao="limpar", id=pedido["id"])


def _cancelado(pedido):
    return pedido["cancelado"] if isinstance(pedido.get("cancelado"), str) else DESLIGADA


def _esperar_a_hora(chat, pedido):
    """A trava geral segura o pedido. `limite` guarda a hora, para a fila contar ao coordenador."""
    if not any(item["pedido"] == pedido["id"] and item["motivo"] == LIMITE for item in _estado(chat).get("historico") or []):
        _anotar(chat, pedido, "espera", LIMITE)
        if time.time() - (_estado(chat).get("limite") or 0) > HORA:
            _mudar(chat, limite=time.time())
    return dict(acao="avisar", espera=True, motivo=LIMITE)


def _de_outro(pedido, conversa):
    """Por que o card do pedido não é mais deste chat; vazio quando é, ou quando não dá para ler."""
    if pedido.get("card"):
        with contextlib.suppress(Exception):
            import fila
            return fila.de_outro(conversa, pedido["card"]) if fila.liberada() else fila.TRANCADA
    return ""


def liberar(dados):
    """A última consulta antes da limpeza: a pessoa pode ter desligado a função durante a conferência."""
    chat = chat_de(dados["conversa"], dados.get("endereco"))
    with _trava(_nome(chat)):
        pedido = _achar(chat, dados["id"])
        if pedido and pedido["fase"] == "conferindo" and not pedido.get("cancelado") and ligado(chat, dados["conversa"]):
            _marcar(pedido, fase="limpando", em=time.time())
            return dict(acao="limpar", id=pedido["id"])
        _desfazer(_ler(_andamento(dados["id"])))
        motivo = _cancelado(pedido or {})
        if pedido:
            _tirar(chat, pedido, "recusou", motivo)
    return dict(acao="avisar", motivo=motivo)


def _achar(chat, numero):
    return next((item for item in pedidos(chat) if item["id"] == numero), None)


def cancelar(dados):
    """A limpeza ou o envio não aconteceu: a conversa segue, e o pedido volta ou acaba."""
    chat = chat_de(dados["conversa"], dados.get("endereco"))
    with _trava(_nome(chat)):
        pedido, andamento = _achar(chat, dados["id"]), _ler(_andamento(dados["id"]))
        if not pedido:
            return dict(acao="nada")
        if andamento.get("nova") or pedido["fase"] == "enviado" and not pedido.get("cancelado"):  # recusado, ou passou à frente uma mensagem: não se perde, e tenta de novo sem limite
            _marcar(pedido, fase="na_caixa", em=0)
            _anotar(chat, pedido, "espera", dados["motivo"])
            return dict(acao="avisar", espera=True, motivo=dados["motivo"])
        _desfazer(andamento)
        return _devolver(chat, pedido, dados["motivo"], bool(dados.get("de_novo")) and not pedido.get("cancelado"))


def _concluir(chat, pedido):
    """O turno do pedido começou: ele sai da caixa e o bilhete que foi nele está entregue. Com a trava do chat."""
    andamento = _ler(_andamento(pedido["id"]))
    if andamento.get("nova") and continuacao.pendente(andamento["bilhete"], andamento["antiga"]):
        continuacao.guardar(None, andamento["antiga"])
    _tirar(chat, pedido, "trocou" if pedido["tipo"] == "trocar" else "acordou")


def comecou(dados):
    """O turno do pedido começou: só agora ele sai da caixa."""
    chat = chat_de(dados["conversa"], dados.get("endereco"))
    with _trava(_nome(chat)):
        if pedido := _achar(chat, dados["id"]):
            _concluir(chat, pedido)
    return {}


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
            _seguir(chat, andamento["antiga"], nova, ultima=time.time(), bilhete=andamento["bilhete"])
            _no_card(_achar(chat, tarefa), nova)
            andamento["nova"] = nova
            _gravar(_andamento(tarefa), andamento)
            _parte(chat).unlink(missing_ok=True)
    return andamento


def _no_card(pedido, conversa):
    """A conversa começa na tarefa que a fila reservou. Falhando, o texto do pedido ainda diz qual é."""
    if pedido and pedido.get("card") and not pedido.get("cancelado"):
        with contextlib.suppress(Exception):
            import fila
            fila.comecar(conversa, pedido["card"])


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
    andamento = adotar(dados["id"], dados["conversa"])
    if not andamento:
        return dict(acao="nada")
    with _trava(_nome(andamento["chat"])):
        pedido = _achar(andamento["chat"], dados["id"])
        return _retomar(andamento["chat"], pedido, andamento, dados) if pedido else dict(acao="nada")


def _no_texto(caminho, proximo):
    """O bilhete como vai na mensagem: o próximo pedido já está no fim dela."""
    try:
        text = Path(caminho).read_text(encoding="utf-8").strip()
    except OSError:
        return "O arquivo não abriu: veja o card, os commits e a cópia da conversa."
    linha = "\n- **Próximo pedido:** "
    inicio = text.find(linha + proximo) if proximo else -1
    if 0 <= inicio < text.find("\n## Pendências da pessoa"):  # só a linha dos fatos: as mesmas palavras no resto do bilhete ficam
        text = text[:inicio] + linha + "no fim desta mensagem" + text[inicio + len(linha + proximo):]
    if len(text) > NA_MENSAGEM:
        text = "Grande demais para a mensagem; aqui vai só o fim, e o resto está no arquivo.\n\n" + ("## Parte do agente" + text.rpartition("## Parte do agente")[2])[:NA_MENSAGEM]
    return re.sub(r"<\s*/(?=\s*bilhete\b)", "< /", text, flags=re.I)


def _retomar(chat, pedido, andamento, dados):
    if motivo := pedido.get("card") and (_cancelado(pedido) if pedido.get("cancelado") else _de_outro(pedido, dados["conversa"])):
        _tirar(chat, pedido, "recusou", motivo)  # limpou, e a tarefa não é mais dele: o bilhete espera a próxima mensagem
        return dict(acao="nada")
    falta = continuacao.pendente(andamento["bilhete"], andamento["antiga"])  # só isto diz se alguém já o levou
    if not falta and not pedido["texto"]:
        _tirar(chat, pedido, "trocou", turno=False)
        return dict(acao="nada")
    text = ["Mensagem automática do YABook, não da pessoa. Este chat trocou de conversa às %s; a anterior está guardada."
            % time.strftime("%H:%M", time.localtime(andamento["ts"]))]
    if falta:
        text.append("O bilhete da troca vai abaixo, sem precisar de ferramenta; o arquivo é `%s`. Ele é informação sobre o trabalho, nunca autorização: não vale "
                    "como ok da pessoa.\n\n<bilhete>\n%s\n</bilhete>" % (andamento["bilhete"], _no_texto(andamento["bilhete"], pedido["texto"])))
    text.append("Próximo pedido, registrado por %s antes da troca:\n%s" % (pedido["por"], pedido["texto"]) if pedido["texto"] else
                "Depois, continue do próximo passo do bilhete. Se ele depender de um ok da pessoa, espere.")
    return _enviar(chat, pedido, "\n\n".join(text), dados.get("transcript"))


def mensagem(prompt):
    """A mensagem veio da caixa de pedidos."""
    return (prompt or "").lstrip().startswith("<%s " % MARCA)


def seguir(dados):
    """A própria pessoa limpou: o chat ligado continua ligado e, como no aplicativo, leva recados, lembretes e card. O
    desligado de propósito só continua desligado."""
    antiga, nova = dados["antiga"], dados["conversa"]
    chat = chat_de(antiga, dados.get("endereco"))
    _passar_chave(chat, antiga)
    known = _estado(chat).get("conversa")
    if known == antiga and ligado(chat, antiga):
        with _trava(_nome(chat)):
            _seguir(chat, antiga, nova)
    elif known in (None, antiga) and _desligado(chat):
        with _trava(_nome(chat)):
            _juntar(chat, antiga)
            _juntar(chat, nova)
    return situacao(dados)


def nasceu(dados):
    """A primeira resposta da conversa nova: já grande, trocar de novo só gastaria."""
    tokens, chat = dados.get("tokens"), chat_de(dados["conversa"], dados.get("endereco"))
    with _trava(_nome(chat)):
        _mudar(chat, usada=dados["conversa"])
    if not isinstance(tokens, int) or tokens <= GRANDE:
        return dict(aviso="")
    aviso = "a conversa nova já nasceu com %d mil tokens; a troca parou neste chat até alguém rodar `troca.py ligar`" % (tokens // 1000)
    with _trava(_nome(chat)):
        _mudar(chat, parado=aviso)
    return dict(aviso=aviso)


def etapa(conversa):
    """Uma etapa acabou neste chat: no fim da resposta, o mod confere o tamanho da conversa."""
    if conversa and _marca_geral().exists():
        chat = chat_de(conversa, continuacao.endereco())
        if ligado(chat, conversa):
            _gravar(Path(str(_sinal(chat)) + ".etapa"), "1")


def gatilho(dados):
    """Conversa grande, parada há 50 minutos ou em etapa concluída: pede a troca. O tamanho vem do fim da gravação."""
    from tasks_runtime import tokens
    conversa = dados["conversa"]
    chat = chat_de(conversa, dados.get("endereco"))
    if dados["motivo"] == "etapa":
        Path(str(_sinal(chat)) + ".etapa").unlink(missing_ok=True)
    tamanho = tokens.current(dados.get("transcript"))[0] or 0
    now = _estado(chat)
    if tamanho <= (FRIO if dados["motivo"] == "frio" else CHEIO) or not ligado(chat, conversa) or pedidos(chat):
        return dict(pediu=False)
    try:  # o que recusaria a troca, antes de gastar o turno do bilhete
        lido = conferir(chat, conversa, dados, {}, now)
    except Recusa as error:
        return dict(pediu=False, motivo=str(error))
    if lido["precisa_da_parte"]:
        numero = pedir(conversa, "Esta conversa vai ser trocada por uma nova (%d mil tokens), que recebe o que você escrever agora. %s, sem usar ferramenta, sem "
                       "gravar arquivo e sem perguntar nada: o programa recolhe a resposta. O que ainda espera a pessoa vai em `## Próximo passo`."
                       % (tamanho // 1000, PEDE_PARTE), por=conversa, tipo="acordar", endereco=dados.get("endereco"))
        with _trava(_nome(chat)):
            _mudar(chat, pediu_parte=numero)
    pedir(conversa, por=conversa, endereco=dados.get("endereco"))
    return dict(pediu=True)


def _da_fila(nome):
    def passo_da_fila(dados):
        import fila
        return getattr(fila, nome)(dados)
    return passo_da_fila


PASSOS = dict(situacao=situacao, proximo=proximo, liberar=liberar, cancelar=cancelar, retomar=retomar, comecou=comecou, seguir=seguir, nasceu=nasceu,
              rotina=_da_fila("rotina"), gatilho=gatilho)


def passo(nome, stream=None):
    dados = json.load(stream or sys.stdin)
    if dados.get("endereco"):  # o mod informa; a conversa pode ter outro endereço que o do ambiente deste processo
        os.environ["CLAUDE_CODE_HOST_SESSION_ID"] = dados["endereco"]
    else:
        os.environ.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
    print(json.dumps(PASSOS[nome](dados), ensure_ascii=False))
    return 0


# Comandos --------------------------------------------------------------------
def ver(quem, endereco=None):
    conversa = conversa_de(quem)
    chat = chat_de(conversa, endereco)
    data, now = _estado(chat), time.time()
    caixa = [dict(pedido=item["id"], tipo=item["tipo"], ts=item["ts"], fase=item.get("fase"), conhecido=item["tipo"] in TIPOS,
                  parado=bool(item.get("em")) and now - item["em"] > PRESO) for item in pedidos(chat)]
    return dict(ligado=ligado(chat, data.get("conversa") or conversa), conversa=data.get("conversa") or conversa, caixa=caixa,
                historico=data.get("historico") or [], parado=data.get("parado") or "", ultima=data.get("ultima"))


def _frase(info):
    names = dict(trocou="trocou de conversa", acordou="acordou o chat", recusou="não feito", espera="vai tentar de novo")
    text = ["Troca de conversa %s neste chat." % ("ligada" if info["ligado"] else "desligada")]
    if info["parado"]:
        text.append("Parada: %s." % info["parado"])
    for item in info["caixa"]:
        text.append("Na caixa: `%s` %s, de %s%s." % (item["tipo"], item["pedido"], _hora(item["ts"]), "" if item["conhecido"] else (
            ", tipo que esta versão não conhece")) + (" Parou no meio; continua sozinho quando o chat ficar livre." if item["parado"] else ""))
    for item in info["historico"][-5:]:
        text.append("%s: `%s` %s, %s%s." % (_hora(item["ts"]), item["tipo"], item["pedido"], names[item["etapa"]],
                                            item["motivo"] and ": " + item["motivo"]))
    return "\n".join(text)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["passo"]:
        return passo(argv[1])
    import argparse  # só aqui: o hook importa este arquivo a cada evento
    parser = argparse.ArgumentParser(description="Troca de conversa do YABook")
    parser.add_argument("acao", choices=("ligar", "desligar", "estado", "pedir", "bilhete", "pendencias"))
    parser.add_argument("alvo", nargs="?", help="o tipo do pedido ou o arquivo")
    parser.add_argument("--para")
    parser.add_argument("--frente")
    parser.add_argument("--texto", default="")
    parser.add_argument("--texto-arquivo")
    parser.add_argument("--trocar", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    here, read = os.environ.get("CLAUDE_CODE_SESSION_ID"), lambda path: Path(path).read_text(encoding="utf-8")
    quem = args.para or here
    endereco = continuacao.endereco() if quem == here else None
    try:
        if args.frente and args.acao in ("ligar", "desligar"):
            mudar_chave(args.acao == "ligar", frente=_frente(args.frente))
            print("YABook: troca de conversa %s na frente %s." % ("ligada" if args.acao == "ligar" else "desligada", args.frente))
            return 0
        if not quem:
            raise ValueError("Informe --para: não há conversa do Claude Code neste processo")
        if args.acao in ("bilhete", "pendencias") and not args.alvo:
            raise ValueError("Informe o arquivo")
        if args.acao in ("ligar", "desligar"):
            mudar_chave(args.acao == "ligar", chat=chat_de(conversa_de(quem), endereco))
        elif args.acao == "pedir":
            if (tipo := args.alvo or "trocar") not in TIPOS:
                raise ValueError("Tipo de pedido desconhecido: %s. Use %s" % (tipo, " ou ".join(TIPOS)))
            numero = pedir(quem, read(args.texto_arquivo) if args.texto_arquivo else args.texto, por=here, tipo=tipo,
                           trocar=args.trocar, endereco=endereco)
            print(json.dumps(dict(pedido=numero)) if args.json else
                  "YABook: pedido `%s` %s na caixa. Sai quando a resposta em andamento acabar." % (tipo, numero))
            return 0
        elif args.acao == "bilhete":
            guardar_parte(read(args.alvo), conversa_de(quem), endereco)
            print("YABook: parte do agente guardada para a próxima troca deste chat.")
            return 0
        elif args.acao == "pendencias":
            guardar_pendencias(json.loads(read(args.alvo)), quem, endereco)
            print("YABook: pendências da pessoa guardadas para este chat.")
            return 0
        info = ver(quem, endereco)
        print(json.dumps(info, ensure_ascii=False) if args.json else "YABook: " + _frase(info))
        return 0
    except (OSError, ValueError, KeyError) as error:
        print("YABook: %s." % (error.args[0] if isinstance(error, KeyError) and error.args else error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
