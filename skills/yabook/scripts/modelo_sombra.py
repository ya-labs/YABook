#!/usr/bin/env python3
"""Modelo automático em sombra (#1015): a cada agente aberto, grava o tipo da tarefa, o modelo e o esforço usados
e o que a tabela teria escolhido. Não muda nada no que é aberto; ligar a escolha depende do duelo do `%96`.

Roda como hook próprio do Claude (`hooks/claude.json`, só para Agent, Task e start_session), fora do hook principal:
nunca devolve texto, nunca bloqueia e não grava o texto do pedido.

O tipo vem de token explícito (`tipo_tarefa: codigo-delimitado`) no pedido ou do papel do subagente; o programa
nunca adivinha pelo texto. Sem tipo, a linha fica `sem-tipo` e a tabela não opina.

Uso: python modelo_sombra.py [--dias 7] [--json]   soma o registro local por tipo
     python modelo_sombra.py --hook                 lê o evento PreToolUse da entrada (uso do hook)
"""
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

# Tipo: (modelo, esforço) com que começa. A subida de nível fica para quando a escolha for ligada.
TABELA = {
    "decisao": ("opus", "high"),
    "codigo-delimitado": ("sonnet", "medium"),
    "codigo-aberto": ("opus", "medium"),
    "revisao": ("opus", "medium"),
    "leitura": ("sonnet", "low"),
    "mecanico": ("haiku", "medium"),
}
# Papel do subagente que já diz o tipo; os genéricos (general-purpose, claude, fork) dependem do token.
PAPEIS = {"Explore": "leitura", "Plan": "decisao", "claude-code-guide": "leitura", "web-fetch": "leitura",
          "statusline-setup": "mecanico"}
SEM_TIPO = "sem-tipo"
HERDADO = "herdado"  # campo ausente ou ignorado: vale o modelo ou o esforço de quem abriu
MODELOS = ("haiku", "sonnet", "opus", "fable")
ESFORCOS = ("low", "medium", "high", "xhigh", "max")
TOKEN = re.compile(r"\btipo_tarefa\s*[:=]\s*([a-z-]+)")
CAMPOS = ("description", "prompt", "title", "background", "brief")
LIMITE = 2_000_000


def registro_path():
    config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
    return config.parent / "modelo-sombra.jsonl"


def abertura(tool_name, tool_input):
    """Ferramenta que abre agente agora: 'subagente', 'sessao' ou None.
    Sessão só com `user_asked`: `offer` e `own_initiative` são propostas que a pessoa pode recusar."""
    if tool_name in ("Agent", "Task"):
        return "subagente"
    if tool_name.endswith("__start_session") and tool_input.get("initiation") == "user_asked":
        return "sessao"
    return None


def familia(modelo):
    texto = str(modelo or "").lower()
    return next((nome for nome in MODELOS if nome in texto), texto or HERDADO)


def sem_acento(texto):
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def tipo_da_tarefa(tool_input):
    texto = sem_acento("\n".join(str(tool_input.get(campo) or "") for campo in CAMPOS))
    if (achado := TOKEN.search(texto)) and achado.group(1) in TABELA:
        return achado.group(1), "token"
    papel = tool_input.get("subagent_type") or ""
    if papel in PAPEIS:
        return PAPEIS[papel], "papel"
    return SEM_TIPO, None


def usados(forma, tool_input):
    """Modelo e esforço com que o agente roda. Sessão em fork ou na nuvem ignora os dois, e o `preset` traz os seus
    sem dizer quais: ficam herdados. Sem `context`, a sessão é fresh."""
    if tool_input.get("subagent_type") == "fork":
        return "fork", HERDADO
    if forma == "sessao" and (tool_input.get("context", "fresh") != "fresh" or tool_input.get("target") == "cloud"
                              or (tool_input.get("preset") and not tool_input.get("model"))):
        return HERDADO, HERDADO
    return familia(tool_input.get("model")), str(tool_input.get("effort") or HERDADO).lower()


