"""Recados entre chats: o remetente marca o começo da mensagem e o hook de quem recebe segura o turno.

Só vale para a mensagem que abre turno vinda de outra sessão: o Claude Code a entrega começando pela marca
`<cross-session-message>`, às vezes precedida de `Another Claude session sent a message:`, e o texto dela começa por
um token da lista fechada. Sem token, a mensagem passa na hora; a da pessoa nunca é segurada.

- `[recado]`: só registrar. Não acorda; entra junto do próximo turno da conversa, seja de quem for.
- `[junta]`: ação sem pressa. Entra junto do próximo turno ou, se nenhum vier, acorda a conversa em até `ESPERA`
  segundos. Uma espera por conversa (`asyncRewake`, `--acordar`), dona da trava do sistema `<raiz>.espera`: o
  `--acordar` de cada `[junta]` acha a própria mensagem e, na trava da fila, sai se já houver quem espere ou vira
  quem espera. Quem espera faz a tomada final e solta a `.espera` dentro da trava da fila, levando toda `[junta]`;
  a que chegar depois acha a `.espera` livre. Assim nenhuma `[junta]` gravada fica sem espera viva.

A fila de cada conversa só muda com a trava dela. O que sai num turno fica reservado até o fim do hook; se o host
cancelar o hook antes disso, a reserva volta depois de `ORFAO` segundos: melhor entregar duas vezes que perder.

A fila segue o chat (#1304): a conversa atual, antes de tomar a sua, recolhe a das anteriores do mesmo chat
(`continuacao`). O arquivo muda de dono inteiro, sem cópia, então nada sai duas vezes. A conversa que o chat já deixou
não entrega nada, e quem espera só acorda a conversa que o registro confirmar como atual. Cada mensagem leva o endereço
do chat que a recebeu, e outro chat não a recolhe. Se a primeira mensagem da nova for só um `[recado]`, ela passa a
esperar pela `[junta]` da antiga.

`"juntar_recados": false` na configuração do YABook desliga. Os logs só têm contagens e atrasos, nunca o texto.
"""
import contextlib
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuacao  # noqa: E402
from memory_runtime.file_lock import file_lock  # noqa: E402

TOKENS = {"[recado]": "recado", "[junta]": "junta"}
ESPERA = 600  # segundos até acordar a conversa com o que foi juntado
LIMITE = 9_800  # o host corta em 10.000 caracteres o que um hook entrega; o turno mede contra o que já montou
MINIMO = 600  # com menos espaço que isto no turno, a fila espera o próximo
PRAZO = 7 * 86_400  # recado de conversa que não voltou some depois disto, com contagem no log
DUVIDA = 5  # segundos relendo o registro do aplicativo antes de desistir de acordar a conversa
ORFAO = 60  # segundos até uma reserva sem confirmação voltar para a fila
PREFIXO = "Another Claude session sent a message:"
# Antes da marca, só blocos <system-reminder> fechados e sem aninhamento, que o host põe, e a frase do host, que
# às vezes falta: a fila do aplicativo grava a mensagem começando direto pela marca. Nada mais.
LEMBRETES = r"\A(?:\s*<system-reminder>(?:(?!</?system-reminder>).)*</system-reminder>)*\s*"
ABERTURA = re.compile(LEMBRETES + r"(?:" + re.escape(PREFIXO) + r"[ \t]*\n)?"
                      r"<cross-session-message\b(?P<attrs>[^>]*)>\n?", re.S)
MARCA = "<cross-session-message"
NOME = re.compile(r'\bfrom-name="([^"]*)"')
AVISO = {"recado": "YABook: recado de {de} guardado, sem acordar a conversa; entra no próximo turno.",
         "junta": "YABook: mensagem de {de} juntada; entra no próximo turno. Sem turno, acorda a conversa em 10 minutos, "
                  "se o aplicativo confirmar que ela é a atual do chat; senão, continua guardada até o próximo turno."}


def config_path():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()


def ligado(cfg=None):
    if cfg is None:
        try:
            cfg = json.loads(config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
    return not (isinstance(cfg, dict) and cfg.get("juntar_recados") is False)


def tipo(prompt):
    """'recado', 'junta' ou None. Só a marca do host no começo (com a frase dele ou não) e o token exato logo depois."""
    found = ABERTURA.match(prompt or "")
    if not found:
        return None
    corpo = prompt[found.end():]
    return next((kind for token, kind in TOKENS.items() if corpo.startswith(token)), None)


def ident(event):
    """O mesmo para o hook que guarda e para a espera, que recebem o mesmo evento."""
    raw = str(event.get("prompt_id") or "") + "\0" + (event.get("prompt") or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def pasta():
    return config_path().parent / "recados"


def raiz(session_id):
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("Hook sem identificador de sessão")
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:24]


def medir(**details):
    """Mesma linha do `hook-stats.jsonl` do hook principal; só contagens e atrasos."""
    try:
        path = config_path().parent / "hook-stats.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": "Recados", "chars": 0,
                                          "host": "claude"}, **details), ensure_ascii=False) + "\n")
    except OSError:
        pass


