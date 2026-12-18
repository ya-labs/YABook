"""Documento geral versionado dos anexos confidenciais, com dados fictícios e bases isoladas."""
import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from yabook_tasks import build_parser, run
from tasks_runtime import editing, general_docs, materials, rounds
from tasks_runtime.commands import Tasks, sync
from tasks_runtime.server import Board
from tasks_runtime.store import Conflict, TaskStore, scaffold

ORIGINAL = ("# Margens\n\nA margem do produto ficticio alfa sobe para dezessete por cento quando o pedido passa de mil caixas.\n"
            "Segredo: quartzo-azul-93\n")
SUMMARY = "Define como a margem é calculada. Consulte antes de mexer no pedido."


def document(**changes):
    return dict(dict(classificacao="restrita", resumo=SUMMARY, omitidos=["Regras de negócio internas"]), **changes)


class GeneralDocsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.private = self.temp / "base-local"
        self.private.mkdir()
        root = self.temp / "tasks"
        scaffold(root)
        self.cfg = dict(confidential=str(self.private), machine="trabalho")
        self.store = TaskStore(root, terms=["ambiente-interno"])
        self.tasks = Tasks(self.store, self.cfg)
        self.task = self.tasks.add("tarefa", "Revisar margem", size=1)["id"]

    def attach(self, name="Regras.md", content=ORIGINAL, local=True, **extra):
        upload = dict(nome=name, local=local, base64=base64.b64encode(content.encode()).decode(), **extra)
        return self.tasks.update_materials(self.task, uploads=[upload])["anexos"][-1]["id"]

    def change(self, key, **op):
        return self.tasks.update_materials(self.task, uploads=[dict(acao="editar", id=key, **op)])

    def data(self, field=general_docs.FIELD):
        return self.store.get(self.task)["data"].get(field, [])

    def test_document_follows_the_attachment_and_leaves_with_it(self):
        key = self.attach()
        self.change(key, documento=document())
        first, = self.data()
        self.assertEqual(first["anexo"], key)
        self.change(key, nome="Margens.md")
        self.change(self.data("anexos")[0]["id"], base64=base64.b64encode(b"novo").decode())
        moved, = self.data()
        self.assertEqual(moved, dict(first, anexo=self.data("anexos")[0]["id"]))
        self.assertNotEqual(moved["anexo"], key)
        self.change(moved["anexo"], nome="Final.md", documento=document(resumo="Outro resumo"))
        last, = self.data()
        self.assertEqual((last["id"], last["resumo"], last["anexo"]), (first["id"], "Outro resumo", self.data("anexos")[0]["id"]))
        self.tasks.update_materials(self.task, uploads=[dict(acao="excluir", id=last["anexo"])])
        self.assertEqual(self.data(), [])

    def test_new_attachment_accepts_the_document_and_same_text_keeps_the_date(self):
        key = self.attach(documento=document())
        before = self.store.get(self.task)["data"][general_docs.FIELD]
        self.change(key, documento=document())
        self.assertEqual(self.data(), before)
        self.change(key, documento=None)
        self.assertEqual(self.data(), [])
        self.assertEqual(self.data("anexos")[0]["id"], key)

    def test_text_that_reveals_the_original_is_refused_and_nothing_is_written(self):
        key = self.attach()
        shared = self.attach("publico.md", "texto", local=False)
        current = self.store.get(self.task)
        cases = {
            r"e-mail na linha 2; troque pela tarja \[e-mail\]": document(resumo="Contato:\nfulano@exemplo.com.br"),
            "CPF ou CNPJ": document(resumo="Inscrição 12.345.678/0001-90"),
            "CPF ou CNPJ ": document(omitidos=["123.456.789-01"]),
            "senha ou token": document(resumo="Acesso: **senha:** quartzo93"),
            "caminho local": document(resumo="Está em /home/pessoa/segredos/regras.md"),
            "caminho local;": document(resumo="Está em C:\\base\\regras.md"),
            "caminho local; ": document(omitidos=[str(self.private)]),
            "termo confidencial": document(omitidos=["ambiente-interno"]),
            "Classificação": document(classificacao="secreta"),
            "texto do documento": document(resumo="  "),
            "categoria": document(omitidos=[""]),
        }
        for message, payload in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message.strip()):
                self.change(key, documento=payload)
        with self.assertRaisesRegex(ValueError, "só para anexo confidencial"):
            self.change(shared, documento=document())
        self.assertEqual(self.store.get(self.task), current)
        for text in ("Veja https://exemplo.com/home/guia e o trecho e/ou a opção 1/2.", "Use a/b: c"):
            self.assertIsNone(general_docs.LOCAL_PATH.search(text), text)

    def test_redacted_copy_is_accepted_in_full_and_shortened_in_card_readings(self):
        key = self.attach()
        copy = ORIGINAL.replace("produto ficticio alfa", "[produto]").replace("quartzo-azul-93", "[senha]") + "**Senha:** [senha]\n\n" + "Regra. " * 200
        self.change(key, documento=document(resumo=copy))
        saved, = self.data()
        self.assertEqual(saved["resumo"], copy.strip())
        shown = self.tasks.show(self.task)
        self.assertNotIn(general_docs.FIELD, shown["data"])
        short = shown[general_docs.FIELD][0]["resumo"]
        self.assertTrue(short.startswith("# Margens"))
        self.assertIn("texto completo: task documento-geral %s %s" % (self.task, saved["id"]), short)
        self.assertLess(len(short), 800)
        self.assertIn(short, rounds.resume_text(self.store, self.store.get(self.task)["data"]).replace("\r", "")
                      .replace("@1 ", self.task + " "))
        self.assertIn(copy.strip(), general_docs.run(self.tasks, self.task, saved["id"])["texto"])

    def test_board_draft_saves_the_document_and_marks_the_missing_original(self):
        key = self.attach()
        current = self.store.get(self.task)
        editing.save(self.store, self.cfg, {"tarefas": [dict(id=self.task, revision=current["revision"],
                                                             anexos=[dict(acao="editar", id=key, documento=document())])]})
        here, = Board(self.store, self.cfg).task(self.task)["documentos_gerais"]
        away, = Board(self.store, dict(machine="casa")).task(self.task)["documentos_gerais"]
        self.assertEqual((here["original"], away["original"]), ("disponivel", "indisponivel"))
        self.assertEqual((away["resumo"], away["maquina"]), (SUMMARY, "trabalho"))
        self.assertNotIn(str(self.private), json.dumps([here, away, self.tasks.show(self.task)["documentos_gerais"]]))
        text = rounds.resume_text(self.store, self.store.get(self.task)["data"])
        self.assertIn("### Regras.md", text)
        self.assertIn(SUMMARY, text)

    def test_document_left_behind_by_an_old_plugin_can_be_linked_again(self):
        key = self.attach(documento=document())
        kept, = self.data()
        # O plugin antigo regrava só `anexos`, com a chave nova.
        self.tasks.edit(self.task, dict(anexos=[dict(self.data("anexos")[0], id="a" * 64)]))
        orphan, = self.tasks.show(self.task)["documentos_gerais"]
        self.assertEqual((orphan["original"], orphan["resumo"]), ("sem_vinculo", SUMMARY))
        plan = general_docs.run(self.tasks, self.task, kept["id"], link="a" * 64)
        general_docs.run(self.tasks, self.task, kept["id"], link="a" * 64, apply=True, approval_hash=plan["approval_hash"])
        linked, = self.data()
        self.assertEqual((linked["id"], linked["anexo"]), (kept["id"], "a" * 64))
        self.assertNotEqual(key, linked["anexo"])
        with self.assertRaisesRegex(ValueError, "documento geral inexistente"):
            self.tasks.update_materials(self.task, uploads=[dict(acao="excluir-documento", documento="doc-00000000")])

    def test_cli_requires_the_reviewed_preview_before_writing(self):
        config = self.temp / "cfg.json"
        config.write_text(json.dumps({"tasks": dict(self.cfg, root=str(self.store.root))}), encoding="utf-8")
        cli = lambda *args: run(build_parser().parse_args(["--config", str(config), *args]))
        source = self.temp / "regras.md"
        source.write_text(ORIGINAL, encoding="utf-8")
        result = cli("anexar", self.task, str(source), "--local")
        self.assertIn("documento-geral", result["aviso_documento_geral"])
        key = result["anexos"][0]["id"]
        self.assertIsNone(cli("documento-geral", self.task, key)["documento"])
        command = ["documento-geral", self.task, key, "--classificacao", "interna", "--resumo", SUMMARY, "--omitido", "Percentuais"]
        preview = cli(*command)
        self.assertFalse(preview["gravado"])
        self.assertIn("Informações restritas ao original: Percentuais", preview["texto"])
        self.assertEqual(self.data(), [])
        for approval in ([], ["--approval-hash", "0" * 64]):
            with self.assertRaisesRegex(ValueError, "prévia"):
                cli(*command, "--apply", *approval)
        identifier = cli(*command, "--apply", "--approval-hash", preview["approval_hash"])["documento"]
        with self.assertRaisesRegex(ValueError, "prévia"):  # o card mudou depois da prévia
            cli(*command, "--apply", "--approval-hash", preview["approval_hash"])
        edit = ["documento-geral", self.task, identifier, "--omitido", ""]
        cli(*edit, "--apply", "--approval-hash", cli(*edit)["approval_hash"])
        self.assertEqual((self.data()[0]["id"], self.data()[0]["omitidos"], self.data()[0]["resumo"]), (identifier, [], SUMMARY))
        with self.assertRaises(Conflict):
            cli(*edit, "--revision", "0" * 16)
        remove = ["documento-geral", self.task, identifier, "--excluir"]
        cli(*remove, "--apply", "--approval-hash", cli(*remove)["approval_hash"])
        self.assertEqual(self.data(), [])
        self.assertEqual(len(self.data("anexos")), 1)


