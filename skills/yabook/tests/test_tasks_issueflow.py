import atexit
import contextlib
import functools
import io
import threading
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
import yabook_tasks
from tasks_runtime.description import description_issues, description_model
from tasks_runtime import agents, calibration, capture, fronts, issueflow
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV


@functools.lru_cache(maxsize=None)
def model():
    """Base vazia e repositório com um commit, montados uma vez por processo; cada teste recebe a sua cópia (#1296)."""
    folder = tempfile.TemporaryDirectory()
    atexit.register(folder.cleanup)
    base = Path(folder.name)
    scaffold(base / "dados")
    repo = base / "app"
    repo.mkdir()
    # Sem as variáveis do Git que um teste anterior tenha deixado: o modelo vale para todos os seguintes.
    env = dict({key: value for key, value in os.environ.items() if not key.startswith("GIT_")}, **GIT_ENV)
    for args in (["init", "-q", "-b", "main"], ["remote", "add", "origin", "git@github.com:org/app.git"],
                 ["commit", "-q", "--allow-empty", "-m", "inicio"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)
    return base


class IssueFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.env = patch.dict(os.environ, dict(GIT_ENV, YABOOK_CONFIG=str(self.base / "config.json"),
                                               YABOOK_STATE=str(self.base / "sessions"), YABOOK_QUEUE=str(self.base / "queue")))
        self.env.start()
        self.root = self.base / "dados"
        # `copy` não traz a data do arquivo: a da cópia é a de agora, como num arquivo recém-criado.
        shutil.copytree(model(), self.base, copy_function=shutil.copy, dirs_exist_ok=True)
        self.cfg = dict(root=str(self.root), machine="trabalho")
        hook.write_json(hook.config_path(), dict(tasks=self.cfg))
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, self.cfg)
        # O card guarda a hora e o autor: nasce em cada cópia, e não no modelo.
        self.tasks.add("issue", "Agenda", issue=["Org/App#12"], aguardando="retorno")
        self.repo = self.base / "app"

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def data(self):
        return self.store.get("issue-agenda")

    def test_each_test_changes_only_its_own_copy(self):
        """O que um teste grava na base, no repositório e no cache não chega ao teste seguinte nem ao modelo (#1296)."""
        def files(folder):
            return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

        def git(test, *args):
            return subprocess.run(["git", "-C", str(test.repo), *args], check=True, capture_output=True, text=True).stdout.split()

        def seen(test):
            return dict(cards=[(task["data"]["titulo"], task["data"]["coluna"]) for task in test.store.view()],
                        colunas=test.store.column_ids(), regras=calibration.size_rules(test.store),
                        commits=git(test, "log", "--format=%s"), branches=git(test, "branch", "--format=%(refname:short)"),
                        remoto=git(test, "remote", "get-url", "origin"), base=hook.config()["tasks"]["root"] == str(test.root))

        def change(test):
            test.tasks.edit("issue-agenda", dict(coluna="andamento"))
            test.tasks.add("tarefa", "Só deste teste")
            with (test.root / "quadro.yml").open("a", encoding="utf-8") as board:  # no próprio arquivo: pega hardlink
                board.write("  - {id: qa, nome: QA, papel: validacao}\n")
            calibration.size_rules(test.store, [dict(size=2, size_pelas_horas=5, horas=12)] * 10)
            git(test, "remote", "set-url", "origin", "outro")
            git(test, "switch", "-q", "-c", "12-agenda")
            git(test, "commit", "-q", "--allow-empty", "-m", "outro")

        original, clean = files(model()), seen(self)
        self.assertEqual((clean["cards"], clean["regras"], clean["commits"], clean["base"]),
                         ([("Agenda", "backlog")], {}, ["inicio"], True))
        change(self)
        changed = seen(self)
        self.assertEqual([key for key in clean if clean[key] == changed[key]], ["base"])  # a mudança aparece em cada parte
        following = IssueFlowTest()
        following.setUp()
        try:
            self.assertEqual(seen(following), clean)
            linked = [path for path in following.base.rglob("*") if path.is_file() and path.stat().st_nlink > 1]
            self.assertEqual(linked, [])
        finally:
            following.tearDown()
        self.assertEqual(files(model()), original)

    def test_background_reconciles_after_merge_and_respects_validation_columns(self):
        self.tasks.edit("issue-agenda", {"size": 2})
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao")
        board = self.root / "quadro.yml"
        columns = board.read_text(encoding="utf-8")
        for column, number in (("qa", 13), ("cliente", 14)):
            columns += f"  - {{id: {column}, nome: {column}, papel: validacao}}\n"
            board.write_text(columns, encoding="utf-8")
            self.tasks.add("issue", column, coluna=column, issue=[f"org/app#{number}"])
        self.tasks.add("tarefa", "Sem issue", coluna="testes")
        pr = dict(number=42, url="https://github.com/org/app/pull/42", title="Agenda", body="Entrega")

        def response(pr_info):
            return dict(data=dict(repository=dict(issue=dict(closedByPullRequestsReferences=dict(nodes=[pr_info])))))

        with patch.object(issueflow, "_gh_json", side_effect=[None, response(pr), response(dict(pr, mergedAt="2026-12-12"))]) as gh:
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertEqual(self.data()["data"]["coluna"], "testes")
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(gh.call_count, 3)
        self.assertEqual(self.data()["data"]["coluna"], "concluido")
        self.assertEqual(self.data()["data"]["relatorio_conclusao"], issueflow._report_from_pr(pr))
        self.assertIn("Integrado no PR #42.", self.data()["body"])
        self.assertIn("Sem horas elegíveis registradas para confirmar a cobertura.", self.data()["body"])

    def closed_issues(self, **issues):
        """Resposta GraphQL em lote: cada issue fica com o estado e a data do merge informados."""
        nodes = {}
        for alias, (state, merged) in issues.items():
            pr = dict(number=int(alias[1:]) + 100, url="https://github.com/org/app/pull/1", title="Agenda", body="Entrega")
            nodes[alias] = dict(state=state, closedByPullRequestsReferences=dict(nodes=[dict(pr, mergedAt=merged)] if merged else []))
        return dict(data=dict(repository=dict(nodes, i999=None)), errors=[dict(type="NOT_FOUND")])

    def test_reconcile_concludes_open_tasks_that_missed_the_merge(self):
        later = "2999-01-01T00:00:00Z"
        self.tasks.add("issue", "Iniciada", coluna="andamento", issue=["org/app#13"])
        self.tasks.add("issue", "Issue reaberta", issue=["org/app#15"])
        self.tasks.add("issue", "Criada depois do merge", issue=["org/app#16"])
        self.tasks.add("issue", "Fechada sem PR", issue=["org/app#17"])
        answer = self.closed_issues(i12=("CLOSED", later), i13=("CLOSED", later),
                                    i15=("OPEN", later), i16=("CLOSED", "2020-01-01T00:00:00Z"), i17=("CLOSED", None))
        with patch.object(issueflow, "_gh_json", return_value=answer) as gh:
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(gh.call_count, 2)  # uma consulta por repositório em cada conferência
        columns = {task["data"]["titulo"]: task["data"]["coluna"] for task in self.store.list()}
        self.assertEqual(columns, {"Agenda": "concluido", "Iniciada": "concluido",
                                   "Issue reaberta": "backlog", "Criada depois do merge": "backlog",
                                   "Fechada sem PR": "backlog"})
        self.assertIn("Integrado no PR #112.", self.data()["body"])

    def test_issue_label_gives_the_work_type_and_the_person_prevails(self):
        issue = lambda *names: dict(state="OPEN", labels=dict(nodes=[dict(name=name) for name in names]))
        self.tasks.add("issue", "Da pessoa", issue=["org/app#13"], tipo_trabalho="estudo")
        self.tasks.add("issue", "Sem etiqueta", issue=["org/app#14"])
        before = self.data()["data"]["atualizada"]
        answer = dict(data=dict(repository=dict(i12=issue("docs", "bug"), i13=issue("feature"), i14=issue("docs"))))
        with patch("tasks_runtime.store.now", return_value="2999-01-01T00:00:00-03:00"), \
                patch.object(issueflow, "_gh_json", return_value=answer):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        kinds = {task["data"]["titulo"]: task["data"].get("tipo_trabalho") for task in self.store.list()}
        self.assertEqual(kinds, {"Agenda": "correcao", "Da pessoa": "estudo", "Sem etiqueta": None})
        self.assertEqual(self.data()["data"]["atualizada"], before)  # não embaralha a ordem do quadro
        info = dict(id="I20", url="https://github.com/org/app/issues/20", title="Nova", body="", labels=[dict(name="feature")])
        with patch.object(issueflow, "_gh_json", return_value=info), patch.object(issueflow, "issue_parent", return_value=None):
            created = issueflow.create_from_issue(self.store, self.cfg, "org/app#20")
        self.assertEqual(self.store.get(created)["data"]["tipo_trabalho"], "feature")
        # Card sem issue que recebe a issue pelo título também ganha o tipo.
        linked = self.tasks.add("tarefa", "Exportar a agenda")["id"]
        info = dict(info, id="I21", url="https://github.com/org/app/issues/21", title="Exportar a agenda", labels=[dict(name="bug")])
        with patch.object(issueflow, "_gh_json", return_value=info), patch.object(issueflow, "issue_parent", return_value=None), \
                patch.object(issueflow, "issue_size", return_value=2):
            issueflow.register_issue(self.store, self.cfg, "org/app#21")
        data = self.store.get(linked)["data"]
        self.assertEqual((data.get("issue"), data.get("tipo_trabalho")), (["org/app#21"], "correcao"))

    def test_hook_link_gives_the_work_type_of_the_label(self):
        """O hook vincula com `create_from_issue`; depois disso, chamado e épico não passam pela conciliação."""
        def create(number, title, body="", **options):
            info = dict(id="I%d" % number, url="https://github.com/org/app/issues/%d" % number, title=title, body=body,
                        labels=[dict(name="bug")])
            with patch.object(issueflow, "_gh_json", return_value=info), patch.object(issueflow, "issue_parent", return_value=None):
                self.assertIsNone(issueflow.create_from_issue(self.store, self.cfg, "org/app#%d" % number, **options))

        marked = self.tasks.add("tarefa", "Pelo marcador", demanda="1")["id"]
        create(30, "Outro", "YABook-Tasks-Origem: @%d" % self.store.get(marked)["data"]["numero"])
        active = self.tasks.add("tarefa", "Pela conversa")["id"]
        create(31, "Mais um", active=active, single=True)
        named = self.tasks.add("tarefa", "Pelo título", tipo_trabalho="estudo")["id"]
        create(32, "Pelo título")
        found = {key: (data["issue"], data.get("tipo_trabalho")) for key in (marked, active, named)
                 for data in [self.store.get(key)["data"]]}
        self.assertEqual(found, {marked: (["org/app#30"], "correcao"), active: (["org/app#31"], "correcao"),
                                 named: (["org/app#32"], "estudo")})

    def test_reconcile_leaves_reopened_tasks_with_the_person(self):
        answer = self.closed_issues(i12=("CLOSED", "2999-01-01T00:00:00Z"))
        for column in ("andamento", "backlog"):
            task = self.data()
            tasks = Tasks(self.store, self.cfg)
            tasks.merge_confirmed = True
            tasks.edit("issue-agenda", {"coluna": "concluido"}, expected_revision=task["revision"])
            tasks.edit("issue-agenda", {"coluna": column})
            if column == "backlog":  # sem rodada, só o histórico mostra que ela já foi concluída
                tasks.edit("issue-agenda", unset=["rodada"])
            with patch.object(issueflow, "_gh_json", return_value=answer):
                self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertEqual(self.data()["data"]["coluna"], column)

    def latest_pr(self, number=30, merged="2026-12-01T00:00:00Z"):
        pr = dict(number=number, url="https://github.com/org/app/pull/%d" % number, title="Agenda", body="Entrega", mergedAt=merged)
        return dict(data=dict(repository=dict(issue=dict(closedByPullRequestsReferences=dict(nodes=[pr])))))

    def test_reconcile_does_not_conclude_rework_with_the_pr_before_it(self):
        issueflow.advance(self.store, self.cfg, "org/app#12", "integrado", pr="#30", automatic=True)
        self.tasks.edit("issue-agenda", dict(coluna="andamento"))
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao", pr="https://github.com/org/app/pull/31", automatic=True)
        with patch.object(issueflow, "_gh_json", return_value=self.latest_pr()):
            issueflow.reconcile_merges(self.store, self.cfg)
        self.assertEqual(self.data()["data"]["coluna"], "testes")
        with patch.object(issueflow, "_gh_json", return_value=self.latest_pr(31, "2999-01-01T00:00:00Z")):
            issueflow.reconcile_merges(self.store, self.cfg)
        self.assertEqual(self.data()["data"]["coluna"], "concluido")

    def test_reconcile_respects_reopening_when_the_conclusion_had_its_own_note(self):
        issueflow.advance(self.store, self.cfg, "org/app#12", "integrado", "Entrega conferida na tela.", pr="#30", automatic=True)
        self.assertEqual(self.data()["data"]["coluna"], "concluido")
        self.tasks.edit("issue-agenda", dict(coluna="testes"))
        with patch.object(issueflow, "_gh_json", return_value=self.latest_pr()):
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.data()["data"]["coluna"], "testes")

    def test_reconcile_goes_on_after_a_card_that_cannot_be_saved(self):
        """Card antigo com duas issues é recusado ao gravar; os seguintes ainda precisam ser conciliados."""
        legacy = self.tasks.add("issue", "Aaa antiga", issue=["org/app#1"], coluna="testes")["id"]
        self.tasks.edit("issue-agenda", dict(coluna="testes"))
        path = self.store.path(legacy)
        path.write_text(path.read_text(encoding="utf-8").replace("org/app#1", "org/app#1, org/app#3"), encoding="utf-8")
        self.assertEqual(self.store.get(legacy)["data"]["issue"], ["org/app#1", "org/app#3"])
        with patch.object(issueflow, "_gh_json", return_value=self.latest_pr(merged="2999-01-01T00:00:00Z")):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual([self.store.get(task)["data"]["coluna"] for task in (legacy, "issue-agenda")], ["testes", "concluido"])

    def test_reconcile_survives_github_failure(self):
        with patch.object(issueflow, "_gh_json", return_value=None):
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.data()["data"]["coluna"], "backlog")

    def test_session_schedules_merge_check_and_worker_throttles(self):
        event = dict(hook_event_name="SessionStart", session_id="merge-check", cwd=str(self.repo), source="startup")
        with patch.object(hook, "spawn_background") as spawn:
            hook.run(event)
        self.assertIn([sys.executable, str(Path(hook.__file__)), "--tasks-reconcile-merges"],
                      [call.args[0] for call in spawn.call_args_list])
        with patch.object(issueflow, "reconcile_merges", return_value=False) as reconcile:
            hook.tasks_reconcile_merges()
            hook.tasks_reconcile_merges()
        reconcile.assert_called_once()

    def test_phases_move_forward_once_and_never_back(self):
        result = issueflow.advance(self.store, self.cfg, "org/app#12", "inicio", branch="12-agenda", session="s1")
        self.assertEqual((result["coluna"], result["movida"]), ("andamento", True))
        self.assertEqual(capture.active(self.store, "s1"), "issue-agenda")
        issueflow.advance(self.store, self.cfg, "org/app#12", "inicio", branch="12-agenda")
        self.assertEqual(self.data()["body"].count("Desenvolvimento iniciado"), 1)
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao", pr="https://github.com/org/app/pull/30")
        self.assertEqual(self.data()["data"]["coluna"], "testes")
        self.assertEqual(self.data()["data"]["proximo_passo"], "Revisar e integrar o PR")
        issueflow.advance(self.store, self.cfg, "org/app#12", "inicio", branch="12-agenda")
        self.assertEqual(self.data()["data"]["coluna"], "testes")  # não recua
        issueflow.advance(self.store, self.cfg, "org/app#12", "integrado", pr="#30")
        data = self.data()["data"]
        self.assertEqual(data["coluna"], "concluido")
        self.assertNotIn("proximo_passo", data)
        self.assertNotIn("aguardando", data)
        self.assertIn("Integrado no PR #30", self.data()["body"])
        self.assertIsNone(issueflow.advance(self.store, self.cfg, "org/app#99", "inicio"))
        with self.assertRaises(ValueError):
            issueflow.advance(self.store, self.cfg, "org/app#12", "outra")

    def test_nested_epics_enforce_depth_and_cycles(self):
        root = self.tasks.add("projeto", "Iniciativa", nivel="epico")["id"]
        child = self.tasks.add("projeto", "Área", nivel="epico", pai=root)["id"]
        with self.assertRaisesRegex(ValueError, "ciclo"):
            self.tasks.edit(root, dict(pai=child))
        with self.assertRaisesRegex(ValueError, "dois níveis"):
            self.tasks.add("projeto", "Terceiro épico", nivel="epico", pai=child)
        story = self.tasks.add("tarefa", "Entrega", pai=child)["id"]
        task = self.tasks.add("tarefa", "Implementação", pai=story)["id"]
        self.assertEqual(self.store.get(story)["data"]["nivel"], "historia")
        self.assertEqual(self.store.get(task)["data"]["nivel"], "tarefa")
        self.assertEqual(sorted((e["id"], e["historias"]) for e in self.tasks.epics(self.store.list())),
                         sorted([(root, 1), (child, 1)]))

    def test_story_parent_is_promoted_only_without_delivery(self):
        planned = self.tasks.add("tarefa", "Plano", nivel="historia")["id"]
        previous = self.tasks.add("tarefa", "Trabalho anterior", pai=planned)["id"]
        story = self.tasks.add("tarefa", "Fase", nivel="historia")["id"]
        self.tasks.edit(story, dict(pai=planned))
        parent = self.store.get(planned)
        self.assertEqual(parent["data"]["nivel"], "epico")
        self.assertIn("Promovida a épico", parent["body"])
        sibling = self.store.get(previous)
        self.assertEqual((sibling["data"]["nivel"], sibling["data"]["pai"]), ("historia", planned))
        self.assertIn("Promovida a história", sibling["body"])
        self.tasks.edit("issue-agenda", dict(nivel="historia"))
        with self.assertRaisesRegex(ValueError, "Crie um épico acima"):
            self.tasks.edit(story, dict(pai="issue-agenda"))
        self.assertEqual(self.store.get(story)["data"]["pai"], planned)

    def test_issue_phases_do_not_activate_or_conclude_epic(self):
        self.tasks.edit("issue-agenda", dict(nivel="epico"))
        for phase in ("inicio", "revisao", "integrado"):
            result = issueflow.advance(self.store, self.cfg, "org/app#12", phase, pr="#30", session="s1")
            self.assertEqual(result["coluna"], "backlog")
            self.assertFalse(result["movida"])
        self.assertIsNone(capture.active(self.store, "s1"))

    def test_merge_keeps_story_open_while_child_is_open(self):
        self.tasks.edit("issue-agenda", {"nivel": "historia", "coluna": "andamento", "proximo_passo": "Executar fases"})
        child = self.tasks.add("tarefa", "Fase um", pai="issue-agenda")["id"]
        for _ in range(2):
            result = issueflow.advance(self.store, self.cfg, "org/app#12", "integrado", pr="#30")
            self.assertFalse(result["movida"])
            self.assertIn("filha(s) em aberto", result["aviso_filhas_abertas"])
        data = self.data()
        self.assertEqual(data["data"]["coluna"], "andamento")
        self.assertEqual(data["data"]["proximo_passo"], "Executar fases")
        self.assertEqual(data["body"].count("Integrado no PR #30."), 1)
        self.tasks.edit(child, {"coluna": "concluido"})
        result = issueflow.advance(self.store, self.cfg, "org/app#12", "integrado", pr="#30")
        self.assertEqual(result["coluna"], "concluido")

    def test_ref_from_branch_and_remote(self):
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        self.assertEqual(issueflow.ref_from_branch(self.repo), "org/app#12")
        self.assertIsNone(issueflow.ref_from_branch(self.repo, "main"))

    def run_hook(self, command, stdout="", **extra):
        event = dict(extra, session_id="sessao", cwd=str(self.repo), hook_event_name="PostToolUse", tool_name="Bash",
                     tool_input=dict(command=command), tool_response=dict(stdout=stdout))
        hook.run(event)
        return hook.state_path(event).stem

    def test_merge_of_epic_child_is_recorded_without_text(self):
        epic = self.tasks.add("issue", "Épico", nivel="epico")["id"]
        self.tasks.edit("issue-agenda", dict(pai=epic))
        self.tasks.add("issue", "Outra filha", pai=epic)
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao", pr="https://github.com/org/app/pull/30")
        event = dict(session_id="s1", cwd=str(self.repo), tool_name="Bash",
                     tool_input=dict(command="gh pr merge 30 --merge"), tool_response=dict(stdout=""))
        with patch.object(hook, "spawn_background") as spawn:
            self.assertEqual(hook.tasks_issue_flow(event, "s1"), "")  # a revisão do épico fica na CLI (#841)
        self.assertIn("--pr", spawn.call_args.args[0])

    def test_cli_conclusion_of_epic_child_asks_to_review_context(self):
        epic = self.tasks.add("issue", "Épico", nivel="epico")["id"]
        child = self.tasks.add("tarefa", "Filha sem issue", pai=epic, coluna="andamento")["id"]
        self.tasks.add("tarefa", "Outra filha", pai=epic)
        with patch("sys.stdout") as out:
            yabook_tasks.main(["--config", str(hook.config_path()), "edit", child, "--coluna", "concluido"])
        printed = "".join(call.args[0] for call in out.write.call_args_list)
        self.assertIn("aviso_contexto_epico", printed)

    def test_gh_issue_develop_checkout_activates_the_task(self):
        """#582: branch criada por `gh issue develop --checkout` também ativa a tarefa da issue."""
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        session = self.run_hook("gh issue develop 12 --repo org/app --name 12-agenda --base main --checkout 2>$null; "
                                "git branch --show-current")
        self.assertEqual(self.data()["data"]["coluna"], "andamento")
        self.assertEqual(capture.active(self.store, session), "issue-agenda")
        self.assertTrue(hook.GIT_BRANCH.search("gh issue develop 12 -c"))
        self.assertFalse(hook.GIT_BRANCH.search("gh issue develop 12 --name 12-agenda --base main"))

    def test_worktree_of_issue_branch_starts_task_and_pr_from_cd_advances_it(self):
        """#590: worktree separado da branch da issue inicia a tarefa, e o PR aberto com `cd` dele a avança."""
        subprocess.run(["git", "-C", str(self.repo), "branch", "12-agenda"], check=True)
        session = self.run_hook("gh issue develop 12 --base main --name 12-agenda && "
                                "git worktree add -q ../app-12 12-agenda && git -C ../app-12 log -1 --oneline")
        self.assertEqual(self.data()["data"]["coluna"], "backlog")  # pasta ainda não existe: nada a ler
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", str(self.base / "app-12"), "12-agenda"],
                       check=True, capture_output=True)
        session = self.run_hook("git worktree add -q ../app-12 12-agenda && git -C ../app-12 log -1 --oneline")
        self.assertEqual(self.data()["data"]["coluna"], "andamento")
        self.assertEqual(capture.active(self.store, session), "issue-agenda")
        worktree = (self.base / "app-12").as_posix()
        if os.name == "nt":  # forma do Git Bash: /c/Users/...
            worktree = "/" + worktree[0].lower() + worktree[2:]
        self.run_hook(f"cd {worktree} && git push -q && gh pr create --base main --title X",
                      "https://github.com/org/app/pull/31\n")
        self.assertEqual(self.data()["data"]["coluna"], "testes")

    def shell_folder(self, folder):
        path = Path(folder).as_posix()
        return "/" + path[0].lower() + path[2:] if os.name == "nt" else path

    def test_pr_and_merge_use_the_folder_where_gh_ran_not_a_later_cd(self):
        """#921: `cd` depois do `gh`, para registrar no card, não pode trocar a pasta lida pelo hook."""
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        elsewhere = self.base / "dados"  # existe e não é repositório
        repo, other = self.shell_folder(self.repo), self.shell_folder(elsewhere)
        self.run_hook(f"cd {repo}; gh pr create --base main --title X; cd {other}; ls",
                      "https://github.com/org/app/pull/30\n")
        self.assertEqual(self.data()["data"]["coluna"], "testes")
        with patch.object(hook, "spawn_background") as popen:
            self.run_hook(f"cd {repo}; gh pr merge 30 --squash; cd {other}; ls")
        args = popen.call_args[0][0]
        self.assertEqual(Path(args[args.index("--repo-dir") + 1]), self.repo)
        with patch.object(hook, "spawn_background") as popen:  # `cd` antes do `gh` continua valendo
            self.run_hook(f"cd {other}; gh pr merge 30 --squash")
        args = popen.call_args[0][0]
        self.assertEqual(Path(args[args.index("--repo-dir") + 1]), elsewhere)

    def test_branch_switch_reads_the_folder_where_the_command_ran(self):
        """#657: `cd x;` e `git -C x` leem a branch na pasta do comando, não na do evento."""
        other = self.tasks.add("issue", "Outra frente", issue=["Org/App#13"])["id"]
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "13-outra"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "branch", "12-agenda", "main"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", str(self.base / "app-12"), "12-agenda"],
                       check=True, capture_output=True)
        worktree = (self.base / "app-12").as_posix()
        for command in (f"cd {self.base / 'inexistente'}; git switch 12-agenda",
                        f"git -C {self.base / 'inexistente'} switch 12-agenda"):
            with self.subTest(command=command):
                session = self.run_hook(command)
                self.assertEqual(self.store.get(other)["data"]["coluna"], "backlog")
                self.assertIsNone(capture.chosen(self.store, session))
        for command in (f"cd {worktree}; ls; git switch 12-agenda", f"git -C {worktree} switch 12-agenda"):
            with self.subTest(command=command):
                session = self.run_hook(command)
                self.assertEqual(self.data()["data"]["coluna"], "andamento")
                self.assertEqual(capture.chosen(self.store, session), "issue-agenda")
                self.assertEqual(self.store.get(other)["data"]["coluna"], "backlog")
        self.assertEqual(hook.command_dir(f"cd {self.base}; cd app-12 && git status", "/"), str(self.base / "app-12"))
        self.assertEqual(hook.command_dir("git status", str(self.repo)), str(self.repo))

    def test_subagent_moves_the_card_without_changing_the_conversation(self):
        """#978: o subagente usa a sessão da conversa principal, que segue com a tarefa e o nome dela."""
        epic = self.tasks.add("issue", "Coordenação", nivel="epico")["id"]
        session = self.run_hook("git status")
        capture.set_active(self.store, session, epic, self.cfg)
        path = capture._session_file(self.store, session)
        marker = self.root / "local" / "ativa.json"
        before = path.read_text(encoding="utf-8"), marker.is_file() and marker.read_text(encoding="utf-8")
        agents.ensure(self.store, "claude", self.cfg["machine"], "conversa-1", epic)
        title = agents.title(self.store, agents.get(self.store, 1), capture.chosen(self.store, session, include_epic=True))
        self.assertTrue(title)
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        worker = dict(agent_id="a1", agent_type="general-purpose")
        with patch.object(hook, "spawn_background"), patch.object(hook, "claude_app", return_value=True), \
             patch.object(hook, "tasks_capture", wraps=hook.tasks_capture) as calls:
            self.run_hook("git switch -c 12-agenda", **worker)
            self.assertNotIn("app_number", [call.args[0] for call in calls.call_args_list])  # não pede para trocar o nome
        self.assertEqual(self.data()["data"]["coluna"], "andamento")
        self.assertIn("Desenvolvimento iniciado na branch 12-agenda.", self.data()["body"])
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((state.get("epico"), state.get("ativa")), (epic, None))
        self.assertEqual((capture.chosen(self.store, session, include_epic=True),
                          marker.is_file() and marker.read_text(encoding="utf-8")), (epic, before[1]))
        data = agents.get(self.store, 1)
        self.assertEqual((data["frente"], agents.title(self.store, data, capture.chosen(self.store, session, include_epic=True))),
                         (epic, title))
        # PR aberto pelo subagente segue a mesma regra.
        with patch.object(hook, "spawn_background"):
            self.run_hook("gh pr create --title X", "https://github.com/org/app/pull/31\n", **worker)
        self.assertEqual(self.data()["data"]["coluna"], "testes")
        self.assertEqual(capture.chosen(self.store, session, include_epic=True), epic)

    def test_subagent_hours_go_to_the_card_of_its_branch_or_nowhere(self):
        other = self.tasks.add("issue", "Outra frente", issue=["Org/App#13"])["id"]
        folder = self.base / "app-13"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "-b", "13-outra", str(folder)],
                       check=True, capture_output=True)
        session = self.run_hook("git status")
        path = capture._session_file(self.store, session)
        capture._write_session(path, dict(capture._read(path, {}),
                                          turno_trabalho=datetime.datetime.now().astimezone().isoformat()))
        with patch.object(hook, "tasks_capture") as capture_call:
            for where, expected in ((folder, [("work", session, None, other, None)]), (self.repo, [])):  # main não diz o card
                for tool, given in (("Edit", dict(file_path=str(where / "a.txt"))), ("Bash", dict(command="python -m unittest"))):
                    capture_call.reset_mock()
                    event = dict(agent_id="a1", cwd=str(where), tool_name=tool, tool_input=given)
                    hook.tasks_work(event, session, given.get("command", ""))
                    self.assertEqual([call.args for call in capture_call.call_args_list], expected, (tool, where))
            capture_call.reset_mock()
            hook.tasks_work(dict(cwd=str(self.repo), tool_name="Edit", tool_input={}), session, "")
            self.assertEqual([call.args for call in capture_call.call_args_list], [("work", session, None, None, None)])

    def test_subagent_card_is_looked_up_only_to_record_once_per_branch_and_offline(self):
        other = self.tasks.add("issue", "Outra frente", issue=["Org/App#13"])["id"]
        folder = self.base / "app-13"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "-b", "13-outra", str(folder)],
                       check=True, capture_output=True)
        session = self.run_hook("git status")
        path = capture._session_file(self.store, session)
        event = dict(agent_id="a1", cwd=str(folder), tool_name="Edit", tool_input=dict(file_path=str(folder / "a.txt")))
        with patch.object(issueflow, "_gh_json") as network, patch.object(TaskStore, "list", autospec=True,
                                                                         side_effect=TaskStore.list) as listing:
            for _ in range(3):
                self.assertEqual(hook.subagent_card(event, "", session), other)
            self.assertEqual(listing.call_count, 1)
        network.assert_not_called()

    def test_subagent_issue_is_not_given_to_the_active_card_of_the_chat(self):
        session = self.run_hook("git status")
        capture.set_active(self.store, session, "issue-agenda", self.cfg)
        command = 'gh issue create --title "Outra coisa" --body x'
        for extra, expected in ((dict(agent_id="a1"), None), ({}, "issue-agenda")):
            event = dict(extra, session_id="sessao", cwd=str(self.repo), tool_name="Bash", tool_input=dict(command=command),
                         hook_event_name="PostToolUse", tool_response=dict(stdout="https://github.com/exemplo/loja/issues/99\n"))
            with patch.object(issueflow, "create_from_issue", side_effect=ValueError("parou aqui")) as create:
                hook.run(event)
            self.assertEqual(create.call_args.kwargs["active"], expected, extra)

    def test_subagent_start_command_does_not_change_the_conversation(self):
        epic = self.tasks.add("issue", "Coordenação", nivel="epico")["id"]
        session = self.run_hook("git status")
        capture.set_active(self.store, session, epic, self.cfg)
        command = "python yabook_tasks.py start issue-agenda"
        for extra, expected in ((dict(agent_id="a1"), epic), ({}, "issue-agenda")):  # a própria conversa continua assumindo
            event = dict(extra, session_id="sessao", cwd=str(self.repo), tool_name="Bash", tool_input=dict(command=command))
            hook.run(dict(event, hook_event_name="PreToolUse"))
            reply = self.tasks.start("issue-agenda", self.root / "local" / "ativa.json")
            hook.run(dict(event, hook_event_name="PostToolUse", tool_response=dict(stdout=json.dumps(reply, ensure_ascii=False))))
            self.assertEqual(capture.active(self.store, session) or capture.chosen(self.store, session, include_epic=True), expected)

    def test_hook_does_not_wait_forever_for_the_data_lock(self):
        self.run_hook("git status")
        held, release = threading.Event(), threading.Event()

        def busy():
            with self.store.lock():
                held.set()
                release.wait(60)

        worker = threading.Thread(target=busy)
        worker.start()
        held.wait(10)
        event = dict(hook_event_name="Stop", session_id="sessao", cwd=str(self.repo), last_assistant_message="Pronto.")
        with patch.object(hook, "LOCK_WAIT", 0.5), patch.object(hook, "spawn_background"), contextlib.redirect_stdout(io.StringIO()):
            done = threading.Thread(target=hook.main, args=([], io.StringIO(json.dumps(event))), daemon=True)
            done.start()
            done.join(30)
        stuck = done.is_alive()
        release.set()  # antes do tearDown, que apaga a pasta
        worker.join()
        done.join()
        self.assertFalse(stuck)

    def test_only_a_real_change_of_the_conversation_folder_swaps_the_active_card(self):
        other = self.tasks.add("issue", "Outra frente", issue=["Org/App#13"])["id"]
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        session = self.run_hook("git status")
        capture.set_active(self.store, session, other, self.cfg)
        (self.repo / "a.txt").write_text("a", encoding="utf-8")
        folder = self.base / "app-13"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", "-b", "13-outra", str(folder)],
                       check=True, capture_output=True)
        capture.set_active(self.store, session, "issue-agenda", self.cfg)
        for command in (f"git -C {folder.as_posix()} checkout -- a.txt", f"git -C {folder.as_posix()} switch 13-outra",
                        f"git worktree add {folder.as_posix()} 13-outra"):
            self.run_hook(command)
            self.assertEqual(capture.chosen(self.store, session), "issue-agenda", command)
        capture.set_active(self.store, session, other, self.cfg)
        for command in ('git commit -m "ajusta switch"', "git log --grep checkout", "git checkout a.txt",
                        "git checkout -- a.txt"):
            self.run_hook(command)
            self.assertEqual(capture.chosen(self.store, session), other, command)
        self.run_hook("git switch 12-agenda")  # a troca na própria pasta continua valendo
        self.assertEqual(capture.chosen(self.store, session), "issue-agenda")

    def test_own_branch_still_takes_the_task(self):
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        with patch.object(hook, "spawn_background"):
            session = self.run_hook("git switch -c 12-agenda", agent_type="revisor")  # `--agent` não é subagente
        self.assertEqual(capture.active(self.store, session), "issue-agenda")

    def test_worktree_target_and_shell_path(self):
        base = str(self.base)
        (self.base / "wt").mkdir()
        self.assertEqual(hook.worktree_target("git worktree add -b 5-x wt main 2>&1", base), str(self.base / "wt"))
        self.assertEqual(hook.worktree_target(f"git -C {base} worktree add --detach wt HEAD", "/"), str(self.base / "wt"))
        self.assertIsNone(hook.worktree_target("git worktree add inexistente 5-x", base))
        self.assertIsNone(hook.worktree_target("git worktree list", base))
        self.assertEqual(hook.shell_path("/c/Users/x", windows=True).as_posix(), "C:/Users/x")
        self.assertEqual(hook.shell_path("'/d/repo'", windows=True).as_posix(), "D:/repo")
        self.assertEqual(hook.shell_path("/c/Users/x", windows=False).as_posix(), "/c/Users/x")

    def test_hook_moves_task_on_branch_pr_and_merge(self):
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        session = self.run_hook("git switch -c 12-agenda")
        self.assertEqual(self.data()["data"]["coluna"], "andamento")
        self.assertEqual(capture.active(self.store, session), "issue-agenda")
        with patch.object(hook, "spawn_background") as opened:  # o processo de verdade seguraria a trava na limpeza
            self.run_hook("gh pr create --base main --title X", "https://github.com/org/app/pull/30\n")
        self.assertEqual(opened.call_args[0][0][-2:], ["--tasks-pr-opened", "https://github.com/org/app/pull/30"])
        self.assertEqual(self.data()["data"]["coluna"], "testes")
        with patch.object(hook, "spawn_background") as popen:
            self.run_hook("gh pr merge 30 --squash")
        args = popen.call_args[0][0]
        self.assertEqual(args[args.index("--pr") + 1], "30")
        with patch("tasks_runtime.issueflow.subprocess.run") as run:
            url = "https://github.com/org/app/pull/30"
            body = ("## Resumo rápido\n\nEntrega confirmada.\n\n"
                    "<details>\n<summary>Informações para IA</summary>\n\nValidação realizada.\n</details>")
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(dict(
                state="MERGED", headRefName="12-agenda", url=url, number=30, title="Entregar agenda", body=body)), "")
            with patch("tasks_runtime.issueflow.repo_of", return_value="org/app"), \
                    patch("tasks_runtime.issueflow._closing_refs", return_value=([], False)):
                info = issueflow.merged_pr(self.repo, 30)
                (ref,), report = issueflow._refs_of(self.repo, info), info["report"]
            self.assertEqual(ref, "org/app#12")
            self.assertIn("## Informações para IA\n\nValidação realizada.", report)
            self.assertIn(f"[PR #30]({url})", report)
            self.assertNotIn("<details>", report)
            issueflow.advance(self.store, self.cfg, ref, "integrado", pr="#30", relatorio=report)
            self.assertEqual(self.data()["data"]["relatorio_conclusao"], report)
            revision = self.data()["revision"]
            issueflow.advance(self.store, self.cfg, ref, "integrado", pr="#30", relatorio="Outro relatório")
            self.assertEqual(self.data()["revision"], revision)
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(dict(state="OPEN", headRefName="12-agenda")), "")
            self.assertIsNone(issueflow.merged_pr(self.repo, 30))

    def conclude(self, numbers=(), base="main", pr=30, branch="12-agenda", repo="org/app", **kwargs):
        """Conclui um PR integrado que encerra as issues informadas, com as respostas do GitHub simuladas."""
        view = dict(state="MERGED", headRefName=branch, url=f"https://github.com/org/app/pull/{pr}",
                    number=pr, title="Entrega", body="Cita #15 sem encerrar.")
        nodes = [dict(number=number, repository=dict(nameWithOwner=repo)) for number in numbers]
        closing = dict(data=dict(repository=dict(defaultBranchRef=dict(name="main"), pullRequest=dict(
            baseRefName=base, closingIssuesReferences=dict(nodes=nodes)))))
        real = subprocess.run

        def run(args, **options):
            if args[0] != "gh":
                return real(args, **options)
            answer = view if args[1] == "pr" else closing if "closingIssuesReferences" in " ".join(args) else None
            return subprocess.CompletedProcess(args, 0 if answer else 1, json.dumps(answer), "")
        with patch.object(issueflow.subprocess, "run", side_effect=run):
            return issueflow.conclude_pr(self.store, self.cfg, self.repo, pr, **kwargs)

    def column(self, ref):
        return issueflow.find(self.store, ref)["data"]["coluna"]

    def test_merge_concludes_every_issue_closed_by_the_pr(self):
        for number in (13, 14, 15):
            self.tasks.add("issue", f"Issue {number}", issue=[f"org/app#{number}"], coluna="testes")
        result = self.conclude([13, 12, 14, 99], coverage="parcial")
        self.assertEqual((result["id"], result["movida"]), ("issue-agenda", True))  # a da branch é a principal
        self.assertEqual([item["id"] for item in result["outras"]], ["issue-issue-13", "issue-issue-14", None])
        self.assertEqual([self.column(f"org/app#{n}") for n in (12, 13, 14)], ["concluido"] * 3)
        self.assertEqual(self.column("org/app#15"), "testes")  # só citada no texto
        self.assertEqual(self.data()["data"]["cobertura_estimativa"], "parcial")
        self.assertNotIn("cobertura_estimativa", self.store.get("issue-issue-13")["data"])

    def test_merge_keeps_concluded_and_reopened_cards(self):
        self.tasks.add("issue", "Pronta", issue=["org/app#13"], coluna="concluido")
        self.tasks.add("issue", "Reaberta", issue=["org/app#14"], coluna="testes")
        done = self.store.get("issue-pronta")["revision"]
        result = self.conclude([12, 13, 14])
        self.assertEqual(self.store.get("issue-pronta")["revision"], done)
        self.assertEqual([item.get("motivo") for item in result["outras"]], ["Card concluído, arquivado ou de outra pessoa não muda", None])
        for task in ("issue-agenda", "issue-reaberta"):
            self.tasks.edit(task, dict(coluna="andamento"))
        self.conclude([12, 14])
        self.assertEqual([self.column(f"org/app#{n}") for n in (12, 14)], ["andamento"] * 2)
        self.conclude([12, 14], pr=31)  # outro PR encerra o retrabalho
        self.assertEqual([self.column(f"org/app#{n}") for n in (12, 14)], ["concluido"] * 2)

    def test_merge_concludes_child_before_its_story(self):
        story = self.tasks.add("issue", "História", nivel="historia", issue=["org/app#13"], coluna="testes")["id"]
        self.tasks.add("issue", "Filha", pai=story, issue=["org/app#14"], coluna="testes")
        self.conclude([13, 14], branch="13-historia")
        self.assertEqual([self.column(f"org/app#{n}") for n in (13, 14)], ["concluido"] * 2)

    def test_merge_falls_back_to_the_branch_issue(self):
        self.tasks.add("issue", "Outra", issue=["org/app#13"], coluna="testes")
        self.conclude([13], base="versao-2")  # fora da branch padrão o GitHub não encerra nada
        self.assertEqual([self.column(f"org/app#{n}") for n in (12, 13)], ["backlog", "testes"])  # sem encerrar, é parcial
        self.assertIsNone(self.conclude([], branch="sem-numero")["id"])

    def test_one_failure_does_not_stop_the_other_cards(self):
        self.tasks.add("issue", "Outra", issue=["org/app#13"], coluna="testes")
        advance = issueflow._advance_task

        def fail(store, cfg, task, *args, **kwargs):
            if task["data"]["id"] == "issue-agenda":
                raise issueflow.Conflict("mudou")
            return advance(store, cfg, task, *args, **kwargs)
        with patch.object(issueflow, "_advance_task", side_effect=fail), self.assertRaises(issueflow.Conflict):
            self.conclude([12, 13])
        self.assertEqual(self.column("org/app#13"), "concluido")

    def test_partial_pr_is_recorded_without_concluding(self):
        """#918: o PR #911 não encerrava a #750, e o número da branch concluiu o card."""
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao", pr="https://github.com/org/app/pull/30")
        for _ in range(2):
            result = self.conclude([])
        card = self.data()
        self.assertEqual((result["movida"], card["data"]["coluna"]), (False, "testes"))
        self.assertEqual(card["body"].count("Entrega parcial: PR #30 integrado"), 1)
        self.assertNotIn("relatorio_conclusao", card["data"])
        self.assertEqual("Dizer o que ainda falta depois do PR #30", card["data"]["proximo_passo"])
        self.tasks.edit("issue-agenda", dict(coluna="andamento"))  # continuar a issue não é ajuste
        self.assertEqual(self.column("org/app#12"), "andamento")
        self.conclude([12], pr=31)
        self.assertEqual(self.column("org/app#12"), "concluido")

    def test_unknown_closing_issues_do_not_conclude_by_the_branch(self):
        """Sem a resposta do GitHub não dá para saber se o PR é parcial: a conciliação conclui depois."""
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao", pr="https://github.com/org/app/pull/30")
        with patch.object(issueflow, "_gh_json", return_value=None), patch.object(issueflow.time, "sleep"):
            self.conclude([])
        self.assertEqual(self.column("org/app#12"), "testes")

    def test_one_failed_query_does_not_lose_the_merge_outside_the_default_branch(self):
        """Fora da branch padrão o PR não encerra a issue, e a conciliação nunca o acharia."""
        pull = dict(baseRefName="versao-2", closingIssuesReferences=dict(nodes=[]))
        answer = dict(data=dict(repository=dict(defaultBranchRef=dict(name="main"), pullRequest=pull)))
        with patch.object(issueflow, "_gh_json", side_effect=[None, answer]), patch.object(issueflow.time, "sleep"):
            self.assertEqual(issueflow._closing_refs("org/app", 30), ([], False))
        with patch.object(issueflow, "_gh_json", return_value=None), patch.object(issueflow.time, "sleep"):
            self.assertEqual(issueflow._closing_refs("org/app", 30), (None, False))

    def test_closing_issues_are_read_from_an_answer_with_partial_errors(self):
        nodes = [dict(number=12, repository=dict(nameWithOwner="org/app")), None]
        pull = dict(baseRefName="main", closingIssuesReferences=dict(nodes=nodes))
        answer = dict(data=dict(repository=dict(defaultBranchRef=dict(name="main"), pullRequest=pull)), errors=[{}])
        run = subprocess.CompletedProcess([], 1, json.dumps(answer), "")
        failed = subprocess.CompletedProcess([], 1, json.dumps(dict(data=None, errors=[{}])), "")
        with patch.object(issueflow.subprocess, "run", return_value=run), patch.object(issueflow.time, "sleep"):
            self.assertEqual(issueflow._closing_refs("org/app", 30), (["org/app#12"], True))
        with patch.object(issueflow.subprocess, "run", return_value=failed), patch.object(issueflow.time, "sleep"):
            self.assertEqual(issueflow._closing_refs("org/app", 30), (None, False))

    def moves(self, task="issue-agenda"):
        return [event["para"] for event in issueflow.events.read_all(self.root)
                if event.get("acao") == "mover" and event.get("tarefa") == task]

    def test_merge_of_an_unseen_pr_goes_through_every_column(self):
        self.conclude([12])
        self.assertEqual(self.moves(), ["andamento", "testes", "concluido"])
        self.assertIn("Etapas registradas junto com o PR: Em andamento, Testes.", self.data()["body"])

    def test_ticket_columns_stay_with_the_agent(self):
        parent = self.tasks.add("demanda", "Chamado", demanda="123456", nivel="epico")["id"]
        self.tasks.edit("issue-agenda", dict(pai=parent, proximo_passo="Aplicar no cliente"))
        issueflow.advance(self.store, self.cfg, "org/app#12", "inicio", branch="12-agenda", session="s1", automatic=True)
        self.assertEqual(capture.active(self.store, "s1"), "issue-agenda")  # o vínculo da conversa continua
        self.conclude([12])
        card = self.data()
        self.assertEqual((self.moves(), card["data"]["coluna"]), ([], "backlog"))
        self.assertEqual(card["data"]["proximo_passo"], "Aplicar no cliente")
        self.assertIn("Integrado no PR #30.", card["body"])
        with patch.object(issueflow, "_gh_json", side_effect=AssertionError("chamado não é consultado")):
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        issueflow.advance(self.store, self.cfg, "org/app#12", "revisao")  # pedido do agente continua movendo
        self.assertEqual(self.column("org/app#12"), "testes")

    def board_with_adjustments(self):
        board = self.root / "quadro.yml"
        if "id: ajustes" not in board.read_text(encoding="utf-8"):
            board.write_text(board.read_text(encoding="utf-8").rstrip() + "\n  - {id: ajustes, nome: Ajustes, papel: ativo}\n",
                             encoding="utf-8")

    def test_return_from_validation_goes_to_adjustments_except_for_the_person_and_tickets(self):
        self.board_with_adjustments()
        self.tasks.edit("issue-agenda", dict(coluna="testes"))
        result = self.tasks.edit("issue-agenda", dict(coluna="andamento"))
        self.assertEqual(result["coluna"], "ajustes")
        self.assertIn("para Ajustes", self.data()["body"])
        self.tasks.edit("issue-agenda", dict(coluna="testes"))
        Tasks(self.store, self.cfg, origem="quadro").edit("issue-agenda", dict(coluna="andamento"))
        self.assertEqual(self.column("org/app#12"), "andamento")
        self.tasks.edit("issue-agenda", dict(coluna="testes", demanda="123456"))
        self.tasks.edit("issue-agenda", dict(coluna="andamento"))
        self.assertEqual(self.column("org/app#12"), "andamento")

    def facts(self, number=12, branch="12-agenda", created="2999-01-01T00:00:00Z", **pr):
        """Issue aberta com a branch `n-...` no GitHub e, se informado, o PR dela."""
        pull = dict(dict(number=40, url="https://github.com/org/app/pull/40", title="Agenda", body="", state="OPEN",
                         createdAt=created, mergedAt=None), **pr)
        return dict(data=dict(repository={
            f"i{number}": dict(state="OPEN", closedByPullRequestsReferences=dict(nodes=[])),
            f"b{number}": dict(nodes=[dict(name=branch, associatedPullRequests=dict(nodes=[pull] if pr is not None and created else []))])}))

    def test_branch_and_pr_made_outside_the_conversation_move_the_card_once(self):
        self.board_with_adjustments()
        with patch.object(issueflow, "_gh_json", return_value=self.facts(created=None)):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.column("org/app#12"), "andamento")
        self.assertFalse((self.root / "local" / "ativa.json").exists())  # não troca a tarefa de nenhuma conversa
        with patch.object(issueflow, "_gh_json", return_value=self.facts()):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
            self.assertEqual(self.column("org/app#12"), "testes")
            self.tasks.edit("issue-agenda", dict(coluna="andamento"))
            self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))  # o mesmo PR não tira de Ajustes
        self.assertEqual(self.column("org/app#12"), "ajustes")

    def test_only_a_merge_after_the_return_concludes_a_card_in_adjustments(self):
        self.board_with_adjustments()
        self.tasks.edit("issue-agenda", dict(coluna="testes"))
        self.tasks.edit("issue-agenda", dict(coluna="ajustes"))
        returned = [event["ts"] for event in issueflow.events.read_all(self.root) if event.get("para") == "ajustes"][0]
        for merged, column in ((returned, "ajustes"), ("2999-01-01T00:00:00Z", "concluido")):
            with patch.object(issueflow, "_gh_json", return_value=self.closed_issues(i12=("CLOSED", merged))):
                issueflow.reconcile_merges(self.store, self.cfg)
            self.assertEqual(self.column("org/app#12"), column)

    def test_outside_facts_never_undo_the_person_or_revive_a_delivered_branch(self):
        delivered = self.facts(state="MERGED", mergedAt="2026-12-18T00:00:00Z")
        for answer in (delivered, self.facts(number=12, branch="112-outra", created=None)):
            with patch.object(issueflow, "_gh_json", return_value=answer):
                self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        board = Tasks(self.store, self.cfg, origem="quadro")
        board.edit("issue-agenda", dict(coluna="andamento"))
        board.edit("issue-agenda", dict(coluna="backlog"))
        for answer in (self.facts(created=None), self.facts(created="2020-01-01T00:00:00Z")):
            with patch.object(issueflow, "_gh_json", return_value=answer):
                self.assertFalse(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.column("org/app#12"), "backlog")

    def test_opened_pr_moves_every_issue_it_will_close(self):
        self.tasks.add("issue", "Outra", issue=["org/app#13"])
        self.tasks.add("issue", "Pronta", issue=["org/app#14"], coluna="concluido")
        url = "https://github.com/org/app/pull/30"
        with patch.object(issueflow, "_closing_refs", return_value=(["org/app#12", "org/app#13", "org/app#14"], True)):
            self.assertEqual(len(issueflow.opened_pr(self.store, self.cfg, url)), 2)
        self.assertEqual([self.column(f"org/app#{n}") for n in (12, 13, 14)], ["testes", "testes", "concluido"])
        with patch.object(hook, "spawn_background") as spawn:
            self.run_hook("gh pr create --base main --title X", url + "\n")
        self.assertEqual(spawn.call_args.args[0][-2:], ["--tasks-pr-opened", url])

    def test_automatic_merge_is_awaited_in_background(self):
        with patch.object(hook, "spawn_background") as spawn:
            self.run_hook("gh pr merge --auto --squash 30; ls")
            self.assertIn("--aguardar-merge", spawn.call_args.args[0])
            self.run_hook("gh pr merge 30 --squash; echo --auto")
            self.assertNotIn("--aguardar-merge", spawn.call_args.args[0])
        waits = []
        with patch.object(issueflow, "merged_pr", side_effect=[None, None, dict(
                closed=["org/app#12"], url="u", headRefName="12-agenda", body="", report="Relatório", stable=True)]):
            issueflow.conclude_pr(self.store, self.cfg, self.repo, 30, wait=90, sleep=waits.append)
        self.assertEqual((waits, self.column("org/app#12")), ([30, 30], "concluido"))
        with patch.object(issueflow, "merged_pr", return_value=None) as check:
            issueflow.conclude_pr(self.store, self.cfg, self.repo, 31, wait=60, sleep=waits.append)
        self.assertEqual(check.call_count, 3)

    def test_worktree_with_shell_variable_starts_the_task_by_its_branch(self):
        subprocess.run(["git", "-C", str(self.repo), "branch", "12-agenda"], check=True)
        self.run_hook('W=../app-12; git worktree add "$W" 99-inexistente')
        self.assertEqual(self.column("org/app#12"), "backlog")
        with patch.object(hook, "spawn_background"):
            self.run_hook('W=../app-12; git worktree add "$W" 12-agenda')
        self.assertEqual(self.column("org/app#12"), "andamento")

    def test_end_of_turn_schedules_the_check_every_five_minutes(self):
        command = [sys.executable, str(Path(hook.__file__)), "--tasks-reconcile-merges", "--tasks-moves-only"]
        with patch.object(hook, "spawn_background") as spawn:
            hook.tasks_schedule_moves()
            spawn.assert_called_once_with(command)
            with patch.object(issueflow, "reconcile_merges", return_value=False), \
                    patch.object(hook, "tasks_missing_cards") as cards, patch("tasks_runtime.flow.refresh"):
                hook.tasks_reconcile_merges(moves_only=True)
                cards.assert_not_called()
                hook.tasks_schedule_moves()
                spawn.assert_called_once()
                hook.tasks_reconcile_merges()  # a conferência leve não adia a de cards que faltam
                cards.assert_called_once()

    def test_gitea_open_and_partial_prs_follow_the_same_rule(self):
        ref = "https://git.exemplo.local/org/app/issues/5"
        self.tasks.add("issue", "No Gitea", issue=[ref])
        pull = dict(html_url="https://git.exemplo.local/org/app/pulls/9", created_at="2999-01-01T00:00:00Z", body="",
                    head=dict(ref="5-ajuste"))
        with patch.object(issueflow, "_gh_json", return_value=None), \
                patch.object(issueflow.gitea, "issue", return_value=dict(state="open")), \
                patch.object(issueflow.gitea, "request", return_value=[pull]):
            self.assertTrue(issueflow.reconcile_merges(self.store, self.cfg))
        self.assertEqual(self.column(ref), "testes")
        subprocess.run(["git", "-C", str(self.repo), "remote", "set-url", "origin", "https://git.exemplo.local/org/app.git"], check=True)
        info = dict(pull, merged=True, title="Parte", base=dict(ref="main", repo=dict(default_branch="main")))
        with patch.object(issueflow.gitea, "repo_from_remote", return_value=("https://git.exemplo.local", "org/app")), \
                patch.object(issueflow.gitea, "request", side_effect=lambda origin, path, **k: info if "/pulls/" in path else dict(state="open")):
            issueflow.conclude_pr(self.store, self.cfg, self.repo, 9)
        self.assertEqual(self.column(ref), "testes")

    def test_gitea_merge_reads_every_closes_line(self):
        subprocess.run(["git", "-C", str(self.repo), "remote", "set-url", "origin", "https://git.exemplo.local/org/app.git"], check=True)
        body = "## Resumo\n\nTrata a #7 e não a encerra.\n\nCloses #4, closes #5\n- Closes: #6\n"
        info = dict(merged=True, body=body, html_url="https://git.exemplo.local/org/app/pulls/9", title="Entrega",
                    head=dict(ref="5-ajuste"))
        with patch.object(issueflow.gitea, "repo_from_remote", return_value=("https://git.exemplo.local", "org/app")), \
                patch.object(issueflow.gitea, "request", return_value=info):
            def numbers():
                return [ref.rsplit("/", 1)[1] for ref in issueflow._refs_of(self.repo, issueflow.merged_pr(self.repo, 9))]
            self.assertEqual(numbers(), ["5", "4", "6"])
            info["body"] = "Trata a #7."
            self.assertEqual(numbers(), ["5"])

    def project_answer(self, *issues, config='{"project_id": "P1"}', more=None):
        """Resposta do GitHub com as issues abertas: (número, autor, responsável, project, horas de idade)."""
        now = datetime.datetime.now(datetime.timezone.utc)
        nodes = [dict(number=number, createdAt=(now - datetime.timedelta(hours=age)).isoformat(), author=dict(login=author),
                      assignees=dict(nodes=[dict(login=assignee)] if assignee else []),
                      projectItems=dict(nodes=[dict(isArchived=project == "arquivado", project=dict(
                          id="P1" if project == "arquivado" else project))] if project else []))
                 for number, author, assignee, project, age in issues]
        return dict(viewer=dict(login="Eu"), repository=dict(
            nameWithOwner="org/app", object=config and dict(text=config),
            issues=dict(pageInfo=dict(hasNextPage=bool(more), endCursor=more), nodes=nodes)))

    def test_missing_cards_only_takes_the_persons_issues_of_the_configured_project(self):
        self.tasks.add("issue", "Arquivada", issue=["org/app#30"], coluna="arquivado")
        answer = self.project_answer(
            (12, "eu", None, "P1", 5), (30, "eu", None, "P1", 5),  # com card, mesmo arquivado ou com outra caixa
            (31, "eu", None, "P1", 5), (32, "outra", "EU", "P1", 5),  # criada por mim; atribuída a mim
            (33, "outra", "outra", "P1", 5), (34, "eu", None, "P2", 5), (35, "eu", None, None, 5),
            (36, "eu", None, "arquivado", 5), (37, "eu", None, "P1", 0.5))
        self.assertEqual(issueflow.missing_cards(self.store, lambda *a, **k: answer), ["org/app#31", "org/app#32"])
        for config in (None, "{}", "inválido"):
            other = dict(answer, repository=dict(answer["repository"], object=config and dict(text=config)))
            self.assertEqual(issueflow.missing_cards(self.store, lambda *a, **k: other), [])
        pages = [self.project_answer((31, "eu", None, "P1", 5), more="c1"), self.project_answer((32, "eu", None, "P1", 5))]
        seen = []
        self.assertEqual(issueflow.missing_cards(self.store, lambda q, after=None, **k: seen.append(after) or pages[len(seen) - 1]),
                         ["org/app#31", "org/app#32"])
        self.assertEqual(seen, [None, "c1"])

        def offline(*args, **options):
            raise OSError("sem rede")
        self.assertEqual(issueflow.missing_cards(self.store, offline), [])

    def test_missing_card_gets_size_and_parent_once(self):
        epic = self.tasks.add("issue", "Épico", nivel="epico", issue=["org/app#7"])["id"]
        answer = self.project_answer((31, "eu", None, "P1", 5))

        def gh(args, **options):
            if "graphql" in args:
                return dict(data=dict(repository=dict(issue=dict(parent=dict(number=7)))))
            return dict(id="I31", url="https://github.com/org/app/issues/31", title="Fora do fluxo", body="Texto")
        with patch.object(issueflow, "_gh_json", side_effect=gh), patch.object(issueflow, "issue_size", return_value=2):
            created = issueflow.create_missing_cards(self.store, self.cfg, query=lambda *a, **k: answer)
            self.assertEqual(issueflow.create_missing_cards(self.store, self.cfg, query=lambda *a, **k: answer), [])
        task = self.store.get(created[0])
        self.assertEqual((task["data"]["issue"], task["data"]["size"], task["data"]["pai"], task["data"]["coluna"]),
                         (["org/app#31"], 2, epic, "backlog"))
        self.assertIn("Card criado na conciliação", task["body"])

    def test_missing_card_without_size_does_not_promise_new_attempts(self):
        answer = self.project_answer((31, "eu", None, "P1", 5))
        info = dict(id="I31", url="https://github.com/org/app/issues/31", title="Sem Size", body="Texto")
        with patch.object(issueflow, "_gh_json", side_effect=lambda args, **k: None if "graphql" in args else info), \
                patch.object(issueflow, "issue_size", return_value=None):
            created = issueflow.create_missing_cards(self.store, self.cfg, query=lambda *a, **k: answer)
        self.assertIn("SizeSync[conciliacao]: falhou (size_indisponivel)", self.store.get(created[0])["body"])

    def test_missing_card_waits_for_the_other_machine(self):
        answer = self.project_answer((31, "eu", None, "P1", 5))
        arrived = lambda: self.tasks.add("issue", "Criada em casa", issue=["org/app#31"])
        with patch.object(issueflow, "register_issue") as register:
            self.assertEqual(issueflow.create_missing_cards(self.store, self.cfg, arrived, lambda *a, **k: answer), [])
            register.assert_not_called()
        none = self.project_answer((12, "eu", None, "P1", 5))
        issueflow.create_missing_cards(self.store, self.cfg, self.fail, lambda *a, **k: none)  # nada falta: não sincroniza

    def test_failed_sync_creates_nothing_and_keeps_the_reconciliation_running(self):
        cfg = dict(self.cfg, repository="org/tarefas")
        with patch.object(issueflow, "missing_cards", return_value=["org/app#31"]), \
                patch("tasks_runtime.commands.sync", side_effect=ValueError("conflito")), \
                patch.object(issueflow, "register_issue") as register, patch.object(hook, "record_stats") as stats:
            hook.tasks_missing_cards(self.store, cfg)
        register.assert_not_called()
        self.assertEqual(stats.call_args.kwargs["result"], "erro")

    def epic_with_stories(self, *stories):
        """Épico com histórias (coluna, repositórios das issues filhas); devolve os ids."""
        epic = self.tasks.add("tarefa", "Épico do produto", nivel="epico")["id"]
        created = []
        for position, (column, *repositories) in enumerate(stories):
            story = self.tasks.add("tarefa", f"História {position}", pai=epic)["id"]
            for repository in repositories:
                number = 100 + len(self.store.list())
                ref = f"{repository}/issues/{number}" if repository.startswith("http") else f"{repository}#{number}"
                self.tasks.add("issue", f"Anterior {number}", pai=story, issue=[ref], coluna="concluido")
            if column:
                self.tasks.edit(story, dict(coluna=column))
            created.append(story)
        return epic, created

    def issue_in_conversation(self, active, ref="org/app#900"):
        """Cria a issue numa conversa ligada a `active`; devolve a tarefa e o aviso do hook."""
        capture.set_active(self.store, "s1", active)
        repository, number = ref.split("#")
        event = dict(cwd=str(self.repo), tool_name="Bash", tool_input=dict(command="gh issue create --title Nova"),
                     tool_response=dict(stdout=f"https://github.com/{repository}/issues/{number}"))
        with patch.object(hook, "spawn_background"), \
                patch.object(issueflow, "_gh_json", return_value=dict(title=f"Assunto inédito {number}")):
            notice = hook.tasks_issue_flow(event, "s1")
        return issueflow.find(self.store, ref)["data"], notice

    def test_new_issue_joins_the_only_open_story_of_the_repository(self):
        epic, (story, other, done) = self.epic_with_stories(
            (None, "org/app"), (None, "org/other"), ("concluido", "org/app"))
        task, notice = self.issue_in_conversation(epic)
        self.assertEqual((task["pai"], task["nivel"], task["coluna"]), (story, "tarefa", "backlog"))
        self.assertNotIn("sem épico", notice)
        self.assertEqual(self.store.get(done)["data"]["coluna"], "concluido")

    def test_new_issue_goes_to_the_epic_when_there_is_no_single_open_story(self):
        epic, stories = self.epic_with_stories((None, "org/app"), (None, "org/app"))
        task, notice = self.issue_in_conversation(epic)
        self.assertEqual((task["pai"], task["nivel"]), (epic, "historia"))
        self.assertNotIn("sem épico", notice)
        # Uma história aberta que é a própria issue também conta: não há uma história certa.
        self.tasks.edit(stories[1], dict(coluna="concluido"))
        self.assertEqual(self.issue_in_conversation(epic, "org/app#901")[0]["pai"], epic)
        self.assertEqual(self.issue_in_conversation(stories[0], "org/app#902")[0]["pai"], stories[0])

    def test_new_issue_never_reopens_a_finished_story_or_epic(self):
        epic, (story,) = self.epic_with_stories(("concluido", "org/app"))
        self.assertEqual(self.issue_in_conversation(epic)[0]["pai"], epic)
        self.assertEqual(self.issue_in_conversation(story, "org/app#901")[0]["pai"], epic)
        self.tasks.edit(epic, dict(coluna="concluido"))
        self.assertEqual(self.issue_in_conversation(epic, "org/app#902")[0]["pai"], epic)
        self.assertEqual({self.store.get(item)["data"]["coluna"] for item in (story, epic)}, {"concluido"})

    def test_issue_of_a_secondary_repository_stays_out_of_the_epic(self):
        forge = "http://git.exemplo:3000/org/app"
        for main in ("org/main", forge):
            with self.subTest(main=main):
                epic, (_, story) = self.epic_with_stories((None, main, main, main), ("concluido", "org/outro", "org/outro"))
                number = 900 if main == forge else 901
                task, notice = self.issue_in_conversation(epic, f"org/outro#{number}")
                self.assertNotIn("pai", task)
                self.assertIn("ficou sem épico", notice)
                self.assertIn("task edit @", notice)
                self.assertEqual(self.store.get(story)["data"]["coluna"], "concluido")

    def test_issue_created_in_the_terminal_tells_the_front_to_choose_a_plan(self):
        epic, _ = self.epic_with_stories((None,))
        fronts.define(self.store, "+Loja")
        with patch.object(Tasks, "front_owner", return_value=dict(frente_dona="loja")):
            self.assertNotIn("fora dos planos", self.issue_in_conversation(epic)[1])  # frente que não usa plano
            fronts.include(self.store, "+Loja", "issue-agenda")
            task, notice = self.issue_in_conversation(epic, "org/app#901")
        self.assertIn("@%d está fora dos planos da +Loja" % task["numero"], notice)

    def test_epic_without_issues_accepts_any_repository(self):
        epic, _ = self.epic_with_stories((None,))
        self.assertEqual(self.issue_in_conversation(epic)[0]["pai"], epic)
        archived, _ = self.epic_with_stories()
        self.tasks.edit(archived, dict(coluna="arquivado"))
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Outro assunto")):
            created = issueflow.create_from_issue(self.store, self.cfg, "org/app#901", session_context=archived)
        self.assertNotIn("pai", self.store.get(created)["data"])

    def test_hook_creates_one_backlog_task_without_changing_focus_then_branch_advances_it(self):
        self.tasks.edit("issue-agenda", dict(nivel="epico"))
        self.tasks.start("issue-agenda", self.root / "local" / "ativa.json")
        parent = dict(data=dict(repository=dict(issue=dict(parent=dict(number=12)))))
        info = dict(title="Nova história", body=description_model())
        with patch.object(hook, "spawn_background") as spawn, \
             patch.object(issueflow, "_gh_json", side_effect=[info, parent, parent]), \
             patch.object(issueflow, "issue_size", return_value=3):
            session = self.run_hook("gh issue create --title Nova", "https://github.com/org/app/issues/13\n")
            worker = spawn.call_args.args[0]
            self.assertEqual(worker[2:], ["--tasks-created", "org/app#13", "--tasks-source", "hook_issue_create"])
            self.assertEqual(hook.main(worker[2:]), 0)
        task = issueflow.find(self.store, "org/app#13")["data"]
        self.assertEqual((task["coluna"], task["pai"], task["nivel"], task["size"]),
                         ("backlog", "issue-agenda", "historia", 3))
        self.assertEqual(description_issues(task["descricao"]), [])
        self.assertIsNone(capture.active(self.store, session))
        with patch.object(issueflow, "_gh_json") as query, patch.object(issueflow, "issue_size", return_value=3):
            hook.main(worker[2:])
            query.assert_not_called()
        self.assertEqual(len(self.store.list()), 2)
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "13-nova"], check=True)
        with patch.object(hook, "spawn_background"):
            self.run_hook("git switch -c 13-nova")
        self.assertEqual(issueflow.find(self.store, "org/app#13")["data"]["id"], task["id"])
        self.assertEqual(self.store.get(task["id"])["data"]["coluna"], "andamento")
        self.assertEqual(capture.active(self.store, session), task["id"])

    def test_cli_creates_without_phase_and_fills_late_project_metadata(self):
        self.tasks.edit("issue-agenda", dict(nivel="epico"))
        args = yabook_tasks.build_parser().parse_args([
            "--config", str(hook.config_path()), "issue", "--criar", "--ref", "org/app#14",
        ])
        info = dict(title="Preparar entrega", body="Detalhe original da issue")
        with patch.object(issueflow, "_gh_json", side_effect=[info, None]), \
                patch.object(issueflow, "issue_size", return_value=None), patch.object(hook, "spawn_background") as spawn:
            first = yabook_tasks.run(args)
        self.assertEqual(first["coluna"], "backlog")
        self.assertEqual(first["status"], "pendente")
        self.assertFalse(first["concluido"])
        self.assertTrue(first["worker_agendado"])
        self.assertEqual(spawn.call_args.args[0][2:], ["--tasks-created", "org/app#14", "--tasks-source", "cli_issue_create"])
        self.assertFalse((self.root / "local" / "ativa.json").exists())
        data = self.store.get(first["id"])["data"]
        self.assertEqual(data["descricao"], "## Resumo rápido\n\nDetalhe original da issue")
        issueflow.record_size_sync(self.store, self.cfg, "org/app#14", "cli_issue_create",
                                   dict(status="pendente", motivo="size_indisponivel"))
        parent = dict(data=dict(repository=dict(issue=dict(parent=dict(number=12)))))
        with patch.object(issueflow, "_gh_json", return_value=parent), patch.object(issueflow, "issue_size", return_value=2):
            second = yabook_tasks.run(args)
        self.assertEqual((second["id"], second["criada"], second["size"]), (first["id"], None, 2))
        self.assertEqual(second["status"], "sincronizado")
        self.assertTrue(second["concluido"])
        self.assertEqual(self.store.get(first["id"])["data"]["pai"], "issue-agenda")
        self.assertEqual(len(self.store.list()), 2)
        body = self.store.get(first["id"])["body"]
        self.assertEqual(body.count("SizeSync[cli_issue_create]: pendente"), 1)
        self.assertEqual(body.count("SizeSync[cli_issue_create]: Size 2 confirmado"), 1)

    def test_size_sync_preserves_manual_size_and_reports_project_mismatch(self):
        Tasks(self.store, self.cfg, origem="quadro").edit("issue-agenda", {"size": 1})
        with patch.object(issueflow, "issue_size", return_value=2):
            result = issueflow.register_issue(self.store, self.cfg, "Org/App#12", source="cli_issue_create")
        self.assertEqual((result["status"], result["motivo"], result["concluido"]),
                         ("falhou", "size_manual_divergente", False))
        self.assertEqual(self.data()["data"]["size"], 1)
        self.assertIn("SizeSync[cli_issue_create]: o Size manual diverge do Project", self.data()["body"])

    def test_create_worker_logs_network_failure_without_failing_turn(self):
        with patch.object(issueflow, "_gh_json", return_value=None), patch.object(hook, "record_stats") as stats:
            self.assertEqual(hook.main(["--tasks-created", "org/app#17"]), 0)
        self.assertEqual(stats.call_args.args[0], "tasks.issue.create")
        self.assertEqual(stats.call_args.kwargs["result"], "erro")
        self.assertIsNone(issueflow.find(self.store, "org/app#17"))
        with patch.object(hook, "spawn_background") as spawn:
            self.run_hook("gh issue create --title Inválida", "Nenhuma issue criada")
            spawn.assert_not_called()

    def test_branch_reports_failure_to_create_missing_task(self):
        event = dict(cwd=str(self.repo), tool_input=dict(command="git switch -c 17-nova"))
        with patch.object(issueflow, "_git", return_value="17-nova"), \
             patch.object(issueflow, "ref_from_branch", return_value="org/app#17"), \
             patch.object(issueflow, "create_from_issue", return_value=None):
            self.assertIn("não foi possível criar ou avançar", hook.tasks_issue_flow(event, "s1"))

    def test_active_origin_is_reused_by_issue_worker_and_branch(self):
        for worker_first, number in ((True, 21), (False, 22)):
            with self.subTest(worker_first=worker_first):
                title = f"Validar relatório {number}"
                original = self.tasks.add("tarefa", title, descricao=description_model(), size=3)
                self.tasks.start(original["id"], self.root / "local" / "ativa.json")
                capture.set_active(self.store, self.run_hook("git status"), original["id"], self.cfg)
                ref = f"org/app#{number}"
                branch = f"{number}-relatorio"
                with patch.object(hook, "spawn_background") as spawn, \
                     patch.object(issueflow, "_gh_json", side_effect=lambda args: dict(title=title) if args[0] == "issue" else None), \
                     patch.object(issueflow, "issue_size", return_value=None), patch.object(hook, "SIZE_RETRIES", (0, 0, 0)):
                    self.run_hook("gh issue create --title Relatório", f"https://github.com/org/app/issues/{number}")
                    worker = spawn.call_args.args[0][2:]
                    if worker_first:
                        hook.main(worker)
                    subprocess.run(["git", "-C", str(self.repo), "switch", "-qc", branch], check=True)
                    before = len(self.store.list())
                    self.run_hook(f"git switch {branch}")
                    hook.main(worker)
                self.assertEqual(len(self.store.list()), before)
                self.assertEqual(issueflow.find(self.store, ref)["data"]["id"], original["id"])
                self.assertEqual(self.store.get(original["id"])["data"]["coluna"], "andamento")

    def test_issue_hook_links_explicit_origin_without_changing_focus(self):
        origin = self.tasks.add("tarefa", "Fluxo de relatórios", descricao=description_model(), size=3)
        current = self.store.get(origin["id"])["data"]
        capture.set_active(self.store, "s1", "issue-agenda", self.cfg)
        event = dict(cwd=str(self.repo), tool_input=dict(command="gh issue create --body-file issue.md"),
                     tool_response=dict(stdout="https://github.com/org/app/issues/21"))
        info = dict(title="Agenda", body=f"YABook-Tasks-Origem: @{current['numero']}")
        with patch.object(issueflow, "_gh_json", return_value=info), patch.object(hook, "spawn_background"):
            self.assertIn(f"@{current['numero']}", hook.tasks_issue_flow(event, "s1"))
        self.assertEqual(issueflow.find(self.store, "org/app#21")["data"]["id"], origin["id"])
        self.assertEqual(self.store.get(origin["id"])["data"]["coluna"], "backlog")
        self.assertEqual(capture.active(self.store, "s1"), "issue-agenda")
        self.assertEqual(len(self.store.list()), 2)

    def test_issue_hook_warns_when_explicit_origin_is_missing(self):
        event = dict(cwd=str(self.repo), tool_input=dict(command="gh issue create --body-file issue.md"),
                     tool_response=dict(stdout="https://github.com/org/app/issues/21"))
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Agenda", body="YABook-Tasks-Origem: @99")), \
             patch.object(hook, "spawn_background") as spawn:
            self.assertIn("Tarefa de origem inexistente: @99", hook.tasks_issue_flow(event, "s1"))
            spawn.assert_not_called()
        self.assertEqual(len(self.store.list()), 1)

    def test_issue_reuses_single_open_task_with_same_title_without_active_task(self):
        origin = self.tasks.add("especificacao", "Planejar as métricas", descricao=description_model(), size=2)
        capture.set_active(self.store, "s1", "issue-agenda", self.cfg)
        event = dict(cwd=str(self.repo), tool_input=dict(command="gh issue create --body-file issue.md"),
                     tool_response=dict(stdout="https://github.com/org/app/issues/31"))
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Planejar as Métricas", body="")), \
             patch.object(hook, "spawn_background"):
            notice = hook.tasks_issue_flow(event, "s1")
        number = self.store.get(origin["id"])["data"]["numero"]
        self.assertIn(f"@{number}", notice)
        self.assertNotIn("mesmo escopo", notice)
        self.assertEqual(issueflow.find(self.store, "org/app#31")["data"]["id"], origin["id"])
        self.assertEqual(len(self.store.list()), 2)

    def issue_event(self, number, command="gh issue create --body-file issue.md", stdout=None):
        return dict(cwd=str(self.repo), tool_input=dict(command=command),
                    tool_response=dict(stdout=stdout or f"https://github.com/org/app/issues/{number}"))

    def test_single_issue_goes_to_active_task_without_issue_even_with_other_title(self):
        origin = self.tasks.add("tarefa", "Investigar lentidão do relatório", descricao=description_model(), size=2)
        capture.set_active(self.store, "s1", origin["id"], self.cfg)
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Otimizar a consulta de comissão", body="")), \
             patch.object(hook, "spawn_background"):
            hook.tasks_issue_flow(self.issue_event(41), "s1")
            self.assertEqual(issueflow.find(self.store, "org/app#41")["data"]["id"], origin["id"])
            hook.tasks_issue_flow(self.issue_event(42), "s1")  # a segunda issue da mesma tarefa ganha card próprio
        self.assertNotEqual(issueflow.find(self.store, "org/app#42")["data"]["id"], origin["id"])
        self.assertEqual(len(self.store.list()), 3)

    def test_issue_ignores_task_active_in_another_session_of_the_machine(self):
        other = self.tasks.add("tarefa", "Planejar agentes", descricao=description_model(), size=2)
        self.tasks.start(other["id"], self.root / "local" / "ativa.json")
        capture.set_active(self.store, "outra", other["id"], self.cfg)
        self.assertEqual(capture.active(self.store, "s1"), other["id"])  # sugestão da máquina
        self.assertIsNone(capture.chosen(self.store, "s1"))
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Remover bloqueio do hook", body="")), \
             patch.object(hook, "spawn_background"):
            notice = hook.tasks_issue_flow(self.issue_event(71), "s1")
        self.assertFalse(self.store.get(other["id"])["data"].get("issue"))
        self.assertNotEqual(issueflow.find(self.store, "org/app#71")["data"]["id"], other["id"])
        self.assertNotIn("ficou sem a issue", notice)

    def test_single_issue_with_other_title_does_not_go_to_active_specification(self):
        spec = self.tasks.add("especificacao", "Planejar agentes", descricao=description_model(), size=2)
        capture.set_active(self.store, "s1", spec["id"], self.cfg)
        number = self.store.get(spec["id"])["data"]["numero"]
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Remover bloqueio do hook", body="")), \
             patch.object(hook, "spawn_background"):
            notice = hook.tasks_issue_flow(self.issue_event(72), "s1")
        self.assertFalse(self.store.get(spec["id"])["data"].get("issue"))
        self.assertIn(f"A tarefa ativa @{number} ficou sem a issue", notice)

    def test_loop_with_text_after_url_creates_cards_and_names_skipped_active_task(self):
        origin = self.tasks.add("tarefa", "Planejar a revisão", descricao=description_model(), size=2)
        capture.set_active(self.store, "s1", origin["id"], self.cfg)
        number = self.store.get(origin["id"])["data"]["numero"]
        output = "https://github.com/org/app/issues/51 ok\nhttps://github.com/org/app/issues/52 ok"
        titles = {"51": "Calibrar o Size", "52": "Medir respostas"}
        with patch.object(issueflow, "_gh_json", side_effect=lambda args: dict(title=titles[args[2].rsplit("/", 1)[-1]], body="")
                          if args[0] == "issue" else None), patch.object(hook, "spawn_background") as spawn:
            notice = hook.tasks_issue_flow(self.issue_event(0, "for p in a b; do gh issue create --body-file $p; done", output), "s1")
        self.assertEqual(spawn.call_count, 2)
        for ref in ("org/app#51", "org/app#52"):
            self.assertNotEqual(issueflow.find(self.store, ref)["data"]["id"], origin["id"])
        self.assertFalse(self.store.get(origin["id"])["data"].get("issue"))
        self.assertIn(f"A tarefa ativa @{number} ficou sem a issue", notice)

    def test_similar_title_creates_card_and_warns_without_linking(self):
        other = self.tasks.add("tarefa", "Ajustar relatório de comissão por vendedor", descricao=description_model(), size=1)
        number = self.store.get(other["id"])["data"]["numero"]
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Ajustar o relatório de comissão", body="")), \
             patch.object(hook, "spawn_background"):
            notice = hook.tasks_issue_flow(self.issue_event(61), "s1")
        self.assertIn(f"Títulos parecidos sem issue: @{number}", notice)
        self.assertFalse(self.store.get(other["id"])["data"].get("issue"))

    def test_issue_worker_retries_until_project_size_arrives_and_records_source(self):
        results = iter([dict(status="pendente", motivo="size_indisponivel"),
                        dict(status="pendente", motivo="size_indisponivel"),
                        dict(status="sincronizado", size=2)])
        waits = []
        with patch.object(issueflow, "register_issue", side_effect=lambda *a, **k: next(results)) as register, \
                patch.object(hook, "record_stats") as stats:
            hook.tasks_issue_created("org/app#12", sleep=waits.append, source="cli_issue_create")
        self.assertEqual(register.call_count, 3)
        self.assertEqual(waits, list(hook.SIZE_RETRIES[:2]))
        events = [call for call in stats.call_args_list if call.args[0] == "IssueSizeSync"]
        self.assertEqual([(event.kwargs["source"], event.kwargs["status"], event.kwargs["attempts"])
                          for event in events], [("cli_issue_create", "sincronizado", 3)])

    def test_issue_with_ambiguous_matches_creates_card_and_warns(self):
        first = self.tasks.add("tarefa", "Revisar relatório", descricao=description_model(), size=1)
        second = self.tasks.add("tarefa", "Revisar relatório", descricao=description_model(), size=1)
        closed = self.tasks.add("tarefa", "Revisar relatório", descricao=description_model(), size=1)
        self.tasks.forget(closed["id"], "teste")
        event = dict(cwd=str(self.repo), tool_input=dict(command="gh issue create --body-file issue.md"),
                     tool_response=dict(stdout="https://github.com/org/app/issues/32"))
        with patch.object(issueflow, "_gh_json", return_value=dict(title="Revisar relatório", body="")), \
             patch.object(hook, "spawn_background"):
            notice = hook.tasks_issue_flow(event, "s1")
        numbers = [self.store.get(item["id"])["data"]["numero"] for item in (first, second, closed)]
        self.assertIn(f"@{numbers[0]}, @{numbers[1]}", notice)
        self.assertNotIn(f"@{numbers[2]},", notice)
        task = issueflow.find(self.store, "org/app#32")["data"]
        self.assertNotIn(task["id"], (first["id"], second["id"]))
        self.assertFalse(self.store.get(first["id"])["data"].get("issue"))

    def test_editing_another_task_to_link_issue_keeps_focus_and_column(self):
        session = self.run_hook("git status")
        capture.set_active(self.store, session, "issue-agenda", self.cfg)
        origin = self.tasks.add("tarefa", "Fluxo de relatórios", descricao=description_model(), size=3)
        data = self.store.get(origin["id"])["data"]
        result = self.tasks.edit(origin["id"], dict(issue=["org/app#21"]))
        self.run_hook(f"python3 yabook_tasks.py edit @{data['numero']} --issue org/app#21", json.dumps(result))
        self.assertEqual(capture.active(self.store, session), "issue-agenda")
        self.assertEqual(self.store.get(origin["id"])["data"]["coluna"], "backlog")

    def test_explicit_partial_issue_creates_child_and_unrelated_issue_stays_separate(self):
        origin = self.tasks.add("tarefa", "Fluxo de relatórios", descricao=description_model(), size=3, nivel="historia")
        current = self.store.get(origin["id"])["data"]
        for number, body, parent in (
                (21, f"YABook-Tasks-Pai: @{current['numero']}", origin["id"]),
                (22, "Escopo de outro projeto", None)):
            with patch.object(issueflow, "_gh_json", side_effect=[dict(title="Corrigir paginação", body=body), None]), \
                 patch.object(issueflow, "issue_size", return_value=None):
                result = issueflow.register_issue(self.store, self.cfg, f"org/app#{number}", active=origin["id"])
            self.assertEqual(self.store.get(result["id"])["data"].get("pai"), parent)
        self.assertFalse(self.store.get(origin["id"])["data"].get("issue"))

    def test_review_flags_same_day_similar_work_without_parent_link(self):
        original = self.tasks.add("tarefa", "Validar relatório de pedidos", descricao=description_model(), size=3, nivel="historia")
        duplicate = self.tasks.add("issue", "Validar relatórios de pedidos", issue=["org/app#21"],
                                   descricao=description_model(), size=3)
        pairs = self.tasks.review()["possiveis_duplicatas"]
        self.assertIn({"tarefa": original["id"], "tarefa_issue": duplicate["id"], "issue": ["org/app#21"]}, pairs)
        self.tasks.edit(duplicate["id"], {"pai": original["id"]})
        self.assertNotIn(duplicate["id"], [pair["tarefa_issue"] for pair in self.tasks.review()["possiveis_duplicatas"]])

    def test_branch_creates_missing_task_and_reuses_it(self):
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "17-nova"], check=True)
        info = dict(title="Correção da memória", body=description_model())
        with patch.object(issueflow, "_gh_json", side_effect=[info, None]), \
             patch.object(issueflow, "issue_size", return_value=2), \
             patch.object(hook, "spawn_background"):
            self.run_hook("git switch -c 17-nova")
        task = issueflow.find(self.store, "org/app#17")["data"]
        self.assertEqual((task["titulo"], task["coluna"]),
                         ("Correção da memória", "andamento"))
        with patch.object(hook, "spawn_background"), patch.object(issueflow, "create_from_issue") as create:
            self.run_hook("git switch 17-nova")
        create.assert_not_called()
        self.assertEqual(len(self.store.list()), 2)

    def test_devbridge_transfer_reuses_card_from_issue_creation_when_branch_uses_old_origin(self):
        old = "nicolasmacardoso/cordova-devbridge"
        current = "ya-labs/cordova-devbridge"
        info = dict(id="issue-devbridge-35", url=f"https://github.com/{current}/issues/35",
                    title="Corrigir splash do APK dev", body=description_model())

        def github(args):
            return info if args[0] == "issue" else None

        subprocess.run(["git", "-C", str(self.repo), "remote", "set-url", "origin",
                        f"https://github.com/{old}.git"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "switch", "-qc", "35-splash"], check=True)
        with patch.object(issueflow, "_gh_json", side_effect=github), \
             patch.object(issueflow, "issue_size", return_value=2), \
             patch.object(hook, "spawn_background"):
            created = issueflow.register_issue(self.store, self.cfg, f"{current}#35")
            self.run_hook("git switch 35-splash")
        card = self.store.get(created["id"])["data"]
        self.assertEqual(card["coluna"], "andamento")
        self.assertEqual(card["issue"], [f"{current}#35"])
        self.assertEqual(len(self.store.list()), 2)

    def test_devbridge_transfer_reuses_legacy_card_from_new_issue_reference(self):
        old = "nicolasmacardoso/cordova-devbridge"
        current = "ya-labs/cordova-devbridge"
        legacy = self.tasks.add("issue", "Corrigir splash", issue=[f"{old}#35"], descricao=description_model())
        self.tasks.add("issue", "Outra issue 35", issue=["outro/repo#35"], descricao=description_model())

        def github(args):
            if args[0] != "issue":
                return None
            repo = args[args.index("-R") + 1]
            target = current if repo in (old, current) else repo
            return dict(id=f"{target}-35", url=f"https://github.com/{target}/issues/35",
                        title="Issue", body=description_model())

        with patch.object(issueflow, "_gh_json", side_effect=github), patch.object(issueflow, "issue_size", return_value=2):
            found = issueflow.register_issue(self.store, self.cfg, f"{current}#35")
            self.assertEqual(found["id"], legacy["id"])
            self.assertIsNone(found["criada"])
            different = issueflow.register_issue(self.store, self.cfg, "terceiro/repo#35")
            self.assertEqual(different["id"], different["criada"])
            self.assertNotEqual(different["id"], legacy["id"])

    def test_gitea_issue_is_linked_once_and_size_is_read_from_labels(self):
        from tasks_runtime import gitea
        ref = "https://forge.example.test/team/app/issues/42"
        issue = dict(id=42, title="Entrega Gitea", body="", labels=[dict(name="size/2")])
        with patch.object(gitea, "issue", return_value=issue):
            first = issueflow.register_issue(self.store, self.cfg, ref)
            second = issueflow.register_issue(self.store, self.cfg, ref)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.store.get(first["id"])["data"]["size"], 2)
        self.assertEqual(self.store.get(first["id"])["data"]["issue"], [ref])

    def test_gitea_hook_uses_the_issue_url_from_tea(self):
        from tasks_runtime import gitea
        ref = "https://forge.example.test/team/app/issues/42"
        event = dict(cwd=str(self.repo), tool_name="Bash", tool_input=dict(command="tea issues create --title Ajuste"),
                     tool_response=dict(stdout=ref))
        with patch.object(gitea, "issue", return_value=dict(title="Ajuste Gitea")), patch.object(hook, "spawn_background"):
            notice = hook.tasks_issue_flow(event, "sessao")
        self.assertIn("vinculada", notice)
        self.assertEqual(issueflow.find(self.store, ref)["data"]["issue"], [ref])

    def test_gitea_metadata_moves_project_on_supported_server(self):
        from tasks_runtime import gitea
        ref = "https://forge.example.test/team/app/issues/42"
        project = dict(id=3, colunas={"andamento": 5})
        labels = [dict(id=1, name="estado/andamento", exclusive=True), dict(id=2, name="size/2", exclusive=True)]
        for version, status in (("1.27.3", "somente_etiquetas"), ("28.4.0", "atualizado")):
            with self.subTest(version=version), patch.object(gitea, "issue", return_value=dict(id=99)):
                responses = [labels, labels, dict(version=version)]
                if status == "atualizado":
                    responses.extend([dict(id=5), {}])
                with patch.object(gitea, "request", side_effect=responses) as api:
                    result = gitea.update_issue_metadata(ref, state="andamento", issue_size=2, project=project)
                self.assertEqual(result, dict(etiquetas=["estado/andamento", "size/2"], quadro=status))
                if status == "atualizado":
                    self.assertEqual(api.call_args.args[1], "/repos/team/app/projects/3/columns/5/issues/99")

    def test_tea_error_body_with_exit_zero_is_a_failure(self):
        from tasks_runtime import gitea
        missing = '{"message":"projects does not exist [id: 999]","url":"https://forge.example.test/api/swagger"}'
        for output, expected in ((missing, None), ("", {}), ('{"id":17,"title":"A fazer"}', dict(id=17, title="A fazer")), ("[]", [])):
            with patch.object(gitea.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output, "")):
                self.assertEqual(gitea._tea(["api"]), expected)

    def test_gitea_board_of_prefers_the_repository_over_the_organization(self):
        from tasks_runtime import gitea
        base = "https://forge.example.test"
        boards = {f"{base}/team/": dict(id=7, colunas={}), f"{base}/team/app": dict(id=3, colunas={})}
        self.assertEqual(gitea.board_of(f"{base}/team/app/issues/1", boards), dict(id=3, colunas={}))
        for repository in ("site", "api"):  # uma configuração só para os demais repositórios da organização
            self.assertEqual(gitea.board_of(f"{base}/team/{repository}/issues/1", boards),
                             dict(id=7, colunas={}, organizacao=True))
        self.assertIsNone(gitea.board_of(f"{base}/outro/app/issues/1", boards))
        self.assertIsNone(gitea.board_of(f"{base}/team/app/issues/1", None))

    def test_gitea_organization_board_moves_existing_card_and_explains_missing_project(self):
        from tasks_runtime import gitea
        ref = "https://forge.example.test/team/app/issues/42"
        project = dict(id=7, colunas={"andamento": 5}, organizacao=True)
        labels = [dict(id=1, name="estado/andamento", exclusive=True)]
        with patch.object(gitea, "issue", return_value=dict(id=99)):
            # A inclusão é recusada quando o cartão já está no quadro: usa a rota de mover, sem duplicar.
            with patch.object(gitea, "request", side_effect=[labels, labels, dict(version="28.4.0"), dict(id=5), None, {}]) as api:
                self.assertEqual(gitea.update_issue_metadata(ref, state="andamento", project=project)["quadro"], "atualizado")
            self.assertEqual([call.args[1] for call in api.call_args_list[-3:]],
                             ["/orgs/team/projects/7/columns/5", "/orgs/team/projects/7/columns/5/issues/99",
                              "/orgs/team/projects/7/issues/99/move"])
            with patch.object(gitea, "request", side_effect=[labels, labels, dict(version="28.4.0"), None]):
                missing = gitea.update_issue_metadata(ref, state="andamento", project=project)
        self.assertEqual(missing["quadro"], "api_indisponivel")
        for part in ("estado/andamento", "projeto 7", "organização team"):
            self.assertIn(part, missing["aviso"])

    def test_gitea_command_uses_the_shared_board_and_the_repository_file_wins(self):
        import yabook_tasks
        from tasks_runtime import gitea
        ref = "https://forge.example.test/team/app/issues/42"
        shared = dict(id=7, colunas={"andamento": 5})
        own = dict(id=3, colunas={"andamento": 9})
        self.cfg["espelho"] = dict(gitea={"https://forge.example.test/team": shared})
        args = yabook_tasks.build_parser().parse_args(["issue", "--ref", ref, "--gitea-estado", "andamento",
                                                       "--repo-dir", str(self.repo)])
        with patch.object(yabook_tasks, "machine_config", return_value=self.cfg), \
                patch.object(issueflow, "register_issue", return_value={}), \
                patch.object(gitea, "update_issue_metadata", return_value={}) as update:
            yabook_tasks.run(args)
            self.assertEqual(update.call_args.kwargs["project"], dict(shared, organizacao=True))
            (self.repo / ".yabook").mkdir(exist_ok=True)
            (self.repo / ".yabook/issue-project.json").write_text(json.dumps(dict(gitea=own)), encoding="utf-8")
            yabook_tasks.run(args)
            self.assertEqual(update.call_args.kwargs["project"], own)

    def test_gh_json_requests_utf8_for_issue_text(self):
        issue = {"title": "Correção da memória", "body": "Descrição com acentuação"}
        response = subprocess.CompletedProcess([], 0, json.dumps(issue, ensure_ascii=False), "")
        with patch.object(issueflow.subprocess, "run", return_value=response) as run:
            self.assertEqual(issueflow._gh_json(["issue", "view", "17"]), issue)
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")

    def test_merged_pr_reads_the_report_as_utf8_in_any_locale(self):
        """No Windows com Python antes do 3.15, `text=True` sem encoding lê a saída UTF-8 do gh como cp1252."""
        view = dict(state="MERGED", headRefName="12-agenda", url="https://github.com/org/app/pull/30", number=30,
                    title="Entrega", body="Correção — ação")
        raw = json.dumps(view, ensure_ascii=False).encode("utf-8")

        def run(args, **options):
            return subprocess.CompletedProcess(args, 0, raw.decode(options.get("encoding") or "cp1252"), "")
        with patch.object(issueflow.subprocess, "run", side_effect=run), patch.object(issueflow, "repo_of", return_value="org/app"), \
                patch.object(issueflow, "_closing_refs", return_value=(["org/app#12"], True)):
            self.assertIn("Correção — ação", issueflow.merged_pr(self.repo, 30)["report"])

    def test_confidential_report_is_not_copied_and_task_still_concludes(self):
        self.store.terms = ["TermoReservado"]
        issueflow.advance(self.store, self.cfg, "org/app#12", "integrado", pr="#30", relatorio="TermoReservado")
        self.assertEqual(self.data()["data"]["coluna"], "concluido")
        self.assertNotIn("relatorio_conclusao", self.data()["data"])

    def test_hook_ignores_other_branches_and_missing_config(self):
        self.run_hook("git switch main")
        self.assertEqual(self.data()["data"]["coluna"], "backlog")
        hook.write_json(hook.config_path(), {})
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "12-agenda"], check=True)
        self.run_hook("git switch -c 12-agenda")
        self.assertEqual(self.data()["data"]["coluna"], "backlog")


if __name__ == "__main__":
    unittest.main()
