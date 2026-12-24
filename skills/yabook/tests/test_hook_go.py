import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook


class GoTest(unittest.TestCase):
    """#605: `go` sozinho executa a Próxima etapa da última resposta, uma vez."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, YABOOK_CONFIG=self.tmp.name + "/config.json", YABOOK_STATE=self.tmp.name + "/sessions",
                              YABOOK_QUEUE=self.tmp.name + "/queue")
        self.env.start(); self.addCleanup(self.env.stop)
        self.git = patch.object(hook, "git", side_effect=lambda cwd, *args: "582-x" if args == ("branch", "--show-current")
                                else "c1" if args == ("rev-parse", "HEAD") else "")
        self.git.start(); self.addCleanup(self.git.stop)
        self.event = dict(session_id="session1", cwd=self.tmp.name)

    def answer(self, text):
        hook.run(dict(self.event, hook_event_name="Stop", stop_hook_active=False, last_assistant_message=text))

    def say(self, prompt):
        result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=prompt))
        return result.get("hookSpecificOutput", {}).get("additionalContext", ""), hook.read_json(hook.state_path(self.event))

    def test_host_recognizes_windows_codex_plugin_path_before_compatibility_alias(self):
        location = r"C:\Users\agent\.codex\plugins\yabook\skills\yabook\scripts\yabook_hook.py"
        with patch.object(hook, "__file__", location), patch.dict(
                os.environ, {"CODEX_HOME": "", "CLAUDECODE": "", "CLAUDE_PLUGIN_ROOT": "plugin-root"}):
            self.assertEqual(hook.host(), "codex")

    def test_claude_plugin_path_wins_over_global_codex_home(self):
        location = r"C:\Users\agent\.claude\plugins\cache\yabook-local\yabook\1\skills\yabook\scripts\yabook_hook.py"
        with patch.object(hook, "__file__", location), patch.dict(
                os.environ, {"CODEX_HOME": r"C:\Users\agent\.codex", "CLAUDECODE": "1"}):
            self.assertEqual(hook.host(), "claude")

    def test_merge_in_another_repository_is_not_read_as_a_local_pr(self):
        from tasks_runtime import capture
        for command in ("gh pr merge 12 --squash -R outro/repo", "gh pr merge https://github.com/outro/repo/pull/12"):
            with self.subTest(command), patch.object(hook, "config", return_value=dict(tasks=dict(dir="x"))), \
                    patch.object(capture, "open_store", return_value=(object(), {})), \
                    patch.object(hook, "spawn_background") as spawn:
                hook.tasks_issue_flow(dict(self.event, tool_name="Bash", tool_input=dict(command=command)), "s1")
            for call in spawn.call_args_list:  # ou não consulta, ou consulta o repositório certo
                self.assertIn("outro/repo", " ".join(map(str, call.args[0])))

    def test_other_repository_reads_only_the_merge_target(self):
        from tasks_runtime import issueflow
        cases = {
            'gh pr merge 5 --squash --body "Relacionado a https://github.com/outro/repo/pull/3"': False,
            "gh pr merge https://github.com/Dono/Projeto/pull/5": False,
            "gh pr merge 5 --repo https://github.com/dono/projeto": False,
            "gh pr merge 5 --repo https://github.com/outro/repo": True,
            "gh pr merge 5 -R github.com/outro/repo": True,
        }
        with patch.object(issueflow, "repo_of", return_value="dono/projeto"):
            for command, expected in cases.items():
                with self.subTest(command):
                    self.assertEqual(hook.other_repository(command, hook.PR_MERGE.search(command), "."), expected)

    def test_next_step_is_the_last_one_in_the_answer(self):
        text = "Feito.\n\n**Próxima etapa:** antiga\n\nMais texto.\n\n**Próxima etapa:** `do dev ship 605`\n"
        self.assertEqual(hook.next_step(text), "`do dev ship 605`")
        self.assertEqual(hook.next_step("Próxima etapa\n\nimplementar a #12 com `do dev ship 12`."),
                         "implementar a #12 com `do dev ship 12`.")
        self.assertIsNone(hook.next_step("Sem etapa."))

    def test_flow_done_adds_nothing_to_the_next_message(self):
        # #875: filhas em aberto e retro pronta não viram texto para o agente na mensagem seguinte.
        from tasks_runtime import capture, reviews
        from tasks_runtime.commands import Tasks
        from tasks_runtime.store import TaskStore, scaffold
        from test_tasks_store import GIT_ENV
        root = Path(self.tmp.name) / "dados"
        with patch.dict(os.environ, GIT_ENV):
            scaffold(root)
            store = TaskStore(root)
            tasks = Tasks(store, dict(machine="casa"))
            epic = tasks.add("issue", "Medir efeito", nivel="epico")["id"]
            done = tasks.add("issue", "Feita", pai=epic, nivel="historia", issue=["org/app#1"])["id"]
            tasks.add("issue", "Pendente", pai=epic, nivel="historia", issue=["org/app#2"])
        ready = dict(ultima="2026-12-12-retro", entregas=68, dias=3, minimo_entregas=50, minimo_dias=3, pronta=True)
        with patch.object(hook, "tasks_store", return_value=(store, {})), \
                patch.object(capture, "active", return_value=done), patch.object(reviews, "trigger", return_value=ready):
            self.answer("Pronto.\n\n**Próxima etapa:** fluxo concluído.")
            notice, state = self.say("como assim?")
        self.assertNotIn("filhas em aberto", notice)
        self.assertNotIn("plan retro", notice)
        self.assertNotIn("filhas_pendentes", state)

    def test_codex_stop_requests_one_continuation_when_next_step_is_missing(self):
        event = dict(self.event, agent="codex", hook_event_name="Stop", stop_hook_active=False,
                     last_assistant_message="A tarefa foi concluída.")
        result = hook.run(event)
        self.assertNotEqual(result.get("decision"), "block")

        event.update(stop_hook_active=True)
        self.assertNotEqual(hook.run(event).get("decision"), "block")

    def test_codex_stop_accepts_answer_with_next_step(self):
        result = hook.run(dict(self.event, agent="codex", hook_event_name="Stop", stop_hook_active=False,
                               last_assistant_message="Pronto.\n\nPróxima etapa: fluxo concluído."))
        self.assertNotEqual(result.get("decision"), "block")

    def test_go_executes_the_step_only_once(self):
        self.answer("Issue aberta.\n\n**Próxima etapa:** implementar e entregar a #605 com `do dev ship 605`.")
        notice, state = self.say("go")
        self.assertIn("go: execute exatamente", notice)
        self.assertIn("do dev ship 605", notice)
        self.assertNotIn("proxima_etapa", state)
        notice, _ = self.say("Go!")  # já usado: não repete a etapa nem amplia o objetivo
        self.assertIn("não há Próxima etapa executável", notice)

    def test_go_on_delivery_step_runs_it(self):
        # #689: a etapa nomeia o merge, mesmo sem começar por um verbo reconhecido.
        for step in ("fazer o squash do #688 e sincronizar o plugin.", "entregar a #599."):
            self.answer("Pronto.\n\n**Próxima etapa:** " + step)
            self.assertIn("go: execute", self.say("go")[0], step)

    def test_go_recovers_last_step_when_prompt_workspace_changed(self):
        self.answer("**Próxima etapa** · Integrar o PR #711 e sincronizar o plugin para aplicar a correção.")
        self.event["cwd"] = str(Path(self.tmp.name) / "checkout")
        self.assertIn("go: execute", self.say("go")[0])

    def test_natural_step_becomes_the_request(self):
        self.answer("**Próxima etapa:** corrigir o teste quebrado do quadro.")
        self.assertIn("corrigir o teste quebrado", self.say("go")[0])
        step = "corrigir o teste quebrado do quadro."
        self.assertEqual(hook.expand_go("go", {"proxima_etapa": step})[0], step)
        self.assertEqual(hook.expand_go("go", {"proxima_etapa": "entregar com `do dev ship 12`."})[0],
                         "$yabook do dev ship 12")

    def test_go_executes_the_step_whatever_its_verb(self):
        # #775: o `go` aprova a etapa inteira, qualquer que seja o verbo.
        for step in ("gravar a preferência na memória.", "remover o trecho do `CLAUDE.md`.", "registrar a tarefa.",
                     "rodar os testes.", "instalar o plugin.", "sua confirmação para aplicar a proposta."):
            with self.subTest(step=step):
                self.answer("Pronto.\n\n**Próxima etapa:** " + step)
                self.assertIn("go: execute exatamente", self.say("go")[0])

    def test_person_step_or_finished_flow_runs_nothing(self):
        for step in ("decidir em qual tarefa lançar as horas.", "escolher entre as duas opções.",
                     "aguardar o retorno do QA.", "fluxo concluído; reinicie a sessão."):
            self.answer("Pronto.\n\n**Próxima etapa:** " + step)
            self.assertIn("não há Próxima etapa executável", self.say("go")[0])

    def test_answer_without_step_clears_the_previous_one(self):
        self.answer("**Próxima etapa:** `do dev ship 605`")
        self.answer("Só uma explicação, sem etapa.")
        self.assertIn("não há Próxima etapa executável", self.say("go")[0])

    def test_go_with_more_text_is_a_normal_request(self):
        self.answer("**Próxima etapa:** `do dev ship 605`")
        notice, state = self.say("go, mas sem merge")
        self.assertNotIn("go:", notice)
        self.assertEqual(state.get("proxima_etapa"), "`do dev ship 605`")

    NOTICE = "<system-reminder>\nThe branch changed. Run `$yabook do push` or say go.\n</system-reminder>\n\n"

    def test_go_after_host_notice_executes_the_step(self):
        # #779: o app põe avisos antes da mensagem; a pessoa digitou só `go`.
        for notices in (self.NOTICE, self.NOTICE * 2):
            with self.subTest(avisos=notices.count("</")):
                self.answer("Pronto.\n\n**Próxima etapa:** gravar a preferência.")
                notice = self.say(notices + "go")[0]
                self.assertIn("go: execute exatamente a Próxima etapa da resposta anterior, sem ampliar o objetivo: "
                              "gravar a preferência.", notice)
                self.assertNotIn("do push", notice)  # o comando citado no aviso não vale

    def test_go_after_host_notice_survives_project_change(self):
        self.answer("**Próxima etapa:** gravar a preferência.")
        other = tempfile.TemporaryDirectory(); self.addCleanup(other.cleanup)
        self.event["cwd"] = other.name
        self.assertIn("go: execute", self.say(self.NOTICE + "go")[0])

    def test_notice_alone_neither_runs_nor_spends_the_step(self):
        self.answer("**Próxima etapa:** gravar a preferência.")
        notice, state = self.say(self.NOTICE)
        self.assertNotIn("go:", notice)
        self.assertEqual(state["proxima_etapa"], "gravar a preferência.")
        self.assertIn("go: execute", self.say("go")[0])
        self.assertFalse(hook.needs_memory(self.NOTICE))

    def test_notice_before_other_text_keeps_the_usual_reading(self):
        self.answer("**Próxima etapa:** `do dev ship 605`")
        notice, state = self.say(self.NOTICE + "go, mas sem merge")
        self.assertNotIn("go:", notice)
        self.assertEqual(state.get("proxima_etapa"), "`do dev ship 605`")
        self.assertEqual(self.say(self.NOTICE + "relatório de comissão diverge")[1]["recent_memory_query"]["text"],
                         "relatório de comissão diverge")

    def test_only_closed_notices_at_the_start_are_removed(self):
        for text in ("<system-reminder>\nsem fechamento\n\ngo", "go\n" + self.NOTICE.strip(), "go", ""):
            self.assertEqual(hook.own_prompt(text), text)


if __name__ == "__main__":
    unittest.main()
