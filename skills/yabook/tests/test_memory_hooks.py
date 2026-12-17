import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold


class HooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, YABOOK_CONFIG=self.tmp.name + "/config.json", YABOOK_STATE=self.tmp.name + "/sessions",
                              YABOOK_QUEUE=self.tmp.name + "/queue")
        self.env.start(); self.addCleanup(self.env.stop)
        self.head = "c1"
        self.git = patch.object(hook, "git", side_effect=lambda cwd, *args: "main" if args == ("branch", "--show-current")
                                else self.head if args == ("rev-parse", "HEAD") else "")
        self.git.start(); self.addCleanup(self.git.stop)
        self.event = dict(session_id="session1", cwd=self.tmp.name)

    def test_correction_retrieves_the_original_prompt_and_error_preference(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        preference = dict(id="pref-yabook-erros-ajuste-skill", content="Investigue a causa e previna a repetição.")
        result = dict(knowledge=[], topics=[], already_delivered=0)
        with patch.object(hook.Vault, "entries", return_value=[preference]), patch(
                "memory_runtime.retrieval.retrieve", return_value=result) as retrieve:
            response = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="você errou"))
        self.assertEqual(retrieve.call_args.args[1], "você errou")
        context = response["hookSpecificOutput"]["additionalContext"]
        self.assertIn(preference["content"], context)
        self.assertIn("onde mudar e o que mudar", context)

    def test_pending_learn_reports_proposal_without_claiming_update(self):
        result = dict(status="pending_review", proposal="P-a12")
        command = {"command": "python3 scripts/yabook_memory.py --root /m learn --input x.json"}
        with patch.object(hook, "apply_learning_queue"):
            response = hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash",
                                     tool_input=command, tool_response={"stdout": json.dumps(result)}))
        context = response["hookSpecificOutput"]["additionalContext"]
        self.assertIn("proposta P-a12 pendente", context)
        self.assertNotIn("aprendizado aplicado", context)

    def memory_and_tasks(self, tasks=True):
        """Configuração no formato real, gravada pelo mesmo leitor do `task init`: memory_root na raiz."""
        from memory_runtime.core import Vault
        import real_config
        memory_root = Path(self.tmp.name) / "vault"
        vault = Vault(memory_root)
        vault.bootstrap("teste")
        assessment = dict(verdict="add", reason="teste", utility="teste", application="teste",
                          evidence_status="teste")
        proposal = vault.prepare([dict(collection="records", id="kn-contexto", value=dict(
            id="kn-contexto", title="Contexto útil", content="Registro para teste", scope=["YA LABS"],
            kind="knowledge", state="confirmed", authority="explicit", activation="always",
            application="Aplicar no teste", evidence=[dict(type="test", level="automated", ref="teste")]))],
            assessment, "teste")
        vault.apply(proposal["id"], proposal["approval_hash"])
        data_root = Path(self.tmp.name) / "tasks" if tasks else None
        if tasks:
            scaffold(data_root)
        full = real_config.write(hook.config_path(), memory_root=memory_root, tasks_root=data_root,
                                 learning=dict(mode="automatic"))
        self.assertNotIn("memory_root", hook.config().get("tasks", {}))
        return TaskStore(full["tasks"]["root"]) if tasks else None

    def used_memory_turn(self):
        injected = dict(knowledge=[dict(id="kn-contexto", revision=1, title="Contexto útil",
                                        content="Registro para teste")], topics=[], already_delivered=0)
        with patch("memory_runtime.retrieval.retrieve", return_value=injected):
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="como ajustar o contexto útil?"))
        with patch.object(hook, "publish_automatic"), patch.object(hook, "apply_learning_queue"), \
                patch("tasks_runtime.sync_worker.schedule"):
            hook.run(dict(self.event, hook_event_name="Stop", last_assistant_message="Segui kn-contexto."))
        stats = (Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in stats if '"MemoriaUso"' in line or '"MemoriaVinculo"' in line]

    def test_used_memory_is_linked_to_the_session_task(self):
        store = self.memory_and_tasks()
        tasks = Tasks(store, dict(machine="casa"))
        chosen = tasks.add("tarefa", "Entrega desta conversa", coluna="pronto")["id"]
        other = tasks.add("tarefa", "Entrega de outra conversa", coluna="pronto")["id"]
        marker = store.root / "local" / "ativa.json"
        start = dict(self.event, hook_event_name="PostToolUse", tool_name="Bash",
                     tool_input={"command": "python3 yabook_tasks.py start " + chosen},
                     tool_response={"stdout": json.dumps(tasks.start(chosen, marker))})
        hook.run(start)
        tasks.start(other, marker)  # outra conversa da máquina iniciou depois
        rows = self.used_memory_turn()
        self.assertEqual(store.get(chosen)["data"].get("memorias"), ["kn-contexto"])
        self.assertFalse(store.get(other)["data"].get("memorias"))
        self.assertEqual([(row["event"], row.get("vinculados")) for row in rows], [("MemoriaUso", 1)])

    def test_memory_use_without_tasks_does_not_load_tasks_code(self):
        self.memory_and_tasks(tasks=False)
        blocked = {name: None for name in ("tasks_runtime", "tasks_runtime.capture", "tasks_runtime.memory_links")}
        with patch.dict(sys.modules, blocked):
            self.assertEqual(hook.link_used_memories({"kn-contexto": "citado"}, [dict(id="kn-contexto")], "s"), 0)
        rows = self.used_memory_turn()
        self.assertEqual([(row["event"], row.get("vinculados")) for row in rows], [("MemoriaUso", 0)])

    def test_start_resets_session_state(self):
        hook.run(dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                      last_assistant_message="Pronto.\n\nPróxima etapa: rodar os testes."))
        result = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        self.assertIn("YABook ativo", result["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("proxima_etapa", hook.read_json(hook.state_path(self.event)))
    def test_short_query_retries_with_recent_session_subject(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        subject = "qual é o script para reservar fontes no Banco de Fontes?"
        short = "entra também, pode reservar os dois"
        empty = {"knowledge": [], "topics": [], "already_delivered": 0}
        match = {**empty, "knowledge": [{"id": "reserva", "revision": 1}]}
        with patch("memory_runtime.retrieval.retrieve", side_effect=[empty, empty, match, empty]) as retrieve:
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=subject))
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=short))
            hook.run(dict(self.event, session_id="other", hook_event_name="UserPromptSubmit", prompt=short))
        self.assertEqual([call.args[1] for call in retrieve.call_args_list],
                         [subject, short, short + "\n" + subject, short])
        context = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("reserva", context)
        self.assertNotIn("Pistas fracas", context)

    def test_stats_record_host_result_and_failure_reason(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        stats = Path(self.tmp.name) / "hook-stats.jsonl"
        with patch("memory_runtime.retrieval.retrieve", side_effect=ValueError("Transação interrompida")):
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="checklist do supervisor não chega"))
        rows = [json.loads(line) for line in stats.read_text(encoding="utf-8").splitlines()]
        failure = next(r for r in rows if r["event"] == "UserPromptSubmit")
        self.assertEqual((failure["result"], failure["error"]), ("erro", "ValueError: Transação interrompida"))
        self.assertIn(failure["host"], ("claude", "codex", "unknown"))
        self.assertNotIn("supervisor", stats.read_text(encoding="utf-8"))  # o texto do prompt não vai para o log

    def test_quoted_command_is_not_a_command(self):
        self.assertEqual(hook.yabook_commands('```\n$yabook mode: auto\n```'), [])
    def test_selected_skill_and_chain_register_auto_and_commit(self):
        selected = "[$yabook:yabook](/home/user/.codex/plugins/yabook/skills/yabook/SKILL.md)"
        self.assertEqual(hook.yabook_commands(selected + " mode: auto & do commit"), ["mode: auto", "do commit"])
    def test_chains_are_processed_in_order(self):
        self.assertEqual(hook.yabook_commands("$yabook mode: auto & mode: work & do commit"),
                         ["mode: auto", "mode: work", "do commit"])
        self.assertEqual(hook.yabook_commands("/yabook:yabook mode: auto & /yabook do commit"), ["mode: auto", "do commit"])
    def test_command_aliases_and_selected_skill_paths(self):
        for prefix in ("$yabook", "$yabook:yabook", "/yabook", "/yabook:yabook",
                       "[$yabook](/path/SKILL.md)", "[$yabook:yabook](</path with spaces/SKILL.md>)"):
            with self.subTest(prefix=prefix):
                self.assertEqual(hook.yabook_commands(prefix + " do commit"), ["do commit"])
    def test_commit_followed_by_mode_auto_without_colon(self):
        for mode in ("mode auto", "mode: auto", "mode:auto"):
            with self.subTest(mode=mode):
                commands = hook.yabook_commands("[$yabook:yabook](/path/SKILL.md) do commit & " + mode)
                self.assertEqual([hook.command_name(command) for command in commands], ["do commit", "mode auto"])
    def test_selected_skill_examples_and_open_fences_are_not_commands(self):
        selected="[$yabook:yabook](/path/SKILL.md) mode: auto & do commit"
        for text in ("> "+selected, "```text\n"+selected+"\n```", "~~~\n"+selected+"\n~~~",
                     "```\n"+selected, "    "+selected, "\t"+selected, "`"+selected+"`",
                     "Exemplo: "+selected, "[outra-skill](/path/SKILL.md) do commit", "$yabook:outra do commit"):
            with self.subTest(text=text):
                self.assertEqual(hook.yabook_commands(text), [])
    def test_ampersands_inside_goal_are_not_commands(self):
        for goal in ('"revisar & do push"', "'revisar & do push'", "`revisar & do push`", r"revisar \& do push"):
            self.assertEqual(hook.yabook_commands("$yabook mode: auto "+goal), ["mode: auto "+goal])
    def commit(self, head):
        call = dict(self.event, tool_name="Bash", tool_input={"command": "rtk git commit -m 'fix: x'"})
        hook.run(dict(call, hook_event_name="PreToolUse"))
        self.head = head
        hook.run(dict(call, hook_event_name="PostToolUse"))

    def test_stop_does_not_loop(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"checkpoint": "hook"}})
        hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        hook.run(dict(self.event,hook_event_name="PostToolUse",tool_name="Edit"))
        event = dict(self.event,hook_event_name="Stop",stop_hook_active=False,
                     last_assistant_message="Feito.\n\nPróxima etapa: fluxo concluído.")
        self.commit("c2")
        self.assertEqual(hook.run(event)["decision"],"block")
        self.assertEqual(hook.run(event),{})

    def test_git_state_injected_only_when_changed_and_stats_recorded(self):
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "ls"})
        self.git.stop()
        status = {"value": ""}
        with patch.object(hook, "git", side_effect=lambda cwd, *args: "feature" if args == ("branch", "--show-current")
                          else status["value"] if args == ("status", "--short") else ""):
            self.assertIn("additionalContext", hook.run(event)["hookSpecificOutput"])
            self.assertEqual(hook.run(event), {})
            status["value"] = " M app.js"
            self.assertIn("app.js", hook.run(event)["hookSpecificOutput"]["additionalContext"])
            hook.run(dict(self.event, hook_event_name="SessionStart", source="compact"))
            self.assertIn("additionalContext", hook.run(event)["hookSpecificOutput"])
        self.git.start()
        stats = (Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(any('"PreToolUse"' in line for line in stats))

    def test_short_continuation_skips_memory_lookup(self):
        self.assertFalse(hook.needs_memory("pode implementar"))
        self.assertFalse(hook.needs_memory("certo, prossiga"))
        self.assertTrue(hook.needs_memory("o checklist não chega no supervisor"))

    def test_internal_error_never_blocks(self):
        import io
        with patch.object(hook, "run", side_effect=FileNotFoundError("x")), patch("sys.stderr", io.StringIO()):
            for name in ("UserPromptSubmit", "SessionStart", "Stop", "PreToolUse"):
                event = io.StringIO(json.dumps(dict(self.event, hook_event_name=name)))
                self.assertEqual(hook.main([], event), 0, name)
            self.assertEqual(hook.main([], io.StringIO("não é json")), 0)
    def test_commands_are_read_by_intent_not_spelling(self):
        def names(text):
            return [hook.command_name(command) for command in hook.yabook_commands(text)]
        for text in ("yabook mode auto.", "yabook mode auto;", "yabook mode autop", "/yabook:yabook Modo automático",
                     "$yabook auto, implemente", "ok, $yabook mode auto e segue"):
            self.assertEqual(names(text), ["mode auto"], text)
        self.assertEqual(names("yabook mode auto & dev"), ["mode auto", "dev"])
        self.assertEqual(hook.intended_mode("mode: auto - faça x"), ("auto", "faça x"))
        for text in ("veja: yabook mode auto", "use `/yabook:yabook mode auto` depois", "veja em a/yabook mode auto"):
            self.assertEqual(names(text), [], text)
    def test_automatic_checkpoint_once_and_unconfigured_skips(self):
        event = dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                     last_assistant_message="Feito.\n\nPróxima etapa: fluxo concluído.")
        hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Edit"))
        self.commit("c2")
        self.assertEqual(hook.run(event), {})
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"mode": "automatic", "checkpoint": "hook"}})
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Edit"))
        self.commit("c3")
        self.assertIn("Não peça do memory", hook.run(event)["reason"])
        self.assertEqual(hook.run(event), {})

    def test_checkpoint_requires_consolidated_delivery(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"mode": "automatic", "checkpoint": "hook"}})
        hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        event = dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                     last_assistant_message="Feito.\n\nPróxima etapa: fluxo concluído.")
        for _ in range(3):
            hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Edit"))
            self.assertEqual(hook.run(event), {})
        # HEAD movido por outro agente no mesmo checkout não é entrega desta sessão.
        self.head = "c2"
        self.assertEqual(hook.run(event), {})
        self.commit("c3")
        self.assertEqual(hook.run(event)["decision"], "block")
        self.assertEqual(hook.run(event), {})

    def test_checkpoint_ignores_patch_text_failed_commit_learned_turn_and_agent_mode(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"mode": "automatic", "checkpoint": "hook"}})
        hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        stop = dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                     last_assistant_message="Feito.\n\nPróxima etapa: fluxo concluído.")
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="apply_patch",
                      tool_input={"command": "+ rtk git commit -m 'exemplo em teste'"}))
        self.head = "c2"
        self.assertEqual(hook.run(stop), {})  # texto de patch não é commit
        hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "git commit -m x"}))
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": "git commit -m x"}))
        self.assertEqual(hook.run(stop), {})  # HEAD inalterado: commit falhou ou foi bloqueado
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="continue"))
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Edit"))
        self.commit("c3")
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash",
                      tool_input={"command": "python3 scripts/yabook_memory.py --root /m learn --input x.json"},
                      tool_response={"stdout": json.dumps({"status": "memory_updated"})}))
        self.assertEqual(hook.run(stop), {})  # learn já chamado no turno
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"mode": "automatic"}})
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="continue"))
        hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Edit"))
        self.commit("c4")
        self.assertEqual(hook.run(stop), {})  # padrão agent: sem pedido

    def test_checkpoint_without_git_uses_configured_edit_commands_and_cooldown(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {
            "mode": "automatic", "checkpoint": "hook", "edit_commands": ["edita.py"]}})
        self.head = ""  # workspace sem Git, como um controle de fontes próprio
        hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        stop = dict(self.event, hook_event_name="Stop", stop_hook_active=False,
                     last_assistant_message="Feito.\n\nPróxima etapa: fluxo concluído.")
        bash = lambda command: hook.run(dict(self.event, hook_event_name="PostToolUse", tool_name="Bash",
                                             tool_input={"command": command}))
        bash("ls backup/")
        self.assertEqual(hook.run(stop), {})  # sem edição, sem pedido
        bash("python3 ~/.claude/edita.py wad821c03.p --anchor x")
        self.assertEqual(hook.run(stop)["decision"], "block")
        bash("python3 ~/.claude/edita.py wad821c04.p --anchor y")
        self.assertEqual(hook.run(stop), {})  # dentro do intervalo
        with patch.object(hook.time, "time", return_value=hook.time.time() + 31 * 60):
            self.assertEqual(hook.run(stop)["decision"], "block")

    def test_memory_failure_degrades(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        import sqlite3
        with patch("memory_runtime.retrieval.retrieve", side_effect=sqlite3.OperationalError("locked")), \
             patch("memory_runtime.views.session_context", side_effect=sqlite3.OperationalError("locked")):
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="checklist do supervisor"))
            self.assertIn("indisponível", result["hookSpecificOutput"]["additionalContext"])
            result = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
            self.assertIn("indisponível", result["hookSpecificOutput"]["additionalContext"])


if __name__ == "__main__": unittest.main()
