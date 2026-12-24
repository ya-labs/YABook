"""Aba Testes do Tasks (#915): histórico, falha nova, rodada em segundo plano e tela, com um executor falso e rápido."""
import http.client
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import editing, flow_tests, server
from tasks_runtime.store import TaskStore, scaffold
import test_tasks_site

FLOWS = '''raise SystemExit("o quadro não pode executar este arquivo")
def go(f):
    """O go da pessoa."""
def inicio(f):
    """Início da conversa."""
FLUXOS = {"go": dict(roda=go, tarefas=[]), "inicio": dict(roda=inicio)}
'''
# Espera o arquivo `solta` para terminar; `quebra` faz a rodada cair sem gravar resultado.
RUNNER = '''import json, pathlib, sys, time
here = pathlib.Path(__file__).parent
if (here / "quebra").exists(): raise SystemExit("faltou o git")
names = sys.argv[1:sys.argv.index("--saida")] or ["go", "inicio"]
print("passou  " + names[0] + "   0.1 s", flush=True)
limit = time.monotonic() + 20
while not (here / "solta").exists() and time.monotonic() < limit: time.sleep(0.02)
output = pathlib.Path(sys.argv[-1]); output.parent.mkdir(exist_ok=True)
output.write_text(json.dumps(dict(formato=1, quando="2026-12-24T10:00:00-03:00", codigo=dict(versao="0.0.0", revisao="abc", alterado=False),
    fluxos=[dict(id=n, nome=n, resultado="passou", duracao_s=0.1, falha=None, defeitos=[], indicadores={}) for n in names])))
'''


def result(day, state, revision, changed=False, **numbers):
    failure = dict(passo="go repetido", esperado="uma etapa", recebido="duas etapas") if state == "falhou" else None
    return dict(formato=1, quando="2026-12-%02dT10:00:00-03:00" % day, codigo=dict(versao="0.0.0", revisao=revision, alterado=changed),
                fluxos=[dict(id="go", nome="O go da pessoa.", resultado=state, duracao_s=1.5, falha=failure, defeitos=[], indicadores=numbers),
                        dict(id="isolamento", nome="Nada fora da casa.", resultado="passou", duracao_s=1, falha=None, defeitos=[], indicadores={})])


class FlowTestsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.folder = (self.base / "clone" / flow_tests.RUNNER).parent
        self.folder.mkdir(parents=True)
        (self.folder / "rodar.py").write_text(RUNNER, encoding="utf-8")
        (self.folder / "fluxos.py").write_text(FLOWS, encoding="utf-8")
        self.cfg = dict(testes=str(self.base / "clone"))
        state = patch.dict(flow_tests._run, clear=True)
        state.start()
        self.addCleanup(state.stop)
        self.addCleanup(self.finish)
        temporary = patch.object(flow_tests.tempfile, "gettempdir", return_value=str(self.base))
        temporary.start()
        self.addCleanup(temporary.stop)

    def finish(self):
        (self.folder / "solta").touch()
        if flow_tests._run:
            flow_tests._run["processo"].wait(20)

    def save(self, *results):
        (self.folder / "resultados").mkdir(exist_ok=True)
        for item in results:
            (self.folder / "resultados" / (item["quando"][:10] + ".json")).write_text(json.dumps(item), encoding="utf-8")

    def flow(self, name="go"):
        return next(item for item in flow_tests.overview(self.cfg)["fluxos"] if item["id"] == name)

    def test_new_failure_keeps_step_history_and_numbers_by_version(self):
        self.save(result(20, "passou", "aaa", hook_ms_mediano=900), result(21, "passou", "aaa", hook_ms_mediano=800),
                  result(22, "falhou", "bbb", hook_ms_mediano=700), result(23, "falhou", "bbb", True, hook_ms_mediano=600))
        (self.folder / "resultados/pela-metade.json").write_text('{"formato": 1', encoding="utf-8")
        flow = self.flow()
        self.assertEqual(flow["ultima"]["falha"], dict(passo="go repetido", esperado="uma etapa", recebido="duas etapas"))
        self.assertEqual((flow["passou_a_falhar"], flow["falha_desde"][:10], len(flow["historico"])), (True, "2026-12-22", 4))
        self.assertEqual([(v["codigo"]["revisao"], v["codigo"]["alterado"], v["indicadores"]["hook_ms_mediano"]) for v in flow["versoes"]],
                         [("aaa", False, 800), ("bbb", False, 700), ("bbb", True, 600)])
        never, extra = self.flow("inicio"), self.flow("isolamento")
        self.assertEqual((never["nome"], never["ultima"], never["rodavel"]), ("Início da conversa.", None, True))
        self.assertEqual((extra["rodavel"], extra["passou_a_falhar"]), (False, False))

    def test_run_without_numbers_keeps_the_ones_of_that_version(self):
        self.save(result(20, "passou", "aaa", hook_ms_mediano=900), result(21, "falhou", "aaa"))  # falhou no preparo
        self.assertEqual([item["indicadores"] for item in self.flow()["versoes"]], [dict(hook_ms_mediano=900)])

    def test_text_of_a_failure_is_not_read_as_progress(self):
        flow_tests.start(self.cfg, {})
        flow_tests._run["log"] = self.base / "outro.log"
        flow_tests._run["log"].write_text("falhou  go    1.0 s\n        recebido: a\npassou \npassou por aqui\npassou  inicio   12.5 s\n", encoding="utf-8")
        self.assertEqual(flow_tests.overview(self.cfg)["prontos"], ["go", "inicio"])

    def test_failure_since_the_first_run_is_not_new(self):
        self.save(result(20, "falhou", "aaa"))
        self.assertFalse(self.flow()["passou_a_falhar"])

    def test_run_happens_in_the_background_one_at_a_time(self):
        before = flow_tests.signature(self.cfg)
        self.assertTrue(flow_tests.start(self.cfg, dict(fluxos=["go"]))["rodando"])
        with self.assertRaisesRegex(ValueError, "em andamento"):
            flow_tests.start(self.cfg, {})
        limit = time.monotonic() + 20
        while not (progress := flow_tests.overview(self.cfg)).get("prontos") and time.monotonic() < limit:
            time.sleep(0.02)
        self.assertEqual((progress["rodando"], progress["fluxos_pedidos"], progress["prontos"]), (True, ["go"], ["go"]))
        self.finish()
        self.assertEqual((self.flow()["ultima"]["resultado"], self.flow("inicio")["ultima"]), ("passou", None))
        self.assertNotEqual(flow_tests.signature(self.cfg), before)

    def test_run_that_breaks_shows_the_reason(self):
        (self.folder / "quebra").touch()
        flow_tests.start(self.cfg, {})
        self.finish()
        data = flow_tests.overview(self.cfg)
        self.assertEqual((data["rodando"], data["erro"]), (False, "faltou o git"))

    def test_unknown_flow_and_missing_checkout_are_refused(self):
        for body in (dict(fluxos=["--codigo"]), dict(fluxos="go"), []):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "desconhecido"):
                flow_tests.start(self.cfg, body)
        self.assertEqual(flow_tests.overview(dict(testes=str(self.base / "nada"))), dict(disponivel=False))

    def test_checkout_is_found_among_the_configured_projects(self):
        config = self.base / "config.json"
        scaffold(self.base / "dados")
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.base / "dados")), projects={
            str(self.base / "outro"): ["A"], str(self.base / "clone"): ["B"]})), encoding="utf-8")
        cfg = yabook_tasks.open_store(config)[1]
        installed = self.base / "plugin/skills/yabook/scripts/tasks_runtime/flow_tests.py"  # o pacote não leva os testes
        with patch.object(flow_tests, "__file__", str(installed)):
            self.assertEqual(flow_tests.runner(cfg), self.folder / "rodar.py")

    def test_real_flows_are_listed(self):
        names = flow_tests.catalog(flow_tests.runner())
        self.assertEqual(len(names), 6)
        self.assertIn("aviso do aplicativo", names["go"])

    def test_routes_require_the_page_token(self):
        self.save(result(20, "passou", "aaa"))
        scaffold(self.base / "dados")
        site = server.make_server(TaskStore(self.base / "dados"), self.cfg, port=0, writer=editing.handle)
        server.start_background(site)
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)

        def ask(method, token, body=None):
            connection = http.client.HTTPConnection("127.0.0.1", site.server_address[1], timeout=10)
            connection.request(method, "/api/testes", body and json.dumps(body), {"X-YABook-Token": token})
            response = connection.getresponse()
            value = response.status, json.loads(response.read())
            connection.close()
            return value

        token = site.RequestHandlerClass.token
        self.assertEqual((ask("GET", "x")[0], ask("POST", "x", dict(fluxos=["go"]))[0]), (403, 403))
        self.assertEqual(ask("GET", token)[1]["fluxos"][0]["ultima"]["resultado"], "passou")
        self.assertEqual(ask("POST", token, dict(fluxos=["nada"]))[0], 400)
        self.assertEqual(ask("POST", token, dict(fluxos=["go"]))[0], 200)
        self.assertEqual(ask("GET", token)[0], 200)  # o quadro responde durante a rodada

    @unittest.skipUnless(shutil.which("node"), "Node.js necessário para validar o site")
    def test_screen_shows_step_expected_received_and_the_tested_code(self):
        self.save(result(20, "passou", "aaa"), result(22, "falhou", "bbb", True, hook_ms_mediano=700))
        text = test_tasks_site.TasksSiteTest().evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            const words = (node) => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) + " " : node ?? "";
            app.estado = { hoje: "2026-12-24" };
            words(tasks.fluxos.map((flow) => testRow(flow, tasks))) + testSummary(tasks.fluxos) + "|" + testSummary(tasks.fluxos.filter((flow) => flow.id === "isolamento"));
        """, flow_tests.overview(self.cfg))
        for expected in ("Passou a falhar em 22/12 10:00", "Passo go repetido", "Esperado uma etapa", "Recebido duas etapas",
                         "código bbb com alterações", "700", "1 com falha · 1 ainda não rodou|Tudo passou", "Ainda não rodou neste computador"):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
