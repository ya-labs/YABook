"""Tasks só neste PC, sem conta do GitHub (#999): pasta, configuração e Git novos, sem `gh` no PATH."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]

from tasks_runtime import init, remote, server  # noqa: E402
from tasks_runtime.store import TaskStore  # noqa: E402


class LocalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config, self.root = self.home / "config.json", self.home / "quadro"
        (self.home / "gitconfig").write_text("", encoding="utf-8")
        folders = [folder for folder in os.environ["PATH"].split(os.pathsep)
                   if folder and not any(Path(folder, name).exists() for name in ("gh", "gh.exe", "gh.cmd"))]
        clean = {key: value for key, value in os.environ.items()
                 if not key.startswith(("GIT_", "GH_", "GITHUB_", "CLAUDE", "CODEX", "YABOOK"))}
        clean.update(PATH=os.pathsep.join(folders), HOME=str(self.home), USERPROFILE=str(self.home), PYTHONUTF8="1",
                     GIT_CONFIG_GLOBAL=str(self.home / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
        env = patch.dict(os.environ, clean, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, code=0):
        found = subprocess.run([sys.executable, str(SCRIPTS / "yabook_tasks.py"), "--config", str(self.config), *args],
                               capture_output=True, text=True, encoding="utf-8", cwd=self.home)
        self.assertEqual(found.returncode, code, found.stdout + found.stderr)
        return json.loads(found.stdout)

    def start(self):
        plan = self.home / "plano.json"
        result = self.cli("init-plan", "--local", "--root", str(self.root), "--machine", "casa", "--output", str(plan))
        return self.cli("init-apply", "--plan", str(plan), "--approval-hash", result["approval_hash"])

    def test_from_zero_without_account_gh_or_git_identity(self):
        self.assertFalse(shutil.which("gh", path=os.environ["PATH"]), "o teste precisa de um PATH sem gh")
        applied = self.start()
        self.assertTrue(applied["commit"])
        saved = json.loads(self.config.read_text(encoding="utf-8"))["tasks"]
        self.assertEqual((saved["local_only"], saved.get("repository")), (True, None))
        text = self.cli("model")["issue"].replace("<", "").replace(">", "")
        added = self.cli("add", "--tipo", "tarefa", "--titulo", "Trocar a lâmpada", "--coluna", "pronto",
                         "--descricao", text, "--size", "1")
        self.cli("start", added["id"])
        self.cli("edit", added["id"], "--coluna", "concluido")
        synced = self.cli("sync")
        self.assertEqual((synced["estado"], synced["pushed"]), ("só neste PC", False))
        board = server.make_server(TaskStore(self.root), saved, 0)
        threading.Thread(target=board.serve_forever, daemon=True).start()
        self.addCleanup(board.server_close)
        self.addCleanup(board.shutdown)
        page = urllib.request.urlopen("http://127.0.0.1:%d/" % board.server_address[1]).read().decode()
        self.assertIn("YABook Tasks", page)

    def test_session_start_asks_github_nothing(self):
        import yabook_hook as hook
        from tasks_runtime import issueflow
        self.start()
        full = json.loads(self.config.read_text(encoding="utf-8"))
        with patch.object(hook, "config", return_value=full), \
                patch.object(issueflow, "reconcile_merges", side_effect=AssertionError("GitHub")), \
                patch.object(hook, "tasks_missing_cards", side_effect=AssertionError("GitHub")):
            hook.tasks_reconcile_merges()
        self.assertTrue((self.root / "local" / "cards-check").exists(), "a conferência rodou")

    def test_without_login_the_message_offers_local(self):
        result = self.cli("init-plan", "--root", str(self.root), "--output", str(self.home / "p.json"), code=1)
        self.assertIn("init-plan --local", result["error"])
        self.assertFalse(self.root.exists())

    def test_existing_default_board_is_announced(self):
        with patch.object(remote, "whoami", return_value="ana"), \
                patch.object(remote, "info", return_value=dict(private=True)):
            plan = init.init_plan(self.config, root=str(self.root), machine="casa")
            self.assertIn("ATENÇÃO", plan["warnings"][0])
            named = init.init_plan(self.config, "ana/quadro", root=str(self.root), machine="casa")
        self.assertFalse(any("ATENÇÃO" in warning for warning in named["warnings"]))


if __name__ == "__main__":
    unittest.main()
