"""Registro entregue quando o agente abre o fonte (#905)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import file_clue


class FileClueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "memoria"; (self.root / "records").mkdir(parents=True)
        self.config = Path(self.tmp.name) / "config"; self.config.mkdir()
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.config / "config.json"), YABOOK_STATE=self.tmp.name + "/sessions",
                         YABOOK_QUEUE=self.tmp.name + "/queue")
        env.start(); self.addCleanup(env.stop)
        git = patch.object(hook, "git", return_value=""); git.start(); self.addCleanup(git.stop)
        hook.write_json(hook.config_path(), {"memory_root": str(self.root)})
        self.record("kn-integra", title="Integração do meta_integrado.p com o ERP", content="O fonte meta_integrado.p grava a nota.",
                    triggers=["erro no meta_integrado.p"])
        self.record("kn-comum", title="Sobre o index.js e o app.js do projeto", content="Fala do index.js.")
        self.record("kn-velho", title="Antigo wparams.i", content="Superado.", state="superseded")

    def record(self, identifier, **fields):
        value = {**dict(kind="knowledge", scope=["Demo"], state="confirmed", revision=1), **fields}
        (self.root / "records" / (identifier + ".json")).write_text(json.dumps(value), encoding="utf-8")

    def open_file(self, path, session="s1", tool="Read"):
        event = dict(hook_event_name="PostToolUse", session_id=session, cwd=self.tmp.name, tool_name=tool,
                     tool_input=dict(file_path=path), tool_response={})
        return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_exact_name_in_title_or_trigger_delivers_the_record_once(self):
        first = self.open_file("C:\\fontes\\meta_integrado.p")
        self.assertIn("kn-integra", first)
        self.assertIn("meta_integrado.p", first)
        self.assertEqual(self.open_file("C:\\fontes\\meta_integrado.p"), "")  # a mesma conversa não repete
        self.assertIn("kn-integra", self.open_file("/x/META_INTEGRADO.P", session="s2", tool="Edit"))  # outra conversa, caixa diferente

    def test_unrelated_common_and_superseded_files_add_nothing(self):
        for path in ("/x/outro_fonte.p", "/x/index.js", "/x/app.js", "/x/wparams.i", "/x/meta_integrado.pp", "/x/sem_extensao"):
            self.assertEqual(self.open_file(path), "", path)

    def test_only_file_tools_are_read(self):
        event = dict(hook_event_name="PostToolUse", session_id="s1", cwd=self.tmp.name, tool_name="Bash",
                     tool_input=dict(command="cat meta_integrado.p"), tool_response={})
        self.assertEqual(hook.run(event), {})

    def test_record_already_delivered_by_the_search_is_not_repeated(self):
        state_path = hook.state_path(dict(session_id="s3"))
        hook.write_json(state_path, {"project": hook.project(self.tmp.name), "delivered": {"own:kn-integra@1": ["knowledge"]}})
        self.assertEqual(self.open_file("/x/meta_integrado.p", session="s3"), "")

    def test_index_follows_changes_in_the_records(self):
        self.assertEqual(self.open_file("/x/novo_fonte.p"), "")
        self.record("kn-novo", title="Regra do novo_fonte.p", content="Vale no novo_fonte.p.")
        self.assertIn("kn-novo", self.open_file("/x/novo_fonte.p", session="s4"))
        (self.root / "records" / "kn-novo.json").unlink()
        self.assertEqual(self.open_file("/x/novo_fonte.p", session="s5"), "")

    def test_failures_and_missing_memory_never_block(self):
        with patch.object(file_clue, "find", side_effect=OSError("disco")):
            self.assertEqual(self.open_file("/x/meta_integrado.p", session="s6"), "")
        hook.write_json(hook.config_path(), {})
        self.assertEqual(self.open_file("/x/meta_integrado.p", session="s7"), "")

    def test_names(self):
        self.assertEqual(file_clue.names_in(dict(title="Veja o Meta_Integrado.p e o index.js", keywords=["wparams.i", "ab.p"])),
                         {"meta_integrado.p", "wparams.i"})


if __name__ == "__main__":
    unittest.main()
