"""Aviso de espera do CI com sleep e de entrega do PR à mão (#1018)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aviso_entrega as aviso
import yabook_hook as hook


class PythonNameTest(unittest.TestCase):
    def test_linux_and_mac_use_python3(self):
        script = Path(aviso.__file__).with_name("stdio_utf8.py")
        code = compile(script.read_text(encoding="utf-8"), str(script), "exec")
        for system, expected in (("posix", "python3"), ("nt", "python")):
            with patch.object(os, "name", system):
                values = {}
                exec(code, values)
            self.assertEqual(values["PYTHON"], expected)

    def test_no_notice_fixes_the_name(self):
        for text in (aviso.WAIT_NOTICE, aviso.DELIVERY_NOTICE, hook.DECISION_NOTICE):
            self.assertIn(aviso.PYTHON + ' "', text)
        for name in ("aviso_entrega.py", "yabook_entregar.py", "yabook_hook.py"):
            source = Path(aviso.__file__).with_name(name).read_text(encoding="utf-8")
            self.assertNotIn('python \\"%s', source)
            self.assertNotIn('python "%s', source)


class DetectionTest(unittest.TestCase):
    def test_sleep_with_a_ci_command(self):
        for command in ("sleep 60; gh pr checks 12", "Start-Sleep -Seconds 30; gh run list -L 1",
                        "while ! gh pr checks 12; do sleep 20; done",
                        "do { Start-Sleep 15; $s = gh pr view 3 --json statusCheckRollup } until ($s)",
                        "sleep 30 && gh api repos/o/r/commits/abc/check-runs"):
            self.assertTrue(aviso.waits_with_sleep(command), command)

    def test_long_sleep_alone_next_to_a_ci_command(self):
        self.assertTrue(aviso.waits_with_sleep("sleep 90", previous="ci"))  # logo depois do CI
        self.assertTrue(aviso.waits_with_sleep("gh pr view 3 --json mergeStateStatus", previous="sleep"))  # logo antes
        self.assertTrue(aviso.waits_with_sleep("Start-Sleep -Seconds 45", previous="ci"))
        self.assertFalse(aviso.waits_with_sleep("sleep 5", previous="ci"))  # duração abaixo de 20 s
        self.assertFalse(aviso.waits_with_sleep("sleep 90"))  # sem CI por perto
        self.assertFalse(aviso.waits_with_sleep("gh pr view 3 --json title", previous="sleep"))

    def test_loops_without_ci_and_quoted_text_are_not_waits(self):
        for command in ("while ! curl -s localhost:3000; do sleep 2; done", "for i in 1 2 3; do pytest; sleep 30; done",
                        "sleep 2 && cat saida.log", "git commit -m 'sleep enquanto gh pr checks'",
                        'python -c "import time; time.sleep(3)"', "gh pr checks 12 --watch --fail-fast",
                        "cat > x <<'EOF'\nwhile true; do gh pr checks 1; sleep 1; done\nEOF",
                        "gh run view 9 --log | grep -i sleep", "echo sleep 90; gh pr checks 1"):
            self.assertFalse(aviso.waits_with_sleep(command, previous="ci"), command)

    def test_comment_at_the_end_is_not_ci(self):
        self.assertEqual(aviso.kind("gh pr view 3 --json title  # statusCheckRollup"), "")
        self.assertEqual(aviso.kind("gh api repos/o/r/pulls/3 # check-runs"), "")
        self.assertEqual(aviso.kind("sleep 90 # depois gh pr checks"), "sleep")
        self.assertEqual(aviso.kind("gh pr view 3 --json statusCheckRollup # x"), "ci")

    def test_sleep_duration(self):
        self.assertEqual(aviso.seconds("sleep 1m"), 60)
        self.assertEqual(aviso.seconds("Start-Sleep -Milliseconds 500"), 0.5)
        self.assertEqual(aviso.seconds("Start-Sleep 25"), 25)

    def test_delivery_warns_at_pr_create_after_a_push(self):
        seen = []
        self.assertEqual(aviso.manual_delivery("git -c core.x=y push -u origin x", seen), "")
        self.assertEqual(aviso.manual_delivery('gh pr create --base dev --body "depois gh pr merge"', seen), "create")
        self.assertEqual(aviso.manual_delivery("gh pr create -f", []), "")  # sem push antes
        self.assertEqual(aviso.manual_delivery("git push && gh pr create -f", []), "create")

    def test_draft_or_other_repository_waits_for_the_merge(self):
        for create in ("gh pr create --draft -f", "gh pr create -d -f", "gh pr create -R outra/repo -f",
                       "gh pr create --repo outra/repo -f", "gh -R outra/repo pr create -f"):
            seen = ["push"]
            self.assertEqual(aviso.manual_delivery(create, seen), "", create)
            self.assertEqual(aviso.manual_delivery("gh pr checks 12 --watch --fail-fast", seen), "")  # o caminho certo
            self.assertEqual(aviso.manual_delivery("gh pr merge 12 --merge", seen), "merge", create)  # reserva
        self.assertEqual(aviso.manual_delivery("gh pr merge 12 --merge", []), "")  # sem push e PR antes

    def test_notice_points_only_to_the_resumable_command(self):
        self.assertIn('yabook_entregar.py" --pr <n>', aviso.DELIVERY_NOTICE)
        self.assertIn("se for acompanhar ou integrar", aviso.DELIVERY_NOTICE)
        self.assertIn("`--publicar` já abre o PR", aviso.DELIVERY_NOTICE)
        self.assertNotIn("--integrar", aviso.DELIVERY_NOTICE + aviso.WAIT_NOTICE)
        self.assertNotIn("--metodo", aviso.DELIVERY_NOTICE + aviso.WAIT_NOTICE)

    def test_configuration_turns_it_off(self):
        self.assertFalse(aviso.enabled({"entregar": {"avisos": False}}))
        self.assertFalse(aviso.enabled({"entregar": {"ligado": False}}))
        self.assertTrue(aviso.enabled({}))


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessions"),
                         YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)
        hook.write_json(hook.config_path(), {})

    def shell(self, command, session="s1"):
        event = dict(hook_event_name="PostToolUse", session_id=session, cwd=self.tmp.name, tool_name="Bash",
                     tool_input=dict(command=command), tool_response={})
        with patch.object(hook, "git", return_value=""), patch.object(hook, "tasks_capture", return_value=None):
            return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def stats(self):
        path = self.home / "hook-stats.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def rows(self):
        return [row for row in self.stats() if row["event"] == "AvisoEntrega"]

    def test_wait_notice_once_per_conversation(self):
        self.assertIn("gh pr checks <n> --watch", self.shell("sleep 60; gh pr checks 12"))
        self.assertNotIn("sem `sleep`", self.shell("sleep 60; gh pr checks 12"))
        self.assertIn("sem `sleep`", self.shell("sleep 60; gh pr checks 12", session="s2"))
        self.assertEqual([(row["tipo"], row["verbo"]) for row in self.rows()], [("espera", "sleep")] * 2)
        self.assertNotIn("checks 12", json.dumps(self.rows()))  # só o verbo, nunca o comando

    def test_sleep_alone_after_ci_in_the_next_call(self):
        self.assertEqual(self.shell("gh pr checks 12"), "")
        self.assertIn("sem `sleep`", self.shell("sleep 90"))
        self.assertEqual(self.shell("ls"), "")
        self.assertEqual(self.shell("sleep 90", session="s3"), "")  # sem CI antes
        self.assertEqual(self.shell("ls", session="s3"), "")
        self.assertEqual(self.shell("gh pr checks 1", session="s3"), "")  # o sleep não foi o comando anterior

    def test_sleep_alone_then_ci_in_the_next_call(self):
        self.assertEqual(self.shell("sleep 90"), "")  # ainda não se sabe se é espera do CI
        self.assertIn("sem `sleep`", self.shell("gh pr view 12 --json statusCheckRollup"))
        self.assertEqual([(row["tipo"], row["verbo"]) for row in self.rows()], [("espera", "sleep")])

    def test_manual_delivery_notice_once(self):
        self.assertNotIn("yabook_entregar", self.shell("git push -u origin x"))  # push sozinho não avisa
        self.assertIn('yabook_entregar.py" --pr <n>', self.shell("gh pr create --base dev -f"))
        self.assertNotIn("yabook_entregar", self.shell("gh pr checks 12 --watch --fail-fast"))
        self.assertNotIn("yabook_entregar", self.shell("gh pr merge 12 --merge"))
        self.assertNotIn("yabook_entregar", self.shell("git push && gh pr create -f && gh pr merge 13 --merge"))
        self.assertEqual([(row["tipo"], row["verbo"]) for row in self.rows()], [("entrega", "create")])

    def test_notice_is_not_counted_as_task_text(self):
        self.shell("sleep 60; gh pr checks 12")
        row = [row for row in self.stats() if row["event"] == "PostToolUse"][-1]
        self.assertEqual(set(row["componentes"]), {"entrega"})

    def test_empty_command_reads_no_config(self):
        with patch.object(hook, "config", side_effect=AssertionError("leu o config")):
            self.assertEqual(hook.delivery_notice("", {}, None), "")

    def test_sleep_under_20_seconds_and_disabled_config_say_nothing(self):
        self.shell("gh pr checks 12")
        self.assertNotIn("YABook: espere", self.shell("sleep 5"))
        hook.write_json(hook.config_path(), {"entregar": {"avisos": False}})
        self.assertNotIn("YABook: espere", self.shell("sleep 60; gh pr checks 12"))
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
