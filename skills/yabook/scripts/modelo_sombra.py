#!/usr/bin/env python3
"""Modelo automático em sombra (#1015): a cada agente aberto, grava o tipo da tarefa, o modelo e o esforço usados
e o que a tabela teria escolhido. Não muda nada no que é aberto; ligar a escolha depende do duelo do `%96`.

Roda como hook próprio do Claude (`hooks/claude.json`, só para Agent, Task e start_session), fora do hook principal:
nunca bloqueia e não grava o texto do pedido. Só fala quando falta o card num ajudante de desenvolvimento (abaixo).

O tipo vem, nesta ordem, de token explícito (`tipo_tarefa: codigo-delimitado`) no pedido, do papel do subagente ou
da regra estrutural (#1032), que marca `leitura` com origem `estrutural` quando a chamada pede primeiro plano
(`run_in_background: false` escrito) ou o pedido traz uma das marcas de MARCAS_LEITURA. O programa nunca adivinha pelo texto livre: as marcas são tokens
combinados, numa lista fechada. Sem tipo, a linha fica `sem-tipo` e a tabela não opina.

Cada linha leva também o modelo e o esforço reais (`modelo_real`, `esforco_real`; null sem fonte, sem palpite),
quem escolheu (`escolha`: agente, pessoa, regra ou padrao), o `tool_use_id` e a `descricao` curta da chamada.

Para a conta de escolha de modelo (#1070), a abertura leva ainda `tipo_tarefa` (leitura, revisao, decisao, mecanico,
edicao ou desconhecido, por regra fixa sobre o papel e a descrição), o tamanho do pedido (`pedido_chars`,
`pedido_tokens` = chars/4), quantos caminhos e PRs ou issues ele cita, e o card ativo da conversa com o Size, que é só
informação: o card em que o ajudante trabalhou é decidido no fim dele (#1273). Só
números e categorias: o texto do pedido não sai daqui. O fim do subagente (SubagentStop, `--fim`) grava em
`modelo-sombra-fim.jsonl` os tokens e o custo, ligados à abertura pelo `tool_use_id`. Com o Tasks configurado, o fim
grava também a participação do ajudante no card (`tasks_runtime/participations.py`).

A fila dos ajudantes (`tasks_runtime/helper_queue.py`) usa os mesmos eventos: a abertura lê a linha `Card: @123` do pedido, o
`--andamento` acompanha o começo e o `--fim`, a parada.

Uso: python modelo_sombra.py [--dias 7] [--json]   soma o registro local por tipo
     python modelo_sombra.py --hook                 lê o evento PreToolUse da entrada (uso do hook)
     python modelo_sombra.py --fim                  lê o evento SubagentStop da entrada (uso do hook)
     python modelo_sombra.py --andamento            lê SubagentStart e a resposta de Agent, TaskStop e SendMessage (hook)
     python modelo_sombra.py --retroativo [--json]  aplica a mesma regra aos subagentes já gravados pelo Claude
                                                    (só leitura; mostra quantos, quantos editaram e o custo Opus)
"""
import json
import os
import re
import sys
import time
import unicodedata
from collections import deque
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
CARIMBO = re.compile(r'"timestamp":\s*"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)')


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


# Tipo para a conta do #974, que separa edição de mecânico e não usa o tamanho do código. Regra fixa: token, papel,
# marca de leitura e, por fim, a primeira palavra da lista abaixo achada na descrição. Nunca um modelo.
DESCONHECIDO = "desconhecido"
DO_TOKEN = {"codigo-delimitado": "edicao", "codigo-aberto": "edicao", "edicao": "edicao"}
# Vale a raiz que aparece primeiro na descrição, que em geral é o verbo: "Implementar validação" é edição. No empate de
# posição, a mais longa, e depois a ordem abaixo. Raiz curta que é começo de outra palavra leva o espaço do fim.
PALAVRAS = (
    ("revisao", ("revis", "review", "audit", "confer", "critic", "valid")),
    ("decisao", ("decid", "decisao", "plano", "planej", "plann", "plan ", "estrateg", "arquitet", "escolher",
                 "design")),
    ("edicao", ("implement", "corrig", "fix ", "fixes", "fixing", "fixed", "edit", "criar", "adicion", "escrev", "refator", "ajust",
                "add ", "write", "build", "construir", "migr", "atualiz", "updat", "alterar", "altera ", "mudar", "mudanc")),
    ("mecanico", ("renome", "rename", "format", "commit", "push", "rodar", "run ", "executar", "mover", "copiar",
                  "atualizar versao", "bump", "publicar")),
    ("leitura", ("busc", "procur", "ler ", "leia", "read", "mapear", "pesquis", "investig", "explor", "resum",
                 "find", "search", "fetch", "list", "achar", "encontr", "localiz", "analis", "analyz", "estud",
                 "levantar", "verificar", "check", "inspec", "entender", "how ", "como ")),
)
PALAVRA = [(tipo, re.compile(r"(?<![\w-])(%s)" % "|".join(re.escape(raiz) for raiz in raizes)))
           for tipo, raizes in PALAVRAS]


