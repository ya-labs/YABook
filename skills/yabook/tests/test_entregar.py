"""`yabook_entregar.py`: cada etapa só acontece com a opção que a autoriza, e rodar de novo continua da pendente."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_entregar as entregar
import yabook_worktree as worktree
from tasks_runtime import issueflow, sync_worker
from test_tasks_store import GIT_ENV

GREEN = dict(name="testes", status="COMPLETED", conclusion="SUCCESS")
BROKEN = dict(name="lint", status="COMPLETED", conclusion="FAILURE", detailsUrl="https://exemplo/lint")
SLOW = dict(name="testes", status="IN_PROGRESS")


class DeliveryCase(unittest.TestCase):
    """Git real em pasta temporária, com remoto local; o `gh` e a atualização do plugin são simulados."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(os.path.realpath(tmp.name))
        self.config = self.base / "config.json"
        self.repo, self.folder = self.base / "app", self.base / "app-12"
        for item in (patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.config))),
                     patch.object(worktree, "run", side_effect=self.fake(worktree.run)),
                     patch.multiple(entregar, STEP=0, CHECKS_START=0)):
            item.start()
            self.addCleanup(item.stop)
        self.start()
        self.body = self.base / "corpo.md"
        self.body.write_text("O que mudou, com ação.\n\nCloses #12\n", encoding="utf-8")
        self.pr, self.calls, self.release, self.plugin = None, [], [], ["synchronized"]
        self.checks, self.status, self.review = [GREEN], "CLEAN", ""
        self.titles = []

    def start(self):
        origin = self.base / "github.com/org/app.git"
        self.git(self.base, "init", "-q", "--bare", "-b", "main", str(origin))
        self.git(self.base, "init", "-q", "-b", "main", str(self.repo))
        self.git(self.repo, "remote", "add", "origin", origin.as_posix())
        self.commit(self.repo, "base")
        self.git(self.repo, "worktree", "add", "-q", "-b", "12-entrega", str(self.folder))
        self.git(self.repo, "push", "-q", "origin", "main")
        self.origin, self.head = origin, self.commit(self.folder, "feat: entrega")

    def git(self, folder, *args):
        return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True,
                              encoding="utf-8").stdout.strip()

    def commit(self, folder, message):
        self.git(folder, "commit", "-q", "--allow-empty", "-m", message)
        return self.git(folder, "rev-parse", "HEAD")

    def remote(self, branch="12-entrega"):
        return self.git(self.origin, "for-each-ref", "--format=%(objectname)", "refs/heads/" + branch)

    def fake(self, original):
        def run(*args, **options):
            if args[0] == "gh":
                self.calls.append(args[1:])
                answer = self.answer(args[1:])
                return subprocess.CompletedProcess(args, *((1, "", answer) if isinstance(answer, str) and
                                                          answer.startswith("erro") else (0, answer, "")))
            if args[0] == sys.executable:
                self.calls.append(("plugin", *args[2:]))
                state = self.plugin.pop(0)
                return subprocess.CompletedProcess(args, 0, json.dumps(dict(components=dict(codex=dict(status=state)))), "")
            return original(*args, **options)
        return run

    def answer(self, args):
        if args[:2] == ("pr", "list"):
            if "merged" in args:
                return json.dumps([dict(title=title) for title in self.titles])
            if "--base" in args or not self.pr:
                return "[]"
            return json.dumps([self.seen()])
        if args[:2] == ("pr", "create"):
            self.open(args[args.index("--title") + 1])
            return "https://github.com/org/app/pull/30\n"
        if args[:2] == ("pr", "view"):
            return json.dumps(self.seen())
        if args[:2] == ("pr", "merge"):
            if "--body-file" in args:
                self.message = Path(args[args.index("--body-file") + 1]).read_bytes().decode("utf-8")
            self.pr.update(state="MERGED", mergeCommit=dict(oid="c" * 40))
            return ""
        if args[0] == "api":  # arquivo publicado no remoto
            path, _, ref = args[-1].partition("/contents/")[2].partition("?ref=")
            shown = subprocess.run(["git", "-C", str(self.origin), "show", "%s:%s" % (unquote(ref), path)],
                                   capture_output=True, text=True, encoding="utf-8")
            return "erro: Not Found (HTTP 404)" if shown.returncode else shown.stdout
        return json.dumps(self.release)

    def open(self, title="Entregar", **fields):
        self.git(self.repo, "push", "-q", "origin", "12-entrega")
        self.pr = dict(dict(number=30, title=title, url="https://github.com/org/app/pull/30", state="OPEN", isDraft=False,
                            headRefName="12-entrega", baseRefName="main", isCrossRepository=False, mergeable="MERGEABLE",
                            mergeCommit=None), **fields)

    def seen(self):
        if self.remote():
            self.pr["headRefOid"] = self.remote()
        checks = self.checks.pop(0) if isinstance(self.checks[:1] and self.checks[0], list) else self.checks
        return dict(self.pr, statusCheckRollup=checks, mergeStateStatus=self.status, reviewDecision=self.review)

    def deliver(self, *args, folder=None):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = entregar.main(["--repo-dir", str(folder or self.folder), *args])
        return code, output.getvalue()

    def did(self, *command):
        return [call for call in self.calls if call[:len(command)] == command]


