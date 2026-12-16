"""Prévia, execução e isolamento de autorização no protocolo de hooks."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime.core import Vault


class CommandAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.memory = self.root / "memory"
        self.vault = Vault(self.memory)
        self.vault.bootstrap("test")
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.root / "config.json"),
                         YABOOK_STATE=str(self.root / "sessions"))
        env.start(); self.addCleanup(env.stop)
        hook.write_json(hook.config_path(), {"memory_root": str(self.memory), "learning": {"mode": "automatic"}})
        fake_git = patch.object(hook, "git", return_value="feature")
        fake_git.start(); self.addCleanup(fake_git.stop)

    def state(self, prompt, previous=None):
        return hook.prompt_grant(prompt, previous or {}, str(self.root))

    def denied(self, state, command="", name="Bash", args=None):
        result = hook.inspect_call({"tool_name": name, "tool_input": args or {"command": command}},
                                   state, str(self.root))
        return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"

    def memory_call(self, service):
        # O hook lê o comando como o Bash: caminho do Windows sem aspas perderia as barras invertidas.
        return f"python3 -B yabook_memory.py --root {shlex.quote(str(self.memory))} {service}"

    def test_resume_with_direct_development_request_uses_dev_grant(self):
        state = self.state("/yabook:yabook resume contexto e desenvolva os outros ajustes")
        self.assertFalse(state["read_only"])
        self.assertEqual(state["grant"]["kind"], "dev")
        self.assertFalse(self.denied(state, name="Write", args={"file_path": str(self.root / "app.py")}))
        self.assertFalse(self.denied(state, "git merge feature"))  # merge não é travado (#727)
        for prompt in ("$yabook resume contexto", '$yabook resume "contexto e desenvolva os outros ajustes"',
                       "$yabook resume contexto e explique como desenvolver"):
            self.assertTrue(self.state(prompt)["read_only"], prompt)

    def test_learn_missing_root_explains_workspace_distinction(self):
        result = hook.inspect_call(
            {"tool_name": "Bash", "tool_input": {"command": "python3 yabook_memory.py learn --workspace /tmp"}},
            {}, str(self.root),
        )
        output = result["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn("--workspace identifica o projeto e não substitui --root", output["permissionDecisionReason"])

    def test_preview_overrides_auto_and_discards_old_grant(self):
        old = self.state("$yabook mode auto & do memory clean")
        for prefix in ("yabook", "$yabook", "/yabook:yabook", "[$yabook:yabook](/path/SKILL.md)"):
            state = self.state(prefix + " memory clean", dict(old))
            self.assertTrue(state["read_only"])
            self.assertIsNone(state["grant"])
            for operation in ("prepare --input x", "apply P-x --approval-hash x", "clean-done --batches 0",
                              "publish", "learn --input x --actor codex", "clean-check --save-before"):
                self.assertTrue(self.denied(state, self.memory_call(operation)), operation)
            self.assertFalse(self.denied(state, self.memory_call("clean-check")))

    def test_preview_blocks_edits_git_issues_tasks_and_graphql_mutations(self):
        state = self.state("$yabook issue")
        for command in ("git add x", "git commit -m x", "gh issue create --title x",
                        "gh api graphql -f 'query=mutation { createIssue }'",
                        "python3 yabook_tasks.py init-apply --plan x --approval-hash y",
                        "python3 yabook_tasks.py policy manual"):
            self.assertTrue(self.denied(state, command), command)
        for command in ("python3 yabook_tasks.py edit tarefa --append x", "python3 yabook_tasks.py start tarefa",
                        "python3 yabook_tasks.py ask pergunta", "python3 yabook_tasks.py log tarefa 1",
                        "python3 yabook_tasks.py horas mover --data hoje --de a --para b"):
            self.assertFalse(self.denied(state, command), command)  # manutenção de tarefas não depende de `do`
        for name in ("apply_patch", "functions.apply_patch", "mcp__codex_apps__github_create_issue"):
            self.assertTrue(self.denied(state, name=name, args={"input": "patch"}), name)
        for command in ("rtk git status", "git diff", "git branch --show-current", "rg 'apply' yabook_memory.py",
                        "rg python3 yabook_memory.py --root /other apply", self.memory_call("retrieve apply"),
                        self.memory_call("apply --help"), "python3 yabook_tasks.py search edit",
                        "gh issue view 184", "gh api graphql -f 'query={ viewer { login } }'"):
            self.assertFalse(self.denied(state, command), command)

    def test_preview_mark_does_not_stick_to_conversation_or_questions(self):
        preview = self.state("$yabook issue")
        self.assertTrue(preview["read_only"])
        for prompt in ("funcionou o pf-2, encerrado", "o que eu tenho que conferir em casa?", "encerre o 156"):
            state = self.state(prompt, dict(preview))
            self.assertFalse(state["read_only"], prompt)
            self.assertFalse(self.denied(state, "python3 yabook_tasks.py edit tarefa --append x"), prompt)
            self.assertTrue(self.denied(state, "git commit -m x") or not state.get("grant"), prompt)
        self.assertIsNone(self.state("o que falta?", self.state("pode commitar"))["grant"])  # pergunta não herda concessão

    def test_skill_selector_arguments_are_read(self):
        tagged = ("<command-message>yabook:yabook</command-message>\n<command-name>/yabook:yabook</command-name>\n"
                  "<command-args>do commit & pr & merge & sync</command-args>")
        typed = self.state("/yabook:yabook do commit & pr & merge & sync")
        for prompt in (tagged, "/yabook:yabook\ndo commit & pr & merge & sync"):
            state = self.state(prompt)
            self.assertFalse(state["read_only"], prompt)
            self.assertNotIn("help", state["previews"], prompt)
            self.assertEqual((state["grant"], state["previews"]), (typed["grant"], typed["previews"]), prompt)
            self.assertFalse(self.denied(state, "git commit -m x"), prompt)

    def test_natural_execution_is_authorized_without_do(self):
        for prompt in ("crie uma issue sobre X", "Por favor, crie uma issue", "$yabook crie uma issue",
                       "faça a faxina da memória", "pode implementar a correção"):
            state = self.state(prompt, self.state("$yabook issue"))
            self.assertFalse(state["read_only"], prompt)
            self.assertFalse(self.denied(state, "gh issue create --title x"), prompt)
        for prompt in ("como criar uma issue?", 'se eu digitar "crie uma issue"',
                       '`$yabook do issue`', '```\n$yabook do issue\n```'):
            self.assertNotEqual((self.state(prompt).get("grant") or {}).get("kind"), "context", prompt)

    def test_memory_valid_hash_does_not_replace_permission(self):
        proposal = self.vault.prepare([{"collection": "groups", "id": "G", "value": {
            "title": "Grupo", "scope": ["Demo"], "kind": "topic", "members": []}}],
            {key: "test" for key in ("reason", "utility", "application", "evidence_status")} | {"verdict": "add"}, "test")
        command = self.memory_call(f"apply {proposal['id']} --approval-hash {proposal['approval_hash']}")
        self.assertTrue(self.denied({}, command))
        self.assertTrue(self.denied(self.state("$yabook memory clean"), command))
        self.assertFalse(self.denied(self.state("$yabook do memory clean"), command))
        self.assertFalse(self.denied(self.state("aplique a proposta de memória"), command))
        self.assertTrue(self.denied(self.state("$yabook do memory policy manual"), command))

    def test_natural_request_does_not_unlock_unrelated_git_risks(self):
        state = self.state('crie uma issue sobre "merge"')
        for command in ("git push --force-with-lease origin feature", "git push origin main"):
            self.assertTrue(self.denied(state, command), command)

    def test_natural_lease_confirmation_is_scoped_to_the_worktree(self):
        push = "git push --force-with-lease origin feature"
        state = self.state("Sim, pode forçar")
        self.assertFalse(self.denied(state, push))
        for command in ("git push --force origin feature", "git push origin main"):
            self.assertTrue(self.denied(state, command), command)
        for prompt in ("Pode forçar?", '"Sim, pode forçar"', "entendi", "não pode forçar"):
            self.assertTrue(self.denied(self.state(prompt, dict(state)), push), prompt)
        # O pedido da conversa vale no repositório onde o comando roda, inclusive outro (#727).
        for target, denied in ((str(self.root), False), (str(self.root / "other"), False)):
            with patch.object(hook, "project", return_value=target):
                command = f"git -C {shlex.quote(target)} push --force-with-lease origin feature"
                self.assertEqual(self.denied(state, command), denied)

    def test_executive_chain_keeps_git_actions_and_natural_context(self):
        state = self.state("$yabook do push & faça uma issue sobre X")
        self.assertEqual(state["grant"]["kind"], "context")
        self.assertFalse(self.denied(state, "gh issue create --title x"))
        self.assertFalse(self.denied(state, "git push --force-with-lease origin feature"))
        self.assertFalse(self.denied(state, "git push origin main"))

    def test_merge_is_not_gated_but_admin_bypass_is(self):
        # #727: a integração é decidida pela skill; o hook só barra o --admin, que ignora os checks.
        for prompt in ("Commit e PR", "do dev ship#694", "abra o PR sem merge", "pode fazer o merge?"):
            state = self.state(prompt)
            for command in ('gh pr merge 618 --auto --squash --subject "chore: x (#618)"',
                            "gh -R org/repo pr merge 618 --squash", "git merge origin/main"):
                self.assertFalse(self.denied(state, command), (prompt, command))
            self.assertTrue(self.denied(state, "gh pr merge 618 --squash --admin"), prompt)
        self.assertFalse(self.denied(self.state("/yabook:yabook mode: auto"), "gh pr merge 618 --admin"))

    def test_dev_ship_authorizes_pr_merge_in_native_codex_session(self):
        # Reproduz o prefixo de skill selecionada e a sessão que persiste a concessão.
        selected = "[$yabook:yabook](C:\\Users\\yoriy\\.codex\\plugins\\cache\\yabook-local\\yabook\\0.22.2\\skills\\yabook\\SKILL.md)"
        event = dict(hook_event_name="UserPromptSubmit", session_id="dev-ship-643",
                     cwd=str(self.root), prompt=selected + " do dev ship #643")
        hook.run(event)
        state = hook.read_json(hook.state_path(event))
        self.assertEqual(state["grant"], {"kind": "merge", "root": "feature"})
        result = hook.inspect_call({"tool_name": "Bash", "tool_input": {"command": "gh pr merge 643 --squash"}},
                                   state, "feature")
        self.assertNotEqual(result.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

        # Uma pergunta subsequente limpa a concessão executiva.
        followup = dict(event, prompt="É que estamos usando auto merge, não?")
        hook.run(followup)
        state = hook.read_json(hook.state_path(event))
        self.assertIsNone(state["grant"])

        # Uma resposta automática do hook não encerra nem revoga o objetivo do turno.
        hook.run(event)
        hook.run(dict(event, prompt="<task-notification>contexto interno</task-notification>"))
        state = hook.read_json(hook.state_path(event))
        self.assertEqual(state["grant"]["kind"], "merge")
        result = hook.inspect_call({"tool_name": "Bash", "tool_input": {"command": "gh pr merge 643 --squash"}},
                                   state, "feature")
        self.assertNotEqual(result.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

    def test_dev_ship_keeps_merge_intent_when_tool_uses_isolated_checkout(self):
        prompt_dir = str(self.root / "workspace")
        checkout = str(self.root / "checkout")
        selected = "[$yabook:yabook](/home/user/.codex/plugins/cache/yabook/SKILL.md)"
        prompt = dict(hook_event_name="UserPromptSubmit", session_id="ship-checkout",
                      cwd=prompt_dir, prompt=selected + " do dev ship ")
        call = dict(hook_event_name="PreToolUse", session_id=prompt["session_id"],
                    cwd=checkout, tool_name="exec_command",
                    tool_input={"cmd": "gh pr merge 711 --squash"})
        with patch.object(hook, "project", side_effect=lambda cwd: cwd):
            hook.run(prompt)
            result = hook.run(call)
            self.assertNotEqual(result.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
            state = hook.read_json(hook.state_path(call))
            self.assertFalse(state["auto"])
            self.assertIsNone(state.get("grant"))

    def test_process_locks_are_user_only_persistent_and_user_scoped(self):
        repo, other = self.root / "repo", self.root / "other"
        for directory in (repo, other):
            subprocess.run(["git", "init", "-q", "-b", "main", str(directory)], check=True)
        real_git = lambda cwd, *args: subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True).stdout.strip()
        def event(kind, root=repo, session="scope", **fields):
            return dict(hook_event_name=kind, cwd=str(root), session_id=session, **fields)
        def denied(command, root=repo, **fields):
            result = hook.run(event("PreToolUse", root, session="fresh", tool_name="Bash",
                                    tool_input=dict(command=command), **fields))
            return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        with patch.object(hook, "git", side_effect=real_git):
            hook.run(event("UserPromptSubmit", prompt='```text\n$yabook travas off\n```'))
            self.assertFalse(hook.process_locks_off(repo))
            hook.write_json(hook.process_locks_path(), {"desligadas": [hook.process_lock_key(repo)]})
            self.assertTrue(hook.process_locks_off(repo))
            self.assertFalse(hook.process_locks_off(other))
            hook.run(event("UserPromptSubmit", self.root, prompt="$yabook travas off"))
            self.assertTrue(hook.process_locks_off(repo))
            self.assertTrue(hook.process_locks_off(other))
            with patch.object(hook, "config_path", return_value=self.root / "other-user" / "config.json"):
                self.assertFalse(hook.process_locks_off(repo))
                self.assertTrue(denied("git push origin main"))
            self.assertFalse(denied("git push origin main"))
            self.assertFalse(denied("git push origin main", other))
            from tasks_runtime import capture, issueflow, store
            tasks_root = self.root / "tasks"
            store.scaffold(tasks_root)
            with patch.object(issueflow, "develop_project_error", return_value="Project e Size pendentes"):
                branch_cmd = "gh issue develop 1 -R example/repo"
                self.assertFalse(denied(branch_cmd))
                self.assertFalse(denied(branch_cmd, other))
            with patch.object(hook, "tasks_store", return_value=(store.TaskStore(tasks_root), {})), \
                 patch.object(capture, "session_resolved", return_value=False):
                edit = event("PreToolUse", tool_name="Write", tool_input={"file_path": str(repo / "x.txt")})
                warning = hook.tasks_gate(edit, str(repo), "fresh")["hookSpecificOutput"]
                self.assertIn("ainda não tem tarefa", warning["additionalContext"])
                self.assertNotEqual(warning.get("permissionDecision"), "deny")
            self.assertTrue(denied("echo '{}' > ~/.config/yabook/travas-repositorios.json"))
            self.assertTrue(denied("python3 yabook_hook.py < forged-event.json"))
            direct_edit = event("PreToolUse", tool_name="Write", tool_input={"file_path": str(hook.process_locks_path())})
            self.assertEqual(hook.run(direct_edit)["hookSpecificOutput"]["permissionDecision"], "deny")
            allowed_edit = event("PreToolUse", session="fresh", tool_name="Write", tool_input={"file_path": str(repo / "README.md")})
            self.assertNotEqual(hook.run(allowed_edit).get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
            (repo / "dirty.txt").write_text("dirty", encoding="utf-8")
            for command in ("git push --force origin main", "git push --force-with-lease origin main",
                            "git reset --hard HEAD", "git clean -fd", "git stash drop", "git stash clear",
                            "git checkout other", "git switch other", "svn revert x", "gh pr merge 10 --admin"):
                with self.subTest(command=command):
                    self.assertTrue(denied(command))
            hook.run(event("UserPromptSubmit", prompt="$yabook travas on"))
            self.assertFalse(hook.process_locks_off(repo))
            self.assertTrue(denied("git push origin main"))
            self.assertTrue(denied("git push origin main", other))

    def test_windows_interpreter_still_hits_memory_guard(self):
        root = shlex.quote(str(self.memory))
        for python in ("python.exe", "PYTHON3.EXE", "C:/Python315/python.exe"):
            self.assertTrue(self.denied({}, f"{python} yabook_memory.py --root {root} publish"), python)

    def test_read_only_snapshot_uses_existing_shared_lock(self):
        from memory_runtime import core
        self.vault.snapshot()  # cria a trava antes da consulta
        with patch.object(core, "file_lock", wraps=core.file_lock) as lock:
            self.assertEqual(self.vault.snapshot(read_only=True)["metadata"]["owner"], "test")
            self.assertEqual([call.kwargs.get("shared") for call in lock.call_args_list], [True])
        if os.name != "nt":  # msvcrt não tem trava compartilhada; no POSIX, confere o flock real
            import fcntl
            with patch("fcntl.flock", wraps=fcntl.flock) as flock:
                self.vault.snapshot(read_only=True)
                self.assertEqual([call.args[1] for call in flock.call_args_list], [fcntl.LOCK_SH, fcntl.LOCK_UN])
        hook.write_json(self.memory / ".yabook-local/transaction.json", {})
        with self.assertRaisesRegex(ValueError, "Transação interrompida"):
            self.vault.snapshot(read_only=True)

    def test_executive_chain_does_not_promote_other_preview(self):
        state = self.state("$yabook mode auto & do issue & memory clean")
        self.assertFalse(self.denied(state, "gh issue create --title x"))
        self.assertTrue(self.denied(state, self.memory_call("publish")))
        state = self.state("$yabook memory clean & do memory clean")
        self.assertFalse(self.denied(state, self.memory_call("clean-done --batches 0")))
        state = self.state("$yabook mode auto & do issue & pr")
        self.assertTrue(self.denied(state, name="mcp__codex_apps__github_create_pull_request"))

    def test_empty_invocation_is_a_preview(self):
        for prompt in ("$yabook", "yabook ", "[$yabook:yabook](/path/SKILL.md)"):
            state = self.state(prompt, self.state("$yabook do issue"))
            self.assertTrue(state["read_only"], prompt)
            self.assertIsNone(state["grant"], prompt)

    def test_git_guard_uses_the_folder_of_the_cd_and_ignores_heredoc(self):
        """#667: a trava avalia a pasta do `cd` anterior, não a do evento, e não lê corpo de heredoc."""
        clean, dirty = self.root / "limpa", self.root / "suja"
        clean.mkdir(); dirty.mkdir()
        def fake_git(cwd, *args):
            if args[:1] == ("rev-parse",):
                return str(Path(cwd).resolve())
            if args[:2] == ("status", "--porcelain"):
                return " M x.py" if Path(cwd).resolve() in (dirty.resolve(), self.root.resolve()) else ""
            return "feature"
        clean_posix, dirty_posix = clean.as_posix(), dirty.as_posix()
        with patch.object(hook, "git", side_effect=fake_git):
            self.assertTrue(self.denied({}, "git switch outra"))  # o evento está sujo
            self.assertFalse(self.denied({}, f"cd {clean_posix} && git fetch && git switch outra"))
            self.assertFalse(self.denied({}, f"cd {clean_posix}; ls; git switch outra"))
            self.assertFalse(self.denied({}, f"cd {self.root.as_posix()} && git -C limpa switch outra"))
            self.assertTrue(self.denied({}, f"cd {clean_posix} && git -C {dirty_posix} switch outra"))
            self.assertTrue(self.denied({}, f"cd {dirty_posix}; git switch outra"))
            self.assertTrue(self.denied({}, f"cd {clean_posix}; cd ../suja; git switch outra"))
            self.assertTrue(self.denied({}, f"cd {clean_posix}; cd ausente; git reset --hard"))
            self.assertFalse(self.denied({}, 'echo "texto; git switch outra"'))
            self.assertTrue(self.denied({}, 'echo "<<EOF"\ngit switch outra'))
            (self.root / "com espaço").mkdir()
            self.assertFalse(self.denied({}, 'cd "com espaço" && git switch outra'))
            self.assertTrue(self.denied({}, f"cd {(self.root / 'inexistente').as_posix()}; git switch outra"))
            heredoc = f"cd {clean_posix} && cat > nota.md <<'EOF'\nRode git switch x depois.\nEOF\ngh issue list"
            self.assertFalse(self.denied({}, heredoc))
            self.assertTrue(self.denied({}, heredoc + f" && cd {dirty_posix} && git switch x"))
        self.assertEqual(hook.strip_heredocs("cat <<EOF\ngit switch\nEOF\nls").split(), ["cat", "<<EOF", "ls"])

    def test_dev_authorizes_issue_and_branch_preparation(self):
        state = self.state("$yabook dev", self.state("$yabook issue"))
        self.assertEqual(state["grant"]["kind"], "dev")
        self.assertFalse(self.denied(state, "gh issue create --title x"))
        self.assertFalse(self.denied(state, "git switch -c 184-ajuste"))
        self.assertFalse(self.denied(state, name="Edit", args={"file_path": "x.py"}))
        reference = (Path(__file__).resolve().parents[1] / "references/dev.md").read_text(encoding="utf-8")
        for text in ("crie-a", "sem exigir `do issue`", "sem pedir `do branch`", "Reutilize issue existente"):
            self.assertIn(text, reference)
        self.assertIn("criar commit", reference)

    def test_preview_stop_skips_background_mutations(self):
        event = {"hook_event_name": "Stop", "session_id": "preview", "cwd": str(self.root)}
        hook.write_json(hook.state_path(event), {"project": "feature", "read_only": True, "auto": True})
        with patch.object(hook, "project", return_value="feature"), \
             patch.object(hook, "apply_learning_queue") as queue, \
             patch.object(hook, "publish_automatic") as publish, \
             patch.object(hook, "tasks_capture") as tasks:
            self.assertEqual(hook.run(event), {})
            queue.assert_not_called(); publish.assert_not_called(); tasks.assert_not_called()

    def test_clean_check_cli_leaves_base_unchanged(self):
        cli = Path(__file__).resolve().parents[1] / "scripts/yabook_memory.py"
        before = {p.relative_to(self.memory): p.read_bytes() for p in self.memory.rglob("*") if p.is_file()}
        call = [sys.executable, "-B", str(cli), "--root", str(self.memory), "clean-check"]
        result = subprocess.run(call, text=True, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        json.loads(result.stdout)
        after = {p.relative_to(self.memory): p.read_bytes() for p in self.memory.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        result = subprocess.run(call + ["--save-before"], text=True, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.memory / ".yabook-local/clean-check.json").is_file())


if __name__ == "__main__":
    unittest.main()
