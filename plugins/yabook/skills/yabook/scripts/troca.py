"""Troca de conversa (#1327): guarda um bilhete, limpa o chat parado e retoma na conversa nova, sem ninguém digitar.

Quem limpa é o mod `hooks/troca.ts`, no processo do Claude Code: ele só decide a hora. Toda regra fica aqui, e ele chama
os passos internos com um JSON na entrada e outro na saída. Nada aqui usa modelo, rede ou permissão.

Vem desligado. Desligada em todos os chats, a pasta não tem `ligado.json`: o mod só confere se ele existe.

    python troca.py ligar | desligar | estado [--para <chat>] [--frente <nome>] [--json]
    python troca.py pedir [trocar | acordar] [--para <chat>] [--texto <texto> | --texto-arquivo <arquivo>] [--trocar]
    python troca.py bilhete <arquivo.md>          a parte do agente, com `## Decisões`, `## Próximo passo` e `Espera a pessoa: não`
    python troca.py limpar %n [--espera 60] [--ver]          só o coordenador: a limpeza do chat de um desenvolvedor da frente dele
    python troca.py motivos [--json]              quantas vezes a conferência segurou, por motivo
    python troca.py pendencias <arquivo.json> [--para <chat>]     o que espera resposta da pessoa

`<chat>` é o número (`%96`, `$12`) ou qualquer conversa que o chat já teve: quem pede não precisa saber a de hoje.

CAIXA DE PEDIDOS, para outro programa. `pedir()` devolve um identificador único e grava o pedido em
`<config>/troca/pedidos/<chat>/`. O mod do chat parado confere a cada 3 segundos se há sinal, sem modelo e sem abrir
turno; chat ocupado espera a resposta acabar. Só aceita chat com a função ligada que já se apresentou. Dois tipos:
- `trocar`: confere, limpa e abre a conversa nova com o bilhete e, se houver, `texto`. Vale uma hora; um por chat.
- `acordar`: só abre um turno com `texto`. Não vence.
Tipo que este programa não conhece fica na caixa, sem travar os outros, e aparece em `estado`.

Os pedidos saem um por vez, em ordem; só o `trocar` que espera uma resposta completa (conversa reaberta, turno cortado)
deixa passar à frente o `acordar`, cuja resposta o destrava. Trava geral: `TURNOS` turnos automáticos por hora em cada chat sem
mensagem da pessoa; daí em diante o pedido espera na caixa. Cada um só sai dela depois de o turno dele começar. O texto vai
marcado como do YABook, nunca como da pessoa, com o identificador: se tudo cair depois do envio, é a gravação da conversa que
diz se o turno começou, e só o que não começou sai de novo.

SOZINHA, a troca ligada num chat se pede (`gatilho`): parado há 50 minutos com mais de 125 mil tokens, ou com mais de 250 mil
ao concluir uma etapa, que é commit ou PR (`etapa`, chamada pelo hook). Ela abre um turno que pede o bilhete, recolhe a
resposta da gravação e troca. Um turno desses por mensagem da pessoa: se não terminou em troca, seja qual for a causa, só
outra mensagem dela o repete. Na conversa nova a conta recomeça, respeitado o intervalo entre trocas. A conferência roda de
novo na hora de enviá-lo.

O COORDENADOR pede com `limpar` a troca do chat de um desenvolvedor da frente dele, com a tarefa entregue. Cargo, frente e card são
lidos no pedido e de novo na conferência, que é a mesma da limpeza sozinha: o pedido nunca vale como ok da pessoa, e cai se ela
escrever no chat depois dele. Falta o bilhete: abre o mesmo turno, com o mesmo limite, e o que ele recolhe só serve a pedido do
mesmo coordenador. Só esse turno pode
nascer sem a linha de situação, e só no chat a que ela ainda não foi pedida. Também só ele nasce no chat reaberto, em que não se
sabe o que ficou rodando, se a gravação não mostra tarefa em segundo plano sem fim; no fim dele já se sabe. O mod renova `<sinal>.vivo` a cada minuto: sem isso, o
chat está fechado ou sem o programa, e o comando recusa.

O QUE PERMITE LIMPAR é dado gravado, nunca o sentido do texto:
- A última linha da última resposta inteira é uma das `SITUACOES`, igual. Só `Etapa concluída` permite. O hook pede a linha uma
  vez por conversa, e de novo depois de compactar, só com a troca ligada (`pede_linha`).
- O bilhete traz ainda a linha exata `Espera a pessoa: não`, uma vez só e fora de código e citação.
- A origem de cada mensagem é o `origin.kind` da gravação. Só a da pessoa fecha pergunta a ela; sem origem, não fecha.
- `estado` do chat: um de `ESTADOS`, com motivo e hora. `esperando pessoa` só sai com mensagem da pessoa depois dele.
O texto que parece pergunta (`espera_a_pessoa`) também segura, por último: `so_texto` conta as vezes em que só ele segurou.
Cada vez que a conferência segura fica em `motivos.jsonl`, sem texto da conversa.

`estado --json` traz `caixa` (o que falta) e `historico` (os últimos, por `pedido`), com a etapa:
- `espera`: chegou mensagem, há texto na caixa de texto ou a pessoa apertou Stop. Continua na caixa; `trocar` desiste na
  terceira tentativa.
- `trocou` e `acordou`: o turno começou. `recusou`: a conferência reprovou, com `motivo`; a conversa ficou como estava e
  o pedido, com o texto dele, acabou.

Pendências: lista de `{"texto", "card", "imagem", "aberta", "respondida"}`, só `texto` obrigatório, trocada inteira a cada
gravação. As sem resposta vão no bilhete. `aberta`: a pergunta foi feita neste chat; sem resposta, segura a limpeza.

Bilhete: fatos preenchidos por programa e a parte do agente. Vai no texto da mensagem da conversa nova: nada depende de
ferramenta, que pararia à espera de permissão. É informação, nunca autorização. Fica, com a cópia da
conversa, ao lado do config do YABook: fora do repositório e da sincronização.

Queda entre limpar e retomar: antes de limpar, o mod põe o número do andamento em `YABOOK_TROCA`, no próprio processo. O
hook da próxima mensagem o herda, reconhece a conversa nova e entrega o bilhete (`adotar_do_ambiente`).

O rascunho segura a limpeza onde o host informa o texto da caixa. Medido na janela real: a extensão do VS Code 2.1.358 informa
(`ui_prompt_read`). Em versões antigas e em outros hosts ele pode vir vazio, e ali só a mensagem já enviada segura.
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
from notices import SITUACOES, sem_situacao  # noqa: E402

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
TURNOS = 6  # automáticos por hora num chat; mais que isso sem ninguém ler é repetição
LIMITE = "este chat já abriu %d turnos automáticos na última hora sem mensagem da pessoa; escreva nele para continuar já" % TURNOS
# O início do chat reaberto manda confirmar a tarefa com a pessoa; medido: o bilhete dizia `sim` só por isso.
TAREFA_CONFERIDA = ("Confirmar com a pessoa qual é a tarefa ativa, como o aviso do início pede, não conta como espera: o programa já a conferiu no Tasks. "
                    "Qualquer outra dúvida, inclusive qual tarefa fazer agora, é `sim`. ")
NAO_SABE = "não dá para saber se há algo em segundo plano"
VIVO = 150  # segundos sem sinal do mod até dar o chat por fechado
SEGUROU = 500  # linhas guardadas em motivos.jsonl
TAREFA = re.compile(r"[0-9a-f]{16}")
DESLIGADA = "a troca foi desligada neste chat"
MARCA = "yabook-pedido"
PARTES = ("Decisões", "Próximo passo")
ESPERA = "Espera a pessoa: "
PEDE_PARTE = "Responda só com duas seções curtas, `## Decisões` e `## Próximo passo`"
NA_MENSAGEM = 16_000  # caracteres do bilhete na retomada; maior que isto, saem mensagens antigas da pessoa, e mais nada
FALAS = "## Últimas mensagens da pessoa, inteiras"
# Medido: a conversa nova executou de novo pedidos da lista, e só o aviso no começo dela não bastou: cada mensagem leva a marca, e
# a retomada termina no próximo passo. O aviso vai no arquivo, porque o hook entrega só o caminho dele.
CONFIRA = "Se algum parecer não ter sido feito, confira nos commits, no card e na cópia da conversa antes de refazer."
VALEM = " Regras e limites que a pessoa pôs nelas continuam valendo."  # a marca é do pedido: ordem permanente não se atende uma vez só
ATENDIDAS = ("Só contexto: estes pedidos já foram atendidos na conversa anterior, e o que ela deixou por fazer está no próximo passo escrito na parte do "
             "agente. Não execute nenhum de novo: o trabalho segue apenas desse próximo passo ou do próximo pedido. " + CONFIRA + VALEM)
SEM_CERTEZA = "Só contexto: não há registro de que todos estes pedidos foram atendidos, e refazer um já feito repetiria a ação. " + CONFIRA + VALEM
ESTADOS = PESSOA, AGENTE, ETAPA, TRABALHANDO = ("esperando pessoa", "esperando agente", "etapa concluida", "trabalhando")
CONCLUIDA = SITUACOES[ESTADOS.index(ETAPA)]  # a ordem é a mesma
NA_LINHA = ("linha_pessoa", "linha_agente", "", "linha_trabalhando")  # o motivo de cada uma das `SITUACOES`; só uma permite
LINHAS = ("YABook: termine toda resposta final com uma destas linhas, sozinha no fim, sem ponto nem formatação: `Esperando você` (há qualquer "
          "pergunta ou ok pendente da pessoa), `Esperando agente` (falta algo de outro chat ou ajudante), `Trabalhando` (ainda não acabou) ou "
          "`Etapa concluída` (acabou, sem nada pendente).")
NA_PESSOA = ("pergunta", "linha_pessoa", "bilhete_sim", "pendencia", "so_texto")  # motivos que deixam o chat esperando a pessoa
OCUPADO = ("segundo_plano", "ajudante", "sem_resposta_completa", "arquivos", "linha_trabalhando")  # os que o deixam trabalhando
# Código, com ou sem fim, e citação até o fim do parágrafo.
CITADO = r"^[ \t]*(?:[-*+]|\d+[.)])?[ \t]*(?:(```+|~~~+).*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)|>[^\n]*(?:\n(?![ \t]*$)[^\n]*)*)"
LINHA = re.compile(CITADO + r"|<!--.*?(?:-->|\Z)", re.M | re.S)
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
    """A troca não acontece agora. `codigo`: o motivo curto e fixo, sem dado do chat. `de_novo`: o pedido tenta outra vez."""

    def __init__(self, codigo, motivo, de_novo=False):
        super().__init__(motivo)
        self.codigo, self.de_novo = codigo, de_novo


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


def _marca_fora():
    return pasta() / "desligado.json"


def _chaves():
    """(chats ligados ou desligados de propósito, frentes ligadas). O desligado fica à parte: `ligado.json` só existe com algo ligado."""
    data = _ler(_marca_geral())
    return dict(data.get("chats") or {}, **_ler(_marca_fora())), dict(data.get("frentes") or {})


def _gravar_chaves(chats, frentes):
    """Com a trava geral."""
    ligados = {chat: True for chat, valor in chats.items() if valor}
    fora = {chat: False for chat, valor in chats.items() if not valor}
    for path, data, fica in ((_marca_fora(), fora, fora), (_marca_geral(), dict(chats=ligados, frentes=frentes), ligados or frentes)):
        if fica:
            _gravar(path, data)
        else:
            path.unlink(missing_ok=True)


def _caixa(chat):
    return pasta() / "pedidos" / _nome(chat)


def _sinal(chat):
    """O arquivo que o mod confere: existe quando há pedido que este programa sabe atender."""
    return pasta() / "pedidos" / (_nome(chat) + ".sinal")


def _vivo(chat):
    """O mod deste chat, com a função ligada, deu sinal há pouco."""
    try:
        return time.time() - Path(str(_sinal(chat)) + ".vivo").stat().st_mtime < VIVO
    except OSError:
        return False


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


def _segurar(codigo, dados, gatilho):
    """A conferência segurou: hora, motivo, tamanho e gatilho, e nada da conversa. Falhar aqui não muda a conferência."""
    from tasks_runtime import tokens
    with contextlib.suppress(Exception):
        row = dict(ts=int(time.time()), motivo=codigo, mil=(tokens.current(dados.get("transcript"))[0] or 0) // 1000, gatilho=gatilho)
        with _trava("motivos"):
            _gravar(pasta() / "motivos.jsonl", "".join(json.dumps(item) + "\n" for item in [*_motivos(), row][-SEGUROU:]))


def _motivos():
    try:
        return [json.loads(row) for row in (pasta() / "motivos.jsonl").read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError):
        return []


def _no_estado(chat, nome, motivo, ts=None):
    """O estado do chat, sempre posto por programa. Com a trava do chat."""
    _mudar(chat, estado=dict(nome=nome, motivo=motivo, ts=ts or time.time()))


def _tirar(chat, pedido, etapa, motivo="", turno=True):
    """O pedido acabou. Anota antes de apagar: caindo no meio, sobra pedido, nunca silêncio. `turno`: abriu um turno, que
    conta para a trava geral."""
    _anotar(chat, pedido, etapa, motivo)
    if turno and etapa in ("trocou", "acordou"):
        _mudar(chat, automaticos=[*(_estado(chat).get("automaticos") or []), time.time()][-TURNOS:])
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
        copias = (pasta() / "copias" / _nome(chat)).glob("*.jsonl")
        fala = max(_conversa(path)["pessoa"] for path in (Path(dados["transcript"]), *copias))
    return sum(ts > fala for ts in feitos) >= TURNOS


def _indice(conversa):
    return pasta() / "conversas" / (_nome(conversa) + ".json")


def _juntar(chat, conversa, **campos):
    """`conversa` passa a ser a atual do chat; quem chama tem a trava dele."""
    known = [item for item in _estado(chat).get("conversas") or [] if item != conversa]
    _gravar(_indice(conversa), dict(chat=chat))
    return _mudar(chat, conversa=conversa, conversas=[*known, conversa], bilhete={}, **campos,
                  estado=dict(nome=TRABALHANDO, motivo="conversa_nova", ts=time.time()))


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
    chats, frentes = _chaves()
    own = chats.get(chat)
    if own is None and not _indice(conversa).exists():  # ligado pela conversa, antes de o chat dizer o endereço
        own = chats.get(conversa)
    if own is not None or not frentes:
        return bool(own)
    try:
        from tasks_runtime import fronts, team
        store, _ = _tasks()
        agent = _agente(store, conversa) if store else None
        return bool(agent) and team.own_front(agent, fronts.listing(store)) in frentes
    except Exception:  # na dúvida, desligado
        return False


def _desligado(chat):
    """Desligado de propósito, e não só por ninguém ter ligado."""
    return _chaves()[0].get(chat) is False


def _passar_chave(chat, conversa):
    """A chave posta pela conversa passa ao endereço do chat, ligada ou desligada: a conversa muda no próximo /clear."""
    if chat == conversa or _indice(conversa).exists():
        return
    if conversa in _chaves()[0]:
        with _trava("geral"):
            chats, frentes = _chaves()
            if conversa in chats:
                chats.setdefault(chat, chats.pop(conversa))
                _gravar_chaves(chats, frentes)
    if _desligado(chat):  # para quem o ligar de fora pela conversa achar o endereço
        _gravar(_indice(conversa), dict(chat=chat))


def mudar_chave(valor, chat=None, frente=None):
    """Liga ou desliga um chat ou uma frente. O chat desligado de propósito vence a frente ligada."""
    with _trava("geral"):
        chats, frentes = _chaves()
        if frente:
            frentes.pop(frente, None)
            if valor:
                frentes[frente] = time.time()
        else:
            chats[chat] = valor
        _gravar_chaves(chats, frentes)
    if chat:
        with _trava(_nome(chat)):
            if valor:
                _mudar(chat, parado="")
            else:
                _esvaziar(chat)


def _esvaziar(chat):
    """Desligado, nada fica para depois. Com a trava do chat."""
    for pedido in pedidos(chat):  # tipo desconhecido inclusive
        if pedido.get("fase") in (None, "na_caixa") and not _ler(_andamento(pedido["id"])).get("nova"):
            _tirar(chat, pedido, "recusou", DESLIGADA)
        elif not pedido.get("cancelado"):  # no meio: `liberar` para antes da limpeza; se já limpou, a retomada termina
            _marcar(pedido, cancelado=True)


# Pedido ----------------------------------------------------------------------
def pedir(quem, texto="", por=None, tipo="trocar", trocar=False, endereco=None, gatilho="pedido", **campos):
    """Põe um pedido na caixa do chat de `quem` (número ou conversa); devolve o identificador. `por`: a conversa que
    pediu. `trocar`: no lugar do pedido de troca que ainda esperava. `endereco`: o do aplicativo, só para o próprio chat.
    `gatilho`: o que fez pedir, para `motivos`. `campos`: o que mais fica gravado no pedido."""
    conversa, texto = conversa_de(quem), texto.strip()
    if tipo == "acordar" and not texto:
        raise ValueError("Acordar um chat precisa de um texto")
    chat = chat_de(conversa, endereco)
    if por != conversa and not _estado(chat).get("conversa"):
        raise ValueError("O chat ainda não se apresentou: ele aparece no fim da próxima resposta dele ou em até um minuto")
    with _trava(_nome(chat)):
        if not ligado(chat, _estado(chat).get("conversa") or conversa):
            raise ValueError("A troca de conversa está desligada neste chat. Ligue com `troca.py ligar`")
        for antigo in pedidos(chat) if tipo == "trocar" else ():
            if antigo["tipo"] != "trocar" or time.time() - antigo["ts"] > VALIDADE:
                continue
            if not trocar or antigo["fase"] != "na_caixa":
                raise ValueError("Já há um pedido de troca neste chat. Para pôr este no lugar, repita com --trocar")
            _tirar(chat, antigo, "recusou", "outro pedido entrou no lugar")
        pedido = dict(id=uuid.uuid4().hex[:16], tipo=tipo, texto=texto, gatilho=gatilho, ts=time.time(), fase="na_caixa", em=0, tentativas=0,
                      por="este chat" if chat_de(por or "", endereco if por == conversa else None) == chat else "outro chat")
        pedido.update(campos)
        _gravar(_caixa(chat) / ("%020d-%s.json" % (time.time_ns(), pedido["id"])), pedido)
        _sinalizar(chat)
    return pedido["id"]


def _card_do_pedido(store, session, agente):
    """O card que vale no pedido do coordenador: o escolhido nesta conversa ou, sem escolha, o último em que o agente trabalhou.
    Épico não se entrega: só na falta de outro."""
    from tasks_runtime import capture
    ultimo = None if capture._read(capture._session_file(store, session), {}).get("sem_tarefa") else (agente.get("tarefas") or [agente.get("frente")])[-1]
    return next((item for item in (capture.chosen(store, session), ultimo, capture.chosen(store, session, include_epic=True))
                 if item and store.exists(item)), None)


def _permitido(coordenador, conversa, card=True):
    """Recusa o pedido de quem não coordena o desenvolvedor desta conversa ou, com `card`, o da tarefa ainda não entregue.
    `coordenador`: a referência do agente. Tudo sai do que o Tasks tem agora. Devolve se há card escolhido na conversa e entregue."""
    from tasks_runtime import agents, capture, fronts, team
    import yabook_hook
    store, _ = _tasks()
    dev = _agente(store, conversa) if store else None
    if not dev or not coordenador:
        raise Recusa("coordenador", "os dois chats precisam de número no YABook Tasks deste computador, e só o coordenador da frente pode pedir")
    items, ref = fronts.listing(store), agents.reference(dev)
    frente = next((item for item in items if item["id"] == team.own_front(dev, items)), None)
    if ref == coordenador:
        raise Recusa("coordenador", "este é o próprio chat do coordenador")
    if not frente or frente["agente"] != coordenador:
        raise Recusa("coordenador", "só o coordenador da frente dele pode pedir, pelo cargo gravado no Tasks; %s" % (
            "a dele é a %s" % frente["nome"] if frente else "ele não está em nenhuma"))
    if ref != frente["desenvolvedor"] and (dev.get("equipe") or {}).get("cargo") != "desenvolvedor":
        raise Recusa("coordenador", "ele não é desenvolvedor da %s" % frente["nome"])
    session = yabook_hook.state_path(dict(session_id=conversa)).stem
    if not card or capture._read(capture._session_file(store, session), {}).get("sem_tarefa"):
        return False
    identifier = _card_do_pedido(store, session, dev)
    data = store.get(identifier)["data"] if identifier else dict(nivel="epico")
    coluna = next((item for item in store.columns() if item["id"] == data.get("coluna")), {})
    if data.get("nivel") != "epico" and not data.get("arquivada") and coluna.get("papel") not in ("validacao", "concluido", "arquivado"):
        raise Recusa("card", "a tarefa dele ainda não foi entregue: %s está em %s" % (
            "@%s" % data["numero"] if data.get("numero") else identifier, coluna.get("nome") or data.get("coluna")))
    return bool(identifier) and identifier == capture.chosen(store, session)


def _pendencias(chat):
    """As que ainda esperam resposta da pessoa."""
    found = _ler(pasta() / "pendencias" / (_nome(chat) + ".json")).get("itens") or []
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


def _passo(parte):
    """O próximo passo da parte do agente, sem as linhas de controle; "" com bloco de código, em que um `## ` cortaria o passo ao meio."""
    if "```" in parte or "~~~" in parte:
        return ""
    return "\n".join(row for row in _secoes(parte).get(PARTES[1].casefold(), "").splitlines() if row not in (*SITUACOES, ESPERA + "não")).strip()


def _espera(texto):
    """O que o bilhete diz na linha `Espera a pessoa`: "sim", "não" ou, ausente, repetida, diferente ou citada, ""."""
    todas = re.findall(r"espera\s+a\s+pessoa[^\w\n]*[:=]", texto, re.I)
    linhas = [row for row in LINHA.sub("\n", texto).splitlines() if row in (ESPERA + "sim", ESPERA + "não")]
    return linhas[0][len(ESPERA):] if len(linhas) == len(todas) == 1 else ""


def _situacao(texto):
    """(a última linha da resposta, se é uma das `SITUACOES`, ou "", o código do motivo de ela não permitir limpar)."""
    ultima = lambda text: next((row for row in reversed(text.splitlines()) if row.strip()), "")
    linha = ultima(texto)
    if linha in SITUACOES and ultima(LINHA.sub("\n", texto)) == linha:
        return linha, NA_LINHA[SITUACOES.index(linha)]
    plana = lambda text: re.sub(r"[\W_]", "", text).casefold()
    return "", "linha_diferente" if plana(linha) in map(plana, SITUACOES) else "linha_ausente"


def guardar_parte(texto, conversa, endereco=None):
    """A parte do agente. Vale para esta conversa, até alguém escrever nela de novo."""
    secoes, espera = _secoes(texto), _espera(texto)
    faltam = ["`## %s`" % item for item in PARTES if not secoes.get(item.casefold())] + ([] if espera else [
        "uma linha só `%snão` ou `%ssim`" % (ESPERA, ESPERA)])
    if faltam:
        raise ValueError("Falta no bilhete: " + ", ".join(faltam))
    chat = chat_de(conversa, endereco)
    _gravar(_parte(chat), dict(conversa=conversa, ts=time.time(), texto=texto.strip(), espera=espera))
    if espera == "sim":
        with _trava(_nome(chat)):
            _no_estado(chat, PESSOA, "bilhete_sim")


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
        raise Recusa("sem_git", "não deu para ler o %s em %s" % (kind, cwd))
    for row in status.splitlines():  # arquivo não rastreado continua no lugar depois da limpeza: só é contado no bilhete
        fato["novos" if row.startswith("?") else "sem_commit"].append(row)
    if kind == "git":
        fato["branch"] = _rodar(cwd, "git", "rev-parse", "--abbrev-ref", "HEAD") or ""
        fato["sem_envio"] = (_rodar(cwd, "git", "log", "--oneline", "-n", "30", "HEAD", "--not", "--remotes") or "").splitlines()
    return fato


def _card(conversa, cwd, transcript, do_pedido=False):
    """{id, linha, etapa, pr, pasta, papel} do que o Tasks sabe do chat; vazio sem ele. `do_pedido`: o card que `_permitido` conferiu."""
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
    identifier = _card_do_pedido(store, session, agent) if do_pedido else capture.chosen(store, session, include_epic=True)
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


def _origem(item):
    """De quem é a mensagem desta linha, pelo campo gravado: "pessoa", "agente", "programa" ou, sem ele, "". None: não é mensagem."""
    from tasks_runtime import conversations
    extra = item.get("attachment") or {}
    if item.get("isSidechain") or item.get("isMeta"):
        return None
    if extra.get("type") == "queued_command":  # entrou no meio do turno
        origin = extra.get("origin")
    elif item.get("type") == "user" and _texto(item) is not None:
        origin = item.get("origin")
    else:
        return None
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind == "human":
        return "pessoa" if conversations._person(item) else ""
    return dict(peer="agente", plugin="programa").get(kind, "programa" if kind == "task-notification" else "")


def _texto(item):
    """O texto de uma mensagem ou resposta; None sem nenhum, como no resultado de ferramenta."""
    content = (item.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    texts = [block.get("text") or "" for block in content or [] if block.get("type") == "text"]
    return "\n\n".join(texts) if texts else None


def _conversa(transcript):
    """O que o fim da gravação diz, desde a última mensagem da pessoa: `resposta` ao último pedido; `aberta`, o motivo se há
    pergunta à pessoa; `texto`, se alguma resposta parece pergunta; `linha`, por que a última linha não permite limpar; `ultimo` e `pessoa`, a hora da última
    mensagem de qualquer um e da pessoa (0: não achou); `pediu`, o pedido deste mod que mandou escrever o bilhete no último turno, e `inteira`, se a resposta acabou."""
    from tasks_runtime import conversations, rounds
    for tail in (*conversations.TAILS, None):
        found = _trecho(rounds._lines(transcript, tail))
        if found["pessoa"] or tail is None or Path(transcript).stat().st_size <= tail:
            return found


def _trecho(rows):
    from tasks_runtime import conversations
    found = dict(resposta="", aberta="", texto=False, linha="linha_ausente", ultimo=0, pessoa=0, pediu="", inteira=False)
    telas = set()  # perguntas por ferramenta ainda sem resposta
    for row in rows:
        with contextlib.suppress(ValueError, TypeError, AttributeError, KeyError):
            item = json.loads(row)
            content = (item.get("message") or {}).get("content")
            if item.get("isSidechain") or item.get("isMeta"):
                continue
            if item.get("type") == "assistant":
                text, stop = _texto(item), item["message"].get("stop_reason")
                telas |= {block.get("id") for block in content if block.get("type") == "tool_use" and block.get("name") in conversations.ASKING}
                found.update(resposta=text or found["resposta"], inteira=stop in ("end_turn", "stop_sequence"))
                if not found["inteira"]:  # cortada, ou ainda usa ferramenta depois de já ter respondido
                    found["linha"] = "linha_ausente"
                elif text:
                    found["linha"] = _situacao(text)[1]
                    if found["linha"] == "linha_pessoa" or found["pediu"] and _espera(text) == "sim":
                        found["aberta"] = "linha_pessoa" if found["linha"] == "linha_pessoa" else "bilhete_sim"
                if text and not found["pediu"]:  # no turno do bilhete valem as linhas
                    found["texto"] |= espera_a_pessoa(text, final=stop != "tool_use")
            elif (origem := _origem(item)) is not None:
                hora = _segundos(item.get("timestamp"))
                found.update(ultimo=hora, inteira=False, resposta="", linha="linha_ausente", pediu=_pediu(item) if origem == "programa" else "")
                if origem == "pessoa":
                    found.update(pessoa=hora, aberta="", texto=False)
                    telas.clear()
            elif isinstance(content, list) and _respondida(item.get("toolUseResult")):
                telas -= {block.get("tool_use_id") for block in content if block.get("type") == "tool_result" and not block.get("is_error")}
    return dict(found, aberta="pergunta" if telas else found["aberta"])


def _respondida(result):
    """A pessoa respondeu a todas as perguntas da tela? Recusa, prazo vencido e formato desconhecido: não, e só mensagem dela fecha."""
    if not isinstance(result, dict) or set(result) - {"questions", "answers", "annotations"}:
        return False
    asked, answers = result.get("questions"), result.get("answers")
    return bool(asked) and all(answers[item["question"]].strip() for item in asked)  # outra forma dá erro, que `_trecho` ignora


def _pediu(item):
    """O id do pedido que mandou escrever o bilhete, se é ele que abre este turno; senão, vazio."""
    text = _texto(item) or ""
    found = re.search(r'<%s id="([0-9a-f]{16})">' % MARCA, text)
    return found[1] if found and PEDE_PARTE in text else ""


def espera_a_pessoa(texto, final=True):
    """A resposta deixou algo para a pessoa? Só segura a limpeza, e na dúvida, sim: a caixa de decisões tem outro critério.
    Antes de ferramenta (`final=False`), só o "?" conta: "vou confirmar" e "aguardando o CI" ali são narração."""
    from tasks_runtime import decisions
    limpo = decisions.FIELD.sub("\n", FORA.sub(" ", sem_situacao(texto or "")))  # "Você decide: nada" não pede; o campo preenchido é com `decision`
    if not final:
        return "?" in limpo
    campo = (decisions.decision(texto or "") or {}).get("texto") or ""
    nada = re.match(r"nad[ao]\b|nenhum", campo.strip(" •"), re.I) and len(campo) < 80
    return "?" in limpo or bool(PEDE.search(limpo) or campo and not nada)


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
             line("Próximo pedido", "registrado por %s; chega na mensagem da troca" % pedido["por"] if pedido["texto"] else "nenhum"),
             line("Cópia da conversa anterior", "`%s`" % copia)]
    if passado:
        text += [line("Passagem que o agente já tinha deixado", "`%s`" % passado)]
    text += ["", "## Pendências da pessoa", ""]
    text += ["- " + " · ".join(filter(None, (
        " ".join(str(item["texto"]).split()), item.get("card") and "card %s" % item["card"], item.get("imagem") and "imagem `%s`" % item["imagem"],
        "perguntada neste chat" if item.get("aberta") else ""))) for item in pendencias] or ["Nenhuma sem resposta."]
    text += ["", FALAS, "", *([ATENDIDAS if parte else SEM_CERTEZA, ""] if falas else [])]
    for when, said in falas:
        text += ["**%s · %s**" % (_hora(when), "pedido já atendido, não refazer; regras e limites valem" if parte else "confira antes de refazer"), "", *("> " + row for row in said.splitlines()), ""]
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
                raise Recusa("copia", "a cópia da conversa não ficou igual à original", de_novo=True)
            if not block:
                break
    after = origem.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise Recusa("copia", "a conversa mudou durante a cópia", de_novo=True)


def _faxina(chat):
    for folder in ("bilhetes", "copias/" + _nome(chat), "andamento"):
        paths = sorted((path for path in (pasta() / folder).glob("*") if path.is_file()), key=lambda path: path.stat().st_mtime)
        extra = set(paths[:-COPIAS]) if folder.startswith("copias") else set()
        for path in paths:
            if path in extra or time.time() - path.stat().st_mtime > GUARDA:
                path.unlink(missing_ok=True)


# Conferência -----------------------------------------------------------------
def _sem_fim(transcript):
    """As tarefas em segundo plano que a gravação inteira mostra iniciadas e sem fim: só ela sabe disso no chat reaberto."""
    abertas = set()
    with open(transcript, encoding="utf-8", errors="replace") as stream:
        for row in stream:
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                if not any(mark in row for mark in ("backgroundTaskId", "_launched", "timeoutMs", "task_type", "<task-notification>")):
                    continue
                item = json.loads(row)
                result = item.get("toolUseResult")
                if isinstance(result, dict):
                    if result.get("task_type"):  # TaskStop
                        abertas.discard(result.get("task_id"))
                    elif result.get("backgroundTaskId") or result.get("status") in ("async_launched", "remote_launched") or "timeoutMs" in result and result.get("taskId"):
                        abertas.add(result.get("backgroundTaskId") or result.get("agentId") or result.get("taskId"))
                extra = item.get("attachment") or {}
                text = item.get("content") if item.get("type") == "queue-operation" else extra.get("prompt") or _texto(item)
                if item.get("type") != "assistant" and (item.get("origin") or extra.get("origin") or {}).get("kind") != "human" and text.lstrip().startswith("<task-notification>") and "<status>" in text:
                    abertas -= set(re.findall(r"<task-id>([^<]+)</task-id>", text))
    return abertas


def _conferir_chat(chat, conversa, dados, estado, pedido=None):
    """O que dá para recusar sem ler a conversa nem o Git."""
    if not ligado(chat, conversa):
        raise Recusa("desligada", DESLIGADA)
    if estado.get("conversa") != conversa:
        raise Recusa("outra_conversa", "esta não é mais a conversa atual do chat")
    if estado.get("parado"):
        raise Recusa("nasceu_grande", estado["parado"])
    if (left := INTERVALO - (time.time() - (estado.get("ultima") or 0))) > 0:
        raise Recusa("intervalo", "houve uma troca há pouco; a próxima pode sair em %d min" % (left // 60 + 1))
    if not isinstance(dados.get("rodando"), list) and not (pedido or {}).get("coordenador"):
        raise Recusa("sem_resposta_completa", NAO_SABE)
    if dados.get("rodando"):
        raise Recusa("segundo_plano", "há %d tarefa(s) em segundo plano" % len(dados["rodando"]))
    if dados.get("agendadas"):
        raise Recusa("agendada", "há %d tarefa(s) agendada(s) nesta conversa, e a troca as deixaria para trás" % len(dados["agendadas"]))
    if not isinstance(dados.get("ajudantes"), int) or dados["ajudantes"]:
        raise Recusa("ajudante", "há ajudante trabalhando")
    if (dados.get("caixa") or "").strip():
        raise Recusa("rascunho", "há texto na caixa de mensagem", de_novo=True)
    if continuacao.endereco():  # sem a certeza do aplicativo, recado e lembrete ficariam presos na antiga
        if continuacao.situacao(conversa) != "atual":
            raise Recusa("aplicativo", "o aplicativo não confirma que esta é a conversa atual do chat")
        if continuacao.ramo():
            raise Recusa("aplicativo", "este chat é ramo de outro, e o que está guardado para ele não passaria inteiro")


def _fila(conversa):
    """Quantos recados esperam a próxima conversa; recusa o que não iria junto."""
    with recados.fila(conversa) as path:
        parts = [path, *recados.pasta().glob(path.stem + ".*.reserva")]
        items = [item for part in parts for item in recados._ler(part)]
        if any(time.time() - part.stat().st_mtime <= recados.ORFAO for part in parts[1:]):
            raise Recusa("recado", "um recado está sendo entregue agora", de_novo=True)
    if any(item.get("chat") != continuacao.endereco() for item in items):
        raise Recusa("recado", "há recado guardado que não passaria para a conversa nova")
    return len(items)


def _pode_pedir(fim, estado, pedido):
    """O pedido do coordenador pode abrir o turno do bilhete: a resposta acabou, e nenhum foi aberto desde a última mensagem da pessoa."""
    bilhete = estado.get("bilhete") or {}
    return bool(pedido and pedido.get("coordenador") and fim["inteira"] and fim["resposta"]) and (
        bilhete.get("id") == pedido["id"] or fim["pessoa"] > bilhete.get("ts", -1))


def conferir(chat, conversa, dados, estado, pedido=None):
    """Tudo o que segura a troca antes do bilhete: o gatilho confere aqui antes de gastar um turno. Devolve o que leu e, pelo
    que achou, põe o estado do chat."""
    inicio = time.time()  # antes de ler: a resposta da pessoa que chegar durante a leitura conta
    atual = estado.get("estado") or {}
    try:
        lido = _conferir(chat, conversa, dados, estado, atual, pedido)
    except Recusa as error:
        nome = PESSOA if error.codigo in NA_PESSOA else TRABALHANDO if error.codigo in OCUPADO else AGENTE if error.codigo == "linha_agente" else ""
        if nome == PESSOA or nome and atual.get("nome") != PESSOA:
            with _trava(_nome(chat)):
                _no_estado(chat, nome, error.codigo, inicio)
        raise
    if atual.get("nome") != ETAPA and not lido["fim"]["linha"]:
        with _trava(_nome(chat)):
            _no_estado(chat, ETAPA, "linha", inicio)
    return lido


def _conferir(chat, conversa, dados, estado, atual, pedido):
    _conferir_chat(chat, conversa, dados, estado, pedido)
    if coordenador := (pedido or {}).get("coordenador"):
        _permitido(coordenador, conversa)
    transcript = Path(dados.get("transcript") or "")
    if not transcript.is_file():
        raise Recusa("sem_gravacao", "a gravação da conversa não foi encontrada")
    fim = _conversa(transcript)
    aberta = fim["aberta"]
    if atual.get("nome") == PESSOA and atual["motivo"] not in ("pendencia", "so_texto") and fim["pessoa"] <= atual["ts"]:
        aberta = aberta or atual["motivo"]
    dita = " (ela diz `%s`)" % SITUACOES[NA_LINHA.index(fim["linha"])] if fim["linha"] and fim["linha"] in NA_LINHA else ""
    if aberta:
        raise Recusa(aberta, "há pergunta aberta à pessoa%s" % (dita and " na última resposta" + dita))
    if coordenador and fim["pessoa"] > pedido["ts"]:
        raise Recusa("pessoa_escreveu", "a pessoa escreveu no chat depois do pedido")
    if fim["linha"] and not (fim["linha"] == "linha_ausente" and estado.get("avisada") != conversa and _pode_pedir(fim, estado, pedido)):
        raise Recusa(fim["linha"], "a última resposta não termina com a linha `%s`%s" % (CONCLUIDA, dita))
    # Sem a lista, só o pedido do coordenador chega aqui, e daqui só sai o turno do bilhete.
    if not isinstance(dados.get("rodando"), list) and not _pode_pedir(fim, estado, pedido):
        raise Recusa("sem_resposta_completa", NAO_SABE)
    if coordenador and (abertas := _sem_fim(transcript)):  # a lista do chat reaberto não traz o que rodava antes de ele fechar
        raise Recusa("segundo_plano", "a gravação mostra %d tarefa(s) em segundo plano iniciada(s) e sem fim" % len(abertas))
    pendencias = _pendencias(chat)
    if any(item.get("aberta") for item in pendencias):
        raise Recusa("pendencia", "há pendência aberta neste chat à espera da pessoa")
    cwd = dados.get("cwd") or os.getcwd()
    card = _card(conversa, cwd, transcript, bool(coordenador))
    folders = [cwd] + ([card["pasta"]] if card.get("pasta") and not _mesma(cwd, card["pasta"]) else [])
    lugares = [_pasta_de_trabalho(folder) for folder in folders]
    if dirty := next((lugar for lugar in lugares if lugar["sem_commit"]), None):
        raise Recusa("arquivos", "há %d arquivo(s) sem commit em %s" % (len(dirty["sem_commit"]), dirty["pasta"]))
    fila = _fila(conversa)
    if fim["texto"]:  # por último: o resto todo deixaria limpar
        raise Recusa("so_texto", "há pergunta aberta à pessoa no texto de uma resposta")
    return dict(transcript=transcript, fim=fim, card=card, lugares=lugares, pendencias=pendencias, fila=fila)


def _parte_do_agente(chat, conversa, fim, estado, pedido):
    """De arquivo ou da própria resposta do turno que o mod pediu. Recusa a que falta e a que não diz `não`. A do turno que um
    coordenador pediu só serve a pedido dele."""
    parte, bilhete = _ler(_parte(chat)), estado.get("bilhete") or {}
    serve = lambda item: item.get("coordenador") in (None, pedido.get("coordenador"))
    if not serve(parte) or parte.get("conversa") != conversa or not fim["ultimo"] or parte["ts"] < fim["ultimo"]:  # escrita antes do último pedido
        secoes = _secoes(fim["resposta"]) if fim["inteira"] and fim["pediu"] and fim["pediu"] == bilhete.get("id") and serve(bilhete) else {}
        if not all(secoes.get(item.casefold()) for item in PARTES):
            raise Recusa("sem_bilhete", "falta a parte do agente no bilhete: decisões e próximo passo, escritos depois do último pedido")
        parte = dict(conversa=conversa, ts=time.time(), espera=_espera(fim["resposta"]), coordenador=bilhete.get("coordenador"),
                     texto="\n\n".join("## %s\n%s" % (item, secoes[item.casefold()]) for item in PARTES))
    if parte.get("espera") != "não":
        raise Recusa("sem_linha", "o bilhete não traz, uma vez só, a linha `%snão`" % ESPERA)
    _gravar(_parte(chat), parte)
    return parte["texto"]


def _preparar(chat, conversa, dados, pedido, estado):
    """Confere tudo e grava cópia, bilhete e andamento; devolve o andamento, ou None se antes é preciso pedir o bilhete."""
    lido = conferir(chat, conversa, dados, estado, pedido)
    if lido["fim"]["linha"] or not isinstance(dados.get("rodando"), list):
        return None
    transcript, card, lugares, pendencias, fila = (lido[key] for key in ("transcript", "card", "lugares", "pendencias", "fila"))
    try:
        parte = _parte_do_agente(chat, conversa, lido["fim"], estado, pedido)
    except Recusa as error:
        if error.codigo != "sem_bilhete" or not _pode_pedir(lido["fim"], estado, pedido):
            raise
        return None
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
        raise Recusa("copia", "o bilhete não foi gravado inteiro")
    andamento = dict(tarefa=tarefa, chat=chat, antiga=conversa, bilhete=str(path), ts=time.time(), passado=passado,
                     passo=_passo(parte))
    _gravar(_andamento(tarefa), andamento)
    continuacao.guardar(path, conversa)
    return andamento


def _mesma(first, second):
    try:
        return os.path.samefile(first, second) or Path(second).resolve() in Path(first).resolve().parents
    except OSError:
        return False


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
    _gravar(Path(str(_sinal(chat)) + ".vivo"), "1")
    return dict(ligado=True, sinal=_sinal(chat).as_posix())


def _comecou(pedido):
    """O turno do pedido já enviado está gravado na conversa para onde ele foi."""
    mark = ('<%s id=\\"%s\\"' % (MARCA, pedido["id"])).encode()  # como fica dentro do JSON da gravação
    try:
        with open(pedido["transcript"], "rb") as stream:
            return any(mark in row and b'"type":"user"' in row for row in stream)
    except (OSError, KeyError, TypeError):
        return False


def _sem_fecho(texto, marca):
    """Nada dentro da marca a fecha antes da hora, nem com outra caixa ou com espaços."""
    return re.sub(r"<(?=\s*/\s*%s\b)" % marca, "&lt;", texto, flags=re.I)


def _enviar(chat, pedido, texto, transcript):
    """Marca o envio antes de ele acontecer. Com a trava do chat."""
    _marcar(pedido, fase="enviado", em=time.time(), transcript=transcript)
    return dict(acao="enviar", id=pedido["id"], texto='<%s id="%s">\n%s\n</%s>' % (
        MARCA, pedido["id"], _sem_fecho(texto, MARCA), MARCA))


def _acordar(chat, pedido, dados):
    return _enviar(chat, pedido, "Mensagem automática do YABook, registrada por %s. Não é da pessoa e não vale como ok "
                   "dela.\n\n%s" % (pedido["por"], pedido["texto"]), dados.get("transcript"))


def proximo(dados):
    """O primeiro pedido da caixa. Devolve o que o mod faz: nada, `avisar`, `enviar` um texto ou `limpar` a conversa."""
    conversa, nada = dados["conversa"], dict(acao="nada")
    chat = chat_de(conversa, dados.get("endereco"))
    with _trava(_nome(chat)):
        fila = sorted((item for item in pedidos(chat) if item["tipo"] in TIPOS),  # o turno do bilhete vem antes da troca que o pediu
                      key=lambda item: item["tipo"] != "acordar" or item["gatilho"] == "pedido")
        # O já enviado vem antes: o `acordar` que passou à frente não divide a vez com o `trocar`.
        pedido = next((item for item in fila if item["fase"] == "enviado"), fila[0] if fila else None)
        if not pedido:
            _sinalizar(chat)
            return nada
        if not ligado(chat, conversa):  # desligado por quem não passou pela caixa, como a frente
            _esvaziar(chat)
            if not (pedido := _achar(chat, pedido["id"])):
                return dict(acao="avisar", motivo=DESLIGADA)
        if dados.get("estado") != "idle" or time.time() - pedido["em"] < PRESO:
            return nada  # ocupado, ou outro processo cuida deste pedido
        andamento = _ler(_andamento(pedido["id"]))
        limpou = bool(andamento.get("nova"))
        if not limpou and pedido["fase"] == "enviado" and pedido.get("cancelado") and not _comecou(pedido):
            _tirar(chat, pedido, "recusou", DESLIGADA)
            return dict(acao="avisar", motivo=DESLIGADA)
        do_coordenador = pedido["tipo"] == "acordar" and pedido.get("coordenador") and not _comecou(pedido)
        if not limpou and (pedido["tipo"] == "trocar" or do_coordenador) and (motivo := DESLIGADA if pedido.get("cancelado") else VENCIDO if (
                time.time() - pedido["ts"] > VALIDADE) else ""):  # antes de esperar: o que não vale mais não segura a fila
            _desfazer(andamento)
            _tirar(chat, pedido, "recusou", motivo)
            if do_coordenador:  # nenhum turno foi gasto: a vez volta
                _mudar(chat, bilhete={})
            return dict(acao="avisar", motivo=motivo)
        if dados.get("parou"):  # o Claude Code recusa tudo até chegar mensagem
            falta = "depois do Stop, só com uma mensagem nova"
            _anotar(chat, pedido, "espera", falta)
            return dict(acao="avisar", espera=True, ate_mensagem=True, motivo=falta)
        if pedido["tipo"] == "trocar" and dados.get("rodando") is None and not limpou and not pedido.get("coordenador"):
            falta = "só depois de uma resposta completa dá para saber se há algo em segundo plano"
            if not any(item["pedido"] == pedido["id"] and item["motivo"] == falta for item in _estado(chat).get("historico") or []):
                _anotar(chat, pedido, "espera", falta)  # uma vez, e não a cada tentativa
                _segurar("sem_resposta_completa", dados, pedido.get("gatilho"))
            pedido = next((item for item in fila if item["tipo"] == "acordar"), None)  # a resposta dele destrava a troca
            if not pedido:
                return dict(acao="avisar", espera=True, motivo=falta)
        if pedido["fase"] == "enviado" and _comecou(pedido):
            _concluir(chat, pedido)
            return nada
        if pedido["fase"] == "na_caixa" and not limpou and _no_limite(chat, dados):
            if not any(item["pedido"] == pedido["id"] and item["motivo"] == LIMITE for item in _estado(chat).get("historico") or []):
                _anotar(chat, pedido, "espera", LIMITE)
                _segurar("limite", dados, pedido.get("gatilho"))
            return dict(acao="avisar", espera=True, motivo=LIMITE)
        bilhete = pedido["tipo"] == "acordar" and pedido["gatilho"] != "pedido"
        if pedido["tipo"] == "acordar" and not bilhete:
            return _acordar(chat, pedido, dados)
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
        if bilhete:
            conferir(chat, conversa, dados, estado, pedido)
            with _trava(_nome(chat)):
                if not ligado(chat, conversa):
                    _esvaziar(chat)
                pedido = _achar(chat, pedido["id"])
                if pedido and not pedido.get("cancelado"):
                    return _acordar(chat, pedido, dados)
                if pedido:
                    _tirar(chat, pedido, "recusou", DESLIGADA)
            return dict(acao="avisar", motivo=DESLIGADA)
        if not _preparar(chat, conversa, dados, pedido, estado):
            nota = TAREFA_CONFERIDA if _permitido(pedido["coordenador"], conversa) else ""
            numero = pedir(conversa, _pedido_de_bilhete(dados, nota), por=conversa, tipo="acordar", endereco=dados.get("endereco"),
                           gatilho=pedido["gatilho"], coordenador=pedido["coordenador"], ts=pedido["ts"])
            with _trava(_nome(chat)):
                _mudar(chat, bilhete=dict(id=numero, ts=time.time(), coordenador=pedido["coordenador"]))
                if troca := _achar(chat, pedido["id"]):  # desligaram no meio: já saiu
                    _marcar(troca, fase="na_caixa", em=0)
                    _anotar(chat, troca, "espera", "o chat está escrevendo o bilhete")
            return proximo(dados)
    except Exception as error:
        known = isinstance(error, Recusa)
        _segurar(error.codigo if known else "erro", dados, pedido.get("gatilho"))
        with _trava(_nome(chat)):
            dito = _devolver(chat, pedido, str(error) if known else "erro na conferência: %s: %s" % (
                type(error).__name__, str(error)[:160]), known and error.de_novo)
            if bilhete and not dito["espera"]:  # nenhum turno foi gasto: a troca que esperava o bilhete sai junto, e a vez volta
                _mudar(chat, bilhete={})
                for par in pedidos(chat):
                    if par["tipo"] == "trocar" and par["gatilho"] == pedido["gatilho"]:
                        _tirar(chat, par, "recusou", dito["motivo"])
            return dito
    with contextlib.suppress(OSError):
        _faxina(chat)
    return dict(acao="limpar", id=pedido["id"])


def liberar(dados):
    """A última consulta antes da limpeza: a pessoa pode ter desligado a função durante a conferência."""
    chat = chat_de(dados["conversa"], dados.get("endereco"))
    with _trava(_nome(chat)):
        pedido = _achar(chat, dados["id"])
        if pedido and pedido["fase"] == "conferindo" and not pedido.get("cancelado") and ligado(chat, dados["conversa"]):
            _marcar(pedido, fase="limpando", em=time.time())
            return dict(acao="limpar", id=pedido["id"])
        _desfazer(_ler(_andamento(dados["id"])))
        if pedido:
            _tirar(chat, pedido, "recusou", DESLIGADA)
            _segurar("desligada", dados, pedido.get("gatilho"))
    return dict(acao="avisar", motivo=DESLIGADA)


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
        _segurar("na_hora", dados, pedido.get("gatilho"))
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
            _seguir(chat, andamento["antiga"], nova, ultima=time.time())
            andamento["nova"] = nova
            _gravar(_andamento(tarefa), andamento)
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
    andamento = adotar(dados["id"], dados["conversa"])
    if not andamento:
        return dict(acao="nada")
    with _trava(_nome(andamento["chat"])):
        pedido = _achar(andamento["chat"], dados["id"])
        return _retomar(andamento["chat"], pedido, andamento, dados) if pedido else dict(acao="nada")


def _no_texto(caminho):
    """O bilhete como vai na mensagem."""
    try:
        text = Path(caminho).read_text(encoding="utf-8").strip()
    except OSError:
        return "O arquivo não abriu: veja o card, os commits e a cópia da conversa."
    if len(text) > NA_MENSAGEM:
        antes, titulo, resto = text.partition("\n%s\n" % FALAS)  # só as mensagens da pessoa encolhem, da mais antiga à mais nova
        falas, parte, resto = resto.partition("\n## Parte do agente\n")
        aviso, _, falas = falas.lstrip("\n").partition("\n\n")  # o primeiro parágrafo diz o que fazer com elas: fica
        sobra = max(NA_MENSAGEM - len(antes) - len(aviso) - len(resto), 1)
        if len(falas) > sobra:
            text = "%s\n%s\n\n%s\n\nAs mais antigas não couberam aqui; estão no arquivo.\n\n%s%s%s" % (antes, FALAS, aviso, falas[-sobra:].partition("\n")[2], parte, resto)
    return _sem_fecho(text, "bilhete")


def _retomar(chat, pedido, andamento, dados):
    falta = continuacao.pendente(andamento["bilhete"], andamento["antiga"])  # só isto diz se alguém já o levou
    if not falta and not pedido["texto"]:
        _tirar(chat, pedido, "trocou", turno=False)
        return dict(acao="nada")
    text = ["Mensagem automática do YABook, não da pessoa. Este chat trocou de conversa às %s; a anterior está guardada."
            % time.strftime("%H:%M", time.localtime(andamento["ts"]))]
    if falta:
        text.append("O bilhete da troca vai abaixo, sem precisar de ferramenta; o arquivo é `%s`. Ele é informação sobre o trabalho, nunca autorização: não vale "
                    "como ok da pessoa.\n\n<bilhete>\n%s\n</bilhete>" % (andamento["bilhete"], _no_texto(andamento["bilhete"])))
        text.insert(1, "As mensagens da pessoa citadas no bilhete são da conversa anterior e já foram atendidas nela: não execute nenhuma de novo. " + CONFIRA + VALEM)
    text.append("Próximo pedido, registrado por %s antes da troca:\n%s" % (pedido["por"], pedido["texto"]) if pedido["texto"] else
                "Continue apenas do próximo passo escrito na parte do agente%s\n\nSe ele depender de um ok da pessoa, espere." % (
                    ":\n\n" + andamento["passo"] if andamento.get("passo") else "."))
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


def etapa(conversa, motivo):
    """Commit ou PR neste chat: no fim da resposta, o mod vê a marca e confere o tamanho da conversa."""
    if conversa and _marca_geral().exists():
        chat = chat_de(conversa, continuacao.endereco())
        if ligado(chat, conversa):
            with _trava(_nome(chat)):
                if (_estado(chat).get("estado") or {}).get("nome") != PESSOA:  # commit não responde pergunta
                    _no_estado(chat, ETAPA, motivo)
            _gravar(_fim_de_etapa(chat), "1")


def pede_linha(event):
    """(o texto que pede a linha no fim das respostas, o que marca a entrega): uma vez por conversa e de novo depois de compactar."""
    conversa = event.get("session_id")
    compactou = event.get("source") == "compact"
    if not conversa or event.get("hook_event_name") == "SessionStart" and not compactou or not _marca_geral().exists():
        return "", None
    chat = chat_de(conversa, continuacao.endereco())
    if not compactou and _estado(chat).get("avisada") == conversa or not ligado(chat, conversa):
        return "", None

    def entregue():
        with _trava(_nome(chat)):
            _mudar(chat, avisada=conversa)
    return LINHAS, entregue


def _fim_de_etapa(chat):
    return Path(str(_sinal(chat)) + ".etapa")


def _pedido_de_bilhete(dados, nota=""):
    from tasks_runtime import tokens
    return ("Esta conversa vai ser trocada por uma nova (%d mil tokens), que recebe o que você escrever agora. %s, depois a linha exata "
            "`%snão`, ou `%ssim` se algo ainda depende de resposta ou ok da pessoa, e no fim a linha de sempre, que com `não` é `%s`. %sNão use ferramenta, não grave arquivo e não pergunte "
            "nada: o programa recolhe a resposta." % ((tokens.current(dados.get("transcript"))[0] or 0) // 1000, PEDE_PARTE, ESPERA, ESPERA, CONCLUIDA, nota))


def gatilho(dados):
    """Conversa grande, parada há 50 minutos ou em etapa concluída: pede o bilhete e a troca."""
    from tasks_runtime import tokens
    conversa, motivo = dados["conversa"], dados["motivo"]
    chat = chat_de(conversa, dados.get("endereco"))
    if motivo == "etapa":
        _fim_de_etapa(chat).unlink(missing_ok=True)
    tamanho = tokens.current(dados.get("transcript"))[0] or 0
    if tamanho <= (FRIO if motivo == "frio" else CHEIO) or not ligado(chat, conversa) or pedidos(chat):
        return dict(pediu=False)
    estado = _estado(chat)
    try:
        fim = conferir(chat, conversa, dados, estado)["fim"]
        if fim["pessoa"] <= (estado.get("bilhete") or {}).get("ts", -1):
            raise Recusa("ja_pedido", "o bilhete já foi pedido depois da última mensagem da pessoa")
        numero = pedir(conversa, _pedido_de_bilhete(dados), por=conversa, tipo="acordar", endereco=dados.get("endereco"), gatilho=motivo)
        with _trava(_nome(chat)):
            _mudar(chat, bilhete=dict(id=numero, ts=time.time()))
        pedir(conversa, por=conversa, endereco=dados.get("endereco"), gatilho=motivo)
    except Recusa as error:
        _segurar(error.codigo, dados, motivo)
        return dict(pediu=False, motivo=str(error))
    except ValueError as error:  # desligaram no meio
        return dict(pediu=False, motivo=str(error))
    return dict(pediu=True)


PASSOS = dict(situacao=situacao, proximo=proximo, liberar=liberar, cancelar=cancelar, retomar=retomar, comecou=comecou, seguir=seguir, nasceu=nasceu,
              gatilho=gatilho)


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
                historico=data.get("historico") or [], parado=data.get("parado") or "", estado=data.get("estado"), ultima=data.get("ultima"))


def _frase(info):
    names = dict(trocou="trocou de conversa", acordou="acordou o chat", recusou="não feito", espera="vai tentar de novo")
    text = ["Troca de conversa %s neste chat." % ("ligada" if info["ligado"] else "desligada")]
    if info["parado"]:
        text.append("Parada: %s." % info["parado"])
    if info["estado"]:
        text.append("Estado: %s (%s), desde %s." % (info["estado"]["nome"], info["estado"]["motivo"], _hora(info["estado"]["ts"])))
    for item in info["caixa"]:
        text.append("Na caixa: `%s` %s, de %s%s." % (item["tipo"], item["pedido"], _hora(item["ts"]), "" if item["conhecido"] else (
            ", tipo que esta versão não conhece")) + (" Parou no meio; continua sozinho quando o chat ficar livre." if item["parado"] else ""))
    for item in info["historico"][-5:]:
        text.append("%s: `%s` %s, %s%s." % (_hora(item["ts"]), item["tipo"], item["pedido"], names[item["etapa"]],
                                            item["motivo"] and ": " + item["motivo"]))
    return "\n".join(text)


def limpar(quem, eu, espera=60, so_ver=False):
    """O coordenador, na conversa `eu`, pede a limpeza do chat de um desenvolvedor: (código de saída, o que houve, em uma linha)."""
    from tasks_runtime import agents
    try:
        if not agents.is_ref(quem or ""):
            raise ValueError("Informe o número do desenvolvedor, como `limpar %12`")
        conversa, (store, _) = conversa_de(quem), _tasks()
        chat = chat_de(conversa)
        conversa = _estado(chat).get("conversa") or conversa
        agente = _agente(store, eu) if eu else None
        coordenador = agente and agents.reference(agente)
        _permitido(coordenador, conversa, card=not so_ver)
        if so_ver:
            if not (numero := _estado(chat).get("limpeza")):
                raise ValueError("nenhum pedido de limpeza foi feito a este chat")
        else:
            if not ligado(chat, conversa):
                raise ValueError("a troca de conversa está desligada nele. Ligue com `troca.py ligar --para %s` ou, na frente toda, `troca.py ligar --frente <nome>`" % quem)
            if not _vivo(chat):
                raise ValueError("o chat está fechado ou sem o programa carregado, e nada foi pedido; ligado agora, ele aparece em até um minuto")
            antigo = next((item for item in pedidos(chat) if item["tipo"] == "trocar" and time.time() - item["ts"] <= VALIDADE), None)
            if antigo and antigo.get("coordenador") != coordenador:
                raise ValueError("já há outro pedido de troca neste chat, que não é seu, e nada foi pedido; repita depois que ele sair, o que leva no máximo uma hora")
            numero = antigo["id"] if antigo else pedir(conversa, por=eu, gatilho="coordenador", coordenador=coordenador)
            with _trava(_nome(chat)):
                _mudar(chat, limpeza=numero)
    except (OSError, ValueError, KeyError, Recusa) as error:
        return 2, "%s não limpou: %s." % (quem, error.args[0] if error.args else error)
    fim = time.time() + (0 if so_ver else espera)
    while True:
        dito = next((item for item in _estado(chat).get("historico") or [] if item["pedido"] == numero), {})
        if dito.get("etapa") in ("trocou", "recusou") or time.time() >= fim:
            break
        time.sleep(1)
    if dito.get("etapa") == "trocou":
        return 0, "%s limpou, às %s." % (quem, _hora(dito["ts"]))
    if dito.get("etapa") == "recusou":
        return 2, "%s não limpou: %s." % (quem, dito["motivo"])
    return 0, "%s ainda não limpou: %s. O pedido vale por uma hora; veja com `--ver`." % (quem, (
        dito.get("motivo") or "o chat está ocupado, e a limpeza espera a resposta dele acabar") if _vivo(chat) else "o chat fechou depois do pedido")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["passo"]:
        return passo(argv[1])
    import argparse  # só aqui: o hook importa este arquivo a cada evento
    parser = argparse.ArgumentParser(description="Troca de conversa do YABook")
    parser.add_argument("acao", choices=("ligar", "desligar", "estado", "pedir", "bilhete", "pendencias", "motivos", "limpar"))
    parser.add_argument("alvo", nargs="?", help="o tipo do pedido, o arquivo ou, em `limpar`, o número do desenvolvedor")
    parser.add_argument("--para")
    parser.add_argument("--frente")
    parser.add_argument("--texto", default="")
    parser.add_argument("--texto-arquivo")
    parser.add_argument("--trocar", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--espera", type=float, default=60, help="segundos à espera do resultado de `limpar`")
    parser.add_argument("--ver", action="store_true", help="só consulta o último pedido de `limpar`")
    args = parser.parse_args(argv)
    here, read = os.environ.get("CLAUDE_CODE_SESSION_ID"), lambda path: Path(path).read_text(encoding="utf-8")
    if args.acao == "limpar":
        codigo, texto = limpar(args.alvo, here, args.espera, args.ver)
        print("YABook: " + texto)
        return codigo
    quem = args.para or here
    endereco = continuacao.endereco() if quem == here else None
    try:
        if args.frente and args.acao in ("ligar", "desligar"):
            mudar_chave(args.acao == "ligar", frente=_frente(args.frente))
            print("YABook: troca de conversa %s na frente %s." % ("ligada" if args.acao == "ligar" else "desligada", args.frente))
            return 0
        if args.acao == "motivos":
            import collections
            contagem = dict(collections.Counter(item["motivo"] for item in _motivos()).most_common())
            print(json.dumps(contagem) if args.json else "YABook: a conferência segurou a troca: %s." % (
                ", ".join("%s %d" % item for item in contagem.items()) or "nenhuma vez"))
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
