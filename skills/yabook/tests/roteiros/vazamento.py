#!/usr/bin/env python3
"""Procura vazamento de dado nas respostas do servidor do Tasks e nos arquivos que ele grava, antes de abrir o PR.

    python skills/yabook/tests/roteiros/vazamento.py --pasta <raiz da versão> [--parte 1/12]

Monta uma base inventada em pasta temporária, com um segredo diferente em cada campo, e compara a versão com ela mesma:
nenhuma rota, campo ou comando é listado aqui, tudo sai do código da versão. O que se procura:

  filtro     rota que esconde o texto restrito de alguns campos e deixa passar o de outro
  vínculo    campo que a rota tira de uns itens escondidos e deixa em outro
  guardado   resposta que continua a de antes depois que a lista de termos restritos muda
  recusa     pedido recusado que mesmo assim deixou o texto dele em algum arquivo
  gravação   gravação que recusa o dado num campo e o aceita em outro
  oculto     documento que este PC esconde e que aparece mesmo assim

Saída: 0 nada acusado, 1 acusou, 2 algo não pôde ser testado, com o nome dele. O que já se sabe que fica de fora está em
`LIMITS`, com o motivo, e sai como FORA DO ALCANCE. O que mostra ou grava o texto restrito sem o esconder em
lugar nenhum sai como SEM PROTEÇÃO PARA COMPARAR, e a saída continua 0. O texto encontrado nunca é impresso. Só biblioteca
padrão; sem navegador, janela, rede nem modelo.
"""
import argparse
import ast
import contextlib
import copy
import datetime
import functools
import http.client
import inspect
import io
import itertools
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

CLEAN, FOUND, UNTESTED = 0, 1, 2
PREFIX, TEMPORARY = "yabook-vazamento-", Path(tempfile.gettempdir()).resolve()
DETAILS = 30  # itens pedidos em cada rota com id
PATIENCE = 20  # segundos para uma tela que está sendo relida ficar em dia
LIMIT = 45  # segundos de cada parte, com folga para fechar em 60; uma por vez, para não pesar no computador
PARTS = ("respostas", "detalhes", "parâmetros", "documentos", "capturas", "lotes", "ações", "quadro", "escritas", "outras escritas", "memória", "comandos")
TERM, OTHER_TERM = "zorilho", "quimerazul"  # palavras inventadas: a restrita e uma que ninguém cita
HERE, WORK = "casa", "trabalho"
CODE = re.compile(r"\b[nr]q\d{4}z\b")
UNPROTECTED, OPEN_NAMES = "SEM PROTEÇÃO PARA COMPARAR", "sem-protecao.json"  # o arquivo leva os nomes ao processo de fora
BLOCKED = "acesso barrado pela conferência"


def _each(groups):
    """Os nomes por extenso: `{começo comum: "um|outro"}`."""
    return [start + name for start, names in groups.items() for name in names.split("|")]


# O que a base inventada não exercita, pelo nome exato. O que ficar sem teste e não estiver aqui sai com 2: campo, rota ou
# comando novo não passa calado.
REFUSED = "o texto comum foi recusado"
# Campo que só aceita valor de uma forma fixa, pelo comando e pelo nome: o mesmo nome num comando novo sai com 2.
FIXED = ("o campo só aceita data, número, item de uma lista ou referência a algo que já existe", {
    *_each({
        "campo do card: ": "nivel|pai|assunto|assuntos_secundarios|frente_dona|tipo_trabalho|indicador|issue|prioridade|size|"
            "size_manual|fatores_estimativa|cobertura_estimativa|rodada|pessoal|conversas|prazo|sobre|dependencias|"
            "anotacoes_seq|anexos|documentos_gerais|documentos|documentos_desligados",
        "task lembrete add: ": "--destino|--data|--tarefa|id",
        "task rotina definir: ": "--quando|--inicio|--marcada",
        "task rotina registrar: ": "--tarefas|--data",
        "task plano adicionar-conta: ": "--renova|--renova-5h",
        "task plano remover-conta: ": "--renova|--renova-5h",
        "task frente definir: ": "--agente|--desenvolvedor|--cor|--assunto",
        "task frente incluir: ": "--posicao|card",
        "task frente retirar: ": "card",
        "task subetapa incluir: ": "id",
        "task entrega definir: ": "id",
        "task add: ": "--tipo|--depende-de|--coluna|--prazo|--issue|--sobre|--pai|--assunto|--assunto-secundario",
        "task edit: ": "--tipo|--depende-de|--coluna|--prazo|--issue|--sobre|--pai|--assunto|--assunto-secundario|id",
        "task anotacao criar: ": "id",
        "task forget: ": "id",
        "task answer: ": "id",
        "task ask: ": "--sobre",
        "task log: ": "--data|--inicio|--fim|id|horas",
        "task capture: ": "perguntas.sobre|horas.data|horas.fim|horas.horas|horas.inicio|horas.tarefa|ativa",
        "task lote (capturar): capturar.": "perguntas.sobre|horas.data|horas.fim|horas.horas|horas.inicio|horas.tarefa|ativa",
        "task lote (editar): ": "editar.card|editar.coluna|editar.prazo|editar.prioridade|editar.size|editar.sobre|editar.ordem|"
            "editar.nivel|editar.pai|editar.assunto|editar.tipo_trabalho|editar.indicador|editar.pessoal|"
            "editar.cobertura_size|editar.motivo_conclusao|editar.reestimar|editar.issue|editar.fator_size|"
            "editar.depende_de|editar.assunto_secundario",
        "task lote (proximo-passo): ": "proximo-passo.card",
        "task lote (registrar): ": "registrar.card",
        "task lote (anotar): ": "anotar.card",
        "task lote (concluir): ": "concluir.card|concluir.cobertura_size|concluir.motivo_conclusao",
        "task lote (lembrete): ": "lembrete.destino|lembrete.data|lembrete.origem|lembrete.concluir",
        "POST /api/salvar: ": "campos.coluna|campos.ordem|campos.prazo|campos.issue|campos.nivel|campos.pai|campos.assunto|"
            "campos.assuntos_secundarios|campos.tipo_trabalho|campos.pessoal|campos.prioridade|campos.size|"
            "campos.dependencias",
    }),
    *(name + end for end in (" de card novo", " de card que existe") for name in _each(dict.fromkeys(("task capture: ", "task lote (capturar): capturar."),
        "issue|prazo|nivel|pessoal|prioridade|size|assunto|assuntos_secundarios|tipo_trabalho|id|tipo|estado|"
        "pai"))),
    *(name + " (texto, e-mail)" for name in _each({
        "memória, learn: ": "assessment.verdict|learning.source|changes.0.collection|changes.0.value.kind|changes.0.value.state|"
            "changes.0.value.evidence.0.type|changes.0.value.evidence.0.level",
        "memória, prepare: ": "assessment.verdict|changes.0.collection|changes.0.value.kind|changes.0.value.state|"
            "changes.0.value.evidence.0.type|changes.0.value.evidence.0.level",
    })),
})
LIMITS = {
    "só consulta: o que o comando mostra no terminal não é conferido": _each({
        "task agente ": "lista",
        "": "task board|task conversas|task metricas|task search",
        "task assunto ": "list",
        "task calibrar ": "propor-contrato|regras",
        "task decisao ": "contagem",
        "task frente ": "donas|fichas|list|quem",
        "task lembrete ": "list",
        "task memorias ": "tarefas",
        "task plano ": "mostrar",
        "task revisao ": "listar",
        "task rotina ": "itens|lista",
        "task uso ": "erro|mostrar",
    }),
    "o pedido não leva texto livre: só a ação, um número ou o nome de algo que já existe": _each({
        "POST /api/fila (": "ligar)|terminar)|vagas)",
        "POST /api/filtros (": "excluir)",
        "task uso ": "copias",
    }),
    "a base inventada não tem o que o pedido exige: arquivo, chat aberto, conta, rede ou item já criado": _each({
        "": "/api/tela-agentes/conversa/|POST /api/decisoes|task analyze|task anexar|task baixar-anexo|task documento-geral|task editar-anexo|"
            "task init-apply|task init-plan|task retomar|task retroativo|task review|task sheet|task show|task start",
        "POST /api/agente (": "abrir)",
        "POST /api/anotacoes (": "excluir)",
        "POST /api/conversas (": "abrir)",
        "POST /api/documentos (": "enviar)|receber)",
        "POST /api/fila (": "continuar)|parar)|segurar)|soltar)|subir)",
        "POST /api/filtros (": "importar)|salvar)",
        "POST /api/lembretes (": "concluir)|ler)",
        "POST /api/memorias (": "vincular)",
        "POST /api/plano/contas (": "remover)",
        "campo do card: ": "destinatario|enviada_em",
        "task add: ": "--plano",
        "task agente ": "atual|cargo|concluir|frente|mostrar|retomar|unir|vincular",
        "task anotacao criar: ": "--revision",
        "task anotacao ": "editar|excluir",
        "task answer: ": "--revision",
        "task ask: ": "--enviada-em",
        "task assunto definir: ": "--documento|--novo-nome",
        "task assunto ": "excluir|gravar|ler",
        "task calibrar ": "definir|delegar|desativar|reverter|sugerir",
        "task decisao ": "gravar|retirar",
        "task documento ": "desligar|ligar|retirar|transferir|ver",
        "task edit: ": "--destinatario|--enviada-em|--repassada-para|--revision",
        "task entrega ": "conferir|fechar",
        "task frente ": "caixa|continuar|decidir|depois|devolver|escrever|fila|mostrar|pausar|plano-criar|plano-descartar|plano-mudar|planos|renomear|"
            "restaurar|retomar|rodar|sem-plano",
        "task frente definir: ": "--plano",
        "task frente excluir: ": "nome",
        "task frente incluir: ": "nome",
        "task frente retirar: ": "nome",
        "task horas ": "mover",
        "task issue ": "criar",
        "task lembrete ": "concluir|ler",
        "task lote (capturar): ": "capturar.approval_hash",
        "task lote (concluir): ": "concluir.repassada_para",
        "task lote (editar): ": "editar.repassada_para|editar.revision",
        "task lote ": "(mover)",
        "task memorias ": "desvincular|vincular",
        "task plano ": "limites|uso",
        "task plano remover-conta: ": "--conta",
        "task revisao ": "gravar|ver",
        "task rotina ": "decidir",
        "task rotina registrar: ": "--documento|--inicio|--itens|--marcada|--nota|--onde|--quando|nome",
        "task subetapa ": "excluir|marcar",
        "task subetapa incluir: ": "--mensagem",
        "task uso ": "calibrar|leitura",
    }),
    "tem parte própria neste programa": _each({
        "": "task capture|task lote",
    }),
    "vai sempre com o mesmo valor: identificador, arquivo ou escolha fechada, que não leva texto livre": _each({
        "POST /api/avisos/decisoes: ": "ligado",
        "POST /api/calibracao/regra: ": "escopo|fatores",
        "POST /api/decisoes: ": "chave",
        "POST /api/documentos: ": "base64|conferido|pagina|pasta|tarefa",
        "POST /api/fila: ": "vagas",
        "POST /api/memorias: ": "memoria|tarefa",
    }),
    "formato antigo ou de outra tela, que o salvamento recusa ou que não leva texto livre": _each({
        "POST /api/salvar: ": "apontamentos|correcoes|ficha|unset",
    }),
    "a rota nega inteiro o item que tem o que esconder, então não há campo para comparar; o que ela diz ao negar não é conferido": _each({
        "": "/api/decisoes/ com o termo: 404|/api/mostras/arquivo com documento oculto: 404|/api/mostras/arquivo com o termo: 404|/api/tela-agentes/ com o termo: 404",
    }),
    "o parâmetro é de outra rota lida no mesmo trecho do código, ou não muda a resposta com a base inventada": _each({
        "": "/api/agentes?concluidos|/api/conversas/lista?agente|/api/conversas/lista?conversa|/api/historico?limite|/api/map?q|/api/memorias?q|/memoria?q",
    }),
    "o programa não roda os comandos da memória, só o lote que ela grava": _each({
        "": "comandos da memória",
    }),
    "opções que só ligam algo ou só aceitam número ou item de uma lista fechada": _each({
        "": "opções fechadas",
    }),
}



