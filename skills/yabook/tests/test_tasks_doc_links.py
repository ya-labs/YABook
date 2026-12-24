"""Vínculo entre card e Docs e passagem dos anexos (#973), com dados fictícios e repositórios isolados."""
import base64
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_docs
import yabook_tasks
from tasks_runtime import doc_links, doc_transfer, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

PAGES = {
    "README.md": "# Mapa\n\n- [Docs](docs/README.md)\n",
    "docs/README.md": "# Docs\n\n- [Plano](plano.md)\n",
    "docs/plano.md": "# Plano\n\nTexto.\n\n## 1. A ordem\n\nPrimeiro isto.\n\n## 2. O fim\nSem linha em branco.\n",
}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20 + b"IEND\xaeB`\x82"
FAKE = "gh" + "p_" + "a1B2" * 9  # montado aqui para nenhum verificador achar que é de verdade


def pdf(text):
    stream = b"BT /F1 12 Tf 40 100 Td (%s) Tj ET" % text.encode()
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
             b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    raw, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(raw))
        raw += b"%d 0 obj\n%s\nendobj\n" % (number, part)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    return raw + b"xref\n0 6\n0000000000 65535 f \n" + table + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(raw)


def office(**parts):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as package:
        for name, text in parts.items():
            package.writestr(name.replace("__", "/") + ".xml", text)
    return raw.getvalue()


def docx(body):
    return office(word__document="<w:document><w:body>%s</w:body></w:document>" % body)


class DocLinksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # um repositório só, copiado em cada teste: chamar o Git é o que demora
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.base = Path(temporary.name)
        fsync = patch("os.fsync")  # a espera pelo disco era um terço do tempo
        fsync.start()
        cls.addClassCleanup(fsync.stop)
        model = cls("git")
        model.docs_root = cls.base / "modelo"
        for name, text in PAGES.items():
            model.write(name, text)
        model.git("init", "-q", "-b", "main", "--template=")
        with open(model.docs_root / ".git/config", "a", encoding="utf-8") as config:
            config.write("[user]\n\tname = Teste\n\temail = teste@example.com\n[core]\n\tautocrlf = false\n"
                         "[branch \"main\"]\n\tremote = .\n\tmerge = refs/heads/servidor\n")
        model.commit()
        model.push()
        scaffold(cls.base / "modelo-tasks")

    def setUp(self):
        folder = self.base / self._testMethodName
        self.docs_root = folder / "docs"
        shutil.copytree(self.base / "modelo", self.docs_root)
        self.private = folder / "local"
        self.private.mkdir()
        shutil.copytree(self.base / "modelo-tasks", folder / "tasks")
        self.config = folder / "config.json"
        cfg = dict(root=str(folder / "tasks"), confidential=str(self.private), machine="casa", sync_automatico=False)
        self.config.write_text(json.dumps(dict(tasks=cfg, plano=dict(docs=str(self.docs_root)))), encoding="utf-8")
        self.store = TaskStore(folder / "tasks", terms=["ambiente-interno"])
        self.tasks = Tasks(self.store, cfg)
        subjects.define(self.store, "Docs", ["docs"])
        self.card = self.tasks.add("tarefa", "Ligar as páginas", size=1, assunto="docs")["id"]

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.docs_root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: teste")

    def push(self):
        self.git("branch", "-f", "servidor", "HEAD")

    def write(self, name, content):
        path = self.docs_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def read(self, name):
        return (self.docs_root / name).read_bytes().decode("utf-8")

    def docs(self):
        return yabook_docs.Docs(self.docs_root)

    def data(self, field="documentos", card=None):
        return self.store.get(card or self.card)["data"].get(field, [])

    def link(self, address):
        return doc_links.link(self.tasks, self.docs(), self.card, address)

    def check(self, fix=False):
        return doc_links.check(self.tasks, self.docs(), fix)

    def attach(self, name, content, local=False, card=None):
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        upload = dict(nome=name, local=local, base64=base64.b64encode(raw).decode())
        return self.tasks.update_materials(card or self.card, uploads=[upload])["anexos"][-1]["id"]

    def transfer(self, apply=False, **options):
        return doc_transfer.run(self.tasks, self.docs(), [self.card], apply=apply, **options)

    def approve(self, **options):
        return self.transfer(apply=True, approval_hash=self.transfer(**options)["approval_hash"], **options)

    def cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch("tasks_runtime.sync_worker.schedule"):
            code = yabook_tasks.main(["--config", str(self.config), *args])
        return code, json.loads(output.getvalue())

    # Vínculo ------------------------------------------------------------
    def test_card_leva_a_secao_e_a_pagina_leva_ao_card_mesmo_concluido(self):
        code, result = self.cli("documento", "ligar", "@1", "docs/plano.md#2-o-fim")
        self.assertEqual((code, result["documento"]), (0, "docs/plano.md#2-o-fim"))
        self.assertIn("## 2. O fim\n\n**Card:** @1 — Ligar as páginas\n\nSem linha", self.read("docs/plano.md"))
        self.tasks.move(self.card, "concluido")
        self.assertEqual(self.check(), dict(a_corrigir=[], para_ver=[]))
        shown = self.cli("show", "@1")[1]["documentos"]
        self.assertEqual([(item["endereco"], item["existe"]) for item in shown], [("docs/plano.md#2-o-fim", True)])
        self.assertTrue(Path(shown[0]["arquivo"]).samefile(self.docs_root / "docs/plano.md"))
        card, = self.cli("documento", "ver", "docs/plano.md")[1]["cards"]
        self.assertEqual((card["card"], card["situacao"]), ("@1", "Concluído"))
        self.assertEqual(self.cli("documento", "ver", "docs/plano.md#1-a-ordem")[1]["cards"], [])

    def test_ligar_de_novo_nao_repete_e_desligar_devolve_a_pagina(self):
        for address in ("docs/plano.md#1-a-ordem", "docs/plano.md", "docs/plano.md#plano"):
            for _ in range(2):
                self.link(address)
        self.assertEqual((self.data(), self.read("docs/plano.md").count("**Card:**")), (["docs/plano.md#1-a-ordem", "docs/plano.md"], 2))
        for address in self.data():
            doc_links.unlink(self.tasks, self.docs(), self.card, address)
        self.assertEqual((self.data(), self.read("docs/plano.md")), ([], PAGES["docs/plano.md"]))

    def test_pagina_com_crlf_ou_cabecalho_continua_como_estava(self):
        self.write("docs/w.md", "# Título\r\n\r\nTexto.\r\n")
        self.write("docs/f.md", "---\nnome: x\n---\nTexto.\n")
        self.link("docs/w.md")
        self.link("docs/f.md")
        self.assertEqual(self.read("docs/w.md"), "# Título\r\n\r\n**Card:** @1 — Ligar as páginas\r\n\r\nTexto.\r\n")
        self.assertEqual(self.read("docs/f.md"), "---\nnome: x\n---\n**Card:** @1 — Ligar as páginas\n\nTexto.\n")
        self.assertEqual(self.check()["a_corrigir"], [])

    def test_endereco_errado_nao_muda_nada(self):
        for address in ("docs/nada.md", "docs/plano.md#nada", "../fora.md", "https://exemplo.com/x.md", ""):
            with self.subTest(address), self.assertRaises(ValueError):
                self.link(address)
        self.write("docs/ambiente-interno.md", "# X\n")
        with self.assertRaisesRegex(ValueError, "confidencial"):
            self.link("docs/ambiente-interno.md")
        self.assertEqual((self.data(), self.read("docs/ambiente-interno.md")), ([], "# X\n"))

    def test_conferir_completa_o_lado_que_falta_e_acompanha_mudancas(self):
        self.tasks.edit(self.card, dict(documentos=["docs/plano.md"]))  # só no card
        self.write("docs/outra.md", "# Outra\n\n**Card:** @1\n\n```\n**Card:** @9 — Exemplo\n```\n")  # só na página
        self.link("docs/plano.md#1-a-ordem")
        self.assertEqual(len(self.check()["a_corrigir"]), 3)
        self.assertEqual(self.data(), ["docs/plano.md", "docs/plano.md#1-a-ordem"])  # sem --corrigir, nada muda
        self.check(fix=True)
        self.assertEqual(self.check(), dict(a_corrigir=[], para_ver=[]))
        self.assertIn("**Card:** @1 — Ligar as páginas", self.read("docs/outra.md"))
        self.commit()
        text = self.read("docs/plano.md").replace("1. A ordem", "1. A nova ordem")
        (self.docs_root / "docs/plano.md").unlink()
        self.write("docs/planos/novo.md", text)
        self.tasks.edit(self.card, dict(titulo="Ligar card e página"))
        self.check(fix=True)
        self.assertEqual(self.check(), dict(a_corrigir=[], para_ver=[]))
        self.assertEqual(self.data(), ["docs/planos/novo.md", "docs/planos/novo.md#1-a-nova-ordem", "docs/outra.md"])
        self.assertEqual(self.read("docs/planos/novo.md").count("@1 — Ligar card e página"), 2)

    def test_conferir_avisa_quando_um_lado_some_ou_o_numero_e_de_outro_card(self):
        self.link("docs/plano.md#1-a-ordem")
        self.write("docs/plano.md", PAGES["docs/plano.md"].replace("## 1. A ordem", "## Outra"))
        self.write("docs/README.md", "# Docs\n\n**Card:** @77 — Sumiu\n\n## B\n\n**Card:** @1 — Título de outro card\n")
        result = self.check(fix=True)
        self.assertEqual((result["corrigido"], sorted(item["detalhe"] for item in result["para_ver"])), ([], [
            "a seção não existe mais", "o card não existe mais", "o card tem outro título; confira o número"]))
        (self.docs_root / "docs/plano.md").unlink()
        self.assertIn("a página não existe mais", [item["detalhe"] for item in self.check()["para_ver"]])
        self.assertEqual(self.data(), ["docs/plano.md#1-a-ordem"])

    # Transferência ------------------------------------------------------
    def test_copia_abre_liga_e_so_retira_depois_do_envio(self):
        word = docx("<w:p><w:r><w:t>Texto do Word</w:t></w:r></w:p>")
        files = {"Notas da reunião.md": b"# Notas\n\nCombinado.\n", "Estudo final.docx": word, "tela.png": PNG, "lista.txt": b"um\r\ndois\r\n"}
        keys = {name: self.attach(name, content) for name, content in files.items()}
        reviewed = [keys["tela.png"][:12]]
        listed = self.transfer(reviewed=reviewed)
        self.assertIn("Vai para o Docs (4)", listed["lista"])
        self.assertEqual((self.git("status", "--short"), self.data()), ("", []))
        with self.assertRaisesRegex(ValueError, "lista"):
            self.transfer(apply=True, reviewed=reviewed)
        done = self.approve(reviewed=reviewed)
        places = {Path(item["documento"]).suffix: item["documento"] for item in done["copiados"]}
        self.assertRegex(places[".md"], r"^docs/registros/\d{4}-\d\d-\d\d-Notas-da-reunião\.md$")
        self.assertEqual((places[".docx"], places[".png"]), ("docs/arquivos/Estudo-final.docx", "docs/arquivos/tela.png"))
        self.assertEqual([(self.docs_root / places[kind]).read_bytes() for kind in (".docx", ".png", ".txt")],
                         [word, PNG, files["lista.txt"]])
        self.assertIn("- [tela.png](tela.png) — **Card:** @1 — Ligar as páginas", self.read("docs/arquivos/README.md"))
        self.assertIn("**Card:** @1", self.read(places[".md"]))
        self.assertEqual((sorted(self.data()), self.check()), (sorted(places.values()), dict(a_corrigir=[], para_ver=[])))
        self.assertIn("Já está no Docs (4)", self.transfer()["lista"])
        self.assertEqual(yabook_docs.check(self.docs_root, correct=True)["para_ver"], [])  # o índice do Docs acha as páginas novas
        self.assertIn("(arquivos/README.md)", self.read("docs/README.md"))
        for step in (lambda: None, self.commit):  # sem commit e sem push, o anexo não sai
            step()
            held = self.transfer(retire=True)
            self.assertNotIn("approval_hash", held)
            self.assertIn("faça commit e push", held["lista"])
        self.push()
        self.write(places[".md"], self.read(places[".md"]) + "\nMais um combinado.\n")  # a página pode continuar mudando
        with self.assertRaises(ValueError):
            self.transfer(apply=True, retire=True)
        self.assertEqual(len(self.data("anexos")), 4)
        self.assertEqual(len(self.approve(retire=True)["retirados"]), 4)
        self.assertEqual((self.data("anexos"), sorted(self.data())), ([], sorted(places.values())))

    def test_credencial_nunca_e_copiada_e_suspeita_espera_a_pessoa(self):
        blocked = self.attach("acesso.md", "# Acesso\n\nUse " + FAKE + "\n")
        doubt = self.attach("banco.docx", docx("<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Sen</w:t></w:r><w:r><w:t>ha</w:t></w:r></w:p></w:tc>"
                                               "<w:tc><w:p><w:r><w:t>quartzo93</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"))
        private = self.attach("Interno.md", "Texto comum.\n", local=True)
        listed = self.transfer()
        self.assertNotIn("approval_hash", listed)
        self.assertIn("tem credencial: token do GitHub ou GitLab na linha 3", listed["lista"])
        self.assertIn("pode ter senha ou token", listed["lista"])
        self.assertIn("autorização da empresa", listed["lista"])
        self.assertFalse("quartzo93" in listed["lista"] or FAKE in listed["lista"])
        with self.assertRaisesRegex(ValueError, "--conferido"):
            self.transfer(reviewed=[blocked[:12]])
        done = self.approve(reviewed=[doubt[:12], private[:12]])
        self.assertEqual(len(done["copiados"]), 2)
        self.assertFalse([path for path in self.docs_root.rglob("*acesso*")])

    def test_procura_de_senha(self):
        cell = "<c r=\"A1\" t=\"s\"><v>%d</v></c>"
        sheet = office(xl__workbook="<workbook/>", xl__sharedStrings="<sst>" + "".join("<si><t>%s</t></si>" % text for text in (
            "Usuário", "Senha", "joao", "quartzo93")) + "</sst>", xl__worksheets__sheet1="<sheetData><row>%s%s</row><row>%s%s</row></sheetData>" % tuple(
                cell % number for number in range(4)))
        found = lambda name, raw: doc_transfer.secrets(doc_transfer.opened(name, raw)[0])
        self.assertTrue(found("a.xlsx", sheet)[1])
        for text in ("senha: quartzo93", "Senha do banco = quartzo93", "DB_PASSWORD=quartzo93", '{"api_key": "quartzo93"}',
                     "| Usuário | Senha |\n|---|---|\n| joao | quartzo93 |"):
            self.assertTrue(found("a.md", text.encode())[1], text)
        self.assertTrue(found("a.csv", b"usuario;senha\njoao;quartzo93\n")[1])
        for text in ("-----BEGIN RSA " + "PRIVATE KEY-----", "postgres://ana:" + "quartzo93@servidor/base", "Bearer " + "a1" * 12):
            self.assertTrue(found("a.md", text.encode())[0], text)
        for text in ("Trocar a senha toda semana.", "Senha: [senha]", "Procura por senha, token e credencial antes de copiar.",
                     "| Assunto | Texto |\n|---|---|\n| Senhas | regra da casa |", "O tokenizador: mede o texto"):
            self.assertEqual(found("a.md", text.encode()), ([], []), text)

    def test_arquivo_que_nao_abre_ou_que_o_tasks_usa_fica_no_card(self):
        word = docx("<w:p/>")
        for name, raw in {"a.pdf": pdf("Texto")[:200], "a.docx": word[:-30], "a.xlsx": word, "a.png": PNG[:20], "a.md": b"\xff\xfe\xe9"}.items():
            with self.subTest(name), self.assertRaises(ValueError):
                doc_transfer.opened(name, raw)
        self.attach("tema.md", "# Tema\n")
        subjects.define(self.store, "Docs", document="@1:tema.md")
        key = self.attach("cortado.png", PNG[:20])
        listed = self.transfer()["lista"]
        self.assertIn("documento do assunto Docs", listed)
        self.assertIn("não abre: a imagem está incompleta", listed)
        self.store.root.joinpath("anexos-tasks", self.card, key).unlink()
        self.assertIn("não está nesta máquina", self.transfer()["lista"])

    @unittest.skipUnless(doc_transfer._pdftotext(), "pdftotext ausente")
    def test_pdf_e_lido(self):
        self.assertEqual(doc_transfer.secrets(doc_transfer.opened("a.pdf", pdf("Texto comum"))[0]), ([], []))
        self.assertTrue(doc_transfer.opened("a.pdf", pdf("Texto comum"))[1])
        self.assertTrue(doc_transfer.secrets(doc_transfer.opened("a.pdf", pdf("Senha: quartzo93"))[0])[1])
        with patch.object(doc_transfer, "_pdftotext", return_value=None):
            self.assertFalse(doc_transfer.opened("a.pdf", pdf("Texto"))[1])  # sem leitor, a pessoa confere

    def test_nomes_iguais_nao_se_sobrescrevem(self):
        other = self.tasks.add("tarefa", "Outro card do assunto", size=1, assunto="docs")["id"]
        third = self.tasks.add("tarefa", "Card com o mesmo arquivo", size=1, assunto="docs")["id"]
        for card, text in ((self.card, "um"), (other, "dois"), (third, "um")):
            self.attach("Dados.json", '{"valor": "%s"}' % text, card=card)
        cards = [self.card, other, third]
        listed = doc_transfer.run(self.tasks, self.docs(), cards)
        doc_transfer.run(self.tasks, self.docs(), cards, apply=True, approval_hash=listed["approval_hash"])
        self.assertEqual([self.data(card=card) for card in cards],
                         [["docs/arquivos/Dados.json"], ["docs/arquivos/Dados-2.json"], ["docs/arquivos/Dados.json"]])
        self.assertEqual(self.read("docs/arquivos/Dados-2.json"), '{"valor": "dois"}')
        self.assertEqual(self.check(), dict(a_corrigir=[], para_ver=[]))


if __name__ == "__main__":
    unittest.main()
