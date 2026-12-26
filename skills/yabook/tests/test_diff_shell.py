import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from diff_runtime import capture, compare, store
from test_tasks_store import GIT_ENV


class DiffShellTest(unittest.TestCase):
    """#335: edições feitas por comandos de shell em repositório Git entram no diff da sessão e da rodada."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        self.env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(home / "config.json"),
                                               YABOOK_STATE=str(home / "sessions"), YABOOK_QUEUE=str(home / "queue")))
        self.env.start(); self.addCleanup(self.env.stop)
        self.repo = home / "repo"; self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("um\n", encoding="utf-8"); (self.repo / "b.txt").write_text("apagar\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("build/\n", encoding="utf-8")
        self.git("add", "-A"); self.git("commit", "-q", "-m", "inicio"); self.git("switch", "-q", "-c", "trabalho")
        self.event = dict(session_id="s1", cwd=str(self.repo))

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def run_shell(self, command, change):
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="ajuste por script"))
        hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command}))
        change()
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": command}))

    def sessions(self):
        return store.sessions(store.settings(hook.config())["base"], str(self.repo))

    def test_script_changes_are_recorded_with_state_before_the_command(self):
        (self.repo / "a.txt").write_text("dois\n", encoding="utf-8")  # já alterado antes do comando

        def change():
            (self.repo / "a.txt").write_text("tres\n", encoding="utf-8")
            (self.repo / "novo.txt").write_text("novo\n", encoding="utf-8")
            (self.repo / "b.txt").unlink()
            (self.repo / "build").mkdir(); (self.repo / "build" / "saida.js").write_text("ignorado\n", encoding="utf-8")

        self.run_shell("python3 gerar.py", change)
        [(folder, data)] = self.sessions()
        states = {c["caminho"]: c["estado"] for c in compare.changes(folder, data, "ultima")}
        self.assertEqual(states, {"a.txt": "alterado", "novo.txt": "novo", "b.txt": "removido"})
        item = next(i for i in data["rodadas"][0]["arquivos"] if i["caminho"] == "a.txt")
        self.assertEqual(((folder / item["antes"]).read_text(encoding="utf-8"), item["origem"]), ("dois\n", "shell"))
        self.assertEqual((folder / next(i for i in data["arquivos"] if i["caminho"] == "b.txt")["antes"]).read_text(encoding="utf-8"),
                         "apagar\n")
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "stash", "list"], capture_output=True,
                                        text=True, encoding="utf-8").stdout, "")  # retrato não usa o stash
        status = subprocess.run(["git", "-C", str(self.repo), "diff", "--cached", "--name-only"],
                                capture_output=True, text=True, encoding="utf-8").stdout
        self.assertEqual(status, "")  # nem o índice real

    def test_git_worktree_commands_and_no_change_are_ignored(self):
        self.run_shell("git switch -c outra", lambda: (self.repo / "a.txt").write_text("troca de branch\n", encoding="utf-8"))
        self.run_shell("ls -la", lambda: None)
        self.assertEqual(self.sessions(), [])

    def test_shell_capture_can_be_disabled_and_is_noop_outside_git(self):
        hook.write_json(hook.config_path(), {"diff": {"shell": False}})
        self.run_shell("python3 gerar.py", lambda: (self.repo / "a.txt").write_text("x\n", encoding="utf-8"))
        self.assertEqual(self.sessions(), [])
        self.assertIsNone(capture.git_snapshot(Path(self.tmp.name)))

    def test_snapshot_leaves_no_objects_in_the_repository(self):
        def objects():
            return sorted(p.name for p in (self.repo / ".git/objects").rglob("*") if p.is_file())

        before = objects()
        (self.repo / "grande.bin").write_bytes(b"dados")
        self.run_shell("python3 gerar.py", lambda: (self.repo / "grande.bin").write_bytes(b"outros"))
        [(folder, data)] = self.sessions()  # a captura continua valendo
        self.assertEqual((folder / data["arquivos"][0]["antes"]).read_bytes(), b"dados")
        self.assertEqual(objects(), before)

    def test_many_files_do_not_cost_one_process_and_one_manifest_each(self):
        files = [self.repo / ("f%d.txt" % index) for index in range(12)]
        for path in files:
            path.write_text("antes\n", encoding="utf-8")

        def change():
            for path in files:
                path.write_text("depois\n", encoding="utf-8")

        with patch.object(capture, "_git", wraps=capture._git) as git, \
                patch.object(store, "write_manifest", wraps=store.write_manifest) as manifest:
            self.run_shell("python3 gerar.py", change)
        [(_, data)] = self.sessions()
        self.assertEqual((len(data["arquivos"]), len(data["rodadas"][0]["arquivos"])), (12, 12))
        self.assertLess(git.call_count, 12)
        self.assertLess(manifest.call_count, 12)

    def test_worktree_inside_the_project_is_not_recorded_as_file(self):
        def change():
            self.git("worktree", "add", "-q", "arvore", "-b", "outra")
            (self.repo / "a.txt").write_text("dois\n", encoding="utf-8")

        self.run_shell("git worktree add arvore -b outra && python3 gerar.py", change)
        [(folder, data)] = self.sessions()
        self.assertEqual([c["caminho"] for c in compare.changes(folder, data)], ["a.txt"])

    def test_previous_version_keeps_line_endings_with_autocrlf(self):
        self.git("config", "core.autocrlf", "true")
        source = self.repo / "c.txt"
        source.write_bytes(b"um\r\ndois\r\n")
        self.run_shell("python3 gerar.py", lambda: source.write_bytes(b"um\r\ntres\r\n"))
        [(folder, data)] = self.sessions()
        [change] = compare.changes(folder, data)
        self.assertNotIn("-um", compare.unified(change))  # só a linha alterada entra no .patch
        self.assertIn("-dois", compare.unified(change))  # e a versão anterior não fica vazia

    def test_parallel_command_does_not_discard_the_snapshot_in_use(self):
        """Dois agentes da mesma sessão: o segundo comando começa enquanto o hook do primeiro registra."""
        source = self.repo / "novo.txt"  # fora do commit: a versão anterior só existe nos objetos do retrato
        source.write_text("um\n", encoding="utf-8")
        cfg, state, snapshot = hook.config(), {}, capture.git_snapshot
        capture.before_shell(cfg, self.repo, "python3 a.py", state)
        other = copy.deepcopy(state)  # cada hook lê o próprio estado do disco
        source.write_text("dois\n", encoding="utf-8")

        def during(*args):
            result = snapshot(*args)
            if len(args) == 2:
                capture.before_shell(cfg, self.repo, "python3 b.py", other)
            return result

        with patch.object(capture, "git_snapshot", during):
            self.assertEqual(capture.after_shell(cfg, self.repo, dict(session_id="s", agent="claude"), state), 1)
        capture.after_shell(cfg, self.repo, dict(session_id="s", agent="claude"), other)

    def test_autocrlf_keeps_previous_version_of_every_file(self):
        self.git("config", "core.autocrlf", "true")
        paths = [self.repo / name for name in ("com espaço.txt", "d.txt", "é.txt")]
        for path in paths:
            path.write_bytes((path.stem + "\r\nfim\r\n").encode("utf-8"))
        self.run_shell("python3 gerar.py", lambda: [path.write_bytes(b"novo\r\nfim\r\n") for path in paths])
        [(folder, data)] = self.sessions()
        before = {change["caminho"]: Path(change["antes"]).read_bytes() for change in compare.changes(folder, data)}
        self.assertEqual(before, {path.name: (path.stem + "\r\nfim\r\n").encode("utf-8") for path in paths})


if __name__ == "__main__":
    unittest.main()
