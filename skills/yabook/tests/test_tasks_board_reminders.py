import datetime
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, panel, reminders, server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class BoardRemindersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.cfg = dict(machine="trabalho")
        tasks = Tasks(self.store, self.cfg)
        tasks.add("projeto", "Geral", projeto="9001", coluna="andamento", nivel="epico")
        tasks.add("demanda", "Origem", demanda="1002", coluna="andamento")
        self.server = server.make_server(self.store, self.cfg, port=0, poll_seconds=0.1, writer=editing.handle)
        self.port = self.server.server_address[1]
        self.token = self.server.RequestHandlerClass.token
        server.start_background(self.server)
        self.addCleanup(self.stop)

    def stop(self):
        self.server.stopping = True
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"X-YABook-Token": self.token, "Content-Type": "application/json"} if data else {}
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        return response.status, payload

    def test_bell_lists_only_eligible_context_and_keeps_conversation_out(self):
        epic = reminders.create(self.root, "casa", "Aviso do planejamento", "epico:projeto-9001",
                                task="demanda-1002", store=self.store)
        reminders.create(self.root, "casa", "Para esta máquina", "maquina:trabalho")
        reminders.create(self.root, "casa", "Para a casa", "maquina:casa")
        reminders.create(self.root, "casa", "Só no chat", "conversa:claude:abc")
        future = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
        reminders.create(self.root, "casa", "Depois", "maquina:qualquer", due=future)
        status, data = self.request("GET", "/api/lembretes")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(item["texto"] for item in data["lembretes"]), ["Aviso do planejamento", "Para esta máquina"])
        item = next(entry for entry in data["lembretes"] if entry["id"] == epic["id"])
        self.assertEqual((item["item"]["id"], item["tarefa"]["id"]), ("projeto-9001", "demanda-1002"))

    def test_board_receives_the_next_due_moment_and_lists_the_reminder_only_then(self):
        self.assertIsNone(self.request("GET", "/api/lembretes")[1]["proximo"])
        now = datetime.datetime.now().astimezone()
        reminders.create(self.root, "casa", "Mais tarde", "maquina:trabalho", due=(now + datetime.timedelta(hours=3)).isoformat())
        first = reminders.create(self.root, "casa", "Antes", "maquina:trabalho", due=(now + datetime.timedelta(hours=1)).isoformat())
        reminders.create(self.root, "casa", "De outra máquina", "maquina:casa", due=(now + datetime.timedelta(minutes=5)).isoformat())
        data = self.request("GET", "/api/lembretes")[1]
        self.assertEqual(data["lembretes"], [])
        self.assertEqual(datetime.datetime.fromisoformat(data["proximo"]), datetime.datetime.fromisoformat(first["data"]))

    def test_agent_reminder_shows_front_author_and_chat_delivery(self):
        from tasks_runtime import agents
        agents.create(self.store, "claude", "casa", "chat-1", "demanda-1002")
        item = reminders.create(self.root, "casa", "Rever a janela", "agente:$1", store=self.store,
                                author=dict(agente_id=2, provedor="codex"))
        listed = self.request("GET", "/api/lembretes")[1]["lembretes"][0]
        self.assertEqual((listed["agente"]["numero"], listed["agente"]["frente"]["id"]), (1, "demanda-1002"))
        self.assertEqual((listed["entrega"], listed["autor"]["agente_id"]), (None, 2))
        self.request("POST", "/api/lembretes", dict(acao="aviso", ids=[item["id"]]))  # o quadro exibe antes do chat
        self.assertEqual(reminders.deliver(self.store, "trabalho", agent="claude", conversation="chat-1",
                                           agent_id=1)[0]["id"], item["id"])
        listed = self.request("GET", "/api/lembretes")[1]["lembretes"][0]
        self.assertEqual((listed["entrega"]["agente_id"], listed["entrega"]["provedor"]), (1, "claude"))
        plain = reminders.create(self.root, "casa", "Legado", "agente:claude")
        legacy = next(e for e in self.request("GET", "/api/lembretes")[1]["lembretes"] if e["id"] == plain["id"])
        self.assertNotIn("entrega", legacy)

    def test_agents_are_read_once_whatever_the_number_of_agent_reminders(self):
        from unittest import mock

        from tasks_runtime import agents
        for chat in ("chat-1", "chat-2", "chat-3"):
            agents.create(self.store, "claude", "casa", chat, "demanda-1002")
        for number in (1, 2, 3):
            reminders.create(self.root, "casa", "Rever %d" % number, "agente:$%d" % number, store=self.store)
        with mock.patch.object(agents, "all_agents", wraps=agents.all_agents) as reads:
            listed = self.request("GET", "/api/lembretes")[1]["lembretes"]
        self.assertEqual([item["agente"]["numero"] for item in listed], [1, 2, 3])
        self.assertEqual(reads.call_count, 1)

    def test_agent_of_another_machine_is_listed_without_warning_here(self):
        # #858: lembrete para `$1@casa` apitava no quadro do trabalho.
        from tasks_runtime import agents
        agents.create(self.store, "claude", "casa", "chat-1", "demanda-1002")
        agents.create(self.store, "claude", "trabalho", "chat-2", "demanda-1002")
        for text, target in (("Casa", "agente:$1@casa"), ("Trabalho", "agente:$2@trabalho")):
            reminders.create(self.root, "trabalho", text, target, store=self.store)
        for text, target in (("Sem máquina", "agente:$1"), ("Provedor", "agente:claude"), ("Máquina", "maquina:trabalho"),
                             ("Tarefa", "tarefa:demanda-1002")):
            reminders.create(self.root, "casa", text, target)

        def elsewhere():
            listed = self.request("GET", "/api/lembretes")[1]["lembretes"]
            return {item["texto"] for item in listed if item.get("outra_maquina")}, {item["texto"] for item in listed}

        marked, listed = elsewhere()
        self.assertEqual(marked, {"Casa"})
        self.assertEqual(listed, {"Casa", "Trabalho", "Sem máquina", "Provedor", "Máquina", "Tarefa"})
        self.cfg["machine"] = "casa"
        self.assertEqual(elsewhere()[0], {"Trabalho"})

    def test_agent_sheet_reads_context_and_triages_findings_from_the_board(self):
        # #738: ficha do agente pela chave do quadro, triagem com a regra da CLI e abertura contada.
        from tasks_runtime import agents, events
        data = agents.create(self.store, "claude", "casa", "chat-1", "demanda-1002")
        agents.update(self.store, 1, finding="hook lento", impact="latência")
        reminders.create(self.root, "casa", "Rever a janela", "agente:$1", store=self.store)
        status, sheet = self.request("GET", "/api/agente/casa-1.json")
        self.assertEqual(status, 200)
        self.assertEqual((sheet["chave"], sheet["frente"]["id"], sheet["achados"][0]["texto"]),
                         ("casa-1.json", "demanda-1002", "hook lento"))
        self.assertEqual([item["texto"] for item in sheet["lembretes"]], ["Rever a janela"])
        self.assertEqual(self.request("GET", "/api/agente/%241")[1]["chave"], "casa-1.json")
        self.assertEqual(self.request("POST", "/api/agente", dict(acao="abrir", agente="casa-1.json", origem="card"))[0], 200)
        status, error = self.request("POST", "/api/agente", dict(acao="triar", agente="casa-1.json", achado=1,
                                                                 resultado="tarefa", motivo="vale"))
        self.assertEqual(status, 400)
        self.assertIn("--tarefa", error["error"])
        status, _ = self.request("POST", "/api/agente", dict(acao="triar", agente="casa-1.json", achado=1,
                                                             resultado="anexado", motivo="cabe na demanda", tarefa="demanda-1002"))
        self.assertEqual(status, 200)
        self.assertEqual(self.request("GET", "/api/agente/casa-1.json")[1]["achados"], [])
        actions = [(e["acao"], e.get("analisado")) for e in events.read_all(self.root) if e["acao"].startswith("agente_")]
        self.assertEqual(actions, [("agente_ficha", True), ("agente_triar_quadro", True)])
        self.assertEqual(self.request("GET", "/api/agente/casa-9.json")[0], 400)
        self.assertEqual(data["numero"], 1)

    def test_agent_list_follows_the_front_scope_and_counts_openings_by_scope(self):
        # #739: Trabalho pela demanda ou projeto da frente, Pessoal pelo restante, épicos pela cadeia.
        from tasks_runtime import agents, events
        tasks = Tasks(self.store, self.cfg)
        child = tasks.add("tarefa", "Filha do épico", pai="projeto-9001", coluna="andamento")["id"]
        own = tasks.add("tarefa", "Estudo próprio", coluna="andamento")["id"]
        agents.create(self.store, "claude", "trabalho", "chat-1", child)
        agents.create(self.store, "codex", "trabalho", "chat-2", own)
        agents.update(self.store, 1, finding="ver o cache")
        reminders.create(self.root, "trabalho", "Rever", "agente:$2", store=self.store)
        items = {item["numero"]: item for item in self.request("GET", "/api/agentes")[1]["agentes"]}
        self.assertEqual((items[1]["frente"]["pessoal"], items[2]["frente"]["pessoal"]), (False, True))
        self.assertIn("projeto-9001", items[1]["frente"]["cadeia"])
        self.assertEqual((items[1]["achados_pendentes"], items[2]["lembretes_aguardando"]), (1, 1))
        self.assertEqual(items[2]["provedores"], ["codex"])
        agents.update(self.store, 2, conclude=True)  # concluído só com a opção
        self.assertEqual([item["numero"] for item in self.request("GET", "/api/agentes")[1]["agentes"]], [1])
        self.assertEqual(len(self.request("GET", "/api/agentes?concluidos=1")[1]["agentes"]), 2)
        self.request("POST", "/api/agente", dict(acao="lista", recorte="trabalho"))
        self.request("POST", "/api/agente", dict(acao="lista", recorte="inventado"))
        recortes = [e.get("recorte") for e in events.read_all(self.root) if e["acao"] == "agente_lista"]
        self.assertEqual(recortes, ["trabalho", "tudo"])

    def test_read_keeps_pending_and_conclude_from_board_is_counted(self):
        item = reminders.create(self.root, "casa", "Conferir base", "maquina:qualquer")
        self.assertEqual(self.request("POST", "/api/lembretes", dict(acao="aviso", ids=[item["id"]]))[0], 200)
        self.assertEqual(self.request("POST", "/api/lembretes", dict(acao="sino"))[0], 200)
        self.assertEqual(self.request("POST", "/api/lembretes", dict(acao="notificacao_permitida"))[0], 200)
        self.assertEqual(self.request("POST", "/api/lembretes", dict(acao="ler", id=item["id"]))[0], 200)
        listed = self.request("GET", "/api/lembretes")[1]["lembretes"]
        self.assertTrue(listed[0]["lido"])
        self.assertEqual(self.request("POST", "/api/lembretes", dict(acao="concluir", id=item["id"]))[0], 200)
        self.assertEqual(self.request("GET", "/api/lembretes")[1]["lembretes"], [])
        self.assertEqual(reminders.for_machine(self.root, "trabalho"), [])
        self.assertEqual(self.request("POST", "/api/lembretes", dict(acao="apagar"))[0], 400)
        counts = reminders.counts(self.root, "trabalho", datetime.date.today().isoformat())
        self.assertEqual(counts["quadro"], dict(aviso=1, sino=1, notificacao_permitida=1, concluidos=1))
        self.assertEqual(counts["exibidos"], 1)
        rendered = panel.render(panel.build([dict(dia=datetime.date.today().isoformat(), maquina="trabalho",
                                                   tarefas=dict(lembretes=counts))]))
        self.assertIn("1 aberturas pelo sino", rendered)
        self.assertNotIn("Conferir base", json.dumps(counts, ensure_ascii=False))

    def test_board_writes_need_token(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/lembretes", body=b"{}", headers={"Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()


if __name__ == "__main__":
    unittest.main()
