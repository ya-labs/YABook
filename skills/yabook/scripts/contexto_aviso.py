"""Aviso de contexto grande (#1267): o programa mede, sem modelo, e só avisa. Não limpa nem troca a conversa.

O tamanho é o da última resposta gravada (`tasks_runtime.tokens.current`), lido só do fim da gravação.

- Chat: medido a cada pedido (UserPromptSubmit) e depois de cada ferramenta que o hook acompanha (PostToolUse), porque um
  turno longo passa do limite sem pedido novo. Nos dois, o `additionalContext` chega ao agente na resposta seguinte. No
  Stop, o mesmo campo faria o chat continuar em vez de parar.
- Ajudante: medido quando ele para (SubagentStop). O texto devolvido ali iria para o próprio ajudante e o manteria
  rodando; por isso o aviso fica guardado e sai no próximo pedido ou ferramenta de quem o abriu. Se quem abriu foi outro
  ajudante e ele não o buscou em `ESPERA`, sai no chat: ele pode já ter parado.

Cada limite avisa uma vez e volta a valer quando o chat compacta ou o contexto cai abaixo de `QUEDA` dele: sem essa folga,
uma conversa que oscila perto do limite repetiria o aviso. Limpar abre outra sessão, que começa sem aviso dado.

Cada aviso e cada queda do contexto viram uma linha em `contexto-trocas.jsonl`, ao lado do config, para medir a economia:
hora de São Paulo, conversa, chat ou ajudante, tamanho antes e depois e o card que o YABook já conhece. Só números e
identificadores. Limpar com `/clear` troca o identificador e o Claude Code não informa o anterior: a conversa que acabou
grava só o `antes` (SessionEnd) e a nova, só o `depois`, na primeira resposta.

Desligado por padrão. Para ligar, no config do YABook, com os limites opcionais (sem eles, valem `CHAT` e `AJUDANTE`):
`"avisar_contexto": {"ligado": true, "chat": [250000, 300000], "ajudante": 200000}`
Uso: python contexto_aviso.py --limpou   lê o evento SessionEnd da entrada (uso do hook)
"""
import contextlib
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

CHAT, AJUDANTE = (250_000, 300_000), 200_000  # padrão; o config troca os dois
QUEDA = 0.8
POR_VEZ = 3  # avisos de ajudante por evento; o resto sai no seguinte
ESPACO = 1_500  # caracteres que os avisos de um evento ocupam no máximo
PRAZO = 30 * 86_400  # conversa sem aviso novo há mais tempo que isto perde o registro
ESPERA = 600  # segundos que o aviso espera por um ajudante antes de ir para o chat
PRINCIPAL = "principal"
REGISTRO = "contexto-trocas.jsonl"


def limites(cfg):
    """(limites do chat, limite do ajudante), ou None desligado. Valor inválido fica com o padrão."""
    opcoes = cfg.get("avisar_contexto") if isinstance(cfg, dict) else None
    if not isinstance(opcoes, dict) or opcoes.get("ligado") is not True:
        return None
    vale = lambda valor: type(valor) is int and valor > 0
    chat, ajudante = opcoes.get("chat"), opcoes.get("ajudante")
    return (tuple(sorted(chat)) if isinstance(chat, list) and chat and all(map(vale, chat)) else CHAT,
            ajudante if vale(ajudante) else AJUDANTE)


def faixa(tokens, valores, avisado):
    """(limite a avisar agora ou 0, maior limite que segue avisado). Pulou mais de um: só o maior."""
    if tokens < avisado * QUEDA:
        avisado = max((valor for valor in valores if valor < avisado and tokens >= valor * QUEDA), default=0)
    passou = max((valor for valor in valores if tokens >= valor), default=0)
    return (passou, passou) if passou > avisado else (0, avisado)


def _lido(path):
    """Estado da conversa: maior limite avisado, hora da última compactação registrada e se ela nasceu de uma limpeza."""
    try:
        dados = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        dados = {}
    dados = dados if isinstance(dados, dict) else {}
    avisado, queda = dados.get("avisado"), dados.get("queda")
    return dict(avisado=avisado if type(avisado) is int else 0, queda=queda if isinstance(queda, str) else "",
                limpa=dados.get("limpa") is True)


