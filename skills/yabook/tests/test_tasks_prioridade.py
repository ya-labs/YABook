"""Prioridade de 1 a 5 (#819): gravação, ordem única do quadro e da fila e aviso de urgentes."""
import contextlib
import datetime
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import capture, editing
from tasks_runtime.batch import Capture
from tasks_runtime.commands import Tasks, priority_key
from tasks_runtime.store import TaskStore, scaffold
import test_tasks_site


class PriorityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.cfg = dict(machine="trabalho")
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, title, **fields):
        return self.tasks.add("tarefa", title, **fields)["id"]

    def data(self, identifier):
        return self.store.get(identifier)["data"]

    def cli(self, *argv):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("tasks_runtime.sync_worker.schedule"):
            code = yabook_tasks.main(["--config", str(config), *argv])
        return code, json.loads(out.getvalue())

    def test_only_integers_from_one_to_five_are_accepted(self):
        task = self.add("Ajustar relatório")
        self.assertNotIn("prioridade", self.data(task))
        for value in (0, 6, "2", "alta", True, 2.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.tasks.edit(task, dict(prioridade=value))
        for value in (0, 6, "alta", True, 2.5):
            change = dict(id=task, revision=self.store.get(task)["revision"], campos=dict(prioridade=value))
            with self.subTest(quadro=value), self.assertRaises(ValueError):
                editing.save(self.store, self.cfg, dict(tarefas=[change]))
        with self.assertRaises(ValueError):
            Capture(self.store, self.cfg).plan(dict(itens=[dict(id=task, tipo="tarefa", prioridade=7)]))
        self.assertNotIn("prioridade", self.data(task))

    def test_cli_and_board_set_and_clear(self):
        task = self.add("Ajustar relatório")
        self.assertEqual(self.cli("edit", task, "--prioridade", "2")[0], 0)
        self.assertEqual(self.data(task)["prioridade"], 2)
        self.assertEqual(self.tasks.brief(self.store.get(task))["prioridade"], 2)
        self.cli("edit", task, "--unset", "prioridade")
        self.assertNotIn("prioridade", self.data(task))
        for value, expected in ((1, 1), ("3", 3), (None, None)):
            change = dict(id=task, revision=self.store.get(task)["revision"], campos=dict(prioridade=value))
            editing.save(self.store, self.cfg, dict(tarefas=[change]))
            self.assertEqual(self.data(task).get("prioridade"), expected)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.cli("edit", task, "--prioridade", "6")

    def test_queue_orders_and_skips_what_cannot_start(self):
        ticks = iter("2026-12-01T08:%02d:00-03:00" % n for n in range(60))
        clock = patch("tasks_runtime.store.now", lambda: next(ticks))
        clock.start()
        self.addCleanup(clock.stop)
        base = self.add("Base pendente", coluna="andamento")
        self.add("Sem nada")
        self.add("Três", prioridade=3, size=1)
        self.add("Dois com prazo", prioridade=2, size=1, prazo="2026-12-30")
        edited = self.add("Dois alterada", prioridade=2)
        self.add("Dois nova", prioridade=2)
        self.tasks.edit(edited, dict(proximo_passo="Retomar"))
        self.add("Aguardando", prioridade=1, aguardando="Infra")
        blocked = self.add("Bloqueada", prioridade=1)
        self.tasks.edit(blocked, dict(dependencias=[base]))
        self.tasks.add("projeto", "Épico", projeto="5723", nivel="epico", prioridade=1)
        self.add("Em andamento", prioridade=1, coluna="andamento")
        queue = self.tasks.queue(limit=4)
        self.assertEqual([t["titulo"] for t in queue["tarefas"]], ["Dois alterada", "Dois nova", "Dois com prazo", "Três"])
        self.assertEqual((queue["total"], queue["sem_prioridade"]), (5, 1))
        self.assertEqual(self.tasks.queue()["tarefas"][-1]["titulo"], "Sem nada")
        self.tasks.edit(base, dict(coluna="concluido"))
        self.assertEqual(self.cli("fila", "--limit", "1")[1]["tarefas"][0]["titulo"], "Bloqueada")

    def test_queue_splits_work_and_personal(self):
        self.add("Da empresa", projeto="5723", pessoal=False)
        self.add("Minha", pessoal=True)
        self.assertEqual([t["titulo"] for t in self.tasks.queue(recorte="pessoal")["tarefas"]], ["Minha"])
        self.assertEqual([t["titulo"] for t in self.tasks.queue(recorte="trabalho")["tarefas"]], ["Da empresa"])

    def test_session_start_warns_open_urgent_tasks_once(self):
        self.add("Corrigir cobrança", prioridade=1)
        self.add("Entregar laudo", prioridade=1, prazo="2026-12-17")
        self.add("Já resolvida", prioridade=1, coluna="concluido")
        self.add("Pode esperar", prioridade=2)
        with patch("tasks_runtime.commands.today", lambda: datetime.date(2026, 12, 17)):
            text = capture.session_start(dict(tasks=dict(root=str(self.root), machine="trabalho")), "s1")
        urgent = next(line for line in text.splitlines() if line.startswith("Urgentes (P1): "))
        self.assertIn("Corrigir cobrança", urgent)
        for title in ("Entregar laudo", "Já resolvida", "Pode esperar"):
            self.assertNotIn(title, urgent)
        self.assertRegex(text, r"Prazos: @\d+ Entregar laudo")


class PrioritySiteTest(unittest.TestCase):
    evaluate = test_tasks_site.TasksSiteTest.evaluate

    def test_board_and_queue_share_the_same_order(self):
        pick = random.Random(819)
        tasks = []
        for n in range(60):
            task = dict(id="t%02d" % n, papel="entrada", titulo="T", ordem=n, criada="2026-12-%02dT08:00:00-03:00" % pick.randint(1, 9))
            for key, values in (("prioridade", (1, 2, 5, None)), ("prazo", ("2026-12-20", None)),
                                ("atualizada", ("2026-12-10T08:00:00-03:00", "2026-12-10T10:30:00+00:00", None))):
                if value := pick.choice(values):
                    task[key] = value
            tasks.append(task)
        ids = self.evaluate("""pref = (key, fallback) => key === "quadro.ordem" ? "prioridade" : fallback;
            tasks.sort(boardOrder).map(t => t.id)""", tasks)
        self.assertEqual(ids, [t["id"] for t in sorted(tasks, key=priority_key)])

    def test_closed_cards_keep_last_change_and_default_order_is_unchanged(self):
        tasks = [dict(id="antiga", papel="concluido", prioridade=1, titulo="A", criada="2026-12-01T08:00:00-03:00", atualizada="2026-12-01T08:00:00-03:00"),
                 dict(id="nova", papel="concluido", titulo="B", criada="2026-12-02T08:00:00-03:00", atualizada="2026-12-09T08:00:00-03:00")]
        order = """pref = (key, fallback) => key === "quadro.ordem" && %s || fallback; tasks.sort(boardOrder).map(t => t.id)"""
        self.assertEqual(self.evaluate(order % '"prioridade"', tasks), ["nova", "antiga"])
        for task in tasks:
            task["papel"] = "entrada"
        self.assertEqual(self.evaluate(order % "null", tasks), ["nova", "antiga"])
        self.assertEqual(self.evaluate(order % '"prioridade"', tasks), ["antiga", "nova"])

    def test_badge_comes_first_and_does_not_change_the_card(self):
        tasks = [dict(id="a", papel="entrada", coluna="backlog", titulo="A", tipo="tarefa", prioridade=1, size=3),
                 dict(id="b", papel="concluido", coluna="concluido", titulo="B", tipo="tarefa", prioridade=1),
                 dict(id="c", papel="entrada", coluna="backlog", titulo="C", tipo="tarefa", prioridade=2),
                 dict(id="d", papel="entrada", coluna="backlog", titulo="D", tipo="tarefa")]
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children: children.flat(9) });
            app.estado.tarefas = tasks; app.estado.hoje = "2026-12-17"; app.rascunho = emptyDraft();
            const find = (node, name) => !node?.attrs ? [] : [...(String(node.attrs.class || "").includes(name) ? [node] : []),
              ...node.children.flatMap(child => find(child, name))];
            const cards = tasks.map(task => card(task));
            [cards.map(c => c.attrs.class.trim()),
             cards.map(c => find(c, "card-prioridade")[0]?.attrs["aria-label"] || null),
             find(cards[0], "card-selos")[0].children.map(c => c.attrs.class)]
        """, tasks)
        self.assertEqual(result[0], ["card papel-entrada", "card papel-concluido", "card papel-entrada", "card papel-entrada"])
        self.assertEqual(result[1], ["Prioridade 1, mais urgente", "Prioridade 1, mais urgente", "Prioridade 2", None])
        self.assertEqual(result[2], ["card-prioridade prioridade-1", "size-numero size-3"])

    def test_marking_on_the_card_keeps_other_draft_changes(self):
        tasks = [dict(id="a", revision="r", titulo="A", papel="entrada", prioridade=2), dict(id="b", revision="r", titulo="B", papel="entrada")]
        result = self.evaluate("""
            app.estado.tarefas = tasks; app.rascunho = emptyDraft();
            const campos = () => JSON.parse(JSON.stringify(app.rascunho.tarefas));
            draftPriority("a", 1); draftPriority("b", 3);
            const marked = campos();
            draftPriority("a", 2); draftTask("b", { prazo: "2026-12-20" }); draftPriority("b", null);
            const reverted = campos();
            draftPriority("a", null);
            [marked, reverted, campos().a.campos]
        """, tasks)
        self.assertEqual([result[0][key]["campos"] for key in "ab"], [dict(prioridade=1), dict(prioridade=3)])
        self.assertNotIn("a", result[1])
        self.assertEqual(result[1]["b"]["campos"], dict(prazo="2026-12-20"))
        self.assertEqual(result[2], dict(prioridade=None))

    def test_filter_appears_as_removable_chip(self):
        labels = self.evaluate("""
            app.estado.tarefas = []; app.estado.epicos = [];
            ["1", "-", ""].map(value => { pref = (key, fallback) => key === "quadro.prioridade" ? value : fallback;
              return activeBoardFilters(app.estado).map(chip => chip.label); })
        """, [])
        self.assertEqual(labels, [["Prioridade: P1"], ["Sem prioridade"], []])


if __name__ == "__main__":
    unittest.main()
