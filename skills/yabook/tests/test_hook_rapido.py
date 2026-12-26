"""O hook abre a cada ferramenta: o que o deixa leve não pode tirar nada do que ele faz."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills/yabook/scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook as hook
from diff_runtime import capture as diff
from tasks_runtime import capture
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


def registered(name):
    return json.loads((ROOT / "hooks" / name).read_text(encoding="utf-8"))["hooks"]


class RegistroTest(unittest.TestCase):
    def test_claude_and_codex_register_the_same_events_and_tools(self):
        claude, codex = registered("hooks.json"), registered("codex.json")
        self.assertEqual({event: [group.get("matcher") for group in groups] for event, groups in claude.items()},
                         {event: [group.get("matcher") for group in groups] for event, groups in codex.items()})
        self.assertEqual(json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["hooks"],
                         "./hooks/codex.json")
        for groups in codex.values():  # o Codex não documenta `args`: sem ele, `python3` abriria sozinho
            self.assertNotIn("args", groups[0]["hooks"][0])

    def test_every_registered_script_exists(self):
        for name in ("hooks.json", "codex.json", "claude.json"):
            for groups in registered(name).values():
                for command in (group["hooks"][0] for group in groups):
                    text = " ".join([command["command"], *command.get("args", [])])
                    path = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w/.]+)", text)[1]
                    self.assertTrue((ROOT / path).is_file(), path)

    def test_opening_has_time_to_deliver_the_rules_on_a_busy_machine(self):
        # O host cancela o hook que passa do limite e descarta o texto: a conversa inteira ficaria sem as regras.
        for name in ("hooks.json", "claude.json", "codex.json"):
            for group in registered(name).get("SessionStart", []):
                self.assertGreaterEqual(group["hooks"][0]["timeout"], 60, name)

    def test_filter_keeps_every_tool_the_hook_acts_on(self):
        shell, edits = {"Bash", "PowerShell", "Monitor"}, {"Edit", "Write", "MultiEdit", "apply_patch"}
        events = registered("hooks.json")
        self.assertLessEqual(shell | edits, set(events["PreToolUse"][0]["matcher"].split("|")))
        self.assertLessEqual(shell | edits | {"Read", "NotebookEdit"}, set(events["PostToolUse"][0]["matcher"].split("|")))
        for event in ("SessionStart", "UserPromptSubmit", "Stop"):
            self.assertNotIn("matcher", events[event][0])


class HookRapidoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.repo = self.home / "repo"; self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("um\n", encoding="utf-8")
        self.git("add", "-A"); self.git("commit", "-q", "-m", "inicio")
        self.event = dict(session_id="s1", cwd=str(self.repo))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.repo), *args], check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout.strip()

    def tasks(self):
        root = self.home / "dados"
        scaffold(root)
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(root), machine="casa")))
        store = TaskStore(root)
        return store, Tasks(store, dict(machine="casa"))

    def test_simple_command_does_not_load_what_it_does_not_use(self):
        self.tasks()
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        code = ("import sys; from yabook_hook import start; start(); "
                "print(sorted({'argparse','difflib','sqlite3','urllib.request','tasks_runtime','memory_runtime.search'}"
                " & set(sys.modules)), file=sys.stderr)")
        for name in ("PreToolUse", "PostToolUse"):
            result = subprocess.run([sys.executable, "-c", code], input=json.dumps(dict(event, hook_event_name=name)),
                                    cwd=str(SCRIPTS), capture_output=True, text=True, encoding="utf-8")
            self.assertEqual((json.loads(result.stdout), result.stderr.strip()), ({}, "[]"))

    def test_project_root_is_the_one_git_gives(self):
        inside = self.repo / "pasta/funda"; inside.mkdir(parents=True)
        linked = self.home / "ligada"; self.git("worktree", "add", "-q", str(linked), "-b", "outra")
        moved = self.home / "movida"; moved.mkdir()
        self.git("init", "-q", cwd=moved); self.git("config", "core.worktree", str(self.repo), cwd=moved)
        broken = self.repo / "quebrada"; broken.mkdir(); (broken / ".git").mkdir()
        for folder in (self.repo, inside, linked, moved, broken):
            self.assertEqual(hook.project(str(folder)), self.git("rev-parse", "--show-toplevel", cwd=folder), folder)
        with patch.object(hook, "git", side_effect=AssertionError("abriu o Git")):
            for folder in (inside, linked):
                hook.project(str(folder))

    def test_snapshot_asks_git_for_the_paths_only_once(self):
        state, calls, original = {}, [], diff._git
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="gera"))

        def spy(cwd, *args, **options):
            calls.append(args)
            return original(cwd, *args, **options)
        with patch.object(diff, "_git", spy):
            diff.before_shell({}, self.repo / "", "gera", state)
            (self.repo / "a.txt").write_text("dois\n", encoding="utf-8")
            self.assertEqual(diff.after_shell({}, str(self.repo), event, state), 1)
        self.assertEqual(sum("rev-parse" in args for args in calls), 1)

    def test_read_is_measured_once_after_the_tool(self):
        read = dict(self.event, tool_name="Read", tool_input=dict(file_path=str(self.repo / "a.txt")))
        with patch.object(hook, "track_call") as track:
            hook.run(dict(read, hook_event_name="PreToolUse"))
            track.assert_not_called()
            hook.run(dict(read, hook_event_name="PostToolUse"))
            track.assert_called_once()

    def test_open_task_does_not_wait_for_the_data_lock_and_the_return_to_the_epic_stays(self):
        store, tasks = self.tasks()
        epic = tasks.add("tarefa", "Épico", nivel="epico", coluna="andamento")["id"]
        task = tasks.add("tarefa", "Tarefa", pai=epic, coluna="andamento")["id"]
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        session = hook.state_path(event).stem
        capture.set_active(store, session, task)
        for _ in range(2):  # a primeira confere o card; a segunda nem o relê
            worker = threading.Thread(target=hook.run, args=(event,), daemon=True)
            with store.lock():
                worker.start()
                worker.join(15)
                waiting = worker.is_alive()
            worker.join(15)
            self.assertFalse(waiting, "o hook esperou a trava sem ter o que mudar")
        with patch.object(capture, "pending_return", side_effect=AssertionError("releu o card")), \
                patch.object(hook, "tasks_capture", side_effect=AssertionError("pediu a trava")):
            hook.run(event)
        tasks.edit(task, dict(coluna=tasks.first_column("concluido")))
        hook.run(event)
        state = capture._read(capture._session_file(store, session), {})
        self.assertEqual((state.get("ativa"), state.get("epico")), (None, epic))

    def test_finished_task_without_epic_does_not_wait_for_the_lock_and_returns_when_the_epic_appears(self):
        store, tasks = self.tasks()
        task = tasks.add("tarefa", "Solta", coluna="andamento")["id"]
        event = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        session = hook.state_path(event).stem
        capture.set_active(store, session, task)
        tasks.edit(task, dict(coluna=tasks.first_column("concluido")))
        with patch.object(hook, "tasks_capture", side_effect=AssertionError("pediu a trava")):
            hook.run(event)
        epic = tasks.add("tarefa", "Épico", nivel="epico", coluna="andamento")["id"]
        tasks.edit(task, dict(pai=epic))
        hook.run(event)
        self.assertEqual(capture._read(capture._session_file(store, session), {}).get("epico"), epic)


if __name__ == "__main__":
    unittest.main()