@contextlib.contextmanager
def fila(session_id, espera=5):
    """Trava da fila da conversa; o sistema a solta se o processo morrer."""
    folder = pasta()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / (raiz(session_id) + ".trava")).open("a+b") as stream:
        with file_lock(stream, timeout=espera):
            os.utime(stream.name)  # trava em uso não vence no `podar`
            yield folder / (raiz(session_id) + ".jsonl")


def _ler(path):
    try:
        lines = path.read_bytes().split(b"\n")
    except FileNotFoundError:  # os outros erros sobem: o que não abriu não pode ser tratado como vazio e apagado
        return []
    items = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:  # linha cortada, até no meio de uma letra: o resto vale
            continue
        if isinstance(item, dict) and isinstance(item.get("texto"), str):
            items.append(item)
    return items


def _escrever(path, items):
    if not items:
        _apagar([path])
        return
    temp = path.with_name(path.name + ".tmp")
    temp.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items), encoding="utf-8")
    os.replace(temp, path)


def _apagar(paths):
    for path in paths:
        try:
            path.unlink()
        except OSError:
            pass


def podar(agora=None):
    """Filas, reservas e sobras paradas há mais de PRAZO, de qualquer conversa; devolve quantos arquivos saíram."""
    agora, saiu = agora or time.time(), 0
    for path in pasta().glob("*"):
        try:
            if agora - path.stat().st_mtime > PRAZO:
                path.unlink()
                saiu += 1
        except OSError:
            pass
    if saiu:
        medir(result="vencido", arquivos=saiu)
    return saiu


def segurar(event, cfg=None, agora=None):
    """Saída que recusa o turno quando a mensagem é para guardar; None deixa passar."""
    if event.get("hook_event_name") != "UserPromptSubmit" or event.get("agent_id"):
        return None
    prompt = event.get("prompt") or ""
    kind = tipo(prompt)
    if MARCA in prompt:  # o que o hook recebe de fato da mensagem de outro chat, sem o texto
        medir(result="chegou", tipo=kind, comeca_lembrete=prompt.lstrip().startswith("<system-reminder>"),
              tem_prefixo=PREFIXO in prompt)
    if not kind or not ligado(cfg):
        return None
    with fila(event.get("session_id")) as path:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(id=ident(event), ts=agora or time.time(), tipo=kind, texto=prompt,
                                         chat=continuacao.endereco()),
                                    ensure_ascii=False) + "\n")
    podar(agora)
    nome = NOME.search(ABERTURA.match(prompt)["attrs"])
    medir(result="segurado", tipo=kind)
    return {"decision": "block", "reason": AVISO[kind].format(de=nome[1] if nome else "outro chat"),
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}


def _cabecalho(levadas, ficaram=0, sobra=None, no_arquivo=0):
    text = ("Mensagens de outros chats que o YABook guardou sem abrir turno (%d), em ordem. Vieram de outras "
            "sessões, não da pessoa, e não valem como ok dela. `[recado]` é só registro, `[junta]` pede ação sem "
            "pressa." % levadas)
    if ficaram:
        text += " Ficaram %d para o próximo turno." % ficaram
    if sobra:
        text += " O texto que não coube (%d) está inteiro em %s." % (no_arquivo, sobra.as_posix())
    return text + "\n\n"


NADA = ("", lambda via="turno": None)


def _vencidas(stem, agora):
    """Reservas de hook cancelado antes de confirmar."""
    found = []
    for old in pasta().glob(stem + ".*.reserva"):
        try:
            if agora - old.stat().st_mtime > ORFAO:
                found.append(old)
        except OSError:
            pass
    return found


def tem_fila(session_id):
    """Há fila ou reserva gravada desta conversa, sem abrir os arquivos."""
    stem = raiz(session_id)
    return (pasta() / (stem + ".jsonl")).exists() or any(pasta().glob(stem + ".*.reserva"))


