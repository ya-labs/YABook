"""O comando copiado para continuar uma conversa precisa rodar no PowerShell 5.1, o padrão do Windows."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import test_tasks_conversations as base
from tasks_runtime import conversations


@unittest.skipUnless(os.name == "nt", "PowerShell 5.1 só existe no Windows")
class PowerShellTest(unittest.TestCase):
    def test_copied_command_enters_the_folder_and_resumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve() / "minha pasta"
            folder.mkdir()
            (Path(tmp) / "claude.cmd").write_text("@echo %CD% %*\n", encoding="ascii")
            chat = Path(tmp) / "conversa.jsonl"
            rows = (base.person("oi", entrypoint="cli", cwd=str(folder)), base.reply("olá", entrypoint="cli"))
            chat.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
            with patch.object(conversations, "_transcript", return_value=chat):
                command = conversations.open_chat("claude", base.FREE_CHAT)["texto"]
            result = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, errors="replace",
                                    cwd=tmp, env=dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"]))
        self.assertEqual(result.stdout.strip(), "%s --resume %s" % (folder, base.FREE_CHAT), result.stderr)


if __name__ == "__main__":
    unittest.main()
