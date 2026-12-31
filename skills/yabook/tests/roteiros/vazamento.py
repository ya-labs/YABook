#!/usr/bin/env python3
"""Procura vazamento de dado nas respostas do servidor do Tasks e nos arquivos que ele grava, antes de abrir o PR.

    python skills/yabook/tests/roteiros/vazamento.py --pasta <raiz da versão> [--parte 1/9]

Monta uma base inventada em pasta temporária, com um segredo diferente em cada campo, e compara a versão com ela mesma:
nenhuma rota, campo ou comando é listado aqui, tudo sai do código da versão. O que se procura:

  filtro     rota que esconde o texto restrito de alguns campos e deixa passar o de outro
  vínculo    campo que a rota tira de uns itens escondidos e deixa em outro
  guardado   resposta que continua a de antes depois que a lista de termos restritos muda
  recusa     pedido recusado que mesmo assim deixou o texto dele em algum arquivo
  gravação   gravação que recusa o dado num campo e o aceita em outro

Saída: 0 nada acusado, 1 acusou, 2 alguma parte ou rota não pôde ser testada, com o nome dela. O texto encontrado nunca é impresso. Só biblioteca padrão; sem navegador, janela, rede nem modelo.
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
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import quote, urlencode

CLEAN, FOUND, UNTESTED = 0, 1, 2
PREFIX, TEMPORARY = "yabook-vazamento-", Path(tempfile.gettempdir()).resolve()
DETAILS = 30  # itens pedidos em cada rota com id
PATIENCE = 20  # segundos para uma tela que está sendo relida ficar em dia
LIMIT = 45  # segundos de cada parte, com folga para fechar em 60; uma por vez, para não pesar no computador
PARTS = ("respostas", "detalhes", "parâmetros", "capturas", "lotes", "quadro", "escritas", "memória", "comandos")
TERM, OTHER_TERM = "zorilho", "quimerazul"  # palavras inventadas: a restrita e uma que ninguém cita
HERE, WORK = "casa", "trabalho"
CODE = re.compile(r"\b[nr]q\d{4}z\b")
BLOCKED = "acesso barrado pela conferência"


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
    changing = ("os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.truncate", "shutil.rmtree")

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
            if name not in ("git", "git.exe") or {"push", "fetch", "pull", "clone", "ls-remote"} & set(words):
                raise FileNotFoundError(2, BLOCKED, name)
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
    """A base inventada, montada pelo próprio código da versão. O que a versão não tem fica anotado em `missing`."""

    def __init__(self, base, home):
        self.base, self.home, self.root, self.secrets = base, home, base / "dados", Secrets()
        self.missing, self.absent, self.hidden, self.now = [], [], {}, datetime.datetime.now().astimezone()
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

    def prepare(self, screens=True):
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
        self.fields = {}
        self.plain_card = self.card(self.secrets.plain("card.titulo"), doing)
        for field in store_module.ORDER:
            if field in ("id", "numero", "tipo", "coluna", "ordem", "criada", "atualizada", "titulo", "revision"):
                continue
            for wrap in (lambda text: text, lambda text: [text]):
                identifier = self.card(self.secrets.plain("card.titulo"), doing)
                data = self.store.get(identifier)["data"]
                try:
                    self.store.save(dict(data, **{field: wrap(self.secrets.restricted("card." + field))}), expected_revision=self.store.get(identifier)["revision"])
                    self.fields[field] = identifier
                    break
                except (ValueError, KeyError, TypeError, AttributeError):
                    self.store.path(identifier).unlink()
        if not self.fields:
            raise Untested("nenhum campo de texto do card aceitou o segredo")
        self.hidden[self.card(self.secrets.restricted("card.titulo"), doing)] = "termo no título"
        self.tasks.edit(self.plain_card, dict(aguardando="Você", proximo_passo="Escolher " + self.secrets.restricted("card.proximo_passo") + "?"))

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
            for wanted in (*slots, "titulo"):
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

    def __init__(self, fixture, name, machine=HERE, source=None):
        from tasks_runtime import editing, server
        from tasks_runtime.store import TaskStore
        self.root = fixture.base / ("copia-" + name)
        shutil.copytree(source or fixture.root, self.root)
        fixture.age(self.root)
        cfg = dict(fixture.config(machine, self.root), memory_root=str(fixture.vault), projetos=[], plano=dict(docs=str(fixture.docs)))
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
        self.details, self.failed, self.named, self.absent = None, {}, None, set()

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
                good = (path for path in [prefix + quote(value, safe="") for value in list(ids)[:2 * DETAILS]] if ask(path)[0] == 200)
                self.details += [(prefix, path) for path in itertools.islice(good, DETAILS if with_id else 12)]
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
            if not with_id:  # as com id serviram só para achar os parâmetros
                self.details = [(label, path) for label, path in self.details if label not in self.prefixes]
        found, seen = {}, set()
        for label, path in self.details:
            if path in seen:
                continue
            seen.add(path)
            status, value = ask(path)
            if status == 200:
                found.setdefault(label, []).append(value)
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
        before, after = codes(answer), codes(bound.get(route, {}))
        if not set(before) - set(after):
            continue  # a rota não filtra: mostra a base deste PC como ela é
        for code, paths in after.items():
            report.add("filtro", secrets.origin[code], "%s em %s" % (route, ", ".join(sorted(paths))),
                       "a rota esconde %d textos com o termo restrito e deixou este passar" % len(set(before) - set(after)))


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
        known = {(path, item["id"]): item for path, item in objects(open_.get(route)) if item.get("id") in hidden}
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
            "descricao": model + "\n" + text, "acao": "criar"}.get(name, text)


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
        self.tried, self.operations, self.idle = 0, [], []

    def value(self, name, text):
        return value_for(name, text, self.card, self.column, self.model)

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
            sys.stdin, sys.argv = before, given

    def probe(self, operation, targets, call, secret, everywhere=False):
        """Põe o segredo num campo por vez. `call(campo, texto)` grava e diz se foi aceito; `secret(campo)` dá (texto, o que procurar)."""
        guarded, accepted, valid = [], [], 0
        for target in targets:
            WRITTEN.clear()
            if not call(target, self.neutral()):
                continue  # o campo não aceita texto livre, ou faltou algo para o comando valer
            if not any(path.endswith((".md", ".json", ".jsonl", ".yml")) for path in WRITTEN):
                continue  # só consulta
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
            free = [action for action in options + places if not action.choices and action.type is None and self.value(action.dest, "x") == "x"
                    or action.dest in ("descricao", "ref")]

            def argv(chosen, target, text, full):
                words = []
                for action in options:
                    if action is target or action.required or full and action in free:
                        value = self.value(action.dest, text if action is target else "texto comum")
                        if action.choices:
                            value = list(action.choices)[0]
                        words.append("%s=%s" % (action.option_strings[-1], value[0] if isinstance(value, list) else 1 if action.type else value))
                return [*prefix, command, *(str(chosen if action is choice else self.value(action.dest, text if action is target else "texto comum"))
                                            for action in places if action is target or action is choice or action.nargs not in ("?", "*")), *words]

            for chosen in choice.choices if choice else (None,):
                modes = {}

                def call(target, text):
                    for full in (modes[target],) if target in modes else (False, True):
                        if self.command(main, argv(chosen, by_name[target], text, full)):
                            modes[target] = full
                            return True
                    return False
                by_name = {action.option_strings[-1] if action.option_strings else action.dest: action for action in free}
                title = " ".join(filter(None, (name, command, chosen)))
                self.probe(title, by_name, call, secret, everywhere)
                if by_name and (not self.operations or self.operations[-1][0] != title):
                    self.idle.append(title)

    # Lotes --------------------------------------------------------------------
    def item(self, key, text, new):
        self.tried += 1  # também numera o card: título repetido casaria com o de antes
        base = dict(tipo="tarefa", titulo="Card novo %d" % self.tried, size=2, descricao=self.model) if new else dict(id=self.cards[0], tipo="tarefa", titulo="Card 1")
        return dict(base, **{key: self.value(key, text)}) if key != "id" else base

    def batch(self, command, payload, *extra):
        self.batches = getattr(self, "batches", 0) + 1
        for extra_card in (self.root / "tarefas").glob("*.md"):  # o que o lote anterior criou só deixaria este mais lento
            if extra_card.stem not in self.cards:
                extra_card.unlink()
        path = self.fixture.base / "tmp" / ("lote-%d.json" % self.batches)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        done = self.command(self.tasks_main, ["--config", self.config, command, "--input=%s" % path, *extra])
        path.unlink()
        return done

    def halves(self, operation, targets, call):
        """O pedido com uma parte boa e outra impossível é recusado inteiro: nada da parte boa pode ter ficado, em pasta nenhuma."""
        for target in targets:
            text = self.secrets.plain(str(target))
            WRITTEN.clear()
            if not call(target, text):
                self.refused(operation, target, self.kept(CODE.search(text)[0], everywhere=True))

    def batches_of(self, actions_too):
        """Os pedidos com várias partes, com os campos que os módulos da versão declaram."""
        with self.fixture.optional("captura em lote"):
            from tasks_runtime.batch import ITEM_KEYS
            keys = [key for key in ITEM_KEYS if key not in ("id", "tipo", "size", "chave", "nivel", "pessoal", "prioridade")]
            targets = {"%s de card %s" % (key, "novo" if new else "que existe"): (key, new) for new in (True, False) for key in keys}
            make = lambda target, text: self.item(targets[target][0], text, targets[target][1])
            impossible = dict(self.item("titulo", "Card impossivel", True), pai="nao-existe")
            if not actions_too:
                self.probe("task capture", targets, lambda target, text: self.batch("capture", dict(itens=[make(target, text)]), "--apply"), self.restricted)
                self.halves("task capture", targets, lambda target, text: self.batch("capture", dict(itens=[make(target, text), impossible]), "--apply"))
                return
            with self.fixture.optional("lote de ações"):
                from tasks_runtime.lote import FIELDS
                actions = {"%s.%s" % (kind, field): (kind, field) for kind, fields in FIELDS.items() for field in fields if field not in ("card", "coluna")}
                nested = [field for fields in FIELDS.values() for field in fields if field == "lote"]
                actions.update({"%s.%s" % (kind, target): (kind, target) for kind, fields in FIELDS.items() if nested and "lote" in fields for target in targets})

                def action(target, text):
                    kind, field = actions[target]
                    full = {key: self.value(key, "texto comum") for key in FIELDS[kind] if key in ("card", "titulo", "texto", "destino")}
                    if field in targets:
                        return dict(acao=kind, lote=dict(itens=[make(field, text)]))
                    return dict(full, acao=kind, **{field: self.value(field, text)})
                for kind in [kind for kind, fields in FIELDS.items() if "lote" not in fields]:  # cada ação responde por si: o que uma recusa não obriga a outra
                    self.probe("task lote", [target for target in actions if actions[target][0] == kind],
                               lambda target, text: self.batch("lote", [action(target, text)]), self.restricted)
                self.halves("task lote", actions, lambda target, text: self.batch("lote", [
                    action(target, text), dict(acao="mover", card="@99999", coluna=self.column)]))

    # Tela ---------------------------------------------------------------------
    def saves(self):
        """O salvamento do quadro, com os campos que a edição declara."""
        from tasks_runtime import editing
        fields = [key for key in editing.EDITABLE if self.value(key, "x") == "x" or key in ("descricao", "dependencias")]
        targets = {"campos." + key: key for key in fields if key != "dependencias"}
        targets.update({"registro": None, "arquivar": None, "complemento": None})
        with Running(self.fixture, "gravacoes", source=self.root) as running:
            from tasks_runtime.store import TaskStore
            store = TaskStore(running.root, [TERM])

            def body(target, text):
                current = store.get(self.cards[1])
                change = dict(id=self.cards[1], revision=current["revision"])
                if target == "complemento":
                    return dict(complementos=[dict(id=self.cards[1], texto=text)])
                change.update({target: text} if targets[target] is None else dict(campos={targets[target]: self.value(targets[target], text)}))
                return dict(tarefas=[change])

            def call(target, text, extra=()):
                if target == "arquivar" and not extra and text.startswith("texto comum"):
                    return True  # arquivar de verdade tiraria o card dos testes seguintes
                value = body(target, text)
                value["tarefas"] = [*value.get("tarefas", ()), *extra]
                self.tried += 1
                return running.ask("/api/salvar", value)[0] == 200
            self.probe("POST /api/salvar", targets, call, self.restricted)
            self.halves("POST /api/salvar", targets, lambda target, text: call(target, text, [dict(id=self.cards[0], revision="outra", campos=dict(ordem=1))]))

    def posts(self):
        """As outras rotas de escrita, com cada ação que o código delas compara."""
        with self.fixture.optional("fatores da calibração"):
            from tasks_runtime import calibration
            factors = list(calibration.FACTORS)[:1]
        shapes = dict(tarefa=self.cards[0], escopo="loja/site", fatores=factors, base64="dGV4dG8gY29tdW0=", chave="0123456789abcdef", vagas=1,
                      ligado=True, memoria="kn-inventada", conferido=True, pasta="docs", pagina="docs/pagina-1.md")
        from tasks_runtime.store import TaskStore
        with Running(self.fixture, "escritas", source=self.root) as running:
            store = TaskStore(running.root, [TERM])
            for route, (fields, actions) in declared_posts(Path(sys.modules["tasks_runtime"].__file__).parent).items():
                status, own = running.ask(route)
                own = [value for (_, key), values in pool_of({route: own} if status == 200 else {}).items() if key in ("id", *fields) for value in values]
                named = [key for key in ("id", "vez") if key in fields]
                free = [key for key in sorted(fields) if key not in shapes and key not in named and key not in ("revision", "revisao") and self.value(key, "x") == "x"]

                def body(action, full, given, target=None, text=None):
                    common = self.neutral()  # diferente a cada pedido: nome repetido é recusado por outro motivo
                    found = {key: shapes[key] for key in fields if key in shapes}
                    found.update({key: text if key == target else common for key in free if full or key == target})
                    found.update({key: given for key in named if given})
                    if "base64" in fields:
                        found["nome"] = "%s.md" % (text if target == "nome" else common)
                    if "revision" in fields:
                        found["revision"] = store.get(self.cards[0])["revision"]
                    return dict(found, **(dict(acao=action) if action else {}))

                ways = [(full, given) for given in ((None, "11111111-2222-4333-8444-555555555555", *dict.fromkeys(own[:12])) if named else (None,)) for full in (True, False)]
                done, unknown = False, running.ask(route, body("zzz", *ways[-1]))
                for action in actions:
                    if action and running.ask(route, body(action, *ways[-1])) == unknown and running.ask(route, body(action, *ways[0])) == unknown:
                        continue  # a palavra não é ação desta rota
                    way = next((way for way in ways if running.ask(route, body(action, *way))[0] == 200), None)
                    if way:
                        done = True
                        self.probe("POST %s%s" % (route, " (%s)" % action if action else ""), free,
                                   lambda target, text: running.ask(route, body(action, *way, target, text))[0] == 200, self.restricted)
                if not done:
                    self.fixture.missing.append(("POST " + route, "nenhum pedido inventado foi aceito"))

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
    check_filter(report, fixture.secrets, free, fresh)
    check_links(report, fixture.hidden, work, fresh)
    check_kept(report, fixture.secrets, known, live, fresh)
    return free


def routes_with_id(report, fixture, reader, step, with_id):
    """As rotas que pedem id, ou as que pedem parâmetro: filtro."""
    with Running(fixture, "livre") as running:
        simple = answered(reader, running, words=False)
        step("rotas sem id")
        found = reader.deep(running, simple, with_id)
    step("rotas com id" if with_id else "rotas com parâmetro")
    fixture.write_terms(OTHER_TERM, TERM)
    with Running(fixture, "restrita") as running:
        check_filter(report, fixture.secrets, found, reader.deep(running, simple, with_id))
    step("com o termo")
    fixture.missing += [(name, "não respondeu a nenhum pedido com a base inventada") for name in reader.untested(dict(simple, **found), with_id)]
    return found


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
    reading, steps = part in ("respostas", "detalhes", "parâmetros"), [time.time()]

    def step(name):
        steps.append(time.time())
        say("  %s: %.0f s" % (name, steps[-1] - steps[-2]))
    fixture.build() if reading else fixture.prepare(part == "escritas")
    step("base")
    if reading:
        reader = Reader(scripts)
        free = plain_routes(report, fixture, reader, step) if part == "respostas" else routes_with_id(report, fixture, reader, step, part == "detalhes")
        done = "%d rotas de leitura" % len(free)
        fixture.absent += sorted(reader.absent)
    else:
        writer = Writer(fixture, report, part == "escritas")
        if part == "capturas":
            writer.batches_of(False)
        elif part == "lotes":
            writer.batches_of(True)
        elif part == "quadro":
            writer.saves()
        elif part == "escritas":
            writer.posts()
        elif part == "memória":
            with fixture.optional("lote da memória"):
                writer.memory()
        else:
            writer.every_command("task", writer.tasks_main, ["--config", writer.config], writer.restricted)
        done = "%d gravações" % writer.tried
        if writer.idle:
            say("Comandos que só leem ou que a base inventada não fez gravar; não mudam a saída: " + ", ".join(writer.idle))
        if not any(guarded for _, _, guarded, _ in writer.operations) and (writer.operations or not fixture.absent):
            fixture.missing.append(("gravação, " + part, "nenhum campo recusou dado, então não há o que comparar"))
    say("Testado em %s: %s, em %d s." % (part, done, time.time() - started))
    if fixture.absent:
        say("Não existe nesta versão: " + "; ".join(fixture.absent))
    for what, why in fixture.missing:
        say("NAO TESTADO: %s: %s" % (what, why))
    report.show(version, named(part))
    return FOUND if report.items else UNTESTED if fixture.missing else CLEAN


def named(part):
    return "%d/%d" % (PARTS.index(part) + 1, len(PARTS))


def clean(base):
    """Apaga a base. No Windows, um arquivo recém-fechado pode ficar preso por um instante."""
    for _ in range(20):
        shutil.rmtree(base, ignore_errors=True)
        if not os.path.exists(base):
            return
        time.sleep(0.1)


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


def run_part(version, part, keep):
    """Uma parte num processo próprio, com base própria e tempo contado."""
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
    results = [run_part(version, part, args.manter) for part in ([args.parte] if args.parte else PARTS)]
    code = FOUND if FOUND in results else UNTESTED if UNTESTED in results else CLEAN
    say("Resultado: " + {FOUND: "acusou", UNTESTED: "não consegui testar tudo; isto não é aprovação", CLEAN: "nada acusado"}[code])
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
