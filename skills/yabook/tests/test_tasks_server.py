import contextlib
import datetime
import http.client
import io
import json
import re
import sys
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import events, server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class StartBackgroundTest(unittest.TestCase):
    def test_it_does_not_wait_the_default_half_second_to_stop(self):
        used = []

        class Site(ThreadingHTTPServer):
            def serve_forever(self, poll_interval=0.5):  # o padrão da biblioteca
                used.append(poll_interval)
                super().serve_forever(poll_interval)
        site = Site(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.addCleanup(site.server_close)
        thread = server.start_background(site)
        site.shutdown()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(used), 1)
        self.assertLessEqual(used[0], 0.1)  # confere o intervalo, não o relógio


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.confidential = self.base / "confidencial"
        (self.confidential / "tarefas").mkdir(parents=True)
        (self.confidential / "paginas").mkdir()
        (self.confidential / "paginas" / "cliente.md").write_text("detalhe confidencial", encoding="utf-8")
        (self.base / "fora.md").write_text("fora da base", encoding="utf-8")
        self.store = TaskStore(self.root)
        self.cfg = dict(machine="trabalho", confidential=str(self.confidential))
        tasks = Tasks(self.store, self.cfg)
        tasks.add("projeto", "Melhorias do aplicativo", projeto="2468", nivel="epico", coluna="andamento")
        tasks.add("issue", "Agenda </script>", issue=["org/app#12"], pai="projeto-2468", refs=["confidencial:paginas/cliente"])
        tasks.add("issue", "V1 pessoal", issue=["org/yabook#156"], nivel="epico", refs=["confidencial:../fora"])
        tasks.ask("Qual layout?", about="issue-agenda-script")
        (self.confidential / "tarefas" / "projeto-2468.md").write_text("complemento local", encoding="utf-8")
        self.server = server.make_server(self.store, self.cfg, port=0, poll_seconds=0.1)
        self.port = self.server.server_address[1]
        server.start_background(self.server)

    def tearDown(self):
        self.server.stopping = True
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = dict(headers or {})
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or "127.0.0.1:%d" % self.port)
        data = json.dumps(body).encode() if body is not None else None
        if data:
            headers.setdefault("Content-Type", "application/json")
            headers["Content-Length"] = str(len(data))
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.endheaders(data)
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        return response.status, response.getheader("Content-Type"), payload

    def get_json(self, path):
        status, _, payload = self.request("GET", path)
        return status, json.loads(payload)

    def test_memory_links_round_trip_and_reject_stale_revision(self):
        from memory_runtime.core import Vault
        from tasks_runtime import editing
        vault = Vault(self.base / "memoria")
        vault.bootstrap("demo")
        record = dict(id="M1", title="Memória de teste", scope=["Org"], content="Contexto",
                      state="hypothesis", application="Consulta")
        proposal = vault.prepare([dict(collection="records", id="M1", value=record)],
                                 dict(verdict="add", reason="Teste", utility="Consulta",
                                      application="Verificação", evidence_status="Hipótese"), "test")
        vault.apply(proposal["id"], proposal["approval_hash"])
        handler = self.server.RequestHandlerClass
        handler.board.cfg["memory_root"] = str(vault.root)
        handler.writer = staticmethod(editing.handle)
        headers = {"X-YABook-Token": handler.token}
        task = "issue-agenda-script"
        path = "/api/tarefa/" + task
        revision = self.get_json(path)[1]["revision"]
        body = dict(tarefa=task, memoria="M1", acao="vincular", revision=revision)
        self.assertEqual(self.get_json("/api/memorias")[0], 403)
        self.assertEqual(self.request("GET", "/api/memorias", headers=headers)[0], 200)
        self.assertEqual(self.request("POST", "/api/memorias", body, headers)[0], 200)
        self.assertEqual(self.request("POST", "/api/memorias", body, headers)[0], 409)
        detail = self.get_json(path)[1]
        self.assertEqual(detail["memorias"], [dict(id="M1", titulo="Memória de teste", disponivel=True, proposital=True)])
        status, data = self.get_json("/api/map")
        self.assertEqual(status, 200)
        memory = next(node for node in data["nodes"] if node["id"] == "own:M1")
        self.assertEqual([item["id"] for item in memory["tarefas"]], [task])
        self.assertEqual(self.request("GET", "/memoria?id=M1")[0], 200)
        body.update(acao="desvincular", revision=detail["revision"])
        self.assertEqual(self.request("POST", "/api/memorias", body, headers)[0], 200)
        updated = self.get_json("/api/map")[1]
        self.assertNotEqual(data["vinculos_revision"], updated["vinculos_revision"])
        memory = next(node for node in updated["nodes"] if node["id"] == "own:M1")
        self.assertFalse(memory["tarefas"])

    def test_state_has_tree_codes_and_confidential_flags(self):
        status, state = self.get_json("/api/estado")
        self.assertEqual(status, 200)
        tasks = {t["id"]: t for t in state["tarefas"]}
        self.assertEqual(tasks["issue-agenda-script"]["codigo"], "2468")
        self.assertEqual(tasks["issue-agenda-script"]["perguntas_abertas"], 1)
        self.assertEqual(tasks["issue-agenda-script"]["confidencial"], "disponivel")
        self.assertEqual(tasks["projeto-2468"]["confidencial"], "disponivel")
        self.assertEqual(tasks["issue-v1-pessoal"]["confidencial"], "bloqueado")  # referência fora da base
        self.assertTrue(tasks["issue-v1-pessoal"]["pessoal"])
        self.assertEqual({e["id"] for e in state["epicos"]}, {"projeto-2468", "issue-v1-pessoal"})
        self.assertTrue(state["base_confidencial"])
        question = next(t for t in state["tarefas"] if t["tipo"] == "pergunta")
        self.assertEqual((question["sobre"], question["papel"]), ("issue-agenda-script", "entrada"))
        self.assertEqual(tasks["projeto-2468"]["papel"], "ativo")
        self.assertEqual([q["id"] for q in state["perguntas"]], [question["id"]])
        self.assertEqual({e["id"]: e["historias"] for e in state["epicos"]}["projeto-2468"], 1)

    def test_task_detail_resolves_refs_only_inside_the_base(self):
        status, detail = self.get_json("/api/tarefa/issue-agenda-script")
        self.assertEqual(detail["referencias"], {"confidencial:paginas/cliente": "detalhe confidencial"})
        status, detail = self.get_json("/api/tarefa/issue-v1-pessoal")
        self.assertEqual(detail["referencias"], {"confidencial:../fora": None})
        status, detail = self.get_json("/api/tarefa/projeto-2468")
        self.assertEqual(detail["complemento"], "complemento local")
        self.assertEqual([f["id"] for f in detail["filhos"]], ["issue-agenda-script"])
        self.assertEqual(self.get_json("/api/tarefa/inexistente")[0], 404)

    def test_state_derives_column_entry_and_completion_from_move_events(self):
        board = server.Board(self.store, self.cfg)
        events.record(self.store.root, "casa", "agente", "mover", tarefa="issue-agenda-script", de="backlog", para="concluido")
        task = next(t for t in board.state()["tarefas"] if t["id"] == "issue-agenda-script")
        since = task.get("coluna_desde")
        if task["papel"] == "concluido":
            self.assertEqual(task["concluida_em"], since)
        self.assertTrue(since is None or since[:4].isdigit())
        events.record(self.store.root, "casa", "agente", "editar", tarefa="issue-agenda-script", campos=["registro"])
        again = next(t for t in board.state()["tarefas"] if t["id"] == "issue-agenda-script")
        self.assertEqual(again.get("coluna_desde"), since)

    def test_without_base_confidential_is_locked(self):
        board = server.Board(self.store, dict(machine="casa", confidential=str(self.base / "ausente")))
        tasks = {t["id"]: t for t in board.state()["tarefas"]}
        self.assertEqual(tasks["issue-agenda-script"]["confidencial"], "bloqueado")
        self.assertNotIn("complemento", board.task("projeto-2468"))

    def test_reference_base_prefix_and_path_boundaries(self):
        board = server.Board(self.store, self.cfg)
        # _ref_path devolve o caminho resolvido; no runner Windows o TEMP vem com nome curto (RUNNER~1).
        expected = (self.confidential / "paginas" / "cliente.md").resolve()
        self.assertEqual(board._ref_path("confidencial/paginas/cliente.md"), expected)
        self.assertEqual(board._ref_path("confidencial/paginas/cliente"), expected)
        self.assertEqual(board._ref_path("paginas/cliente"), expected)
        self.assertIsNone(board._ref_path("confidencial/../../fora.md"))
        self.assertIsNone(board._ref_path(str(self.base / "fora.md")))
        (self.confidential / "atalho.md").symlink_to(self.base / "fora.md")
        self.assertIsNone(board._ref_path("atalho"))
        self.assertIsNone(board._ref_path("confidencial/atalho.md"))

    def test_read_routes(self):
        for path in ("/api/ficha", "/api/ficha?semana=1", "/api/semana", "/api/historico?limite=5"):
            with self.subTest(path=path):
                self.assertEqual(self.get_json(path)[0], 200)
        self.assertEqual(len(self.get_json("/api/semana?data=2026-11-11")[1]["dias"]), 7)

    def test_metrics_route_filters_machine_and_lists_machines(self):
        import datetime
        today = datetime.date.today().isoformat()
        folder = self.store.root / "metricas"
        folder.mkdir(exist_ok=True)
        for machine, minutes in (("casa", 60), ("trabalho", 120)):
            (folder / (today[:7] + "-" + machine + ".jsonl")).write_text(json.dumps(dict(
                dia=today, maquina=machine, tarefas=dict(minutos=minutes), hook={}, memoria={})) + "\n", encoding="utf-8")
        status, data = self.get_json("/api/metricas?dias=7")
        self.assertEqual(status, 200)
        self.assertEqual((data["tarefas"]["horas"], data["maquinas_disponiveis"]), (3.0, ["casa", "trabalho"]))
        data = self.get_json("/api/metricas?dias=7&maquina=trabalho")[1]
        self.assertEqual((data["tarefas"]["horas"], data["maquina"]), (2.0, "trabalho"))
        self.assertEqual(self.get_json("/api/metricas?dias=x")[0], 400)

    def test_review_routes_list_and_link_issues_to_cards(self):
        folder = self.store.root / "revisoes"
        folder.mkdir()
        (folder / "2026-12-12-retro.md").write_text("# Revisão de 12/12/2026\n", encoding="utf-8")
        (folder / "2026-12-12-retro.json").write_text(json.dumps(dict(
            data="2026-12-12", cobertura=dict(de_pr=390, ate_pr=560),
            avaliadas=[dict(entrega="Agenda", avaliacao="parcial", issues=["org/app#12", "org/app#99"])],
            propostas=[dict(titulo="Medir", issue="org/app#12")])), encoding="utf-8")
        status, data = self.get_json("/api/revisoes")
        self.assertEqual((status, [row["nome"] for row in data["revisoes"]]), (200, ["2026-12-12-retro"]))
        self.assertEqual(data["revisoes"][0]["avaliacoes"], {"parcial": 1})
        status, data = self.get_json("/api/revisao/2026-12-12-retro")
        issues = data["registro"]["avaliadas"][0]["issues"]
        self.assertEqual((issues[0]["tarefa"]["id"], issues[1]["tarefa"]), ("issue-agenda-script", None))
        self.assertEqual(data["registro"]["propostas"][0]["tarefa"]["id"], "issue-agenda-script")
        self.assertTrue(data["documento"].startswith("# Revisão"))
        self.assertEqual(self.get_json("/api/revisao/..%2Fconfig")[0], 400)
        self.assertEqual(self.get_json("/api/revisao/2026-01-01-retro")[0], 404)

    def test_rejected_post_reads_the_body_before_answering(self):
        # Fechar o socket com corpo não lido envia RST e o cliente perde o 403.
        body = {"texto": "a" * 500_000}
        for _ in range(3):
            self.assertEqual(self.request("POST", "/api/salvar", body=body)[0], 403)
            self.assertEqual(self.request("POST", "/api/salvar", body=body, host="evil.example")[0], 403)

    def test_host_and_write_protection(self):
        self.assertEqual(self.request("GET", "/api/estado", host="evil.example:%d" % self.port)[0], 403)
        self.assertEqual(self.request("GET", "/api/estado", host="localhost:%d" % self.port)[0], 200)
        self.assertEqual(self.request("POST", "/api/salvar", body={})[0], 403)
        status, _, page = self.request("GET", "/")
        token = re.search(rb'name="yabook-token" content="([^"]+)"', page).group(1).decode()
        self.assertEqual(self.request("POST", "/api/salvar", body={}, headers={"X-YABook-Token": token,
                                                                               "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/salvar", body={}, headers={"X-YABook-Token": token})[0], 404)

    def test_static_shell(self):
        self.assertEqual(self.request("GET", "/manifest.webmanifest")[0], 404)  # sem PWA
        self.assertEqual(self.request("GET", "/sw.js")[0], 200)  # só desinstala o service worker antigo
        self.assertEqual(self.request("GET", "/../store.py")[0], 404)
        self.assertEqual(self.request("GET", "/server.py")[0], 404)

    def test_stream_announces_changes(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/stream")
        response = conn.getresponse()
        self.assertEqual(response.getheader("Content-Type").split(";")[0], "text/event-stream")
        self.assertIn(b"event: pronto", response.fp.readline() + response.fp.readline())
        time.sleep(0.15)
        Tasks(self.store, self.cfg).edit("projeto-2468", dict(proximo_passo="Novo passo"))
        deadline, seen = time.time() + 3, b""
        while time.time() < deadline and b"event: mudou" not in seen:
            seen += response.fp.readline()
        conn.close()
        self.assertIn(b"event: mudou", seen)

    def test_stream_shows_the_situation_of_the_computers(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("GET", "/api/stream")
        response = conn.getresponse()

        def heard():
            while response.fp.readline() != b"event: pcs\n":
                pass
            return json.loads(response.fp.readline().removeprefix(b"data: "))

        self.assertEqual(response.fp.readline(), b"event: pronto\n")  # sem a sincronização ligada, nenhum aviso vai à página
        now = datetime.datetime.now().astimezone()
        path = self.root / "situacao/casa.json"
        path.parent.mkdir()
        for notices, start in (([], "Casa em dia às "), ([dict(repositorio="docs", codigo="retido", desde=now.isoformat())],
                                                        "Casa: Docs com commit sem enviar")):
            partial = path.with_suffix(".parte")
            partial.write_text(json.dumps(dict(sincronizacao=dict(em=now.isoformat(), em_dia=now.isoformat(), avisos=notices))),
                               encoding="utf-8")
            partial.replace(path)
            shown = heard()
            self.assertTrue(shown["linhas"][0].startswith(start), shown)
            self.assertEqual(shown["alerta"], bool(notices))
        conn.close()

    def test_activity_routes_group_chats_by_task_and_guard_resume(self):
        from tasks_runtime import rounds
        when = datetime.datetime.now().astimezone()
        rounds.record(self.store, "trabalho", "projeto-2468", "claude", "chat-a", "", "Fiz a etapa 1.\n\nPróxima etapa: etapa 2", when)
        status, body = self.get_json("/api/conversas")
        self.assertEqual(status, 200)
        chat = body["conversas"]["projeto-2468"][0]
        self.assertEqual((chat["agente"], chat["estado"], chat["proxima_etapa"]), ("claude", "terminou", "etapa 2"))
        detail = self.get_json("/api/tarefa/projeto-2468")[1]
        self.assertEqual(detail["conversas"][0]["rodadas"][0]["resultado"], "Fiz a etapa 1.")
        self.assertEqual(self.request("GET", "/api/retomar/projeto-2468")[0], 403)
        token = self.server.RequestHandlerClass.token
        status, _, payload = self.request("GET", "/api/retomar/projeto-2468", headers={"X-YABook-Token": token})
        self.assertEqual(status, 200)
        text = json.loads(payload)["texto"]
        self.assertIn("# Retomar @1 Melhorias do aplicativo", text)
        self.assertIn("Fiz a etapa 1. Próxima etapa: etapa 2", text)

    def test_stream_announces_agent_activity_separately(self):
        from tasks_runtime import rounds
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/stream")
        response = conn.getresponse()
        self.assertIn(b"event: pronto", response.fp.readline() + response.fp.readline())
        time.sleep(0.15)
        rounds.record(self.store, "trabalho", "projeto-2468", "codex", "c", "", "Rodada.", datetime.datetime.now().astimezone())
        deadline, seen = time.time() + 3, b""
        while time.time() < deadline and b"event: conversas" not in seen:
            seen += response.fp.readline()
        conn.close()
        self.assertIn(b"event: conversas", seen)
        self.assertNotIn(b"event: mudou", seen)

    def test_static_export_embeds_data_without_server(self):
        result = server.Board(self.store, self.cfg).export(self.base / "saida")
        html = Path(result["arquivo"]).read_text(encoding="utf-8")
        self.assertIn("window.YABOOK_SNAPSHOT", html)
        self.assertNotIn('rel="manifest"', html)
        self.assertIn('src="data:image/svg+xml;base64,', html)
        self.assertIn('href="data:image/svg+xml;base64,', html)
        self.assertNotIn('src="icon.svg"', html)
        self.assertNotIn("Agenda </script>", html)  # fechamento de script escapado no JSON
        self.assertIn("Agenda <\\/script>", html)
        self.assertEqual(result["tarefas"], 4)

    def test_request_key_stays_out_of_the_history_and_of_the_export(self):
        from tasks_runtime import editing
        editing.save(self.store, self.cfg, dict(criar=[dict(titulo="Regar os vasos", pedido="0f8a1c2e-7777")]))
        status, _, body = self.request("GET", "/api/historico?limite=50")
        html = Path(server.Board(self.store, self.cfg).export(self.base / "saida")["arquivo"]).read_text(encoding="utf-8")
        self.assertEqual(status, 200)
        for text in (body if isinstance(body, str) else body.decode("utf-8"), html):
            self.assertIn("tarefa-regar-os-vasos", text)
            self.assertNotIn("0f8a1c2e-7777", text)

    def test_cli_board_output(self):
        config = self.base / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = yabook_tasks.main(["--config", str(config), "board", "--output", str(self.base / "copia.html")])
        self.assertEqual(code, 0)
        self.assertTrue((self.base / "copia.html").is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(yabook_tasks.main(["--config", str(config), "board"]), 1)


if __name__ == "__main__":
    unittest.main()
