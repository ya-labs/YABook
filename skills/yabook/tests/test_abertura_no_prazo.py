"""Abertura com prazo (#998): as regras chegam mesmo com o PC cheio, e o próximo pedido entrega o que faltou."""
import contextlib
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
from background import run_apart
from memory_runtime.core import Vault
from tasks_runtime import capture
from tasks_runtime.store import TaskStore, scaffold

RULES, TASKS, MEMORY = "YABook ativo. Aplique", "YABook Tasks:", "Use index/retrieve"
# A parte lenta segura a trava dos cards por muito mais tempo que o prazo.
STUCK = """
import sys, time
import yabook_hook as hook
from tasks_runtime import capture
def stuck(cfg, *_args):
    with capture.open_store(cfg)[0].lock():
        time.sleep(60)
capture.session_start = stuck
hook.OPENING_LIMIT = 1.5
sys.exit(hook.main())
"""


class AberturaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONIOENCODING="utf-8",
                                          YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        self.repo = self.home / "repo"; self.repo.mkdir()
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        Vault(self.home / "memoria").bootstrap("demo")
        hook.write_json(hook.config_path(), dict(memory_root=str(self.home / "memoria"),
                                                 tasks=dict(root=str(self.store.root), machine="casa")))
        background = patch.object(hook, "spawn_background"); background.start(); self.addCleanup(background.stop)
        limit = patch.object(hook, "OPENING_LIMIT", 60.0); limit.start(); self.addCleanup(limit.stop)

    def event(self, name, session="s1", **fields):
        return dict(session_id=session, cwd=str(self.repo), hook_event_name=name, **fields)

    def main(self, event, **options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event)), **options), 0)
        return json.loads(output.getvalue())

    def text(self, event, **options):
        return self.main(event, **options).get("hookSpecificOutput", {}).get("additionalContext", "")

    def start(self, source="startup", **fields):
        return self.event("SessionStart", source=source, **fields)

    def prompt(self, **fields):
        return self.event("UserPromptSubmit", prompt="ok", **fields)

    def mark(self, session="s1"):
        return hook.opening_mark(dict(session_id=session))

    def stats(self, name):
        path = self.home / "hook-stats.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in rows if row["event"] == name]

    def assert_parts(self, text, *expected):
        self.assertEqual([part for part in (RULES, TASKS, MEMORY) if part in text], list(expected), text)

    def test_opening_on_time_is_the_same_and_leaves_nothing_pending(self):
        self.assertEqual(self.main(self.start()), hook.run(self.start(session="outra")))
        self.assertFalse(self.mark().exists())
        self.assertNotIn("abertura", self.stats("SessionStart")[0])
        self.assertEqual(self.text(self.prompt()), hook.run(self.prompt(session="outra")).get(
            "hookSpecificOutput", {}).get("additionalContext", ""))
        self.assertEqual(self.stats("Abertura"), [])

    def test_late_opening_delivers_the_rules_leaves_and_the_next_prompt_brings_the_rest(self):
        result = subprocess.run([sys.executable, "-c", STUCK], input=json.dumps(self.start()), cwd=str(SCRIPTS),
                                capture_output=True, text=True, encoding="utf-8", timeout=45)  # não espera os 60 s
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]  # um JSON só
        self.assertIn(RULES, text)
        self.assertIn("Política de aprendizado: manual.", text)
        self.assertIn("Tasks e memória vêm no próximo pedido", text)
        row = self.stats("SessionStart")[0]
        self.assertEqual((row["abertura"], "tarefas" in row["faltou"]), ("incompleta", True))
        self.assert_parts(self.text(self.prompt()), TASKS, MEMORY)
        row = self.stats("Abertura")[0]
        self.assertEqual((row["result"], row["causa"], row["origem"]), ("completada", "prazo", "startup"))
        self.assertFalse(self.mark().exists())
        self.assert_parts(self.text(self.prompt()))

    def test_time_spent_before_the_hook_counts(self):
        with patch.object(hook, "run", side_effect=AssertionError("começou sem tempo")):
            text = self.text(self.start(), age=lambda: 100)
        self.assert_parts(text, RULES)
        self.assert_parts(self.text(self.prompt(), age=lambda: 100))  # ainda sem tempo: não repete as regras
        self.assertEqual(self.stats("Abertura")[0]["result"], "incompleta")
        self.assert_parts(self.text(self.prompt()), TASKS, MEMORY)
        age = subprocess.run([sys.executable, "-c", "import time, yabook_hook as h; time.sleep(.2); print(h.process_age())"],
                             cwd=str(SCRIPTS), capture_output=True, text=True, check=True).stdout
        if os.name == "nt" or Path("/proc/self/stat").exists():
            self.assertGreater(float(age), 0.1)
        self.assertLess(float(age), 60)

    def test_canceled_opening_is_completed_with_or_without_the_mark(self):
        self.assert_parts(self.text(self.prompt()), RULES, TASKS, MEMORY)  # cancelada antes de gravar qualquer coisa
        self.assert_parts(self.text(self.prompt()))
        hook.write_mark(self.mark("s2"), "startup", ())  # cancelada no meio
        self.assert_parts(self.text(self.prompt(session="s2")), RULES, TASKS, MEMORY)
        self.assertEqual([(row["result"], row["causa"]) for row in self.stats("Abertura")], [("completada", "cancelada")] * 2)

    def test_automatic_notice_that_opens_the_conversation_also_gets_the_rules(self):
        notice = self.event("UserPromptSubmit", prompt="<task-notification>fim</task-notification>")
        self.assert_parts(self.text(notice), RULES, TASKS, MEMORY)

    def test_old_session_and_subagent_stay_as_they_are(self):
        hook.write_json(hook.state_path(self.event("Stop")), dict(project="outro"))  # de antes desta versão
        self.assert_parts(self.text(self.prompt()))
        hook.write_mark(self.mark("s2"), "startup", ())
        self.assert_parts(self.text(self.prompt(session="s2", agent_id="a1")))
        self.assertEqual(hook.pending_opening(self.prompt(session="s2"))["entregue"], [])
        self.main(self.start(session="s2", agent_id="a1"))
        self.assertTrue(self.mark("s2").exists())  # a abertura do subagente não conclui a da conversa

    def test_compaction_without_the_opening_starts_the_delivery_again(self):
        self.main(self.start())
        path = hook.state_path(self.event("Stop"))
        hook.write_json(path, dict(hook.read_json(path), delivered={"kn-velho": ["knowledge"]}))
        hook.write_mark(self.mark(), "compact", ())
        self.assert_parts(self.text(self.prompt()), RULES, TASKS, MEMORY)
        self.assertNotIn("kn-velho", hook.read_json(path).get("delivered", {}))
        self.assertEqual(self.stats("Abertura")[0]["origem"], "compact")

    def test_resume_only_trusts_what_reached_the_conversation(self):
        same = dict(regras="r", memoria="m")
        state = {}
        hook.repeated_parts({}, state, same)
        with patch.object(hook, "opening_in_conversation", return_value=True):
            event = dict(source="resume", abertura_entregue=["regras"])
            self.assertEqual(hook.repeated_parts(event, state, same), {"regras"})
            self.assertEqual(hook.repeated_parts(dict(source="resume"), state, same), {"regras", "memoria"})

    def test_what_does_not_fit_waits_for_the_following_prompt(self):
        busy = dict(hookSpecificOutput=dict(hookEventName="UserPromptSubmit", additionalContext="p" * 6000))
        with patch.object(hook, "run", return_value=busy), \
                patch.object(hook, "opening", side_effect=lambda *a, **k: a[4].update(
                    inicio="", tarefas="\n" + TASKS, avisos="", memoria=MEMORY + "m" * 4000)):
            text = self.text(self.prompt())
        self.assertLessEqual(len(text), 10_000)
        self.assert_parts(text, RULES, TASKS)
        self.assertIn("memória vem no próximo pedido", text)
        self.assert_parts(self.text(self.prompt()), MEMORY)

    def test_busy_cards_do_not_hold_the_opening(self):
        cfg = hook.config()
        with patch.object(hook, "TASKS_WAIT", 0.2):
            holder = subprocess.Popen([sys.executable, "-c", "import sys; from tasks_runtime.store import data_lock\n"
                                       "with data_lock(sys.argv[1]): print('pronto', flush=True); sys.stdin.read()",
                                       str(self.store.root)], cwd=str(SCRIPTS), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "pronto")
                with self.assertRaises(BlockingIOError):
                    capture.session_start(cfg, "s1", wait=0.1)
                text = self.text(self.start())
            finally:
                holder.communicate("")
        self.assert_parts(text, RULES, MEMORY)
        self.assertIn("Tasks vem no próximo pedido", text)
        self.assert_parts(self.text(self.prompt()), TASKS)

    def test_what_writes_in_steps_survives_the_hook(self):
        done = self.home / "gravou"
        child = "import sys, time, pathlib; time.sleep(1); pathlib.Path(sys.argv[1]).write_text('ok')"
        code = ("import os, sys, threading, time; from background import run_apart\n"
                "threading.Thread(target=run_apart, args=([sys.executable, '-c', sys.argv[1], sys.argv[2]],), daemon=True).start()\n"
                "time.sleep(.5); os._exit(0)")
        subprocess.run([sys.executable, "-c", code, child, str(done)], cwd=str(SCRIPTS), check=True)
        limit = time.monotonic() + 20
        while not done.exists() and time.monotonic() < limit:
            time.sleep(0.05)
        self.assertTrue(done.exists())
        self.assertIsNone(run_apart([sys.executable, "-c", "import time; time.sleep(1)"], 0.05))

    def test_queued_learning_is_applied_in_its_own_process(self):
        with patch.object(hook, "run_apart") as apart:
            hook.apply_learning_queue(apart=True)
            apart.assert_not_called()  # fila vazia não abre processo
        queue = self.home / "queue"; queue.mkdir(mode=0o700)
        lot = queue / "lote.json"
        lot.write_text("{}", encoding="utf-8"); lot.chmod(0o600)
        hook.apply_learning_queue(apart=True)
        self.assertFalse(lot.exists())
        self.assertIn('"failed"', (queue / "results.jsonl").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
