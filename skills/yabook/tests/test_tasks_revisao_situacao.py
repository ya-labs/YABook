"""Segunda revisão da situação das frentes: cópias de frente excluída, entregas pendentes e campos vazios."""
import datetime
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

from tasks_runtime import decisions, fronts, unpublished  # noqa: E402
import test_tasks_decisions as base  # noqa: E402
import test_tasks_frentes_situacao as situation  # noqa: E402
import test_tasks_unpublished as git_base  # noqa: E402

GIT = [name for name in vars(git_base.UnpublishedTest) if not name.startswith(("test", "__"))]


def lines(**changed):
    text = ["l%d\n" % number for number in range(30)]
    for key, value in changed.items():
        text[int(key[1:])] = value + "\n"
    return "".join(text)


@situation.borrow(base.DecisionsTest, situation.METHODS)
class DecisionsAndFrontsTest(unittest.TestCase):
    def card(self, title, **fields):
        return self.tasks.add("tarefa", title, **fields)["id"]

    def test_n1_a_second_deletion_keeps_the_good_copy(self):
        a, b = self.card("A"), self.card("B")
        fronts.define(self.store, "+Loja")
        fronts.include(self.store, "+Loja", a)
        fronts.create_plan(self.store, "+Loja", "Cores")
        fronts.link(self.store, "+Loja", 2, b)
        fronts.delete(self.store, "+Loja")
        fronts.define(self.store, "+Loja")
        fronts.delete(self.store, "+Loja")
        result = fronts.restore(self.store, "+Loja")
        self.assertEqual(sum(len(plan["cards"]) for plan in fronts.plans(self.store, "+Loja")), 2)
        self.assertEqual(len(result["outras"]), 1)

    def test_n1_restoring_over_a_recreated_front(self):
        a, b = self.card("A"), self.card("B")
        fronts.define(self.store, "+Loja")
        fronts.include(self.store, "+Loja", a)
        fronts.delete(self.store, "+Loja")
        fronts.define(self.store, "+Loja")
        fronts.include(self.store, "+Loja", b)
        with self.assertRaisesRegex(ValueError, r"frente restaurar \+Loja --substituir"):
            fronts.restore(self.store, "+Loja")
        fronts.restore(self.store, "+Loja", replace=True)
        self.assertEqual([card["tarefa"] for card in fronts.find(self.store, "+Loja")["cards"]], [a])
        self.assertTrue(list((self.store.root / "frentes" / "excluidas").rglob("*.json")))  # a que saiu vira cópia

    def test_n7_the_same_branch_in_two_repositories_is_two_deliveries(self):
        self.card("Menu", proximo_passo="Aprovar a branch 12-menu")
        items = [dict(repositorio=name, nomes=["12-menu"], assunto="feat: menu", em=int(base.NOW.timestamp()) - 7200)
                 for name in ("site", "api")]
        with patch.object(decisions.unpublished, "overview", return_value=items):
            self.assertEqual(len([item for item in self.found() if item["origem"] == "entrega"]), 2)

    def test_d1_a_draft_name_on_the_same_commit_does_not_take_the_delivery(self):
        item = dict(repositorio="site", nomes=["prototipo-loja", "9-loja"], assunto="feat: loja", em=int(base.NOW.timestamp()) - 7200)
        with patch.object(decisions.unpublished, "overview", return_value=[item]):
            self.assertEqual([found["texto"].split("Branch ")[1] for found in self.found() if found["origem"] == "entrega"], ["9-loja."])
        with patch.object(decisions.unpublished, "overview", return_value=[dict(item, nomes=["prototipo-loja"])]):
            self.assertEqual([found for found in self.found() if found["origem"] == "entrega"], [])

    def test_d6_the_list_without_id_does_not_read_the_branches(self):
        with patch.object(decisions.unpublished, "overview") as read:
            decisions.overview(self.store, self.cfg, entregas=False)
        read.assert_not_called()

    def test_n10_empty_answers_are_not_decisions(self):
        for empty in ("nenhuma", "Nenhuma.", "nenhum", "nada", "Não.", "ninguém", "-", "—",
                      "nada por agora.", "Nada por enquanto", "nenhuma decisão.", "Sem decisão"):
            self.assertIsNone(decisions.decision("Pronto.\n\n**Espera você:** " + empty), empty)
        for asked in ("nenhuma das duas cores serve; qual usar?", "nada por agora, só o seu ok no merge"):
            self.assertIsNotNone(decisions.decision("Pronto.\n\n**Espera você:** " + asked), asked)


