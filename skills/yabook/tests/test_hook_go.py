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
        return result["hookSpecificOutput"]["additionalContext"], hook.read_json(hook.state_path(self.event))

    def typed(self, prompt):
        return hook.prompt_grant(prompt, {}, self.tmp.name)

    def test_host_recognizes_windows_codex_plugin_path_before_compatibility_alias(self):
        location = r"C:\Users\agent\.codex\plugins\yabook\skills\yabook\scripts\yabook_hook.py"
        with patch.object(hook, "__file__", location), patch.dict(
                os.environ, {"CODEX_HOME": "", "CLAUDECODE": "", "CLAUDE_PLUGIN_ROOT": "plugin-root"}):
            self.assertEqual(hook.host(), "codex")

    def test_next_step_is_the_last_one_in_the_answer(self):
        text = "Feito.\n\n**Próxima etapa:** antiga\n\nMais texto.\n\n**Próxima etapa:** `do dev ship 605`\n"
        self.assertEqual(hook.next_step(text), "`do dev ship 605`")
        self.assertEqual(hook.next_step("Próxima etapa\n\nimplementar a #12 com `do dev ship 12`."),
                         "implementar a #12 com `do dev ship 12`.")
        self.assertIsNone(hook.next_step("Sem etapa."))

    def test_go_on_natural_execution_step_is_not_downgraded_to_preview(self):
        # #652: o comando citado sem `do` é referência; o pedido de execução da etapa vale.
        self.answer("Feito.\n\n**Próxima etapa:** abrir a issue com as cinco correções e entregar pelo `dev ship`.")
        _, state = self.say("go")
        self.assertFalse(state.get("read_only"))
        self.assertNotIn("dev ship", state.get("previews", []))
        self.answer("Pronto.\n\n**Próxima etapa:** revisar com `dev ship 12`.")
        self.assertIn("dev ship", self.say("go")[1].get("previews", []))

    def test_denial_asks_the_agent_to_check_its_own_cause(self):
        self.assertIn("se a causa é sua", hook.deny("YABook: bloqueado.")["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertFalse(hook.preview_write("mcp__ccd_turn__update_plan", [], ""))

    def test_flow_done_with_open_epic_children_warns_once_on_next_turn(self):
        # #662: "fluxo concluído" com filhas do épico em aberto vira aviso no turno seguinte, sem travar.
        from tasks_runtime import capture
        from tasks_runtime.commands import Tasks
        from tasks_runtime.store import TaskStore, scaffold
        from test_tasks_store import GIT_ENV
        root = Path(self.tmp.name) / "tasks"
        with patch.dict(os.environ, GIT_ENV):
            scaffold(root)
            store = TaskStore(root)
            tasks = Tasks(store, dict(machine="casa"))
            epic = tasks.add("issue", "Medir efeito", nivel="epico")["id"]
            done = tasks.add("issue", "Feita", pai=epic, nivel="historia", issue=["org/app#1"])["id"]
            tasks.add("issue", "Pendente", pai=epic, nivel="historia", issue=["org/app#2"])
        with patch.object(hook, "tasks_store", return_value=(store, {})), \
                patch.object(capture, "active", return_value=done):
            self.answer("Memória atualizada.\n\n**Próxima etapa:** fluxo concluído.")
            notice = self.say("como assim?")[0]
            self.assertIn("filhas em aberto", notice)
            self.assertIn("(app#2)", notice)
            self.assertNotIn("filhas em aberto", self.say("ok")[0])
            self.answer("Pronto.\n\n**Próxima etapa:** `do dev ship #2`.")
            self.assertNotIn("filhas em aberto", self.say("go")[0])

    def test_flow_done_reminds_retro_when_trigger_is_met(self):
        # #701: sem filhas pendentes, o "fluxo concluído" lembra a retro quando o gatilho bate.
        from tasks_runtime import reviews
        state = dict(ultima="2026-12-12-retro", entregas=68, dias=3, minimo_entregas=50, minimo_dias=3, pronta=True)
        with patch.object(hook, "pending_children", return_value=""), \
                patch.object(hook, "tasks_store", return_value=(object(), {})), \
                patch.object(reviews, "trigger", return_value=state):
            self.answer("Pronto.\n\n**Próxima etapa:** fluxo concluído.")
            self.assertIn("retro pronta para rodar", self.say("ok")[0])
            with patch.object(reviews, "trigger", return_value=dict(state, pronta=False)):
                self.answer("Pronto.\n\n**Próxima etapa:** fluxo concluído.")
                self.assertNotIn("retro pronta", self.say("ok")[0])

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

    def test_go_grants_like_the_typed_command_and_only_once(self):
        self.answer("Issue aberta.\n\n**Próxima etapa:** implementar e entregar a #605 com `do dev ship 605`.")
        notice, state = self.say("go")
        self.assertIn("go: execute exatamente", notice)
        self.assertIn("do dev ship 605", notice)
        typed = self.typed("$yabook do dev ship 605")
        self.assertEqual((state.get("grant"), state.get("git_actions")), (typed.get("grant"), typed.get("git_actions")))
        self.assertIsNotNone(state.get("grant"))
        notice, state = self.say("Go!")  # já usado: não repete a etapa nem amplia o objetivo
        self.assertIn("não há Próxima etapa executável", notice)
        self.assertIsNone(state.get("grant"))

    def test_go_on_delivery_step_runs_it(self):
        # #689: a etapa nomeia o merge, mesmo sem começar por um verbo reconhecido.
        for step in ("fazer o squash do #688 e sincronizar o plugin.", "entregar a #599."):
            self.answer("Pronto.\n\n**Próxima etapa:** " + step)
            notice, state = self.say("go")
            self.assertIn("go: execute", notice, step)
            self.assertFalse(state["read_only"], step)

    def test_go_integrates_pr_from_isolated_checkout(self):
        checkout = str(Path(self.tmp.name) / "checkout")
        self.answer("**Próxima etapa** · Integrar o PR #711 e sincronizar o plugin para aplicar a correção.")
        self.say("go")
        call = dict(self.event, hook_event_name="PreToolUse", cwd=checkout, tool_name="exec_command",
                    tool_input={"cmd": "git merge origin/main && gh pr merge 711 --squash"})
        self.assertNotEqual(hook.run(call).get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

    def test_go_recovers_last_step_when_prompt_workspace_changed(self):
        self.answer("**Próxima etapa** · Integrar o PR #711 e sincronizar o plugin para aplicar a correção.")
        self.event["cwd"] = str(Path(self.tmp.name) / "checkout")
        self.assertIn("go: execute", self.say("go")[0])

    def test_natural_step_becomes_the_request(self):
        self.answer("**Próxima etapa:** corrigir o teste quebrado do quadro.")
        notice, state = self.say("go")
        self.assertIn("corrigir o teste quebrado", notice)
        self.assertEqual(state["grant"]["kind"], "context")

    def test_go_grants_the_step_whatever_its_verb(self):
        # #775: a lista de verbos vale para mensagem livre; o `go` aprova a etapa inteira.
        for step in ("gravar a preferência na memória.", "remover o trecho do `CLAUDE.md`.", "registrar a tarefa.",
                     "rodar os testes.", "instalar o plugin.", "sua confirmação para aplicar a proposta."):
            with self.subTest(step=step):
                self.assertIsNone(self.typed(step).get("grant"))
                self.answer("Pronto.\n\n**Próxima etapa:** " + step)
                self.assertEqual(self.say("go")[1]["grant"]["kind"], "context")
                self.assertIsNone(self.say("e o outro arquivo?")[1].get("grant"))

    def test_go_allows_memory_write_only_in_its_turn(self):
        root = Path(self.tmp.name, "vault").as_posix()
        hook.write_json(hook.config_path(), {"memory_root": root})
        proposal = patch.object(hook.Vault, "proposal", return_value=dict(id="P-1a", approval_hash="abc"))
        proposal.start(); self.addCleanup(proposal.stop)

        def decision(approval="abc"):
            command = "python3 yabook_memory.py --root '%s' apply P-1a --approval-hash %s" % (root, approval)
            call = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command})
            return hook.run(call).get("hookSpecificOutput", {}).get("permissionDecision")
        self.answer("Pronto.\n\n**Próxima etapa:** gravar a proposta `P-1a` na memória YABook.")
        self.assertEqual(decision(), "deny")
        self.say("go")
        self.assertNotEqual(decision(), "deny")
        self.assertEqual(decision("outro"), "deny")  # a conferência de ID e hash continua
        self.say("obrigado")
        self.assertEqual(decision(), "deny")

    def test_go_keeps_the_safety_net(self):
        self.answer("Pronto.\n\n**Próxima etapa:** remover os arquivos soltos.")
        self.say("go")
        call = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
                    tool_input={"command": "git push --force origin main"})
        self.assertEqual(hook.run(call)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_person_step_or_finished_flow_grants_nothing(self):
        for step in ("decidir em qual tarefa lançar as horas.", "escolher entre as duas opções.",
                     "aguardar o retorno do QA.", "fluxo concluído; reinicie a sessão."):
            self.answer("Pronto.\n\n**Próxima etapa:** " + step)
            notice, state = self.say("go")
            self.assertIn("não há Próxima etapa executável", notice)
            self.assertIsNone(state.get("grant"))

    def test_answer_without_step_clears_the_previous_one(self):
        self.answer("**Próxima etapa:** `do dev ship 605`")
        self.answer("Só uma explicação, sem etapa.")
        notice, state = self.say("go")
        self.assertIn("não há Próxima etapa executável", notice)
        self.assertIsNone(state.get("grant"))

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
                notice, state = self.say(notices + "go")
                self.assertIn("go: execute", notice)
                self.assertEqual(state["grant"]["request"], "gravar a preferência.")
                self.assertEqual(state["git_actions"]["actions"], [])  # o comando citado no aviso não vale

    def test_go_after_host_notice_survives_project_change(self):
        self.answer("**Próxima etapa:** gravar a preferência.")
        other = tempfile.TemporaryDirectory(); self.addCleanup(other.cleanup)
        self.event["cwd"] = other.name
        self.assertIn("go: execute", self.say(self.NOTICE + "go")[0])

    def test_notice_alone_neither_grants_nor_ends_the_turn(self):
        self.answer("**Próxima etapa:** gravar a preferência.")
        notice, state = self.say(self.NOTICE)
        self.assertNotIn("go:", notice)
        self.assertIsNone(state.get("grant"))
        self.assertFalse(state.get("git_actions", {}).get("actions"))
        self.assertEqual(state["proxima_etapa"], "gravar a preferência.")
        self.say("go")
        self.assertEqual(self.say(self.NOTICE)[1]["grant"]["kind"], "context")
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
