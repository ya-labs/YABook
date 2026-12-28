"""Quem grava no card recebe próximo passo, espera e perguntas abertas, sem `task show` (#1087)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import real_config
import yabook_tasks
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class StateAfterWriteTest(unittest.TestCase):
    def setUp(self):
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            if name in os.environ:
                self.addCleanup(os.environ.__setitem__, name, os.environ.pop(name))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root, self.config = Path(tmp.name) / "dados", Path(tmp.name) / "config.json"
        scaffold(root)
        real_config.write(self.config, tasks_root=root)
        scheduled = patch("tasks_runtime.sync_worker.schedule")
        scheduled.start()
        self.addCleanup(scheduled.stop)
        self.store = TaskStore(root)
        self.tasks = Tasks(self.store, dict(machine="casa"))
        self.card = self.tasks.add("tarefa", "Ligar a tela", coluna="andamento", body="Texto longo do corpo")["id"]
        self.other = self.tasks.add("tarefa", "Medir o gasto", coluna="andamento")["id"]

    def cli(self, *argv, stdin=""):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch("sys.stdin", io.StringIO(stdin)):
            code = yabook_tasks.main(["--config", str(self.config), *argv])
        self.assertEqual(code, 0, output.getvalue())
        return output.getvalue()

    def edit(self, *argv):
        return json.loads(self.cli("edit", *argv))

    def lote(self, *actions):
        return self.cli("lote", stdin=json.dumps(actions, ensure_ascii=False)).splitlines()

    def number(self, identifier):
        return self.store.get(identifier)["data"]["numero"]

    def test_edit_without_wait_or_question_keeps_the_old_fields_and_stays_short(self):
        result = self.edit("@1", "--append", "tela ligada", "--proximo-passo", "Medir")
        self.assertEqual(result, dict(id=self.card, revision=self.store.get(self.card)["revision"], coluna="andamento",
                                      proximo_passo="Medir", aguardando=None, perguntas=[]))

    def test_edit_shows_the_wait_and_only_the_open_questions_of_the_card(self):
        closed = self.tasks.ask("Qual a cor?", self.card)["id"]
        self.tasks.answer(closed, "Azul")
        self.tasks.forget(self.tasks.ask("Pergunta retirada?", self.card)["id"])
        self.tasks.ask("De outro card?", self.other)
        mine = self.tasks.ask("Qual o prazo?", self.card)["id"]
        theirs = self.tasks.ask("Servidor pronto?", self.card, recipient="Infra")["id"]
        result = self.edit("@1", "--append", "registro")
        self.assertEqual(result["aguardando"], "Infra: Servidor pronto?")
        self.assertCountEqual(result["perguntas"], [
            dict(numero=self.number(mine), titulo="Qual o prazo?", destinatario="Você"),
            dict(numero=self.number(theirs), titulo="Servidor pronto?", destinatario="Infra")])

    def test_edit_of_a_question_answers_as_before(self):
        question = self.tasks.ask("Qual o prazo?", self.card)["id"]
        self.assertEqual(set(self.edit(question, "--append", "nota")), {"id", "revision", "coluna"})

    def test_answer_brings_the_card_after_the_answer(self):
        first = self.tasks.ask("Servidor pronto?", self.card, recipient="Infra")["id"]
        second = self.tasks.ask("Qual o prazo?", self.card)["id"]
        result = json.loads(self.cli("answer", first, "Sim", "--proximo-passo", "Publicar"))
        self.assertEqual((result["id"], result["revision"]), (first, self.store.get(first)["revision"]))
        self.assertEqual(result["sobre"], dict(
            id=self.card, revision=self.store.get(self.card)["revision"], coluna="andamento", proximo_passo="Publicar",
            aguardando=None, perguntas=[dict(numero=self.number(second), titulo="Qual o prazo?", destinatario="Você")]))
        # a revisão devolvida serve para a gravação seguinte, sem `show`
        self.edit(self.card, "--proximo-passo", "Avisar", "--revision", result["sobre"]["revision"])

    def test_answer_keeps_the_wait_of_the_next_question(self):
        first = self.tasks.ask("Servidor pronto?", self.card, recipient="Infra")["id"]
        self.tasks.ask("Aprovado?", self.card, recipient="Comercial")
        about = json.loads(self.cli("answer", first, "Sim"))["sobre"]
        self.assertEqual(about["aguardando"], "Comercial: Aprovado?")
        self.assertEqual([q["titulo"] for q in about["perguntas"]], ["Aprovado?"])

    def test_answer_without_card_still_works(self):
        question = self.tasks.ask("Qual a cor?")["id"]
        self.assertEqual(set(json.loads(self.cli("answer", question, "Azul"))), {"id", "revision", "coluna"})

    def test_batch_brings_one_line_per_written_card(self):
        question = self.tasks.ask("Servidor pronto?", self.card, recipient="Infra")["id"]
        long_step = "Publicar " + "com cuidado " * 30 + "fim"
        lines = self.lote(dict(acao="registrar", card="@1", texto="tela ligada"),
                          dict(acao="proximo-passo", card="@1", texto=long_step),
                          dict(acao="mover", card="@2", coluna="testes"))
        self.assertEqual(lines[3:], [
            "@1 em andamento · próximo passo: %s · espera: Infra: Servidor pronto? · perguntas: @%s Servidor pronto? (Infra)"
            % (long_step, self.number(question)),
            "@2 em testes · próximo passo: — · espera: — · perguntas: —"])

    def test_batch_without_card_has_only_the_action_line(self):
        self.assertEqual(len(self.lote(dict(acao="lembrete", texto="conferir", destino="maquina:qualquer"))), 1)


if __name__ == "__main__":
    unittest.main()
