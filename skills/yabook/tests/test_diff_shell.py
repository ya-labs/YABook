import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from diff_runtime import capture, compare, store
from test_tasks_store import GIT_ENV


class ProjetoTest(unittest.TestCase):
    """Projeto Git temporário, com o estado do hook isolado."""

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

    def sessions(self):
        return store.sessions(store.settings(hook.config())["base"], str(self.repo))


class DiffShellTest(ProjetoTest):
    """#335: edições feitas por comandos de shell em repositório Git entram no diff da sessão e da rodada."""

    def run_shell(self, command, change):
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="ajuste por script"))
        hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command}))
        change()
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": command}))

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
            if args[1]:  # o retrato de depois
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


class RetratoLentoTest(ProjetoTest):
    """#998: com o PC cheio, a cópia não some em silêncio."""

    def setUp(self):
        super().setUp()
        self.calls = 0
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="ajuste por script"))

    def tool(self, name, command="python3 gerar.py", tool="Bash", **values):
        self.calls += name == "PreToolUse"
        event = dict(self.event, hook_event_name=name, tool_name=tool, tool_use_id="t%d" % self.calls,
                     tool_input=values or {"command": command})
        return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def slow(self, limit=0.3):
        """Git de verdade que demora no `add`, por um filtro do repositório, com prazo curto."""
        self.git("config", "filter.lento.clean", "sleep 3; cat")
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/attributes").write_text("*.txt filter=lento\n", encoding="utf-8")
        timeout = patch.object(capture, "GIT_TIMEOUT", limit)
        timeout.start(); self.addCleanup(timeout.stop)
        self.addCleanup(self.wait_free)

    def wait_free(self):
        """O filtro interrompido ainda segura a pasta no Windows por alguns segundos."""
        for _ in range(100):
            try:
                self.repo.rename(self.repo.with_name("livre"))
                return
            except OSError:
                time.sleep(0.1)

    def fast(self):
        (self.repo / ".git/info/attributes").unlink()
        limit = patch.object(capture, "GIT_TIMEOUT", 30)
        limit.start(); self.addCleanup(limit.stop)

    def write(self, text, name="a.txt"):
        (self.repo / name).write_text(text, encoding="utf-8")

    def previous(self, name="a.txt"):
        [(folder, data)] = self.sessions()
        return (folder / next(i for i in data["arquivos"] if i["caminho"] == name)["antes"]).read_text(encoding="utf-8")

    def stats(self, result):
        path = hook.config_path().parent / "hook-stats.jsonl"
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return [line for line in lines if line["event"] == "diff" and line["result"] == result]

    def marks(self):
        return list((Path(self.tmp.name) / "sessions/retratos").glob("*"))

    def test_deadlines_end_before_the_app_limit(self):
        root = Path(__file__).resolve().parents[3]
        for name in ("hooks/hooks.json", "hooks/codex.json", "plugins/separados/base/hooks/hooks.json"):
            events = json.loads((root / name).read_text(encoding="utf-8"))["hooks"]
            for event in ("PreToolUse", "PostToolUse"):
                limit = events[event][0]["hooks"][0]["timeout"]
                self.assertGreaterEqual(limit, capture.GIT_TIMEOUT + 8 + 3 + 5 + 10, name)  # e 10 para o Python abrir
                self.assertLess(capture.STALE, limit)
        self.assertGreaterEqual(capture.STALE, capture.GIT_TIMEOUT + 5 + 5)

    def test_old_leftovers_are_removed_a_few_at_a_time(self):
        with patch.object(tempfile, "tempdir", self.tmp.name):
            for number in range(8):
                folder = Path(self.tmp.name) / (capture.OBJECTS + "velha%d" % number); folder.mkdir()
                os.utime(folder, (time.time() - 90000,) * 2)
            left = []
            for _ in range(2):
                capture._clean_leftovers()
                left.append(len(list(Path(self.tmp.name).glob(capture.OBJECTS + "*"))))
        self.assertEqual(left, [3, 0])

    def test_success_says_nothing_and_leaves_no_mark(self):
        self.assertEqual(self.tool("PreToolUse"), "")
        self.write("dois\n")
        self.assertEqual((self.tool("PostToolUse"), self.previous(), self.marks()), ("", "um\n", []))

    def test_slow_snapshot_warns_once_in_the_round_and_respects_the_deadline(self):
        self.write("dois\n"); self.slow()
        started = time.monotonic()
        self.assertEqual(self.tool("PreToolUse"), hook.NO_COPY)
        self.assertLess(time.monotonic() - started, 2.5)  # não espera o filtro, que leva 3 s
        self.assertEqual((self.tool("PostToolUse"), self.tool("PreToolUse")), ("", ""))
        self.assertEqual([line["error"] for line in self.stats("erro")], ["SnapshotFailed: Git passou do prazo"] * 2)
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="outro pedido"))
        self.assertEqual(self.tool("PreToolUse"), hook.NO_COPY)
        self.assertEqual(self.marks(), [])

    def test_commands_without_snapshot_stay_silent_with_slow_git(self):
        self.write("dois\n"); self.slow()
        self.assertEqual(self.tool("PreToolUse", "git switch -c outra"), "")
        outside = Path(self.tmp.name) / "fora"; outside.mkdir()
        self.event = dict(self.event, cwd=str(outside))
        with patch.object(capture, "_git", side_effect=subprocess.TimeoutExpired("git", 1)):
            self.assertEqual((self.tool("PreToolUse"), self.tool("PostToolUse")), ("", ""))
        self.assertFalse(self.stats("erro"))

    def fail_after(self):
        """Comando 1 muda a.txt, e o registro depois dele falha por tempo."""
        self.assertEqual(self.tool("PreToolUse"), "")
        self.write("dois\n")
        self.slow()
        self.assertEqual(self.tool("PostToolUse"), hook.COPY_WAITS)
        self.assertEqual((self.sessions(), len(self.marks())), ([], 1))
        self.fast()

    def test_failed_record_is_done_by_the_next_command(self):
        self.fail_after()
        self.assertEqual(self.tool("PreToolUse", "ls"), "")
        self.assertEqual(self.previous(), "um\n")
        self.write("tres\n")
        self.assertEqual((self.tool("PostToolUse", "ls"), self.previous(), self.marks()), ("", "um\n", []))

    def test_edit_copies_without_git_and_the_late_record_brings_the_older_version(self):
        self.fail_after()
        with patch.object(capture, "_git", side_effect=AssertionError("abriu o Git")):
            self.assertEqual(self.tool("PreToolUse", tool="Edit", file_path=str(self.repo / "a.txt")), "")
        self.assertEqual((self.previous(), len(self.marks())), ("dois\n", 1))
        self.write("tres\n")
        self.tool("PreToolUse", "ls")
        self.assertEqual((self.previous(), len(self.sessions()[0][1]["arquivos"])), ("um\n", 1))

    def test_edit_that_cannot_copy_warns_and_keeps_the_other_targets(self):
        original = store.Session.record_all

        def refuse(session, pairs, *args, **options):
            if Path(pairs[0][0]).name == "a.txt":
                raise PermissionError("em uso")
            return original(session, pairs, *args, **options)
        targets = "*** Update File: a.txt\n*** Update File: b.txt\n"
        with patch.object(store.Session, "record_all", refuse):
            self.assertEqual(self.tool("PreToolUse", tool="apply_patch", input=targets), hook.NO_COPY)
        self.assertEqual((self.previous("b.txt"), len(self.stats("erro")), self.marks()), ("apagar\n", 1, []))

    def test_cancelled_edit_copy_is_noticed(self):
        with patch.object(capture, "before_edit", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.tool("PreToolUse", tool="Edit", file_path=str(self.repo / "a.txt"))
        self.assertEqual(self.tool("PostToolUse", tool="Edit", file_path=str(self.repo / "a.txt")), hook.CANCELLED)

    def test_copy_comes_before_the_slow_part_of_the_hook(self):
        for part in ("track_tool", "tasks_marks"):
            with patch.object(hook, part, side_effect=SystemExit), self.assertRaises(SystemExit):
                self.tool("PreToolUse")  # cancelado na parte lenta
            self.write(part)
            self.assertEqual((self.tool("PostToolUse"), self.marks()), ("", []))
        self.assertEqual(self.previous(), "um\n")

    def test_hook_killed_by_the_app_in_the_middle_is_reported(self):
        """O hook de verdade, em outro processo, com o Git atrasado, encerrado como o aplicativo faz."""
        self.write("dois\n"); self.slow(30)
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="t0",
                     tool_input=dict(command="python3 gerar.py"))
        script = Path(hook.__file__).with_name("hook_entrada.py")
        with subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as process:
            process.stdin.write(json.dumps(event).encode()); process.stdin.close()
            limit = time.monotonic() + 30
            while not self.marks() and time.monotonic() < limit:
                time.sleep(0.02)
            process.kill()
        self.assertEqual(self.tool("PostToolUse"), hook.CANCELLED)
        self.assertEqual((len(self.stats("cancelado")), self.sessions()), (1, []))

    def test_failed_record_is_done_before_a_branch_change(self):
        self.assertEqual(self.tool("PreToolUse", "python3 outro.py"), "")
        self.write("mudou\n", "b.txt")
        with patch.object(capture, "_record_changes", side_effect=subprocess.TimeoutExpired("git", 1)):
            self.tool("PostToolUse", "python3 outro.py")
        self.tool("PreToolUse", "git checkout .")
        self.assertEqual((self.previous("b.txt"), self.marks()), ("apagar\n", []))

    def test_error_that_repeats_does_not_hold_the_next_commands(self):
        self.tool("PreToolUse"); self.write("dois\n")
        with patch.object(capture, "_record_changes", side_effect=OSError("recusado")):
            answers = [self.tool("PostToolUse")] + [self.tool("PreToolUse", "git status; git stash list") for _ in range(2)]
        self.assertEqual((answers, self.marks()), ([hook.COPY_WAITS, "", hook.NO_COPY], []))

    def test_cancelled_snapshot_is_noticed_by_the_next_hook(self):
        with patch.object(capture, "git_snapshot", side_effect=SystemExit):  # o aplicativo encerra o processo
            with self.assertRaises(SystemExit):
                self.tool("PreToolUse")
        self.assertEqual(len(self.marks()), 1)
        self.assertEqual(self.tool("PostToolUse"), hook.CANCELLED)
        self.assertEqual((len(self.stats("cancelado")), self.marks()), (1, []))

    def test_only_an_old_mark_of_another_command_counts_as_cancelled(self):
        with patch.object(capture, "git_snapshot", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.tool("PreToolUse")
        self.assertEqual((self.tool("PreToolUse", "ls"), len(self.marks())), ("", 1))  # pode estar em andamento
        [mark] = self.marks()
        os.utime(mark, (time.time() - capture.STALE - 1,) * 2)
        self.assertEqual((self.tool("PreToolUse", "ls"), self.marks()), (hook.CANCELLED, []))

    def test_cancelled_record_is_done_by_the_next_command(self):
        self.tool("PreToolUse"); self.write("dois\n")
        with patch.object(capture, "_record_changes", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.tool("PostToolUse")
        [mark] = self.marks()
        os.utime(mark, (time.time() - capture.STALE - 1,) * 2)
        self.assertEqual((self.tool("PreToolUse", "ls"), self.previous(), self.marks()[1:]), ("", "um\n", []))

    def test_snapshot_finished_after_the_app_gave_up_is_not_used(self):
        original = capture.git_snapshot

        def late(*args):
            result = original(*args)
            for mark in self.marks():  # o hook seguinte já deu este como cancelado
                mark.unlink()
            return result
        with patch.object(capture, "git_snapshot", late):
            self.assertEqual(self.tool("PreToolUse"), hook.NO_COPY)

    def test_state_that_was_not_saved_counts_as_missing_copy(self):
        with patch.object(hook.SessionState, "save", return_value=False):
            self.tool("PreToolUse")
        self.assertEqual(self.tool("PostToolUse"), hook.CANCELLED)


if __name__ == "__main__":
    unittest.main()
