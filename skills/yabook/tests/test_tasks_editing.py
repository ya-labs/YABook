import compileall
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, events, fmt, server, sheet
from tasks_runtime.commands import Tasks
from tasks_runtime.store import Conflict, TaskStore, scaffold
from test_tasks_store import GIT_ENV

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "yabook_tasks.py"


class EditingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = patch.dict(os.environ, GIT_ENV)
        self.env.start()
        self.root = self.base / "dados"
        scaffold(self.root)
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-q", "-m", "inicio"], check=True)
        self.terms = self.base / "termos.txt"
        self.terms.write_text("ClienteSecreto\n", encoding="utf-8")
        self.confidential = self.base / "confidencial"
        self.confidential.mkdir()
        self.cfg = dict(machine="trabalho", confidential=str(self.confidential))
        self.store = TaskStore(self.root, str(self.terms))
        tasks = Tasks(self.store, self.cfg)
        tasks.add("projeto", "Melhorias", projeto="2468", nivel="epico")
        tasks.add("issue", "Agenda", issue=["org/app#12"], pai="projeto-2468")
        tasks.add("tarefa", "Revisar layout")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def rev(self, identifier):
        return self.store.get(identifier)["revision"]

    def log(self):
        return subprocess.run(["git", "-C", str(self.root), "log", "--format=%s"], capture_output=True, text=True, encoding="utf-8").stdout.splitlines()

    def test_dependencies_batch_rejects_cycles_before_writing(self):
        a, b = "issue-agenda", "tarefa-revisar-layout"
        rev_a, rev_b = self.rev(a), self.rev(b)
        body = dict(tarefas=[
            dict(id=a, revision=rev_a, campos=dict(dependencias=[b])),
            dict(id=b, revision=rev_b, campos=dict(dependencias=[a])),
        ])
        with self.assertRaisesRegex(ValueError, "ciclo"):
            editing.save(self.store, self.cfg, body)
        self.assertEqual((self.rev(a), self.rev(b)), (rev_a, rev_b))
        body["tarefas"].pop()
        editing.save(self.store, self.cfg, body)
        self.assertEqual(self.store.get(a)["data"]["dependencias"], [b])

    def test_archive_saves_reason_and_changes_without_removing_data(self):
        identifier = "tarefa-revisar-layout"
        tasks = Tasks(self.store, self.cfg)
        tasks.edit(identifier, append="Parte entregue")
        tasks.log(identifier, 1, "Atividade registrada")
        tasks.update_materials(identifier, uploads=[dict(nome="notas.txt", local=False, base64="dGVzdGU=")])
        version = self.rev(identifier)
        for fields, message in [
            (dict(arquivar=" "), "motivo"),
            (dict(campos=dict(coluna="arquivado")), "motivo"),
            (dict(arquivar="ClienteSecreto"), "confidencial"),
        ]:
            with self.assertRaisesRegex(ValueError, message):
                editing.save(self.store, self.cfg, dict(tarefas=[dict(id=identifier, revision=version, **fields)]))
            self.assertEqual(self.rev(identifier), version)
        change = dict(id=identifier, revision=version, arquivar="Escopo retirado",
                      campos=dict(titulo="Layout original"), registro="Decisão registrada")
        result = editing.save(self.store, self.cfg, dict(tarefas=[change]))
        data = self.store.get(identifier)
        self.assertEqual((data["data"]["coluna"], data["data"]["titulo"]), ("arquivado", "Layout original"))
        self.assertEqual(len(data["data"]["anexos"]), 1)
        self.assertEqual(sheet.recorded_hours_by_task(self.root)[identifier]["informado"], 1)
        for text in ("Parte entregue", "Decisão registrada", "Arquivada: Escopo retirado"):
            self.assertIn(text, data["body"])
        archive = next(event for event in events.read_all(self.root) if event["acao"] == "arquivar")
        self.assertEqual((archive["motivo"], archive["origem"]), ("Escopo retirado", "quadro"))
        self.assertIn(archive["id"], result["eventos"])
        with self.assertRaises(Conflict):
            editing.save(self.store, self.cfg, dict(tarefas=[change]))
        change["revision"] = self.rev(identifier)
        with self.assertRaisesRegex(ValueError, "já arquivada"):
            editing.save(self.store, self.cfg, dict(tarefas=[change]))

    def test_create_card_from_the_board_validates_before_writing(self):
        before = self.store.list()
        for item, message in [(dict(titulo="  "), "título"), ({}, "título"), ("Texto", "título"), (dict(titulo="Falar com ClienteSecreto"), "confidencial"),
                              (dict(titulo="Regar", prazo="12 de nunca"), ""), (dict(titulo="Regar", frente="inexistente"), "Frente")]:
            # o primeiro item é bom: nem ele entra quando o outro não passa
            with self.subTest(item=item), self.assertRaisesRegex(ValueError, message):
                editing.save(self.store, self.cfg, dict(criar=[dict(titulo="Podar"), item]))
        self.assertEqual(len(self.store.list()), len(before))
        result = editing.save(self.store, self.cfg, dict(criar=[dict(titulo=" Regar  os vasos ", prazo="2027-01-12")]))
        created = result["aplicadas"][0]
        data = self.store.get(created["id"])["data"]
        self.assertEqual((created["acao"], data["titulo"], str(data["prazo"]), data.get("frente_dona")), ("criada", "Regar os vasos", "2027-01-12", None))
        self.assertIn("card criado", result["resumo"])
        self.assertEqual(next(event for event in events.read_all(self.root) if event["acao"] == "criar" and event["tarefa"] == created["id"])["origem"], "quadro")

    def test_repeated_request_returns_the_same_card_even_at_the_same_time(self):
        import threading
        body, results = dict(criar=[dict(titulo="Regar os vasos", pedido="0f8a1c2e-0001")]), []
        threads = [threading.Thread(target=lambda: results.append(editing.save(self.store, self.cfg, body))) for _ in range(4)]
        [thread.start() for thread in threads]
        [thread.join() for thread in threads]
        self.assertEqual(len({result["aplicadas"][0]["id"] for result in results}), 1)
        self.assertEqual(len(results), 4)
        cards = [item for item in self.store.list() if item["data"]["titulo"] == "Regar os vasos"]
        self.assertEqual(len(cards), 1)
        self.assertEqual({result["aplicadas"][0]["revision"] for result in results}, {cards[0]["revision"]})
        self.assertNotIn("pedido", cards[0]["data"])
        created = self.store.get(cards[0]["data"]["id"])["revision"]
        Tasks(self.store, self.cfg).edit(cards[0]["data"]["id"], dict(titulo="Regar os vasos da varanda"))
        again = editing.save(self.store, self.cfg, body)["aplicadas"][0]
        self.assertEqual((again["titulo"], again["revision"]), ("Regar os vasos da varanda", created))
        with self.assertRaises(Conflict):  # desfazer com a revisão da criação não passa por cima da edição
            editing.save(self.store, self.cfg, dict(tarefas=[dict(id=again["id"], revision=again["revision"], arquivar="Desfeito")]))
        Tasks(self.store, self.cfg).edit(again["id"], dict(titulo="Regar os vasos"))
        event = next(item for item in events.read_all(self.root) if item.get("pedido"))
        self.assertNotIn("Regar", str(event.get("titulo", "")) + event["pedido"])
        editing.save(self.store, self.cfg, dict(criar=[dict(titulo="Regar os vasos", pedido="0f8a1c2e-0002")]))
        self.assertEqual(len([item for item in self.store.list() if item["data"]["titulo"] == "Regar os vasos"]), 2)
        with self.assertRaisesRegex(ValueError, "Chave"):
            editing.save(self.store, self.cfg, dict(criar=[dict(titulo="Podar", pedido="Podar a roseira")]))

    def test_slow_commit_is_a_warning_and_not_an_error(self):
        import subprocess
        from unittest.mock import patch
        run = subprocess.run

        def slow(command, *args, **options):
            if "commit" in command:
                raise subprocess.TimeoutExpired(command, 20)
            return run(command, *args, **options)
        with patch.object(editing.subprocess, "run", slow):
            result = editing.save(self.store, self.cfg, dict(criar=[dict(titulo="Regar os vasos")]))
        self.assertIn("Arquivos gravados, mas o commit falhou", result["aviso"])
        self.assertEqual(result["aplicadas"][0]["titulo"], "Regar os vasos")

    def test_sheet_does_not_accept_free_activity_entries(self):
        before = self.store.get("issue-agenda")
        body = dict(apontamentos=[dict(codigo="9001", minutos=20)], tarefas=[
            dict(id="issue-agenda", revision=before["revision"], campos=dict(titulo="Não gravar"))])
        with self.assertRaises(ValueError):
            editing.save(self.store, self.cfg, body)
        self.assertEqual(self.store.get("issue-agenda")["revision"], before["revision"])

    def test_save_moves_edits_commits_and_leaves_board_events_pending(self):
        body = dict(tarefas=[
            dict(id="issue-agenda", revision=self.rev("issue-agenda"), campos=dict(coluna="andamento", proximo_passo="Publicar"),
                 registro="Layout aprovado"),
            dict(id="tarefa-revisar-layout", revision=self.rev("tarefa-revisar-layout"), campos=dict(ordem=5, pessoal=False)),
        ])
        result = editing.save(self.store, self.cfg, body)
        data = self.store.get("issue-agenda")
        self.assertEqual((data["data"]["coluna"], data["data"]["proximo_passo"]), ("andamento", "Publicar"))
        self.assertIn("Layout aprovado", data["body"])
        self.assertEqual(self.store.get("tarefa-revisar-layout")["data"]["pessoal"], False)
        self.assertEqual(self.log()[0], editing.COMMIT_MESSAGE)
        self.assertTrue(result["commit"])
        pending = {e["id"]: e["acao"] for e in events.pending(self.root)}
        self.assertEqual(set(result["eventos"]), set(pending))
        # Agenda em andamento leva o épico pai junto (#339): mais um mover e o registro no épico.
        self.assertEqual(sorted(pending.values()), ["editar", "editar", "editar", "mover", "mover", "reordenar"])
        self.assertEqual(self.store.get("projeto-2468")["data"]["coluna"], "andamento")
        self.assertIn("Backlog → Em andamento", result["resumo"])
        self.assertIn("task review", result["resumo"])
        # Desmarcar volta ao cálculo
        editing.save(self.store, self.cfg, dict(tarefas=[dict(id="tarefa-revisar-layout", revision=self.rev("tarefa-revisar-layout"),
                                                               campos=dict(pessoal=None))]))
        self.assertNotIn("pessoal", self.store.get("tarefa-revisar-layout")["data"])

    def test_stale_revision_refuses_everything(self):
        stale = self.rev("issue-agenda")
        Tasks(self.store, self.cfg).edit("issue-agenda", dict(proximo_passo="Mudou no agente"))
        body = dict(tarefas=[dict(id="tarefa-revisar-layout", revision=self.rev("tarefa-revisar-layout"), campos=dict(coluna="testes")),
                             dict(id="issue-agenda", revision=stale, campos=dict(coluna="testes"))])
        with self.assertRaises(Conflict) as error:
            editing.save(self.store, self.cfg, body)
        self.assertEqual(error.exception.ids, ["issue-agenda"])
        self.assertEqual(self.store.get("tarefa-revisar-layout")["data"]["coluna"], "backlog")
        self.assertEqual(self.store.get("issue-agenda")["data"]["proximo_passo"], "Mudou no agente")

    def test_terms_refuse_and_complement_moves_text_locally(self):
        body = dict(tarefas=[dict(id="issue-agenda", revision=self.rev("issue-agenda"),
                                  campos=dict(proximo_passo="Validar na base do ClienteSecreto"), registro="ok")],
                    colunas=[dict(id="testes", nome="Validação")])
        with self.assertRaises(editing.TermsFound) as error:
            editing.save(self.store, self.cfg, body)
        self.assertEqual(error.exception.hits[0]["campo"], "proximo_passo")
        self.assertEqual(fmt.loads((self.root / "quadro.yml").read_text(encoding="utf-8"))["colunas"][3]["nome"], "Testes")
        body["tarefas"][0]["campos"]["proximo_passo"] = None
        body["complementos"] = [dict(id="issue-agenda", texto="proximo_passo: Validar na base do ClienteSecreto")]
        editing.save(self.store, self.cfg, body)
        self.assertIn("ClienteSecreto", (self.confidential / "tarefas" / "issue-agenda.md").read_text(encoding="utf-8"))
        self.assertNotIn("ClienteSecreto", self.store.get("issue-agenda")["body"])
        home = dict(machine="casa", confidential=str(self.base / "ausente"))
        with self.assertRaises(ValueError):
            editing.save(self.store, home, dict(complementos=[dict(id="issue-agenda", texto="x")]))

    def test_rename_column_keeps_role(self):
        result = editing.save(self.store, self.cfg, dict(colunas=[dict(id="testes", nome="Validação")]))
        columns = {c["id"]: c for c in self.store.columns()}
        self.assertEqual((columns["testes"]["nome"], columns["testes"]["papel"]), ("Validação", "validacao"))
        self.assertEqual(result["aplicadas"][0]["acao"], "coluna")
        self.assertEqual(events.pending(self.root)[0]["acao"], "renomear-coluna")
        for bad in (dict(colunas=[dict(id="nada", nome="X")]), dict(colunas=[dict(id="testes", nome=" ")]), dict()):
            with self.assertRaises(ValueError):
                editing.save(self.store, self.cfg, bad)

    def test_legacy_confirmation_request_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "não é mais suportada"):
            editing.save(self.store, self.cfg, dict(ficha=dict(data="2026-11-11", linhas=[], extras=[])))

    def test_site_correction_removes_only_the_selected_window(self):
        day = "2026-11-11"
        path = self.root / "horas" / "2026-11-casa.jsonl"
        path.write_text("\n".join(json.dumps(dict(tipo="janela", data=day, janela=hour, tarefa="issue-agenda"))
                                  for hour in ("08:00", "08:15")) + "\n", encoding="utf-8")
        correction = dict(data=day, janela="08:00", tarefa="issue-agenda", ignorar=True)
        result = editing.save(self.store, self.cfg, dict(correcoes=[correction]))
        self.assertEqual(result["aplicadas"][0]["acao"], "correcao")
        self.assertEqual(sheet.day_sheet(self.store, day)["linhas"][0]["estimado"], 0.25)
        self.assertEqual(events.pending(self.root)[0]["acao"], "corrigir-janelas")
        with self.assertRaises(ValueError):
            editing.save(self.store, self.cfg, dict(correcoes=[dict(correction, janela="09:00")]))

    def test_tree_violation_is_refused_before_writing(self):
        body = dict(tarefas=[dict(id="tarefa-revisar-layout", revision=self.rev("tarefa-revisar-layout"), campos=dict(coluna="testes")),
                             dict(id="projeto-2468", revision=self.rev("projeto-2468"), campos=dict(nivel="historia"))])
        with self.assertRaises(ValueError):
            editing.save(self.store, self.cfg, body)
        self.assertEqual(self.store.get("tarefa-revisar-layout")["data"]["coluna"], "backlog")
        with self.assertRaises(ValueError):
            editing.save(self.store, self.cfg, dict(tarefas=[dict(id="issue-agenda", revision=self.rev("issue-agenda"), campos=dict(criada="x"))]))

    def test_links_are_saved_and_can_be_removed(self):
        identifier = "issue-agenda"
        address = "https://example.org/docs?q=1#secao"
        named = dict(url="https://example.org/apresentacao", nome="Guia: apresentação, seção #1")
        editing.save(self.store, self.cfg, dict(tarefas=[
            dict(id=identifier, revision=self.rev(identifier), campos=dict(links=[address, named])),
        ]))
        board = server.Board(self.store, self.cfg)
        detail = board.task(identifier)
        self.assertEqual(detail["data"]["links"], [address, named])
        card = next(item for item in board.state()["tarefas"] if item["id"] == identifier)
        self.assertEqual(card["links_total"], 2)
        self.assertNotIn("links", card)
        editing.save(self.store, self.cfg, dict(tarefas=[
            dict(id=identifier, revision=detail["revision"], campos=dict(links=[])),
        ]))
        self.assertNotIn("links", self.store.get(identifier)["data"])
        card = next(item for item in board.state()["tarefas"] if item["id"] == identifier)
        self.assertEqual(card["links_total"], 0)

    def test_completion_report_is_saved_and_validated_with_the_draft(self):
        identifier = "tarefa-revisar-layout"
        report = "## Resumo rápido\n\nLayout entregue.\n\n## Observações\n\nValidado no navegador."
        editing.save(self.store, self.cfg, dict(tarefas=[
            dict(id=identifier, revision=self.rev(identifier),
                 campos=dict(coluna="concluido", descricao="Ajustar layout.", relatorio_conclusao=report)),
        ]))
        board = server.Board(self.store, self.cfg)
        detail = board.task(identifier)
        self.assertEqual(detail["data"]["relatorio_conclusao"], report)
        self.assertEqual(detail["data"]["descricao"], "Ajustar layout.")
        self.assertNotIn(report, detail["body"])
        for invalid in (["Não é texto"], "ClienteSecreto"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                editing.save(self.store, self.cfg, dict(tarefas=[
                    dict(id=identifier, revision=detail["revision"], campos=dict(relatorio_conclusao=invalid)),
                ]))
            self.assertEqual(self.rev(identifier), detail["revision"])

    def test_invalid_links_refuse_the_entire_draft(self):
        before = self.store.get("tarefa-revisar-layout")
        for invalid in (["mailto:teste@example.org"], ["https://"], ["https://user:secret@example.org"],
                        ["https://example.org", dict(url="https://example.org", nome="Duplicado")],
                        [dict(url="https://example.org", nome=" ")], "https://example.org"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                editing.save(self.store, self.cfg, dict(tarefas=[
                    dict(id="tarefa-revisar-layout", revision=before["revision"], campos=dict(titulo="Não gravar")),
                    dict(id="issue-agenda", revision=self.rev("issue-agenda"), campos=dict(links=invalid)),
                ]))
            self.assertEqual(self.store.get("tarefa-revisar-layout")["revision"], before["revision"])

    def test_invalid_issue_in_the_second_task_refuses_everything(self):
        a, b = "issue-agenda", "tarefa-revisar-layout"
        before = self.rev(a), self.rev(b)
        body = dict(tarefas=[dict(id=a, revision=before[0], campos=dict(titulo="Agenda nova")),
                             dict(id=b, revision=before[1], campos=dict(issue="sem-numero"))])
        with self.assertRaisesRegex(ValueError, "Issue inválida"):
            editing.save(self.store, self.cfg, body)
        self.assertEqual((self.rev(a), self.rev(b)), before)

    def test_http_save_flow(self):
        srv = server.make_server(self.store, self.cfg, port=0, poll_seconds=0.1, writer=editing.handle)
        server.start_background(srv)
        port = srv.server_address[1]
        try:
            def call(method, path, body=None, token=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                headers = {"Content-Type": "application/json"}
                if token:
                    headers["X-YABook-Token"] = token
                conn.request(method, path, json.dumps(body) if body is not None else None, headers)
                response = conn.getresponse()
                payload = response.read()
                conn.close()
                return response.status, payload
            page = call("GET", "/")[1]
            token = re.search(rb'name="yabook-token" content="([^"]+)"', page).group(1).decode()
            ok = dict(tarefas=[dict(id="issue-agenda", revision=self.rev("issue-agenda"), campos=dict(coluna="testes"))])
            status, payload = call("POST", "/api/salvar", ok, token)
            self.assertEqual(status, 200, payload)
            self.assertIn("resumo", json.loads(payload))
            self.assertEqual(call("POST", "/api/salvar", ok, token)[0], 409)  # mesma revisão, agora antiga
            bad = dict(tarefas=[dict(id="issue-agenda", revision=self.rev("issue-agenda"), campos=dict(titulo="ClienteSecreto"))])
            status, payload = call("POST", "/api/salvar", bad, token)
            self.assertEqual(status, 422)
            self.assertTrue(json.loads(payload)["base_confidencial"])
            self.assertEqual(call("POST", "/api/outra", {}, token)[0], 404)
        finally:
            srv.stopping = True
            srv.shutdown()
            srv.server_close()


class StateModulesTest(unittest.TestCase):
    def test_the_board_state_does_not_load_the_heavy_screens(self):
        # processo separado: neste, outros testes já carregaram tudo
        code = """import sys, tempfile
sys.path.insert(0, sys.argv[1])
from tasks_runtime.server import Board
from tasks_runtime.store import TaskStore, scaffold
with tempfile.TemporaryDirectory() as tmp:
    scaffold(tmp)
    Board(TaskStore(tmp), dict(machine="casa", plano=dict(docs=tmp))).state()
heavy = ("agents_screen", "card_docs", "decisions", "front_plan", "recorded")
print(",".join(name for name in heavy if "tasks_runtime." + name in sys.modules))
"""
        result = subprocess.run([sys.executable, "-c", code, str(SCRIPT.parent)], check=True, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.stdout.strip(), "")


@unittest.skipUnless(Path("/proc/self/status").exists(), "medição de memória usa /proc")
class MemoryTest(unittest.TestCase):
    def test_server_memory_with_300_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dados"
            scaffold(root)
            store = TaskStore(root)
            for index in range(300):
                store.save(dict(id="tarefa-%d" % index, tipo="tarefa", titulo="Tarefa %d com texto de exemplo" % index,
                                coluna="backlog", proximo_passo="Passo %d" % index), "## Registro\n\n- 2026-11-11 10:00 — feito\n")
            config = Path(tmp) / "cfg.json"
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            config.write_text(json.dumps(dict(tasks=dict(root=str(root), machine="trabalho", port=port))))
            # Como no uso normal: sem isto, o servidor compila os módulos novos e a medida inclui essa memória.
            compileall.compile_dir(SCRIPT.parent, quiet=1)
            process = subprocess.Popen([sys.executable, str(SCRIPT), "--config", str(config), "board", "--serve"],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                process.stdout.readline()
                for _ in range(3):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    conn.request("GET", "/api/estado")
                    state = json.loads(conn.getresponse().read())
                    conn.close()
                self.assertEqual(len(state["tarefas"]), 300)
                time.sleep(0.2)
                rss = next(int(line.split()[1]) for line in Path("/proc/%d/status" % process.pid).read_text().splitlines()
                           if line.startswith("VmRSS"))
                self.assertLess(rss, 40 * 1024, "servidor usa %d kB" % rss)
            finally:
                process.terminate()
                process.wait(5)
                process.stdout.close()


if __name__ == "__main__":
    unittest.main()
