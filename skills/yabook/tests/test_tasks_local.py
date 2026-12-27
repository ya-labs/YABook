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
        folders = [self.without_gh(number, folder) for number, folder in enumerate(os.environ["PATH"].split(os.pathsep)) if folder]
        clean = {key: value for key, value in os.environ.items()
                 if not key.startswith(("GIT_", "GH_", "GITHUB_", "CLAUDE", "CODEX", "YABOOK"))}
        clean.update(PATH=os.pathsep.join(filter(None, folders)), HOME=str(self.home), USERPROFILE=str(self.home), PYTHONUTF8="1",
                     GIT_CONFIG_GLOBAL=str(self.home / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
        env = patch.dict(os.environ, clean, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def without_gh(self, number, folder):
        """A pasta do PATH sem o `gh`. No Linux ele divide `/usr/bin` com o Git e o `sh`: entra uma cópia de atalhos."""
        if not any(Path(folder, name).exists() for name in ("gh", "gh.exe", "gh.cmd")):
            return folder
        if os.name == "nt":
            return None
        links = self.home / ("path%d" % number)
        links.mkdir()
        for entry in os.scandir(folder):
            if entry.name != "gh":
                os.symlink(entry.path, links / entry.name)
        return str(links)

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

    def test_the_commit_hook_works_when_python3_is_only_the_store_shortcut(self):
        shim = self.home / "atalho"
        shim.mkdir()
        for name, body in (("python3", "exit 9"), ("python", 'exec "%s" "$@"' % Path(sys.executable).as_posix())):
            (shim / name).write_bytes(("#!/bin/sh\n%s\n" % body).encode())
            (shim / name).chmod(0o755)
        os.environ["PATH"] = str(shim) + os.pathsep + os.environ["PATH"]
        (self.home / "termos").write_text("palavraproibida\n", encoding="utf-8")
        self.start()
        (self.root / "nota.md").write_text("palavraproibida\n", encoding="utf-8")
        remote.git(self.root, "config", "yabook.terms", str(self.home / "termos"))
        remote.git(self.root, "add", "nota.md")
        found = remote.git(self.root, "commit", "-m", "x", check=False)
        self.assertIn("commit bloqueado", found.stderr)

    def test_applying_again_after_a_failed_commit_makes_the_first_one(self):
        real = remote.git

        def broken(root, *args, **kwargs):
            if args[0] == "commit":
                raise ValueError("commit recusado")
            return real(root, *args, **kwargs)

        plan = init.init_plan(self.config, root=str(self.root), machine="casa", local_only=True)
        with patch.object(remote, "git", broken), self.assertRaises(ValueError):
            init.init_apply(plan, plan["approval_hash"], self.config)
        again = init.init_plan(self.config, root=str(self.root), machine="casa", local_only=True)
        self.assertTrue(init.init_apply(again, again["approval_hash"], self.config)["commit"])

    def test_repository_in_the_configuration_links_the_board_to_github(self):
        from tasks_runtime import capture
        from tasks_runtime.store import local_only
        self.start()
        full = json.loads(self.config.read_text(encoding="utf-8"))
        full["tasks"]["repository"] = "ana/quadro"
        self.config.write_text(json.dumps(full), encoding="utf-8")
        remote.git(self.root, "remote", "add", "origin", "https://github.com/ana/quadro.git")
        self.assertFalse(local_only(full["tasks"]))
        with patch.object(remote, "whoami", return_value="ana"), patch.object(remote, "info", return_value=dict(private=True)):
            plan = init.init_plan(self.config, machine="casa")
            self.assertIn("reuse-local", plan["operations"])
            init.init_apply(plan, plan["approval_hash"], self.config)
        self.assertNotIn("local_only", json.loads(self.config.read_text(encoding="utf-8"))["tasks"])
        self.assertIn("https://github.com/dono/repo.git", init.CONNECT)

    def test_without_git_the_plan_says_to_install_it(self):
        with patch.object(init.shutil, "which", return_value=None), self.assertRaisesRegex(ValueError, "Instale o Git"):
            init.init_plan(self.config, root=str(self.root), local_only=True)
        self.assertFalse(self.root.exists())

    def test_a_local_board_never_mirrors_to_github(self):
        from tasks_runtime import capture
        with patch.object(capture, "launch") as launched:
            self.assertFalse(capture._mirror(dict(tasks=dict(local_only=True)), None, True))
        launched.assert_not_called()

    def test_a_file_or_an_empty_git_folder_as_root(self):
        taken = self.home / "arquivo"
        taken.write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "não um arquivo"):
            init.init_plan(self.config, root=str(taken), local_only=True)
        self.root.mkdir()
        remote.git(self.root, "init", "-q")
        self.assertTrue(self.start()["commit"])

    def test_a_folder_started_on_master_ends_on_main(self):
        self.root.mkdir()
        remote.git(self.root, "init", "-q", "-b", "master")
        self.start()
        self.assertEqual(remote.git(self.root, "branch", "--show-current").stdout.strip(), "main")

    def test_with_a_repository_the_message_does_not_offer_local(self):
        with patch.object(remote, "whoami", side_effect=FileNotFoundError(2, "gh")), self.assertRaises(ValueError) as raised:
            init.init_plan(self.config, "ana/quadro", root=str(self.root))
        self.assertNotIn("--local", str(raised.exception))
        self.assertNotIn("Errno", str(raised.exception))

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
