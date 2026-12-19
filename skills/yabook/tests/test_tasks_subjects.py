"""Documento principal de cada assunto, achado pelo nome (#897)."""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_tasks as cli
from tasks_runtime import capture, editing, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

PHRASES = ("to anotando erros da memoria", "vou tratar de erros de memoria", "anota esse erro da memória",
           "você esqueceu o que já estava na memória", "a memória errou de novo, trouxe o registro errado",
           "quero melhorar a memória do yabook", "o agente não usou a memória",
           "isso já estava na memória e você não viu", "a memória trouxe coisa errada", "vamos trabalhar na memória",
           "vamos ajustar a memória do yabook")
CONTROLS = ("ajuste o relatório de comissão por vendedor", "o servidor está sem memória ram", "erro 1896 de CRC no batch",
            "corrija o filtro do quadro do tasks", "anota o prazo do chamado")


class SubjectsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start(); self.addCleanup(env.stop)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", "main"], check=True)
        self.store = TaskStore(self.root)
        self.cfg = dict(tasks=dict(root=str(self.root), machine="trabalho"))
        self.tasks = Tasks(self.store, self.cfg["tasks"])
        self.task = self.tasks.add("tarefa", "Corrigir as falhas", coluna="andamento")["id"]
        self.attach("falhas.md", "# Falhas\n")
        subjects.define(self.store, "Memória YABook", ["memória"], ["memória ram"], self.task + ":falhas.md")

    def attach(self, name, text, local=False):
        item = dict(nome=name, local=local, base64=base64.b64encode(text.encode("utf-8")).decode("ascii"))
        return self.tasks.update_materials(self.task, uploads=[item])

    def attachment(self, name="falhas.md"):
        task = self.store.get(self.task)
        return task["revision"], next(item for item in task["data"]["anexos"] if item["nome"] == name)

    def say(self, text, session="s1"):
        return capture.prompt(self.cfg, session, text=text)

    def run_cli(self, *args):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(self.cfg), encoding="utf-8")
        output = io.StringIO()
        with patch("tasks_runtime.sync_worker.schedule") as schedule, redirect_stdout(output):
            code = cli.main(["--config", str(config), "assunto", *args])
        return code, json.loads(output.getvalue()), schedule.called

    def test_real_phrases_reach_the_document_and_controls_do_not(self):
        items = subjects.listing(self.store)
        self.assertEqual([p for p in PHRASES if not subjects.mentioned(items, p)], [])
        self.assertEqual([p for p in CONTROLS if subjects.mentioned(items, p)], [])

    def test_exception_does_not_hide_a_real_mention_in_the_same_message(self):
        items = subjects.listing(self.store)
        self.assertTrue(subjects.mentioned(items, "a memória RAM está ok, mas a memória errou de novo"))
        self.assertFalse(subjects.mentioned(items, "abra memoria-erp/MEMORY.md"))

    def test_notice_comes_once_per_conversation_and_returns_after_compaction(self):
        first = self.say("a memória errou de novo")
        self.assertIn("task assunto ler memoria-yabook", first)
        self.assertNotIn("assunto ler", self.say("a memória trouxe coisa errada"))
        self.assertIn("assunto ler", self.say("a memória errou", session="s2"))
        capture.session_start(self.cfg, "s1", "resume")
        self.assertNotIn("assunto ler", self.say("a memória errou"))
        capture.session_start(self.cfg, "s1", "compact")
        self.assertIn("assunto ler", self.say("a memória errou"))

    def test_pasted_text_notices_and_long_messages_do_not_count(self):
        pasted = '<pasted_content id="ab">a memória errou</pasted_content> veja isso'
        notice = "<task-notification>memória atualizada</task-notification>"
        editor = "<ide_opened_file>memória.md</ide_opened_file> abra o quadro"
        for text in (pasted, notice, editor, "relatório " * 100 + "memória"):
            own = hook.friction.own_text(hook.own_prompt(text))
            self.assertNotIn("assunto", capture.prompt(self.cfg, "s3", text=text, own=own), text[:40])

    def test_failure_in_this_path_keeps_the_rest_of_the_message(self):
        self.tasks.start(self.task, self.root / "local" / "ativa.json")
        (self.root / "assuntos" / "quebrado.json").write_text("{", encoding="utf-8")
        (self.root / "assuntos" / "lista.json").write_text("[]", encoding="utf-8")
        self.assertIn("assunto ler", self.say("a memória errou"))
        with patch.object(subjects, "listing", side_effect=OSError("disco")):
            self.assertEqual(self.say("a memória errou", session="s9"), "")

    def test_read_and_save_by_name_refuse_a_changed_document(self):
        code, first, synced = self.run_cli("ler", "memória")
        self.assertEqual((code, first["texto"], synced), (0, "# Falhas\n", False))
        new = Path(self.tmp.name) / "novo.md"
        new.write_bytes("# Falhas\n\nação\n".encode("utf-8"))  # no Windows, write_text gravaria \r\n
        code, saved, synced = self.run_cli("gravar", "Memória YABook", "--arquivo", str(new), "--versao", first["versao"])
        self.assertEqual((code, synced), (0, True))
        self.assertNotEqual(saved["versao"], first["versao"])
        self.assertEqual(subjects.read(self.store, {}, "memoria-yabook")["texto"], "# Falhas\n\nação\n")
        code, refused, _ = self.run_cli("gravar", "memória", "--arquivo", str(new), "--versao", first["versao"])
        self.assertEqual(code, 1)
        self.assertIn("mudou depois da leitura", refused["error"])
        self.assertEqual(self.run_cli("gravar", "memória", "--arquivo", str(new))[0], 1)

    def test_read_to_file_never_overwrites(self):
        output = Path(self.tmp.name) / "copia.md"
        code, result, _ = self.run_cli("ler", "memória", "--output", str(output))
        self.assertEqual((code, output.read_text(encoding="utf-8")), (0, "# Falhas\n"))
        self.assertNotIn("texto", result)
        self.assertEqual(self.run_cli("ler", "memória", "--output", str(output))[0], 1)

    def test_renaming_the_attachment_keeps_the_link_in_cli_and_board(self):
        revision, item = self.attachment()
        self.tasks.update_materials(self.task, uploads=[dict(acao="editar", id=item["id"], nome="erros.md")],
                                    expected_revision=revision)
        self.assertEqual(subjects.read(self.store, {}, "memória")["documento"], "erros.md")
        revision, item = self.attachment("erros.md")
        editing.save(self.store, self.cfg["tasks"], dict(tarefas=[dict(
            id=self.task, revision=revision, anexos=[dict(acao="editar", id=item["id"], nome="final.md")])]))
        self.assertEqual(subjects.read(self.store, {}, "memória")["documento"], "final.md")

    def test_removed_document_names_the_subject(self):
        revision, item = self.attachment()
        self.tasks.update_materials(self.task, uploads=[dict(acao="excluir", id=item["id"])], expected_revision=revision)
        with self.assertRaisesRegex(KeyError, "Memória YABook está sem documento"):
            subjects.read(self.store, {}, "memória")
        self.assertIn("Memória YABook está sem documento", self.say("a memória errou"))

    def test_define_changes_only_what_was_given(self):
        changed = subjects.define(self.store, "memoria yabook", exceptions=["memória ram", "memória erp"])
        self.assertEqual((changed["criado"], changed["termos"]), (False, ["memória"]))
        self.assertFalse(subjects.mentioned(subjects.listing(self.store), "use a memoria erp"))
        self.assertEqual(len(subjects.listing(self.store)), 1)

    def test_define_refuses_incomplete_local_or_confidential(self):
        with self.assertRaisesRegex(ValueError, "--termo e --documento"):
            subjects.define(self.store, "Outro", ["outro"])
        with self.assertRaisesRegex(ValueError, "anexos de texto do card"):
            subjects.define(self.store, "Outro", ["outro"], document=self.task + ":nada.md")
        confidential = Path(self.tmp.name) / "confidencial"
        confidential.mkdir()
        self.tasks.cfg["confidential"] = str(confidential)
        self.attach("interno.md", "x", local=True)
        with self.assertRaisesRegex(ValueError, "compartilhado"):
            subjects.define(self.store, "Outro", ["outro"], document=self.task + ":interno.md")
        with patch.object(subjects, "find_terms", return_value=["x"]), self.assertRaisesRegex(ValueError, "confidencial"):
            subjects.define(self.store, "Outro", ["outro"], document=self.task + ":falhas.md")

    def test_unknown_name_lists_the_registered_ones_and_delete_keeps_the_document(self):
        with self.assertRaisesRegex(KeyError, "Cadastrados: Memória YABook"):
            subjects.find(self.store, "financeiro")
        self.assertEqual(self.run_cli("excluir", "memória")[0], 0)
        self.assertEqual(subjects.listing(self.store), [])
        self.assertEqual(self.attachment()[1]["nome"], "falhas.md")

    def test_option_of_another_action_is_refused(self):
        self.assertEqual(self.run_cli("ler", "memória", "--termo", "x")[0], 1)
        self.assertEqual(self.run_cli("list")[1]["assuntos"][0]["nome"], "Memória YABook")


if __name__ == "__main__":
    unittest.main()
