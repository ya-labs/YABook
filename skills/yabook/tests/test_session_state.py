"""Hooks simultâneos na mesma sessão não perdem alterações nem barram a ação por erro de acesso (#814)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook as hook

# Processo de hook que espera a largada comum e demora entre ler e gravar o estado, como faz com o Git.
CHILD = r"""
import io, json, sys, time
from pathlib import Path
import yabook_hook as hook
event, start, ready = json.loads(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
def slow(original):
    def call(*args, **kwargs):
        time.sleep(0.2)
        return original(*args, **kwargs)
    return call
hook.track_call, hook.expand_go = slow(hook.track_call), slow(hook.expand_go)
ready.touch()
while not start.exists():
    time.sleep(0.005)
sys.exit(hook.main(["--format", "native"], io.StringIO(json.dumps(event))))
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.cwd = self.home / "projeto"
        self.cwd.mkdir()
        self.settings = dict(HOME=str(self.home), USERPROFILE=str(self.home),
                             YABOOK_CONFIG=str(self.home / "config.json"),
                             YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue"))
        env = patch.dict(os.environ, self.settings)
        env.start(); self.addCleanup(env.stop)
        self.event = dict(session_id="sessao-paralela", cwd=str(self.cwd))

    def tool(self, command):
        return dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command=command))

    def prompt(self, text):
        return dict(self.event, hook_event_name="UserPromptSubmit", prompt=text)

    def answer(self, text):
        return dict(self.event, hook_event_name="Stop", stop_hook_active=False, last_assistant_message=text)

    def state(self):
        return hook.read_json(hook.state_path(self.event))

    def stats(self):
        path = self.home / "hook-stats.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in rows if row["event"] == "EstadoSessao"]