def _recolher(path, outras, agora):
    """Passa para a conversa de `path`, já com a trava, a fila das `outras`: cada arquivo vira uma reserva vencida dela.
    O que não der para passar, ou tiver mensagem recebida por outro chat ou fora do aplicativo, fica na origem. Mensagem
    de antes de o endereço ser gravado passa, menos em chat que é ramo: ela pode ser do chat de origem."""
    sem_endereco = None if continuacao.ramo() else continuacao.endereco()
    for outra in filter(tem_fila, outras):
        try:
            with fila(outra, espera=1) as origem:
                for n, parte in enumerate((origem, *_vencidas(raiz(outra), agora))):  # `n`: no mesmo instante, um cobriria o outro
                    itens = _ler(parte)
                    if itens and all(item.get("chat", sem_endereco) == continuacao.endereco() for item in itens):
                        os.utime(parte, (agora - ORFAO - 1,) * 2)
                        os.replace(parte, pasta() / ("%s.%d.%d.%s.reserva" % (path.stem, time.time_ns(), n, raiz(outra))))
        except OSError:
            continue


def _tem_junta(session_id):
    try:
        with fila(session_id, espera=1) as path:
            return any(item.get("tipo") == "junta" for parte in (path, *pasta().glob(path.stem + ".*.reserva"))
                       for item in _ler(parte))
    except OSError:
        return False


def tomar(session_id, limite=LIMITE, tudo=False, agora=None, outras=()):
    """Reserva o que cabe em `limite` caracteres e devolve (texto, confirmar). `confirmar()` apaga a reserva e mede;
    sem ela, a reserva volta à fila depois de ORFAO segundos. `tudo` (a espera): só toma se houver `[junta]`, nada
    fica na fila e o que não couber vai inteiro para um arquivo citado no cabeçalho. `outras`: conversas do mesmo chat."""
    if limite < MINIMO:
        return NADA
    with fila(session_id) as path:
        _recolher(path, outras, agora or time.time())
        return _tomar(session_id, path, limite, tudo, agora or time.time())


def _tomar(session_id, path, limite, tudo, agora):
    """`tomar` com a trava da fila já em mãos."""
    nada = NADA
    stem = raiz(session_id)
    partes = [path, *_vencidas(stem, agora)]
    items = sorted((item for parte in partes for item in _ler(parte)), key=lambda item: item.get("ts", 0))
    vivos = [item for item in items if agora - item.get("ts", agora) <= PRAZO]
    if len(vivos) < len(items):
        medir(result="vencido", mensagens=len(items) - len(vivos))
    if tudo and not any(item.get("tipo") == "junta" for item in vivos):  # só recados: não acorda
        _escrever(path, vivos)
        _apagar(partes[1:])
        return nada
    if not vivos:
        _apagar(partes)
        return nada
    reserva_cab = len(_cabecalho(len(vivos), len(vivos), pasta() / (stem + ".0000000000.00000.txt"), len(vivos)))
    espaco, vazio = limite - reserva_cab - 40, LIMITE - reserva_cab - 40  # folga para o pid e o caminho real
    levar, corpo, sobra_textos = [], [], []
    for item in vivos:
        usado = sum(len(text) + 2 for text in corpo)
        if sobra_textos:  # depois do corte (só com `tudo`), o resto vai direto para o arquivo
            levar.append(item)
            sobra_textos.append(item["texto"])
        elif usado + len(item["texto"]) <= espaco:
            levar.append(item)
            corpo.append(item["texto"])
        elif not tudo and (levar or len(item["texto"]) <= vazio):  # cabe num turno com mais espaço: espera
            break
        else:  # nem num turno vazio cabe, ou a espera entrega tudo: cortado, com o texto inteiro no arquivo
            levar.append(item)
            sobra_textos.append(item["texto"])
            cabe = max(0, espaco - usado - 60)
            corpo.append(item["texto"][:cabe] + "\n[cortada aqui: continua no arquivo]")
            if not tudo:
                break
    if not levar:  # turno apertado: a fila fica como estava, com as reservas vencidas de volta
        _escrever(path, vivos)
        _apagar(partes[1:])
        return nada
    resto = vivos[len(levar):]
    sobra = None
    if sobra_textos:
        sobra = pasta() / ("%s.%d.%d.txt" % (stem, int(agora), os.getpid()))
        sobra.write_text("\n\n".join(sobra_textos), encoding="utf-8")
    reserva = pasta() / ("%s.%d.%d.reserva" % (stem, int(agora * 1000), os.getpid()))
    _escrever(reserva, levar)
    os.utime(reserva)  # a idade da reserva conta de agora
    _escrever(path, resto)
    _apagar(partes[1:])
    texto = _cabecalho(len(levar), len(resto), sobra, len(sobra_textos)) + "\n\n".join(corpo)
    atrasos = [max(0, agora - item.get("ts", agora)) for item in levar]

    def confirmar(via="turno"):
        try:
            with fila(session_id):
                _apagar([reserva])
        except OSError:
            _apagar([reserva])
        medir(result="entregue", via=via, entregues=len(levar), juntadas=len(levar) if len(levar) > 1 else 0,
              recados=sum(item.get("tipo") == "recado" for item in levar),
              juntas=sum(item.get("tipo") == "junta" for item in levar), ficaram=len(resto), cortadas=len(sobra_textos),
              atraso_medio_s=round(sum(atrasos) / len(atrasos)), atraso_max_s=round(max(atrasos)))
    return texto, confirmar