class TwoMachinesTest(unittest.TestCase):
    """Duas cópias do repositório, e só uma com o original."""

    def git(self, root, *args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout

    def clone(self, name):
        path = self.temp / name
        subprocess.run(["git", "clone", "-q", str(self.remote), str(path)], check=True, capture_output=True)
        for key, value in (("user.name", "teste"), ("user.email", "teste@example.com"), ("commit.gpgsign", "false")):
            self.git(path, "config", key, value)
        return path

    def test_document_is_shared_edited_elsewhere_and_history_never_has_the_original(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.remote = self.temp / "remoto.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, capture_output=True)
        work = self.clone("trabalho")
        self.git(work, "checkout", "-q", "-B", "main")
        scaffold(work)
        private = self.temp / "base-local"
        private.mkdir()
        cfg = dict(confidential=str(private), machine="trabalho")
        office = Tasks(TaskStore(work), cfg)
        task = office.add("tarefa", "Revisar margem", size=1)["id"]
        encoded = lambda text: base64.b64encode(text.encode()).decode()
        uploads = [dict(nome="Regras.md", local=True, base64=encoded(ORIGINAL)),
                   dict(nome="guia.md", local=False, base64=encoded("# Guia"))]
        local, shared = office.update_materials(task, uploads=uploads)["anexos"]
        self.git(work, "add", "-A")
        self.git(work, "commit", "-q", "-m", "inicio")  # o anexo já existia antes do documento geral
        self.git(work, "push", "-q", "-u", "origin", "main")
        office.update_materials(task, uploads=[dict(acao="editar", id=local["id"], documento=document())])
        self.assertTrue(sync(work)["pushed"])

        home = self.clone("casa")
        elsewhere = Tasks(TaskStore(home), dict(machine="casa"))
        seen, = elsewhere.show(task)["documentos_gerais"]
        self.assertEqual((seen["resumo"], seen["original"], seen["maquina"]), (SUMMARY, "indisponivel", "trabalho"))
        with self.assertRaises(ValueError):
            materials.read_attachment(elsewhere.store, elsewhere.cfg, task, local["id"])
        self.assertEqual(materials.read_attachment(elsewhere.store, elsewhere.cfg, task, shared["id"])[1], b"# Guia")
        elsewhere.update_materials(task, uploads=[dict(acao="editar", id=local["id"], documento=document(resumo="Revisto em casa."))])
        self.assertTrue(sync(home)["pushed"])

        sync(work)
        back, = office.show(task)["documentos_gerais"]
        self.assertEqual((back["id"], back["resumo"], back["original"]), (seen["id"], "Revisto em casa.", "disponivel"))
        self.assertEqual(materials.read_attachment(office.store, cfg, task, back["anexo"])[1], ORIGINAL.encode())
        history = self.git(work, "log", "-p", "--all", "--no-color")
        self.assertIn("Revisto em casa.", history)
        for secret in ("quartzo-azul-93", "dezessete por cento", str(private), str(self.temp)):
            self.assertNotIn(secret, history)


if __name__ == "__main__":
    unittest.main()