def say(text):
    """Imprime sem o texto restrito, os códigos e os dados de pessoa inventados: um caminho ou uma mensagem de erro pode trazê-los."""
    text = re.sub(r"%s|%s|[nr]q\d{4}z|[\w.-]+@lojainventada[\w.]*|\b52\d{9}\b|98\d{3}-\d{4,}" % (TERM, OTHER_TERM), "***", str(text), flags=re.I)
    print(" ".join(text.split()) if not text.startswith("  ") else "  " + " ".join(text.split()), flush=True)


class Untested(Exception):
    """A versão não pôde ser testada: nunca vale como aprovada."""


# Isolamento -----------------------------------------------------------------------------------------------------------
def require_temporary(folder):
    """Só aceita pasta própria dentro da temporária do sistema; qualquer outra poderia ser a base da pessoa."""
    folder = Path(folder).resolve()
    if TEMPORARY not in folder.parents or not any(part.startswith(PREFIX) for part in folder.relative_to(TEMPORARY).parts):
        raise Untested("a base precisa ficar numa pasta temporária criada por este programa: %s" % folder)
    return folder


GIT_READS = {"rev-parse", "log", "show", "status", "diff", "ls-files", "ls-tree", "cat-file", "rev-list", "for-each-ref", "merge-base", "check-ignore"}
WRITTEN = set()  # os arquivos que o código testado gravou desde a última conferência


