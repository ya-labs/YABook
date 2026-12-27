#!/usr/bin/env python3
"""Modelo automático em sombra (#1015): a cada agente aberto, grava o tipo da tarefa, o modelo e o esforço usados
e o que a tabela teria escolhido. Não muda nada no que é aberto; ligar a escolha depende do duelo do `%96`.

Roda como hook próprio do Claude (`hooks/claude.json`, só para Agent, Task e start_session), fora do hook principal:
nunca devolve texto, nunca bloqueia e não grava o texto do pedido.

O tipo vem, nesta ordem, de token explícito (`tipo_tarefa: codigo-delimitado`) no pedido, do papel do subagente ou
da regra estrutural (#1032), que marca `leitura` com origem `estrutural` quando a chamada pede primeiro plano
(`run_in_background: false` escrito) ou o pedido traz uma das marcas de MARCAS_LEITURA. O programa nunca adivinha pelo texto livre: as marcas são tokens
combinados, numa lista fechada. Sem tipo, a linha fica `sem-tipo` e a tabela não opina.

Cada linha leva também o modelo e o esforço reais (`modelo_real`, `esforco_real`; null sem fonte, sem palpite),
quem escolheu (`escolha`: agente, pessoa, regra ou padrao), o `tool_use_id` e a `descricao` curta da chamada.

Uso: python modelo_sombra.py [--dias 7] [--json]   soma o registro local por tipo
     python modelo_sombra.py --hook                 lê o evento PreToolUse da entrada (uso do hook)
     python modelo_sombra.py --retroativo [--json]  aplica a mesma regra aos subagentes já gravados pelo Claude
                                                    (só leitura; mostra quantos, quantos editaram e o custo Opus)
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
# Marcas combinadas de "não edita", comparadas sem acento e em minúsculas. Lista fechada: frase fora dela não conta.
MARCAS_LEITURA = ("so leitura", "somente leitura", "apenas leitura", "nao edite", "read-only")
MARCA = re.compile(r"(?<![\w-])(%s)(?![\w-])" % "|".join(re.escape(marca) for marca in MARCAS_LEITURA))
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


def primeiro_plano(forma, tool_input):
    """Subagente que a conversa espera terminar: só com `run_in_background` falso escrito na chamada. Sem o campo, o
    padrão do ambiente decide (em geral, segundo plano) e o PreToolUse não diz qual foi: o `requestShape` só aparece
    depois, no .meta.json. Fork e `isolation: remote` rodam sempre em segundo plano; sessão nunca conta."""
    return (forma == "subagente" and tool_input.get("run_in_background") in (False, "false")
            and tool_input.get("subagent_type") != "fork" and tool_input.get("isolation") != "remote")


def tipo_da_tarefa(tool_input, forma="subagente"):
    texto = sem_acento("\n".join(str(tool_input.get(campo) or "") for campo in CAMPOS))
    if (achado := TOKEN.search(texto)) and achado.group(1) in TABELA:
        return achado.group(1), "token"
    papel = tool_input.get("subagent_type") or ""
    if papel in PAPEIS:
        return PAPEIS[papel], "papel"
    if primeiro_plano(forma, tool_input) or MARCA.search(texto):
        return "leitura", "estrutural"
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


# Papéis sem modelo próprio: rodam com o da conversa que abriu. Os outros podem trazer o seu e ficam sem valor real.
GENERICOS = ("", "general-purpose", "claude", "fork")
DESCRICAO = 60
CAUDA = 512_000  # bytes finais da transcrição lidos para achar o modelo e o esforço da conversa


def da_conversa(transcript_path):
    """Modelo da última resposta gravada na transcrição da conversa, ou None."""
    try:
        with open(transcript_path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - CAUDA))
            linhas = stream.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError, ValueError):
        return None
    for texto in reversed(linhas):
        try:
            item = json.loads(texto)
        except ValueError:
            continue
        mensagem = item.get("message") if isinstance(item, dict) and item.get("type") == "assistant" else None
        if isinstance(mensagem, dict) and familia(mensagem.get("model")) in MODELOS:
            return familia(mensagem["model"])
    return None


def modelo_da_pessoa(forma):
    """Modelo de subagente que a pessoa fixou à mão (CLAUDE_CODE_SUBAGENT_MODEL). ANTHROPIC_MODEL e o `model` do
    settings.json valem para a conversa principal, não para o subagente."""
    return (os.environ.get("CLAUDE_CODE_SUBAGENT_MODEL") or None) if forma == "subagente" else None


def reais(forma, tool_input, modelo, esforco, conversa=None):
    """Modelo e esforço com que o agente roda de fato; sem fonte, None em vez de palpite.
    O modelo herdado só vira valor para subagente de papel genérico: o fork roda com o da conversa; os outros com
    CLAUDE_CODE_SUBAGENT_MODEL ou, sem ela, com o da conversa. O esforço herdado fica None: não há prova de herança."""
    modelo_real = modelo if modelo in MODELOS else None
    esforco_real = esforco if esforco in ESFORCOS else None
    papel = tool_input.get("subagent_type") or ""
    if forma != "subagente" or papel not in GENERICOS or modelo_real:
        return modelo_real, esforco_real
    fixado = None if papel == "fork" else os.environ.get("CLAUDE_CODE_SUBAGENT_MODEL")
    modelo_real = familia(fixado) if fixado else conversa
    return (modelo_real if modelo_real in MODELOS else None), esforco_real


def escolha(forma, tool_input, origem):
    """Quem escolheu o modelo: agente (model ou effort na chamada; o fork ignora os dois e roda com o do pai), pessoa
    (CLAUDE_CODE_SUBAGENT_MODEL, para subagente que não é fork), regra (o tipo veio de token, papel ou regra
    estrutural) ou padrao."""
    fork = tool_input.get("subagent_type") == "fork"
    if not fork and (tool_input.get("model") or tool_input.get("effort")):
        return "agente"
    if not fork and modelo_da_pessoa(forma):
        return "pessoa"
    return "regra" if origem else "padrao"


def linha(tool_name, tool_input, sessao="", tool_use_id=None, transcript_path=None):
    """Linha do registro, ou None quando a ferramenta não abre agente. Não leva o texto do pedido: só a description,
    rótulo curto escrito pelo agente."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if not (forma := abertura(tool_name or "", tool_input)):
        return None
    tipo, origem = tipo_da_tarefa(tool_input, forma)
    modelo, esforco = usados(forma, tool_input)
    precisa = forma == "subagente" and modelo not in MODELOS and transcript_path  # sessão não lê a transcrição
    modelo_real, esforco_real = reais(forma, tool_input, modelo, esforco,
                                      da_conversa(transcript_path) if precisa else None)
    teria = TABELA.get(tipo)
    rotulo = str(tool_input.get("description") or tool_input.get("title") or "")[:DESCRICAO]
    return dict(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), forma=forma, papel=tool_input.get("subagent_type") or "",
                tipo=tipo, origem_tipo=origem, modelo=modelo, esforco=esforco,
                modelo_real=modelo_real, esforco_real=esforco_real, escolha=escolha(forma, tool_input, origem),
                teria_modelo=teria[0] if teria else None, teria_esforco=teria[1] if teria else None,
                comparacao=comparar(modelo, esforco, teria), sessao=sessao, tool_use_id=tool_use_id,
                descricao=rotulo)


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


