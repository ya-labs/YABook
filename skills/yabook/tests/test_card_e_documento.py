"""Ligação entre card e página do Docs, e a passagem dos anexos (#973), com dados fictícios."""
import base64
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_docs
import yabook_tasks
from tasks_runtime import card_docs, doc_links, doc_transfer, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, data_lock, scaffold

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20 + b"IEND\xaeB`\x82"
FAKE_KEY = "ghp_" + "a1B2" * 9  # montada aqui para o repositório não ter nada com cara de chave
PLAN = "# Plano\n\nTexto.\n\n## A ordem\n\n- um\n- dois\n"


def pdf(text):
    stream = b"BT /F1 12 Tf 20 100 Td (" + text.encode() + b") Tj ET"
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
             b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, part)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start


def docx(*paragraphs, image=False):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        package.writestr("word/document.xml", "<w:document>%s</w:document>" % "".join(
            "<w:p><w:r><w:t>%s</w:t></w:r><w:r><w:t>%s</w:t></w:r></w:p>" % (text[:3], text[3:]) for text in paragraphs))
        if image:
            package.writestr("word/media/image1.png", PNG)
    return out.getvalue()


class CardDocumentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # um Docs só, copiado em cada teste: chamar o Git é o que demora
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temporary.cleanup)
        cls.base = Path(temporary.name).resolve()
        model = cls("git")
        model.docs = cls.base / "modelo"
        for name, text in {"README.md": "# Mapa\n\n[Docs](docs/README.md)\n", "docs/plano.md": PLAN,
                           "docs/README.md": "# Docs\n\n[Plano](plano.md)\n"}.items():
            model.write(name, text)
        model.git("init", "-q", "-b", "main")
        with open(model.docs / ".git/config", "a", encoding="utf-8") as config:
            config.write("[user]\n\tname = Teste\n\temail = teste@example.com\n[core]\n\tautocrlf = false\n")
        model.commit()

    def setUp(self):
        quick = patch("tasks_runtime.store.os.fsync")  # gravar no disco a cada edição só deixaria o teste lento
        quick.start()
        self.addCleanup(quick.stop)
        self.home = self.base / self._testMethodName
        self.docs, root, private = self.home / "docs", self.home / "tasks", self.home / "local"
        shutil.copytree(self.base / "modelo", self.docs)
        scaffold(root)
        private.mkdir()
        self.tasks = Tasks(TaskStore(root), dict(confidential=str(private), machine="casa"))
        self.store = self.tasks.store
        subjects.define(self.store, "Docs", terms=["docs"])
        self.card = self.tasks.add("tarefa", "Ligar as páginas", size=1, assunto="docs")["id"]

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.docs, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: teste")

    def write(self, name, text):
        path = self.docs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def read(self, name):
        return (self.docs / name).read_bytes().decode("utf-8")

    def links(self, card=None):
        return self.store.get(card or self.card)["data"].get("documentos", [])

    def connect(self, address="docs/plano.md#a-ordem", card=None):
        return doc_links.connect(self.tasks, self.docs, card or self.card, address)

    def check(self, correct=False):
        result = doc_links.check(self.tasks, self.docs, correct)
        return result["completar"], result["para_ver"]

    def publish(self):
        """Commit e push do Docs, com o remoto criado na primeira vez."""
        self.commit()
        if not (remote := self.home / "remoto.git").exists():
            subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
            self.git("remote", "add", "origin", remote.as_posix())
        self.git("push", "-q", "-u", "origin", "main")

    def attach(self, name, raw, local=False, card=None):
        raw = raw.encode() if isinstance(raw, str) else raw
        upload = dict(nome=name, local=local, base64=base64.b64encode(raw).decode())
        return self.tasks.update_materials(card or self.card, uploads=[upload])["anexos"][-1]["id"]

    def attachments(self):
        return [item["nome"] for item in self.store.get(self.card)["data"].get("anexos", [])]

    def copy(self, **options):
        listed = doc_transfer.copy(self.tasks, self.docs, [self.card], **options)
        return doc_transfer.copy(self.tasks, self.docs, [self.card], apply=True, approval_hash=listed["approval_hash"], **options)

    def withdraw(self, **options):
        return doc_transfer.withdraw(self.tasks, self.docs, [self.card], **options)

    # Ligação -------------------------------------------------------------
    def test_link_goes_both_ways_and_survives_conclusion(self):
        self.connect("docs/plano.md#A ordem")
        self.connect("docs/plano.md")
        self.connect("docs/plano.md")  # repetir não duplica
        self.assertEqual(self.read("docs/plano.md"), "# Plano\n\n> Card @1 · Ligar as páginas\n\nTexto.\n\n## A ordem\n\n"
                                                     "> Card @1 · Ligar as páginas\n\n- um\n- dois\n")
        self.tasks.move(self.card, "concluido")
        self.assertEqual(self.check(True), ([], []))
        shown = doc_links.of_card(self.store.get(self.card)["data"], self.docs)
        self.assertEqual([(item["pagina"], item.get("secao")) for item in shown], [("docs/plano.md", "a-ordem"), ("docs/plano.md", None)])
        self.assertTrue(all(Path(item["caminho"]).is_file() for item in shown))
        self.git("remote", "add", "origin", "https://ana:abacaxi@github.com/dono/docs.git")
        self.assertEqual(doc_links.of_card(self.store.get(self.card)["data"], self.docs)[0]["url"],
                         "https://github.com/dono/docs/blob/main/docs/plano.md#a-ordem")
        page = doc_links.of_page(self.store, self.docs, "docs/plano.md#a-ordem")
        self.assertEqual([(item["id"], item["situacao"]) for item in page["cards"]], [(self.card, "Concluído")])
        doc_links.disconnect(self.tasks, self.docs, self.card, "docs/plano.md")
        doc_links.disconnect(self.tasks, self.docs, self.card, "docs/plano.md#a-ordem")
        self.assertEqual((self.read("docs/plano.md"), self.links()), (PLAN, []))

    def test_disconnecting_on_one_computer_is_not_undone_on_the_other(self):
        self.connect()
        self.connect("docs/plano.md")
        other = self.home / "outro"
        shutil.copytree(self.docs, other)  # o outro computador ainda tem a página com as marcas
        doc_links.disconnect(self.tasks, self.docs, self.card, "docs/plano.md#a-ordem")
        result = doc_links.check(self.tasks, other, True)
        self.assertEqual(self.links(), [dict(pagina="docs/plano.md")])
        self.assertEqual((other / "docs/plano.md").read_bytes(), (self.docs / "docs/plano.md").read_bytes())
        self.assertIn("desligado", result["completar"][0])
        self.assertEqual(doc_links.check(self.tasks, other)["completar"], [])
        self.connect()  # ligar de novo volta a valer nas duas
        doc_links.check(self.tasks, other, True)
        self.assertEqual((len(self.links()), self.check()), (2, ([], [])))
        self.assertIn("## A ordem\n\n> Card @1", (other / "docs/plano.md").read_text(encoding="utf-8"))

    def test_page_shapes_keep_their_text(self):
        for name, text in {"docs/a.md": "---\ntipo: x\n---\nSem título.\n", "docs/b.md": "# T\r\nColado.\r\n",
                           "docs/c.md": "Antes.\n\n```\n# não é título\n```\n\n## Sim\nFim", "docs/d.md": "# Só título"}.items():
            with self.subTest(name):
                self.write(name, text)
                section = "#sim" if name == "docs/c.md" else ""
                self.connect(name + section)
                other = self.tasks.add("tarefa", "Outro card", size=1)["id"]
                self.connect(name + section, card=other)
                self.assertEqual(self.check(), ([], []))
                lines = [line for line in self.read(name).splitlines() if line and not line.startswith("> Card @")]
                self.assertEqual(lines, [line for line in text.splitlines() if line])
                self.assertEqual("\r\n" in text, "\r\n" in self.read(name))

    def test_missing_side_is_completed(self):
        self.write("docs/plano.md", PLAN.replace("## A ordem\n", "## A ordem\n\n> Card @1 · Ligar as páginas\n"))
        other = self.tasks.add("tarefa", "Só no card", size=1, documentos=[dict(pagina="docs/plano.md")])["id"]
        before = self.read("docs/plano.md")
        self.assertEqual(len(self.check()[0]), 2)
        self.assertEqual((self.read("docs/plano.md"), self.links()), (before, []))  # sem corrigir, só mostra
        self.check(True)
        self.assertEqual(self.links(), [dict(pagina="docs/plano.md", secao="a-ordem")])
        self.assertIn("# Plano\n\n> Card @2 · Só no card\n", self.read("docs/plano.md"))
        self.assertEqual(self.check(), ([], []))
        self.assertEqual(len(self.links(other)), 1)

    def test_link_follows_page_section_title_and_number(self):
        self.connect()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: liga")
        text = self.read("docs/plano.md").replace("## A ordem", "## A sequência")
        (self.docs / "docs/plano.md").unlink()
        self.write("docs/planos/novo.md", text)
        self.tasks.edit(self.card, dict(titulo="Ligar tudo"))
        self.check(True)
        self.assertEqual(self.links(), [dict(pagina="docs/planos/novo.md", secao="a-sequência")])
        self.assertIn("> Card @1 · Ligar tudo\n", self.read("docs/planos/novo.md"))
        task = self.store.get(self.card)
        self.store.save(dict(task["data"], numero=9), task["body"], task["revision"])
        self.check(True)
        self.assertIn("> Card @9 · Ligar tudo\n", self.read("docs/planos/novo.md"))
        self.assertEqual(self.check(), ([], []))

    def test_vanished_side_is_reported_and_nothing_is_lost(self):
        self.connect()
        self.write("README.md", "# Mapa\n\n> Card @77 · Card que não existe\n")
        self.write("docs/plano.md", "# Plano\n")
        todo, problems = self.check(True)
        self.assertEqual(todo, [])
        self.assertEqual(len(problems), 2)
        self.assertIn("a-ordem, que não existe mais", problems[0])
        self.assertIn("@77", problems[1])
        (self.docs / "docs/plano.md").unlink()
        self.assertIn("não está nesta cópia do Docs", self.check(True)[1][0])
        self.assertEqual(self.links(), [dict(pagina="docs/plano.md", secao="a-ordem")])

    def test_number_of_another_card_is_not_linked(self):
        self.write("docs/README.md", "# Docs\n\n> Card @1 · Título de outro card\n")
        before = self.store.get(self.card)["revision"]
        todo, problems = self.check(True)
        self.assertEqual((todo, self.links()), ([], []))
        self.assertEqual(self.store.get(self.card)["revision"], before)  # aviso não regrava o card
        self.assertIn("confira o número", problems[0])
        self.assertIn("Título de outro card", self.read("docs/README.md"))

    def test_invalid_addresses_are_refused(self):
        for page in ("../fora.md", "/x.md", "C:/x.md", "a\\b.md", "a/../b.md"):
            with self.subTest(page), self.assertRaises(ValueError):
                self.tasks.edit(self.card, dict(documentos=[dict(pagina=page)]))
        with self.assertRaisesRegex(ValueError, "Seções: a-ordem"):
            self.connect("docs/plano.md#nada")

    def test_file_list_title_is_reused(self):
        self.write("docs/a.pdf", "x")
        self.connect("docs/a.pdf")
        listed = self.read("docs/README.md")
        doc_links.disconnect(self.tasks, self.docs, self.card, "docs/a.pdf")
        self.connect("docs/a.pdf")
        self.assertEqual(self.read("docs/README.md").split(), listed.split())
        self.assertEqual(self.check(), ([], []))

    def test_mark_is_not_a_repeated_passage(self):
        self.tasks.edit(self.card, dict(titulo="Título comprido " + "x" * 100))
        self.connect("docs/plano.md")
        self.connect("docs/README.md")
        self.assertEqual(yabook_docs.check(self.docs)["repetidos"], [])

    # Passagem dos anexos ---------------------------------------------------
    def test_transfer_copies_checks_links_and_only_then_withdraws(self):
        files = {"Plano da tela.md": "# Tela\n\nTexto.\n", "notas.txt": "uma\r\nduas\r\n", "Manual.pdf": pdf("Como usar a tela"),
                 "Carta.docx": docx("Bom dia"), "Tela.png": PNG}
        keys = {name: self.attach(name, raw) for name, raw in files.items()}
        listed = doc_transfer.copy(self.tasks, self.docs, [self.card], seen=[keys["Tela.png"][:12], keys["Manual.pdf"][:12]])
        self.assertEqual(len(listed["copiar"]), 5)
        self.assertEqual(sorted(p.name for p in (self.docs / "docs").iterdir()), ["README.md", "plano.md"])  # só a lista
        with self.assertRaisesRegex(ValueError, "não foi aprovada"):
            doc_transfer.copy(self.tasks, self.docs, [self.card], apply=True)
        result = self.copy(seen=[keys["Tela.png"][:12], keys["Manual.pdf"][:12]])
        places = {row["nome"]: row["destino"] for row in result["copiados"]}
        self.assertEqual((places["Plano da tela.md"], places["Manual.pdf"]), ("docs/planos/1-plano-da-tela.md", "docs/arquivos/1-manual.pdf"))
        self.assertRegex(places["notas.txt"], r"^docs/registros/\d{4}-\d\d-\d\d-1-notas\.txt$")
        self.assertEqual((self.docs / places["Manual.pdf"]).read_bytes(), files["Manual.pdf"])
        self.assertIn("- [1-manual.pdf](1-manual.pdf) · Card @1 · Ligar as páginas", self.read("docs/arquivos/README.md"))
        self.assertEqual(self.check(), ([], []))
        self.assertEqual(yabook_docs.check(self.docs, correct=True)["para_ver"], [])  # o índice acha as páginas novas
        self.assertIn("(arquivos/README.md)", self.read("docs/README.md"))
        self.assertEqual(len(self.attachments()), 5)  # continuam no card
        self.assertEqual(len(self.copy()["ja_no_docs"]), 5)  # repetir não copia de novo

        self.assertEqual(self.withdraw()["retirar"], [])  # ainda sem commit
        self.publish()
        with self.assertRaises(ValueError):
            self.withdraw(apply=True)
        result = self.withdraw(apply=True, approval_hash=self.withdraw()["approval_hash"])
        self.assertEqual((len(result["retirados"]), self.attachments(), len(self.links())), (5, [], 5))
        self.assertEqual(self.check(), ([], []))

    def test_with_a_remote_only_what_was_pushed_leaves_the_card(self):
        self.attach("nota.md", "# Nota\n")
        self.copy()
        self.commit()
        self.assertEqual(self.withdraw()["retirar"], [])  # sem remoto, a cópia só existe nesta máquina
        remote = self.home / "remoto.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        self.git("remote", "add", "origin", remote.as_posix())
        self.assertIn("push", self.withdraw()["ficam"][0]["motivo"])
        self.git("push", "-q", "-u", "origin", "main")
        self.assertEqual(len(self.withdraw()["retirar"]), 1)
        remote.rename(self.home / "fora")  # o que esta máquina lembra do remoto não basta
        self.assertIn("remoto", self.withdraw()["ficam"][0]["motivo"])
        (self.home / "fora").rename(remote)
        self.git("branch", "outra")
        self.git("branch", "-u", "outra")  # acompanhar outra branch daqui não é ter enviado
        self.assertEqual(self.withdraw()["retirar"], [])

    def test_withdraw_reaches_the_remote_without_holding_the_tasks_lock(self):
        self.attach("nota.md", "# Nota\n")
        self.copy()
        self.publish()
        original, free = card_docs._git, []

        def git(root):
            run = original(root)

            def other():  # outra linha de execução: a trava pode ser pedida de novo por quem já a tem
                try:
                    with data_lock(self.tasks.store.root, timeout=0.2):
                        free.append(True)
                except BlockingIOError:
                    free.append(False)

            def call(*args):
                if args[0] == "fetch":
                    thread = threading.Thread(target=other)
                    thread.start()
                    thread.join()
                return run(*args)
            return call

        with patch.object(card_docs, "_git", git):
            self.assertEqual(len(self.withdraw()["retirar"]), 1)
        self.assertEqual(free, [True])

    def test_withdraw_approval_is_only_for_the_copy_that_was_seen(self):
        self.attach("nota.md", "# Nota\n\nUma linha.\n")
        self.copy()
        self.publish()
        approved = self.withdraw()["approval_hash"]
        page = next((self.docs / "docs/registros").glob("*nota.md"))
        page.write_text(page.read_text(encoding="utf-8") + "\nTexto novo.\n", encoding="utf-8")
        self.publish()
        with self.assertRaisesRegex(ValueError, "a lista mudou"):
            self.withdraw(apply=True, approval_hash=approved)
        page.write_text("# Nota\n", encoding="utf-8")
        self.publish()
        released = self.withdraw()["ficam"][0]["chave"]
        self.assertEqual(len(self.withdraw(seen=[released])["retirar"]), 1)
        page.write_text("# Outra\n", encoding="utf-8")
        self.publish()
        self.assertEqual(self.withdraw(seen=[released])["retirar"], [])  # liberar uma versão não libera a seguinte
        self.assertEqual(self.attachments(), ["nota.md"])

    def test_text_written_by_another_chat_during_the_copy_stays(self):
        docs = doc_links._open(self.docs)
        self.write("docs/arquivos/README.md", "# Arquivos\n")
        self.write("docs/arquivos/tela.png", "x")
        docs = doc_links._open(self.docs)
        self.write("docs/arquivos/README.md", "# Arquivos\n\nTexto de outro chat.\n")
        self.write("docs/plano.md", PLAN + "\nOutra linha.\n")
        for address in ("docs/arquivos/tela.png", "docs/plano.md"):
            doc_links.connect(self.tasks, self.docs, self.card, address, None, docs)
        self.assertIn("Texto de outro chat.", self.read("docs/arquivos/README.md"))
        self.assertIn("tela.png", self.read("docs/arquivos/README.md"))
        self.assertIn("Outra linha.", self.read("docs/plano.md"))
        stale = doc_links._open(self.docs)
        stale.pages["docs/plano.md"] = PLAN  # outro chat ligou depois da leitura: a marca não se repete
        doc_links._mark(stale, ("docs/plano.md", ""), self.store.get(self.card)["data"])
        self.assertEqual(self.read("docs/plano.md").count("Ligar as páginas"), 1)

    def test_damaged_copy_keeps_the_attachment(self):
        self.attach("nota.md", "# Nota\n\nUma linha.\n")
        self.attach("Carta.docx", docx("Bom dia"))
        self.copy()
        for path in (self.docs / "docs").rglob("*nota.md"):
            path.write_text("# Nota\n", encoding="utf-8")
        for path in (self.docs / "docs").rglob("*.docx"):
            path.write_bytes(path.read_bytes()[:40])
        self.publish()
        result = self.withdraw()
        self.assertEqual(result["retirar"], [])
        self.assertEqual(sorted("não abre" in row["motivo"] for row in result["ficam"]), [False, True])
        key = next(row["chave"] for row in result["ficam"] if row["nome"] == "nota.md")
        self.assertEqual([row["nome"] for row in self.withdraw(seen=[key])["retirar"]], ["nota.md"])

    def test_copy_deleted_from_the_docs_keeps_the_attachment(self):
        self.attach("nota.md", "# Nota\n")
        self.copy()
        self.publish()
        next((self.docs / "docs/registros").glob("*nota.md")).unlink()  # apagada aqui; a versão enviada ainda existe
        result = self.withdraw()
        self.assertEqual(result["retirar"], [])
        self.assertIn("não está mais", result["ficam"][0]["motivo"])

    def test_lost_repeated_line_is_noticed(self):
        original = b"# A\n- ok\n# B\n- ok\n"
        self.assertTrue(doc_transfer._same("a.md", original, b"# A\r\n\r\n> Card @1 \r\n- ok\r\n# B\r\n- ok\r\n"))
        self.assertFalse(doc_transfer._same("a.md", original, b"# A\n- ok\n# B\n"))

    def test_file_ignored_by_the_docs_is_not_copied(self):
        self.write(".gitignore", "*.docx\n")
        self.attach("Carta.docx", docx("Bom dia"))
        result = self.copy()
        self.assertEqual((result["copiados"], result["falharam"]), ([], []))
        self.assertIn(".gitignore", result["ficam"][0]["motivo"])
        self.assertFalse(list(self.docs.rglob("*.docx")))

    def test_every_part_of_an_office_file_is_searched(self):
        def package(name, raw):
            out = io.BytesIO(docx("Bom dia"))
            with zipfile.ZipFile(out, "a") as parts:
                parts.writestr(name, raw)
            return doc_transfer.secret("a.docx", out.getvalue())
        self.assertEqual(package("word/header1.xml", ("<w:p>%s</w:p>" % FAKE_KEY).encode("utf-16")), ("tem token ou chave", True))
        self.assertIn("não lê", package("word/afchunk.html", FAKE_KEY)[0])
        self.assertEqual(package("docProps/thumbnail.jpeg", b"x"), (None, False))

    def test_secrets_are_never_copied_nor_shown(self):
        names = {"chave.md": "# Acesso\n\n" + FAKE_KEY, "Chave.docx": docx("usar " + FAKE_KEY), "Chave.pdf": pdf(FAKE_KEY)}
        keys = [self.attach(name, raw)[:12] for name, raw in names.items()]
        result = self.copy(seen=keys)
        by_name = {row["nome"]: row["motivo"] for row in result["ficam"]}
        self.assertEqual(by_name["chave.md"], "tem token ou chave na linha 3")
        self.assertIn("tem token", by_name["Chave.docx"])
        if doc_transfer._pdf_text(pdf("teste")).strip():  # sem o pdftotext, o PDF espera a pessoa abrir
            self.assertIn("tem token", by_name["Chave.pdf"])
            self.assertEqual(result["copiados"], [])
        self.assertNotIn(FAKE_KEY, json.dumps(result))

    def test_key_formats_are_certain(self):
        for key in ("glpat-" + "a1B2" * 5, "ASIA" + "ABCD1234" * 2, "xoxe-" + "1234567890"):
            with self.subTest(key[:5]):
                self.assertEqual(doc_transfer.secret("a.md", key.encode()), ("tem token ou chave na linha 1", True))

    def test_common_password_shapes_are_noticed(self):
        sure = ["npm_" + "a1B2" * 6, "hf_" + "a1B2" * 6, "sk_" + "live_" + "a1B2" * 4, "glpat-" + "a1B2" * 4, "AIza" + "a1B2" * 8]
        doubt = ["senha: abacaxi", "senha é abacaxi", "senha abacaxi", "login ana / senha abacaxi", "password=abacaxi", "PIN: 4821",
                 "Senha\n\nabacaxi", "senha (abacaxi)", "usa abacaxi77 como senha", "código de acesso: 9931", "a senha agora virou abacaxi",
                 "| Nome | PIN |\n|---|---|\n| ana | 4821 |", "mysql -uroot -pabacaxi9", "curl -u ana:abacaxi http://servidor",
                 "https://ana:abacaxi@servidor/x", "https://:abacaxi@servidor", "postgres://ana:aba/caxi@servidor/x", "aB3" * 14]
        for text in sure + doubt:
            with self.subTest(text[:12]):
                reason, certain = doc_transfer.secret("a.md", ("# Nota\n\n" + text).encode())
                self.assertRegex(reason or "", "token ou chave na linha 3" if text in sure else "senha ou token na linha [35]")
                self.assertEqual(certain, text in sure)
                self.assertNotIn("abacaxi", reason)
                self.assertIsNotNone(doc_transfer.secret("a.docx", docx(*text.split("\n")))[0])

    def test_links_and_notes_of_office_files_are_searched(self):
        def package(kind, name, raw):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as parts:
                parts.writestr({"docx": "word/document.xml", "odt": "content.xml"}[kind], "<d><p>Bom dia</p></d>")
                parts.writestr(name, raw)
            return doc_transfer.secret("a." + kind, out.getvalue())
        address = "https://ana:abacaxi@servidor/x"
        for kind, name, raw in (("docx", "word/_rels/document.xml.rels", '<R Target="%s"/>' % address),
                                ("docx", "word/_rels/footnotes.xml.rels", "<R Target='%s'/>" % address),
                                ("docx", "word/comments.xml", "<w:comment><w:p>senha: abacaxi</w:p></w:comment>"),
                                ("docx", "word/footnotes.xml", "<w:p>senha: abacaxi</w:p>"), ("docx", "word/footer1.xml", "<w:p>senha: abacaxi</w:p>"),
                                ("docx", "word/header1.xml", '<pic descr="senha: abacaxi"/>'),
                                ("odt", "styles.xml", '<text:a xlink:href="%s">site</text:a>' % address),
                                ("odt", "meta.xml", "<office:annotation><text:p>senha: abacaxi</text:p></office:annotation>")):
            with self.subTest(name + raw[:12]):
                self.assertIn("parece ter senha", package(kind, name, raw)[0] or "")
        self.assertEqual(package("odt", "styles.xml", '<text:a xlink:href="https://exemplo.com/guia">guia</text:a>'), (None, False))

    def test_pdf_is_never_called_clean(self):
        with patch.object(doc_transfer, "_pdf_text", return_value="Como usar a tela"):
            self.assertIn("não conferido, abra o arquivo", doc_transfer.secret("a.pdf", pdf("Como usar a tela"))[0] or "")

    def test_registered_term_waits_for_the_person(self):
        self.attach("Nota.docx", docx("Reunião do projeto-lua"))
        self.attach("Outra.docx", docx("Reunião comum"))
        self.store.terms = ["projeto-lua"]
        result = doc_transfer.copy(self.tasks, self.docs, [self.card])
        self.assertEqual([row["nome"] for row in result["copiar"]], ["Outra.docx"])
        self.assertIn("termo confidencial", result["precisam_de_voce"][0]["motivo"])
        self.assertNotIn("projeto-lua", json.dumps(result))

    def test_doubt_waits_for_the_person(self):
        doubts = {"a.md": "Senha do banco: abacaxi", "b.md": "| Usuário | Senha |\n|---|---|\n| ana | abacaxi |",
                  "c.csv": "nome,senha\nana,abacaxi", "d.docx": docx("Senha", "abacaxi"), "e.docx": docx("Bom dia", image=True),
                  "f.png": PNG, "g.md": "http://ana:abacaxi@servidor/x", "h.md": "a senha é abacaxi", "i.md": "DB_PASSWORD=abacaxi",
                  "j.md": "**Senha:** `abacaxi`", "k.docx": docx("http://ana:abacaxi@servidor/x"),
                  "l.md": '"accessToken": "abacaxi"', "m.md": "segredo: abacaxi", "n.md": "## Senha\n\nabacaxi",
                  "o.md": "SMTP_PASS=abacaxi", "p.csv": "user,pass\nana,abacaxi"}
        keys = {name: self.attach(name, raw) for name, raw in doubts.items()}
        self.attach("livre.md", "# Gasto\n\nTokens: 500 por dia. Troque a senha quando pedir. Senha: [senha] O teste vai de pass a fail.\n")
        result = doc_transfer.copy(self.tasks, self.docs, [self.card])
        self.assertEqual(sorted(row["nome"] for row in result["precisam_de_voce"]), sorted(doubts))
        self.assertEqual([row["nome"] for row in result["copiar"]], ["livre.md"])
        self.assertNotIn("abacaxi", json.dumps(result))
        released = doc_transfer.copy(self.tasks, self.docs, [self.card], seen=[keys["f.png"][:12]])
        self.assertEqual([row["nome"] for row in released["copiar"]], ["f.png", "livre.md"])
        self.assertNotEqual(released["approval_hash"], result["approval_hash"])

    def test_what_must_stay_is_explained(self):
        self.attach("interno.md", "# Interno\n", local=True)
        self.attach("quebrado.pdf", b"%PDF-1.4 cortado")
        self.attach("guia.md", "# Guia\n")
        subjects.define(self.store, "Docs", document="@1:guia.md")
        reasons = {row["nome"]: row["motivo"] for row in doc_transfer.copy(self.tasks, self.docs)["ficam"]}
        self.assertIn("confidencial", reasons["interno.md"])
        self.assertIn("não abre", reasons["quebrado.pdf"])
        self.assertIn("documento do assunto", reasons["guia.md"])
        allowed = doc_transfer.copy(self.tasks, self.docs, confidential=True)
        self.assertEqual([row["nome"] for row in allowed["copiar"]], ["interno.md"])
        loose = self.tasks.add("tarefa", "Sem assunto", size=1)["id"]
        self.attach("x.md", "# X\n", card=loose)
        self.assertIn("--assunto", doc_transfer.copy(self.tasks, self.docs, [loose])["ficam"][0]["motivo"])
        self.assertEqual(len(doc_transfer.copy(self.tasks, self.docs, [loose], subject="docs")["copiar"]), 1)

    def test_attachment_with_general_document_stays(self):
        key = self.attach("interno.md", "# Interno\n\nTexto.\n", local=True)
        self.copy(confidential=True)
        self.publish()
        self.assertEqual(len(self.withdraw()["retirar"]), 1)
        task = self.store.get(self.card)
        document = dict(anexo=key)
        with patch.object(self.store, "list", return_value=[dict(task, data=dict(task["data"], documentos_gerais=[document]))]):
            result = doc_transfer.withdraw(self.tasks, self.docs)
        self.assertEqual(result["retirar"], [])
        self.assertIn("documento geral", result["ficam"][0]["motivo"])

    # Comandos ------------------------------------------------------------
    def test_commands_and_the_docs_check(self):
        config = self.home / "config.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.store.root), machine="casa"), plano=dict(docs=str(self.docs)))),
                          encoding="utf-8")
        run = lambda *args: yabook_tasks.run(yabook_tasks.build_parser().parse_args(["--config", str(config), *args]))
        run("documento", "ligar", "@1", "docs/plano.md")
        self.assertEqual(run("show", "@1")["documentos"][0]["caminho"], str(self.docs / "docs/plano.md"))
        self.assertEqual(run("documento", "ver", "docs/plano.md")["cards"][0]["card"], "@1")
        self.assertEqual(len(run("documento", "ver", "@1")["documentos"]), 1)
        self.assertFalse(run("documento", "transferir", "@1")["gravado"])
        with self.assertRaises(ValueError):
            run("documento", "retirar", "--confidenciais")
        self.write("docs/README.md", self.read("docs/README.md") + "\n> Card @1 · Ligar as páginas\n")
        with patch.dict("os.environ", YABOOK_CONFIG=str(config)), patch.object(yabook_tasks, "CONFIG", str(config)), \
                patch("tasks_runtime.sync_worker.schedule") as schedule:
            for extra, expected in ((), "a completar"), (("--corrigir",), "completada"):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(yabook_docs.main(["conferir", *extra]), 0)
                self.assertIn("Ligação com os cards " + expected, output.getvalue())
            schedule.assert_called_once()
        self.assertEqual(len(self.links()), 2)


if __name__ == "__main__":
    unittest.main()
