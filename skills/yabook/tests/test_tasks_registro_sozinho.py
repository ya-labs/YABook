"""O que o Git já sabe entra no card sem passo do agente (#992)."""
import json
import subprocess
import unittest
from unittest.mock import patch

import test_tasks_issueflow as base
from tasks_runtime import issueflow


class RegistroSozinhoTest(base.IssueFlowTest):
    def merge(self, head, number=30, closing=(), base_branch="dev", state="OPEN", pulls=(), url_kind=None):
        pr = dict(state="MERGED", headRefName=head, baseRefName=base_branch, number=number, title="Entrega do PR",
                  url="https://github.com/org/app/pull/%s" % number, body="## Resumo rápido\n\nFaz a entrega.")

        def view(args, **kwargs):
            if args[1:3] == ["issue", "view"]:
                kind = "pull" if int(args[3]) in pulls else "issues"
                info = dict(state="MERGED" if kind == "pull" else state, title="x", id="I%s" % args[3],
                            url="https://github.com/org/app/%s/%s" % (kind, args[3]))
                return subprocess.CompletedProcess(args, 0, json.dumps(info), "")
            return subprocess.CompletedProcess(args, 0, json.dumps(pr), "")

        def git_or_gh(args, **kwargs):
            return view(args, **kwargs) if args[0] == "gh" else real(args, **kwargs)
        real = subprocess.run
        with patch.object(issueflow.subprocess, "run", side_effect=git_or_gh), \
                patch.object(issueflow, "repo_of", return_value="org/app"), \
                patch.object(issueflow, "_closing_refs", return_value=(["org/app#%s" % n for n in closing], True)):
            return issueflow.conclude_pr(self.store, self.cfg, self.repo, number)

    def card(self, identifier):
        return self.store.get(identifier)

    def role(self, identifier):
        roles = {column["id"]: column["papel"] for column in self.store.columns()}
        return roles[self.card(identifier)["data"]["coluna"]]

    def questions(self):
        return [item["data"] for item in self.store.list() if item["data"]["tipo"] == "pergunta"]

    def number(self, identifier):
        return self.card(identifier)["data"]["numero"]

    def test_the_number_of_a_pr_is_not_an_issue(self):  # casos @997 e @952
        before = len(self.store.list())
        with patch.object(issueflow, "_gh_json",
                          return_value=dict(title="Pista", url="https://github.com/org/app/pull/995", id="P")):
            self.assertIsNone(issueflow.create_from_issue(self.store, self.cfg, "org/app#995"))
        self.assertEqual(len(self.store.list()), before)
        subprocess.run(["git", "-C", str(self.repo), "switch", "-q", "-c", "995-aviso"], check=True)
        with patch.object(issueflow, "_gh_json",
                          return_value=dict(title="Pista", url="https://github.com/org/app/pull/995", id="P")), \
                patch.object(base.hook, "spawn_background"):
            reply = base.hook.run(dict(session_id="s", cwd=str(self.repo), hook_event_name="PostToolUse", tool_name="Bash",
                                       tool_input=dict(command="git switch -c 995-aviso"), tool_response=dict(stdout="")))
        self.assertNotIn("995", json.dumps(reply or {}))

    def test_a_merged_pr_without_card_gets_one_with_its_title_and_summary(self):  # casos 986, 987 e 991
        self.merge("docs/nomes", number=31)
        made = [item for item in self.store.list() if item["data"]["titulo"] == "Entrega do PR"]
        self.assertEqual(len(made), 1)
        self.assertEqual(self.role(made[0]["data"]["id"]), "concluido")
        self.assertIn("Faz a entrega.", made[0]["data"]["descricao"])
        self.merge("docs/nomes", number=31)
        self.assertEqual(len([i for i in self.store.list() if i["data"]["titulo"] == "Entrega do PR"]), 1)

    def test_the_card_branch_is_an_explicit_link(self):  # caso @1000
        card = self.tasks.add("tarefa", "Dizer o que falta")["id"]
        self.merge("card%s-dizer" % self.number(card), number=32)
        self.assertEqual(self.role(card), "concluido")

    def test_a_number_that_is_only_the_card_asks_instead_of_concluding(self):  # caso @445 (981 e 985)
        card = self.tasks.add("tarefa", "Testes")["id"]
        number = self.number(card)
        old = self.tasks.add("issue", "Antiga", issue=["org/app#%s" % number], coluna="concluido")["id"]
        for pr in (33, 34):
            self.merge("%s-integrar" % number, number=pr, state="CLOSED")
        self.assertNotIn("#33", self.card(old)["body"])
        self.assertIn("Entrega parcial: PR #34", self.card(card)["body"])
        self.assertNotEqual(self.role(card), "concluido")
        self.assertEqual([q["sobre"] for q in self.questions()], [card])

    def test_a_partial_delivery_asks_what_is_left_only_once(self):
        card = self.tasks.add("issue", "Grande", issue=["org/app#77"])["id"]
        self.merge("77-parte", number=35)
        self.merge("77-outra", number=36)
        self.assertNotEqual(self.role(card), "concluido")
        self.assertEqual([q["sobre"] for q in self.questions()], [card])


for name in [n for n in dir(base.IssueFlowTest) if n.startswith("test_") and n not in RegistroSozinhoTest.__dict__]:
    setattr(RegistroSozinhoTest, name, None)  # os da classe base já rodam no arquivo deles
del name

if __name__ == "__main__":
    unittest.main()
