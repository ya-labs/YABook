import contextlib
import datetime
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import capture, editing
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

TZ = datetime.timezone(datetime.timedelta(hours=-3))


def stamp(day):
    return lambda: day + "T10:00:00-03:00"


class WaitingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.terms = Path(self.tmp.name) / "termos.txt"
        self.terms.write_text("ClienteSecreto\n", encoding="utf-8")
        self.store = TaskStore(self.root, str(self.terms))
        self.tasks = Tasks(self.store, dict(machine="trabalho"))
        self.tasks.add("issue", "Consultar clientes em atraso", projeto="2001", coluna="andamento")

    def tearDown(self):
        self.tmp.cleanup()

    def data(self):
        return self.store.get("issue-consultar-clientes-em-atraso")["data"]

    def test_external_questions_keep_wait_until_last_answer(self):
        task = self.data()["id"]
        first = self.tasks.ask("Confirmar prazo?", task, recipient="Infra")["id"]
        second = self.tasks.ask("Confirmar aprovação?", task, recipient="Comercial")["id"]
        self.assertEqual(self.data()["aguardando"], "Infra: Confirmar prazo?")
        self.tasks.answer(first, "Confirmado")
        self.assertEqual(self.data()["aguardando"], "Comercial: Confirmar aprovação?")
        self.tasks.answer(second, "Aprovado", next_step="Entregar")
        self.assertNotIn("aguardando", self.data())
        self.assertNotIn("aguardando_desde", self.data())
        self.assertEqual(self.data()["proximo_passo"], "Entregar")

    def test_manual_wait_is_preserved_and_validation_only_records_question(self):
        task = self.data()["id"]
        question = self.tasks.ask("Qual o prazo?", task, recipient="Infra")["id"]
        self.tasks.edit(task, dict(aguardando="Pacote indisponível"))
        self.tasks.answer(question, "Amanhã")
        self.assertEqual(self.data()["aguardando"], "Pacote indisponível")
        self.tasks.edit(task, dict(coluna="testes"))
        question = self.tasks.ask("Validação concluída?", task, recipient="Cliente")["id"]
        self.assertEqual(self.store.get(question)["data"]["sobre"], task)
        self.assertNotIn("aguardando", self.data())
        self.assertNotIn("aguardando_pergunta", self.data())

    def test_prompt_with_question_words_adds_no_reminder(self):
        # #875: palavras da mensagem não acionam o pedido para registrar pergunta.
        cfg = dict(tasks=dict(root=str(self.root), machine="trabalho"))
        self.assertEqual(capture.prompt(cfg, "s1", text="monte a pergunta vou mandar pra Infra"), "")

    def test_since_is_set_kept_restarted_and_cleared(self):
        with patch("tasks_runtime.store.now", stamp("2026-11-10")):
            self.tasks.edit("issue-consultar-clientes-em-atraso", dict(aguardando="validação de QA"))
        self.assertEqual(self.data()["aguardando_desde"], "2026-11-10")
        with patch("tasks_runtime.store.now", stamp("2026-11-11")):
            self.tasks.edit("issue-consultar-clientes-em-atraso", dict(proximo_passo="Mergear após QA"))
        self.assertEqual(self.data()["aguardando_desde"], "2026-11-10")  # outra edição não reinicia
        with patch("tasks_runtime.store.now", stamp("2026-11-12")):
            self.tasks.edit("issue-consultar-clientes-em-atraso", dict(aguardando="retorno da área comercial"))
        self.assertEqual(self.data()["aguardando_desde"], "2026-11-12")  # texto novo reinicia
        self.tasks.edit("issue-consultar-clientes-em-atraso", unset=["aguardando"])
        self.assertNotIn("aguardando", self.data())
        self.assertNotIn("aguardando_desde", self.data())
        with self.assertRaises(ValueError):
            self.tasks.edit("issue-consultar-clientes-em-atraso", dict(aguardando="base do ClienteSecreto"))

    def test_review_and_session_start_list_waiting_tasks(self):
        with patch("tasks_runtime.store.now", stamp("2026-11-09")):
            self.tasks.edit("issue-consultar-clientes-em-atraso", dict(aguardando="validação de QA"))
        self.tasks.add("tarefa", "Concluída esperando", coluna="concluido", aguardando="nada")
        with patch("tasks_runtime.commands.today", lambda: datetime.date(2026, 11, 12)):
            review = self.tasks.review()
            self.assertEqual([(t["id"], t["dias"]) for t in review["aguardando"]], [("issue-consultar-clientes-em-atraso", 3)])
            text = capture.session_start(dict(tasks=dict(root=str(self.root), machine="trabalho")), "s1")
        self.assertRegex(text, r"Aguardando terceiros: @\d+ Consultar clientes em atraso")
        self.assertIn("validação de QA, 3d", text)
        # #984: a regra de --aguardando sai do início e fica em references/task.md.
        self.assertNotIn("--aguardando só fora", text)
        reference = Path(__file__).resolve().parents[1] / "references" / "task.md"
        self.assertIn("--aguardando", reference.read_text(encoding="utf-8"))

    def test_cli_site_and_capture_accept_the_field(self):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")

        def cli(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                return yabook_tasks.main(["--config", str(config), *argv]), json.loads(out.getvalue())

        self.assertEqual(cli("edit", "issue-consultar-clientes-em-atraso", "--aguardando", "validação de QA")[0], 0)
        self.assertEqual(self.data()["aguardando"], "validação de QA")
        self.assertEqual(cli("edit", "issue-consultar-clientes-em-atraso", "--unset", "aguardando")[0], 0)
        self.assertNotIn("aguardando", self.data())
        revision = self.store.get("issue-consultar-clientes-em-atraso")["revision"]
        editing.save(self.store, dict(machine="trabalho"), dict(tarefas=[dict(
            id="issue-consultar-clientes-em-atraso", revision=revision, campos=dict(aguardando="retorno do suporte"))]))
        self.assertEqual(self.data()["aguardando"], "retorno do suporte")
        revision = self.store.get("issue-consultar-clientes-em-atraso")["revision"]
        with self.assertRaises(editing.TermsFound):
            editing.save(self.store, dict(machine="trabalho"), dict(tarefas=[dict(
                id="issue-consultar-clientes-em-atraso", revision=revision, campos=dict(aguardando="ClienteSecreto"))]))
        brief = Tasks(self.store).search("consultar")["tarefas"][0]
        self.assertEqual(brief["aguardando"], "retorno do suporte")
        self.assertIn("aguardando_desde", brief)


if __name__ == "__main__":
    unittest.main()