def _passo(estado, medida, valores):
    """(limite a avisar ou 0, compactações novas, nasceu de limpeza, estado seguinte).

    Nova é a compactação depois da última registrada. A hora vem da gravação, sempre em UTC e no mesmo formato: a ordem
    do texto é a do tempo, e vale mesmo quando a última já saiu do trecho lido ou outro hook leu antes dela."""
    tokens, quedas = medida
    novas = [queda for queda in quedas if isinstance(queda[1], str) and queda[1] > estado["queda"]]
    limite, avisado = faixa(tokens, valores, 0 if novas else estado["avisado"])
    limpa = estado["limpa"] and tokens > 0
    return limite, novas, limpa, dict(avisado=avisado, limpa=estado["limpa"] and not limpa,
                                      queda=max([estado["queda"], *(queda[1] for queda in novas)]))


@contextlib.contextmanager
def _trava(pasta):
    """Um hook por vez na pasta dos avisos."""
    from memory_runtime.file_lock import file_lock
    with open(pasta / "trava", "a+b") as trava, file_lock(trava, timeout=0.5):
        yield


def _novo(path, medida, valores, guardar=None):
    """O que há de novo, já registrado no estado. Só abre a trava quando ele muda; `guardar` roda dentro dela."""
    antes = _lido(path)
    if _passo(antes, medida, valores)[3] == antes:
        return 0, [], False
    path.parent.mkdir(parents=True, exist_ok=True)
    with _trava(path.parent):
        limite, novas, limpa, estado = _passo(_lido(path), medida, valores)  # duas ferramentas juntas: só a primeira avisa
        if limite and guardar:
            guardar(limite)
        path.write_text(json.dumps(estado), encoding="utf-8")
        _faxina(path.parent)
    return limite, novas, limpa


def _faxina(pasta):
    """Tira os registros vencidos. Erro não sai daqui: o estado já foi gravado e o aviso se perderia."""
    try:
        arquivos = list(pasta.iterdir())
    except OSError:
        return
    for velho in arquivos:
        try:
            if velho.name != "trava" and velho.stat().st_mtime < time.time() - PRAZO:
                velho.unlink()
        except OSError:  # em uso, ou outro hook já o tirou
            continue


def _hora(carimbo=None):
    """Hora de São Paulo de um carimbo da gravação, ou a de agora."""
    from datetime import datetime, timezone

    from diff_runtime.store import zone
    try:
        quando = datetime.fromisoformat(str(carimbo).replace("Z", "+00:00"))
    except ValueError:
        quando = datetime.now(timezone.utc)
    return quando.astimezone(zone()).isoformat(timespec="seconds")


def _registrar(event, pasta, linhas, card=None):
    """Acrescenta as linhas ao registro, que gira ao passar do tamanho do registro da sombra. Nunca levanta erro."""
    try:
        if not linhas:
            return
        import modelo_sombra
        ajudante = event.get("agent_id") or None
        if not ajudante:
            card = modelo_sombra.card_ativo(event["session_id"])[1]
        for tipo, carimbo, antes, depois, limite in linhas:
            modelo_sombra._anexar(pasta.with_name(REGISTRO), dict(
                hora=_hora(carimbo), evento=tipo, conversa=event["session_id"], quem="ajudante" if ajudante else "chat",
                ajudante=ajudante, antes=antes, depois=depois, limite=limite, card=card))
    except Exception:  # o registro nunca atrapalha o aviso nem o hook
        pass


def _linhas(atual, limite, novas, limpa=False):
    return ([("limpeza", None, None, atual, None)] if limpa else []) + [
        ("compactacao", carimbo, antes, depois, None) for _, carimbo, antes, depois in novas] + (
        [("aviso", None, atual, None, limite)] if limite else [])


def _base(event, pasta):
    """Começo do nome dos arquivos da conversa."""
    return pasta / hashlib.sha256(str(event["session_id"]).encode()).hexdigest()[:32]


def _mil(tokens):
    return "%d mil" % round(tokens / 1000)


def _chat(event, base, valores):
    from tasks_runtime import tokens
    atual, quedas = tokens.current(event.get("transcript_path"))
    if atual is None:
        return ""
    limite, novas, limpa = _novo(base.with_suffix(".json"), (atual, quedas), valores)
    _registrar(event, base.parent, _linhas(atual, limite, novas, limpa))
    if not limite:
        return ""
    quando = ("na primeira pausa segura: nada rodando, nada sem commit e nenhuma pergunta aberta"
              if len(valores) > 1 and limite == valores[-1] else "na próxima etapa concluída")
    return ("YABook: esta conversa está com cerca de %s tokens e passou do limite de %s. Troque por uma conversa nova, com "
            "uma passagem curta, %s. É só um aviso: continue o pedido e conte isto à pessoa em uma linha."
            % (_mil(atual), _mil(limite), quando))


