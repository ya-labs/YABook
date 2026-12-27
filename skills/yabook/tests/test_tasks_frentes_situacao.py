"""Situação das frentes e caixa de decisões: o que a revisão da entrega provou errado (#980)."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]
import test_tasks_decisions as base  # noqa: E402
import test_tasks_unpublished as git_base  # noqa: E402
from tasks_runtime import agents, decisions, fronts, unpublished  # noqa: E402
from tasks_runtime.commands import Tasks  # noqa: E402

METHODS = [name for name in vars(base.DecisionsTest) if not name.startswith(("test", "__"))]


def borrow(source, names):
    return lambda cls: [setattr(cls, name, vars(source)[name]) for name in names] and cls


@borrow(base.DecisionsTest, METHODS)
class FrontsAndBoxTest(unittest.TestCase):
    def card(self, title, **fields):
        return self.tasks.add("tarefa", title, **fields)["id"]

    def front_with(self, *cards):
        agent = agents.create(self.store, "claude", "casa", base.CHAT % 1, cards[0])
        fronts.define(self.store, "+Loja", agent=agents.reference(agent))
        for card in cards:
            fronts.include(self.store, "+Loja", card)
        return agent

    def working(self):
        return [card["titulo"] for front in fronts.working(self.store).values() for card in front["cards"]]

    def test_f1_and_f2_running_follows_the_main_plan_and_the_current_card(self):
        a, b = self.card("Card A"), self.card("Card B")
        agent = self.front_with(a, b)
        self.assertEqual(self.working(), ["Card A"])
        agents.touch(self.store, agents.get(self.store, agent["numero"]), "claude", base.CHAT % 1, b)
        self.assertEqual(self.working(), ["Card B"])
        agents.update(self.store, agent["numero"], front=a)
        self.assertEqual(self.working(), ["Card A"])

    def test_f3_a_deleted_front_tells_what_left_and_comes_back(self):
        a, b = self.card("A"), self.card("B")
        fronts.define(self.store, "+Loja")
        fronts.include(self.store, "+Loja", a)
        fronts.create_plan(self.store, "+Loja", "Cores")
        fronts.link(self.store, "+Loja", 2, b)
        before = fronts.plans(self.store, "+Loja")
        self.assertIn("plano 2 · Cores: 1 card(s)", fronts.delete(self.store, "+Loja")["saiu"])
        fronts.restore(self.store, "+Loja")
        after = fronts.plans(self.store, "+Loja")
        self.assertEqual([(p["numero"], p.get("situacao"), len(p["cards"])) for p in after],
                         [(p["numero"], p.get("situacao"), len(p["cards"])) for p in before])

    def test_f4_two_chats_with_the_same_question_are_two(self):
        task = self.card("Loja")
        for number in (1, 2):
            self.chat(number, "P: oi", "Pronto.\n\nPosso publicar?")
            self.app(number)
            agents.create(self.store, "claude", "casa", base.CHAT % number, task)
        self.assertEqual(len(self.found()), 2)

    def test_f5_one_empty_field_does_not_hide_the_other(self):
        message = "**Você decide:** nada.\n\n**Espera você:** aprovar a cor."
        self.assertEqual(decisions.decision(message)["texto"], "Aprovar a cor.")
        both = decisions.decision("- **Você decide:** a cor.\n- **Espera você:** o ok do merge.")["texto"]
        self.assertIn("ok do merge", both)

    def test_f6_a_new_wait_and_a_new_commit_are_new_decisions(self):
        task = self.card("Loja", aguardando="Você", proximo_passo="Testes · aguardando você")
        first, = self.found()
        decisions.handle(self.store, dict(chave=first["chave"], marca="resolvida"))
        self.tasks.edit(task, dict(proximo_passo="Testes · aguardando você", titulo="Loja nova"))
        self.assertEqual(self.found()[0]["marca"], "resolvida")  # editar o card não reabre
        self.tasks.edit(task, dict(aguardando=None))
        time.sleep(1.1)
        self.tasks.edit(task, dict(aguardando="Você"))
        self.assertIsNone(self.found()[0]["marca"])
        item = dict(repositorio="site", nomes=["12-menu"], assunto="feat: menu", em=int(time.time()) - 7200)
        with patch.object(decisions.unpublished, "overview", return_value=[item]):
            delivery = next(i for i in self.found() if i["origem"] == "entrega")
            decisions.handle(self.store, dict(chave=delivery["chave"], marca="resolvida"))
            item["em"] = int(time.time()) + 60
            self.assertIsNone(next(i for i in self.found() if i["origem"] == "entrega")["marca"])

    def test_f7_the_author_is_who_wrote_the_text_on_screen(self):
        task = self.card("Loja")
        for number in (1, 2):
            agents.create(self.store, "claude", "casa", base.CHAT % number, None)
        agent = Tasks(self.store, self.cfg)
        agent.origem = "agente"
        for number, step in ((1, "Aprovar a cor"), (2, "Aprovar o texto")):
            with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID=base.CHAT % number):
                agent.edit(task, dict(aguardando="Você", proximo_passo=step))
        self.assertEqual(self.found()[0]["autor"], "$2@casa")
        person = Tasks(self.store, self.cfg)
        person.origem = "quadro"
        person.edit(task, dict(aguardando=None, proximo_passo="fazer"))
        person.edit(task, dict(aguardando="Você", proximo_passo="Comprar cabo"))
        self.assertIsNone(self.found()[0]["autor"])

    def test_f10_a_question_without_a_chat_address_offers_the_card(self):
        site = (Path(base.decisions.__file__).parent / "site" / "app.js").read_text(encoding="utf-8")
        self.assertIn('!item.link && item.tarefa ? h("button"', site)


@borrow(git_base.UnpublishedTest, ["setUp", "git", "commit", "branch", "found"])
class DeliveriesTest(unittest.TestCase):
    def test_f8_only_the_contained_branch_hides(self):
        self.branch("docs")
        self.branch("docs-cores")
        self.assertEqual(self.found(), ["docs", "docs-cores"])
        self.branch("9-loja")
        self.branch("9-loja-ajuste", start="9-loja")
        self.assertEqual(self.found(), ["9-loja-ajuste", "docs", "docs-cores"])

    def test_f9_a_git_failure_is_not_kept(self):
        self.branch("9-loja")
        unpublished._folders.clear()
        unpublished._last.clear()
        with patch.object(unpublished, "_run", lambda *args, **kwargs: (None, "")):
            self.assertEqual(unpublished._read((str(self.work),)), [])
        self.assertEqual([item["nomes"] for item in unpublished._read((str(self.work),))], [["9-loja"]])


if __name__ == "__main__":
    unittest.main()
