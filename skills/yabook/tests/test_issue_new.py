import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import fronts, issue_new, issueflow
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

BODY = "## Resumo rápido\n\n- Tarefa: entregar.\n"


class FakeGitHub:
    """Project com Size e Status, e as issues criadas; `fail` derruba a operação cujo nome contém o texto."""

    def __init__(self):
        self.issues, self.calls, self.fail, self.placed = {10: dict(id="I10", parent=None, labels=[])}, [], None, None
        self.values = {}

    def graphql(self, query, **v):
        name = next(key for key in ("addSubIssue", "addProjectV2ItemById", "updateProjectV2ItemFieldValue", "node(id", "issue(number")
                    if key in query)
        self.calls.append(name)
        if self.fail and self.fail in name:
            raise RuntimeError("falha simulada")
        if name == "node(id":
            options = lambda *names: dict(id="F" + names[0], options=[dict(id="o" + n, name=n) for n in names])
            return dict(node=dict(title="P", status=options("Backlog", "Em andamento", "Épicos"), size=options(*"12345")))
        if name == "issue(number":
            issue = self.issues.get(v["n"])
            return dict(repository=dict(issue=issue and dict(issue, labels=dict(nodes=[dict(name=l) for l in issue["labels"]]))))
        if name == "addProjectV2ItemById":
            return dict(addProjectV2ItemById=dict(item=dict(id="P" + v["c"], statusValue=self.placed and dict(name=self.placed))))
        if name == "updateProjectV2ItemFieldValue":
            self.values[v["f"]] = v["v"]
        if name == "addSubIssue":
            next(i for i in self.issues.values() if i["id"] == v["s"])["parent"] = dict(id=v["e"])
        return {}

    def run(self, args, **options):
        self.calls.append("create")
        self.created = args
        if self.fail == "create":
            return subprocess.CompletedProcess(args, 1, "", "label inexistente")
        labels = [args[i + 1] for i, part in enumerate(args) if part == "--label"]
        self.issues[20] = dict(id="I20", parent=None, labels=labels)
        return subprocess.CompletedProcess(args, 0, "https://github.com/org/app/issues/20\n", "")


class IssueNewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.store, self.cfg = TaskStore(self.root), dict(machine="trabalho")
        self.tasks = Tasks(self.store, self.cfg)
        self.epic = self.tasks.add("issue", "Épico", nivel="epico", issue=["org/app#10"])["id"]
        (self.base / ".yabook").mkdir()
        (self.base / ".yabook" / "issue-project.json").write_text('{"project_id": "PVT_1"}', encoding="utf-8")
        self.github = FakeGitHub()
        for target in (patch.object(issue_new.mirror, "gh_graphql", side_effect=self.github.graphql),
                       patch.object(issue_new.subprocess, "run", side_effect=self.github.run)):
            target.start()
            self.addCleanup(target.stop)

    def register(self, store, cfg, ref):
        if issueflow.find(store, ref) is None:
            self.tasks.add("issue", "Nova entrega", issue=[ref], size=2)
        return dict(status="sincronizado")

    def create(self, **changes):
        options = dict(title="Nova entrega", body=BODY, labels=["bug"], size=2, repo="org/app", register=self.register)
        return issue_new.create(self.store, self.cfg, self.base, **dict(options, **changes))

    def test_the_plan_is_checked_first_and_applied_to_the_new_card(self):
        with self.assertRaisesRegex(ValueError, "não tem frente"):
            self.create(plan="1")
        self.assertNotIn("create", self.github.calls)
        fronts.define(self.store, "+Loja")
        with patch.object(Tasks, "front_owner", return_value=dict(frente_dona="loja")):
            fronts.include(self.store, "+Loja", self.tasks.add("tarefa", "Já no plano")["id"])
            self.assertIn("fora dos planos da +Loja", self.create()["aviso_plano"])
            self.assertNotIn("aviso_plano", self.create(ref="org/app#20", title=None, body=None, labels=(), plan="depois:1.1"))
        self.assertEqual(issueflow.find(self.store, "org/app#20")["data"]["fora_do_plano"], "1.1")

    def test_creates_everything_in_one_call(self):
        result = self.create(parent=self.epic, assignee="pessoa")
        self.assertTrue(result["concluido"], result)
        self.assertEqual((result["ref"], result["size"], result["status"], result["pai"]), ("org/app#20", 2, "Backlog", self.epic))
        self.assertEqual(self.github.values, {"F1": "o2", "FBacklog": "oBacklog"})
        self.assertEqual(self.github.issues[20]["parent"], dict(id="I10"))
        self.assertEqual(self.github.created[-4:], ["--label", "bug", "--assignee", "pessoa"])
        self.assertNotIn("aviso", result)

    def test_invalid_input_never_creates_an_issue(self):
        self.tasks.add("tarefa", "Pronta", coluna="concluido")
        for changes, message in ((dict(title="fix: corrigir"), "prefixo"), (dict(title=" "), "--titulo"), (dict(body=""), "--corpo"),
                                 (dict(size=None), "--size"), (dict(status="Inexistente"), "Backlog"),
                                 (dict(parent="org/app#99"), "não encontrada"), (dict(task="tarefa-pronta"), "aberta e sem issue"),
                                 (dict(task=self.epic), "aberta e sem issue")):
            with self.assertRaisesRegex(ValueError, message):
                self.create(**changes)
        self.github.fail = "node(id"
        with self.assertRaisesRegex(ValueError, "Nada foi criado"):
            self.create()
        self.assertNotIn("create", self.github.calls)
        self.github.fail = "create"
        with self.assertRaisesRegex(ValueError, "não foi criada: label inexistente"):
            self.create()

    def test_failure_after_creation_is_reported_and_completed_without_a_second_issue(self):
        for step, label in (("addProject", "Project"), ("updateProject", "Size"), ("addSubIssue", "Sub-issue")):
            self.github.fail, self.github.calls = step, []
            result = self.create(parent="org/app#10", ref=None)
            self.assertFalse(result["concluido"])
            self.assertTrue(any(item.startswith(label) for item in result["pendencias"]), result)
            self.assertEqual(result["completar"], "task issue criar --ref 'org/app#20' --size 2 --pai 'org/app#10'")
            self.assertEqual(result["status"], "Backlog" if step == "addSubIssue" else None)
            self.github.fail, self.github.calls = None, []
            done = self.create(ref=result["ref"], parent="org/app#10", title=None, body=None, labels=())
            self.assertTrue(done["concluido"], done)
            self.assertNotIn("create", self.github.calls)

    def test_existing_issue_keeps_its_status_and_parent(self):
        self.github.issues[20] = dict(id="I20", parent=dict(id="I10"), labels=[])
        self.github.placed = "Em andamento"
        result = self.create(ref="org/app#20", title=None, body=None, labels=(), parent="org/app#10")
        self.assertEqual((result["status"], self.github.values), ("Em andamento", {"F1": "o2"}))
        self.assertNotIn("addSubIssue", self.github.calls)
        with self.assertRaisesRegex(ValueError, "já existe"):
            self.create(ref="org/app#20")

    def test_links_the_source_task_and_uses_the_epic_column(self):
        task = self.tasks.add("tarefa", "Trabalho já registrado", pai=self.epic)["id"]
        result = self.create(task=task, labels=["epic"])
        self.assertEqual(result["status"], "Épicos")
        self.assertEqual(self.store.get(task)["data"]["issue"], ["org/app#20"])
        self.assertEqual(result["tarefa"], "@%s" % self.store.get(task)["data"]["numero"])

    def test_cli_creates_and_refuses_mixed_options(self):
        config, body = self.base / "cfg.json", self.base / "corpo.md"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        body.write_text(BODY, encoding="utf-8")

        def cli(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = yabook_tasks.main(["--config", str(config), "issue", *args, "--repo-dir", str(self.base)])
            return code, json.loads(out.getvalue())
        with patch.object(yabook_tasks, "register_issue_with_size_retry",
                          side_effect=lambda args, store, cfg, flow, ref: self.register(store, cfg, ref)):
            code, result = cli("criar", "--titulo", "Nova entrega", "--corpo", str(body), "--label", "bug,ui/ux", "--size", "2",
                               "--pai", "@1", "--repo", "org/app")
            self.assertEqual((code, result["concluido"], result["pai"]), (0, True, self.epic))
            self.assertIn("ui/ux", self.github.created)
            self.assertEqual(cli("--fase", "inicio", "--size", "2")[0], 1)
            self.assertEqual(cli("criar", "--fase", "inicio", "--size", "2")[0], 1)
            self.assertIn("--corpo", cli("criar", "--titulo", "X", "--corpo", "nao-existe.md", "--size", "1")[1]["error"])


if __name__ == "__main__":
    unittest.main()