def linha(tool_name, tool_input, sessao=""):
    """Linha do registro, ou None quando a ferramenta não abre agente. Não leva o texto do pedido."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if not (forma := abertura(tool_name or "", tool_input)):
        return None
    tipo, origem = tipo_da_tarefa(tool_input)
    modelo, esforco = usados(forma, tool_input)
    teria = TABELA.get(tipo)
    return dict(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), forma=forma, papel=tool_input.get("subagent_type") or "",
                tipo=tipo, origem_tipo=origem, modelo=modelo, esforco=esforco,
                teria_modelo=teria[0] if teria else None, teria_esforco=teria[1] if teria else None,
                comparacao=comparar(modelo, esforco, teria), sessao=sessao)


def comparar(modelo, esforco, teria):
    """igual, mais_barato (a tabela escolheria abaixo), mais_caro, sem_tabela ou sem_dado (modelo herdado).
    O modelo pesa antes do esforço; com o esforço herdado, só o modelo conta e o empate vira igual_modelo."""
    if not teria:
        return "sem_tabela"
    if modelo not in MODELOS:
        return "sem_dado"
    if esforco not in ESFORCOS:
        usado, tabela = MODELOS.index(modelo), MODELOS.index(teria[0])
        return "igual_modelo" if usado == tabela else "mais_barato" if tabela < usado else "mais_caro"
    usado = (MODELOS.index(modelo), ESFORCOS.index(esforco))
    tabela = (MODELOS.index(teria[0]), ESFORCOS.index(teria[1]))
    return "igual" if usado == tabela else "mais_barato" if tabela < usado else "mais_caro"


def gravar(tool_name, tool_input, sessao="", path=None):
    """Grava em sombra; nunca levanta erro."""
    try:
        if not (item := linha(tool_name, tool_input, sessao)):
            return None
        path = Path(path or registro_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LIMITE:
            path.replace(path.with_suffix(".jsonl.1"))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
        return item
    except Exception:  # medição nunca interfere na abertura
        return None


def somar(path=None, dias=7):
    """Soma por tipo e comparação; lê também o arquivo da última rotação."""
    path = Path(path or registro_path())
    corte = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - dias * 86400))
    soma = {}
    for arquivo in (path.with_suffix(".jsonl.1"), path):
        for texto in (arquivo.read_text(encoding="utf-8").splitlines() if arquivo.exists() else []):
            try:
                item = json.loads(texto)
            except ValueError:
                continue
            if not isinstance(item, dict) or str(item.get("ts", "")) < corte:
                continue
            grupo = soma.setdefault(item.get("tipo", SEM_TIPO), {"total": 0})
            grupo["total"] += 1
            chave = item.get("comparacao", "sem_dado")
            grupo[chave] = grupo.get(chave, 0) + 1
    return soma


def hook(stream):
    try:
        dados = stream.read()
        event = json.loads((dados.decode("utf-8", "replace") if isinstance(dados, bytes) else dados) or "{}")
        gravar(event.get("tool_name"), event.get("tool_input"), event.get("session_id", ""))
    except Exception:  # o hook nunca falha a ferramenta
        pass
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--hook"]:  # antes do argparse: o hook roda a cada abertura de agente
        return hook(sys.stdin.buffer)
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dias", type=int, default=7)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    soma = somar(dias=args.dias)
    if args.json:
        print(json.dumps(soma, ensure_ascii=False, indent=2))
        return 0
    if not soma:
        print("Nenhum agente aberto no registro da sombra nos últimos %d dias." % args.dias)
        return 0
    for tipo, grupo in sorted(soma.items()):
        resto = ", ".join("%s %d" % (chave, valor) for chave, valor in sorted(grupo.items()) if chave != "total")
        print("%s: %d (%s)" % (tipo, grupo["total"], resto))
    return 0


if __name__ == "__main__":
    sys.exit(main())