def gravar(tool_name, tool_input, sessao="", path=None, tool_use_id=None, transcript_path=None):
    """Grava em sombra; nunca levanta erro."""
    try:
        if not (item := linha(tool_name, tool_input, sessao, tool_use_id, transcript_path)):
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


# US$ por milhão de tokens do Opus: entrada, saída, leitura e escrita de cache (o mesmo da medida de origem).
PRECO_OPUS = (4, 20, 0.20, 8)
EDITORES = ("Edit", "Write", "NotebookEdit", "MultiEdit")
TEMPORARIO = re.compile(r"temp|scratchpad|/tmp", re.I)
TEXTO = (".md", ".html")  # relatório ou página: escrever um não é editar código


def _texto_do_pedido(conteudo):
    if isinstance(conteudo, str):
        return conteudo
    if isinstance(conteudo, list):
        return " ".join(str(parte.get("text") or "") for parte in conteudo if isinstance(parte, dict))
    return ""


def subagente_gravado(arquivo, chamadas=None):
    """Tipo previsto, o que escreveu fora de pasta temporária ('codigo', 'texto' ou None), custo Opus e se a chamada
    foi achada, de um subagente já gravado pelo Claude. O tipo sai da entrada da chamada Agent (achada pelo
    `toolUseId` do .meta.json em `chamadas`), que é o que o hook vê; sem ela, do papel e do pedido, sem o sinal de
    primeiro plano. O pedido só é lido para achar token e marca; não sai daqui."""
    meta_path = arquivo.with_name(arquivo.name[:-len(".jsonl")] + ".meta.json")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    except (OSError, ValueError):
        meta = {}
    meta = meta if isinstance(meta, dict) else {}
    pedido, sufixos, usos = None, set(), {}
    with arquivo.open(encoding="utf-8", errors="replace") as stream:
        for texto in stream:
            try:
                item = json.loads(texto)
            except ValueError:
                continue
            if not isinstance(item, dict) or not isinstance(item.get("message"), dict):
                continue
            mensagem = item["message"]
            if item.get("type") == "user" and pedido is None:
                pedido = _texto_do_pedido(mensagem.get("content"))
            if item.get("type") != "assistant":
                continue
            if familia(mensagem.get("model")) == "opus" and mensagem.get("id"):
                usos[mensagem["id"]] = mensagem.get("usage") or {}
            for parte in mensagem.get("content") or []:
                if isinstance(parte, dict) and parte.get("type") == "tool_use" and parte.get("name") in EDITORES:
                    caminho = str((parte.get("input") or {}).get("file_path") or "")
                    if caminho and not TEMPORARIO.search(caminho):
                        sufixos.add(Path(caminho).suffix.lower())
    chamada = (chamadas or {}).get(meta.get("toolUseId"))
    entrada = chamada if isinstance(chamada, dict) else {
        "subagent_type": meta.get("agentType") or "", "description": meta.get("description") or "", "prompt": pedido or ""}
    tipo, origem = tipo_da_tarefa(entrada)
    chaves = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    custo = sum(uso.get(chave, 0) * preco for uso in usos.values() for chave, preco in zip(chaves, PRECO_OPUS)) / 1e6
    escreveu = ("codigo" if sufixos - set(TEXTO) else "texto") if sufixos else None
    return tipo, origem, escreveu, bool(usos), custo, chamada is not None