@situation.borrow(git_base.UnpublishedTest, GIT)
class DeliveriesTest(unittest.TestCase):
    def test_d1_a_discarded_branch_does_not_hide_the_one_it_contains(self):
        self.branch("9-loja")
        self.branch("9-loja-rascunho", "9-loja")
        common = str(self.work / ".git")
        shown = unpublished.branches(common, self.now, lambda item: "9-loja-rascunho" in item["nomes"])
        self.assertEqual([item["nomes"] for item in shown], [["9-loja"]])

    def test_d2_a_difference_only_in_spaces_is_not_delivered(self):
        self.change("a.py", "if a:\n    pass\n", "feat: base")
        self.git("push", "-q", "origin", "main")
        self.git("switch", "-q", "-c", "recuo")
        self.change("a.py", "if a:\n    pass\n    x = 1\n", "fix: recuo")
        self.git("switch", "-q", "main")
        self.change("a.py", "if a:\n    pass\nx = 1\n", "fix: outro recuo")
        self.git("push", "-q", "origin", "main")
        self.assertEqual(self.found(), ["recuo"])

    def test_d2_an_old_git_shows_instead_of_ignoring_spaces(self):
        run = unpublished._run

        def old(folder, *args, **kwargs):
            return (129, "") if args[0] == "patch-id" else run(folder, *args, **kwargs)
        with patch.object(unpublished, "_run", old):
            self.assertEqual(unpublished._patch_ids(str(self.work / ".git"), "diff --git a/a b/a\n"), {})

    def test_d6_the_notice_and_the_screen_share_one_read(self):
        calls = []

        def slow(key, memory=None, skip=None):
            calls.append(key)
            time.sleep(.5)
            unpublished._last[key] = time.monotonic(), []
            return []
        unpublished._last.clear()
        with patch.object(unpublished, "_read", slow):
            notice = threading.Thread(target=unpublished.overview, args=([str(self.work)],))
            notice.start()
            time.sleep(.1)
            self.assertIsNone(unpublished.overview([str(self.work)], wait=False))
            notice.join()
        unpublished._last.clear()
        self.assertEqual(len(calls), 1)

    def change(self, name, text, subject):
        (self.work / name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", subject)

    def test_n2_a_branch_with_its_own_commit_shows_whatever_its_name(self):
        self.branch("9-loja")
        self.branch("9-loja-ajuste", "9-loja")  # nasceu da outra e tem commit que a outra não tem
        self.assertEqual(self.found(), ["9-loja-ajuste"])  # a base está inteira dentro dela

    def test_n3_the_base_of_a_delivery_that_is_not_shown_stays(self):
        self.branch("9-loja")
        self.branch("outra")
        self.git("merge", "-q", "--no-ff", "-m", "Merge", "9-loja")
        (self.work / "solto.txt").write_text("x", encoding="utf-8")  # "outra" não aparece: está suja
        self.assertEqual(self.found(), ["9-loja"])

    def test_n4_delivered_to_dev_or_once_does_not_come_back(self):
        self.change("a.txt", lines(), "feat: base")
        self.git("push", "-q", "origin", "main")
        self.git("switch", "-q", "-c", "dev")
        self.git("push", "-q", "-u", "origin", "dev")
        self.git("switch", "-q", "-c", "7-x")
        self.change("a.txt", lines(l10="um"), "feat: um")
        self.change("a.txt", lines(l10="um", l20="dois"), "feat: dois")
        self.git("switch", "-q", "dev")
        self.git("merge", "-q", "--squash", "7-x")
        self.git("commit", "-q", "-m", "feat: x (#1)")
        self.git("push", "-q", "origin", "dev")
        self.git("switch", "-q", "main")
        memory = self.home / "entregues.json"
        self.assertEqual(unpublished.overview([str(self.work)], memory=memory), [])
        self.git("switch", "-q", "dev")
        self.change("a.txt", lines(l10="tres", l20="dois"), "fix: tres")  # agora juntar de novo dá conflito
        self.git("push", "-q", "origin", "dev")
        for cache in (unpublished._last, unpublished._verdicts, unpublished._latest, unpublished._done):
            cache.clear()  # como depois de reabrir o programa
        self.assertEqual(unpublished.overview([str(self.work)], memory=memory), [])
        self.git("switch", "-q", "7-x")
        self.change("b.txt", "novo", "feat: mais um")
        self.git("switch", "-q", "main")
        unpublished._last.clear()
        self.assertEqual([item["nomes"] for item in unpublished.overview([str(self.work)], memory=memory)], [["7-x"]])


if __name__ == "__main__":
    unittest.main()