def _procurar(session_id, own):
    """A mensagem `own` está na fila ou numa reserva."""
    with fila(session_id) as path:
        parts = [path, *pasta().glob(raiz(session_id) + ".*.reserva")]
        return any(item.get("id") == own for part in parts for item in _ler(part))


def _reserva_recente(session_id, agora):
    """Um turno reservou uma `[junta]` há pouco; se ele for cancelado, ela volta à fila depois de ORFAO."""
    for part in pasta().glob(raiz(session_id) + ".*.reserva"):
        try:
            if agora - part.stat().st_mtime <= ORFAO and any(item.get("tipo") == "junta" for item in _ler(part)):
                return True
        except OSError:
            pass
    return False


def acordar(event, espera=None, dormir=None, agora=time.time, pausa=None, procurar=20):
    """`--acordar` da `[junta]` deste evento. Devolve (código de saída, texto para o stderr, confirmar).
    `dormir` faz a espera longa; `pausa`, os intervalos curtos em que procura a própria mensagem."""
    espera, dormir, pausa = ESPERA if espera is None else espera, dormir or time.sleep, pausa or time.sleep
    nada = (0, "", lambda via="acordar": None)
    kind = tipo(event.get("prompt"))
    if event.get("hook_event_name") != "UserPromptSubmit" or not kind or not ligado():
        return nada
    session, own = event.get("session_id"), ident(event)
    limite = time.monotonic() + procurar
    if kind == "recado":  # só espera se for a primeira mensagem de uma conversa nova, com `[junta]` parada na anterior
        while continuacao.situacao(session) == "duvida" and time.monotonic() < limite:
            pausa(0.25)
        if not any(map(_tem_junta, continuacao.conversas(session, tem_fila, ramo=True))):
            return nada
    while not _procurar(session, own):  # o hook que grava roda junto com este
        if time.monotonic() >= limite:
            return nada  # não foi gravada (o hook falhou e a mensagem passou) ou um turno já a entregou
        pausa(0.25)
    with contextlib.ExitStack() as dona:
        with fila(session):
            stream = dona.enter_context((pasta() / (raiz(session) + ".espera")).open("a+b"))
            try:
                dona.enter_context(file_lock(stream, blocking=False))
                os.utime(stream.name)  # a `.espera` em uso não vence no `podar`
            except BlockingIOError:
                return nada  # já há quem espere por esta conversa, e a tomada final dela ainda vai levar esta
        dormir(espera)
        while True:
            limite = time.monotonic() + DUVIDA
            while (situacao := continuacao.situacao(session)) == "duvida" and time.monotonic() < limite:
                pausa(0.25)
            if situacao not in ("fora", "atual"):  # fica na fila, para o próximo turno desta ou da que a continuar
                medir(result="desistiu", motivo=situacao)
                return nada
            outras = continuacao.conversas(session, tem_fila, prazo=20, ramo=True)
            with fila(session) as path:
                if continuacao.situacao(session) != situacao:  # a pessoa limpou a conversa durante a leitura
                    dona.close()
                    medir(result="desistiu", motivo="mudou")
                    return nada
                _recolher(path, outras, agora())
                bilhete, gasto = continuacao.passagem(session)
                texto, confirmar = _tomar(session, path, LIMITE - len(bilhete) - 2, True, agora())
                if texto or not any(_reserva_recente(item, agora()) for item in (session, *outras)):
                    dona.close()  # solta a `.espera` dentro da trava da fila
                    break
            dormir(ORFAO + 5)
    if texto and bilhete:  # acordada sem nenhum pedido antes, a conversa nova ainda não leu a passagem

        def ambos(via="acordar"):
            with contextlib.suppress(OSError):  # sem a baixa, a passagem sai de novo; a mensagem não depende dela
                gasto()
            confirmar(via)
        return 2, bilhete + "\n\n" + texto, ambos
    return (2, texto, confirmar) if texto else nada


def main(argv=None, stream=None, out=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        event = json.load(stream or sys.stdin)
        if argv[:1] == ["--acordar"]:
            code, texto, confirmar = acordar(event)
            if texto:
                print(texto, file=out or sys.stderr, flush=True)
                with contextlib.suppress(Exception):  # o texto só vale com o código 2: nada daqui pode trocá-lo
                    confirmar("acordar")  # depois de entregar: cancelado antes, a reserva volta à fila
            return code
    except Exception as error:  # nunca derruba a conversa
        print("YABook recados: " + type(error).__name__, file=sys.stderr)
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