def tipo_tarefa(tool_input):
    """(tipo, origem) para a conta: origem token, papel, estrutural, descricao ou None."""
    tipo, origem = tipo_da_tarefa(tool_input)
    if origem:
        return DO_TOKEN.get(tipo, tipo), origem
    descricao = sem_acento(str(tool_input.get("description") or tool_input.get("title") or "")) + " "
    achados = [(achado.start(), -len(achado.group(1)), ordem, tipo) for ordem, (tipo, regra) in enumerate(PALAVRA)
               for achado in regra.finditer(descricao)]
    return (min(achados)[3], "descricao") if achados else (DESCONHECIDO, None)


CAMINHO = re.compile(r"(?<![\w/\\:.])(?:[A-Za-z]:[\\/]|~[\\/]|\.{1,2}[\\/]|/)?(?:[\w.@-]+[\\/])+[\w.@-]+"
                     r"|(?<![\w/\\.])[\w-]+\.(?:py|md|js|mjs|ts|tsx|json|jsonl|ya?ml|html|css|txt|toml|sh|ps1|sql|go|rs)\b")
URL = re.compile(r"https?://\S+")
REF = re.compile(r"(?:github\.com/[\w.-]+/[\w.-]+/(?:pull|issues)/|(?<![\w&])#|\b(?:pr|issue)\s+#?)(\d+)", re.I)


def medidas(texto):
    """Tamanho e citações do pedido, só em números."""
    texto = str(texto or "")
    sem_url = URL.sub(" ", texto)
    caminhos = {item.rstrip(".,;:").replace("\\", "/") for item in CAMINHO.findall(sem_url)}
    # "a/b" sem raiz, sem extensão e com uma barra só é palavra ("leitura/escrita"), não caminho
    caminhos = {item for item in caminhos if item.count("/") != 1 or item[0] in "/.~" or ":" in item
                or re.search(r"\.\w{1,5}$", item)}
    return dict(pedido_chars=len(texto), pedido_tokens=(len(texto) + 3) // 4, caminhos=len(caminhos),
                prs_issues=len(set(REF.findall(texto))))


CABECA = 4096  # bytes lidos do card: numero e size ficam no começo do frontmatter
SIZE = re.compile(r"^size:\s*(\d+)\s*$", re.M)
NUMERO = re.compile(r"^numero:\s*(\d+)\s*$", re.M)


def card_ativo(sessao):
    """(id, número, Size) do card escolhido nesta conversa no Tasks, ou três None. Lê três arquivos pequenos; a
    sugestão da máquina não conta, porque pode ser de outra conversa (#978)."""
    try:
        import hashlib
        config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
        raiz = Path((json.loads(config.read_text(encoding="utf-8")).get("tasks") or {}).get("root") or "")
        if not sessao or not raiz.name:
            return None, None, None
        estado = json.loads((raiz / "local/sessoes" / (hashlib.sha256(sessao.encode()).hexdigest() + ".json"))
                            .read_text(encoding="utf-8"))
        ativa = None if estado.get("sem_tarefa") else estado.get("ativa")
        if not ativa or not re.fullmatch(r"[\w.-]+", str(ativa)):
            return None, None, None
        with open(raiz / "tarefas" / (str(ativa) + ".md"), "rb") as stream:
            cabeca = stream.read(CABECA).decode("utf-8", "replace")
    except (OSError, ValueError, AttributeError, TypeError):
        return None, None, None
    numero, size = NUMERO.search(cabeca), SIZE.search(cabeca)
    return ativa, (int(numero.group(1)) if numero else None), (int(size.group(1)) if size else None)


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


def linha(tool_name, tool_input, sessao="", tool_use_id=None, transcript_path=None, agente=None):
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
                descricao=rotulo, **conta(forma, tool_input, sessao, agente))


