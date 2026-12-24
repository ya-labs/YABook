"""Indicador de cada entrega, escolhido por regra e medido por programa (#758)."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_plan_retro as retro
from tasks_runtime import indicators, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

SUBJECTS = {"mem": "Memória", "tasks": "Tasks", "plugin": "Plugin"}


class IndicatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="casa"))
        for name in SUBJECTS.values():
            subjects.define(self.store, name)

    def write(self, folder, rows):
        path = self.root / folder / "2026-12-casa.jsonl"
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def memory_days(self, used):
        self.write("metricas", [dict(dia=f"2026-12-{day:02d}", maquina="casa", hook=dict(eventos=dict(UserPromptSubmit=10)),
                                     memoria=dict(injetados=100, **({} if value is None else dict(usados=value))))
                                for day, value in used.items()])

    def compare(self, today=30, key="memoria-uso"):
        return indicators.Source(self.store, date(2026, 12, today)).compare(key, date(2026, 12, 10))

    def test_subject_chooses_and_the_card_can_override(self):
        choose = lambda **kw: indicators.choose(dict(id="a", **kw), {}, SUBJECTS)[0]
        self.assertEqual(choose(assunto="mem"), "memoria-uso")
        self.assertIsNone(choose(assunto="plugin"))
        self.assertIsNone(choose())
        self.assertEqual(choose(assunto="plugin", indicador="hook-tempo"), "hook-tempo")
        self.assertIsNone(choose(assunto="mem", indicador="nenhum"))
        self.assertEqual(indicators.choose(dict(id="a", assunto="mem"), {}, SUBJECTS, bug=True), (None, "defeito"))

    def test_card_field_accepts_only_the_list(self):
        task = self.tasks.add("tarefa", "Uma", indicador="hook-tempo")
        with self.assertRaisesRegex(ValueError, "Indicador precisa ser um destes"):
            self.tasks.edit(task["id"], dict(indicador="satisfacao"))
        self.tasks.edit(task["id"], {}, ["indicador"])
        self.assertNotIn("indicador", self.store.get(task["id"])["data"])

    def test_seven_days_on_each_side_of_the_merge(self):
        # O dia do merge e o que passa dos 7 dias ficam fora da conta.
        self.memory_days({2: 99, **dict.fromkeys(range(3, 10), 10), 10: 99, **dict.fromkeys(range(11, 18), 30), 18: 99})
        found = self.compare()
        self.assertEqual((found["partida"], found["atual"], found["resultado"]), (10, 30, "melhorou"))
        self.assertEqual(self.compare(today=17)["resultado"], "em medição")
        self.assertEqual(self.compare(today=18)["resultado"], "melhorou")

    def test_missing_data_never_counts_as_change(self):
        for before in (None, 0):  # antes do merge, o dado ainda não era registrado
            self.memory_days({**dict.fromkeys(range(3, 10), before), 12: 30})
            self.assertEqual(self.compare()["resultado"], "sem dado")
        self.assertEqual(self.compare(key="hook-tempo")["resultado"], "sem dado")
        self.assertEqual(indicators.result("memoria-uso", 100, 104), "igual")
        self.assertEqual(indicators.result("hook-tempo", 100, 120), "piorou")
        self.assertEqual(indicators.result("hook-tempo", 100, 80), "melhorou")

    def test_card_moves_feed_the_flow_indicators(self):
        for name in ("um", "dois"):
            self.tasks.add("issue", name, id=name, issue=["org/app#" + str(len(name))])
        self.tasks.add("tarefa", "Sem issue", id="tres")
        move = lambda task, day, before, after: dict(id=f"{task}{day}{after}", ts=f"2026-12-{day}T10:00:00-03:00",
                                                     acao="mover", tarefa=task, de=before, para=after)
        self.write("eventos", [move("um", "11", "andamento", "testes"), move("um", "12", "testes", "concluido"),
                               move("dois", "12", "andamento", "concluido"), move("dois", "13", "concluido", "andamento"),
                               move("tres", "12", "andamento", "concluido")])
        source = indicators.Source(self.store, date(2026, 12, 30))
        value = lambda key: source.value(key, date(2026, 12, 12), date(2026, 12, 18))
        self.assertEqual((value("cards-etapas"), value("cards-reabertas"), value("pr-espera")), (50, 50, 1440))

    def test_card_closed_without_delivery_is_not_a_skipped_step(self):
        for number, reason in enumerate(("cancelada", "repassada", "entregue")):
            self.tasks.add("issue", reason, id=reason, issue=[f"org/app#{number}"])
        self.tasks.edit("cancelada", dict(coluna="concluido", motivo_conclusao="cancelada"))
        self.tasks.edit("repassada", dict(coluna="concluido", motivo_conclusao="repassada", repassada_para="Outra pessoa"))
        moves = [("entregue", "andamento", "testes"), ("entregue", "testes", "concluido"),
                 ("cancelada", "andamento", "concluido"), ("repassada", "andamento", "concluido")]
        self.write("eventos", [dict(id=str(number), ts=f"2026-12-12T1{number}:00:00-03:00", acao="mover", tarefa=task, de=before, para=after)
                               for number, (task, before, after) in enumerate(moves)])
        source = indicators.Source(self.store, date(2026, 12, 30))
        self.assertEqual(source.value("cards-etapas", date(2026, 12, 12), date(2026, 12, 18)), 0)

    def test_defect_closed_together_does_not_hide_the_feature(self):
        for number in (1, 2):
            self.tasks.add("issue", f"Card {number}", issue=[f"org/app#{number}"], assunto="Memória")
        pr = lambda *issues: [dict(numero=9, dia="2026-12-10", issues=list(issues))]
        found = lambda *issues: indicators.report(self.store, pr(*issues), ["org/app#2"], date(2026, 12, 30))["entregas"][9]
        self.assertEqual(found("org/app#2", "org/app#1")["indicador"], "memoria-uso")
        self.assertEqual((found("org/app#2")["indicador"], found("org/app#2")["motivo"]), (None, "defeito"))

    def test_merge_at_night_belongs_to_the_local_day(self):
        self.assertEqual(retro.merge_day(dict(mergedAt="2026-12-11T01:30:00Z")), "2026-12-10")
        self.assertEqual(retro.merge_day(dict(mergedAt="2026-12-11T03:00:00Z")), "2026-12-11")

    def test_retro_shows_each_delivery_the_set_and_what_has_no_indicator(self):
        self.memory_days({**dict.fromkeys(range(3, 10), 10), **dict.fromkeys(range(11, 24), 30)})
        self.tasks.add("issue", "Busca", issue=["ya-labs/YABook#1"], assunto="Memória")
        self.tasks.add("issue", "Falha", issue=["ya-labs/YABook#2"], assunto="Memória")
        self.tasks.add("issue", "Outra", issue=["ya-labs/YABook#3"], assunto="Memória")
        repository = dict(name="YABook", owner=dict(login="ya-labs"))
        prs = [dict(number=number + 10, title="T", mergedAt=f"2026-12-{day}T12:00:00Z", url="u",
                    closingIssuesReferences=[dict(number=number, repository=repository)])
               for number, day in ((1, 10), (2, 11), (3, 20), (4, 21))]

        def runner(args):
            if args[:3] == ["gh", "pr", "view"]:
                return json.dumps(dict(mergedAt="2026-12-01T00:00:00Z"))
            if args[:3] == ["gh", "pr", "list"]:
                return json.dumps(prs)
            return json.dumps([dict(number=2)]) if args[:3] == ["gh", "issue", "list"] else "{}"

        draft = retro.generate("ya-labs/YABook", self.root / "revisoes", today=date(2026, 12, 24), runner=runner,
                               save=False, store=self.store)
        self.assertIn("| Registros de memória usados entre os entregues (`memoria-uso`) | 2: #11, #13 | 10% | subir | 30%: melhorou |", draft)
        self.assertIn("Registros de memória usados entre os entregues: subir a partir de 10% | 30%: melhorou |", draft)
        self.assertIn("em medição até 28/12", draft)
        self.assertIn("- Sem indicador: 2 de 4 entregas (defeito: 1, sem card: 1).", draft)
        self.assertIn("- Nunca mudaram: nenhum.", draft)


if __name__ == "__main__":
    unittest.main()
