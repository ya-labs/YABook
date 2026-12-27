"""Aba Documentos do card (#967): abrir, guardar e enviar arquivos do Docs, com dois computadores fictícios."""
import base64
import shutil
import subprocess
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

from test_card_e_documento import FAKE_KEY, PLAN, PNG, docx, pdf
from memory_runtime.file_lock import file_lock
from tasks_runtime import card_docs, doc_links, editing, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.server import Board
from tasks_runtime.store import TaskStore, scaffold

CONFIG = "[user]\n\tname = Teste\n\temail = teste@example.com\n[core]\n\tautocrlf = false\n"


class CardDocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # um Docs com remoto e dois computadores, copiado em cada teste
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temporary.cleanup)
        cls.base = Path(temporary.name).resolve()
        model = cls.base / "modelo"
        for name, text in {"docs/plano.md": PLAN, "docs/README.md": "# Docs\n", "tasks/README.md": "# Tasks\n"}.items():
            (model / "casa" / name).parent.mkdir(parents=True, exist_ok=True)
            (model / "casa" / name).write_bytes(text.encode())
        cls.git(model, "init", "-q", "--bare", "-b", "main", "remoto.git")
        cls.git(model / "casa", "init", "-q", "-b", "main")
        cls.configure(model / "casa")
        cls.git(model / "casa", "add", "-A")
        cls.git(model / "casa", "commit", "-q", "-m", "docs: teste")
        cls.git(model / "casa", "remote", "add", "origin", "../remoto.git")
        cls.git(model / "casa", "push", "-q", "-u", "origin", "main")
        shutil.copytree(model / "casa", model / "trabalho")

    @staticmethod
    def configure(root):
        with open(root / ".git/config", "a", encoding="utf-8") as stream:
            stream.write(CONFIG)

    @staticmethod
    def git(root, *args):
        result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
        if result.returncode:
            raise AssertionError(result.stderr)
        return result.stdout

    def setUp(self):
        quick = patch("tasks_runtime.store.os.fsync")
        quick.start()
        self.addCleanup(quick.stop)
        self.home = self.base / self._testMethodName
        shutil.copytree(self.base / "modelo", self.home)
        self.docs, self.work = self.home / "casa", self.home / "trabalho"
        scaffold(self.home / "tasks")
        self.store = TaskStore(self.home / "tasks", terms=["ambiente-interno"])
        self.cfg = dict(machine="casa", plano=dict(docs=str(self.docs)))
        self.tasks = Tasks(self.store, self.cfg)
        subjects.define(self.store, "Docs", terms=["docs"])
        self.card = self.tasks.add("tarefa", "Guardar os arquivos", size=1, assunto="docs")["id"]
        self.loose = self.tasks.add("tarefa", "Sem assunto", size=1)["id"]

    def post(self, action, cfg=None, card=None, **body):
        status, result = editing.handle(Board(self.store, cfg or self.cfg), "/api/documentos",
                                        dict(acao=action, tarefa=card or self.card, **body))
        self.assertEqual(status, HTTPStatus.OK)
        return result

    def test_docs_in_use_by_another_program_is_not_touched(self):
        with open(self.docs / ".git/yabook.lock", "a+") as stream, file_lock(stream), \
                patch.object(card_docs, "LOCK_WAIT", 0.1, create=True):
            for request in (lambda: self.post("receber"), lambda: self.add("nota.md", b"# Nota\n")):
                with self.assertRaisesRegex(ValueError, "Docs em uso"):
                    request()
        self.assertEqual(self.git(self.docs, "status", "--porcelain"), "")

    def add(self, name, raw, **body):
        return self.post("adicionar", nome=name, base64=base64.b64encode(raw).decode(), **body)

    def shown(self, cfg=None, card=None):
        return Board(self.store, cfg or self.cfg).task(card or self.card)["docs"]

    def test_linked_section_opens_at_its_heading(self):
        doc_links.connect(self.tasks, self.docs, self.card, "docs/plano.md#a-ordem")
        item = self.shown()["documentos"][0]
        self.assertEqual((item["nome"], item["titulo_secao"], item["posicao"], item["disponivel"]), ("plano.md", "A ordem", 1, True))
        self.assertNotIn("caminho", item)
        name, raw = card_docs.read(self.store, self.cfg, self.card, "docs/plano.md")
        self.assertEqual((name, raw), ("plano.md", (self.docs / "docs/plano.md").read_bytes()))
        for page in ("docs/README.md", "../tasks/quadro.yml"):  # só abre o que está ligado a este card
            with self.subTest(page), self.assertRaises(KeyError):
                card_docs.read(self.store, self.cfg, self.card, page)
        self.assertEqual(next(item for item in Board(self.store, self.cfg).state()["tarefas"] if item["id"] == self.card)["documentos_total"], 1)

    def test_added_files_reach_the_other_computer(self):
        (self.docs / "docs/plano.md").write_text("# Plano\n\nOutro chat escrevendo.\n", encoding="utf-8")
        files = {"Laudo.pdf": pdf("ola"), "Ata.docx": docx("Texto comum"), "Tela.png": PNG}
        for name, raw in files.items():
            if name.endswith(".pdf"):  # o programa não lê link nem nota de PDF: a pessoa abre antes
                self.assertIn("não conferido, abra o arquivo", self.add(name, raw).get("confirmar", ""))
            result = self.add(name, raw, conferido=name.endswith(".pdf"))
            self.assertEqual((result["enviado"], result.get("aviso")), (True, None), name)
        self.assertEqual(result["documento"], "docs/arquivos/1-tela.png")
        self.assertEqual(self.git(self.docs, "status", "--porcelain").split(), ["M", "docs/plano.md"])  # o do outro chat ficou aberto
        other = dict(self.cfg, machine="trabalho", plano=dict(docs=str(self.work)))
        self.assertEqual([item["disponivel"] for item in self.shown(other)["documentos"]], [False] * 3)
        self.post("receber", other)
        self.assertEqual([(item["disponivel"], item["enviado"]) for item in self.shown(other)["documentos"]], [(True, True)] * 3)
        self.assertEqual({card_docs.read(self.store, other, self.card, item["pagina"])[1] for item in self.shown(other)["documentos"]},
                         set(files.values()))

    def test_card_without_subject_asks_for_the_folder(self):
        self.assertEqual((self.shown(card=self.loose)["pasta"], self.shown()["pasta"]), (None, "docs"))
        with self.assertRaisesRegex(ValueError, "Escolha a pasta"):
            self.add("Tela.png", PNG, card=self.loose)
        self.assertEqual(self.add("Tela.png", PNG, card=self.loose, pasta="tasks")["documento"], "tasks/arquivos/2-tela.png")

    def test_failure_to_send_keeps_the_file_and_can_be_repeated(self):
        (self.home / "remoto.git").rename(self.home / "fora")
        result = self.add("Tela.png", PNG)
        self.assertFalse(result["enviado"])
        self.assertIn("ainda não enviado", result["aviso"])
        item = self.shown()["documentos"][0]
        self.assertEqual((item["disponivel"], item["enviado"]), (True, False))
        with self.assertRaisesRegex(ValueError, "Ainda não enviado"):
            self.post("enviar", pagina=item["pagina"])
        (self.home / "fora").rename(self.home / "remoto.git")
        (self.work / "docs/README.md").write_text("# Docs\n\nMudou no trabalho.\n", encoding="utf-8")  # o remoto andou enquanto isso
        self.git(self.work, "commit", "-qam", "docs: outra máquina")
        self.git(self.work, "push", "-q")
        self.post("enviar", pagina=item["pagina"])
        self.assertTrue(self.shown()["documentos"][0]["enviado"])
        self.assertIn("Mudou no trabalho", (self.docs / "docs/README.md").read_text(encoding="utf-8"))

    def test_sending_again_takes_the_folder_index_along(self):
        index, lock = self.docs / "docs/arquivos/README.md", self.docs / ".git/index.lock"
        lock.write_text("")  # outro chat no meio de um commit
        self.assertIn("o commit do Docs falhou", self.add("Tela.png", PNG)["aviso"])
        lock.unlink()
        self.post("enviar", pagina="docs/arquivos/1-tela.png")
        self.assertEqual(self.git(self.docs, "status", "--porcelain"), "")
        self.assertIn("1-tela.png", self.git(self.docs, "show", "@{upstream}:docs/arquivos/README.md"))
        index.write_text(index.read_text(encoding="utf-8") + "\nOutro chat escrevendo.\n", encoding="utf-8")
        self.assertTrue(self.add("Laudo.pdf", pdf("ola"), conferido=True)["enviado"])
        self.assertEqual(self.git(self.docs, "status", "--porcelain").split(), ["M", "docs/arquivos/README.md"])

    def test_branch_without_upstream_is_not_shown_as_sent(self):
        self.git(self.docs, "branch", "--unset-upstream")
        with self.assertRaisesRegex(ValueError, "não acompanha"):
            self.post("receber")
        (self.home / "remoto.git").rename(self.home / "fora")
        self.assertFalse(self.add("Tela.png", PNG)["enviado"])
        self.assertFalse(self.shown()["documentos"][0]["enviado"])
        (self.home / "fora").rename(self.home / "remoto.git")
        self.post("enviar", pagina="docs/arquivos/1-tela.png")
        self.assertTrue(self.shown()["documentos"][0]["enviado"])

    def test_same_file_again_says_where_it_is(self):
        self.add("Tela.png", PNG)
        self.add("Tela.png", PNG)
        with self.assertRaisesRegex(ValueError, "já está no Docs"):
            self.add("Tela.png", PNG)

    def test_heading_position_skips_comments_in_the_front_matter(self):
        self.assertEqual(card_docs._heading("---\na: 1\n# nota\n---\n# A\n\n## B\n", "b"), (1, "B"))
        self.assertEqual(card_docs._heading("\ufeff# A\n\n## B\n", "b"), (1, "B"))

    def test_conflict_leaves_both_sides_and_warns(self):
        page = "docs/README.md"
        for root, text in ((self.work, "do trabalho"), (self.docs, "de casa")):
            (root / page).write_text("# Docs %s\n" % text, encoding="utf-8")
            self.git(root, "commit", "-qam", "docs: " + text)
        self.git(self.work, "push", "-q")
        result = self.add("Tela.png", PNG)
        self.assertIn("há mudanças do Docs para juntar", result["aviso"])
        self.assertEqual((self.docs / page).read_text(encoding="utf-8"), "# Docs de casa\n")
        self.assertEqual(self.git(self.docs, "status", "--porcelain"), "")  # nenhuma junção pela metade

    def test_secrets_stop_or_ask_and_leave_nothing_behind(self):
        with self.assertRaisesRegex(ValueError, "token ou chave"):
            self.add("nota.txt", FAKE_KEY.encode(), conferido=True)
        with self.assertRaisesRegex(ValueError, "não abre"):
            self.add("Laudo.pdf", b"nada")
        self.assertIn("confirmar", self.add("nota.txt", b"senha: abacaxi"))
        self.assertEqual(self.shown()["documentos"], [])
        self.assertEqual(self.git(self.docs, "status", "--porcelain"), "")
        self.assertTrue(self.add("nota.txt", b"senha: abacaxi", conferido=True)["enviado"])
        self.assertIn("termo confidencial", self.add("Ata.docx", docx("Trocar o ambiente-interno")).get("confirmar", ""))

    def test_local_commit_is_not_shown_as_sent(self):
        doc_links.connect(self.tasks, self.docs, self.card, "docs/plano.md")
        self.assertTrue(self.shown()["documentos"][0]["enviado"])
        self.git(self.docs, "commit", "-qam", "docs: só aqui")
        self.assertFalse(self.shown()["documentos"][0]["enviado"])
        self.git(self.docs, "push", "-q")
        self.assertTrue(self.shown()["documentos"][0]["enviado"])

    def test_old_attachments_and_machines_without_docs_keep_working(self):
        upload = dict(nome="antigo.md", local=False, base64=base64.b64encode(b"# Antigo").decode())
        self.tasks.update_materials(self.card, uploads=[upload])
        self.add("Tela.png", PNG)
        detail = Board(self.store, self.cfg).task(self.card)
        self.assertEqual([item["nome"] for item in detail["data"]["anexos"]], ["antigo.md"])
        without = self.shown(dict(machine="casa"))
        self.assertEqual((without["ligado"], without["documentos"][0]["disponivel"]), (False, False))
        shutil.rmtree(self.docs / ".git", onerror=lambda f, p, e: (Path(p).chmod(0o700), f(p)))
        self.assertIn("Não foi possível ler o Docs", self.shown()["aviso"])


if __name__ == "__main__":
    unittest.main()