def conta(forma, tool_input, sessao, agente=None):
    """Campos da conta de escolha de modelo (#1070): tipo, tamanho, citações e card. Só para subagente."""
    if forma != "subagente":
        return {}
    tipo, origem = tipo_tarefa(tool_input)
    tarefa, card, size = card_ativo(sessao)
    return dict(tipo_tarefa=tipo, origem_tipo_tarefa=origem, agente_pai=agente or None,
                modelo_pedido=tool_input.get("model") or None, esforco_pedido=tool_input.get("effort") or None,
                **medidas(tool_input.get("prompt")), tarefa=tarefa, card=card, size=size)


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


def gravar(tool_name, tool_input, sessao="", path=None, tool_use_id=None, transcript_path=None, agente=None):
    """Grava em sombra; nunca levanta erro."""
    try:
        if not (item := linha(tool_name, tool_input, sessao, tool_use_id, transcript_path, agente)):
            return None
        return _anexar(Path(path or registro_path()), item)
    except Exception:  # medição nunca interfere na abertura
        return None


def _anexar(path, item):
    """Uma linha inteira por vez, com a trava entre processos em volta da rotação e da escrita: no Windows, dois
    hooks ao mesmo tempo perdiam e misturavam linhas."""
    if (pasta := str(Path(__file__).resolve().parent)) not in sys.path:
        sys.path.insert(0, pasta)
    from memory_runtime.file_lock import file_lock
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a+b") as trava, file_lock(trava, timeout=1):
        if path.exists() and path.stat().st_size > LIMITE:
            path.replace(path.with_suffix(".jsonl.1"))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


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
    from tasks_runtime import accounts  # a única tabela de preços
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
                usos[mensagem["id"]] = mensagem
            for parte in mensagem.get("content") or []:
                if isinstance(parte, dict) and parte.get("type") == "tool_use" and parte.get("name") in EDITORES:
                    caminho = str((parte.get("input") or {}).get("file_path") or "")
                    if caminho and not TEMPORARIO.search(caminho):
                        sufixos.add(Path(caminho).suffix.lower())
    chamada = (chamadas or {}).get(meta.get("toolUseId"))
    entrada = chamada if isinstance(chamada, dict) else {
        "subagent_type": meta.get("agentType") or "", "description": meta.get("description") or "", "prompt": pedido or ""}
    tipo, origem = tipo_da_tarefa(entrada)
    custo = sum(map(accounts.cost, usos.values()))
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


TRANSCRICAO_MAX = 100_000_000  # bytes, lidos em até 2 s; acima disso o fim fica sem tokens e a conta usa o --retroativo


def fim_path():
    return registro_path().with_name("modelo-sombra-fim.jsonl")


def ficha(transcricao):
    """O .meta.json que o Claude grava ao lado do registro do ajudante; {} sem ele."""
    try:
        dados = json.loads(transcricao.with_name(transcricao.name[:-len(".jsonl")] + ".meta.json")
                           .read_text(encoding="utf-8")) if transcricao.name.endswith(".jsonl") else {}
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def como_terminou(item, parou=False):
    """ok, falhou ou interrompido pela última mensagem do ajudante; None quando ela não diz com certeza.
    `parou`: o evento de fim já confirmou a parada, então a entrega (SubagentHandback) vale antes da resposta dela."""
    mensagem = item.get("message") if isinstance(item.get("message"), dict) else {}
    partes = mensagem.get("content")
    partes = [parte for parte in partes if isinstance(parte, dict)] if isinstance(partes, list) else []
    if item.get("type") == "assistant":
        if item.get("isApiErrorMessage"):
            return "falhou"
        entregou = parou and any(parte.get("name") == "SubagentHandback" for parte in partes)
        return "ok" if entregou or mensagem.get("stop_reason") == "end_turn" else None
    if _texto_do_pedido(mensagem.get("content")).startswith("[Request interrupted"):
        return "interrompido"
    return "ok" if item.get("toolEndsTurn") and not any(parte.get("is_error") for parte in partes) else None