class DeliveryTest(DeliveryCase):
    def test_without_authorization_each_call_stops_before_changing_anything(self):
        code, output = self.deliver()
        self.assertEqual((code, self.remote()), (3, ""))
        self.assertRegex(output, r"Só com o ok da pessoa: .* 12-entrega --publicar --titulo")
        self.open()
        code, output = self.deliver()
        self.assertEqual(code, 3)
        self.assertRegex(output, r"--pr 30 --integrar 30 --metodo")
        self.pr["state"], self.pr["mergeCommit"] = "MERGED", dict(oid="c" * 40)
        code, output = self.deliver()
        self.assertEqual(code, 3)
        self.assertRegex(output, r"--pr 30 --limpar\n")
        self.assertTrue(self.folder.is_dir() and self.remote())
        self.assertEqual(self.did("pr", "create") + self.did("pr", "merge"), [])

    def test_two_calls_take_the_branch_to_the_end(self):
        code, output = self.deliver("--publicar", "--titulo", "Entregar ação", "--corpo", str(self.body))
        self.assertEqual((code, self.remote()), (3, self.head))
        self.assertIn(str(self.body), self.did("pr", "create")[0])
        code, output = self.deliver("--integrar", "30", "--metodo", "squash", "--limpar", folder=self.repo)
        self.assertEqual(code, 0, output)
        command = self.did("pr", "merge")[0]
        self.assertEqual(command[command.index("--match-head-commit") + 1], self.head)
        self.assertEqual(command[command.index("--subject") + 1], "Entregar ação (#30)")
        self.assertEqual(self.message, "Histórico da branch contra main:\n- feat: entrega (%s)\n" % self.head[:7])
        self.assertNotIn("--admin", command)
        self.assertNotIn(self.message, command)  # o histórico longo não cabe na linha de comando do Windows
        self.assertEqual((self.folder.exists(), self.remote()), (False, ""))
        self.assertEqual(self.deliver("--pr", "30", folder=self.repo)[0], 0)  # de novo, sem a branch: nada pendente
        rows = [json.loads(line) for line in (self.base / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["event"], row["pr"], row["etapa"], row["result"]) for row in rows],
                         [("Entrega", 30, "merge", "decidir"), ("Entrega", 30, "plugin", "ok"), ("Entrega", 30, "plugin", "ok")])

    def test_authorization_is_for_one_pull_request_only(self):
        self.open()
        for args in (["--integrar", "30"], ["--integrar", "31", "--pr", "30", "--metodo", "merge"]):
            with self.subTest(args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.deliver(*args)
        self.assertEqual(self.did("pr", "merge"), [])

    def test_waits_for_running_checks_and_ignores_the_superseded_run(self):
        self.open()
        old = dict(name="testes", status="COMPLETED", conclusion="CANCELLED", startedAt="2026-01-01T00:00:00Z")
        new = dict(GREEN, startedAt="2026-01-01T00:01:00Z")
        self.checks = [[SLOW], [SLOW], [SLOW], [new, old]]
        self.assertIn("integrar o PR #30", self.deliver()[1])
        self.checks = [SLOW]
        code, output = self.deliver("--integrar", "30", "--metodo", "merge", "--espera", "0")
        self.assertEqual((code, self.did("pr", "merge")), (4, []))
        self.assertIn("repita o comando", output)

    def test_checks_that_have_not_appeared_yet_do_not_release_the_merge(self):
        (self.folder / ".github/workflows").mkdir(parents=True)
        (self.folder / ".github/workflows/testes.yml").write_text("on:\n  pull_request:\n", encoding="utf-8")
        self.git(self.folder, "add", "-A")
        self.commit(self.folder, "ci: testes")
        self.open()
        self.checks = ()
        code, _ = self.deliver("--integrar", "30", "--metodo", "merge", "--espera", "0")
        self.assertEqual((code, self.did("pr", "merge")), (4, []))

    def test_queued_run_replaces_the_finished_one(self):
        self.open()
        for state in (dict(status="QUEUED"), dict(status="QUEUED", startedAt="0001-01-01T00:00:00Z")):
            self.checks = [dict(GREEN, startedAt="2026-01-01T00:00:00Z"), dict(name="testes", **state)]
            code, _ = self.deliver("--integrar", "30", "--metodo", "merge", "--espera", "0")
            self.assertEqual((code, self.did("pr", "merge")), (4, []))

    def test_after_a_push_the_checks_of_the_old_commit_do_not_count(self):
        for old in ([BROKEN], [GREEN]):
            with self.subTest(old):
                self.open()
                before, seen, late = self.remote(), self.seen, [1, 2]
                pushed = self.commit(self.folder, "fix: check")

                def delayed():
                    view = seen()
                    if self.remote() == pushed and late:
                        late.pop()
                        view.update(headRefOid=before, statusCheckRollup=old)
                    return view
                with patch.object(self, "seen", delayed):
                    code, output = self.deliver("--publicar")
                self.assertEqual((code, late), (3, []), output)
                self.assertIn("integrar o PR #30", output)

    def test_permanent_branch_stays_and_leaves_nothing_pending(self):
        self.git(self.repo, "push", "-q", "origin", "main:dev")
        self.git(self.repo, "branch", "dev")
        self.open(state="MERGED", headRefName="dev", mergeCommit=dict(oid="c" * 40))
        code, output = self.deliver("--pr", "30", "--limpar", folder=self.repo)
        self.assertEqual(code, 0, output)
        self.assertTrue(self.remote("dev") and self.git(self.repo, "branch", "--list", "dev"))

    def test_what_prevents_the_merge_is_reported_and_never_forced(self):
        for checks, status, review, fields, expected, reason in (
                ([GREEN, BROKEN], "BLOCKED", "", {}, 1, "lint https://exemplo/lint"),
                ([GREEN], "DIRTY", "", dict(mergeable="CONFLICTING"), 1, "conflito"),
                ([GREEN], "BEHIND", "", {}, 1, "atrás de main"),
                ([GREEN], "BLOCKED", "REVIEW_REQUIRED", {}, 3, "aprovação"),
                ([GREEN], "BLOCKED", "", {}, 3, "regras de main"),
                ([GREEN], "CLEAN", "", dict(isDraft=True), 3, "rascunho"),
                ([GREEN], "CLEAN", "", dict(state="CLOSED"), 1, "fechado sem merge")):
            with self.subTest(reason):
                self.open(**fields)
                self.checks, self.status, self.review = checks, status, review
                code, output = self.deliver("--integrar", "30", "--metodo", "merge")
                self.assertEqual((code, self.did("pr", "merge")), (expected, []))
                self.assertIn(reason, output)

    def test_local_commits_outside_the_pull_request_stop_the_merge(self):
        self.open()
        extra = self.commit(self.folder, "fix: depois do PR")
        code, output = self.deliver("--integrar", "30", "--metodo", "merge")
        self.assertEqual((code, self.did("pr", "merge")), (3, []))
        self.assertIn("commits que não estão no PR", output)
        self.assertEqual(self.deliver("--publicar")[0], 3)
        self.assertEqual(self.remote(), extra)

    def test_lost_answer_after_the_merge_is_not_a_failure(self):
        self.open()
        original = self.answer
        with patch.object(self, "answer", lambda args: (original(args), "erro de rede")[1] if args[1] == "merge" else original(args)):
            self.assertIn("integrado em main", self.deliver("--integrar", "30", "--metodo", "merge")[1])

    def test_title_with_type_and_missing_body_are_refused_before_the_push(self):
        for args in (["--titulo", "feat: ação", "--corpo", str(self.body)], ["--titulo", "Ação"]):
            code, output = self.deliver("--publicar", *args)
            self.assertEqual((code, self.remote(), self.did("pr", "create")), (1, "", []))

    def test_title_with_type_passes_where_the_project_uses_it(self):
        typed = ["--publicar", "--titulo", "feat: ação", "--corpo", str(self.body)]
        self.titles = ["fix: um", "Dois", "Três"]
        self.assertEqual((self.deliver(*typed)[0], self.remote()), (1, ""))
        self.titles = ["fix: um", "feat(tela): dois", "Três"]
        self.deliver(*typed)
        self.assertEqual(self.did("pr", "create")[0][7], "feat: ação")

    def test_new_pull_request_goes_to_the_branch_the_delivery_came_from(self):
        other = self.base / "outro"  # outra máquina
        self.git(self.base, "clone", "-q", self.origin.as_posix(), str(other))
        self.commit(other, "outra entrega")
        self.git(other, "push", "-q", "origin", "HEAD:dev")
        self.git(self.folder, "fetch", "-q", "origin", "dev")
        self.git(self.folder, "reset", "-q", "--hard", "FETCH_HEAD")
        self.commit(self.folder, "feat: entrega")
        self.commit(other, "mais uma")  # a dev avançou, e este commit ainda não está aqui
        self.git(other, "push", "-q", "origin", "HEAD:dev")
        self.assertRegex(self.deliver()[1], r"abrir em dev\.\n.*--base dev\n")
        output = self.deliver("--publicar", "--titulo", "Entregar", "--corpo", str(self.body))[1]
        self.assertEqual(self.did("pr", "create")[0][3], "dev")
        self.assertIn("PR aberto em dev:", output)

    def test_merge_of_the_other_base_does_not_change_where_the_delivery_goes(self):
        self.git(self.repo, "switch", "-q", "-c", "dev")
        for cycle in range(3):  # a dev entra na main por merge commit e ninguém traz a main de volta
            self.commit(self.repo, "dev %d" % cycle)
            self.git(self.repo, "switch", "-q", "main")
            self.git(self.repo, "merge", "-q", "--no-ff", "-m", "ciclo", "dev")
            self.git(self.repo, "switch", "-q", "dev")
        self.commit(self.repo, "dev à frente")
        self.git(self.repo, "push", "-q", "origin", "main", "dev")
        self.git(self.folder, "reset", "-q", "--hard", "dev")
        self.commit(self.folder, "feat: entrega")
        self.git(self.folder, "merge", "-q", "--no-ff", "-m", "atualizar", "main")
        self.assertIn("abrir em dev.", self.deliver()[1])

    def test_release_goes_to_the_main_branch_and_its_fix_goes_back_to_it(self):
        self.commit(self.repo, "dev à frente")
        self.git(self.repo, "push", "-q", "origin", "main:dev")
        self.git(self.folder, "reset", "-q", "--hard", "main")
        self.git(self.folder, "switch", "-q", "-c", "release/1")
        self.commit(self.folder, "fix: ajuste final")
        self.assertIn("release/1 não tem PR: enviar e abrir em main.", self.deliver()[1])
        self.git(self.folder, "push", "-q", "origin", "release/1")
        self.git(self.folder, "switch", "-q", "-C", "12-entrega")
        self.commit(self.folder, "fix: outro ajuste")
        self.assertIn("abrir em release/1.", self.deliver()[1])

    def test_remote_without_branches_is_explained(self):
        self.git(self.origin, "update-ref", "-d", "refs/heads/main")
        code, output = self.deliver()
        self.assertEqual(code, 1)
        self.assertIn("não tem branch para receber o PR", output)

    def test_base_that_cannot_be_told_apart_is_asked_before_the_push(self):
        new = ["--publicar", "--titulo", "Entregar", "--corpo", str(self.body)]
        self.git(self.repo, "push", "-q", "origin", "main:dev", "main:release/1")
        code, output = self.deliver(*new)
        self.assertEqual((code, self.remote(), self.did("pr", "create")), (3, "", []))
        self.assertIn("--base <dev|main|release/1>", output)
        self.assertIn("abrir em main.", self.deliver("--base", "main")[1])
        self.git(self.repo, "config", "branch.12-entrega.gh-merge-base", "release/1")  # gravada pelo gh issue develop
        self.assertIn("abrir em release/1.", self.deliver()[1])
        self.git(self.repo, "config", "branch.12-entrega.gh-merge-base", "apagada")
        self.assertEqual(self.deliver(*new)[0], 3)

    def test_suggested_command_uses_the_python_of_the_system(self):
        for name in ("python", "python3"):
            with patch.object(entregar, "PYTHON", name):
                self.assertRegex(self.deliver()[1], r'pessoa: %s "' % name)

    def test_cleanup_that_is_not_safe_keeps_the_folder(self):
        self.open(state="MERGED", mergeCommit=dict(oid="c" * 40))
        (self.folder / "rascunho.txt").write_text("novo", encoding="utf-8")
        code, output = self.deliver("--limpar")
        self.assertEqual((code, self.folder.is_dir()), (3, True))
        self.assertIn("rascunho.txt", output)
        (self.folder / "rascunho.txt").unlink()
        with patch.object(os, "getcwd", return_value=str(self.folder)):
            self.assertIn("de fora da pasta", self.deliver("--limpar")[1])
        self.assertTrue(self.folder.is_dir())

    def test_plugin_waits_for_the_suite_and_updates_only_when_authorized(self):
        project = patch.object(entregar, "ADDRESSES", ("org/app",))
        project.start(); self.addCleanup(project.stop)
        self.open(state="MERGED", mergeCommit=dict(oid="c" * 40))
        self.release = [dict(status="in_progress", conclusion=None, url="u")]
        self.assertRegex(self.deliver()[1], r"--limpar --sincronizar")
        self.assertEqual(self.deliver("--sincronizar", "--espera", "0")[0], 4)
        self.release = [dict(status="completed", conclusion="failure", url="https://exemplo/suite")]
        code, output = self.deliver("--sincronizar")
        self.assertEqual((code, self.did("plugin")), (1, []))
        self.release = [dict(status="completed", conclusion="success", url="u")]
        self.plugin = ["outdated"]
        self.assertIn("atualizar o plugin instalado", self.deliver()[1])
        self.assertEqual(self.did("plugin", "--apply"), [])
        self.plugin = ["outdated", "updated"]
        self.assertIn("Plugin: atualizado", self.deliver("--pr", "30", "--sincronizar", "--limpar", folder=self.repo)[1])
        self.assertEqual(len(self.did("plugin", "--apply")), 1)

    def test_card_follows_the_pull_request_without_the_hook(self):
        store, moved = SimpleNamespace(list=lambda: []), []
        with patch.object(worktree, "open_tasks", return_value=(store, {})), patch.object(sync_worker, "schedule"), \
                patch.object(issueflow, "advance", side_effect=lambda s, c, ref, phase, **o: moved.append((ref, phase, o["pr"]))), \
                patch.object(issueflow, "opened_pr"), \
                patch.object(issueflow, "conclude_pr", side_effect=lambda s, c, cwd, number: dict(id="t", coluna="concluido")):
            self.deliver("--publicar", "--titulo", "Entregar", "--corpo", str(self.body))
            self.assertEqual(moved, [("org/app#12", "revisao", "https://github.com/org/app/pull/30")])
            self.assertIn("Card: em concluido.", self.deliver("--integrar", "30", "--metodo", "merge")[1])

    def test_can_be_turned_off(self):
        self.config.write_text('{"entregar": {"ligado": false}}', encoding="utf-8")
        code, output = self.deliver("--publicar", "--titulo", "Entregar", "--corpo", str(self.body))
        self.assertEqual((code, self.calls, self.remote()), (3, [], ""))


OPENED = "2026-01-01T00:00:00Z"
OTHER = "b" * 40


class ReviewTest(DeliveryCase):
    """Repositório com `.yabook/entregar.json` ligado: pedido na abertura e aprovado exigido na integração."""

    def setUp(self):
        super().setUp()
        home = patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.base / "claude"))
        home.start(); self.addCleanup(home.stop)
        self.new = ["--publicar", "--titulo", "Entregar", "--corpo", str(self.body)]
        self.merge = ["--integrar", "30", "--metodo", "merge"]
        self.configure('{"ligado": true}')

    def configure(self, text):
        (self.folder / ".yabook").mkdir(exist_ok=True)
        (self.folder / ".yabook/entregar.json").write_text(text, encoding="utf-8")
        self.git(self.folder, "add", ".yabook")
        self.head = self.commit(self.folder, "chore: configuração")

    def open(self, title="Entregar", **fields):
        super().open(title, **dict(dict(createdAt=OPENED), **fields))

    def record(self, final, commit=None, *, name="a1", number=30, kind="yabook:revisor-as-cegas", asked=None, hour=1,
               command="git diff", handback=True, raw="", extra=()):
        """Gravação de um ajudante no formato do Claude Code: pedido, um comando e a mensagem final."""
        commit = commit or self.head
        folder = self.base / "claude/projects/p/s/subagents"
        folder.mkdir(parents=True, exist_ok=True)
        text = "Achados: nenhum.\n\n" + final.replace("SHA", commit)
        asked = asked if asked is not None else entregar.revisao.REQUEST.format(repo="org/app", number=number, commit=commit)
        call = lambda tool, **given: dict(type="tool_use", id="t-" + tool, name=tool, input=given)
        rows = [dict(type="user", message=dict(role="user", content=asked)), *extra,
                dict(type="assistant", message=dict(stop_reason="tool_use", content=[call("Bash", command=command)])),
                dict(type="assistant", timestamp="2026-01-02T%02d:00:00Z" % hour, message=dict(
                    stop_reason="tool_use" if handback else "end_turn",
                    content=[call("SubagentHandback", message=text) if handback else dict(type="text", text=text)]))]
        path = folder / ("agent-%s.jsonl" % name)
        path.write_text(raw + "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        path.with_suffix(".meta.json").write_text(json.dumps(dict(agentType=kind)), encoding="utf-8")
        return path

    def resume(self, path, asked, final, hour):
        """Outro pedido ao mesmo revisor, depois da parada."""
        rows = [dict(type="user", origin=dict(kind="coordinator"), message=dict(role="user", content=asked)),
                dict(type="assistant", timestamp="2026-01-02T%02d:00:00Z" % hour, message=dict(
                    id="m%d" % hour, stop_reason="end_turn", content=[dict(type="text", text="Reli.\n\n" + final.replace("SHA", self.head))]))]
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(map(json.dumps, rows)) + "\n")

    def refused(self, reason, code=3):
        found, output = self.deliver(*self.merge)
        self.assertEqual((found, self.did("pr", "merge")), (code, []), output)
        self.assertIn(reason, output)
        return output

    def test_opening_ends_at_once_with_the_request_ready(self):
        self.checks = [SLOW]
        code, output = self.deliver(*self.new)
        self.assertEqual((code, self.remote(), self.did("pr", "view")), (0, self.head, []), output)
        self.assertIn("Revise o PR org/app#30 no commit %s." % self.head, output)
        self.assertIn("agora, sem esperar os checks, a um ajudante `yabook:revisor-as-cegas`", output)
        self.assertIn("\nVEREDITO: passou | PR 30 | commit %s | barram 0\n" % self.head, output)
        self.assertRegex(output, r"--pr 30 --integrar 30 --metodo")

    def test_what_is_missing_is_said_with_the_command_and_before_the_push(self):
        code, output = self.deliver("--publicar", "--titulo", "Entregar", "--corpo", str(self.base / "nao-existe.md"))
        self.assertEqual((code, self.remote()), (1, ""))
        self.assertRegex(output, r'falta --corpo .*Comando: .* 12-entrega --publicar --titulo "Entregar" --corpo "<arquivo.md>" --base main')
        self.assertIn("falta --titulo com o título do PR e --corpo", self.deliver("--publicar")[1])

    def test_new_request_only_after_a_rejection(self):
        self.open()
        self.checks = [SLOW]
        for final, asks in (("VEREDITO: passou | PR 30 | commit SHA | barram 0", False), ("VEREDITO: barrou | PR 30 | commit SHA | barram 2", True)):
            self.record(final)
            self.head = self.commit(self.folder, "fix: correção")
            code, output = self.deliver("--publicar")
            self.assertEqual((code, self.remote()), (0, self.head), output)
            self.assertEqual(("Revise o PR org/app#30 no commit " + self.head in output, "não vale para o commit novo" in output),
                             (asks, not asks))

    def test_merge_needs_the_approval_of_the_commit(self):
        self.open()
        output = self.refused("nenhuma revisão do commit")
        self.assertIn("VEREDITO: passou | PR 30 | commit %s | barram 0" % self.head, output)
        for handback in (True, False):
            self.open()
            self.calls.clear()
            self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0", handback=handback)
            self.assertIn("integrado em main", self.deliver(*self.merge)[1])
            self.assertIn(self.head, self.did("pr", "merge")[0])

    def test_approval_does_not_replace_the_checks(self):
        self.open()
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        self.checks = [BROKEN]
        self.refused("check falhou", 1)

    def test_new_commit_invalidates_the_approval(self):
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        old, self.head = self.head, self.commit(self.folder, "fix: depois da aprovação")
        self.open()
        self.assertIn("no commit " + self.head, self.refused("neste PC é do commit %s e não vale para o %s. Revisão feita em outro PC" % (old[:7], self.head[:7])))

    def test_newest_verdict_of_the_commit_wins(self):
        self.open()
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0", hour=1)
        self.record("VEREDITO: barrou | PR 30 | commit SHA | barram 2", name="a2", hour=2)
        self.refused("barrou o commit", 1)

    def test_rejection_that_arrives_during_the_wait_stops_the_merge(self):
        self.open()
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        ready = entregar.Delivery.ready

        def late(delivery):
            self.record("VEREDITO: barrou | PR 30 | commit SHA | barram 2", name="a2", hour=2)
            return ready(delivery)
        with patch.object(entregar.Delivery, "ready", late):
            self.refused("barrou o commit", 1)

    def test_recordings_that_do_not_count(self):
        self.open()
        for case, final, options in (
                ("outro PR", "VEREDITO: passou | PR 30 | commit SHA | barram 0", dict(number=31)),
                ("número que só começa igual", "VEREDITO: passou | PR 30 | commit SHA | barram 0", dict(number=301)),
                ("outro commit no pedido", "VEREDITO: passou | PR 30 | commit SHA | barram 0", dict(asked="Revise o PR #30 no commit " + OTHER)),
                ("linha só no pedido", "Dá para juntar.", {}),
                ("linha citada no meio", "VEREDITO: passou | PR 30 | commit SHA | barram 0\n\nFalta conferir a tela.", {}),
                ("frase livre", "Veredito: passou, pode juntar SHA", {}),
                ("commit curto", "VEREDITO: passou | PR 30 | commit %s | barram 0" % self.head[:7], {}),
                ("não é revisor", "VEREDITO: passou | PR 30 | commit SHA | barram 0", dict(kind="general-purpose"))):
            with self.subTest(case):
                self.record(final, **options)
                self.refused("falta a revisão que libera")

    def test_contradictory_line_does_not_release_not_even_after_a_pass(self):
        self.open()
        shape, asked = "a linha do veredito está fora do formato", "o pedido ao revisor não cita o PR e o commit"
        for line, reason in (("passou | PR 30 | commit SHA | barram 1", shape), ("barrou | PR 30 | commit SHA | barram 0", shape),
                             ("passou | PR 31 | commit SHA | barram 0", asked), ("passou | PR 30 | commit %s | barram 0" % OTHER, asked)):
            for before in (False, True):
                with self.subTest(line, depois_de_passar=before):
                    self.record("VEREDITO: " + line, hour=2)
                    if before:
                        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0", name="a2", hour=1)
                    self.refused("não vale: " + reason)
                    for path in (self.base / "claude").rglob("agent-a2*"):
                        path.unlink()

    PASS, BLOCK = "VEREDITO: passou | PR 30 | commit SHA | barram 0", "VEREDITO: barrou | PR 30 | commit SHA | barram 1"

    def test_resumed_reviewer_that_blocks_is_never_lost(self):
        self.open()
        for asked in ("Confira também o Windows e refaça a conclusão.", "Revise de novo o PR #30.", "Olhe o commit " + OTHER):
            with self.subTest(asked):
                self.resume(self.record(self.PASS, handback=False), asked, self.BLOCK, 5)
                self.refused("barrou o commit", 1)

    def test_resumed_twice_the_last_word_counts(self):
        self.open()
        path = self.record(self.PASS, handback=False)
        self.resume(path, "Refaça a conclusão.", "Nada mudou.", 3)
        self.resume(path, "E no Windows?", self.BLOCK, 4)
        self.refused("barrou o commit", 1)
        self.resume(path, "O apontamento 1 não procede, reavalie.", self.PASS, 5)
        self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_pass_of_a_commit_nobody_asked_about_does_not_release(self):
        self.open()
        path = self.record(self.PASS, asked="Revise o PR org/app#30.", handback=False)
        self.refused("o pedido ao revisor não cita o PR e o commit")
        self.resume(path, "Confira o commit " + self.head, self.PASS, 3)
        self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_line_out_of_format_overturns_an_older_pass(self):
        self.open()
        two = "Revise o PR org/app#30 no commit %s. O anterior era %s." % (self.head, OTHER)
        for final, asked in (("**%s**" % self.BLOCK, None), ("```\n%s\n```" % self.BLOCK, None), ("Conclusão: " + self.BLOCK, None),
                             ("Veredito: barrou, 2 apontamentos", None), ("VEREDITO: barrou", "Revise o PR org/app#30."),
                             ("VEREDITO: barrou | PR 30 | commit SHA | barram 0", two), (self.PASS + "\n" + self.PASS, None)):
            with self.subTest(final):
                self.record(self.PASS, hour=1)
                self.record(final, name="a2", asked=asked, hour=3)
                self.refused("a linha do veredito está fora do formato")
        self.record(self.PASS, name="a3", hour=4)  # outra revisão, na forma certa, resolve
        self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_block_whose_delivery_was_refused_still_counts(self):
        self.open()
        path = self.record(self.BLOCK, hour=2)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(type="user", message=dict(role="user", content=[
                dict(type="tool_result", tool_use_id="t-SubagentHandback", is_error=True, content="recusada")]))) + "\n")
        self.record(self.PASS, name="a2", hour=1)
        self.refused("barrou o commit", 1)

    def test_new_request_does_not_renew_an_older_pass(self):
        self.open()
        for answer in ("", "Confirmo o caso: quebra no Windows."):  # ainda trabalhando; respondeu sem a linha
            with self.subTest(answer):
                path = self.record(self.PASS, hour=1, handback=False)
                self.record(self.BLOCK, name="a2", hour=3)
                asked = "O outro revisor achou um caso no Windows. Confirma?"
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(dict(type="attachment", timestamp="2026-01-02T05:00:00Z",
                                                 attachment=dict(type="queued_command", prompt=asked))) + "\n")
                if answer:
                    self.resume(path, asked, answer, 6)
                self.refused("barrou o commit", 1)

    def test_answer_without_the_line_in_the_same_turn_does_not_renew_the_pass(self):
        self.open()
        self.record(self.BLOCK, name="a2", hour=3)
        for answer in ("Entregue.", "Mantenho o VEREDITO."):
            late = dict(type="assistant", timestamp="2026-01-02T05:00:00Z", message=dict(
                id="z", stop_reason="end_turn", content=[dict(type="text", text=answer)]))
            with self.subTest(answer), self.record(self.PASS, hour=1).open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(late) + "\n")
            self.refused("barrou o commit", 1)

    def test_block_wins_an_exact_tie(self):
        self.open()
        self.record(self.PASS, name="a1")
        for name in ("a0", "a2"):  # antes e depois na ordem dos arquivos
            with self.subTest(name):
                path = self.record(self.BLOCK, name=name)
                self.refused("barrou o commit", 1)
                path.unlink()

    def test_other_pull_requests_do_not_interfere(self):
        self.open()
        self.record(self.PASS, hour=1)
        self.record("VEREDITO: barrou", name="a2", number=31, hour=3)
        self.record("VEREDITO: barrou", name="a3", asked="Revise o PR outro/projeto#30.", hour=3)
        self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_request_repeated_by_the_hook_keeps_the_verdict(self):
        import yabook_direto
        self.open()
        added = dict(type="attachment", attachment=dict(type="hook_additional_context", content=[yabook_direto.PEDIDO_VEREDITO]))
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0", extra=[added])
        self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_without_the_reader_installed_nothing_is_released(self):
        self.open()
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        with patch.dict(sys.modules, {"tasks_runtime.verdict": None}):
            tasks = sys.modules["tasks_runtime"]
            kept = tasks.__dict__.pop("verdict", None)
            try:
                self.refused("a leitura do veredito não está instalada", 1)
            finally:
                if kept:
                    tasks.verdict = kept

    def test_reviewer_that_wrote_or_broken_recording_does_not_approve(self):
        self.open()
        for reason, options in (("commit ou push", dict(command='cd x && git -C "a b" commit -qm fim')),
                                ("commit ou push", dict(command="git push origin 12-entrega")),
                                ("commit ou push", dict(command="git --git-dir /x/.git push")),
                                ("commit ou push", dict(command='bash -lc "cd x; git push"')),
                                ("commit ou push", dict(command="git.exe push origin x")),
                                ("commit ou push", dict(command='out="$(git push origin x 2>&1)"; echo "$out"')),
                                ("commit ou push", dict(command='cmd /c "git push"')),
                                ("corrompida", dict(raw='{"type": "assist\n'))):
            self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0", **options)
            self.refused(reason)
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0", command="git log --grep 'git push'; git commit-tree x")  # só leitura
        self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_unreadable_card_and_old_recording_are_skipped(self):
        self.open()
        path = self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        path.with_suffix(".meta.json").write_text("{", encoding="utf-8")
        self.refused("nenhuma revisão do commit")
        path = self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        os.utime(path, (1, 1))  # parada antes da abertura do PR
        self.refused("nenhuma revisão do commit")

    def test_github_failure_never_merges(self):
        self.open()
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        with patch.object(self, "answer", lambda args: "erro de rede"):
            self.refused("gh pr view falhou", 1)

    def test_configuration_of_the_base_wins_and_unreadable_one_stops(self):
        for text, expected in (("{", 1), ("[]", 1), ("{}", 1), ('{"ligado": false}', 3)):
            self.configure(text)
            code, output = self.deliver(*self.new)
            self.assertEqual((code, "ilegível" in output), (expected, expected == 1), output)
            self.assertEqual(bool(self.did("pr", "create")), expected == 3)  # ilegível para antes do envio
        self.git(self.origin, "update-ref", "refs/heads/main", self.git(self.folder, "rev-parse", "HEAD~4"))
        self.refused("nenhuma revisão do commit")  # a base publicada liga, com a cópia local atrás; o PR não se desliga sozinho

    def test_configuration_that_is_not_in_this_computer_still_counts(self):
        self.open()
        self.git(self.repo, "worktree", "remove", "--force", str(self.folder))
        self.git(self.repo, "branch", "-q", "-D", "12-entrega")
        self.git(self.repo, "update-ref", "-d", "refs/remotes/origin/12-entrega")
        self.git(self.repo, "reflog", "expire", "--expire=now", "--all")
        self.git(self.repo, "gc", "-q", "--prune=now")
        code, output = self.deliver(*self.merge, folder=self.repo)
        self.assertEqual((code, self.did("pr", "merge")), (3, []), output)
        self.assertIn("nenhuma revisão do commit", output)

    def offline(self):
        original = self.answer
        return patch.object(self, "answer", lambda args: "erro HTTP 502" if args[0] == "api" else original(args))

    def test_without_answer_any_local_sign_of_the_configuration_stops(self):
        reason = "não foi possível ler .yabook/entregar.json"
        with self.offline():
            self.open()
            self.refused(reason, 1)  # no commit entregue
            configured = self.head
            self.git(self.folder, "rm", "-q", ".yabook/entregar.json")
            self.head = self.commit(self.folder, "chore: sem configuração")
            self.open()
            self.git(self.repo, "update-ref", "refs/remotes/origin/main", configured)
            self.refused(reason, 1)  # na cópia local da base
            self.git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
            (self.folder / ".yabook").mkdir(exist_ok=True)
            (self.folder / ".yabook/entregar.json").write_text("{}", encoding="utf-8")
            self.refused(reason, 1)  # na pasta de trabalho

    def test_without_answer_and_without_sign_nothing_changes(self):
        self.git(self.folder, "rm", "-q", ".yabook/entregar.json")
        self.commit(self.folder, "chore: sem configuração")
        with self.offline():
            code, output = self.deliver(*self.new)
            self.assertEqual((code, "entregar.json" in output, "Revise" in output), (3, False, False), output)
            self.assertIn("integrado em main", self.deliver(*self.merge)[1])

    def test_method_of_the_base_comes_ready(self):
        self.configure('{"ligado": true, "metodo": {"main": "merge"}}')
        self.assertIn("--integrar 30 --metodo merge\n", self.deliver(*self.new)[1])
        self.pr["createdAt"] = OPENED
        self.record("VEREDITO: passou | PR 30 | commit SHA | barram 0")
        self.assertIn("--integrar 30 --metodo merge\n", self.deliver()[1])
        self.configure('{"ligado": true, "metodo": "merge"}')
        self.assertIn("--metodo <squash|merge>\n", self.deliver("--publicar")[1] + self.deliver("--publicar")[1])

    def test_configuration_sent_to_an_open_pull_request_counts_at_once(self):
        self.git(self.folder, "rm", "-q", ".yabook/entregar.json")
        self.commit(self.folder, "chore: sem configuração")
        self.open()
        self.configure('{"ligado": true}')
        code, output = self.deliver("--publicar", *self.merge)
        self.assertEqual((code, self.remote(), self.did("pr", "merge")), (3, self.head, []), output)
        self.assertIn("nenhuma revisão do commit", output)

    def test_off_or_absent_changes_nothing(self):
        self.record("VEREDITO: barrou | PR 30 | commit SHA | barram 2")
        outputs = []
        for text in ('{"ligado": false}', None):
            if text:
                self.configure(text)
            else:
                self.git(self.folder, "rm", "-q", ".yabook/entregar.json")
                self.commit(self.folder, "chore: sem configuração")
            self.pr = None
            self.git(self.origin, "update-ref", "-d", "refs/heads/12-entrega")
            with patch.object(entregar.revisao, "verdicts", side_effect=AssertionError("não pode ler gravações")):
                opened = self.deliver(*self.new)
                self.assertEqual(opened[0], 3)
                self.assertIn("integrar o PR #30", opened[1])  # esperou os checks, como antes
                self.assertIn("informe --titulo e --corpo", self.missing())
                merged = self.deliver(*self.merge)
                self.assertIn("integrado em main", merged[1])
            outputs.append((opened, merged[0]))
        self.assertEqual(outputs[0], outputs[1])

    def missing(self):
        pr, self.pr = self.pr, None
        try:
            return self.deliver("--publicar")[1]
        finally:
            self.pr = pr


if __name__ == "__main__":
    unittest.main()
