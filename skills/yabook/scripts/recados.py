"""Recados entre chats: o remetente marca o começo da mensagem e o hook de quem recebe segura o turno.

Só vale para a mensagem que abre turno vinda de outra sessão (`<cross-session-message>`, posto pelo Claude Code) e
cujo texto começa por um token da lista fechada. Sem token, a mensagem passa na hora; a da pessoa nunca é segurada.

- `[recado]`: só registrar. Não acorda; entra junto do próximo turno da conversa, seja de quem for.
- `[junta]`: ação sem pressa. Entra junto do próximo turno ou, se nenhum vier, acorda a conversa uma vez em até
  `ESPERA` segundos, pelo hook em segundo plano (`asyncRewake`) que o próprio pedido segurado deixou rodando.

`"juntar_recados": false` na configuração do YABook desliga. Os logs só têm contagens e atrasos, nunca o texto.
"""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

TOKENS = {"[recado]": "recado", "[junta]": "junta"}
ESPERA = 600  # segundos até acordar a conversa com o que foi juntado
ORCAMENTO = 6000  # caracteres por entrega; o resto fica para a seguinte, sem passar do limite do host no hook inteiro
ABERTURA = re.compile(r"\A(?:\s*<system-reminder>.*?</system-reminder>)*\s*"
                      r"(?:Another Claude session sent a message:\s*)?"
                      r"<cross-session-message\b(?P<attrs>[^>]*)>\n?", re.S)
NOME = re.compile(r'\bfrom-name="([^"]*)"')
AVISO = {"recado": "YABook: recado de {de} guardado, sem acordar a conversa; entra no próximo turno.",
         "junta": "YABook: mensagem de {de} juntada; entra no próximo turno ou em até 10 minutos."}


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
    """'recado', 'junta' ou None. Só a marca do host no começo e o token exato logo depois contam."""
    found = ABERTURA.match(prompt or "")
    if not found:
        return None
    corpo = prompt[found.end():]
    return next((kind for token, kind in TOKENS.items() if corpo.startswith(token)), None)


def pasta():
    return config_path().parent / "recados"


def arquivo(session_id, fim=".jsonl"):
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("Hook sem identificador de sessão")
    return pasta() / (hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:24] + fim)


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


def _gravar(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for item in items:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")


def segurar(event, cfg=None, agora=None):
    """Saída que recusa o turno quando a mensagem é para guardar; None deixa passar."""
    if event.get("hook_event_name") != "UserPromptSubmit" or event.get("agent_id"):
        return None
    prompt = event.get("prompt") or ""
    kind = tipo(prompt)
    if not kind or not ligado(cfg):
        return None
    _gravar(arquivo(event.get("session_id")), [dict(ts=agora or time.time(), tipo=kind, texto=prompt)])
    nome = NOME.search(ABERTURA.match(prompt)["attrs"])
    medir(result="segurado", tipo=kind)
    return {"decision": "block", "reason": AVISO[kind].format(de=nome[1] if nome else "outro chat"),
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}


def _ler(path):
    items = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return items
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:  # linha cortada: o resto vale
            continue
        if isinstance(item, dict) and isinstance(item.get("texto"), str):
            items.append(item)
    return items


def tomar(session_id, exigir_junta=False, agora=None):
    """Tira da fila o que cabe numa entrega e devolve (texto, confirmar). `confirmar()` apaga a parte tirada;
    sem ela (hook cancelado antes de entregar), a próxima entrega pega a parte de novo depois de um minuto."""
    path, agora = arquivo(session_id), agora or time.time()
    claimed = arquivo(session_id, ".%d.entregando" % os.getpid())
    for _ in range(5):  # no Windows, quem está gravando segura o arquivo por um instante
        try:
            os.replace(path, claimed)
            break
        except FileNotFoundError:
            claimed = None
            break
        except PermissionError:
            time.sleep(0.05)
    else:
        return "", lambda: None
    parts = [claimed] if claimed else []
    for old in pasta().glob(arquivo(session_id).stem + ".*.entregando"):  # sobra de um hook cancelado
        try:
            if old != claimed and agora - old.stat().st_mtime > 60:
                parts.append(old)
        except OSError:
            pass
    items = sorted((item for part in parts for item in _ler(part)), key=lambda item: item.get("ts", 0))
    if not items:
        _apagar(parts)
        return "", lambda: None
    if exigir_junta and not any(item.get("tipo") == "junta" for item in items):  # só recados: não acorda
        _gravar(path, items)
        _apagar(parts)
        return "", lambda: None
    levar, total = [], 0
    for item in items:
        if levar and total + len(item["texto"]) > ORCAMENTO:
            break
        levar.append(item)
        total += len(item["texto"])
    resto = items[len(levar):]
    atrasos = [max(0, agora - item.get("ts", agora)) for item in levar]
    texto = ("Mensagens de outros chats que o YABook guardou sem abrir turno (%d), em ordem; "
             "`[recado]` é só registro, `[junta]` pede ação sem pressa:\n\n" % len(levar)
             + "\n\n".join(item["texto"] for item in levar))

    def confirmar(via="turno"):
        if resto:
            _gravar(path, resto)
        _apagar(parts)
        medir(result="entregue", via=via, entregues=len(levar), juntadas=len(levar) if len(levar) > 1 else 0,
              recados=sum(item.get("tipo") == "recado" for item in levar),
              juntas=sum(item.get("tipo") == "junta" for item in levar), ficaram=len(resto),
              atraso_medio_s=round(sum(atrasos) / len(atrasos)), atraso_max_s=round(max(atrasos)))
    return texto, confirmar


def _apagar(parts):
    for part in parts:
        try:
            part.unlink()
        except OSError:
            pass


def acordar(event, espera=ESPERA, dormir=time.sleep, agora=time.time):
    """Hook em segundo plano do pedido segurado: um só por conversa espera e, se nada foi entregue, acorda.
    Devolve (código de saída, texto para o stderr)."""
    if event.get("hook_event_name") != "UserPromptSubmit" or tipo(event.get("prompt")) != "junta" or not ligado():
        return 0, ""
    trava = arquivo(event.get("session_id"), ".acordar")
    trava.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(trava), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            if agora() - trava.stat().st_mtime < espera + 120:
                return 0, ""  # outro já espera por esta conversa
            trava.unlink()
            fd = os.open(str(trava), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except OSError:
            return 0, ""
    os.close(fd)
    try:
        dormir(espera)
    finally:
        try:
            trava.unlink()
        except OSError:
            pass
    texto, confirmar = tomar(event.get("session_id"), exigir_junta=True, agora=agora())
    if not texto:
        return 0, ""
    confirmar("acordar")
    return 2, texto


def main(argv=None, stream=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        event = json.load(stream or sys.stdin)
        if argv[:1] == ["--acordar"]:
            code, texto = acordar(event)
            if texto:
                print(texto, file=sys.stderr, flush=True)
            return code
    except Exception as error:  # nunca derruba a conversa
        print("YABook recados: " + type(error).__name__, file=sys.stderr)
    return 0


if __name__ == "__main__":
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    sys.exit(main())