class ConcurrentHooksTest(Base):
    def run_together(self, events):
        start = self.home / "largada"
        env = dict(os.environ, PYTHONPATH=str(SCRIPTS), PYTHONDONTWRITEBYTECODE="1")
        ready = [self.home / ("pronto%d" % index) for index in range(len(events))]
        processes = [subprocess.Popen([sys.executable, "-c", CHILD, json.dumps(event), str(start), str(mark)], env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
                     for event, mark in zip(events, ready)]
        try:
            limit = time.monotonic() + 30
            while not all(mark.exists() for mark in ready) and time.monotonic() < limit:
                time.sleep(0.01)
            start.touch()
            results = [process.communicate(timeout=60) + (process.returncode,) for process in processes]
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        for output, error, code in results:
            self.assertEqual(code, 0, error)
            self.assertNotIn("deny", output)
        return results

    def assert_all_recorded(self, count):
        commands = ["make build alvo%d" % index for index in range(count)]
        self.run_together([self.tool(command) for command in commands])
        state = self.state()
        self.assertEqual(sorted(state["turno_comandos"]), sorted(hook.friction.short_hash(c) for c in commands))
        self.assertTrue(state["pretool_seen"])

    def test_three_simultaneous_calls_keep_every_change(self):
        self.assert_all_recorded(3)

    def test_six_simultaneous_calls_keep_every_change(self):
        self.assert_all_recorded(6)

    def test_prompt_given_while_tools_run_survives(self):
        commands = ["make build alvo%d" % index for index in range(5)]
        self.run_together([self.prompt("relatório de comissão diverge")] + [self.tool(c) for c in commands])
        state = self.state()
        self.assertEqual(state["recent_memory_query"]["text"], "relatório de comissão diverge")
        self.assertEqual(len(state["turno_comandos"]), 5)


class InterleavedHooksTest(Base):
    """Outro hook grava entre a leitura e a gravação deste, de forma determinística."""

    def interleave(self, first, second):
        original = hook.track_call

        def other_hook_runs(*args):
            with patch.object(hook, "track_call", original):
                hook.run(second)
            return original(*args)
        with patch.object(hook, "track_call", other_hook_runs):
            hook.run(first)

    def test_used_step_is_not_restored_by_older_reading(self):
        hook.run(self.answer("Pronto.\n\n**Próxima etapa:** rodar os testes."))
        self.assertEqual(self.state()["proxima_etapa"], "rodar os testes.")
        self.interleave(self.tool("make build"), self.prompt("go"))
        self.assertNotIn("proxima_etapa", self.state())

    def test_step_recorded_meanwhile_is_kept(self):
        hook.run(self.prompt("qual o estado?"))
        self.interleave(self.tool("make build"), self.answer("Pronto.\n\n**Próxima etapa:** rodar os testes."))
        state = self.state()
        self.assertEqual(state["proxima_etapa"], "rodar os testes.")
        self.assertEqual(len(state["turno_comandos"]), 1)

    def test_stale_hook_does_not_restore_used_step(self):
        from session_state import SessionState
        path = hook.state_path(self.event)
        hook.run(self.answer("Pronto.\n\n**Próxima etapa:** rodar os testes."))
        root = self.state()["project"]
        late = SessionState(path, lambda found: hook.follow_project(found, self.event, root), lambda **_: None)
        stale = late.load()
        hook.run(self.prompt("go"))
        self.assertNotIn("proxima_etapa", self.state())
        stale["edited"] = True
        late.save(stale)
        state = self.state()
        self.assertEqual((state.get("proxima_etapa"), state["edited"]), (None, True))


class AccessErrorTest(Base):
    def run_main(self, event):
        output = io.StringIO()
        with patch("sys.stdout", output):
            code = hook.main(["--format", "native"], io.StringIO(json.dumps(event)))
        return code, output.getvalue()

    def test_transient_permission_error_is_retried_and_recorded(self):
        replace, calls = os.replace, []

        def busy(source, target):
            calls.append(target)
            if len(calls) <= 2:
                raise PermissionError(13, "Acesso negado", str(target), 5)
            return replace(source, target)
        with patch("memory_runtime.core.os.replace", busy):
            code, output = self.run_main(self.tool("make build"))
        self.assertEqual(code, 0)
        self.assertNotIn("deny", output)
        self.assertTrue(self.state()["pretool_seen"])
        self.assertEqual([row["result"] for row in self.stats()], ["recuperado"])

    def test_persistent_permission_error_does_not_block_the_tool(self):
        with patch("memory_runtime.core.os.replace", side_effect=PermissionError(13, "Acesso negado", "x", 5)), \
                patch("session_state.ACCESS_WAIT", 0.2):
            started = time.monotonic()
            code, output = self.run_main(self.tool("make build"))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(code, 0)
        self.assertNotIn("deny", output)
        rows = self.stats()
        self.assertEqual(rows[0]["result"], "erro_acesso")
        self.assertIn("PermissionError", rows[0]["error"])
        self.assertEqual(rows[0]["evento"], "PreToolUse")

    def test_lock_held_elsewhere_gives_up_without_blocking(self):
        path = hook.state_path(self.event)
        path.parent.mkdir(parents=True)
        holder = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; from memory_runtime.file_lock import file_lock\n"
             "with open(sys.argv[1], 'a') as f, file_lock(f):\n print('ok', flush=True); time.sleep(30)",
             str(path.with_suffix(".lock"))], env=dict(os.environ, PYTHONPATH=str(SCRIPTS)),
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (holder.kill(), holder.communicate()))
        self.assertEqual(holder.stdout.readline().strip(), "ok")
        with patch("session_state.WAIT", 0.3):
            started = time.monotonic()
            code, output = self.run_main(self.tool("make build"))
            self.assertLess(time.monotonic() - started, 3)
            self.assertEqual(code, 0)
            self.assertNotIn("deny", output)
            self.assertFalse(path.exists())  # sem trava, ferramenta não grava por cima de ninguém
            self.assertEqual({row["result"] for row in self.stats()}, {"espera_esgotada"})
            hook.run(self.prompt("relatório de comissão diverge"))
        # pedido da pessoa grava sem trava em vez de perder o registro
        self.assertEqual(self.state()["recent_memory_query"]["text"], "relatório de comissão diverge")
        self.assertIn("sem_trava", [row["result"] for row in self.stats()])

    def test_empty_state_file_starts_over_instead_of_stopping_every_hook(self):
        path = hook.state_path(self.event)
        path.parent.mkdir(parents=True)
        path.write_text("", encoding="utf-8")
        self.run_main(self.tool("make build"))
        self.assertTrue(path.read_text(encoding="utf-8"), "o hook parou no estado vazio")
        self.assertTrue(self.state()["pretool_seen"])

    def test_git_missing_or_slow_does_not_stop_the_hook(self):
        for error in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 8)):
            with self.subTest(type(error).__name__), patch.object(hook.subprocess, "run", side_effect=error):
                self.assertEqual(Path(hook.project(str(self.cwd))), self.cwd.resolve())


class MergeTest(unittest.TestCase):
    def test_accumulated_values_join_and_other_values_stay_whole(self):
        from session_state import ACCUMULATED, merge
        base = dict(recent_memory_query=None, delivered={}, turno_comandos=["a"])
        mine = dict(recent_memory_query=dict(root="/p", text="x"), delivered=dict(k1=["a"]), turno_comandos=["a", "b"])
        current = dict(recent_memory_query=dict(root="/p", text="y", outro=1), delivered=dict(k2=["b"]),
                       turno_comandos=["a", "c"])
        merged = merge(base, mine, current, ACCUMULATED)
        self.assertEqual(merged, dict(recent_memory_query=dict(root="/p", text="x"),
                                      delivered=dict(k2=["b"], k1=["a"]), turno_comandos=["a", "c", "b"]))

    def test_removal_keeps_value_written_after_the_reading(self):
        from session_state import merge
        self.assertEqual(merge(dict(x=1, y=1), dict(), dict(x=2, y=1)), dict(x=2))


if __name__ == "__main__":
    unittest.main()
