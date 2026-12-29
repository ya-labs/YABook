"""Quadro de exemplo para os testes de tela: dados inventados, numa pasta temporária, com o servidor de verdade."""
import datetime
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

TESTES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TESTES.parent / "scripts"), str(TESTES)]
from tasks_runtime import conversations, editing, fronts, plan, rounds, routines, server, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

HOJE = datetime.date.today()
CHATS = {nome: "%s-1111-4111-8111-111111111111" % (str(n) * 8) for n, nome in enumerate(("relatorio", "duvida", "pedido", "antiga"), 1)}


def dia(dias):
    return (HOJE + datetime.timedelta(days=dias)).isoformat()


class Exemplo:
    """`with Exemplo() as base`: `base.url` é o endereço do quadro e `base.id` traz os cards pelo apelido."""

    def __enter__(self):
        self.pasta = tempfile.TemporaryDirectory(prefix="yabook-telas-", ignore_cleanup_errors=True)
        self.casa = Path(self.pasta.name).resolve()
        # Nada daqui lê ou grava a configuração, as conversas ou as contas da pessoa.
        casa = dict(GIT_ENV, YABOOK_CONFIG=str(self.casa / "config.json"), CLAUDE_CONFIG_DIR=str(self.casa / ".claude"),
                    CODEX_HOME=str(self.casa / ".codex"), APPDATA=str(self.casa / "appdata"), LOCALAPPDATA=str(self.casa / "local"),
                    XDG_CONFIG_HOME=str(self.casa / ".config"))
        self.trocas = [patch.dict(os.environ, casa), patch.object(Path, "home", return_value=self.casa),
                       patch("os.fsync")]  # base temporária: não precisa esperar o disco
        for troca in self.trocas:
            troca.start()
        self.servidor = None
        try:
            conversations._cache.clear()
            scaffold(self.casa / "dados")
            self.base = TaskStore(self.casa / "dados")
            self.cfg = dict(machine="casa")
            self.config = self.casa / "config.json"
            self.config.write_text(json.dumps(dict(tasks=dict(self.cfg, root=str(self.casa / "dados")))), encoding="utf-8")
            self.cards()
            self.semana()
            self.conversas()
            self.servidor = server.make_server(self.base, self.cfg, port=0, poll_seconds=0.1, writer=editing.handle, config=str(self.config))
            registrar = self.servidor.handle_error
            # O navegador larga pedidos ao trocar de página; qualquer outro erro do servidor aparece no teste.
            self.servidor.handle_error = lambda *dados: None if isinstance(sys.exc_info()[1], ConnectionError) else registrar(*dados)
            server.start_background(self.servidor)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        self.url = "http://127.0.0.1:%d/" % self.servidor.server_address[1]
        return self

    def __exit__(self, *_):
        if self.servidor:
            self.servidor.stopping = True
            self.servidor.shutdown()
            self.servidor.server_close()
        for troca in self.trocas:
            troca.stop()
        self.pasta.cleanup()

    def tarefas(self):
        return Tasks(self.base, self.cfg)

    def card(self, apelido):
        return self.base.get(self.id[apelido])["data"]

    def cards(self):
        for nome in ("Loja", "Entregas"):
            subjects.define(self.base, nome)
        novo = self.tarefas().add
        self.id = {}

        def criar(apelido, *campos, **extras):
            self.id[apelido] = novo(*campos, **extras)["id"]

        criar("epico", "projeto", "Reforma da loja", projeto="7001", nivel="epico", coluna="andamento", assunto="Loja")
        pai = dict(pai=self.id["epico"], nivel="historia")
        criar("vitrine", "issue", "Trocar a vitrine", coluna="andamento", prioridade=1, prazo=dia(0), issue=["exemplo/loja#11"], size=2,
              tipo_trabalho="feature", descricao="## Objetivo\n\nMostrar os produtos **novos**.\n\n- Fotos\n- Preços", proximo_passo="Escolher as fotos", **pai)
        criar("caixa", "issue", "Corrigir o caixa", coluna="pronto", prioridade=2, issue=["exemplo/loja#12"], tipo_trabalho="correcao", **pai)
        criar("frete", "issue", "Calcular o frete", coluna="backlog", prioridade=3, assunto="Entregas", issue=["exemplo/entregas#5"], prazo=dia(3))
        criar("espera", "issue", "Contratar o transporte", coluna="backlog", assunto="Entregas", aguardando="Resposta da transportadora")
        criar("chamado", "demanda", "Ajustar o relatório", demanda="900101", coluna="andamento", dependencias=[self.id["frete"]])
        criar("teste", "issue", "Revisar o cadastro", coluna="testes", issue=["exemplo/loja#13"])
        criar("pessoal", "tarefa", "Organizar a estante", coluna="backlog", pessoal=True)
        for n in range(7):
            criar("feito%d" % n, "tarefa", "Entrega antiga %d" % n, coluna="concluido", relatorio_conclusao="Entregue e conferido.")
        self.tarefas().ask("Qual cor usar na vitrine?", about=self.id["vitrine"])
        fronts.define(self.base, "Loja", plan=dict(frente="Loja", assunto="loja", fechado_em=dia(-1), documentos=[],
                      cards=[dict(card=self.card(nome)["numero"], titulo="x") for nome in ("vitrine", "caixa", "teste")]))

    def semana(self):
        tarefas = self.tarefas()
        for apelido, inicio, fim in (("vitrine", "08:00", "09:30"), ("chamado", "10:00", "10:45")):
            tarefas.log(self.id[apelido], inicio=inicio, fim=fim, day=dia(0))
        horas = self.casa / "dados" / "horas" / ("%s-casa.jsonl" % dia(0)[:7])
        with horas.open("a", encoding="utf-8") as saida:
            for janela in ("13:00", "13:30"):
                saida.write(json.dumps(dict(tipo="janela", data=dia(0), tarefa=self.id["caixa"], janela=janela)) + "\n")
        agora = datetime.datetime.now()
        for conta in plan.usage(self.base):
            plan.remove_account(self.base, "casa", conta["conta"])
        plan.add_account(self.base, "casa", "Conta exemplo")
        plan.record_usage(self.base, "casa", "Conta exemplo", used=40, renews=(agora + datetime.timedelta(days=3)).isoformat(" ", "minutes"),
                          short_used=20, short_renews=(agora + datetime.timedelta(hours=3)).isoformat(" ", "minutes"))
        routines.define(self.base, "casa", "Ideias do dia", "todo-dia 00:00", "agente")
        routines.register(self.base, "casa", "Ideias do dia", "Duas ideias novas", decision="Testar a vitrine azul?")

    def conversas(self):
        pasta = self.casa / ".claude" / "projects" / "exemplo"
        pasta.mkdir(parents=True)
        agora = datetime.datetime.now().astimezone()

        def gravar(nome, titulo, *turnos, minutos=5, entrada="cli", extra=()):
            linhas = []
            for n, (pedido, resposta) in enumerate(turnos):
                quando = lambda passo: (agora - datetime.timedelta(minutes=minutos + 2 * (len(turnos) - n) - passo)).isoformat()
                comum = dict(entrypoint=entrada, cwd=str(self.casa))
                linhas += [dict(comum, type="user", timestamp=quando(0), origin=dict(kind="human"), message=dict(role="user", content=pedido)),
                           dict(comum, type="assistant", timestamp=quando(1), message=dict(role="assistant", stop_reason="end_turn",
                                                                                             content=[dict(type="text", text=resposta)]))]
            linhas += [*extra, dict(type="custom-title", customTitle=titulo)]
            (pasta / (CHATS[nome] + ".jsonl")).write_text("".join(json.dumps(linha, ensure_ascii=False, separators=(",", ":")) + "\n"
                                                                  for linha in linhas), encoding="utf-8")

        longa = "Relatório ajustado.\n\n" + "\n\n".join("Parágrafo %d da resposta de exemplo." % n for n in range(40)) + "\n\nPróxima etapa: conferir os totais"
        gravar("relatorio", "Relatório da loja", ("Comece o relatório", "Comecei."), ("Ajuste o relatório", longa))
        rounds.record(self.base, "casa", self.id["chamado"], "claude", CHATS["relatorio"], str(pasta / (CHATS["relatorio"] + ".jsonl")), longa, agora - datetime.timedelta(minutes=5))
        gravar("duvida", "Dúvida sobre a estante", ("Qual madeira usar?", "Pinho serve."), minutos=20)
        pergunta = dict(type="assistant", timestamp=agora.isoformat(), entrypoint="cli", message=dict(role="assistant", stop_reason="tool_use", content=[
            dict(type="tool_use", id="t1", name="AskUserQuestion", input=dict(questions=[dict(question="Qual tamanho da vitrine?")]))]))
        gravar("pedido", "Medidas da vitrine", ("Veja as medidas", "Vou perguntar."), minutos=1, extra=[
            dict(type="user", timestamp=agora.isoformat(), entrypoint="cli", origin=dict(kind="human"), message=dict(role="user", content="Pode seguir")), pergunta])