def retroativo(raiz=None):
    """Aplica a regra aos subagentes em ~/.claude/projects/*/<sessão>/subagents/. Só lê."""
    raiz = Path(raiz or Path.home() / ".claude/projects")
    soma, cache = {}, {}
    for arquivo in sorted(raiz.glob("*/*/subagents/*.jsonl")):
        sessao, projeto = arquivo.parent.parent.name, arquivo.parents[2].name
        if (projeto, sessao) not in cache:
            cache[projeto, sessao] = {item["id"]: item["entrada"]
                                      for item in chamadas_da_sessao(raiz, sessao, projeto)}
        try:
            tipo, origem, escreveu, opus, custo, achada = subagente_gravado(arquivo, cache[projeto, sessao])
        except OSError:
            continue
        grupo = soma.setdefault("%s (%s)" % (tipo, origem) if origem else tipo,
                                {"total": 0, "chamada_achada": 0, "editou_codigo": 0, "escreveu_texto": 0, "opus": 0,
                                 "custo_opus_usd": 0.0})
        grupo["total"] += 1
        grupo["chamada_achada"] += achada
        grupo["editou_codigo"] += escreveu == "codigo"
        grupo["escreveu_texto"] += escreveu == "texto"
        grupo["opus"] += opus
        grupo["custo_opus_usd"] = round(grupo["custo_opus_usd"] + custo, 2)
    return soma