def medir(transcricao, dados, parou=False):
    """Modelo, esforço, tokens, custo, começo e como terminou, do registro do ajudante e da ficha dele. Sem texto."""
    from datetime import datetime
    item = dict(modelo=familia(dados.get("model")) if dados.get("model") else None, modelo_completo=dados.get("model"),
                esforco=None, respostas=None, entrada=None, saida=None, cache_leitura=None, cache_escrita=None,
                custo_usd=None, transcricao_grande=False, comeco=None, como_terminou=None, leitura_falhou=True,
                lido=datetime.now().astimezone().isoformat(timespec="milliseconds"),  # antes de ler: de duas leituras, vale a última
                titulo=dados.get("description"), pasta=None, turnos=[])  # do card (#1273): texto só na memória, nunca no registro
    try:  # caminho vazio ou que não é arquivo: a linha sai com os campos nulos
        grande = transcricao.stat().st_size > TRANSCRICAO_MAX if transcricao.is_file() else None
    except OSError:
        grande = None
    item.update(transcricao_grande=bool(grande), leitura_falhou=not grande)  # grande demais não é falha: reler não resolve
    if grande is False:
        try:
            item.update(_ler(transcricao, parou), leitura_falhou=False)
        except (OSError, ValueError, TypeError, AttributeError):  # registro ilegível: o ajudante continua, sem os números
            pass
    return item


CONTAGENS = dict(entrada="input_tokens", saida="output_tokens", cache_leitura="cache_read_input_tokens",
                 cache_escrita="cache_creation_input_tokens")


def _contar(mensagens):
    """Respostas, tokens por tipo e modelo dessas mensagens; as de uso em formato inesperado ficam de fora."""
    from tasks_runtime import tokens
    soma, lidas = dict.fromkeys(CONTAGENS), []  # tipo que nenhuma resposta trouxe fica None, não zero
    for mensagem in mensagens:
        try:
            achados = {campo: sum(valores) for campo, chave in CONTAGENS.items()
                       if (valores := [parte[chave] for parte in tokens.parts(mensagem["usage"]) if parte.get(chave) is not None])}
        except (AttributeError, TypeError):
            continue
        lidas.append(mensagem)
        for campo, valor in achados.items():
            soma[campo] = (soma[campo] or 0) + valor
    modelos = [m["model"] for m in lidas if familia(m.get("model")) in MODELOS]
    return dict(soma, respostas=len(lidas), modelo_completo=modelos[-1] if modelos else None), lidas


def _ler(transcricao, parou):
    """O que `medir` tira da transcrição, no total e por turno."""
    from tasks_runtime import accounts, helper_card  # a única tabela de preços; só aqui, fora da abertura
    item, mensagens, esforco, cauda = dict(comeco=None), {}, {}, deque(maxlen=20)
    turnos, dono = helper_card.Turns(como_terminou), {}  # a resposta é do turno em que começou, mesmo que venha em partes
    with transcricao.open(encoding="utf-8", errors="replace") as stream:
        for texto in stream:
            if not item["comeco"] and (achado := CARIMBO.search(texto)):
                item["comeco"] = achado.group(1) + "+00:00"
            resposta = '"assistant"' in texto
            if not resposta and '"user"' not in texto:
                continue
            cauda.append(texto)
            if not resposta and not turnos.wants(texto):
                turnos.skipped()
                continue
            try:
                linha_ = json.loads(texto)
                mensagem = linha_["message"]
            except (ValueError, KeyError, TypeError):
                continue
            turnos.feed(linha_)
            if linha_.get("type") == "assistant" and isinstance(mensagem, dict) and mensagem.get("usage"):
                chave, atual = str(mensagem.get("id") or len(mensagens)), len(turnos.all)
                mensagens[chave] = mensagem
                dono.setdefault(chave, atual)
                esforco[atual] = linha_.get("effort") or esforco.get(atual) or esforco.get(atual - 1)
    for texto in reversed(cauda):
        try:
            linha_ = json.loads(texto)
        except ValueError:
            break  # linha ainda sendo escrita: o fim não é certo
        if isinstance(linha_, dict) and linha_.get("type") in ("user", "assistant"):
            item["como_terminou"] = como_terminou(linha_, parou)
            break
    por_turno, custo = {}, 0
    for chave, mensagem in mensagens.items():
        por_turno.setdefault(dono[chave], []).append(mensagem)
    for turno in turnos.all:
        contado, lidas = _contar(por_turno.get(turno["turno"], ()))
        turno.update(contado, esforco=esforco.get(turno["turno"]))
        for mensagem in lidas:
            try:
                custo += accounts.cost(mensagem)
            except (AttributeError, TypeError):
                continue
    # o total é a soma dos turnos: não há como um divergir do outro
    soma = {campo: sum(valores) if (valores := [turno[campo] for turno in turnos.all if turno[campo] is not None]) else None
            for campo in (*CONTAGENS, "respostas")}
    modelo = next((turno["modelo_completo"] for turno in reversed(turnos.all) if turno["modelo_completo"]), None)
    turnos.all[-1]["como_terminou"] = item.get("como_terminou")
    item.update(soma, custo_usd=round(custo, 4), esforco=esforco.get(max(esforco, default=0)), pasta=turnos.folder, turnos=turnos.all)
    if modelo:
        item.update(modelo=familia(modelo), modelo_completo=modelo)
    return item


