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
from tasks_runtime import agents, capture, choice, editing, events, server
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
        self.assertEqual(self.tasks.queue(limit=5)["tarefas"][-1]["titulo"], "Sem nada")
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

    # Regra (#917) --------------------------------------------------------------
    def epic(self, title, **fields):
        return self.tasks.add("projeto", title, nivel="epico", **fields)["id"]

    def test_rule_explains_the_priority_and_the_card_prevails(self):
        first, third = self.epic("Urgente", prioridade=1), self.epic("Depois", prioridade=3)
        loose = self.epic("Sem marca")
        self.add("Defeito solto", tipo_trabalho="correcao")
        self.add("Defeito urgente", tipo_trabalho="correcao", pai=first)
        self.add("Defeito do terceiro", tipo_trabalho="correcao", pai=third)
        story = self.add("História", nivel="historia", pai=third)
        self.add("Neta", pai=story)
        self.add("Escolhida", tipo_trabalho="correcao", pai=first, prioridade=5)
        self.tasks.add("demanda", "Chamado", demanda="123", tipo_trabalho="correcao", pai=first)
        self.add("Sem encaixe", pai=loose)
        queue = self.tasks.queue(limit=20)
        found = {t["titulo"]: (t.get("prioridade"), t.get("prioridade_motivo")) for t in queue["tarefas"]}
        epic = "herdada de @%d" % self.data(third)["numero"]
        self.assertEqual(found, {
            "Defeito solto": (2, "defeito"), "Defeito urgente": (1, "herdada de @%d" % self.data(first)["numero"]),
            "Defeito do terceiro": (2, "defeito"), "História": (3, epic), "Neta": (3, epic),
            "Escolhida": (5, "definida no card"), "Chamado": (None, None), "Sem encaixe": (None, None)})
        self.assertEqual({t["titulo"] for t in queue["tarefas"][-2:]}, {"Chamado", "Sem encaixe"})
        self.assertEqual([(e["titulo"], e["na_fila"]) for e in queue["epicos_sem_prioridade"]], [("Sem marca", 1)])
        self.assertNotIn("prioridade", self.data(story))  # calculada na leitura
        board = {t["titulo"]: t for t in server.Board(self.store, self.cfg).state()["tarefas"]}
        self.assertEqual(board["Neta"]["prioridade_regra"], dict(valor=3, motivo=epic))
        self.assertNotIn("prioridade_regra", board["Escolhida"])

    def starts(self):
        return {e["tarefa"]: (e["escolha"], e.get("posicao")) for e in events.read_all(self.root) if e.get("escolha")}

    def test_start_records_the_origin_without_the_agent(self):
        epic = self.epic("Épico")
        ids = [self.add("Card %d" % n, prioridade=n) for n in (1, 2, 3, 4)]
        self.tasks.edit(ids[0], dict(pai=epic))
        agents.mark_call(self.store, "s1", "claude", "c1", None)
        self.assertEqual(len(self.cli("fila")[1]["tarefas"]), 3)
        self.cli("start", ids[0])
        self.cli("start", ids[1])  # a entrega da fila vale para um início só
        config = dict(tasks=dict(root=str(self.root), machine="trabalho", sync_automatico=False))
        capture.prompt(config, "s1", text="pega o @%d" % self.data(ids[3])["numero"])
        self.cli("start", ids[3])
        Tasks(self.store, self.cfg, origem="quadro").move(ids[2], "ativo")
        self.assertEqual(self.starts(), {
            ids[0]: ("prioridade", 1), ids[1]: ("outra", 1), ids[3]: ("pedido", 2), ids[2]: ("pedido", 1)})

    def test_citing_a_card_does_not_read_every_card(self):
        current = self.add("Atual", coluna="andamento")
        capture.set_active(self.store, "s1", current)
        config = dict(tasks=dict(root=str(self.root), machine="trabalho", sync_automatico=False))
        capture.prompt(config, "s1", text="primeira")
        with patch.object(TaskStore, "list", side_effect=AssertionError("leu todos os cards")):
            capture.prompt(config, "s1", text="terminei o chamado 1001 e vi o @1")

    def test_refused_start_keeps_the_queue_delivery(self):
        task = self.add("Card", prioridade=1)
        agents.mark_call(self.store, "s1", "claude", "c1", None)
        self.cli("fila")
        with self.assertRaises(ValueError):
            self.tasks.edit(task, dict(coluna="andamento", size=99))
        self.cli("start", task)
        self.assertEqual(self.starts(), {task: ("prioridade", 1)})

    def test_capture_records_the_origin_of_what_it_starts(self):
        first, second = self.add("Pelo estado", prioridade=1), self.add("Pela ativa", prioridade=2)
        agents.mark_call(self.store, "s1", "claude", "c1", None)
        self.cli("fila")
        Capture(self.store, self.cfg).apply(dict(itens=[dict(id=first, tipo="tarefa", estado="ativo")], ativa=second))
        for task in (first, second):
            self.tasks.move(task, "concluido")
        self.assertEqual([(t["titulo"], t["origem"], t["posicao"]) for t in choice.delivered(self.store, 7)],
                         [("Pelo estado", "prioridade", 1), ("Pela ativa", "outra", 1)])

    def test_delivered_lists_the_origin_and_leaves_tickets_out(self):
        self.add("Aberta")
        done = self.add("Pronta")
        ticket = self.tasks.add("demanda", "Chamado", demanda="123")["id"]
        for task in (done, ticket):
            self.tasks.move(task, "ativo")
            self.tasks.move(task, "concluido")
        self.assertEqual([(t["titulo"], t["origem"]) for t in choice.delivered(self.store, 7)], [("Pronta", "outra")])

    def test_context_has_no_priority_during_work_and_offers_the_queue_once_when_it_ends(self):
        config = dict(tasks=dict(root=str(self.root), machine="trabalho", sync_automatico=False))
        current = self.add("Atual")
        self.add("Seguinte", prioridade=1)
        self.assertIn("task fila", capture.session_start(config, "s1"))
        self.tasks.move(current, "ativo")
        capture.set_active(self.store, "s1", current)
        working = capture.session_start(config, "s1") + capture.prompt(config, "s1", text="continue o trabalho")
        for text in ("task fila", "Urgentes", "Próximas da fila"):
            self.assertNotIn(text, working)
        self.tasks.move(current, "concluido")
        self.assertRegex(capture.prompt(config, "s1", text="obrigado, ficou bom"),
                         r"Próximas da fila: @\d+ Seguinte \(P1, definida no card\)")
        self.assertNotIn("Próximas da fila", capture.prompt(config, "s1", text="e agora"))

    def test_queue_is_offered_after_the_return_to_the_epic_but_not_over_a_request(self):
        config = dict(tasks=dict(root=str(self.root), machine="trabalho", sync_automatico=False))
        epic = self.epic("Épico")
        self.add("Seguinte", prioridade=1)
        other = self.data(self.add("Pedida"))["numero"]
        for session, text, offered in (("s1", "ficou bom", True), ("s2", "agora o @%d" % other, False)):
            task = self.add("Feita " + session, pai=epic)
            self.tasks.move(task, "ativo")
            capture.set_active(self.store, session, task)
            self.tasks.move(task, "concluido")
            capture.return_to_epic(config, session)
            with self.subTest(text):
                self.assertEqual("Próximas da fila" in capture.prompt(config, session, text=text), offered)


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

    def test_calculated_priority_orders_and_explains_on_the_card(self):
        tasks = [dict(id="a", papel="entrada", coluna="backlog", titulo="A", tipo="tarefa", prioridade=3),
                 dict(id="b", papel="entrada", coluna="backlog", titulo="B", tipo="tarefa", prioridade_regra=dict(valor=2, motivo="defeito")),
                 dict(id="c", papel="entrada", coluna="backlog", titulo="C", tipo="tarefa")]
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children: children.flat(9) });
            const badge = priorityBadge(tasks[1]);
            [[...tasks].sort(byPriority).map(t => t.id), badge.attrs.class, badge.attrs.title, priorityBadge(tasks[2])]
        """, tasks)
        self.assertEqual(result, [["b", "a", "c"], "card-prioridade prioridade-2 pela-regra",
                                  "Prioridade 2 · pela regra: defeito", None])

    def test_filter_appears_as_removable_chip(self):
        labels = self.evaluate("""
            app.estado.tarefas = []; app.estado.epicos = [];
            ["1", "-", ""].map(value => { pref = (key, fallback) => key === "quadro.prioridade" ? value : fallback;
              return activeBoardFilters(app.estado).map(chip => chip.label); })
        """, [])
        self.assertEqual(labels, [["Prioridade: P1"], ["Sem prioridade"], []])


if __name__ == "__main__":
    unittest.main()