def _dos_ajudantes(event, base):
    """Avisos guardados para quem está rodando este evento: a conversa principal ou um ajudante que abriu outro.

    A conversa principal leva também os que um ajudante não buscou em `ESPERA`. Lê e apaga dentro da trava: no Windows,
    dois processos podem apagar o mesmo arquivo com sucesso. Trava ocupada: os avisos ficam para o próximo evento."""
    textos, dono = [], event.get("agent_id") or PRINCIPAL

    def cabe(path):
        try:
            return path.name.endswith(".%s.aviso" % dono) or (
                dono == PRINCIPAL and path.stat().st_mtime <= time.time() - ESPERA)
        except OSError:
            return False
    guardados = [path for path in sorted(base.parent.glob("%s-*.aviso" % base.name)) if cabe(path)]
    if not guardados:
        return textos
    try:
        with _trava(base.parent):
            for path in guardados:
                if len(textos) == POR_VEZ:
                    break
                try:
                    texto = path.read_text(encoding="utf-8")
                    path.unlink()
                except OSError:  # outro hook já o entregou, ou o arquivo está em uso
                    continue
                textos.append(texto)
    except OSError:
        pass
    return textos


def aviso(event, cfg, pasta):
    """Texto para o agente deste evento, ou "". Nunca levanta erro."""
    try:
        if not (valores := limites(cfg)):
            return ""
        base = _base(event, pasta)
        textos = _dos_ajudantes(event, base)
        try:
            if not event.get("agent_id"):  # no evento do ajudante, a gravação informada é a do chat
                textos.insert(0, _chat(event, base, valores[0]))
        except Exception:  # os avisos já retirados da pasta saem mesmo assim
            pass
        return "\n".join(filter(None, textos))
    except Exception:  # medição nunca atrapalha o evento
        return ""


def nasceu_limpa(event, cfg, pasta):
    """Conversa aberta por uma limpeza: a primeira medida dela vira o `depois` no registro."""
    try:
        if limites(cfg):
            pasta.mkdir(parents=True, exist_ok=True)
            _base(event, pasta).with_suffix(".json").write_text(json.dumps(dict(limpa=True)), encoding="utf-8")
    except (OSError, KeyError):
        pass


def limpou(event, cfg, pasta):
    """Conversa encerrada por uma limpeza: registra o tamanho que ela tinha."""
    try:
        if limites(cfg) and event.get("reason") == "clear" and not event.get("agent_id"):
            from tasks_runtime import tokens
            if atual := tokens.current(event.get("transcript_path"))[0]:
                _registrar(event, pasta, [("limpeza", None, atual, None, None)])
    except Exception:  # medição nunca atrapalha a limpeza
        pass


def ajudante_parou(event, dados, cfg, pasta, card=None):
    """Guarda o aviso para quem abriu o ajudante. `dados`: o .meta.json dele; sem `toolUseId`, é agente interno do Claude
    Code (sugestão de texto, pergunta à parte), que ninguém reaproveita. `card`: função que diz o card da abertura."""
    try:
        if not (valores := limites(cfg)) or not dados.get("toolUseId"):
            return
        quem, dono = str(event["agent_id"]), str(dados.get("parentAgentId") or PRINCIPAL)
        if not re.fullmatch(r"[\w-]+", quem) or not re.fullmatch(r"[\w-]+", dono):
            return
        from tasks_runtime import tokens
        atual, quedas = tokens.current(event.get("agent_transcript_path"), subagent=True)
        if atual is None:
            return
        base = _base(event, pasta)
        nome = " ".join(str(dados.get("description") or "").split())[:60]
        texto = ("YABook: o ajudante %s(%s) parou com cerca de %s tokens e passou do limite de %s. Não mande "
                 "outro pedido a ele: abra um novo com uma passagem curta." % ('"%s" ' % nome if nome else "", quem, _mil(atual), _mil(valores[1])))
        limite, novas, _ = _novo(
            base.with_name("%s-%s.json" % (base.name, quem)), (atual, quedas), valores[1:],
            lambda limite: base.with_name("%s-%s.%s.aviso" % (base.name, quem, dono)).write_text(texto, encoding="utf-8"))
        if linhas := _linhas(atual, limite, novas):
            _registrar(event, pasta, linhas, card() if card else None)
    except Exception:  # medição nunca falha o fim do ajudante
        pass


def main():
    if sys.argv[1:] != ["--limpou"]:
        return 2
    try:
        config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        limpou(event, json.loads(config.read_text(encoding="utf-8")), config.with_name("contexto"))
    except Exception:  # sem configuração ou evento estranho: nada a registrar
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
