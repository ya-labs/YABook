import contextlib
import datetime
import io
import json
import os
import shlex
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_tasks
from tasks_runtime import capture, events
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks
from tasks_runtime.description import description_model
from tasks_runtime.store import Conflict, TaskStore, scaffold
from test_tasks_store import GIT_ENV

WHEN = datetime.datetime(2026, 11, 11, 14, 37, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))


def new_item(tipo, titulo, **fields):
    return dict(dict(tipo=tipo, titulo=titulo, descricao=description_model(), size=1), **fields)


def conversation():
    return dict(
        itens=[
            new_item("projeto", "Melhorias do aplicativo de vendas", chave="p", projeto="2468", estado="ativo",
                     registro="Levantamento dos itens concluído"),
            new_item("demanda", "Restrição de horário", chave="a", demanda="1001", projeto="2468",
                     issue="org/app#10", estado="concluido", registro="Publicado e validado"),
            new_item("demanda", "Boletos em PDF", chave="b", demanda="1002", projeto="2468",
                     estado="validacao", proximo_passo="Aguardar retorno do teste", complemento="Base de homologação X"),
            new_item("issue", "Relatório de agenda", chave="c", projeto="2468", issue=["org/app#12"],
                     estado="pronto", prazo="2026-11-27"),
        ],
        perguntas=[dict(texto="Qual layout usar no relatório de agenda?", sobre="c")],
        ativa="b",
        horas=[dict(tarefa="b", data="2026-11-10", horas=3, obs="testes")],
    )


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.terms = self.base / "termos.txt"
        self.terms.write_text("ClienteSecreto\nhostsecreto\n", encoding="utf-8")
        self.confidential = self.base / "confidencial"
        self.cfg = dict(machine="trabalho", confidential=str(self.confidential))
        self.store = TaskStore(self.root, str(self.terms))
        self.capture = Capture(self.store, self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def ids(self):
        return sorted(t["data"]["id"] for t in self.store.list())

    def test_plan_writes_nothing_and_apply_records_everything(self):
        plan = self.capture.plan(conversation())
        self.assertEqual([o["acao"] for o in plan["operacoes"]], ["criar"] * 4)
        self.assertEqual(self.ids(), [])
        result = self.capture.apply(conversation(), plan["approval_hash"])
        self.assertEqual(result["criadas"], ["projeto-2468", "demanda-1001", "demanda-1002", "issue-relatorio-de-agenda"])
        self.assertEqual(len(result["perguntas"]), 1)
        cols = {t["data"]["id"]: t["data"]["coluna"] for t in self.store.list()}
        self.assertEqual((cols["projeto-2468"], cols["demanda-1001"], cols["demanda-1002"], cols["issue-relatorio-de-agenda"]),
                         ("andamento", "concluido", "testes", "pronto"))
        question = next(t for t in self.store.list() if t["data"]["tipo"] == "pergunta")
        self.assertEqual(question["data"]["sobre"], "issue-relatorio-de-agenda")
        work = self.store.get("demanda-1001")
        self.assertEqual(work["data"]["descricao"], description_model())
        self.assertIn("Publicado e validado", work["body"])
        self.assertIn("Base de homologação X", (self.confidential / "tarefas" / "demanda-1002.md").read_text(encoding="utf-8"))
        self.assertNotIn("homologação X", self.store.get("demanda-1002")["body"])
        self.assertEqual(json.loads((self.root / "local" / "ativa.json").read_text(encoding="utf-8"))["id"], "demanda-1002")
        hours = [json.loads(l) for l in (self.root / "horas" / "2026-11-trabalho.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((hours[0]["tarefa"], hours[0]["horas"], hours[0]["data"]), ("demanda-1002", 3.0, "2026-11-10"))
        captured = [e for e in events.read_all(self.root) if e["acao"] == "capturar"]
        self.assertEqual(len(captured), 1)
        self.assertTrue(captured[0]["analisado"])

    def test_capture_persists_manual_time_range(self):
        batch = conversation()
        batch["horas"][0].pop("horas")
        batch["horas"][0].update(inicio="10:40", fim="12:00")
        plan = self.capture.plan(batch)
        self.assertEqual(plan["horas"][0]["horas"], 80 / 60)
        self.capture.apply(batch, plan["approval_hash"])
        line = (self.root / "horas" / "2026-11-trabalho.jsonl").read_text(encoding="utf-8").splitlines()[0]
        entry = json.loads(line)
        self.assertEqual((entry["inicio"], entry["fim"], entry["horas"]), ("10:40", "12:00", 80 / 60))

    def test_repeating_the_batch_does_not_duplicate(self):
        self.capture.apply(conversation())
        before = self.ids()
        plan = self.capture.plan(conversation())
        self.assertEqual({o["acao"] for o in plan["operacoes"]}, {"sem-alteracao"})
        self.assertTrue(plan["perguntas"][0]["existente"])
        self.capture.apply(conversation())
        self.assertEqual(self.ids(), before)
        self.assertEqual(self.store.get("demanda-1001")["body"].count("Publicado e validado"), 1)
        self.assertEqual((self.confidential / "tarefas" / "demanda-1002.md").read_text(encoding="utf-8").count("homologação X"), 1)

    def test_matches_existing_tasks_by_issue_code_and_title(self):
        tasks = Tasks(self.store, self.cfg)
        tasks.add("issue", "Nome antigo", issue=["org/app#12"])
        tasks.add("demanda", "Restrição", demanda="1001")
        tasks.add("tarefa", "Evoluir o painel")
        batch = dict(itens=[dict(tipo="issue", titulo="Relatório de agenda", issue="org/app#12", estado="ativo"),
                            dict(tipo="demanda", titulo="Restrição de horário", demanda="1001", projeto="2468"),
                            dict(tipo="tarefa", titulo="evoluir  o PAINEL", registro="Primeira versão")])
        plan = self.capture.plan(batch)
        self.assertEqual([(o["acao"], o["id"]) for o in plan["operacoes"]],
                         [("atualizar", "issue-nome-antigo"), ("atualizar", "demanda-1001"), ("atualizar", "tarefa-evoluir-o-painel")])
        self.assertEqual(plan["operacoes"][1]["campos"], ["projeto", "titulo"])
        self.capture.apply(batch)
        self.assertEqual(self.store.get("issue-nome-antigo")["data"]["coluna"], "andamento")
        self.assertEqual(len(self.ids()), 3)

    def test_same_role_keeps_custom_column(self):
        Tasks(self.store, self.cfg).add("demanda", "Ajuste", demanda="1001", coluna="testes")
        plan = self.capture.plan(dict(itens=[dict(tipo="demanda", titulo="Ajuste", demanda="1001", estado="validacao")]))
        self.assertEqual(plan["operacoes"][0]["acao"], "sem-alteracao")

    def test_confidential_term_rejects_whole_batch_naming_the_field(self):
        batch = conversation()
        batch["itens"][2]["proximo_passo"] = "Validar na base do ClienteSecreto"
        batch["perguntas"][0]["texto"] = "Acesso ao hostsecreto?"
        with self.assertRaises(ValueError) as error:
            self.capture.apply(batch)
        self.assertIn("itens[2].proximo_passo: ClienteSecreto", str(error.exception))
        self.assertIn("perguntas[0].texto: hostsecreto", str(error.exception))
        self.assertEqual(self.ids(), [])
        batch = conversation()
        batch["itens"][2]["complemento"] = "Base do ClienteSecreto"
        self.capture.apply(batch)  # complemento é local e não versionado

    def test_invalid_batches(self):
        cases = [
            dict(),
            dict(itens=[dict(tipo="pergunta", titulo="x")]),
            dict(itens=[dict(tipo="tarefa")]),
            dict(itens=[new_item("tarefa", "x", estado="inexistente")]),
            dict(itens=[new_item("tarefa", "x", proximoPasso="y")]),
            dict(itens=[new_item("tarefa", "x")], ativa="nada"),
            dict(itens=[new_item("tarefa", "x", chave="t", estado="concluido")], ativa="t"),
            dict(itens=[new_item("tarefa", "x", chave="t")], horas=[dict(tarefa="t", horas=2)]),
            dict(itens=[new_item("demanda", "a", demanda="1"), new_item("demanda", "b", demanda="1")]),
            dict(itens=[new_item("demanda", "a", demanda="9"), new_item("demanda", "b", demanda="9")]),
            dict(itens=[new_item("tarefa", "Igual"), new_item("tarefa", "igual")]),
            dict(chamados=[]),
        ]
        Tasks(self.store, self.cfg).add("demanda", "Existente", demanda="1")
        for batch in cases:
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                self.capture.plan(batch)
        home = Capture(self.store, dict(machine="casa"))
        with self.assertRaises(ValueError):
            home.plan(dict(itens=[new_item("tarefa", "x", complemento="y")]))

    def test_invalid_issue_in_the_second_item_creates_nothing(self):
        batch = dict(itens=[new_item("tarefa", "Um"), new_item("tarefa", "Dois", issue="sem-numero")])
        with self.assertRaisesRegex(ValueError, "Issue inválida"):
            self.capture.apply(batch)
        self.assertEqual(self.ids(), [])

    def test_task_number_is_recorded_as_the_task_id(self):
        target = Tasks(self.store, self.cfg).add("tarefa", "Alvo")["id"]
        plan = self.capture.plan(dict(perguntas=[dict(texto="Qual layout?", sobre="@1")], ativa="@1",
                                      horas=[dict(tarefa="@1", data="2026-12-01", horas=2)]))
        self.assertEqual((plan["perguntas"][0]["sobre"], plan["ativa"], plan["horas"][0]["tarefa"]), (target,) * 3)

    def test_stale_plan_is_refused(self):
        plan = self.capture.plan(conversation())
        Tasks(self.store, self.cfg).add("demanda", "Criada em paralelo", demanda="1001")
        with self.assertRaises(Conflict):
            self.capture.apply(conversation(), plan["approval_hash"])
        self.assertEqual(self.ids(), ["demanda-1001"])


class CaptureCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.config = self.base / "cfg.json"
        self.batch = self.base / "lote.json"
        self.batch.write_text(json.dumps(dict(itens=[new_item("tarefa", "Nova", chave="n")], ativa="n")), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, policy, *argv):
        self.config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho", policy=policy))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = yabook_tasks.main(["--config", str(self.config), *argv])
        return code, json.loads(out.getvalue())

    def test_manual_policy_requires_the_previewed_hash(self):
        code, plan = self.cli("manual", "capture", "--input", str(self.batch))
        self.assertEqual((code, plan["politica"], plan["operacoes"][0]["acao"]), (0, "manual", "criar"))
        code, refused = self.cli("manual", "capture", "--input", str(self.batch), "--apply")
        self.assertEqual(code, 1)
        self.assertIn("do task capture", refused["error"])
        self.assertFalse(list((self.root / "tarefas").glob("*.md")))
        code, done = self.cli("manual", "capture", "--input", str(self.batch), "--apply", "--approval-hash", plan["approval_hash"])
        self.assertEqual((code, done["criadas"], done["ativa"]), (0, ["tarefa-nova"], "tarefa-nova"))

    def test_batch_file_with_bom_is_accepted(self):
        self.batch.write_text(self.batch.read_text(encoding="utf-8"), encoding="utf-8-sig")
        code, plan = self.cli("automatic", "capture", "--input", str(self.batch))
        self.assertEqual(code, 0, plan)

    def test_automatic_policy_applies_directly(self):
        code, done = self.cli("automatic", "capture", "--input", str(self.batch), "--apply")
        self.assertEqual((code, done["criadas"]), (0, ["tarefa-nova"]))

    def test_out_of_contract_new_item_refuses_preview_and_apply(self):
        self.batch.write_text(json.dumps(dict(itens=[new_item("tarefa", "Válida"),
                                                     new_item("tarefa", "Livre", descricao="Um parágrafo.")])), encoding="utf-8")

        for flags in ((), ("--apply",)):
            with self.subTest(flags=flags):
                code, result = self.cli("automatic", "capture", "--input", str(self.batch), *flags)
                self.assertEqual(code, 1)
                self.assertIn("itens[1].descricao", result["error"])
                self.assertIn("## Resumo rápido", result["error"])
                self.assertIn("Modelo para completar", result["error"])
                self.assertEqual(TaskStore(self.root).list(), [])
                self.assertEqual(events.read_all(self.root), [])

    def test_existing_task_still_accepts_capture_of_other_fields(self):
        task = Tasks(TaskStore(self.root)).add("tarefa", "Antiga", descricao="Descrição antiga.")["id"]
        self.batch.write_text(json.dumps(dict(itens=[dict(tipo="tarefa", id=task, registro="Atualizada")])), encoding="utf-8")

        code, result = self.cli("automatic", "capture", "--input", str(self.batch), "--apply")
        self.assertEqual((code, result["atualizadas"]), (0, [task]))
        self.assertEqual(TaskStore(self.root).get(task)["data"]["descricao"], "Descrição antiga.")

    def test_incomplete_new_item_rejects_the_batch_in_preview_and_apply(self):
        incomplete = dict(tipo="tarefa", titulo="Nova", registro="Corrigir o filtro de vendas")
        self.batch.write_text(json.dumps(dict(itens=[new_item("tarefa", "Válida"), incomplete])), encoding="utf-8")
        for flags in ((), ("--apply",)):
            with self.subTest(flags=flags):
                code, result = self.cli("automatic", "capture", "--input", str(self.batch), *flags)
                self.assertEqual(code, 1)
                self.assertIn("itens[1].descricao", result["error"])
                self.assertIn("itens[1].size", result["error"])
                self.assertEqual(TaskStore(self.root).list(), [])
                self.assertEqual(events.read_all(self.root), [])


class ReinforcementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.cfg = dict(tasks=dict(root=str(self.root), machine="trabalho"))
        self.store = TaskStore(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_session_start_carries_the_rules(self):
        text = capture.session_start(self.cfg, "s1")
        # #984: o detalhe de cada comando saiu do início e fica em references/task.md e no --help.
        self.assertIn("task capture", text)
        self.assertIn("sem pedir autorização", text)
        self.assertIn("references/task.md e --help", text)
        self.assertNotIn("task edit --append", text)

    def test_deadline_code_or_conclusion_in_message_asks_nothing(self):
        Tasks(self.store).add("tarefa", "A", coluna="pronto")
        capture.set_active(self.store, "s1", "tarefa-a")
        for minutes, text in ((0, "terminei, o prazo é sexta"), (15, "chamado 1001 ficou pendente"), (30, "ver issue #12")):
            self.assertEqual(capture.prompt(self.cfg, "s1", WHEN + datetime.timedelta(minutes=minutes), text), "")

    def test_chat_without_task_is_not_asked_again(self):
        # #875: a escolha da tarefa é pedida só no início da sessão; as horas ficam guardadas até ela.
        texts = [capture.prompt(self.cfg, "s2", WHEN, "seguir") for _ in range(12)]
        self.assertEqual(set(texts), {""})
        self.assertEqual(list((self.root / "horas").glob("*.jsonl")), [])
        state = json.loads(capture._session_file(self.store, "s2").read_text(encoding="utf-8"))
        self.assertEqual(len(state["pendentes"]), 1)

    def test_prompt_latency_with_signal(self):
        for index in range(300):
            self.store.save(dict(id="tarefa-%d" % index, tipo="tarefa", titulo="Tarefa %d" % index, coluna="backlog"))
        capture.set_active(self.store, "s1", "tarefa-1")
        samples = []
        for minute in range(5):
            started = time.perf_counter()
            capture.prompt(self.cfg, "s1", WHEN + datetime.timedelta(minutes=15 * minute), "terminei o chamado 1001, prazo sexta")
            samples.append((time.perf_counter() - started) * 1000)
        self.assertLess(statistics.median(samples), 100, samples)


class HookCaptureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "config.json"),
                                               YABOOK_STATE=str(self.base / "sessions"), YABOOK_QUEUE=str(self.base / "queue")))
        self.env.start()
        self.root = self.base / "dados"
        scaffold(self.root)
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", "main"], check=True)
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(self.root), machine="trabalho")))
        self.event = dict(session_id="sessao", cwd=self.tmp.name)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_capture_apply_binds_active_task_and_prompt_keeps_it(self):
        batch = self.base / "lote.json"
        batch.write_text(json.dumps(dict(itens=[new_item("demanda", "Ajuste", demanda="1001", chave="d")], ativa="d")), encoding="utf-8")
        script = str(Path(hook.__file__).with_name("yabook_tasks.py"))
        # Caminhos citados: o hook lê o comando como o Bash, e a barra invertida do Windows é escape.
        command = "python3 %s --config %s capture --input %s --apply" % tuple(
            shlex.quote(str(path)) for path in (script, hook.config_path(), batch))
        completed = subprocess.run(shlex.split(command), check=True, capture_output=True, text=True, encoding="utf-8")
        # Uma ação simultânea pode mudar a ativa global antes do hook da captura.
        store = TaskStore(self.root)
        other = Tasks(store).add("tarefa", "Outra")
        Tasks(store).start(other["id"], self.root / "local" / "ativa.json")
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command=command),
                      tool_response="Chunk ID: test\nWall time: 0.1 seconds\nFinal output:\n" + completed.stdout))
        session = hook.state_path(self.event).stem
        self.assertEqual(capture.active(TaskStore(self.root), session), "demanda-1001")
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="terminei o ajuste"))
        rows = [json.loads(line) for path in (self.root / "horas").glob("*.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertIn("demanda-1001", {row.get("tarefa") for row in rows})


if __name__ == "__main__":
    unittest.main()
