"""Entrega da task: teste, commit só dos arquivos indicados, conferência e referência da conversa."""
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import delivery, fronts
import test_tasks_fronts as base

PASS, FAIL = "git --version", "git comando-inexistente"
CHAT = dict(sessao="s", provedor="claude", conversa="11111111-2222-3333-4444-555555555555")


class DeliveryTest(unittest.TestCase):
    setUp_base = base.FrontsTest.setUp
    data, plan, run_cli = base.FrontsTest.data, base.FrontsTest.plan, base.FrontsTest.run_cli

    def setUp(self):
        self.setUp_base()
        self.repo = Path(self.tmp.name) / "repo com espaço"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.write("base.txt")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: base")
        self.git("checkout", "-q", "-b", "101-item")
        self.card = "@%d" % self.numbers[0]

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "core.quotepath=off", *args], check=True,
                              capture_output=True, encoding="utf-8").stdout.strip()

    def write(self, name, text="x"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def cli(self, *args, code=0, caller=None):
        if args[0] in ("subetapa", "entrega") or "devolver" in args:
            args += ("--repo-dir", str(self.repo))
        got, result, _ = self.run_cli(*args, caller=caller)
        self.assertEqual(got, code, result)
        return result if not code else result["error"]

    def substep(self, title="Dados", test=PASS, paths=("src",)):
        self.cli("subetapa", self.card, "incluir", "--titulo", title, "--teste", test,
                 *(part for path in paths for part in ("--arquivo", path)))

    def done(self, number=1, *extra, **options):
        return self.cli("subetapa", self.card, "marcar", "--numero", str(number), "--estado", "feita", *extra, **options)

    def give_back(self, *extra, **options):
        return self.cli("frente", "devolver", "+Tasks", self.card, "--estado", "conferir", "--texto", "Feito", *extra, **options)

    def commits(self):
        return int(self.git("rev-list", "--count", "main..HEAD"))

    def state(self):
        return self.data(self.ids[0])

    # Commit
    def test_done_substep_commits_only_its_files(self):
        self.substep()
        self.write("src/código novo.py")
        self.write("src/[a].txt")
        (self.repo / "base.txt").unlink()
        result = self.done(1, "--arquivo", "src", "--arquivo", "base.txt", caller=CHAT)
        self.assertEqual(set(self.git("show", "--no-renames", "--name-only", "--format=", "HEAD").splitlines()),
                         {"src/código novo.py", "src/[a].txt", "base.txt"})
        self.assertEqual(self.git("log", "-1", "--format=%s"), "feat: dados")
        self.assertEqual(self.git("status", "--porcelain"), "")
        saved = self.state()
        self.assertEqual((saved["subetapas"][0]["estado"], saved["subetapas"][0]["commit"]), ("feita", result["commit"]))
        self.assertTrue(self.git("rev-parse", "HEAD").startswith(result["commit"]))
        self.assertEqual(saved["entrega"]["branch"], "101-item")

    def test_failing_test_makes_no_commit_and_keeps_the_substep_open(self):
        self.substep(test=FAIL)
        self.write("src/a.py")
        self.assertIn("comando-inexistente", self.done(code=1))
        self.assertEqual((self.commits(), self.state()["subetapas"][0]["estado"]), (0, "pendente"))

    def test_foreign_change_stops_the_commit_and_stays_as_it_was(self):
        self.substep()
        self.write("src/a.py")
        self.write("src2/outro.py")
        self.git("add", "src2/outro.py")
        self.assertIn("src2/outro.py", self.done(code=1))
        self.assertEqual(self.commits(), 0)
        self.assertEqual(self.git("status", "--porcelain", "-uall").splitlines(), ["A  src2/outro.py", "?? src/a.py"])

    def test_change_during_the_test_is_not_committed(self):
        self.write("src/a.py")
        for command, text in (("echo y>src/a.py", "mudou durante"), ("echo y>fora.txt", "fora dos arquivos"),
                              ("git checkout -q -b outra", "mudou durante")):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, text):
                delivery.commit(self.store, self.ids[0], self.repo, title="Dados", test=command, paths=["src"])
            (self.repo / "fora.txt").unlink(missing_ok=True)  # senão o próximo comando nem chega a rodar
        self.assertEqual(self.git("branch", "--show-current"), "outra")
        self.assertEqual(self.commits(), 0)

    def test_file_staged_and_then_deleted_does_not_break_the_commit(self):
        self.write("src/b.py")
        self.git("add", "-A")
        (self.repo / "src/b.py").unlink()
        options = dict(title="Dados", test=PASS, paths=["src"])
        self.assertIsNone(delivery.commit(self.store, self.ids[0], self.repo, **options)["commit"])
        self.write("src/b.py")
        self.git("add", "-A")
        (self.repo / "src/b.py").unlink()
        self.write("src/a.py")
        self.assertTrue(delivery.commit(self.store, self.ids[0], self.repo, **options)["commit"])
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "src/a.py")

    def test_protected_or_other_branch_is_refused(self):
        self.substep()
        self.write("src/a.py")
        for branch in ("main", "dev", "release/1.2.0", "Release-2"):
            self.git("checkout", "-q", "-B", branch)
            with self.subTest(branch=branch):
                self.assertIn("protegida", self.done(code=1))
        self.git("checkout", "-q", "--detach")
        self.assertIn("nenhuma branch", self.done(code=1))
        self.cli("entrega", self.card, "definir", "--branch", "101-item")
        self.git("checkout", "-q", "-b", "102-outra")
        self.assertIn("a da task é 101-item", self.done(code=1))
        self.git("checkout", "-q", "101-item")
        self.done()
        self.assertEqual(self.commits(), 1)
        self.assertIn("protegida", self.cli("entrega", self.card, "definir", "--branch", "main", code=1))

    def test_message_follows_the_pattern_and_has_no_confidential_term(self):
        self.write("src/a.py")
        for options, text in ((dict(title="Dados", message="sem tipo"), "tipo: descrição"), (dict(title="Tela do Segredo"), "confidencial")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, text):
                delivery.commit(self.store, self.ids[0], self.repo, test=PASS, paths=["src"], **options)
        self.assertEqual(delivery._message(self.store, "Ajuste do @12", None, ["a.md"]), "docs: ajuste do 12")
        self.assertEqual(delivery._message(self.store, "API nova", None, ["a.py"]), "feat: API nova")
        for path in ("../fora", "/abs", "C:/x", ".", ".git/config"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "inválido"):
                delivery.files([path])

    def test_slow_test_is_stopped(self):
        command = '"%s" -c "import time; time.sleep(30)"' % sys.executable
        start = time.monotonic()
        with patch.object(delivery, "TEST_TIMEOUT", 0.3):
            self.assertIn("passou de", delivery._failure(command, self.repo))
        self.assertLess(time.monotonic() - start, 15)

    def test_card_without_a_test_stays_as_before(self):
        self.cli("subetapa", self.card, "incluir", "--titulo", "Dados")
        self.write("src/a.py")
        self.done()
        self.assertNotIn("conferencia", self.give_back())
        self.assertEqual((self.commits(), self.state()["coluna"]), (0, "testes"))
        self.assertNotIn("entrega", self.state())

    # Conferência
    def test_task_without_substeps_is_committed_and_checked_on_the_way_to_the_inbox(self):
        self.cli("entrega", self.card, "definir", "--teste", PASS, "--arquivo", "src")
        self.write("src/a.py")
        result = self.give_back("--mensagem", "fix: corrige a leitura", caller=CHAT)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "fix: corrige a leitura")
        self.assertTrue(result["conferencia"]["ok"])
        item = self.cli("frente", "caixa", "+Tasks")["itens"][0]
        self.assertEqual((item["branch"], item["conferido"]), ("101-item", self.git("rev-parse", "HEAD")[:10]))
        self.assertEqual(item["conversa"]["conversa"], CHAT["conversa"])

    def test_check_keeps_the_card_out_of_the_inbox(self):
        self.substep()
        self.substep("Tela", paths=("tela",))
        self.write("src/a.py")
        self.done()
        self.assertIn("subetapas abertas: 2", self.give_back(code=1))
        self.done(2)
        self.write("sobra.txt")
        self.assertIn("sem commit: sobra.txt", self.give_back(code=1))
        (self.repo / "sobra.txt").unlink()
        self.cli("entrega", self.card, "definir", "--teste", FAIL)
        self.assertIn("o teste falhou", self.give_back(code=1))
        self.assertEqual(self.cli("frente", "caixa", "+Tasks")["total"], 0)
        self.cli("entrega", self.card, "definir", "--teste", PASS)
        self.give_back()
        self.assertEqual(self.cli("frente", "caixa", "+Tasks")["total"], 1)

    def test_substeps_without_a_test_leave_one_commit_for_the_task(self):
        self.cli("subetapa", self.card, "incluir", "--titulo", "Dados")
        self.cli("entrega", self.card, "definir", "--teste", PASS, "--arquivo", "src")
        self.write("src/a.py")
        self.assertIn("subetapas abertas: 1", self.give_back(code=1))
        self.assertEqual(self.commits(), 0)
        self.done()
        self.assertTrue(self.give_back()["conferencia"]["ok"])
        self.assertEqual((self.commits(), self.state()["coluna"]), (1, "testes"))

    def test_commits_of_the_package_are_not_the_delivery(self):
        self.git("checkout", "-q", "-b", "pacote")
        self.write("pacote.txt")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: outra entrega")
        self.git("checkout", "-q", "-b", "102-item")
        self.cli("entrega", self.card, "definir", "--teste", PASS, "--arquivo", "src")
        self.assertIn("nem PR", " ".join(self.cli("entrega", self.card, "conferir")["faltas"]))
        self.write("src/a.py")
        self.cli("entrega", self.card, "fechar")
        self.assertTrue(self.cli("entrega", self.card, "conferir")["ok"])
        self.git("branch", "copia")  # outra branch no mesmo ponto não esconde o commit anotado no card
        self.assertTrue(self.cli("entrega", self.card, "conferir")["ok"])

    def test_check_accepts_a_ready_branch_or_a_pull_request(self):
        self.cli("entrega", self.card, "definir", "--teste", PASS)
        self.assertIn("nem PR", " ".join(self.cli("entrega", self.card, "conferir")["faltas"]))
        self.tasks.edit(self.ids[0], append="PR aberto: https://example.com/pull/1.")
        self.assertTrue(self.cli("entrega", self.card, "conferir")["ok"])

    # Conversa
    def test_card_keeps_only_the_reference_of_the_conversation(self):
        self.cli("subetapa", self.card, "incluir", "--titulo", "Dados")
        for caller in (CHAT, CHAT, dict(CHAT, conversa="outra"), dict(CHAT, conversa="texto livre da conversa"), None):
            self.done(caller=caller)
        saved = self.state()["conversas"]
        self.assertEqual([item["conversa"] for item in saved], [CHAT["conversa"], "outra"])
        self.assertEqual({key for item in saved for key in item}, {"provedor", "conversa", "maquina", "em"})
        with self.assertRaisesRegex(ValueError, "só a referência"):
            self.tasks.edit(self.ids[0], dict(conversas=[dict(CHAT, texto="fala")]))


if __name__ == "__main__":
    unittest.main()
