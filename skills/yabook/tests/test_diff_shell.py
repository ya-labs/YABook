import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from diff_runtime import capture, compare, process, store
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
        temporary = Path(self.tmp.name) / "tmp"; temporary.mkdir()
        folder = patch.object(tempfile, "tempdir", str(temporary))
        folder.start(); self.addCleanup(folder.stop)
        self.temporary, self.calls = temporary, 0
        self.prompt("ajuste por script")

    def prompt(self, text):
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=text))

    def tool(self, name, command="python3 gerar.py", tool="Bash", call=None, **values):
        self.calls += name == "PreToolUse"
        event = dict(self.event, hook_event_name=name, tool_name=tool, tool_use_id=call or "t%d" % self.calls,
                     tool_input=values or {"command": command})
        return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def edit(self, name="PreToolUse", path="a.txt", **options):
        return self.tool(name, tool="Edit", file_path=str(self.repo / path), **options)

    def filter(self, script):
        """Git de verdade que demora no `add`, por um filtro do repositório."""
        self.git("config", "filter.lento.clean", script)
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/attributes").write_text("*.txt filter=lento\n", encoding="utf-8")

    def write(self, text, name="a.txt"):
        (self.repo / name).write_text(text, encoding="utf-8")

    def copies(self, view="sessao"):
        """{arquivo: versão anterior} da sessão ou de cada rodada, na ordem."""
        found = self.sessions()
        if not found:
            return {}
        [(folder, data)] = found
        read = lambda items: {i["caminho"]: i["antes"] and (folder / i["antes"]).read_text(encoding="utf-8") for i in items}
        return read(data["arquivos"]) if view == "sessao" else [read(r["arquivos"]) for r in data["rodadas"]]

    def stats(self, result):
        path = hook.config_path().parent / "hook-stats.jsonl"
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return [line for line in lines if line["event"] == "diff" and line["result"] == result]

    def marks(self):
        return list((Path(self.tmp.name) / "sessions/retratos").glob("*"))

    def age(self, seconds):
        [mark] = self.marks()
        os.utime(mark, (time.time() - seconds,) * 2)

    def fail_after(self, call=None):
        """O comando muda a.txt, e o registro depois dele falha por tempo."""
        self.assertEqual(self.tool("PreToolUse", call=call), "")
        self.write("dois\n")
        with patch.object(capture, "git_snapshot", side_effect=capture.SnapshotFailed("lento")):
            self.tool("PostToolUse", call=call)
        self.assertEqual(len(self.marks()), 1)

    def after_pause(self):
        return patch.object(capture, "PAUSE", 0)

    def test_deadlines_end_before_the_app_limit(self):
        root = Path(__file__).resolve().parents[3]
        total = capture.GIT_TIMEOUT + capture.RECORD_TIMEOUT + 8 + 3 + 5
        for name in ("hooks/hooks.json", "hooks/codex.json"):
            events = json.loads((root / name).read_text(encoding="utf-8"))["hooks"]
            for event in ("PreToolUse", "PostToolUse"):
                self.assertGreaterEqual(events[event][0]["hooks"][0]["timeout"], total + 10)  # 10 para o Python abrir
        self.assertGreaterEqual(capture.STALE, capture.GIT_TIMEOUT + 10)

    def test_success_says_nothing_and_leaves_nothing_behind(self):
        self.assertEqual(self.tool("PreToolUse"), "")
        self.write("dois\n")
        self.assertEqual((self.tool("PostToolUse"), self.copies()), ("", {"a.txt": "um\n"}))
        self.assertEqual((self.marks(), list(self.temporary.iterdir())), ([], []))

    def test_slow_git_dies_with_everything_it_opened(self):
        """O filtro escreve enquanto viver; no Windows, o Git do PATH é o lançador `cmd\\git.exe`."""
        launcher = Path(os.environ.get("ProgramFiles", "")) / "Git/cmd"
        if (launcher / "git.exe").is_file():
            path = patch.dict(os.environ, PATH=str(launcher) + os.pathsep + os.environ["PATH"])
            path.start(); self.addCleanup(path.stop)
        alive = Path(self.tmp.name) / "vivo"
        self.write("dois\n"); self.filter("for i in $(seq 100); do echo x >> '%s'; sleep 0.1; done; cat" % alive.as_posix())
        started = time.monotonic()
        with patch.object(capture, "GIT_TIMEOUT", 3):
            self.assertEqual(self.tool("PreToolUse"), capture.SnapshotFailed.notice)
        self.assertLess(time.monotonic() - started, 8)  # o filtro levaria 10 s ou mais
        self.assertTrue(alive.exists(), "o filtro não chegou a rodar")
        size = alive.stat().st_size
        time.sleep(1)
        self.assertEqual(alive.stat().st_size, size)
        self.assertEqual((self.marks(), list(self.temporary.iterdir())), ([], []))
        self.repo.rename(self.repo.with_name("livre"))  # no Windows, um Git vivo seguraria a pasta

    def test_missing_copy_warns_once_in_the_round(self):
        with patch.object(capture, "_git", side_effect=subprocess.TimeoutExpired("git", 1)):
            self.assertEqual([self.tool("PreToolUse"), self.tool("PostToolUse"), self.tool("PreToolUse")],
                             [capture.SnapshotFailed.notice, "", ""])
            self.assertEqual([line["error"] for line in self.stats("erro")], ["SnapshotFailed: Git passou do prazo"] * 2)
            self.prompt("outro pedido")
            self.assertEqual(self.tool("PreToolUse"), capture.SnapshotFailed.notice)
        self.assertEqual(self.marks(), [])

    def test_commands_without_snapshot_stay_silent_with_slow_git(self):
        outside = Path(self.tmp.name) / "fora"; outside.mkdir()
        with patch.object(capture, "_git", side_effect=subprocess.TimeoutExpired("git", 1)):
            for command in ("git switch -c outra", "ls -la", "rtk git status", "grep -rn texto ."):
                self.assertEqual(self.tool("PreToolUse", command), "", command)
            self.event = dict(self.event, cwd=str(outside))
            self.assertEqual((self.tool("PreToolUse"), self.tool("PostToolUse")), ("", ""))
        self.assertFalse(self.stats("erro"))

    def test_only_a_single_reading_command_skips_the_snapshot(self):
        for command in ("ls", "cat a.txt", "git log -3", "rtk ls src"):
            self.assertFalse(capture.shell_command({}, command), command)
        for command in ("ls > a.txt", "cat a.txt | tee b.txt", "ls; rm a.txt", "git diff --output=a.txt", "lsof", "ls\nrm a.txt",
                        "git show --output=a.txt", "cat $(rm a.txt)", "git -C x status && python3 gerar.py"):
            self.assertTrue(capture.shell_command({}, command), command)

    def test_late_record_goes_to_its_own_round_and_keeps_the_next_ones(self):
        self.fail_after()
        self.write("novo\n", "novo.txt")
        self.prompt("segundo pedido")
        with patch.object(capture, "_git", side_effect=AssertionError("abriu o Git")):  # a edição não espera o Git
            self.edit()
            self.write("tres\n")
            self.edit(path="b.txt")
        self.write("editado\n", "b.txt")
        self.prompt("terceiro pedido")
        with patch.object(capture.time, "time", return_value=time.time() + capture.PAUSE + 1):
            self.tool("PreToolUse", "python3 outro.py")
        self.assertEqual(self.copies("rodadas"), [{"a.txt": "um\n", "novo.txt": None}, {"a.txt": "dois\n", "b.txt": "apagar\n"}])
        self.assertEqual(self.copies(), {"a.txt": "um\n", "novo.txt": None, "b.txt": "apagar\n"})
        [(folder, data)] = self.sessions()
        self.assertEqual([c["caminho"] for c in compare.changes(folder, data, "ultima")], ["a.txt", "b.txt"])

    def test_edit_during_the_command_does_not_replace_the_older_version(self):
        """`quando` é a hora do retrato: a cópia da edição, tirada com o comando em curso, já é posterior a ele."""
        self.tool("PreToolUse", call="longo"); self.write("dois\n")
        self.edit(call="outro"); self.write("tres\n")
        self.tool("PostToolUse", call="longo")
        self.assertEqual((self.copies(), self.copies("rodadas")), ({"a.txt": "um\n"}, [{"a.txt": "um\n"}]))

    def test_parallel_actions_keep_one_snapshot_each(self):
        self.write("fora do commit\n", "novo.txt")  # a versão anterior só existe nos objetos do retrato
        self.tool("PreToolUse", call="um"); self.tool("PreToolUse", call="dois")
        self.tool("PostToolUse", tool="Read", call="leitura", file_path=str(self.repo / "a.txt"))
        self.write("mudou\n", "novo.txt")
        self.tool("PostToolUse", call="um")
        self.write("dois\n")
        self.assertEqual((self.tool("PostToolUse", call="dois"), self.marks()), ("", []))
        self.assertEqual(self.copies(), {"novo.txt": "fora do commit\n", "a.txt": "um\n"})

    def test_command_without_id_uses_its_text(self):
        for number in range(2):
            event = dict(self.event, tool_name="Bash", tool_input=dict(command="python3 gerar.py"))
            hook.run(dict(event, hook_event_name="PreToolUse"))
            self.write("versao %d\n" % number, "c%d.txt" % number)
            with patch.object(capture, "git_snapshot", side_effect=capture.SnapshotFailed("lento")):
                hook.run(dict(event, hook_event_name="PostToolUse"))
        self.assertEqual(len(self.marks()), 2)  # a repetição não apaga o que falta registrar

    def test_failed_command_is_recorded_by_the_next_one(self):
        self.tool("PreToolUse"); self.write("dois\n")
        with patch.object(capture, "_git", side_effect=AssertionError("abriu o Git")):
            hook.run(dict(self.event, hook_event_name="PostToolUseFailure", tool_name="Bash", tool_use_id="t1", error="falhou",
                          tool_input=dict(command="python3 gerar.py")))
        self.tool("PreToolUse", "git checkout .")  # antes de o Git trocar o arquivo
        self.assertEqual((self.copies(), self.marks()), ({"a.txt": "um\n"}, []))

    def test_pending_record_waits_and_does_not_delay_who_only_reads(self):
        self.fail_after()
        with patch.object(capture, "git_snapshot", side_effect=capture.SnapshotFailed("lento")) as snapshot:
            for number in range(3):
                for name in ("PreToolUse", "PostToolUse"):
                    self.tool(name, "ls", call="ls%d" % number)
                self.tool("PostToolUse", tool="Read", call="r%d" % number, file_path=str(self.repo / "a.txt"))
                self.tool("PreToolUse", "git checkout .", call="g%d" % number)  # em pausa
            self.assertEqual(snapshot.call_count, 0)
        with patch.object(capture.time, "time", return_value=time.time() + capture.PAUSE + 1):
            self.assertEqual(self.tool("PreToolUse"), "")
        self.assertEqual(self.copies(), {"a.txt": "um\n"})

    def test_record_after_the_command_has_a_short_deadline(self):
        self.tool("PreToolUse"); self.write("dois\n")
        limits, original = [], capture._git

        def spy(*args, until=None, **options):
            limits.append(until - time.monotonic())
            return original(*args, until=until, **options)
        with patch.object(capture, "_git", spy):
            self.tool("PostToolUse")
        self.assertLessEqual(max(limits), capture.RECORD_TIMEOUT)

    def test_lost_objects_are_reported(self):
        self.fail_after()
        for folder in self.temporary.glob(capture.OBJECTS + "*"):
            capture._discard(folder)
        self.assertEqual(self.tool("PreToolUse", "ls"), capture.Lost.notice)
        self.assertEqual((len(self.stats("perdido")), self.marks()), (1, []))

    def test_cleaning_keeps_what_a_mark_still_needs(self):
        self.fail_after()
        for number in range(8):
            (self.temporary / (capture.OBJECTS + "velha%d" % number)).mkdir()
        for folder in self.temporary.glob(capture.OBJECTS + "*"):
            os.utime(folder, (time.time() - 90000,) * 2)
        left = []
        for _ in range(3):
            capture._clean_leftovers({}, self.marks()[0].parent)
            left.append(len(list(self.temporary.glob(capture.OBJECTS + "*"))))
        self.assertEqual(left, [4, 1, 1])  # poucas por vez, e nunca a pendente
        self.age(15 * 86400)
        for _ in range(2):
            capture._clean_leftovers({}, Path(self.tmp.name) / "sessions/retratos")
        self.assertEqual((self.marks(), list(self.temporary.iterdir())), ([], []))

    def test_error_that_repeats_ends_with_a_warning(self):
        self.tool("PreToolUse"); self.write("dois\n")
        with patch.object(capture, "_record_changes", side_effect=OSError("recusado")), self.after_pause():
            answers = [self.tool("PostToolUse")] + [self.tool("PreToolUse", "git stash list") for _ in range(2)]
        self.assertEqual((answers, self.marks()), ([capture.Postponed.notice, "", capture.Lost.notice], []))

    def test_state_that_was_not_saved_does_not_cost_the_copy(self):
        for number, action in enumerate((self.tool, self.edit)):
            with patch.object(hook.SessionState, "save", return_value=False):
                self.assertEqual(action("PreToolUse"), "")
            self.write("versao %d\n" % number)
            self.assertEqual((action("PostToolUse"), self.copies()), ("", {"a.txt": "um\n"}))
        self.assertEqual(self.stats("cancelado"), [])

    def test_edit_that_cannot_copy_warns_and_keeps_the_other_targets(self):
        original = store.Session.record_all

        def refuse(session, pairs, *args, **options):
            if Path(pairs[0][0]).name == "a.txt":
                raise PermissionError("em uso")
            return original(session, pairs, *args, **options)
        targets = "*** Update File: a.txt\n*** Update File: b.txt\n"
        with patch.object(store.Session, "record_all", refuse):
            self.assertEqual(self.tool("PreToolUse", tool="apply_patch", input=targets), capture.SnapshotFailed.notice)
        self.assertEqual((self.copies(), len(self.stats("erro")), self.marks()), ({"b.txt": "apagar\n"}, 1, []))

    def test_copy_comes_before_the_slow_part_of_the_hook(self):
        for part in ("track_tool", "tasks_marks"):
            with patch.object(hook, part, side_effect=SystemExit), self.assertRaises(SystemExit):
                self.tool("PreToolUse")  # cancelado na parte lenta
            self.write(part)
            self.assertEqual((self.tool("PostToolUse"), self.marks()), ("", []))
        self.assertEqual(self.copies(), {"a.txt": "um\n"})

    def test_hook_killed_by_the_app_in_the_middle_is_reported(self):
        """O hook de verdade, em outro processo, com o Git atrasado, encerrado como o aplicativo faz."""
        self.write("dois\n"); self.filter("sleep 2; cat")
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="t0",
                     tool_input=dict(command="python3 gerar.py"))
        script = Path(hook.__file__).with_name("hook_entrada.py")
        with subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as process:
            process.stdin.write(json.dumps(event).encode()); process.stdin.close()
            limit = time.monotonic() + 30
            while not self.marks() and time.monotonic() < limit:
                time.sleep(0.02)
            process.kill()
        self.assertEqual(self.tool("PostToolUse"), capture.Cancelled.notice)
        self.assertEqual((len(self.stats("cancelado")), self.sessions(), self.marks()), (1, [], []))
        if os.name != "nt":  # sem o grupo do Windows, o Git órfão ainda termina o que fazia
            time.sleep(6)

    def test_cancelled_edit_copy_is_noticed(self):
        with patch.object(capture, "before_edit", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.edit()
        self.assertEqual(self.edit("PostToolUse"), capture.Cancelled.notice)

    def test_only_an_old_mark_of_another_action_counts_as_cancelled(self):
        with patch.object(capture, "git_snapshot", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.tool("PreToolUse")
        self.assertEqual((self.tool("PreToolUse", "ls"), len(self.marks())), ("", 1))  # pode estar em andamento
        self.age(capture.STALE + 1)
        self.assertEqual((self.tool("PreToolUse", "ls"), self.marks()), (capture.Cancelled.notice, []))

    def test_record_that_was_cancelled_or_command_interrupted_is_done_later(self):
        for age, text in ((capture.STALE, "dois\n"), (capture.ORPHAN, "tres\n")):
            self.prompt("pedido"); self.tool("PreToolUse")
            before = (self.repo / "a.txt").read_text(encoding="utf-8")
            self.write(text)
            if age == capture.STALE:  # a pessoa interrompe o segundo: ele não tem hook depois
                with patch.object(capture, "_record_changes", side_effect=SystemExit), self.assertRaises(SystemExit):
                    self.tool("PostToolUse")
            self.tool("PreToolUse", "git checkout ."); self.assertEqual(len(self.marks()), 1)
            self.age(age + 1)
            self.tool("PreToolUse", "git checkout .")
            self.assertEqual((self.copies("rodadas")[-1], self.marks()), ({"a.txt": before}, []))

    def test_snapshot_finished_after_the_app_gave_up_is_not_used(self):
        original = capture.git_snapshot

        def late(*args):
            result = original(*args)
            for mark in self.marks():  # o hook seguinte já deu este como cancelado
                mark.unlink()
            return result
        with patch.object(capture, "git_snapshot", late):
            self.assertEqual(self.tool("PreToolUse"), capture.SnapshotFailed.notice)
        self.assertEqual((self.marks(), list(self.temporary.iterdir())), ([], []))

    def opened(self):
        """Processos que a captura abre, na ordem."""
        found, original = [], process.run

        def spy(args, **options):
            found.append(next(item for item in args if item in ("add", "ls-files", "cat-file", "rev-parse")))
            return original(args, **options)
        run = patch.object(process, "run", spy)
        run.start(); self.addCleanup(run.stop)
        return found

    def test_command_that_changes_nothing_costs_one_git_before_and_one_after(self):
        self.write("ja alterado\n"); self.write("fora do commit\n", "novo.txt")
        found = self.opened()
        self.tool("PreToolUse")
        self.assertEqual(found, ["add"])
        self.tool("PostToolUse")
        self.assertEqual((found, self.sessions(), self.marks()), (["add", "add"], [], []))

    def test_command_that_changes_files_reads_each_side_once(self):
        found = self.opened()
        self.tool("PreToolUse"); self.write("dois\n"); self.write("novo\n", "novo.txt")
        self.tool("PostToolUse")
        self.assertEqual(sorted(found), ["add", "add", "cat-file", "ls-files", "ls-files"])
        self.assertEqual(self.copies(), {"a.txt": "um\n", "novo.txt": None})

    def test_failed_command_that_changed_nothing_costs_nothing_to_the_next(self):
        self.write("ja alterado\n"); found = self.opened()
        self.tool("PreToolUse")
        hook.run(dict(self.event, hook_event_name="PostToolUseFailure", tool_name="Bash", tool_use_id="t1", error="falhou",
                      tool_input=dict(command="python3 gerar.py")))
        self.tool("PreToolUse")
        self.assertEqual((found, len(self.marks())), (["add", "add"], 1))

    def test_change_that_keeps_size_and_date_of_a_changed_file_is_seen(self):
        for name in ("a.txt", "novo.txt"):  # um rastreado já alterado e um fora do commit
            self.write("dois\n", name)
            os.utime(self.repo / name, (time.time() - 100,) * 2)
        dates = {name: (self.repo / name).stat().st_mtime_ns for name in ("a.txt", "novo.txt")}
        self.tool("PreToolUse")
        for name, date in dates.items():
            self.write("tres\n", name)
            os.utime(self.repo / name, ns=(date, date))
        self.tool("PostToolUse")
        self.assertEqual(self.copies(), {"a.txt": "dois\n", "novo.txt": "dois\n"})

    def test_every_kind_of_change_is_seen(self):
        inner = self.repo / "sub"; inner.mkdir()
        for args in (("init", "-q"), ("commit", "-q", "--allow-empty", "-m", "um")):
            subprocess.run(["git", "-C", str(inner), *args], check=True, capture_output=True)
        for name in ("renomear.txt", "solto.txt", "tocado.txt", "linhas.txt"):
            (self.repo / name).write_bytes(name.encode() + b"\n")
        self.git("add", "renomear.txt", "linhas.txt"); self.git("commit", "-q", "-m", "mais")
        self.tool("PreToolUse")
        self.write("dois\n")
        (self.repo / "b.txt").unlink()
        (self.repo / "renomear.txt").rename(self.repo / "outro.txt")
        self.write("mudou\n", "solto.txt"); self.write("nasceu\n", "nasceu.txt")
        (self.repo / "tocado.txt").touch()
        (self.repo / "linhas.txt").write_bytes(b"linhas.txt\r\n")
        subprocess.run(["git", "-C", str(inner), "commit", "-q", "--allow-empty", "-m", "dois"], check=True, capture_output=True)
        self.tool("PostToolUse")
        self.assertEqual(self.copies(), {"a.txt": "um\n", "b.txt": "apagar\n", "renomear.txt": "renomear.txt\n", "outro.txt": None,
                                         "solto.txt": "solto.txt\n", "nasceu.txt": None, "linhas.txt": "linhas.txt\n"})

    @unittest.skipIf(os.name == "nt", "o Windows não guarda a permissão de execução")
    def test_change_of_mode_is_seen(self):
        self.tool("PreToolUse"); (self.repo / "a.txt").chmod(0o755); self.tool("PostToolUse")
        self.assertEqual(self.copies(), {"a.txt": "um\n"})

    def test_command_that_updates_the_real_index_is_seen(self):
        (self.repo / "build").mkdir(); self.write("saida\n", "build/x.txt")
        self.tool("PreToolUse")
        self.write("dois\n"); self.git("add", "a.txt"); self.git("add", "-f", "build/x.txt"); self.git("commit", "-q", "-m", "dois")
        self.tool("PostToolUse")
        self.assertEqual(self.copies(), {"a.txt": "um\n", "build/x.txt": None})

    def test_snapshot_of_the_previous_version_is_still_recorded(self):
        self.tool("PreToolUse")
        [mark] = self.marks()
        data = json.loads(mark.read_text(encoding="utf-8")); old = data["retrato"]
        env = dict(capture._objects_env(old["objetos"], old["reais"]), GIT_INDEX_FILE=old.pop("arquivo"))
        old["tree"] = capture._git(self.repo, "write-tree", env=env).stdout.decode().strip()
        mark.write_text(json.dumps(data), encoding="utf-8")
        self.write("dois\n")
        self.assertEqual((self.tool("PostToolUse"), self.copies(), self.marks()), ("", {"a.txt": "um\n"}, []))

    def test_record_stopped_in_the_middle_is_done_by_the_next_command(self):
        """O Git encerrado pelo prazo pode deixar a trava do índice que estava usando."""
        original = process.run
        for step in ("ls-files", "cat-file"):
            self.write("um\n"); self.prompt(step); self.tool("PreToolUse"); self.write("dois\n")

            def stopped(args, **options):
                if step in args:
                    Path(options["env"].get("GIT_INDEX_FILE", str(self.temporary / "x")) + ".lock").touch()
                    raise subprocess.TimeoutExpired("git", 1)
                return original(args, **options)
            with patch.object(process, "run", stopped), self.after_pause():
                self.assertEqual(self.tool("PostToolUse"), capture.Postponed.notice)
            self.tool("PreToolUse", "git checkout .")
            self.assertEqual((self.copies("rodadas")[-1], self.marks()), ({"a.txt": "um\n"}, []))

    def lose(self, *names):
        """Apaga dos objetos do retrato a versão atual destes arquivos."""
        for name in names:
            found = subprocess.run(["git", "-C", str(self.repo), "hash-object", name], check=True, capture_output=True, text=True)
            [path] = self.temporary.glob("%s*/%s/%s" % (capture.OBJECTS, found.stdout[:2], found.stdout.strip()[2:]))
            path.chmod(0o700); path.unlink()

    def test_missing_previous_version_does_not_cost_the_other_files(self):
        for lines in ("\n", "\r\n"):  # com CRLF, o conteúdo sai pelos filtros do Git
            with self.subTest(lines=lines):
                names = ["some%d.txt" % len(lines), "fica%d.txt" % len(lines)]
                for name in names:
                    (self.repo / name).write_bytes(("antes de %s" % name + lines).encode())
                self.prompt(names[0]); self.tool("PreToolUse"); self.lose(names[0])
                for name in names:
                    (self.repo / name).write_bytes(("depois" + lines).encode())
                answer = self.tool("PostToolUse")
                self.assertEqual(answer, capture.Incomplete([names[0]]).notice)
                self.assertIn("`%s`" % names[0], answer)
                self.assertEqual({name: text.strip() for name, text in self.copies("rodadas")[-1].items()},
                                 {names[1]: "antes de " + names[1]})
                self.assertEqual((self.marks(), list(self.temporary.glob(capture.OBJECTS + "*"))), ([], []))

    def test_missing_previous_version_is_said_once_a_round(self):
        answers = []
        for number in range(2):
            self.write("fora do commit %d\n" % number); self.tool("PreToolUse"); self.lose("a.txt")
            self.write("mudou %d\n" % number); answers.append(self.tool("PostToolUse"))
        self.assertEqual((answers, self.marks()), ([capture.Incomplete(["a.txt"]).notice, ""], []))
        self.assertEqual(len(self.stats("perdido")), 2)

    def test_missing_previous_version_of_a_pending_record_does_not_stop_the_next(self):
        names = ("um.txt", "dois.txt")
        for name in names:
            self.write("antes de %s\n" % name, name)
        for name in names:
            self.tool("PreToolUse", call=name)
            if name == "um.txt":
                self.lose(name)
                self.write("depois\n", name)
        self.write("depois\n", "dois.txt")
        with patch.object(capture, "git_snapshot", side_effect=capture.SnapshotFailed("lento")), self.after_pause():
            for name in names:
                self.tool("PostToolUse", call=name)
        self.assertEqual(len(self.marks()), 2)
        with self.after_pause():
            answer = self.tool("PreToolUse", "git stash list")
        self.assertEqual((answer, self.marks()), (capture.Incomplete(["um.txt"]).notice, []))
        self.assertEqual(self.copies(), {"dois.txt": "antes de dois.txt\n"})

    def test_missing_previous_version_waits_while_the_rest_was_not_saved(self):
        for name in ("a.txt", "novo.txt"):
            self.write("antes de %s\n" % name, name)
        self.tool("PreToolUse"); self.lose("a.txt")
        for name in ("a.txt", "novo.txt"):
            self.write("depois\n", name)
        with patch.object(store.Session, "record_all", side_effect=BlockingIOError("em uso")), self.after_pause():
            self.assertEqual(self.tool("PostToolUse"), capture.Postponed.notice)
        self.assertEqual((len(self.marks()), len(list(self.temporary.glob(capture.OBJECTS + "*")))), (1, 1))
        with self.after_pause():
            self.assertEqual(self.tool("PreToolUse", "git stash list"), capture.Incomplete(["a.txt"]).notice)
        self.assertEqual((self.copies(), self.marks()), ({"novo.txt": "antes de novo.txt\n"}, []))

    @unittest.skipUnless(os.name == "nt", "só o Git for Windows tem o atalho")
    def test_git_opens_directly_with_the_environment_of_the_launcher(self):
        launcher = next((folder / "cmd/git.exe" for folder in Path(shutil.which("git")).parents
                         if (folder / "cmd/git.exe").is_file()), None)
        if not launcher:
            self.skipTest("Git sem atalho")
        for system in ("", "MSYS"):  # o atalho troca o valor que já existir
            with self.subTest(MSYSTEM=system), patch.dict(os.environ, PATH=str(launcher.parent) + os.pathsep + os.environ["PATH"]):
                os.environ.pop("MSYSTEM", None)
                if system:
                    os.environ["MSYSTEM"] = system
                program, env = process.git(dict(os.environ))
                self.assertEqual((Path(program).name, Path(program).is_file()), ("git.exe", True))
                self.assertNotEqual(Path(program).parent, launcher.parent)
                seen = [dict(line.split("=", 1) for line in subprocess.run(
                            [str(path), "-C", str(self.repo), "-c", "alias.x=!env", "x"], env=values, capture_output=True,
                            text=True, encoding="utf-8").stdout.splitlines() if "=" in line)
                        for path, values in ((launcher, os.environ), (program, env))]
                for name in ("PATH", "MSYSTEM", "HOME", "GIT_EXEC_PATH", "PLINK_PROTOCOL"):
                    values = [list(dict.fromkeys(item[name].split(":"))) for item in seen]  # repetido não muda quem é achado
                    self.assertEqual(*values, name)

    def test_git_of_the_path_is_used_without_the_known_folders(self):
        with patch.object(process.shutil, "which", return_value=str(Path(self.tmp.name) / "cmd/git.exe")):
            self.assertEqual(process.git(dict(PATH="x")), ("git", dict(PATH="x")))


if __name__ == "__main__":
    unittest.main()