def _local(carimbo):
    """Carimbo UTC da transcrição (2026-12-27T17:13:33.994Z) na hora local do registro, ou None."""
    try:
        import calendar
        segundos = calendar.timegm(time.strptime(str(carimbo)[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(segundos))


def chamadas_da_sessao(raiz, sessao, projeto=None):
    """Chamadas Agent e Task da sessão, na conversa principal e nos subagentes: [{hora local, id, entrada}]."""
    chamadas = []
    projetos = [raiz / projeto] if projeto else [pasta for pasta in raiz.iterdir()
                                                 if (pasta / (sessao + ".jsonl")).exists() or (pasta / sessao).is_dir()]
    arquivos = [arquivo for pasta in projetos for arquivo in
                [pasta / (sessao + ".jsonl")] + sorted((pasta / sessao / "subagents").glob("*.jsonl")) if arquivo.exists()]
    for arquivo in arquivos:
        with arquivo.open(encoding="utf-8", errors="replace") as stream:
            for texto in stream:
                if '"tool_use"' not in texto:
                    continue
                try:
                    item = json.loads(texto)
                    partes = item["message"]["content"]
                except (ValueError, KeyError, TypeError):
                    continue
                for parte in partes if isinstance(partes, list) else []:
                    if (isinstance(parte, dict) and parte.get("type") == "tool_use"
                            and parte.get("name") in ("Agent", "Task")):
                        chamadas.append({"hora": _local(item.get("timestamp")), "id": parte.get("id"),
                                         "entrada": parte.get("input") if isinstance(parte.get("input"), dict) else {}})
    return chamadas


def cobertura_do_registro(path=None, raiz=None, folga=60):
    """Reaplica a regra às linhas de subagente já gravadas na sombra, achando a chamada na transcrição pelo
    `tool_use_id` ou, nas linhas antigas sem ele, pela hora: a mais perto, até `folga` segundos, porque a transcrição
    data a resposta e o hook roda depois dela.
    Devolve {"tipo antigo -> tipo novo (origem)": n}. Só lê."""
    path, raiz = Path(path or registro_path()), Path(raiz or Path.home() / ".claude/projects")
    linhas = []
    for arquivo in (path.with_suffix(".jsonl.1"), path):
        for texto in (arquivo.read_text(encoding="utf-8").splitlines() if arquivo.exists() else []):
            try:
                item = json.loads(texto)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("forma") == "subagente":
                linhas.append(item)
    cache, soma = {}, {}
    for item in linhas:
        sessao = str(item.get("sessao") or "")
        if sessao not in cache:
            cache[sessao] = chamadas_da_sessao(raiz, sessao) if sessao and raiz.is_dir() else []
        chamadas = cache[sessao]
        try:
            alvo = time.mktime(time.strptime(str(item.get("ts", ""))[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            alvo = None
        perto = [(0, indice) for indice, chamada in enumerate(chamadas)
                 if item.get("tool_use_id") and chamada["id"] == item["tool_use_id"]]
        if not perto and alvo is not None:
            perto = [(distancia, indice) for indice, chamada in enumerate(chamadas) if chamada["hora"]
                     and (distancia := abs(time.mktime(time.strptime(chamada["hora"], "%Y-%m-%dT%H:%M:%S")) - alvo))
                     <= folga]
        if perto:
            tipo, origem = tipo_da_tarefa(chamadas[min(perto)[1]]["entrada"])
            novo = "%s (%s)" % (tipo, origem) if origem else tipo
        else:
            novo = "sem chamada achada"
        chave = "%s -> %s" % (item.get("tipo", SEM_TIPO), novo)
        soma[chave] = soma.get(chave, 0) + 1
    return soma


def hook(stream):
    try:
        dados = stream.read()
        event = json.loads((dados.decode("utf-8", "replace") if isinstance(dados, bytes) else dados) or "{}")
        gravar(event.get("tool_name"), event.get("tool_input"), event.get("session_id", ""),
               tool_use_id=event.get("tool_use_id"), transcript_path=event.get("transcript_path"))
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
    parser.add_argument("--retroativo", action="store_true")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from stdio_utf8 import utf8_stdio
    utf8_stdio()
    if args.retroativo:
        soma, registro = retroativo(), cobertura_do_registro()
        if args.json:
            print(json.dumps({"subagentes": soma, "registro": registro}, ensure_ascii=False, indent=2))
            return 0
        print("Subagentes gravados pelo Claude:")
        if not soma:
            print("Nenhum subagente gravado em ~/.claude/projects.")
        for tipo, grupo in sorted(soma.items(), key=lambda par: -par[1]["custo_opus_usd"]):
            print("%s: %d subagentes (%d com a chamada achada), %d editaram código, %d só escreveram .md ou .html,"
                  " %d no Opus, US$ %.2f no Opus" % (tipo, grupo["total"], grupo["chamada_achada"], grupo["editou_codigo"],
                                                     grupo["escreveu_texto"], grupo["opus"], grupo["custo_opus_usd"]))
        print("Linhas de subagente do registro da sombra, com a regra de agora:")
        for chave, total in sorted(registro.items(), key=lambda par: -par[1]):
            print("%s: %d" % (chave, total))
        return 0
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