def fim(event, path=None):
    """Linha do fim do subagente (SubagentStop): agent_id, o `tool_use_id` da abertura (do .meta.json que o Claude
    grava ao lado da transcrição), o modelo e os tokens e o custo somados das respostas. Sem texto. O SubagentStop não
    traz tokens: eles saem da transcrição do subagente, só até TRANSCRICAO_MAX. Depois, a participação no Tasks."""
    transcricao = Path(str(event.get("agent_transcript_path") or "")).expanduser()
    dados = ficha(transcricao)
    medido = medir(transcricao, dados, parou=True)
    try:
        return _anexar(Path(path or fim_path()), dict(
            ts=time.strftime("%Y-%m-%dT%H:%M:%S"), sessao=event.get("session_id", ""), agent_id=event.get("agent_id"),
            agent_type=event.get("agent_type"), tool_use_id=dados.get("toolUseId"),
            **{campo: medido[campo] for campo in ("modelo", "esforco", "respostas", "entrada", "saida", "cache_leitura",
                                                  "cache_escrita", "custo_usd", "transcricao_grande")}))
    finally:  # o registro local preso por outro processo não perde a participação
        try:
            participacao(event, transcricao, dados, medido)
        finally:
            parada(event, dados, medido)


def parada(event, dados, medido):
    """O ajudante parou: a fila confere os PRs que ele criou e o card dele."""
    store, tasks = quadro()
    if not store:
        return
    from tasks_runtime import helper_queue
    registro = helper_queue.of_event(store, event)
    if not registro:
        return
    prs = list(dict.fromkeys(url for turno in medido["turnos"] for url in turno["prs"]))
    if helper_queue.stopped(store, tasks, registro["chamada"], medido["lido"], prs, agent=event.get("agent_id"),
                            recording=helper_queue.transcript(event, event.get("agent_id"))):
        agendar(tasks)


def participacao(event, transcricao, dados, medido):
    """Grava o ajudante no card em que ele trabalhou, um por turno (`tasks_runtime/helper_card.py`). Sem o Tasks, ou sem o
    `tool_use_id` que o liga à abertura, não faz nada."""
    store, tasks = quadro()
    if not dados.get("toolUseId") or not store:
        return
    from tasks_runtime import participations
    aberta = aberturas(dados["toolUseId"]).get(dados["toolUseId"], {})
    participations.record(store, tasks.get("machine"), participations.build_turns(
        store, dados["toolUseId"], event.get("session_id"), event.get("agent_type") or dados.get("agentType"),
        chamada_do_pai(transcricao, dados, aberta), aberta, medido, end=medido["lido"]))


def config_path():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()


def pasta_do_quadro():
    """(pasta da base do Tasks, configuração dela); (None, {}) sem o Tasks neste PC."""
    config = config_path()
    if not config.is_file():
        return None, {}
    tasks = json.loads(config.read_text(encoding="utf-8-sig")).get("tasks") or {}
    if not tasks.get("root") or not Path(tasks["root"], "quadro.yml").is_file():
        return None, tasks
    if (pasta := str(Path(__file__).resolve().parent)) not in sys.path:
        sys.path.insert(0, pasta)
    return Path(tasks["root"]).expanduser().resolve(), tasks


def quadro():
    """(base do Tasks aberta, configuração dela)."""
    root, tasks = pasta_do_quadro()
    if not root:
        return None, tasks
    from tasks_runtime.store import TaskStore
    return TaskStore(root, tasks.get("terms")), tasks


def agendar(tasks):
    """O card mudou fora do turno: vai para a outra máquina na próxima sincronização."""
    from tasks_runtime import sync_worker
    sync_worker.schedule(tasks, config_path())


def pedido_do_card(event):
    """Aviso a quem pediu desenvolvimento sem card, ou ''. Guarda o pedido para a fila."""
    if event.get("tool_name") not in ("Agent", "Task") or not event.get("tool_use_id"):
        return ""
    # A conversa espera este hook: só a pasta, sem importar o Tasks inteiro. Na suíte, a trava da base real vem com ele.
    root = quadro()[0] and pasta_do_quadro()[0] if os.environ.get("YABOOK_TESTE_BASE_REAL") else pasta_do_quadro()[0]
    if not root:
        return ""
    from types import SimpleNamespace
    from tasks_runtime import helper_request
    achado = TOKEN.search(sem_acento(str((event.get("tool_input") or {}).get("prompt") or "")))
    return helper_request.asked(SimpleNamespace(root=root), event, achado and achado.group(1))


