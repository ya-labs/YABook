"""Leitura do período da tela Calendário (#1303), só com dados inventados."""
import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import calendar_data, plan, reminders, routines, server
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

at = datetime.datetime.fromisoformat
NOW = at("2026-12-30 22:20")


class CalendarTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch("os.fsync"), mock.patch.object(plan.rounds, "_codex_transcripts", return_value={}), mock.patch("sys.stderr")):
            patch.start()
            self.addCleanup(patch.stop)
        self.root = Path(tmp.name) / "dados"
        scaffold(self.root)
        self.store, self.waiting = TaskStore(self.root, terms=["Segredo"]), []
        self.tasks = Tasks(self.store, {})

    def front(self, name, *cards):
        folder = self.root / "frentes"
        folder.mkdir(exist_ok=True)
        (folder / (name + ".json")).write_text(json.dumps(dict(nome="+" + name.capitalize(), cards=[dict(tarefa=card) for card in cards])), encoding="utf-8")

    def read(self, first="2026-12-28", last="2027-01-03", machine="casa", now=NOW, **extra):
        return calendar_data.reading(self.store, dict(machine=machine), first, last, lambda: dict(decisoes=self.waiting), now=now, **extra)

    def decision(self, key="a" * 16, text="Plantar limão?", **extra):
        self.waiting.append(dict(dict(chave=key, origem="card", texto=text, resumo=text, nome="Horta", em="2026-12-30T18:00:00-03:00", prazo=None, marca=None,
                                      tarefa=None, tarefa_titulo=None, frente=None, equipe=True), **extra))

    def test_deadlines_bring_the_period_and_what_is_still_late(self):
        add = lambda title, date, **extra: self.tasks.add("tarefa", title, descricao="x", prazo=date, **extra)
        late, today, _, father = add("Comprar terra", "2026-12-01"), add("Trocar a torneira", "2026-12-30"), add("Longe", "2027-02-01"), add("Pai", "2027-01-02", nivel="historia")
        add("Filho", "2027-01-02", pai=father["id"])
        self.tasks.edit(add("Pronto", "2026-12-30")["id"], dict(coluna="concluido"))
        self.front("jardim", late["id"])
        found = self.read()["prazos"]
        self.assertEqual([(item["titulo"], item["atrasado"], item["frente"], item["sem_dona"]) for item in found],
                         [("Comprar terra", True, "jardim", False), ("Trocar a torneira", False, None, True), ("Pai", False, None, True)])

    def test_routines_have_state_front_and_the_last_failure(self):
        self.front("jardim")
        with mock.patch.object(routines, "_now", return_value=NOW):
            routines.define(self.store, "casa", "Regar", "todo-dia 07:00", front="jardim")
            routines.register(self.store, "casa", "Regar", "Mangueira furada", when="2026-12-10 07:01", failed=True)
        read = self.read()
        row, = read["rotinas"]
        self.assertEqual((row["frente"], row["sem_dona"], row["ultima_falha"]["data"]), ("jardim", False, "2026-12-10 07:01"))  # fora do período
        with mock.patch.object(routines, "_now", return_value=NOW):
            routines.register(self.store, "casa", "Regar", "Regado", when="2026-12-30 07:02")
        read = self.read()
        self.assertIsNone(read["rotinas"][0]["ultima_falha"])
        self.assertEqual([(item["data"][8:], item["hora"], item["estado"]) for item in read["vezes"]][0], ("30", "07:00", "rodou"))
        json.dumps(read)

    def test_reminder_has_a_short_title_card_and_owner(self):
        card = self.tasks.add("tarefa", "Podar a roseira", descricao="x")
        self.front("jardim", card["id"])
        create = lambda text, target, due: reminders.create(self.root, "casa", text, target, due=due, store=self.store)
        create("Levar a tesoura para afiar antes de podar. " + "Detalhe " * 40, "tarefa:" + card["id"], "2027-01-02T01:00:00+00:00")
        create("Ligar para o viveiro", "maquina:casa", "2026-12-20")
        create("De outro computador", "maquina:trabalho", "2026-12-31")
        old, new = self.read()["lembretes"]
        self.assertEqual((old["atrasado"], old["sem_dona"], old["card"]), (True, True, None))
        self.assertEqual((new["data"], new["hora"], new["titulo"]), ("2027-01-01", "22:00", "Levar a tesoura para afiar antes de podar"))
        self.assertEqual((new["card"]["titulo"], new["frente"]), ("Podar a roseira", "jardim"))

    def test_limit_appears_only_with_a_reading(self):
        with mock.patch.object(plan, "_now", return_value=NOW.replace(tzinfo=calendar_data.SAO_PAULO)):
            plan.record_usage(self.store, "casa", "claude", 40, "2027-01-02 16:00")
            plan.record_usage(self.store, "casa", "codex", None, "2027-01-02 10:00")
        found = self.read()["limites"]
        self.assertEqual([(item["conta"], item["janela"], item["data"]) for item in found], [("claude", "semana", "2027-01-02")])

    def test_only_decisions_that_wait_for_the_person(self):
        self.front("jardim")
        self.decision(frente=dict(nome="+Jardim"))
        self.decision("b" * 16, marca="depois")
        self.decision("c" * 16, origem="entrega")
        self.decision("d" * 16, origem="chat", coordenador="+Jardim")
        read = self.read()
        self.assertEqual([(item["chave"], item["frente"]) for item in read["decisoes"]], [("a" * 16, "jardim")])
        self.assertEqual(read["fontes"]["decisoes"]["com_coordenadores"], 1)

    def test_what_belongs_to_the_company_never_leaves_the_work_computer(self):
        card = self.tasks.add("tarefa", "Tela do estoque", descricao="x", demanda="99123", prazo="2026-12-31")
        blocked = self.tasks.add("tarefa", "Texto guardado", descricao="x", prazo="2026-12-31")
        reminders.create(self.root, "casa", "Avisar sobre 99123", "maquina:casa", due="2026-12-31")
        reminders.create(self.root, "casa", "Rever isto", "tarefa:" + card["id"], due="2026-12-31", store=self.store)
        self.decision(tarefa=card["id"])
        self.decision("b" * 16, campos=dict(sobre="Segredo"))
        self.decision("c" * 16, tarefa=blocked["id"])
        with mock.patch.object(routines, "_now", return_value=NOW):
            routines.define(self.store, "casa", "Conferir 99123", "todo-dia 07:00")
            routines.define(self.store, "casa", "Regar", "todo-dia 07:00", note="ver 99123")
            routines.register(self.store, "casa", "Regar", "Ligado ao 99123", failed=True)
        hide = lambda data: data["id"] == blocked["id"]
        read = self.read(blocked=hide)
        text = json.dumps(read, ensure_ascii=False)
        for word in ("99123", "estoque", "Segredo", "guardado", "Rever isto"):
            self.assertNotIn(word, text)
        self.assertEqual([read["fontes"][name]["ocultos"] for name in ("prazos", "lembretes", "decisoes", "rotinas")], [2, 2, 3, 1])
        self.assertEqual((len(read["rotinas"]), len(self.read(machine="trabalho")["prazos"])), (1, 2))

    def test_cards_without_a_date_bring_only_what_this_computer_shows(self):
        add = lambda title, **extra: self.tasks.add("tarefa", title, descricao="x", **extra)["id"]
        free = add("Comprar terra")
        add("Com data", prazo="2026-12-31")
        add("Pronta", coluna="concluido")
        add("Tela do estoque", demanda="99123")
        add("Avisar sobre 99123")
        add("Texto guardado", refs=["confidencial:texto"])
        with mock.patch.object(self.store, "terms", ["99123"]):
            read = calendar_data.reading(self.store, dict(machine="casa"), "2026-12-28", "2027-01-03", lambda: None, lambda data: bool(data.get("refs")), NOW)
        self.assertEqual(read["sem_prazo"], [free])
        self.assertEqual(read["fontes"]["prazos"], dict(lido=True, ocultos=0))

    def test_one_source_failing_does_not_stop_the_others(self):
        self.tasks.add("tarefa", "Comprar terra", descricao="x", prazo="2026-12-30")
        lists = dict(rotinas=(routines, "listing"), lembretes=(reminders, "dated"), limites=(plan, "usage"), frentes=(calendar_data.fronts, "listing"))
        for name, target in lists.items():
            with self.subTest(name), mock.patch.object(*target, side_effect=OSError("caminho")):
                read = self.read()
                self.assertEqual([key for key, value in read["fontes"].items() if not value["lido"]], [name])
                self.assertEqual((read[name], len(read["prazos"])), ([], 1))
                self.assertNotIn("caminho", json.dumps(read))
        self.assertFalse(read["prazos"][0]["sem_dona"])  # sem as frentes, não se afirma que falta dona
        with mock.patch.object(self.store, "view", side_effect=OSError):
            self.assertEqual(self.unread(self.read()), 6)
        self.store.terms = None
        self.assertEqual(self.unread(calendar_data.reading(self.store, dict(machine="casa", terms="lista.txt"), None, None, lambda: dict(decisoes=[]), now=NOW)), 6)

    def unread(self, read):
        self.assertFalse(any(value for value in read.values() if isinstance(value, list)))
        return sum(not value["lido"] for value in read["fontes"].values())

    def test_every_field_goes_through_the_same_barrier(self):
        words = ("Segredo", "Casa Azul", "99123")
        self.store.terms = []
        cards = [self.tasks.add("tarefa", "Rever " + word, descricao="x", prazo="2026-12-31") for word in words]
        gone = self.tasks.add("tarefa", "Sumiu", descricao="x")
        for card in cards:
            self.tasks.edit(card["id"], dict(titulo="Titulo limpo"))
            self.assertEqual(reminders.create(self.root, "casa", "Rever isto", "tarefa:" + card["id"], due="2026-12-31", store=self.store)["destino"]["valor"], card["id"])
            self.decision(card["id"][:16], tarefa=card["id"], nome="Horta")
        reminders.create(self.root, "casa", "Ver isto", "tarefa:" + gone["id"], due="2026-12-31", store=self.store)
        self.store.path(gone["id"]).unlink()
        (self.root / "frentes").mkdir(exist_ok=True)
        (self.root / "frentes" / "casa-azul.json").write_text(json.dumps(dict(nome="+Limpa", nomes_antigos=["+Casa Azul"], cards=[dict(tarefa=cards[0]["id"])])), encoding="utf-8")
        base = dict(tipo="definicao", ts="2026-12-01T08:00:00-03:00", quando="todo-dia 07:00", situacao="ativa", frente="casa-azul")
        rows = [dict(base, rotina="ver-casa-azul", nome="Regar", quem="Segredo", onde="99123", nota="Casa Azul"), dict(base, rotina="outra", nome="Outra", quem="agente"),
                dict(tipo="vez", ts="2026-12-30T08:00:00-03:00", id="vez-segredo", rotina="ver-casa-azul", data="2026-12-30 07:00", resultado="Sobre 99123", situacao="falhou")]
        (self.root / "rotinas").mkdir(exist_ok=True)
        (self.root / "rotinas" / "casa.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        self.store.terms = [*words, "2026"]  # um código igual ao ano não apaga as datas
        read = self.read()
        found = []

        def walk(value, path=""):
            if isinstance(value, (dict, list)):
                for key, item in value.items() if isinstance(value, dict) else enumerate(value):
                    walk(item, "%s.%s" % (path, key))
            elif isinstance(value, str) and any(word.lower().replace(" ", "") in value.lower().replace("-", "").replace(" ", "") for word in (*words, gone["id"])):
                found.append(path)
        walk(read)
        self.assertEqual(found, [])
        self.assertEqual([len(read[name]) for name in ("frentes", "prazos", "lembretes", "decisoes", "rotinas")], [1, 3, 4, 3, 2])
        self.assertEqual({item["id"] for item in read["prazos"]} | {item["destino"]["valor"] for item in read["lembretes"]}, {None})
        front, = {item["frente"] for item in read["rotinas"]}  # a tela continua ligando a vez à rotina e a rotina à frente
        self.assertEqual((front, read["prazos"][0]["data"]), (read["frentes"][0]["id"], "2026-12-31"))
        self.assertTrue(front and {item["rotina"] for item in read["vezes"]} == {item["id"] for item in read["rotinas"]})
        self.assertEqual(len({item["id"] for item in read["rotinas"]}), 2)

    def test_unreadable_reminder_is_counted(self):
        reminders.create(self.root, "casa", "Bom", "maquina:casa", due="2026-12-31")
        bad = dict(reminders.dated(self.root, "casa")[0])
        with mock.patch.object(reminders, "dated", return_value=[dict(bad, data="amanha"), dict(bad, data=5), dict(bad, data="0001-01-01T00:00:00+14:00"), bad]):
            read = self.read()
        self.assertEqual((read["fontes"]["lembretes"], len(read["lembretes"])), (dict(lido=True, ocultos=0, ilegiveis=3), 1))

    def test_decisions_still_being_read_do_not_hold_the_answer(self):
        import threading
        import time
        board, release = server.Board(self.store, dict(machine="casa")), threading.Event()
        self.addCleanup(release.set)

        def slow(*args, **kwargs):
            release.wait(5)
            return dict(decisoes=[])

        def read():
            started = time.perf_counter()
            found = board.calendar("2026-12-28", "2027-01-03")["fontes"]["decisoes"]
            self.assertLess(time.perf_counter() - started, 2)
            return found["lido"], found["lendo"]
        with mock.patch.object(calendar_data.decisions, "overview", slow), mock.patch.object(server.rounds, "signature", return_value=""), \
                mock.patch("tasks_runtime.duels.signature", return_value=""):
            self.assertEqual(read(), (False, True))
            release.set()
            limit = time.monotonic() + 5
            while read() != (True, False) and time.monotonic() < limit:
                time.sleep(0.02)
            self.assertEqual(read(), (True, False))
            release.clear()
            board.screens.drop("decisoes")
            self.assertEqual(read(), (False, True))
            release.set()

    def test_period_goes_up_to_six_weeks(self):
        read = self.read("2026-12-28", "2027-02-07")
        self.assertEqual((read["inicio"], read["fim"]), ("2026-12-28", "2027-02-07"))
        self.assertEqual((self.read(None, None)["inicio"], self.read(None, None)["fim"]), ("2026-12-28", "2027-01-03"))
        for first, last in (("2026-12-28", "2027-02-08"), ("2026-12-28", "2026-12-27"), ("ontem", None), ("9999-12-31", None), ("0001-01-01", None), ("9999-12-25", "9999-12-31"), ("2026-W53-1", None)):
            with self.assertRaises(ValueError):
                self.read(first, last)

    def test_server_reads_the_decisions_from_their_screen(self):
        board = server.Board(self.store, dict(machine="casa"))
        with mock.patch.object(board, "screen", return_value=dict(decisoes=[], lido_em="x", atualizando=True)) as screen:
            read = board.calendar("2026-12-28", "2027-01-03")
        screen.assert_called_once_with("decisoes", server.CALENDAR_WAIT)
        self.assertTrue(read["fontes"]["decisoes"]["atualizando"])


if __name__ == "__main__":
    unittest.main()
