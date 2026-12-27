"""O que o Git já sabe entra no card sem passo do agente (#992). Os casos repetem PRs reais, com dados inventados."""
import datetime
import json
import subprocess
import unittest
from unittest.mock import patch

import test_tasks_issueflow as base
from tasks_runtime import issueflow

REAL = subprocess.run


class RegistroSozinhoTest(unittest.TestCase):
    setUp = base.IssueFlowTest.setUp
    tearDown = base.IssueFlowTest.tearDown

    def merge(self, head, number=30, closing=(), body="## Resumo rápido\n\nFaz a entrega.", pulls=(), offline=False,
              me="eu", title="Entrega do PR", url=None, base_name="dev"):
        pr = dict(state="MERGED", headRefName=head, baseRefName=base_name, number=number, title=title, body=body,
                  url=url or "https://github.com/org/app/pull/%s" % number, author=dict(login="eu"))

        def run(args, **kwargs):
            if args[0] != "gh":
                return REAL(args, **kwargs)
            if args[1:3] == ["issue", "view"]:
                if offline:
                    return subprocess.CompletedProcess(args, 1, "", "rede")
                kind = "pull" if int(args[3]) in pulls else "issues"
                info = dict(title="x", id="I%s" % args[3], url="https://github.com/org/app/%s/%s" % (kind, args[3]))
                return subprocess.CompletedProcess(args, 0, json.dumps(info), "")
            if args[1] == "api":
                return subprocess.CompletedProcess(args, 0, json.dumps(dict(login=me)), "")
            return subprocess.CompletedProcess(args, 0, json.dumps(pr), "")

        with patch.object(issueflow.subprocess, "run", side_effect=run), \
                patch.object(issueflow, "repo_of", return_value="org/app"), \
                patch.object(issueflow, "_closing_refs", return_value=(["org/app#%s" % n for n in closing], True)):
            return issueflow.conclude_pr(self.store, self.cfg, self.repo, number)

    def data(self, identifier):
        return self.store.get(identifier)["data"]

    def body(self, identifier):
        return self.store.get(identifier)["body"]

    def role(self, identifier):
        roles = {column["id"]: column["papel"] for column in self.store.columns()}
        return roles[self.data(identifier)["coluna"]]

    def made(self):
        return [item for item in self.store.list() if item["data"]["titulo"] == "Entrega do PR"]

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

    def test_981_the_recorded_url_wins_and_98_is_not_986(self):
        first = self.tasks.add("tarefa", "Um")["id"]
        second = self.tasks.add("tarefa", "Dois")["id"]
        self.tasks.edit(first, append="PR aberto: https://github.com/org/app/pull/986.")
        self.tasks.edit(second, append="PR aberto: https://github.com/org/app/pull/98.")
        self.merge("docs/a", number=98)
        self.assertIn("PR #98", self.body(second))
        self.assertNotIn("Entrega parcial", self.body(first))

    def test_1010_a_branch_number_is_the_issue_and_never_the_card(self):
        other = self.tasks.add("tarefa", "Outro assunto")["id"]
        number = self.data(other)["numero"]
        mine = self.tasks.add("issue", "A issue", issue=["org/app#%s" % number])["id"]
        self.merge("%s-parte" % number)
        self.assertIn("Entrega parcial: PR #30", self.body(mine))
        self.assertNotIn("PR #30", self.body(other))

    def test_985_a_concluded_card_of_the_issue_does_not_change_nor_pass_to_the_number(self):
        other = self.tasks.add("tarefa", "Outro assunto")["id"]
        number = self.data(other)["numero"]
        old = self.tasks.add("issue", "Antiga", issue=["org/app#%s" % number], coluna="concluido")["id"]
        before = self.body(old), self.body(other)
        self.merge("%s-integrar" % number)
        self.assertEqual((self.body(old), self.body(other)), before)
        self.assertEqual(self.made(), [])

    def test_without_an_answer_about_the_issue_nothing_happens(self):
        card = self.tasks.add("issue", "A issue", issue=["org/app#77"])["id"]
        before = self.body(card)
        self.assertIn("rode de novo", self.merge("77-parte", offline=True)["motivo"])
        self.assertEqual(self.body(card), before)

    def test_1011_the_card_branch_concludes_only_when_the_pr_says_so(self):
        card = self.tasks.add("tarefa", "Dizer o que falta", proximo_passo="Fazer a parte 2", aguardando="Ana")["id"]
        number = self.data(card)["numero"]
        for pr in (31, 31):  # repetido não duplica
            self.merge("card%s-dizer" % number, number=pr)
        self.assertEqual(self.body(card).count("Entrega parcial: PR #31"), 1)
        self.assertEqual((self.data(card)["proximo_passo"], self.data(card)["aguardando"]), ("Fazer a parte 2", "Ana"))
        self.merge("card%s-resto" % number, number=32, body="Conclui o card %s" % number)
        self.assertEqual(self.role(card), "concluido")

    def test_only_the_whole_line_concludes(self):
        accepted = ("Conclui o card 2", "- Conclui o card 2.", "Conclui o card @2", "- Conclui o card #2.",
                    "## Resumo\r\n\r\nConclui o card 2\r\n", "> citação\n\nConclui o card 2", "## Card\nConclui o card 2",
                    "- outra entrega\n- Conclui o card 2", "1. outra\nConclui o card 2",
                    "```\ncódigo\n```\n\nConclui o card 2", "<!-- nota -->\n\nConclui o card 2")
        refused = ("Este PR não conclui o card 2", "Conclui o card 2 só em parte", "> Conclui o card 2",
                   "> citação\nConclui o card 2", "`Conclui o card 2`", "    Conclui o card 2",
                   "```\nConclui o card 2\n```", "~~~text\nConclui o card 2\n~~~", "````\n```\nConclui o card 2\n````",
                   "```\nConclui o card 2", "<!--\nConclui o card 2\n-->", "Conclui o card 2 <!-- não -->",
                   "<pre>\nConclui o card 2\n</pre>", 'A frase "Conclui o card 2" encerra.',
                   "Falta a tela, mas ainda não\nconclui o card 2.", "texto\n- Conclui o card 9 só em parte\n",
                   "- ```\nConclui o card 2\n```", "1. ~~~\n\nConclui o card 2", "<code>\n\nConclui o card 2\n</code>",
                   "```\n- ```\n\nConclui o card 2")
        for text in accepted:
            self.assertEqual(set(issueflow._declared(text)), {2}, text)
        for text in refused:
            self.assertEqual(issueflow._declared(text), {}, text)

    def doubtful(self, issue_repo="org/app", **fields):
        """O card N e a issue N de outro card aberto, como no PR que escreveu o número da issue."""
        named = self.tasks.add("tarefa", "Barrar a entrega")["id"]
        number = self.data(named)["numero"]
        other = self.tasks.add("issue", "Mostrar a situação", issue=["%s#%s" % (issue_repo, number)], **fields)["id"]
        return named, other, number

    def test_a_number_that_is_also_another_cards_issue_concludes_neither_by_the_line(self):
        named, other, number = self.doubtful()
        before = self.body(named), self.body(other)
        result = self.merge("docs/a", body="Conclui o card %s" % number)
        self.assertEqual((self.body(named), self.body(other)), before)
        self.assertEqual(self.made(), [])
        for text in ("Barrar a entrega", "Mostrar a situação", "Conclui o card %s: Barrar a entrega" % number):
            self.assertIn(text, result["motivo"])

    def test_the_doubtful_line_gives_way_to_the_cited_issue(self):
        named, other, number = self.doubtful()
        before = self.body(named)
        self.merge("%s-situacao" % number, body="Conclui o card %s" % number)
        self.assertEqual(self.body(named), before)
        self.assertIn("Entrega parcial", self.body(other))
        self.assertNotEqual(self.role(other), "concluido")

    def test_the_exact_title_settles_the_doubt(self):
        named, other, number = self.doubtful()
        self.merge("docs/a", body="Conclui o card %s: Outro título" % number)
        self.assertNotEqual(self.role(named), "concluido")
        self.merge("docs/a", number=31, body="Conclui o card %s: Barrar a entrega." % number)
        self.assertEqual(self.role(named), "concluido")
        self.assertNotEqual(self.role(other), "concluido")

    def test_the_same_issue_number_in_another_repository_is_no_doubt(self):
        named, _, number = self.doubtful("org/outro")
        self.tasks.add("issue", "Deste projeto", issue=["org/app#801"])
        self.tasks.add("issue", "Também", issue=["org/app#802"])
        self.merge("docs/a", body="Conclui o card %s" % number)
        self.assertEqual(self.role(named), "concluido")

    def test_the_card_branch_with_a_doubtful_number_writes_nothing_on_it(self):
        named, other, number = self.doubtful()
        before = self.body(named), self.body(other)
        result = self.merge("card%s-situacao" % number)
        self.assertEqual((self.body(named), self.body(other)), before)
        self.assertEqual(self.made(), [])
        for text in ("Barrar a entrega", "Mostrar a situação"):
            self.assertIn(text, result["motivo"])
        self.merge("card%s-situacao" % number, number=31, closing=[number])
        self.assertEqual((self.role(other), self.body(named)), ("concluido", before[0]))

    def test_the_other_card_concluded_in_the_last_week_still_counts(self):
        named, other, number = self.doubtful(coluna="concluido")  # fechado minutos antes do merge
        self.merge("docs/a", body="Conclui o card %s" % number)
        self.assertNotEqual(self.role(named), "concluido")
        old = (datetime.datetime.now().astimezone() - datetime.timedelta(days=8)).isoformat(timespec="seconds")
        moved = dict(tarefa=other, acao="mover", para=self.data(other)["coluna"], ts=old)
        with patch.object(issueflow.events, "read_all", return_value=[moved]):
            self.merge("docs/a", number=31, body="Conclui o card %s" % number)
        self.assertEqual(self.role(named), "concluido")

    def test_the_line_links_the_pr_to_the_card_on_any_branch(self):
        card = self.tasks.add("tarefa", "Sem issue")["id"]
        number = self.data(card)["numero"]
        self.merge("docs/a", body="Conclui o card %s" % number)
        self.assertEqual(self.role(card), "concluido")
        self.assertEqual(self.made(), [])

    def test_a_card_number_in_another_persons_pr_is_not_mine(self):
        card = self.tasks.add("tarefa", "Meu")["id"]
        number = self.data(card)["numero"]
        before = self.body(card)
        for head, body in (("docs/a", "Conclui o card %s" % number), ("card%s-x" % number, "Faz.")):
            self.merge(head, body=body, me="outra-pessoa")
        self.assertEqual(self.body(card), before)
        self.merge("docs/a", body="Conclui o card %s" % number, me=None)  # sem resposta sobre o autor
        self.assertIn("Entrega parcial", self.body(card))
        self.assertNotEqual(self.role(card), "concluido")

    def test_the_line_does_not_reach_a_card_of_another_project(self):
        card = self.tasks.add("issue", "De outro", issue=["outra/casa#1"])["id"]
        before = self.body(card)
        self.merge("docs/a", body="Conclui o card %s" % self.data(card)["numero"])
        self.assertEqual(self.body(card), before)

    def test_an_intermediate_branch_is_a_partial_delivery(self):
        card = self.tasks.add("tarefa", "Sem issue")["id"]
        number = self.data(card)["numero"]
        self.merge("docs/a", body="Conclui o card %s" % number, base_name="card1-base")
        self.assertIn("Entrega parcial", self.body(card))
        self.assertNotEqual(self.role(card), "concluido")

    def test_an_open_issue_without_card_gets_none_from_a_partial_pr(self):
        self.merge("77-parte")
        self.assertEqual(self.made(), [])
        self.merge("77-parte", pulls=(77,))  # o número era de um PR
        self.assertEqual(len(self.made()), 1)

    def test_a_partial_delivery_writes_the_next_step_and_asks_nothing(self):
        card = self.tasks.add("issue", "Grande", issue=["org/app#77"])["id"]
        self.merge("77-parte", number=35)
        self.assertEqual(self.data(card)["proximo_passo"], "Dizer o que ainda falta depois do PR #35")
        self.assertEqual([item for item in self.store.list() if item["data"]["tipo"] == "pergunta"], [])
        self.merge("77-fim", number=36, closing=[77])
        self.assertEqual(self.role(card), "concluido")

    def test_the_card_of_another_person_does_not_change(self):
        card = self.tasks.add("issue", "Dela", issue=["org/app#77"], responsavel="Ana")["id"]
        before = self.body(card)
        self.merge("77-x", closing=[77])
        self.assertEqual(self.body(card), before)

    def test_986_and_991_a_pr_without_card_gets_one_already_concluded(self):
        self.merge("983-comandos", number=986, closing=[983])
        made = self.made()
        self.assertEqual([item["data"]["issue"] for item in made], [["org/app#983"]])
        self.assertEqual(self.role(made[0]["data"]["id"]), "concluido")
        self.assertIn("Faz a entrega.", made[0]["data"]["descricao"])
        self.merge("983-comandos", number=986, closing=[983])
        self.merge("docs/nomes", number=991)  # mesmo título de um card que já existe
        self.assertEqual(len(self.made()), 1)

    def test_in_doubt_no_card_is_created_and_a_secret_stays_out(self):
        self.merge("docs/a", me="outra-pessoa")
        self.assertEqual(self.made(), [])
        self.merge("docs/a", body="## Resumo\n\nsenha=Abc12345!xyz")
        self.assertNotIn("Abc12345", json.dumps(self.made()[0]["data"], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