def hook_andamento(stream):
    try:
        from datetime import datetime
        momento = datetime.now().astimezone().isoformat(timespec="milliseconds")  # antes de tudo: a ordem é a dos eventos
        event = json.loads(stream.read().decode("utf-8", "replace") or "{}")
        store, tasks = quadro()
        if store:
            from tasks_runtime import helper_queue
            if helper_queue.changed(store, tasks, event, momento):
                agendar(tasks)
    except Exception:  # nunca atrapalha o ajudante; o que não foi aplicado fica no registro dele
        pass
    return 0


def aberturas(so=""):
    """{tool_use_id: linha} dos subagentes abertos no registro desta máquina; `so` limita a um."""
    achadas, path = {}, registro_path()
    for arquivo in (path.with_suffix(".jsonl.1"), path):
        # split: splitlines também quebra em U+2028 e U+0085, que a descrição pode ter
        for texto in (arquivo.read_text(encoding="utf-8").split("\n") if arquivo.exists() else []):
            if so not in texto:
                continue
            try:
                item = json.loads(texto)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("forma") == "subagente" and item.get("tool_use_id"):
                achadas[item["tool_use_id"]] = item
    return achadas


def registro_do_ajudante(projetos, sessao, tool_use_id):
    """Transcrição do ajudante aberto por essa chamada, ou None."""
    for pasta in projetos if re.fullmatch(r"[\w-]+", str(sessao or "")) else ():
        for arquivo in pasta.glob("*/%s/subagents/agent-*.jsonl" % sessao):
            if ficha(arquivo).get("toolUseId") == tool_use_id:
                return arquivo
    return None


def chamada_do_pai(transcricao, dados, aberta):
    """`tool_use_id` do ajudante que abriu este; None quando foi a conversa."""
    pai = dados.get("parentAgentId") or aberta.get("agente_pai")
    return ficha(transcricao.with_name("agent-%s.jsonl" % pai)).get("toolUseId") if pai else None


def avisar_tamanho(event):
    """Ajudante com contexto grande demais para reaproveitar (#1267); desligado, só lê a configuração."""
    try:
        import contexto_aviso
        config = registro_path().with_name("config.json")
        cfg = json.loads(config.read_text(encoding="utf-8"))
        if contexto_aviso.limites(cfg):
            transcricao = Path(str(event.get("agent_transcript_path") or "")).expanduser()
            dados = ficha(transcricao)
            card = lambda: aberturas(dados["toolUseId"]).get(dados["toolUseId"], {}).get("card")
            contexto_aviso.ajudante_parou(event, dados, cfg, config.with_name("contexto"), card)
    except Exception:  # o aviso não impede o registro do fim
        pass


def hook_fim(stream):
    try:
        dados = stream.read()
        event = json.loads((dados.decode("utf-8", "replace") if isinstance(dados, bytes) else dados) or "{}")
        avisar_tamanho(event)  # antes da conta, que lê a gravação inteira: quem abriu pode responder logo
        fim(event)
    except Exception:  # o fim nunca falha o subagente
        pass
    return 0


def hook(stream):
    try:
        dados = stream.read()
        event = json.loads((dados.decode("utf-8", "replace") if isinstance(dados, bytes) else dados) or "{}")
        gravar(event.get("tool_name"), event.get("tool_input"), event.get("session_id", ""),
               tool_use_id=event.get("tool_use_id"), transcript_path=event.get("transcript_path"),
               agente=event.get("agent_id"))
        if aviso := pedido_do_card(event):
            saida = dict(hookSpecificOutput=dict(hookEventName="PreToolUse", additionalContext=aviso))
            print(json.dumps(saida))  # sem acento cru: a saída do Windows não é UTF-8
    except Exception:  # o hook nunca falha a ferramenta
        pass
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--hook"]:  # antes do argparse: o hook roda a cada abertura de agente
        return hook(sys.stdin.buffer)
    if argv == ["--andamento"]:
        return hook_andamento(sys.stdin.buffer)
    if argv == ["--fim"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        return hook_fim(sys.stdin.buffer)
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