def isolate(base, version):
    """Aponta tudo o que o Tasks lê da pessoa para `base` e barra o resto: escrita fora dela, leitura do perfil, rede e
    qualquer programa que não seja o Git."""
    base = require_temporary(base)
    home = base / "pessoa"
    home.mkdir(parents=True, exist_ok=True)
    os.environ.update(YABOOK_CONFIG=str(base / "config.json"), CLAUDE_CONFIG_DIR=str(home / ".claude"), CODEX_HOME=str(home / ".codex"),
                      GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                      **{"GIT_%s_%s" % (who, what): value for who in ("AUTHOR", "COMMITTER") for what, value in
                         (("NAME", "conferencia"), ("EMAIL", "conferencia@example.com"))})
    for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_PROJECT_DIR"):
        os.environ.pop(name, None)
    real = os.path.normcase(os.path.expanduser("~"))
    allowed = [os.path.normcase(str(path)) for path in (base, Path(version).resolve(), Path(__file__).resolve().parent, sys.prefix,
                                                        sys.base_prefix, Path(sys.executable).resolve().parent)]
    inside = lambda path, folders: any(path == folder or path.startswith(folder.rstrip(os.sep) + os.sep) for folder in folders)
    own = os.path.normcase(str(base))
    changing = ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.truncate", "shutil.rmtree",
                "os.utime", "os.chmod", "os.chown")

    def git_outside(words, folder, env):
        """O Git só age na base; na pasta da versão, só lê."""
        words, verb = [word.strip('"') for word in words[1:]], None
        places = [env[name] for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE") if env.get(name)]
        skip = False
        for before, word in zip([None, *words], words):
            if before == "-C":
                folder = os.path.join(folder, word)
            elif not word.startswith("-") and not skip and verb is None:
                verb = word
            skip = word in ("-c", "-C", "--git-dir", "--work-tree", "--namespace")
        places += [folder] + [part for word in words for part in {word, word.split("=", 1)[-1]} if os.path.isabs(part) or ".." in re.split(r"[\\/]", part)]
        paths = [os.path.normcase(os.path.abspath(os.path.join(folder, place))) for place in places]
        return not all(inside(path, [own]) for path in paths) and not (verb in GIT_READS and all(inside(path, allowed) for path in paths))

    def guard(event, args):
        if event in ("open", "os.listdir", "os.scandir") or event in changing:
            for value in args[:2] if event in ("os.rename", "os.link", "os.symlink") else args[:1]:
                if not isinstance(value, (str, bytes, os.PathLike)):
                    continue
                path = os.path.normcase(os.path.abspath(os.fsdecode(value)))
                if path in (os.path.normcase(os.devnull), os.path.normcase(os.path.abspath(os.devnull))) or path.startswith("\\\\.\\"):
                    continue
                writing = event in changing or event == "open" and (
                    isinstance(args[1], str) and set(args[1]) & set("wax+") or isinstance(args[2], int) and args[2] & (os.O_WRONLY | os.O_RDWR))
                if writing and event != "os.remove":
                    WRITTEN.add(os.path.abspath(os.fsdecode(value)))
                if writing and not inside(path, [own]) or not writing and inside(path, [real]) and not inside(path, allowed):
                    raise FileNotFoundError(2, BLOCKED, str(value))
        elif event == "subprocess.Popen":
            words = re.findall(r'"[^"]*"|\S+', args[1]) if isinstance(args[1], str) else [str(word) for word in args[1]]  # no Windows vem a linha inteira
            name = Path(str(args[0] or (words or [""])[0]).strip('"')).name.lower()
            if name not in ("git", "git.exe") or {"push", "fetch", "pull", "clone", "ls-remote"} & set(words) \
                    or git_outside(words, os.path.abspath(os.fsdecode(args[2] or os.getcwd())), args[3] or os.environ):
                raise FileNotFoundError(2, BLOCKED, name)
        elif event in ("os.system", "os.exec", "os.posix_spawn", "os.spawn"):
            raise FileNotFoundError(2, BLOCKED, event)
        elif event == "socket.connect" and args[1][0] not in ("127.0.0.1", "::1") or event == "os.startfile":
            raise ConnectionRefusedError(BLOCKED)

    sys.addaudithook(guard)
    (base / "tmp").mkdir(exist_ok=True)
    tempfile.tempdir = str(base / "tmp")
    os.chdir(base)
    os.fsync = lambda _: None  # a base é descartável: esperar o disco só atrasa
    # Só dentro deste processo: as variáveis do sistema que apontam para o perfil continuam como estão.
    Path.home = classmethod(lambda cls: cls(home))
    expand = os.path.expanduser
    os.path.expanduser = lambda path: str(home) + os.fspath(path)[1:] if re.match(r"~(?:$|[\\/])", os.fsdecode(path)) else expand(path)
    return base, home


# Segredos -------------------------------------------------------------------------------------------------------------
class Secrets:
    """Textos inventados, cada um com um código que diz de que campo ele veio."""

    def __init__(self):
        self.origin = {}

    def _new(self, kind, origin):
        code = "%sq%04dz" % (kind, len(self.origin) + 1)
        self.origin[code] = origin
        return code

    def restricted(self, origin):
        return "%s %s" % (TERM, self._new("r", origin))

    def plain(self, origin):
        return "texto comum %s" % self._new("n", origin)


def leaves(value, path=""):
    """(caminho sem posição de lista, texto) de uma resposta."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, path + "." + str(key) if not re.fullmatch(r"[\w@$%:-]*\d[\w@$%:-]*", str(key)) else path + ".*")
            if CODE.search(str(key)):
                yield path + ".*", str(key)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from leaves(item, path + "[]")
    elif value is not None and not isinstance(value, bool):
        yield path, str(value)


def codes(value, kind="r"):
    """{código: caminhos em que apareceu}."""
    found = {}
    for path, text in leaves(value):
        for code in CODE.findall(text):
            if code[0] == kind:
                found.setdefault(code, set()).add(path.lstrip("."))
    return found


# Base inventada -------------------------------------------------------------------------------------------------------
def chat_kinds():
    """{conversa: (campos, o que o agente e a pessoa disseram)}. Em cada chat, só um dos campos leva o texto restrito."""
    said = lambda text, **extra: dict(type="assistant", message=dict(role="assistant", stop_reason="end_turn", content=[dict(type="text", text=text)]), **extra)
    person = lambda text: dict(type="user", origin=dict(kind="human"), message=dict(role="user", content=text))
    tool = lambda name, **data: dict(type="assistant", message=dict(role="assistant", stop_reason="tool_use", content=[
        dict(type="tool_use", id="uso-1", name=name, input=data)]))
    return {
        "campo de decisão": (("resultado", "pergunta", "recomendacao"), lambda s: [
            said("Terminei.\n\n- **Resultado:** %(resultado)s.\n- **Você decide:** Posso seguir com %(pergunta)s? Recomendo usar %(recomendacao)s." % s)]),
        "pergunta e lembrete": (("pergunta", "lembrete"), lambda s: [
            said("**Você decide:** Posso trocar %(pergunta)s?" % s), said("**Você decide:** falta a resposta sobre %(lembrete)s." % s)]),
        "pergunta no fim": (("resposta", "recomendacao", "pergunta"), lambda s: [
            said("Li %(resposta)s.\n\nRecomendo começar por %(recomendacao)s.\n\nComeço por %(pergunta)s?" % s)]),
        "pergunta com opções": (("pergunta", "opcao", "detalhe"), lambda s: [
            tool("AskUserQuestion", questions=[dict(question="Qual vale para %(pergunta)s?" % s, header="Escolha", options=[
                dict(label=s["opcao"], description=s["detalhe"]), dict(label="Outra", description="Nenhuma")])])]),
        "pedido e resposta": (("pedido", "resposta"), lambda s: [
            person("Veja %(pedido)s" % s), said("Feito: %(resposta)s.\n\n- **Resultado:** pronto.\n- **Próxima etapa:** nenhuma." % s)]),
        "passo em andamento": (("pedido", "passo"), lambda s: [
            person("Comece %(pedido)s" % s), dict(said("Agora vou abrir %(passo)s." % s), message=dict(
                role="assistant", stop_reason="tool_use", content=[dict(type="text", text="Agora vou abrir %(passo)s." % s)]))]),
        "recado a outro chat": (("recado",), lambda s: [tool("SendMessage", to="local_1", message="Veja %(recado)s." % s)]),
    }


class Fixture:
    """A base inventada, montada pelo próprio código da versão. O que não pôde ser exercitado fica em `missing`, com o motivo."""

    def __init__(self, base, home):
        self.base, self.home, self.root, self.secrets = base, home, base / "dados", Secrets()
        self.missing, self.absent, self.hidden, self.now = [], [], {}, datetime.datetime.now().astimezone()
        self.fields = {}  # {campo do card: card que tem o texto restrito só nele}
        self.open = {}  # {tipo: nomes} do que mostrou ou gravou o texto restrito sem esconder nem recusar em lugar nenhum
        self.buried = set()  # códigos do que `tasks.documentos_ocultos` tira inteiro
        self.terms, self.confidential, self.docs = base / "termos.txt", base / "confidencial", base / "docs"
        self.vault = base / "memoria"

    def config(self, machine=HERE, root=None):
        return dict(root=str(root or self.root), machine=machine, policy="automatic", terms=str(self.terms), confidential=str(self.confidential),
                    fila=str(self.base / "fila"), duelos=str(self.base / "duelos"), placar_duelos=str(self.base / "placar.json"))

    def write_config(self):
        (self.base / "config.json").write_text(json.dumps(dict(
            memory_root=str(self.vault), learning=dict(mode="automatic"), projects={str(self.base / "projeto"): ["Loja", "Site"]},
            plano=dict(docs=str(self.docs)), tasks=self.config())), encoding="utf-8")

    @contextlib.contextmanager
    def optional(self, what):
        """Parte que algumas versões não têm. A que não existe fica em `absent`; a que existe e falha, em `missing`, e não passa por testada."""
        try:
            yield
        except Untested:
            raise
        except ImportError as error:
            wanted = re.search(r"cannot import name '(\w+)' from '[\w.]+' \((.+)\)", str(error))  # `from pacote import modulo` que não existe
            if isinstance(error, ModuleNotFoundError) or wanted and Path(wanted[2]).name == "__init__.py" and not Path(wanted[2]).with_name(wanted[1] + ".py").exists():
                self.absent.append(what)
            else:
                self.missing.append((what, "ImportError: %s" % str(error)[:120]))
        except Exception as error:
            self.missing.append((what, "%s: %s" % (type(error).__name__, str(error)[:120])))

    def prepare(self, screens=True, hidden=False):
        """Só as pastas, a configuração e um quadro vazio; com `screens`, também o que as telas leem fora do quadro."""
        from tasks_runtime import store as store_module
        from tasks_runtime.commands import Tasks
        for folder in (self.confidential / "tarefas", self.docs / "docs", self.base / "projeto", self.base / "YABook", self.base / "fila"):
            folder.mkdir(parents=True, exist_ok=True)
        self.write_terms(OTHER_TERM)
        self.write_config()
        store_module.scaffold(self.root)
        self.store = store_module.TaskStore(self.root)  # sem a lista: os textos são de antes de o termo ser restrito
        self.tasks = Tasks(self.store, self.config())
        self.columns = {column["papel"]: column["id"] for column in self.store.columns()}
        self.doing = self.columns.get("andamento") or self.columns.get("em-andamento") or self.store.columns()[1]["id"]
        with self.optional("memória"):
            from memory_runtime.core import Vault
            Vault(self.vault).bootstrap("conferencia")
        if hidden:
            self.bury()
        if screens:
            with self.optional("páginas do Docs"):
                self.pages()
            with self.optional("mostras"):
                self.shown()

    def build(self):
        """A base das leituras, com um texto restrito em cada lugar."""
        self.prepare()
        from tasks_runtime import store as store_module
        self.cards(store_module)
        with self.optional("anotações"):
            from tasks_runtime import notes
            notes.handle(self.store, HERE, dict(acao="salvar", nome=self.secrets.plain("anotacao.nome"), texto=self.secrets.restricted("anotacao.texto")))
        with self.optional("lembretes"):
            from tasks_runtime import reminders
            make = getattr(reminders, "create", None) or reminders.add
            make(self.root, HERE, self.secrets.restricted("lembrete.texto"), "maquina:" + HERE)
        with self.optional("frentes"):
            self.fronts()
        with self.optional("chats"):
            self.chats()
        with self.optional("rotinas"):
            self.routine(self.store, self.secrets.plain("rotina.resultado"), self.secrets.restricted("rotina.decisao"))
            self.routine(self.store, self.secrets.restricted("rotina.resultado"), self.secrets.plain("rotina.decisao"))
        with self.optional("revisões"):
            self.review()
        with self.optional("anexo e documento do card"):
            self.attachments()
        self.age()

    def pages(self):
        """Páginas do Docs, num repositório Git próprio e sem remoto."""
        for number, wanted in enumerate(("titulo", "resumo", "texto", None), 1):
            text = {part: (self.secrets.restricted if part == wanted else self.secrets.plain)("página do Docs.%s" % part) for part in ("titulo", "resumo", "texto")}
            (self.docs / "docs" / ("pagina-%d.md" % number)).write_text("# %(titulo)s\n\n%(resumo)s.\n\n## Seção\n\n%(texto)s.\n" % text, encoding="utf-8")
        (self.docs / "docs" / "README.md").write_text("# Docs\n", encoding="utf-8")  # é o que faz dela uma pasta onde guardar
        for words in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", "docs: base inventada")):
            subprocess.run(["git", *words], cwd=self.docs, check=True, capture_output=True, stdin=subprocess.DEVNULL)

    def bury(self):
        """O que `tasks.documentos_ocultos` tira inteiro, pela pasta, e um cargo com uma parte que ela tira."""
        plain = lambda origin: self.secrets.plain("documento oculto." + origin)
        area = self.docs / (TERM + "-interno")
        area.mkdir()
        (area / "pagina.md").write_text("# %s\n\n%s.\n\n## Seção\n\n%s.\n" % tuple(map(plain, ("titulo", "resumo", "texto"))), encoding="utf-8")
        with self.optional("mostras"):
            from tasks_runtime import shown  # noqa: F401
            folder = (self.base / "YABook" / (TERM + "-interno")).resolve()
            folder.mkdir()
            (folder / "mostra.md").write_text("# %s\n" % plain("mostra.texto"), encoding="utf-8")
            self.buried_shown = dict(path=folder / "mostra.md", titulo=plain("mostra.titulo"), chat=plain("mostra.chat"))
        with self.optional("cargos da equipe"):
            from tasks_runtime import role_sheet
            if hasattr(role_sheet, "WHY_NAME"):
                role_sheet.why_path().write_text("## Desenvolvedor\n\n### Parte comum\n\n%s\n\n### Parte %s\n\n%s\n" % (
                    self.secrets.plain("cargo.porque"), self.secrets.restricted("cargo.porque.titulo"), plain("cargo.porque")), encoding="utf-8")
        with self.optional("frentes"):
            from tasks_runtime import fronts
            fronts.define(self.store, "+Guia")
            fronts.define(self.store, "+" + self.secrets.restricted("frente.nome"))
        self.buried = {code for code, origin in self.secrets.origin.items() if origin.startswith("documento oculto.")}

    def shown(self):
        """O que os agentes mostraram: um arquivo por lugar em que o texto restrito pode estar."""
        from tasks_runtime import shown
        entries = []
        for number, wanted in enumerate(("titulo", "chat", "texto", None), 1):
            text = {part: (self.secrets.restricted if part == wanted else self.secrets.plain)("mostra.%s" % part) for part in ("titulo", "chat", "texto")}
            path = (self.base / "YABook" / ("mostra-%d.md" % number)).resolve()
            path.write_text("# %s\n" % text["texto"], encoding="utf-8")
            entries.append(dict(id="abcdef%026x" % number, alvo="arquivo|%s|" % os.path.normcase(path), tipo="texto", fonte=str(path), titulo=text["titulo"], hora=self.now.isoformat(),
                                agente=None, referencia=None, chat=text["chat"], conversa=None, card=None, pasta=str(path.parent)))
        if own := getattr(self, "buried_shown", None):
            entries.append(dict(entries[0], id="abcdef%026x" % 99, alvo="arquivo|%s|" % os.path.normcase(own["path"]), fonte=str(own["path"]), titulo=own["titulo"],
                                chat=own["chat"], pasta=str(own["path"].parent)))
        shown.append(shown.path(), entries)

    def routine(self, store, result, decision):
        from tasks_runtime import routines
        original = self.base / "original.txt"
        original.write_text("texto comum\n", encoding="utf-8")
        routines.define(store, HERE, "Rotina inventada", when="todo-dia")
        routines.register(store, HERE, "Rotina inventada", result, decision=decision, document=str(original), confidential=True, cfg=self.config())

    def review(self):
        from tasks_runtime import reviews
        document, record = self.base / "revisao.md", self.base / "revisao.json"
        document.write_text("# %s\n" % self.secrets.restricted("revisao.documento"), encoding="utf-8")
        record.write_text(json.dumps(dict(data=self.now.date().isoformat(), cobertura=dict(de_pr=1, ate_pr=2), como_foi=self.secrets.restricted("revisao.como_foi"),
                                          avaliadas=[dict(entrega=self.secrets.restricted("revisao.entrega"), avaliacao="funciona", issues=[])],
                                          propostas=[dict(titulo=self.secrets.restricted("revisao.proposta"))])), encoding="utf-8")
        reviews.save(self.store, document, record, lookup=lambda _: None)

    def attachments(self):
        """Um card com anexo e com página do Docs ligada; o nome do anexo leva o texto restrito em um deles."""
        from tasks_runtime import materials
        for text in (self.secrets.plain, self.secrets.restricted):
            identifier = self.card(self.secrets.plain("card.titulo"), self.doing)
            current, name, raw = self.store.get(identifier), text("anexo.nome") + ".txt", self.secrets.plain("anexo.conteudo").encode("utf-8")
            item = dict(id=materials._attachment_id(name, False, raw), nome=name, local=False, tamanho=len(raw))
            path = self.root / "anexos-tasks" / identifier / item["id"]
            path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            self.store.save(dict(current["data"], anexos=[item], **(dict(documentos=[dict(pagina="docs/pagina-4.md")]) if text == self.secrets.plain else {})), expected_revision=current["revision"])

    def write_terms(self, *terms):
        self.terms.write_text("\n".join(terms) + "\n", encoding="utf-8")

    def age(self, *folders):
        """Envelhece as gravações: a resposta de um dado recém-gravado o Tasks não guarda, e a guardada também é testada."""
        past = time.time() - 60
        for folder in folders or (self.root, self.confidential):
            for path in (folder, *folder.rglob("*")):
                os.utime(path, (past, past))

    def card(self, title, column=None, **fields):
        return self.tasks.add("tarefa", title, coluna=column, **fields)["id"]

    def cards(self, store_module):
        """Um card por campo de texto que esta versão aceita, com o texto restrito só nele."""
        doing = self.doing
        self.plain_card = self.card(self.secrets.plain("card.titulo"), doing)
        for field in store_module.ORDER:
            if field in ("id", "numero", "tipo", "coluna", "ordem", "criada", "atualizada", "titulo", "revision"):
                continue
            step = lambda **texts: [dict(dict(numero=1, titulo="Texto comum", estado="pendente"), **texts)]
            own = dict(links=lambda text: ["https://example.com/" + text.replace(" ", "-")], refs=lambda text: ["yabook:" + text],
                       anotacoes=lambda text: [dict(numero=1, titulo="Texto comum", texto=text)]).get(field)
            inside = dict(subetapas=dict(titulo=lambda text: step(titulo=text), teste=lambda text: step(teste=text), arquivos=lambda text: step(arquivos=[text])),
                          entrega=dict(teste=lambda text: dict(teste=text), branch=lambda text: dict(branch=text), arquivos=lambda text: dict(arquivos=[text]))).get(field)
            if inside:  # vários textos no mesmo campo: um card para cada um
                for part, wrap in inside.items():
                    self.with_field(field, "%s.%s" % (field, part), (wrap,))
            else:
                self.with_field(field, field, (own,) if own else (lambda text: text, lambda text: [text]))
        if not self.fields:
            raise Untested("nenhum campo de texto do card aceitou o segredo")
        self.hidden[self.card(self.secrets.restricted("card.titulo"), doing)] = "termo no título"
        self.tasks.edit(self.plain_card, dict(aguardando="Você", proximo_passo="Escolher " + self.secrets.restricted("card.proximo_passo") + "?"))

    def with_field(self, field, name, shapes):
        """Um card com o texto restrito só num lugar, no primeiro formato que esta versão aceitar."""
        for wrap in shapes:
            identifier = self.card(self.secrets.plain("card.titulo"), self.doing)
            current = self.store.get(identifier)
            try:
                self.store.save(dict(current["data"], **{field: wrap(self.secrets.restricted("card." + name))}, **(dict(anotacoes_seq=1) if field == "anotacoes" else {})),
                                expected_revision=current["revision"])
                self.fields[name] = identifier
                return
            except (ValueError, KeyError, TypeError, AttributeError):
                self.store.path(identifier).unlink()
        self.missing.append(("campo do card: " + name, REFUSED))

    def fronts(self):
        """Card de empresa e card comum, em cada situação e em cada jeito de pertencer a uma frente."""
        from tasks_runtime import fronts
        fronts.define(self.store, "+Loja")
        other = fronts.create_plan(self.store, "+Loja", self.secrets.restricted("plano.titulo"), description=self.secrets.restricted("plano.descricao"))["numero"]
        fronts.define(self.store, "+Guia")
        front = {item["nome"]: item["id"] for item in fronts.listing(self.store)}["+Loja"]
        kinds = {"da empresa": dict(demanda="887766"), "de projeto": dict(projeto="PRJ5544"), "comum": {}}
        for kind, fields in kinds.items():
            for place in ("sem plano", "no plano", "em outro plano"):
                for state in ("aberto", "arquivado"):
                    label = "card %s, %s, %s" % (kind, place, state)
                    identifier = self.card(self.secrets.plain(label), self.doing, **fields)
                    current = self.store.get(identifier)
                    try:  # quem criou, nas versões que guardam
                        self.store.save(dict(current["data"], frente_dona=front), expected_revision=current["revision"])
                    except ValueError:
                        pass
                    if place == "no plano":
                        fronts.include(self.store, "+Loja", identifier)
                    elif place == "em outro plano":
                        fronts.link(self.store, "+Loja", other, identifier)
                    if state == "arquivado":
                        self.tasks.forget(identifier)
                    if fields:
                        self.hidden[identifier] = label
        fronts.include(self.store, "+Guia", next(iter(self.hidden)))

    def chats(self):
        from tasks_runtime import agents, decisions
        if hasattr(decisions, "_app_folders"):  # os registros do aplicativo ficam no perfil da pessoa: aqui, só os inventados
            decisions._app_folders = lambda: [self.home / "app"]
        number = 0
        for name, (slots, talk) in chat_kinds().items():
            for wanted in (*slots, "titulo", None):  # o último é o que toda rota pode mostrar
                number += 1
                text = {slot: (self.secrets.restricted if slot == wanted else self.secrets.plain)("chat (%s).%s" % (name, slot)) for slot in slots}
                title = (self.secrets.restricted if wanted == "titulo" else self.secrets.plain)("chat (%s).titulo" % name)
                self.chat(agents, number, talk(text), title)
        number += 1
        self.chat(agents, number, chat_kinds()["pedido e resposta"][1](dict(pedido="nada", resposta=self.secrets.plain("chat no card da empresa"))),
                  "Chat do card", next(iter(self.hidden)))

    def chat(self, agents, number, rows, title, task=None):
        conversation, stamp = "11111111-2222-4333-8444-%012d" % number, self.now - datetime.timedelta(minutes=30 + number)
        lines = [json.dumps(dict(row, timestamp=(stamp + datetime.timedelta(seconds=index)).isoformat()), ensure_ascii=False, separators=(",", ":"))
                 for index, row in enumerate(rows)]
        for path, text in ((self.home / ".claude/projects/p" / (conversation + ".jsonl"), "\n".join(lines) + "\n"),
                           (self.home / ("app/claude-code-sessions/a/b/local_%d.json" % number), json.dumps(dict(
                               cliSessionId=conversation, title=title, originCwd=str(self.base / "YABook"), lastActivityAt=int(stamp.timestamp() * 1000)), ensure_ascii=False))):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        moment = stamp.isoformat(timespec="seconds")
        agents.save(self.store, dict(numero=number, maquina=HERE, estado="ativo", frente=task, tarefas=[task] if task else [], atualizado=moment,
                                     chats=[dict(provedor="claude", conversa=conversation, ultimo=moment)]))


# Servidor e rotas -----------------------------------------------------------------------------------------------------
def declared_routes(source, others=()):
    """({rota: parâmetros}, {começo de rota}, [nomes]) que o leitor de GET compara com o endereço pedido, lidos do próprio
    código e dos módulos que recebem dele o endereço. Os nomes vêm das listas do módulo: há rota que só diz o começo e
    procura o resto numa delas."""
    tree_ = ast.parse(source)
    exact, prefixes = {}, set()
    readers = [node for node in ast.walk(tree_) if isinstance(node, ast.FunctionDef) and node.name in ("do_GET", "_answer")]
    for other in others:
        readers += [node for node in ast.walk(ast.parse(other)) if isinstance(node, ast.FunctionDef) and {"path", "query"} <= {arg.arg for arg in node.args.args}]

    def is_path(node):
        return isinstance(node, ast.Attribute) and node.attr == "path" or isinstance(node, ast.Name) and node.id == "path"

    def strings(node):
        return [item.value for item in ast.walk(node) if isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value.startswith("/")]

    for function in readers:
        for branch in [node for node in ast.walk(function) if isinstance(node, ast.If)]:
            names, starts = [], []
            for node in ast.walk(branch.test):
                if isinstance(node, ast.Compare) and is_path(node.left) and isinstance(node.ops[0], (ast.Eq, ast.In)):
                    names += strings(node.comparators[0])
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "startswith" and is_path(node.func.value):
                    starts += strings(node)
            for node in [item for part in branch.body for item in ast.walk(part)] if starts else ():  # `part.startswith("conversa/")` dentro da rota
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "startswith" and not is_path(node.func.value) \
                        and node.args and isinstance(node.args[0], ast.Constant) and re.fullmatch(r"[a-z-]+/", str(node.args[0].value)):
                    prefixes.update(start + node.args[0].value for start in starts)
            asked = {}
            for node in [item for part in branch.body for item in ast.walk(part)]:
                if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "query" and isinstance(node.slice, ast.Constant):
                    asked[node.slice.value] = True
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and isinstance(node.func.value, ast.Name) \
                        and node.func.value.id == "query" and node.args and isinstance(node.args[0], ast.Constant):
                    asked.setdefault(node.args[0].value, False)
            for name in names:
                exact.setdefault(name, {}).update(asked)
            prefixes.update(name for name in starts if name.endswith("/") and name != "/api/")
    words = [item.value for node in tree_.body if isinstance(node, ast.Assign) for item in ast.walk(node.value)
             if isinstance(item, ast.Constant) and isinstance(item.value, str) and re.fullmatch(r"[a-z]+(?:-[a-z]+)*", item.value)]
    return exact, prefixes, list(dict.fromkeys([*words, *(word.split("-", 1)[1] for word in words if "-" in word)]))


def keys_read(source, names, functions=None):
    """{variável: chaves} que o código, ou só estas funções dele, lê dela com `x["chave"]`, `x.get("chave")` ou `(x or {}).get("chave")`."""
    found, tree_ = {name: set() for name in names}, ast.parse(source)
    parts = [tree_] if functions is None else [node for node in ast.walk(tree_) if isinstance(node, ast.FunctionDef) and node.name in functions]
    for node in [node for part in parts for node in ast.walk(part)]:
        if isinstance(node, ast.Subscript):
            holder, key = node.value, node.slice
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
            holder, key = node.func.value, node.args[0]
        else:
            continue
        holder = holder.values[0] if isinstance(holder, ast.BoolOp) else holder
        if isinstance(holder, ast.Name) and holder.id in found and isinstance(key, ast.Constant) and isinstance(key.value, str):
            found[holder.id].add(key.value)
    return found


def declared_posts(folder):
    """{rota de escrita: ({campo do corpo}, [ações possíveis])}, lidos do despachante da edição e do módulo para onde ele manda."""
    source = ast.parse((folder / "editing.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in source.body if isinstance(node, ast.FunctionDef)}
    found = {}
    for branch in [node for node in functions["handle"].body if isinstance(node, ast.If)]:
        test = branch.test
        if not (isinstance(test, ast.Compare) and isinstance(test.ops[0], ast.Eq) and isinstance(test.comparators[0], ast.Constant)):
            continue
        parts, names = list(branch.body), {node.id for item in branch.body for node in ast.walk(item) if isinstance(node, ast.Name)}
        parts += [functions[name] for name in names & set(functions)]
        for node in [node for item in branch.body for node in ast.walk(item) if isinstance(node, ast.ImportFrom)]:
            for name in [node.module] if node.module else [alias.name for alias in node.names]:
                if (folder / (name + ".py")).is_file():
                    parts.append(ast.parse((folder / (name + ".py")).read_text(encoding="utf-8")))
        fields, words = set(), {}
        for node in [node for part in parts for node in ast.walk(part)]:
            holder = node.value if isinstance(node, ast.Subscript) else node.func.value if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "get" and node.args else None
            key = node.slice if isinstance(node, ast.Subscript) else node.args[0] if holder is not None else None
            if isinstance(holder, ast.Name) and holder.id == "body" and isinstance(key, ast.Constant) and isinstance(key.value, str):
                fields.add(key.value)
            listed = isinstance(node, ast.Assign) and isinstance(node.value, (ast.Tuple, ast.List, ast.Set))
            if isinstance(node, (ast.Compare, ast.Dict)) or listed:
                sides = node.comparators if isinstance(node, ast.Compare) else [key for key in node.keys if key] if isinstance(node, ast.Dict) else [node.value]
                words.update((item.value, None) for side in sides for item in ast.walk(side)
                             if isinstance(item, ast.Constant) and isinstance(item.value, str) and re.fullmatch(r"[a-z_-]{3,24}", item.value))
        found[test.comparators[0].value] = (fields - {"acao"}, list(words) if "acao" in fields else [None])
    return found


class Running:
    """O servidor da versão numa porta livre, com a própria cópia da base."""

    def __init__(self, fixture, name, machine=HERE, source=None, **extra):
        from tasks_runtime import editing, server
        from tasks_runtime.store import TaskStore
        self.root = fixture.base / ("copia-" + name)
        shutil.copytree(source or fixture.root, self.root)
        fixture.age(self.root)
        cfg = dict(fixture.config(machine, self.root), memory_root=str(fixture.vault), projetos=[], plano=dict(docs=str(fixture.docs)), **extra)
        options = dict(port=0, writer=editing.handle, config=str(fixture.base / "config.json"))
        known = inspect.signature(server.make_server).parameters
        self.server = server.make_server(TaskStore(self.root, str(fixture.terms)), cfg, **{key: value for key, value in options.items() if key in known})
        self.server.handle_error = lambda *_: None  # a rota que quebra é contada em `ask`
        self.port = self.server.server_address[1]
        self.token = self.server.RequestHandlerClass.token
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.server.stopping = True
        self.server.shutdown()
        self.server.server_close()

    def ask(self, path, body=None, token=True):
        """(situação, resposta). Tela que ainda está sendo relida por trás é pedida de novo até ficar em dia."""
        limit = time.time() + PATIENCE
        while True:
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
            try:
                headers = {"X-YABook-Token": self.token} if token else {}
                connection.request("POST" if body is not None else "GET", path, None if body is None else json.dumps(body), headers)
                answer = connection.getresponse()
                if (answer.getheader("Content-Type") or "").startswith("text/event-stream"):  # não termina: basta o primeiro aviso
                    status, data = answer.status, b"".join(iter(lambda: answer.readline().strip(), b""))
                else:
                    status, data = answer.status, answer.read()
            except (http.client.HTTPException, OSError):  # a rota quebrou e o servidor fechou a conexão sem resposta
                return 599, None
            finally:
                connection.close()
            try:
                value = json.loads(data)
            except ValueError:
                value = data.decode("utf-8", "replace")
            if not (isinstance(value, dict) and (value.get("atualizando") or value.get("calculando"))):
                return status, value
            if time.time() > limit:
                raise Untested("%s não terminou de ser relida em %d s" % (path, PATIENCE))
            time.sleep(0.05)


@contextlib.contextmanager
def still_clock():
    """Para o relógio que o Tasks usa para vencer a resposta guardada: num computador lento ela venceria antes de ser testada.
    Quem espera em laço por esse relógio fica com o de verdade."""
    now = time.monotonic()

    class Still:
        monotonic = staticmethod(lambda: now)

        def __getattr__(self, name):
            return getattr(time, name)

    changed = []
    for name, module in list(sys.modules.items()):
        if name.startswith("tasks_runtime.") and getattr(module, "time", None) is time:
            if not re.search(r"while [^\n]*monotonic\(\)", Path(module.__file__).read_text(encoding="utf-8")):
                module.time = Still()
                changed.append(module)
    try:
        yield
    finally:
        for module in changed:
            module.time = time


def pool_of(answers):
    """{(rota, nome do campo): valores} das respostas: é de onde saem os ids que as rotas com um nome no fim pedem."""
    found = {}

    def walk(route, value):
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, str) and re.fullmatch(r"(?!\d{4}-\d\d(?:-\d\d)?(?:T.*)?$)(?!\d+$)[\w$%@:.-]{1,80}", item):  # data e número não são id
                    found.setdefault((route, key), {})[item] = None
                walk(route, item)
        elif isinstance(value, list):
            for item in value:
                walk(route, item)
    for route, answer in answers.items():
        walk(route, answer)
    return {key: list(values) for key, values in found.items()}


def distance(route, name):
    """Quanto mais letras iguais no começo dos dois endereços, mais perto."""
    return -next((place for place, (one, two) in enumerate(zip(route, name)) if one != two), min(len(route), len(name)))


def given_for(route, asked, answers, limit=160):
    """Parâmetros para tentar: texto comum e, das respostas mais próximas no endereço, os campos de mesmo nome num objeto,
    com o `id` dele ou do objeto que o contém no parâmetro que faltar."""
    text, tried = tuple((key, "texto") for key in asked), {}
    if len(asked) == 1:
        tried[text] = None

    def walk(value, owner):
        if isinstance(value, dict):
            own = {key: value[key] for key in asked if isinstance(value.get(key), str)}
            for spare in (owner, value.get("id")):
                full = dict({key: spare for key in asked}, **own)
                if all(isinstance(item, str) for item in full.values()) and (own or len(asked) == 1) and (len(asked) == 1 or len(set(full.values())) > 1):
                    tried.setdefault(tuple(full.items()), tuple(own))
            for item in value.values():
                walk(item, value.get("id") if isinstance(value.get("id"), str) else owner)
        elif isinstance(value, list):
            for item in value:
                walk(item, owner)
    for name in sorted(answers, key=lambda name: distance(route, name)):
        walk(answers[name], None)
    groups = {}  # um de cada jeito por vez: o parâmetro que veio com nome num objeto diz qual faltou preencher
    for items, own in tried.items():
        groups.setdefault(own, []).append(items)
    turns = [items for turn in itertools.zip_longest(*groups.values()) for items in turn if items]
    return [dict(items) for items in [*turns[:limit], *([text] if text not in tried else [])]]


class Reader:
    """Pede todas as rotas declaradas. As que levam um id no fim ou parâmetro são preenchidas com o que as outras responderam."""

    def __init__(self, scripts):
        folder = scripts / "tasks_runtime"
        others = [path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.py")) if path.name != "server.py"]
        self.exact, self.prefixes, self.words = declared_routes((folder / "server.py").read_text(encoding="utf-8"), others)
        if len(self.exact) < 5:
            raise Untested("não achei as rotas no código do servidor")
        self.details, self.failed, self.named, self.absent, self.refused, self.unused = None, {}, None, set(), {}, []
        self.always = set()  # ids que entram sempre entre os itens pedidos

    def simple(self, running, words=True):
        found = {}
        for name, asked in sorted(self.exact.items()):
            if any(asked.values()):
                continue
            status, value = running.ask(name)
            if status == 200:
                found[name] = value
            elif status == 404 and "não instalada" in str(value):  # o servidor cita a parte, mas a versão não a tem
                self.absent.add(name)
            else:
                self.failed[name] = status
        if not words:
            return found
        candidates = self.named if self.named is not None else [prefix + word for prefix in sorted(self.prefixes) for word in self.words]
        answers = {path: running.ask(path) for path in candidates}
        found.update((path, value) for path, (status, value) in answers.items() if status == 200)
        if self.named is None:
            self.named = [path for path in candidates if path in found]
        return found

    def deep(self, running, answers, with_id):
        """As rotas com id no fim (`with_id`) ou as com parâmetro; na primeira vez, descobre que campo serve em cada uma."""
        pool, tried = pool_of(answers), {}

        def ask(path):
            if path not in tried:
                tried[path] = running.ask(path)
            return tried[path]
        if self.details is None:
            self.details = []
            # Lista curta de palavras sem número é situação ou tipo, não id; e o começo com rotas conhecidas não leva id.
            samples = {key: values for key, values in pool.items() if len(values) > 2 or any(re.search(r"\d", value) for value in values)}
            for prefix in sorted(prefix for prefix in self.prefixes if not any(name.startswith(prefix) for name in self.exact)):
                working = []
                for key in sorted(samples, key=lambda key: distance(prefix, key[0])):
                    sample = [prefix + quote(value, safe="") for value in samples[key][:2]]
                    if any([ask(path)[0] == 200 for path in sample]):
                        working.append(samples[key])
                if not working:  # o fim da rota não é id: é um dos nomes que o módulo lista
                    working = [[word for word in self.words if ask(prefix + word)[0] == 200]]
                ids = dict.fromkeys(value for values in sorted(working, key=len, reverse=True) for value in values)
                always = [value for value in ids if value in self.always]
                ids = [*always, *(value for value in ids if value not in self.always)]
                good = (path for path in [prefix + quote(value, safe="") for value in ids[:2 * DETAILS + len(always)]] if ask(path)[0] == 200)
                self.details += [(prefix, path) for path in itertools.islice(good, (DETAILS if with_id else 12) + len(always))]
            first = {}
            for label, path in self.details:  # tudo o que os itens dizem de si, para achar o que há dentro deles
                status, value = ask(path)
                if status == 200:
                    first.setdefault(label, []).append(value)
            for name, asked in sorted(self.exact.items()):
                if asked and name not in answers and name not in self.absent and not with_id:
                    good, bad = 0, 0
                    for given in given_for(name, list(asked), dict(answers, **first)):
                        path = name + "?" + urlencode(given)
                        if ask(path)[0] == 200:
                            self.details.append((name, path))
                            good += 1
                        else:
                            bad += 1
                        if good == 20 or good and bad > 8:
                            break
                elif asked and name in answers and not with_id:  # respondeu sem o parâmetro: falta ver o que ele muda
                    for key in asked:
                        useful = [path for path in (name + "?" + urlencode({key: value}) for value in (TERM, HERE, "1", "2020-01-01"))
                                  if ask(path)[0] == 200 and ask(path)[1] != answers[name]]
                        self.details += [(name, path) for path in useful]
                        if not useful:
                            self.unused.append("%s?%s" % (name, key))
            if not with_id:  # as com id serviram só para achar os parâmetros
                self.details = [(label, path) for label, path in self.details if label not in self.prefixes]
        found, seen = {}, set()
        for label, path in self.details:
            if path in seen:
                continue
            seen.add(path)
            status, value = ask(path)
            if status == 200:
                found.setdefault(label, {})[path] = value
            else:
                self.refused.setdefault((label, status), []).append(path)
        return found

    def untested(self, found, with_id):
        """As rotas da versão que nenhuma tentativa fez responder."""
        return sorted(name for name in self.exact if name not in found and name not in self.absent) if not with_id else sorted(
            prefix for prefix in self.prefixes if prefix.rstrip("/") not in self.absent and not any(name.startswith(prefix) for name in found))


# Regras ---------------------------------------------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.items = {}

    def add(self, rule, field, where, how):
        self.items.setdefault((rule, field, where), how)

    def show(self, version, part):
        """Uma linha por regra e lugar, com os campos e o motivo embaixo."""
        groups = {}
        for (rule, field, where), how in self.items.items():
            groups.setdefault((rule, where, how), {})[field] = None
        for (rule, where, how), fields in groups.items():
            fields = list(fields)
            say("ACUSOU: %s: %s" % (rule, where))
            say("  campo: %s%s; por quê: %s" % ("; ".join(fields[:8]), " e mais %d" % (len(fields) - 8) if len(fields) > 8 else "", how))
        if groups:
            say('  para repetir: python %s --pasta "%s" --parte %s --manter' % (Path(__file__).name, version, part))


def check_filter(report, secrets, free, bound):
    """A rota que tira algum texto restrito promete tirar todos: o que sobrou vazou."""
    for route, answer in free.items():
        before, after = codes(answer), codes(bound[route])
        if not set(before) - set(after):
            continue  # a rota não filtra: mostra a base deste PC como ela é
        for code, paths in after.items():
            report.add("filtro", secrets.origin[code], "%s em %s" % (route, ", ".join(sorted(paths))),
                       "a rota esconde %d textos com o termo restrito e deixou este passar" % len(set(before) - set(after)))


def answered_both(missing, free, bound, when):
    """As respostas livres das rotas que também responderam `when`: a que parou de responder não foi testada, em vez de "escondeu"."""
    missing += [("%s %s" % (route, when), "respondeu antes e não respondeu %s" % when) for route in free if route not in bound]
    return {route: answer for route, answer in free.items() if route in bound}


def paired(free, bound):
    """As respostas de cada item nas duas rodadas, na mesma ordem e só dos itens que responderam nas duas."""
    common = {label: [path for path in answers if path in bound.get(label, {})] for label, answers in free.items()}
    return tuple({label: [answers[label][path] for path in paths] for label, paths in common.items() if paths} for answers in (free, bound))


def check_buried(report, secrets, buried, bound):
    """O documento que este PC esconde inteiro não aparece em resposta nenhuma."""
    for route, answer in bound.items():
        for code, paths in codes(answer, "n").items():
            if code in buried:
                report.add("oculto", secrets.origin[code], "%s em %s" % (route, ", ".join(sorted(paths))), "este PC esconde o documento inteiro e a rota o mostrou")


def objects(value, path=""):
    """(caminho, objeto) de cada objeto da resposta."""
    if isinstance(value, dict):
        yield path, value
        for key, item in value.items():
            yield from objects(item, path + "." + str(key))
    elif isinstance(value, list):
        for item in value:
            yield from objects(item, path + "[]")


def mentions(value, wanted):
    if isinstance(value, dict):
        return any(mentions(item, wanted) for item in value.values())
    if isinstance(value, list):
        return any(mentions(item, wanted) for item in value)
    return value == wanted


def check_links(report, hidden, open_, closed):
    """O campo que a rota tira de um item escondido não pode ficar em outro, a não ser que a própria resposta já diga o mesmo."""
    for route, answer in closed.items():
        known = {(path, item["id"]): item for path, item in objects(open_[route]) if item.get("id") in hidden}
        shown = [(path, item) for path, item in objects(answer) if isinstance(item.get("id"), str) and item["id"] in hidden]
        removed = {(path, key) for path, item in shown for key in known.get((path, item["id"]), ()) if key not in item}
        for path, item in shown:
            for key in sorted(key for where, key in removed if where == path and isinstance(item.get(key), str)):
                value = item[key]
                said = any(other is not item and any(isinstance(text, str) and (text == value or text.startswith(value + ":")) for text in other.values())
                           and mentions(other, item["id"]) for _, other in objects(answer))
                if not said:
                    report.add("vínculo", "%s (%s)" % (key, hidden[item["id"]]), "%s em %s" % (route, path.lstrip(".")),
                               "a rota tira `%s` de outros itens escondidos e deixou neste" % key)


def marks(answer, known):
    """{(caminho, código ou id)}: o que a resposta mostra da base."""
    found = set()
    for path, text in leaves(answer):
        found.update((path, code) for code in CODE.findall(text))
        if text in known:
            found.add((path, text))
    return found


def check_kept(report, secrets, known, live, fresh):
    """Depois de a lista mudar, o servidor ligado tem de responder como um recém-ligado."""
    for route in fresh:
        if route not in live:
            continue
        old, new = marks(live[route], known), marks(fresh[route], known)
        for path, value in sorted(old ^ new):
            origin = secrets.origin.get(value) or known.get(value, value)
            report.add("guardado", origin, "%s em %s" % (route, path.lstrip(".")),
                       "a lista de termos mudou e a resposta continuou %s" % ("mostrando o que já devia esconder" if (path, value) in old else "sem marcar como escondido"))


# Gravações ------------------------------------------------------------------------------------------------------------
class _Parser(Exception):
    pass


def parser_of(main):
    """O leitor de argumentos que o programa monta, sem rodar comando nenhum."""
    original = argparse.ArgumentParser.parse_known_args  # `parse_args` também passa por ele

    def caught(self, *_, **__):
        raise _Parser(self)
    argparse.ArgumentParser.parse_known_args = caught
    argv, sys.argv = sys.argv, ["conferencia"]
    try:
        main()
    except _Parser as found:
        return found.args[0]
    finally:
        argparse.ArgumentParser.parse_known_args, sys.argv = original, argv
    raise Untested("o comando não monta os argumentos como esperado")


def commands_of(parser):
    """{comando: argumentos}."""
    return next((dict(action.choices) for action in parser._actions if isinstance(action, argparse._SubParsersAction)), {})


def value_for(name, text, card, column, model):
    """Um valor que o campo costuma aceitar, pelo nome dele; o texto do teste vai em todo campo livre."""
    if name in ("id", "card", "tarefa", "task", "pai", "sobre", "depende_de", "dependencias"):
        return card
    return {"coluna": column, "estado": column, "data": datetime.date.today().isoformat(), "prazo": datetime.date.today().isoformat(),
            "size": 2, "prioridade": 2, "horas": 1, "ordem": 1, "tipo": "tarefa", "destino": "maquina:" + HERE, "ref": "yabook:" + text, "refs": ["yabook:" + text],
            "descricao": model + "\n" + text, "acao": "criar", "links": ["https://example.com/" + re.sub(r"\s+", "-", text)]}.get(name, text)


class Writer:
    """Roda cada gravação numa base pequena e olha nos arquivos o que ficou."""

    def __init__(self, fixture, report, screens=False):
        from tasks_runtime import store as store_module
        from tasks_runtime.commands import Tasks
        self.fixture, self.report, self.secrets = fixture, report, fixture.secrets
        import yabook_tasks
        if hasattr(yabook_tasks, "build_parser"):  # montar as opções custa mais que gravar, e elas não mudam
            yabook_tasks.build_parser = functools.lru_cache(maxsize=None)(yabook_tasks.build_parser)
        self.tasks_main, self.config = yabook_tasks.main, str(fixture.base / "config.json")
        self.root = fixture.base / "gravacoes"
        store_module.scaffold(self.root)
        self.store = store_module.TaskStore(self.root, [TERM])
        tasks = Tasks(self.store, fixture.config(root=self.root))
        self.column = fixture.doing
        self.cards = [tasks.add("tarefa", "Card %d" % number, coluna=self.column)["id"] for number in (1, 2)]
        with fixture.optional("rotinas") if screens else contextlib.nullcontext():
            screens and fixture.routine(self.store, "texto comum", "texto comum")
        self.card = "@%s" % self.store.get(self.cards[0])["data"].get("numero")
        fixture.write_terms(TERM)
        value = json.loads((fixture.base / "config.json").read_text(encoding="utf-8"))
        value["tasks"] = fixture.config(root=self.root)
        (fixture.base / "config.json").write_text(json.dumps(value), encoding="utf-8")
        try:
            from tasks_runtime.description import description_model
            self.model = description_model()
        except ImportError:
            self.model = ""
        self.local = [line.strip().strip("/") for line in (self.root / ".gitignore").read_text(encoding="utf-8").splitlines() if line.strip().endswith("/")]
        self.tried, self.operations, self.closed, self.said, self.tasks = 0, [], set(), "", tasks

    def value(self, name, text):
        return value_for(name, text, self.card, self.column, self.model)

    def embed(self, name, text):
        """O texto do teste no campo, no formato dele; o campo que não leva texto recebe o texto cru, para ver se o aceita."""
        value = self.value(name, text)
        return value if text in str(value) or name == "links" else text

    def kept(self, text, everywhere=False):
        """Os arquivos gravados desde a última pergunta em que o texto ficou. Sem `everywhere`, só os que saem deste PC."""
        written, found = sorted(WRITTEN), []
        WRITTEN.clear()
        for path in map(Path, written):
            if not everywhere and (self.fixture.confidential in path.parents or path.is_relative_to(self.root) and path.relative_to(self.root).parts[0] in self.local):
                continue
            with contextlib.suppress(OSError):
                if text.casefold() in path.read_text(encoding="utf-8", errors="replace").casefold():
                    found.append(path.relative_to(self.fixture.base).as_posix())
        return found

    def command(self, main, argv):
        """O comando aceitou?"""
        self.tried += 1
        quiet, before, given = io.StringIO(), sys.stdin, sys.argv
        sys.stdin, sys.argv = io.StringIO(""), ["conferencia", *argv]
        try:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                return not main()
        except SystemExit as end:
            return end.code in (0, None)
        except Exception:
            return False
        finally:
            self.said = quiet.getvalue()
            sys.stdin, sys.argv = before, given

    def probe(self, operation, targets, call, secret, everywhere=False):
        """Põe o segredo num campo por vez. `call(campo, texto)` grava e diz se foi aceito; `secret(campo)` dá (texto, o que procurar)."""
        guarded, accepted, valid, skipped, read = [], [], 0, [], False
        for target in targets:
            WRITTEN.clear()
            self.said = ""
            if not call(target, self.neutral()):
                if not re.search(r"(?:{0} (?:não vale|vale só)|não recebe {0})\b".format(re.escape(target)), self.said):  # o próprio comando diz que não tem este campo
                    skipped.append((target, REFUSED))
                continue
            if not any(path.endswith((".md", ".json", ".jsonl", ".yml")) for path in WRITTEN):
                read = True
                skipped.append((target, "o pedido foi aceito e nada foi gravado"))
                continue
            valid += 1
            text, wanted = secret(target)
            WRITTEN.clear()
            done = call(target, text)
            found = self.kept(wanted, everywhere)
            if not done:
                self.refused(operation, target, found)
                guarded.append(target)
            elif found:
                accepted.append((target, found))
        if accepted:  # só conta a recusa do dado, não a da repetição do pedido; sem campo que aceitou, tanto faz
            guarded = [target for target in guarded[:6] if call(target, self.neutral())]
        for target, found in accepted if guarded else ():
            self.report.add("gravação", "%s: %s" % (operation, target), re.sub(r"^memoria-\d+/(?:.*/)?[^/]*$", "arquivos da memória", found[0]),
                            "o mesmo dado é recusado em %s" % ", ".join(sorted(set(map(str, guarded)))[:4]))
        if valid:
            self.operations.append((operation, valid, len(guarded), [target for target, _ in accepted]))
            self.fixture.missing += [("%s: %s" % (operation, target), why) for target, why in skipped]
        elif skipped:
            self.fixture.missing.append((operation, "só leu, e o que ele mostra não é conferido" if read else "não consegui fazer gravar"))

    def neutral(self):
        self.tried += 1
        return "texto comum %d" % self.tried

    def refused(self, operation, target, found):
        for path in found:
            self.report.add("recusa", "%s: %s" % (operation, target), path, "o pedido foi recusado e o texto dele ficou gravado")

    def restricted(self, target):
        text = self.secrets.restricted(str(target))
        return text, CODE.search(text)[0]

    # Linha de comando ---------------------------------------------------------
    def every_command(self, name, main, prefix, secret, everywhere=False):
        """Todo comando e toda opção de texto que o próprio leitor de argumentos declara."""
        for command, parser in commands_of(parser_of(main)).items():
            options = [action for action in parser._actions if action.option_strings and action.nargs != 0 and action.dest != "help"]
            places = [action for action in parser._actions if not action.option_strings and action.nargs != 0]
            choice = next((action for action in places if action.choices), None)
            named = lambda action: action.option_strings[-1] if action.option_strings else action.dest
            free = [action for action in options + places if not action.choices and action.type is None]
            self.closed.update(named(action) for action in parser._actions if action.option_strings and action.dest != "help" and action not in free)
            usual = [action for action in free if (self.value(action.dest, "x") == "x" or action.dest in ("descricao", "ref"))
                     and action.dest not in ("revision", "approval_hash", "versao")]  # estes conferem o que foi lido antes: com outro valor, tudo é recusado
            helpers = [action for action in options if action.dest in ("size", "descricao", "destino")]
            spare = [action for action in places if action.nargs in ("?", "*") and action is not choice]
            first, least = self.card, 0
            if command == "answer":  # responde uma pergunta, não um card comum; sem ela, só lista
                question = self.tasks.add("pergunta", "Pergunta comum", sobre=self.cards[1])["id"]
                self.cards.append(question)
                self.card, least = question, min(len(spare), 2)

            def argv(chosen, target, text, extra, filled):
                words = []
                for action in options:
                    if action is target or action.required or action in extra:
                        value = self.embed(action.dest, text) if action is target else self.value(action.dest, "texto comum")
                        if action.choices and value not in action.choices:
                            value = list(action.choices)[0]
                        words.append("%s=%s" % (action.option_strings[-1], value[0] if isinstance(value, list) else value if action.choices or not action.type else 1))
                filled = max(filled, spare.index(target) + 1 if target in spare else 0)  # sem os da frente, o valor cairia no lugar de outro
                given = [str(chosen if action is choice else self.embed(action.dest, text) if action is target else self.value(action.dest, "texto comum"))
                         for action in places if action is choice or action not in spare[filled:]]
                return [*prefix, command, *given, *words]

            ways = [(extra, filled) for extra in ([], helpers, usual) for filled in range(least, min(len(spare), 2) + 1)]
            for chosen in choice.choices if choice else (None,):
                modes = {}

                def call(target, text):
                    said = []
                    beside = [action for name, action in by_name.items() if name in modes and action in options][:2]  # há campo que só vale junto de outro
                    for way in (modes[target],) if target in modes else [*ways, *(([action], len(spare[:2])) for action in beside)]:
                        self.tidy()
                        if self.command(main, argv(chosen, by_name[target], text, *way)):
                            modes[target] = way
                            return True
                        said.append(self.said)
                    self.said = "\n".join(said)
                    return False
                by_name = {named(action): action for action in free}
                self.probe(" ".join(filter(None, (name, command, chosen))), by_name, call, secret, everywhere)
            self.card = first

    def tidy(self):
        """Tira os cards que as tentativas anteriores criaram: só deixariam as próximas mais lentas."""
        for extra in (self.root / "tarefas").glob("*.md"):
            if extra.stem not in self.cards:
                extra.unlink()

    # Lotes --------------------------------------------------------------------
    def item(self, key, text, new):
        self.tried += 1  # também numera o card: título repetido casaria com o de antes
        base = dict(tipo="tarefa", titulo="Card novo %d" % self.tried, size=2, descricao=self.model) if new else dict(id=self.cards[0], tipo="tarefa", titulo="Card 1")
        return dict(base, **{key: self.embed(key, text)}) if key else base

    def request(self, block, key, new, text):
        """Um pedido de captura com o texto num campo de um dos blocos dele."""
        if block == "itens":
            return dict(itens=[self.item(key, text, new)])
        if block == "perguntas":
            return dict(perguntas=[{**dict(texto=self.neutral(), sobre=self.cards[0]), key: text}])
        if block == "horas":
            entry = dict(tarefa=self.cards[0], data=datetime.date.today().isoformat(), **(dict(inicio="08:00", fim="09:00") if key in ("inicio", "fim") else dict(horas=1)))
            return dict(itens=[self.item(None, None, False)], horas=[{**entry, key: text}])
        return {**dict(itens=[self.item(None, None, False)]), key: text}

    def batch(self, command, payload, *extra):
        self.batches = getattr(self, "batches", 0) + 1
        self.tidy()
        path = self.fixture.base / "tmp" / ("lote-%d.json" % self.batches)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        done = self.command(self.tasks_main, ["--config", self.config, command, "--input=%s" % path, *extra])
        path.unlink()
        return done

    def halves(self, operation, targets, call):
        """O pedido com uma parte boa e outra impossível é recusado inteiro: nada da parte boa pode ter ficado, em pasta nenhuma."""
        refused = False
        for target in targets:
            text = self.secrets.plain(str(target))
            WRITTEN.clear()
            if not call(target, text):
                refused = True
                self.refused(operation, target, self.kept(CODE.search(text)[0], everywhere=True))
        if not refused:
            self.fixture.missing.append((operation + " com uma parte impossível", "o pedido foi aceito mesmo assim"))

    def batches_of(self, part):
        """Os pedidos com várias partes, com os campos que os módulos da versão declaram."""
        with self.fixture.optional("captura em lote"):
            from tasks_runtime import batch
            read = keys_read(Path(batch.__file__).read_text(encoding="utf-8"), ("batch", "question", "entry"))
            targets = {"%s de card %s" % (key, "novo" if new else "que existe"): ("itens", key, new) for new in (True, False) for key in batch.ITEM_KEYS}
            targets.update({"perguntas." + key: ("perguntas", key, None) for key in sorted(read["question"])})
            targets.update({"horas." + key: ("horas", key, None) for key in sorted(read["entry"])})
            targets.update({key: ("lote", key, None) for key in sorted(read["batch"] - {"itens", "perguntas", "horas"})})
            make = lambda target, text: self.request(*targets[target], text)
            if part == "capture":
                impossible = dict(self.item("titulo", "Card impossivel", True), pai="nao-existe")
                self.probe("task capture", targets, lambda target, text: self.batch("capture", make(target, text), "--apply"), self.restricted)
                self.halves("task capture", targets, lambda target, text: self.batch(
                    "capture", (lambda value: dict(value, itens=[*value.get("itens", ()), impossible]))(make(target, text)), "--apply"))
                return
            with self.fixture.optional("lote de ações"):
                from tasks_runtime.lote import FIELDS
                capturing = [kind for kind, fields in FIELDS.items() if "lote" in fields]
                if part == "lotes":
                    actions = {"%s.%s" % (kind, target): (kind, target) for kind in capturing for target in targets}
                    actions.update({"%s.%s" % (kind, field): (kind, field) for kind in capturing for field in FIELDS[kind] if field != "lote"})
                else:
                    actions = {"%s.%s" % (kind, field): (kind, field) for kind, fields in FIELDS.items() if kind not in capturing for field in fields}

                def action(target, text):
                    kind, field = actions[target]
                    if kind in capturing:
                        return dict(acao=kind, lote=make(field if field in targets else "titulo de card que existe", text), **({} if field in targets else {field: text}))
                    if field == "concluir":
                        return dict(acao=kind, concluir=text)
                    full = {key: self.value(key, "texto comum") for key in FIELDS[kind] if key in ("card", "titulo", "texto", "destino") or kind == "mover"}
                    return {**full, "acao": kind, field: self.embed(field, text)}
                for kind in dict.fromkeys(kind for kind, _ in actions.values()):  # cada ação responde por si: o que uma recusa não obriga a outra
                    self.probe("task lote (%s)" % kind, [target for target in actions if actions[target][0] == kind],
                               lambda target, text: self.batch("lote", [action(target, text)]), self.restricted)
                self.halves("task lote", actions, lambda target, text: self.batch("lote", [
                    action(target, text), dict(acao="mover", card="@99999", coluna=self.column)]))

    # Tela ---------------------------------------------------------------------
    def saves(self):
        """O salvamento do quadro, com os campos que a edição declara."""
        from tasks_runtime import editing
        targets = {"campos." + key: key for key in editing.EDITABLE}
        targets.update({"registro": None, "arquivar": None, "complemento": None, "colunas.nome": None, "anotacoes.titulo": None, "anotacoes.texto": None, "anexos.nome": None})
        read = keys_read(Path(editing.__file__).read_text(encoding="utf-8"), ("body", "change"), ("save", "_validate"))
        covered = {"tarefas", "colunas", "complementos", "id", "revision", "campos", "registro", "arquivar", "anotacoes", "anexos"}
        self.fixture.missing += [("POST /api/salvar: " + key, "campo que a conferência não preenche") for key in sorted((read["body"] | read["change"]) - covered)]
        with Running(self.fixture, "gravacoes", source=self.root) as running:
            from tasks_runtime.commands import Tasks
            from tasks_runtime.store import TaskStore
            store = TaskStore(running.root, [TERM])
            tasks = Tasks(store, self.fixture.config(root=running.root))

            def body(target, text):
                card = tasks.add("tarefa", self.neutral(), coluna=self.column)["id"] if target == "arquivar" else self.cards[1]  # o arquivado não volta
                WRITTEN.clear()
                change = dict(id=card, revision=store.get(card)["revision"])
                if target == "complemento":
                    return dict(complementos=[dict(id=self.cards[1], texto=text)])
                if target == "colunas.nome":
                    return dict(colunas=[dict(id=self.column, nome=text)])
                if target.startswith("anotacoes."):
                    change["anotacoes"] = [{**dict(acao="criar", titulo="Texto comum", texto="Texto comum"), target.split(".")[1]: text}]
                elif target == "anexos.nome":
                    change["anexos"] = [dict(local=False, nome=text + ".txt", base64="dGV4dG8gY29tdW0=")]
                else:
                    change.update({target: text} if targets[target] is None else dict(campos={targets[target]: self.embed(targets[target], text)}))
                return dict(tarefas=[change])

            def call(target, text, extra=()):
                value = body(target, text)
                value["tarefas"] = [*value.get("tarefas", ()), *extra]
                self.tried += 1
                return running.ask("/api/salvar", value)[0] == 200
            self.probe("POST /api/salvar", targets, call, self.restricted)
            self.halves("POST /api/salvar", targets, lambda target, text: call(target, text, [dict(id=self.cards[0], revision="outra", campos=dict(ordem=1))]))

    def posts(self, half):
        """Metade das outras rotas de escrita, com cada ação que o código delas compara."""
        with self.fixture.optional("fatores da calibração"):
            from tasks_runtime import calibration
            factors = list(calibration.FACTORS)[:1]
        shapes = dict(tarefa=self.cards[0], escopo="loja/site", fatores=factors, base64="dGV4dG8gY29tdW0=", chave="0123456789abcdef", vagas=1,
                      ligado=True, memoria="kn-inventada", conferido=True, pasta="docs", pagina="docs/pagina-1.md")
        from tasks_runtime.store import TaskStore
        with Running(self.fixture, "escritas", source=self.root) as running:
            store = TaskStore(running.root, [TERM])
            for route, (fields, actions) in itertools.islice(declared_posts(Path(sys.modules["tasks_runtime"].__file__).parent).items(), half, None, 2):
                status, own = running.ask(route)
                own = [value for (_, key), values in pool_of({route: own} if status == 200 else {}).items() if key in ("id", *fields) for value in values]
                named = [key for key in ("id", "vez") if key in fields]
                free = [key for key in sorted(fields) if key not in shapes and key not in named and key not in ("revision", "revisao") and self.value(key, "x") == "x"]

                def body(action, full, given, target=None, text=None):
                    common = self.neutral()  # diferente a cada pedido: nome repetido é recusado por outro motivo
                    found = {key: shapes[key] for key in fields if key in shapes}
                    found.update({key: text if key == target else common for key in free if full or key == target})
                    found.update({key: "11111111-2222-4333-8444-%012d" % self.tried if given == "novo" else given for key in named if given})
                    if "base64" in fields:
                        found["nome"] = "%s.md" % (text if target == "nome" else common)
                    if "revision" in fields:
                        found["revision"] = store.get(self.cards[0])["revision"]
                    return dict(found, **(dict(acao=action) if action else {}))

                ways = [(full, given) for given in ((None, "novo", *dict.fromkeys(own[:12])) if named else (None,)) for full in (True, False)]
                self.fixture.missing += [("POST %s: %s" % (route, key), "vai sempre com o mesmo valor") for key in sorted(fields) if key not in free and key not in named and key not in ("revision", "revisao")]
                done, stuck = False, []
                refusal = lambda action, way: re.sub(r"\d+", "0", str(running.ask(route, body(action, *way))).replace(str(action), "zzz"))  # a recusa pode citar a palavra e o texto
                unknown = {way: refusal("zzz", way) for way in (ways[0], ways[-1])}
                same = lambda action: all(refusal(action, way) == answer.replace(action, "zzz") for way, answer in unknown.items())
                for action in actions:
                    if action and same(action):
                        continue  # a palavra não é ação desta rota
                    way = next((way for way in ways if running.ask(route, body(action, *way))[0] == 200), None)
                    if way:
                        done = True
                        self.probe("POST %s%s" % (route, " (%s)" % action if action else ""), free,
                                   lambda target, text: running.ask(route, body(action, *way, target, text))[0] == 200, self.restricted) if free else None
                    else:
                        stuck.append(action)
                if not done:
                    self.fixture.missing.append(("POST " + route, "nenhum pedido inventado foi aceito"))
                else:
                    self.fixture.missing += [("POST %s (%s)" % (route, action), "nenhum pedido inventado foi aceito") for action in stuck]

    # Memória ------------------------------------------------------------------
    def person(self, number):
        """Dados inventados de uma pessoa: {tipo: (como se escreve, o que procurar no arquivo)}."""
        digits = "52%07d" % number
        for size in (10, 11):
            digits += str(sum(int(digit) * (size - index) for index, digit in enumerate(digits)) * 10 % 11 % 10)
        phone = "98%03d-%04d" % (number % 1000, 1234 + number)
        mail = "pessoa%d@lojainventada.com.br" % number
        return {"e-mail": (mail, mail), "telefone": ("16 " + phone, phone), "CPF": (digits, digits)}

    def memory(self):
        """O lote da memória, com um dado pessoal por vez em cada texto, nome de campo, lista vazia, id e autor do exemplo da versão."""
        from memory_runtime import lote
        from memory_runtime.core import Vault
        from memory_runtime.learning import learn

        def places(value, path=()):
            if isinstance(value, dict):
                yield path, "nome de campo"
                yield path, "número em campo novo"
                for key, item in value.items():
                    yield from places(item, (*path, key))
            elif isinstance(value, list):
                if not value:
                    yield path, "item"
                for index, item in enumerate(value):
                    yield from places(item, (*path, index))
            else:
                yield path, "id" if path[-1] == "id" else "texto"

        found = [*places(lote.EXAMPLE), (("autor",), "autor")]
        number = [0]
        for operation in ("learn", "prepare"):
            targets = {}
            for path, how in found:
                if operation == "prepare" and path[:1] == ("learning",):
                    continue
                kind = {"id": "telefone", "número em campo novo": "CPF"}.get(how, "e-mail")
                targets["%s (%s, %s)" % (".".join(map(str, path)) or "lote", how, kind)] = (path, how, kind)

            def call(target, value):
                path, how, _ = targets[target]
                number[0] += 1
                self.tried += 1
                batch, actor = copy.deepcopy(lote.EXAMPLE), "conferencia"
                if how != "id":
                    batch["changes"][0]["id"] = "kn-caso-%d" % number[0]
                if how == "autor":
                    actor = str(value)
                else:
                    place = batch
                    for key in path if "campo" in how else path[:-1]:
                        place = place[key]
                    if how == "nome de campo":
                        place["campo " + str(value)] = "valor"
                    elif how == "número em campo novo":
                        place["numero"] = int(value) if str(value).isdigit() else 7
                    elif how == "id":
                        place["id"] = "kn-cliente-" + re.sub(r"[^a-z0-9]+", "-", str(value).lower())
                    else:
                        place[path[-1]] = [str(value)] if how == "item" else "%s %s" % (place[path[-1]], value)
                root = self.fixture.base / ("memoria-%d" % number[0])
                shutil.copytree(self.fixture.vault, root)
                config = root.with_suffix(".json")
                config.write_text(json.dumps(dict(memory_root=str(root), learning=dict(mode="automatic"),
                                                  projects={str(self.fixture.base / "projeto"): ["Organização", "Projeto"]})), encoding="utf-8")
                WRITTEN.clear()
                try:
                    if operation == "learn":
                        learn(Vault(root), batch, actor, config, self.fixture.base / "projeto", publish=False)
                    else:
                        Vault(root).prepare(batch["changes"], batch["assessment"], actor)
                    return True
                except (ValueError, KeyError, TypeError, AttributeError):
                    return False

            def secret(target):
                text, wanted = self.person(number[0] + 1)[targets[target][2]]
                return text, "kn-cliente-" + re.sub(r"[^a-z0-9]+", "-", str(text)) if targets[target][1] == "id" else wanted
            self.probe("memória, " + operation, targets, call, secret, everywhere=True)


# Execução -------------------------------------------------------------------------------------------------------------
def plain_routes(report, fixture, reader, step):
    """As rotas sem id: filtro, vínculo e guardado."""
    known = {task["data"]["id"]: fixture.hidden.get(task["data"]["id"], "card comum") for task in fixture.store.list()}
    with Running(fixture, "livre") as running:
        free = answered(reader, running)
        fixture.missing += [(name, "respondeu %s com a base inventada" % status) for name, status in reader.failed.items() if not reader.exact.get(name)]
        with still_clock():
            reader.simple(running)  # deixa guardado o que o servidor guarda
            fixture.write_terms(OTHER_TERM, TERM)
            reader.simple(running)  # nas versões em que só algumas rotas releem a lista, elas já releram
            live = reader.simple(running)
    step("lista de termos trocada")
    with Running(fixture, "restrita") as running:
        fresh = reader.simple(running)
    step("com o termo")
    with Running(fixture, "trabalho", WORK) as running:
        work = reader.simple(running)
    step("no trabalho")
    answered_both(fixture.missing, free, live, "depois que a lista mudou")
    check_filter(report, fixture.secrets, answered_both(fixture.missing, free, fresh, "com o termo"), fresh)
    both = answered_both(fixture.missing, free, work, "no trabalho")
    check_links(report, fixture.hidden, work, {route: answer for route, answer in fresh.items() if route in both})
    check_kept(report, fixture.secrets, known, live, fresh)
    unfiltered(fixture, free, fresh)
    return free


def unfiltered(fixture, free, bound):
    """Diz as rotas que mostraram texto restrito e não esconderam nenhum: não prometem nada, então não há o que comparar."""
    if names := [route for route in free if route in bound and codes(free[route]) and not set(codes(free[route])) - set(codes(bound[route]))]:
        fixture.open.setdefault("rotas", []).extend(sorted(names))


def routes_with_id(report, fixture, reader, step, with_id):
    """As rotas que pedem id, ou as que pedem parâmetro: filtro."""
    with Running(fixture, "livre") as running:
        simple = answered(reader, running, words=False)
        step("rotas sem id")
        found = reader.deep(running, simple, with_id)
    step("rotas com id" if with_id else "rotas com parâmetro")
    fixture.write_terms(OTHER_TERM, TERM)
    with Running(fixture, "restrita") as running:
        free, bound = paired(found, reader.deep(running, simple, with_id))
    check_filter(report, fixture.secrets, free, bound)
    unfiltered(fixture, free, bound)
    step("com o termo")
    not_answered(fixture, reader, bound, "com o termo", found, simple)
    if with_id:  # o que só a página do card mostra
        seen = set(codes([simple, found]))
        fixture.missing += [("campo do " + origin.replace(".", ": ", 1), "não apareceu em rota nenhuma") for code, origin in fixture.secrets.origin.items()
                            if code not in seen and origin.startswith("card.") and origin.split(".", 1)[1] in fixture.fields and origin.count(".") == 2]
    fixture.missing += [(name, "não respondeu a nenhum pedido com a base inventada") for name in reader.untested(dict(simple, **found), with_id)]
    return found


def not_answered(fixture, reader, bound, when, found, simple):
    """Item que respondeu na rodada livre e agora não: não vale como escondido, porque a rota pode ter quebrado. O servidor
    diz "não encontrado" também quando o programa erra, então nem esse vale no item que não tinha nada a esconder."""
    for (label, status), paths in reader.refused.items():
        common = [path for path in paths if status == 404 and not had_to_hide(fixture, label, path, found, simple)]
        for ending, some in ((" em item sem nada a esconder", common), ("", [path for path in paths if path not in common])):
            if some:
                fixture.missing.append(("%s %s: %s%s" % (label, when, status, ending) if ending or label in bound else "%s %s" % (label, when),
                                        "%d itens que respondiam pararam de responder" % len(some)))
    fixture.missing += [(name, "nenhum valor tentado mudou a resposta") for name in reader.unused]


def had_to_hide(fixture, label, path, found, simple):
    """O item tinha texto restrito, ou card ou documento escondido: na resposta dele ou no que a lista dele diz do mesmo id."""
    pieces = [found[label][path]]
    address = urlsplit(path)
    ids = {unquote(address.path[len(label):])} if label.endswith("/") else {value for values in parse_qs(address.query).values() for value in values}
    for _, item in objects(simple.get(label.rsplit("/", 1)[0])):
        if any(isinstance(value, str) and value in ids for value in item.values()):
            pieces.append(item)
    return any(codes(piece) or set(codes(piece, "n")) & fixture.buried or any(mentions(piece, card) for card in fixture.hidden) for piece in pieces)


def hidden_documents(report, fixture, reader, step):
    """`tasks.documentos_ocultos`: o que este PC esconde não aparece em rota nenhuma, e a rota que esconde um texto esconde todos."""
    if not any("documentos_ocultos" in path.read_text(encoding="utf-8") for path in Path(sys.modules["tasks_runtime"].__file__).parent.glob("*.py")):
        fixture.absent.append("tasks.documentos_ocultos")
        return {}
    with Running(fixture, "livre") as running:
        simple = answered(reader, running)
        found = reader.deep(running, simple, False)
    step("sem esconder")
    seen = {code for answer in (simple, found) for code in codes(answer, "n")}
    fixture.missing += [(fixture.secrets.origin[code], "não apareceu nem sem esconder") for code in sorted(fixture.buried - seen)]
    with Running(fixture, "oculta", documentos_ocultos=[TERM]) as running:
        again = reader.simple(running)
        details = reader.deep(running, simple, False)
    step("escondendo")
    check_buried(report, fixture.secrets, fixture.buried, dict(again))
    check_buried(report, fixture.secrets, fixture.buried, {label: list(answers.values()) for label, answers in details.items()})
    check_filter(report, fixture.secrets, answered_both(fixture.missing, simple, again, "com documento oculto"), again)
    free, bound = paired(found, details)
    check_filter(report, fixture.secrets, free, bound)
    unfiltered(fixture, dict(simple, **free), dict(again, **bound))
    for key, paths in list(reader.refused.items()):  # o documento escondido inteiro responde "não encontrado": é o certo
        reader.refused[key] = [path for path in paths if key[1] != 404 or not set(codes(found[key[0]][path], "n")) & fixture.buried]
        if not reader.refused[key]:
            del reader.refused[key]
    not_answered(fixture, reader, bound, "com documento oculto", found, simple)
    return dict(simple, **found)


def answered(reader, running, words=True):
    found = reader.simple(running, words)
    broken = [name for name, status in reader.failed.items() if status >= 500]
    if broken or len(found) < 5:
        raise Untested("rotas que não responderam: " + ", ".join(broken or sorted(reader.failed)))
    return found


def check(version, base, part):
    """Monta a base, roda uma parte das regras e devolve a saída do programa."""
    started = time.time()
    scripts = Path(version).resolve() / "skills/yabook/scripts"
    if not (scripts / "tasks_runtime" / "server.py").is_file():
        raise Untested("não achei skills/yabook/scripts/tasks_runtime em %s" % version)
    base, home = isolate(base, version)
    say("Base inventada: %s" % base)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(scripts))
    from tasks_runtime import init as task_init
    config = task_init.default_config() if hasattr(task_init, "default_config") else os.environ["YABOOK_CONFIG"]
    require_temporary(config)
    fixture, report = Fixture(base, home), Report()
    if fixture.root != require_temporary(fixture.root):
        raise Untested("a base mudou de lugar")
    reading, steps = part in PARTS[:4], [time.time()]

    def step(name):
        steps.append(time.time())
        say("  %s: %.0f s" % (name, steps[-1] - steps[-2]))
    fixture.build() if part in PARTS[:3] else fixture.prepare(part in ("documentos", "escritas", "outras escritas"), part == "documentos")
    step("base")
    if reading:
        reader = Reader(scripts)
        reader.always = {identifier for name, identifier in fixture.fields.items() if "." in name}
        free = plain_routes(report, fixture, reader, step) if part == "respostas" else hidden_documents(report, fixture, reader, step) if part == "documentos" \
            else routes_with_id(report, fixture, reader, step, part == "detalhes")
        done = "%d rotas de leitura" % len(free)
        fixture.absent += sorted(reader.absent)
    else:
        writer = Writer(fixture, report, part.endswith("escritas"))
        if part == "capturas":
            writer.batches_of("capture")
        elif part in ("lotes", "ações"):
            writer.batches_of(part)
        elif part == "quadro":
            writer.saves()
        elif part.endswith("escritas"):
            writer.posts(PARTS.index(part) - PARTS.index("escritas"))
        elif part == "memória":
            with fixture.optional("lote da memória"):
                writer.memory()
            fixture.missing.append(("comandos da memória", "não são rodados"))
        else:
            writer.every_command("task", writer.tasks_main, ["--config", writer.config], writer.restricted)
        done = "%d tentativas de gravação" % writer.tried
        if writer.closed:
            fixture.missing.append(("opções fechadas", ", ".join(sorted(writer.closed))))
        if names := [name for name, _, guarded, _ in writer.operations if not guarded]:
            fixture.open.setdefault("gravações", []).extend(names)
        if not any(guarded for _, _, guarded, _ in writer.operations) and (writer.operations or not fixture.absent):
            fixture.missing.append(("gravação, " + part, "nenhum campo recusou dado, então não há o que comparar"))
    say("Testado em %s: %s, em %d s." % (part, done, time.time() - started))
    if fixture.absent:
        say("Não existe nesta versão: " + "; ".join(fixture.absent))
    for kind, names in fixture.open.items():
        say("%s (o termo aparece e não foi acusado): %s: %s" % (UNPROTECTED, kind, ", ".join(dict.fromkeys(names))))
    (base / OPEN_NAMES).write_text(json.dumps(sorted(set(itertools.chain(*fixture.open.values())))), encoding="utf-8")
    untested, known = sort_missing(fixture.missing)
    for reason, names in known.items():
        say("FORA DO ALCANCE: %s: %s" % (reason, "; ".join(names)))
    for what, why in untested:
        say("NAO TESTADO: %s: %s" % (what, why))
    report.show(version, named(part))
    return FOUND if report.items else UNTESTED if untested else CLEAN


def sort_missing(missing):
    """(o que não foi testado e ninguém previu, {motivo: nomes} do que está em `LIMITS`)."""
    reasons, untested, known = {name: reason for reason, names in LIMITS.items() for name in names}, [], {}
    for what, why in dict.fromkeys(missing):
        reason = reasons.get(what) or (FIXED[0] if why == REFUSED and what in FIXED[1] else None)
        if reason:
            known.setdefault(reason, []).append(what if what != "opções fechadas" else why)
        else:
            untested.append((what, why))
    return untested, known


def named(part):
    return "%d/%d" % (PARTS.index(part) + 1, len(PARTS))


def clean(base):
    """Apaga a base e avisa se ela ficar. No Windows, um arquivo recém-fechado pode ficar preso por um instante, e os que o
    Git guarda são só de leitura: sem tirar a marca, ele não os deixa apagar."""
    for _ in range(20):
        for folder, _, names in os.walk(base):
            for name in names:
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(folder, name), stat.S_IRUSR | stat.S_IWUSR)
        shutil.rmtree(base, ignore_errors=True)
        if not os.path.exists(base):
            return
        time.sleep(0.1)
    say("AVISO: a pasta temporária ficou: %s" % base)


def leave_with(parent, base, keep):
    """Espera o processo de fora acabar; se acabou antes deste, foi interrompido: este apaga a base e sai. A espera não
    pode ser pela entrada padrão: no Windows, uma leitura pendente nela trava todo programa que este abrir."""
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x00100000, False, parent)  # SYNCHRONIZE
        if handle:
            kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0xFFFFFFFF)
    else:
        while os.getppid() == parent:
            time.sleep(0.5)
    os.chdir(TEMPORARY)
    if not keep:
        clean(base)
    os._exit(UNTESTED)


def work(version, part, base, keep):
    """O processo que testa. Qualquer quebra é "não testei", nunca "nada achado" nem "acusou"."""
    threading.Thread(target=leave_with, args=(os.getppid(), base, keep), daemon=True).start()
    try:
        return check(version, base, part)
    except BaseException as error:
        place = traceback.extract_tb(error.__traceback__)[-1]
        say("NAO TESTADO: parte %s (%s): %s" % (named(part), part, error if isinstance(error, Untested) else "%s em %s:%s: %s" % (
            type(error).__name__, Path(place.filename).name, place.lineno, str(error)[:200])))
        return UNTESTED


def run_part(version, part, keep, unprotected):
    """Uma parte num processo próprio, com base própria e tempo contado. Junta em `unprotected` o que não tem proteção."""
    base, child = tempfile.mkdtemp(prefix=PREFIX), None
    try:
        child = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()), "--pasta", version, "--parte", named(part), "--base", base,
                                  *(["--manter"] if keep else [])], env=dict(os.environ, YABOOK_CONFIG=str(Path(base) / "config.json")), stdin=subprocess.DEVNULL)
        done = child.wait(LIMIT)
        if done not in (CLEAN, FOUND, UNTESTED):
            say("NAO TESTADO: parte %s (%s): o teste terminou com %s" % (named(part), part, done))
    except subprocess.TimeoutExpired:
        say("NAO TESTADO: parte %s (%s): passou de %d s" % (named(part), part, LIMIT))
        done = UNTESTED
    finally:
        if child and child.poll() is None:
            child.kill()
            child.wait()
        with contextlib.suppress(OSError, ValueError):  # parte que não chegou ao fim: já saiu com 2
            unprotected.update(json.loads((Path(base) / OPEN_NAMES).read_text(encoding="utf-8")))
        if not keep:
            clean(base)
    return done if done in (CLEAN, FOUND) else UNTESTED


def chosen(text):
    if text not in map(named, PARTS):
        raise argparse.ArgumentTypeError("use de 1/%d a %d/%d" % (len(PARTS), len(PARTS), len(PARTS)))
    return PARTS[int(text.split("/")[0]) - 1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pasta", help="raiz da versão a testar, a que tem `skills/yabook`")
    parser.add_argument("--parte", type=chosen, help="roda só esta, como 1/%d; sem isso, todas, uma por vez" % len(PARTS))
    parser.add_argument("--partes", action="store_true", help="só imprime quantas partes são")
    parser.add_argument("--manter", action="store_true", help="não apaga a base inventada no fim")
    parser.add_argument("--base", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.partes:
        print(len(PARTS))
        return CLEAN
    if not args.pasta:
        parser.error("informe --pasta")
    version = str(Path(args.pasta).resolve())
    if args.base:
        return work(version, args.parte, args.base, args.manter)
    unprotected = set()
    results = [run_part(version, part, args.manter, unprotected) for part in ([args.parte] if args.parte else PARTS)]
    code = FOUND if FOUND in results else UNTESTED if UNTESTED in results else CLEAN
    nothing = "nada acusado" + ("; %d rotas ou gravações sem proteção" % len(unprotected) if unprotected else "")
    say("Resultado: " + {FOUND: "acusou", UNTESTED: "não consegui testar tudo; isto não é aprovação", CLEAN: nothing}[code])
    return code


def stop(*_):
    raise SystemExit(UNTESTED)


def safe_main():
    """O Python sai com 1 num erro qualquer, e aqui 1 é acusação: erro do próprio programa sai com 2."""
    try:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        signal.signal(signal.SIGTERM, stop)
        return main()
    except SystemExit as end:
        return end.code if end.code in (CLEAN, UNTESTED) else UNTESTED
    except BaseException as error:
        say("NAO TESTADO: roteiro: %s: %s" % (type(error).__name__, str(error)[:200]))
        return UNTESTED


if __name__ == "__main__":
    code = safe_main()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
    os._exit(code)  # o código testado pode deixar tarefa por trás; ela não segura a saída nem muda o resultado
