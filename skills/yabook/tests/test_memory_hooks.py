import json
import os
import shlex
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
        from tasks_runtime import init as task_init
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
        full = task_init.read_config(hook.config_path())
        full.update(memory_root=str(memory_root), learning=dict(mode="automatic"))
        if tasks:
            data_root = Path(self.tmp.name) / "tasks"
            scaffold(data_root)
            full["tasks"] = dict(root=str(data_root), machine="casa", policy="automatic")
        task_init.write_config(hook.config_path(), full)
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

    def test_start_resets_authorization(self):
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook mode: auto objetivo"))
        result = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
        self.assertIn("YABook ativo", result["hookSpecificOutput"]["additionalContext"])
        state = hook.read_json(hook.state_path(self.event)); self.assertFalse(state["auto"])

    def test_force_push_denied(self):
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command":"rtk git push --force"}))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_admin_grant_matches_memory_root_written_another_way(self):
        # A autorização guarda o caminho expandido, como o --root comparado no PreToolUse.
        hook.write_json(hook.config_path(), {"memory_root": os.path.join(self.tmp.name, "outra", "..")})
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook do memory sync"))
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
            tool_input={"command": "python3 yabook_memory.py --root " + shlex.quote(self.tmp.name) + " sync"}))
        self.assertNotIn("permissionDecision", result.get("hookSpecificOutput", {}))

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
        hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "git push --force"}))
        rows = [json.loads(line) for line in stats.read_text(encoding="utf-8").splitlines()]
        failure = next(r for r in rows if r["event"] == "UserPromptSubmit")
        self.assertEqual((failure["result"], failure["error"]), ("erro", "ValueError: Transação interrompida"))
        self.assertIn(failure["host"], ("claude", "codex", "unknown"))
        self.assertEqual(next(r for r in rows if r["event"] == "PreToolUse")["result"], "deny")
        self.assertNotIn("supervisor", stats.read_text(encoding="utf-8"))  # o texto do prompt não vai para o log

    def test_auto_releases_every_hook_lock(self):
        def denied(command):
            result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command}))
            return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        locked = ("gh pr merge 1 --admin", "git push origin main", "git push --force", "git clean -fd", "git stash drop")
        self.assertTrue(all(denied(c) for c in locked))
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="concordo. /yabook:yabook mode: auto pode prosseguir"))
        self.assertFalse(any(denied(c) for c in locked))
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook mode: work"))
        self.assertTrue(denied("git push origin main"))
        self.assertFalse(denied("git merge branch"))  # merge não é travado (#727)

    def test_quoted_command_is_not_grant(self):
        state = hook.prompt_grant('```\n$yabook mode: auto\n```', {}, self.tmp.name)
        self.assertFalse(state.get("auto", False))

    def test_ship_grants_merge_while_preview_and_retired_alias_do_not(self):
        self.assertNotEqual((hook.prompt_grant("$yabook do entregar", {}, self.tmp.name).get("grant") or {}).get("kind"), "merge")
        for command in ("do dev ship corrigir a issue", "do: dev ship"):
            with self.subTest(command=command):
                state = hook.prompt_grant("$yabook " + command, {}, self.tmp.name)
                self.assertEqual(state["grant"], {"kind": "merge", "root": self.tmp.name})
                self.assertFalse(state["read_only"])
        for command in ("dev ship", "dev ship revisar esta issue"):
            with self.subTest(command=command):
                state = hook.prompt_grant("$yabook " + command, {}, self.tmp.name)
                self.assertIsNone(state["grant"])
                self.assertTrue(state["read_only"])

    def test_selected_skill_and_chain_register_auto_and_commit(self):
        selected = "[$yabook:yabook](/home/user/.codex/plugins/yabook/skills/yabook/SKILL.md)"
        state = hook.prompt_grant(selected + " mode: auto & do commit", {}, self.tmp.name)
        self.assertTrue(state["auto"])
        self.assertEqual(state["goal"], "")
        self.assertEqual(state["grant"], {"kind": "commit", "root": self.tmp.name})
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=selected + " do commit"))
        for command in ("rtk git add example.md", "rtk git commit -m 'fix: exemplo'"):
            result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command":command}))
            self.assertNotEqual(result.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command":"rtk git push --force"}))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_chains_are_processed_in_order(self):
        state = hook.prompt_grant("$yabook mode: auto & mode: work & do commit", {}, self.tmp.name)
        self.assertFalse(state["auto"])
        self.assertEqual(state["grant"]["kind"], "commit")
        state = hook.prompt_grant("/yabook:yabook mode: auto & /yabook do commit", {}, self.tmp.name)
        self.assertTrue(state["auto"])
        self.assertEqual(state["grant"]["kind"], "commit")

    def test_command_aliases_and_selected_skill_paths(self):
        for prefix in ("$yabook", "$yabook:yabook", "/yabook", "/yabook:yabook",
                       "[$yabook](/path/SKILL.md)", "[$yabook:yabook](</path with spaces/SKILL.md>)"):
            with self.subTest(prefix=prefix):
                state=hook.prompt_grant(prefix+" do commit",{},self.tmp.name)
                self.assertEqual(state["grant"]["kind"],"commit")

    def test_commit_followed_by_mode_auto_without_colon(self):
        for mode in ("mode auto", "mode: auto", "mode:auto"):
            with self.subTest(mode=mode):
                state=hook.prompt_grant("[$yabook:yabook](/path/SKILL.md) do commit & "+mode,{},self.tmp.name)
                self.assertTrue(state["auto"])
                self.assertEqual(state["goal"],"")
                result=hook.inspect_call(dict(tool_name="Bash",tool_input={"command":"rtk git add example.md"}),state,self.tmp.name)
                self.assertNotEqual(result.get("hookSpecificOutput",{}).get("permissionDecision"),"deny")
                result=hook.inspect_call(dict(tool_name="Bash",tool_input={"command":"rtk git merge other"}),state,self.tmp.name)
                self.assertNotEqual(result.get("hookSpecificOutput",{}).get("permissionDecision"),"deny")  # auto libera

    def test_selected_skill_examples_and_open_fences_never_grant(self):
        selected="[$yabook:yabook](/path/SKILL.md) mode: auto & do commit"
        for text in ("> "+selected, "```text\n"+selected+"\n```", "~~~\n"+selected+"\n~~~",
                     "```\n"+selected, "    "+selected, "\t"+selected, "`"+selected+"`",
                     "Exemplo: "+selected, "[outra-skill](/path/SKILL.md) do commit", "$yabook:outra do commit"):
            with self.subTest(text=text):
                state=hook.prompt_grant(text,{},self.tmp.name)
                self.assertFalse(state.get("auto",False))
                self.assertFalse(state.get("grant"))

    def test_ampersands_inside_goal_are_not_commands(self):
        for goal in ('"revisar & do push"', "'revisar & do push'", "`revisar & do push`", r"revisar \& do push"):
            state=hook.prompt_grant("$yabook mode: auto "+goal,{},self.tmp.name)
            self.assertTrue(state["auto"])
            self.assertEqual(state["goal"],goal)
            self.assertIsNone(state["grant"])

    def test_selected_skill_memory_chain_uses_exact_administrative_grant(self):
        hook.write_json(hook.config_path(), {"memory_root":self.tmp.name})
        state=hook.prompt_grant("[$yabook:yabook](/path/SKILL.md) mode: auto & do memory sync",{},self.tmp.name)
        self.assertTrue(state["auto"])
        self.assertEqual(state["grant"]["kind"],"memory_sync")

    def commit(self, head):
        call = dict(self.event, tool_name="Bash", tool_input={"command": "rtk git commit -m 'fix: x'"})
        hook.run(dict(call, hook_event_name="PreToolUse"))
        self.head = head
        hook.run(dict(call, hook_event_name="PostToolUse"))

    def test_claude_namespace_and_stop_does_not_loop(self):
        state = hook.prompt_grant("/yabook:yabook mode: auto objetivo", {}, self.tmp.name)
        self.assertTrue(state["auto"])
        state = hook.prompt_grant("$yabook mode: work", {"auto": True}, self.tmp.name)
        self.assertFalse(state.get("auto", False))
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

    def test_protected_branch_allows_edits_outside_repository(self):
        patch_text = "*** Begin Patch\n*** Add File: /tmp/lote.json\n+{}\n*** End Patch"
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="apply_patch", tool_input={"command": patch_text})
        self.assertNotIn("permissionDecision", hook.run(event).get("hookSpecificOutput", {}))
        inside = patch_text.replace("/tmp/lote.json", "src/app.js")
        event = dict(event, tool_input={"command": inside})
        self.assertEqual(hook.run(event)["hookSpecificOutput"]["permissionDecision"], "deny")
        event = dict(event, tool_name="Write", tool_input={"file_path": "/tmp/x.json", "content": "{}"})
        self.assertNotIn("permissionDecision", hook.run(event).get("hookSpecificOutput", {}))

    def test_protected_edit_and_bypass(self):
        event = dict(self.event, hook_event_name="PreToolUse", tool_name="apply_patch", tool_input={})
        self.assertEqual(hook.run(event)["hookSpecificOutput"]["permissionDecision"], "deny")
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook bypass corrigir texto"))
        self.assertNotIn("permissionDecision", hook.run(event)["hookSpecificOutput"])

    def test_git_is_agent_judgment_with_safety_net(self):
        worktree = {"branch": "feature", "status": ""}
        self.git.stop()
        fake = patch.object(hook, "git", side_effect=lambda cwd, *args: worktree["branch"] if args == ("branch", "--show-current")
                            else worktree["status"] if args[:1] == ("status",) else "")
        fake.start(); self.addCleanup(fake.stop)
        event = self.event
        def denied(command, prompt=None):
            if prompt:
                hook.run(dict(event, hook_event_name="UserPromptSubmit", prompt=prompt))
            result = hook.run(dict(event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command}))
            return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        # Sem comando yabook: o agente decide pelo contexto.
        for command in ("cd /repo && git add x && git commit -m 'y'", "git fetch && git rebase origin/main && git push",
                        "git stash", "git reset --soft HEAD~1", "git switch -c nova", "git push -u origin feature",
                        "git merge --abort", "git merge outra", "svn commit -m x", "svn propset svn:ignore '*' nm", "svn update"):
            self.assertFalse(denied(command), command)
        # Rede de segurança: perda de trabalho, histórico reescrito e branch protegida.
        for command in ("git push --force", "git push -f origin feature", "git push origin +feature",
                        "git push --force-with-lease", "git push origin main", "git push origin HEAD:release/1.0",
                        "gh pr merge 3 --admin", "git clean -fd", "git stash drop", "svn revert file.js"):
            self.assertTrue(denied(command), command)
        worktree["status"] = "?? sujo.txt"
        self.assertTrue(denied("git switch main"))
        self.assertTrue(denied("git reset --hard"))
        self.assertFalse(denied("git switch -c leva-junto"))
        self.assertFalse(denied("git merge outra", "pode fazer o merge da outra"))
        self.assertFalse(denied("git push origin main", "$yabook do push"))
        self.assertTrue(denied("git push --force"))  # nem com pedido de push
        self.assertFalse(denied("git push --force-with-lease", "yabook mode auto"))
        self.assertFalse(denied("svn revert file.js"))

    def test_administration_is_not_a_record_identifier(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        for command, service in (("sync", "sync"), ("publish", "publish"),
                                 ("recover", "recover"), ("source add marco", "source-add")):
            hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook do memory " + command))
            result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
                tool_input={"command": "python3 yabook_memory.py --root " + shlex.quote(self.tmp.name) + " " + service}))
            self.assertNotIn("permissionDecision", result.get("hookSpecificOutput", {}))
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
            tool_input={"command": "python3 yabook_memory.py --root " + shlex.quote(self.tmp.name) + " sync"}))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")  # outro objetivo
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
            tool_input={"command": "python3 yabook_memory.py --root /outra/base sync"}))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")  # base errada continua barrada

    def test_memory_operation_is_not_a_proposal_lookup(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        proposals = Path(self.tmp.name) / ".yabook-local/proposals"
        for prompt in ("/yabook:yabook do memory clean", "$yabook do memory review", "$yabook do memory"):
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt=prompt))
            self.assertIn("Estado operacional", result["hookSpecificOutput"]["additionalContext"], prompt)
            grant = hook.read_json(hook.state_path(self.event))["grant"]
            self.assertEqual((grant["kind"], grant["proposal"]), ("memory", None), prompt)
        proposals.mkdir(parents=True)
        for name in ("P-aaaa", "P-bbbb"):
            hook.write_json(proposals / (name + ".json"), {"id": name})
        state = hook.prompt_grant("$yabook do memory", {}, "/r")  # pendências ambíguas não quebram o prompt
        self.assertIsNone(state["grant"]["proposal"])
        with patch.object(hook.Vault, "proposal", return_value={"id": "P-abc123", "approval_hash": "h"}) as found:
            state = hook.prompt_grant("$yabook do memory P-abc123", {}, "/r")
        found.assert_called_once_with("P-abc123")
        self.assertEqual((state["grant"]["proposal"], state["grant"]["approval_hash"]), ("P-abc123", "h"))

    def test_internal_error_only_fails_closed_for_tools(self):
        import io
        with patch.object(hook, "run", side_effect=FileNotFoundError("x")), patch("sys.stderr", io.StringIO()):
            for name, code in (("UserPromptSubmit", 0), ("SessionStart", 0), ("Stop", 0), ("PreToolUse", 2)):
                event = io.StringIO(json.dumps(dict(self.event, hook_event_name=name)))
                self.assertEqual(hook.main([], event), code, name)
            self.assertEqual(hook.main([], io.StringIO("não é json")), 2)

    def test_commands_are_read_by_intent_not_spelling(self):
        for text in ("yabook mode auto.", "yabook mode auto;", "yabook mode autop", "/yabook:yabook Modo automático",
                     "$yabook auto, implemente"):
            self.assertTrue(hook.prompt_grant(text, {}, "/r").get("auto"), text)
        state = hook.prompt_grant("yabook mode auto & dev", {}, "/r")
        self.assertEqual((state["auto"], state["grant"]["kind"]), (True, "dev"))
        self.assertEqual(hook.prompt_grant("$yabook mode: auto - faça x", {}, "/r")["goal"], "faça x")
        self.assertFalse(hook.prompt_grant("$yabook mode work", {"auto": True}, "/r")["auto"])
        self.assertEqual(hook.prompt_grant("$yabook do comit.", {}, "/r")["grant"]["kind"], "commit")
        self.assertEqual(hook.prompt_grant("$yabook do: PR;", {}, "/r")["grant"]["kind"], "pr")
        self.assertNotIn("auto", hook.prompt_grant("veja: yabook mode auto", {}, "/r"))
        self.assertTrue(hook.prompt_grant("ok, $yabook mode auto e segue", {}, "/r")["auto"])
        self.assertNotIn("auto", hook.prompt_grant("use `/yabook:yabook mode auto` depois", {}, "/r"))
        self.assertNotIn("auto", hook.prompt_grant("veja em a/yabook mode auto", {}, "/r"))

    def test_first_initialization_without_existing_configuration(self):
        plan = Path(self.tmp.name) / "plan.json"
        hook.write_json(plan, {"root": self.tmp.name})
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook do memory init"))
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={
            "command": "python3 yabook_memory.py --root " + shlex.quote(self.tmp.name) + " init-apply --plan " + shlex.quote(str(plan))}))
        self.assertNotIn("permissionDecision", result.get("hookSpecificOutput", {}))

    def test_memory_guard_expands_home(self):
        hook.write_json(hook.config_path(), {"memory_root": str(Path.home() / ".yabook-teste-base")})
        result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
                               tool_input={"command": "python3 yabook_memory.py --root ~/.yabook-teste-base learn --input x.json --actor a"}))
        self.assertNotIn("permissionDecision", result.get("hookSpecificOutput", {}))

    def test_learning_accepts_workspace_outside_session_project(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        with tempfile.TemporaryDirectory() as workspace:
            for action in ("learn --input x.json", "learn-triggers --id R --phrase x"):
                with self.subTest(action=action):
                    command = ("python3 yabook_memory.py --root " + shlex.quote(self.tmp.name)
                               + " " + action + " --actor a --workspace " + shlex.quote(workspace))
                    result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
                                           tool_input={"command": command}))
                    self.assertNotIn("permissionDecision", result.get("hookSpecificOutput", {}))

    def test_learn_triggers_is_limited_to_configured_base(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        def inspect(command):
            return hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command}))
        ok = inspect("python3 yabook_memory.py --root " + shlex.quote(self.tmp.name) + " learn-triggers --id R --phrase x --actor a")
        self.assertNotIn("permissionDecision", ok.get("hookSpecificOutput", {}))
        other = inspect("python3 yabook_memory.py --root /outra learn-triggers --id R --phrase x --actor a")
        self.assertEqual(other["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_learning_without_grant_and_policy_requires_grant(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name, "learning": {"mode": "automatic"}})
        def inspect(command):
            return hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash",
                                 tool_input={"command": "python3 yabook_memory.py --root " + shlex.quote(self.tmp.name) + " " + command}))
        self.assertNotIn("permissionDecision", inspect("learn --input data.json --actor demo").get("hookSpecificOutput", {}))
        self.assertEqual(inspect("apply P-example --approval-hash hash")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(inspect("learning-policy --mode automatic")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(inspect("learn --config /other/config.json --input data.json --actor demo")["hookSpecificOutput"]["permissionDecision"], "deny")
        hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="$yabook do memory policy manual"))
        self.assertNotIn("permissionDecision", inspect("learning-policy --mode manual").get("hookSpecificOutput", {}))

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

    def test_memory_failure_degrades_but_authorization_still_denies(self):
        hook.write_json(hook.config_path(), {"memory_root": self.tmp.name})
        import sqlite3
        with patch("memory_runtime.retrieval.retrieve", side_effect=sqlite3.OperationalError("locked")), \
             patch("memory_runtime.views.session_context", side_effect=sqlite3.OperationalError("locked")):
            result = hook.run(dict(self.event, hook_event_name="UserPromptSubmit", prompt="checklist do supervisor"))
            self.assertIn("indisponível", result["hookSpecificOutput"]["additionalContext"])
            result = hook.run(dict(self.event, hook_event_name="SessionStart", source="startup"))
            self.assertIn("indisponível", result["hookSpecificOutput"]["additionalContext"])
            result = hook.run(dict(self.event, hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "git push"}))
            self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__": unittest.main()
