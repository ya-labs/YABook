"""Frentes e seus planos (#964): dados, ordem, continuação e ponto de parada."""
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks as cli
from tasks_runtime import agents, capture, fronts, routines, subjects
from tasks_runtime.commands import Tasks
from tasks_runtime.server import Board
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

SITE = Path(__file__).resolve().parents[1] / "scripts/tasks_runtime/site/app.js"


class FrontsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start(); self.addCleanup(env.stop)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root, terms=["Segredo"])
        self.cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        self.tasks = Tasks(self.store, self.cfg["tasks"])
        subjects.define(self.store, "Tasks")
        self.agent = agents.create(self.store, "claude", "casa", "chat-antigo", None)
        self.ids = [self.tasks.add("issue", "Item %d" % n, assunto="tasks", issue=["dono/repo#%d" % (100 + n)])["id"]
                    for n in range(1, 5)]
        self.numbers = [self.data(task)["numero"] for task in self.ids]
        fronts.define(self.store, "+Tasks", plan=self.plan())

    def data(self, task):
        return self.store.get(task)["data"]

    def plan(self, **extra):
        return dict(dict(frente="+Tasks", agente=1, assunto="tasks", fechado_em="2026-12-21", documentos=["tasks/README.md"],
                         cards=[dict(card=n, titulo="x") for n in self.numbers[:3]]), **extra)

    def order(self):
        return [card["tarefa"] for card in fronts.find(self.store, "tasks")["cards"]]

    def run_cli(self, *args, caller=None):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(self.cfg), encoding="utf-8")
        output = io.StringIO()
        with patch("tasks_runtime.sync_worker.schedule") as schedule, patch.object(agents, "caller", return_value=caller or {}), \
                redirect_stdout(output):
            code = cli.main(["--config", str(config), *args])
        return code, json.loads(output.getvalue()), schedule.called

    def test_work_of_the_last_day_counts_by_plan_or_subject_and_never_by_guess(self):
        subjects.define(self.store, "Outro")
        same = self.tasks.add("issue", "Do assunto", assunto="tasks", issue=["dono/repo#201"])["id"]
        other = self.tasks.add("issue", "De outro", assunto="outro", issue=["dono/repo#202"])["id"]

        def shown(task, now=None):
            path = next((self.root / "agentes").glob("*.json"))
            data = json.loads(path.read_text(encoding="utf-8"))
            data.update(frente=task, atualizado=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
            path.write_text(json.dumps(data), encoding="utf-8")
            return [card["titulo"] for front in fronts.working(self.store, now).values() for card in front["cards"]]

        self.assertEqual(shown(self.ids[0]), ["Item 1"])  # está no plano
        self.assertEqual(shown(same), ["Do assunto"])  # fora do plano, assunto da frente
        self.assertEqual(shown(other), [])
        later = datetime.datetime.now().astimezone() + datetime.timedelta(hours=25)
        self.assertEqual(shown(same, later), [])

    # Vários planos
    def test_plans_are_created_renamed_linked_and_discarded_without_touching_tasks(self):
        before = {task: self.store.get(task)["revision"] for task in self.ids}
        front = (self.root / "frentes" / "tasks.json").read_bytes()
        code, plan, sync = self.run_cli("frente", "plano-criar", "+Tasks", "--titulo", "Telas", "--descricao", "Exemplo")
        self.assertEqual((code, plan["plano"], plan["numero"], sync), (0, "Tasks-2", 2, True))
        self.run_cli("frente", "plano-mudar", "+Tasks", "--numero", "2", "--titulo", "Telas novas")
        self.run_cli("frente", "plano-mudar", "+Tasks", "--numero", "1", "--titulo", "Base")
        code, linked, _ = self.run_cli("frente", "incluir", "+Tasks", str(self.numbers[3]), "--numero", "2")
        self.assertEqual(linked["cards"], [self.ids[3]])
        self.assertEqual((self.root / "frentes" / "tasks.json").read_bytes(), front)
        code, result, _ = self.run_cli("frente", "incluir", "+Tasks", str(self.numbers[0]), "--numero", "2")
        self.assertIn("já está no plano Tasks-1", json.dumps(result, ensure_ascii=False))
        code, result, _ = self.run_cli("frente", "incluir", "+Tasks", str(self.numbers[3]))
        self.assertIn("já está no plano Tasks-2", json.dumps(result, ensure_ascii=False))
        fronts.link(self.store, "tasks", 2, self.numbers[0], move=True)
        self.assertEqual((self.order(), fronts.plans(self.store, "tasks")[1]["cards"]), (self.ids[1:3], [self.ids[3], self.ids[0]]))
        fronts.include(self.store, "tasks", self.numbers[0], move=True)
        self.assertEqual((self.order()[-1], fronts.plans(self.store, "tasks")[1]["cards"]), (self.ids[0], [self.ids[3]]))
        self.run_cli("frente", "retirar", "+Tasks", str(self.numbers[3]), "--numero", "2")
        fronts.link(self.store, "tasks", 2, self.numbers[3])
        self.assertEqual(self.run_cli("frente", "plano-descartar", "+Tasks", "--numero", "1")[0] == 0, False)
        code, gone, _ = self.run_cli("frente", "plano-descartar", "+Tasks", "--numero", "2")
        self.assertEqual(gone["situacao"], "descartado")
        fronts.include(self.store, "tasks", self.numbers[3])  # o descartado não segura a tarefa
        self.assertEqual(fronts.create_plan(self.store, "tasks", "Outro")["numero"], 3)  # o número não volta
        with self.assertRaises(ValueError):
            fronts.change_plan(self.store, "tasks", 2, title="Volta")
        with self.assertRaises(ValueError):
            fronts.create_plan(self.store, "tasks", "Segredo")
        self.assertEqual({task: self.store.get(task)["revision"] for task in self.ids}, before)

    def test_board_shows_each_plan_and_keeps_a_single_plan_as_before(self):
        self.assertEqual(fronts.board_plans(self.store), fronts.board(self.store))
        fronts.create_plan(self.store, "tasks", "Telas")
        fronts.link(self.store, "tasks", 2, self.numbers[3])
        first, second = Board(self.store).state()["frentes"]
        self.assertEqual((first["id"], first["rotulo"], second["rotulo"], second["titulo"], second["cor"]),
                         ("tasks", "Tasks-1", "Tasks-2", "Telas", first["cor"]))
        self.assertEqual([card["id"] for card in second["cards"]], [self.ids[3]])
        self.assertEqual([entry["card"]["id"] for entry in fronts.next_cards(self.store)], [self.ids[0]])  # a fila não muda
        self.assertEqual(fronts.without_plan(self.store, "tasks"), [])

    def test_deleting_a_front_retires_its_plans_and_touches_no_task(self):
        before = {task: self.store.get(task)["revision"] for task in self.ids}
        for by_command in (True, False):  # pelo comando e apagada direto, como faz a versão antiga
            with self.subTest(by_command=by_command):
                number = fronts.create_plan(self.store, "tasks", "Telas")["numero"]
                fronts.change_plan(self.store, "tasks", 1, title="Base")
                fronts.link(self.store, "tasks", number, self.numbers[3])
                if by_command:
                    fronts.delete(self.store, "tasks")
                else:
                    (self.root / "frentes" / "tasks.json").unlink()
                self.assertNotIn(self.ids[3], fronts._planned(self.store))  # sem-plano, delivered e checkpoint usam isto
                self.assertEqual(fronts.delivered(self.store)["do_plano"], 0)
                self.assertFalse(fronts.checkpoint(self.store, "casa", self.ids[3], str(self.root)))
                fronts.define(self.store, "+Tasks", plan=self.plan())
                found = fronts.plans(self.store, "tasks")
                self.assertEqual([plan.get("titulo") for plan in found if plan["numero"] == 1], [None])
                self.assertEqual({plan["situacao"] for plan in found if plan["numero"] > 1}, {"descartado"})
                self.assertEqual([card["id"] for entry in fronts.board_plans(self.store) for card in entry["cards"]].count(self.ids[3]), 0)
                self.assertEqual(number, 2 if by_command else 3)  # o número não volta
        self.assertEqual({task: self.store.get(task)["revision"] for task in self.ids}, before)

    def test_two_computers_create_plans_and_the_sync_renumbers_without_stopping(self):
        from tasks_runtime.commands import sync
        remote, other = Path(self.tmp.name) / "remoto.git", Path(self.tmp.name) / "outro"
        git = lambda *args: subprocess.run(["git", *args], check=True, capture_output=True, env=os.environ)
        git("init", "-q", "--bare", "-b", "main", str(remote))
        git("-C", str(self.root), "init", "-q", "-b", "main")
        git("-C", str(self.root), "remote", "add", "origin", str(remote))
        sync(self.root)
        git("clone", "-q", str(remote), str(other))
        there = TaskStore(other)
        for store, title, hour in ((self.store, "Daqui", 10), (there, "De lá", 11)):  # o mais antigo mantém o número
            with patch.object(fronts, "now", lambda: "2026-12-21T%d:00:00-03:00" % hour):
                fronts.create_plan(store, "tasks", title)
        sync(self.root)
        result = sync(other)
        self.assertEqual([item["numero"] for item in result["planos_renumerados"]], [3])
        self.assertEqual(sync(self.root).get("planos_renumerados"), None)
        for store in (self.store, there):
            self.assertEqual([(plan["plano"], plan.get("titulo")) for plan in fronts.plans(store, "tasks")][1:],
                             [("Tasks-2", "Daqui"), ("Tasks-3", "De lá")])

    # Cor
    def test_each_front_has_its_own_color_and_the_developer_inherits_it(self):
        base = len(fronts.COLORS) // 2
        colors = [fronts.define(self.store, "+F%d" % number)["cor"] for number in range(base)]
        used = [item["cor"] for item in fronts.listing(self.store)]
        self.assertEqual(len(set(used)), base + 1)
        self.assertTrue(colors[-1].endswith("-quadrado"), colors)  # depois das cores cheias
        code, result, _ = self.run_cli("frente", "definir", "+F0", "--cor", "azul")
        self.assertIn("já é da frente +Tasks", json.dumps(result, ensure_ascii=False))
        for color in ("dourado", used[1]):
            with self.assertRaises(ValueError):
                fronts.define(self.store, "+Tasks", color=color)
        code, result, _ = self.run_cli("frente", "definir", "+Tasks", "--cor", "branco-quadrado")
        self.assertEqual((code, result["cor"]), (0, "branco-quadrado"))
        fronts.define(self.store, "+Tasks", documents=["a.md"])  # outra alteração mantém a cor
        agents.create(self.store, "claude", "casa", "chat-dev", self.ids[1])
        agents.create(self.store, "claude", "casa", "chat-solto", self.ids[3])
        people, cards = fronts.identities(self.store)
        self.assertEqual({ref: (item["cor"], item["papel"]) for ref, item in people.items()},
                         {"$1@casa": ("branco-quadrado", "coordenador"), "$2@casa": ("branco-quadrado", "desenvolvedor")})
        self.assertEqual((cards[self.ids[0]]["numero"], cards[self.ids[0]]["nome"], self.ids[3] in cards), (1, "+Tasks", False))

    def test_limao_is_only_given_when_asked(self):
        automatic = [fronts.define(self.store, "+F%d" % number)["cor"] for number in range(len(fronts.COLORS))]
        self.assertEqual([color for color in automatic if color.startswith("limao")], [])
        self.assertEqual(fronts.define(self.store, "+F0", color="limao")["cor"], "limao")

    def saved_front(self, name="tasks"):
        return json.loads((self.root / "frentes" / (name + ".json")).read_text(encoding="utf-8"))

    def test_emoji_is_kept_and_the_one_of_another_front_is_refused(self):
        code, result, _ = self.run_cli("frente", "definir", "+Tasks", "--emoji", " \U0001F4CB ")
        self.assertEqual((code, result["emoji"], self.saved_front()["emoji"]), (0, "\U0001F4CB", "\U0001F4CB"), result)
        fronts.define(self.store, "+Tasks", emoji="\U0001F4CB", cares="cards")  # o próprio emoji de novo
        fronts.define(self.store, "+Tasks", emoji="\u2699")
        for same in ("\u2699", "\u2699\ufe0f"):  # com ou sem o seletor de cor, é o mesmo desenho na tela
            with self.assertRaisesRegex(ValueError, "já é da frente \\+Tasks"):
                fronts.define(self.store, "+Docs", emoji=same)
        self.assertEqual([item["nome"] for item in fronts.listing(self.store)], ["+Tasks"])  # a recusa não cria a frente
        self.assertNotEqual(self.run_cli("frente", "mostrar", "+Tasks", "--emoji", "\U0001F4CB")[0], 0)
        fronts.define(self.store, "+Tasks", emoji="-")
        self.assertNotIn("emoji", self.saved_front())
        self.assertEqual(fronts.define(self.store, "+Docs", emoji="\u2699\ufe0f")["emoji"], "\u2699\ufe0f")

    def test_only_one_emoji_and_never_the_compass(self):
        for wrong in ("x", "%", "$", "1", ":)", "métricas", "\U0001F4CA\U0001F4CB", "\U0001F4CA x", "\ufe0f", "\u00b7",
                      "\u2776", "\u2192", "\u00a9", "\u00a9\ufe0f", "\u2122", "\u25cf", "\u24c2\ufe0f", "\u3297", "\U0001F100", "\U0001F800"):
            with self.assertRaisesRegex(ValueError, "um emoji só", msg=ascii(wrong)):
                fronts.define(self.store, "+Tasks", emoji=wrong)
        for compass in ("\U0001F9ED", "\U0001F9ED\ufe0f"):  # faria o chat passar pelo Orquestrador
            with self.assertRaisesRegex(ValueError, "Orquestrador"):
                fronts.define(self.store, "+Tasks", emoji=compass)
        for right in ("\U0001F4CA", "\u2139\ufe0f", "1\ufe0f\u20e3", "\U0001F1E7\U0001F1F7", "\U0001F469\u200d\U0001F4BB", "\U0001F44D\U0001F3FD"):
            self.assertEqual(fronts.define(self.store, "+Tasks", emoji=right)["emoji"], right)

    def test_every_accepted_emoji_is_a_symbol_for_the_rule_that_numbers_the_name(self):
        from chat_title import plain_title
        chosen = "\U0001F9E0 \U0001F916 \U0001F4CB \U0001F50C \U0001F4E6 \u23F0 \U0001F4DA \U0001F33F \U0001F4CA \U0001F3A8 \U0001F680 \U0001F4A1 \U0001F9EA".split()
        accepted = [text for code in (*range(0x80, 0x3400), *range(0x1F000, 0x1FB00)) for text in (chr(code), chr(code) + "\ufe0f")
                    if fronts.valid_emoji(text)]
        self.assertEqual([text for text in chosen if text not in accepted], [])
        everyone = agents.all_agents(self.store)
        with patch.object(agents, "all_agents", return_value=everyone):
            for text in [*accepted, "1\ufe0f\u20e3", "\U0001F1E7\U0001F1F7", "\U0001F469\u200d\U0001F4BB"]:
                name = text + " %1 · +Tasks"
                self.assertEqual(agents.numbered(self.store, self.agent, name), name, ascii(text))  # nunca dois sinais
                self.assertEqual(plain_title(name), "%1 · +Tasks", ascii(text))
        for text in chosen:
            self.assertEqual(fronts.define(self.store, "+Tasks", emoji=text)["emoji"], text)

    def test_wrong_emoji_written_by_hand_is_ignored(self):
        path = self.root / "frentes" / "tasks.json"
        for wrong in ("\u2776", "\u2192", "$", "texto", "\U0001F9ED", 7, ["\U0001F4CA"]):
            path.write_text(json.dumps(dict(self.saved_front(), emoji=wrong)), encoding="utf-8")
            self.assertIsNone(fronts.listing(self.store)[0]["emoji"], ascii(wrong))
        path.write_text(json.dumps(dict(self.saved_front(), emoji="\U0001F4CA")), encoding="utf-8")
        self.assertEqual(fronts.listing(self.store)[0]["emoji"], "\U0001F4CA")

    def test_a_version_that_does_not_know_the_emoji_keeps_it(self):
        fronts.define(self.store, "+Tasks", emoji="\U0001F4CB")
        known = fronts.listing
        older = lambda store: [{key: value for key, value in item.items() if key != "emoji"} for item in known(store)]
        with patch.object(fronts, "listing", older):  # a 0.100.0 lê a frente sem o campo e a regrava
            fronts.include(self.store, "+Tasks", str(self.numbers[3]))
            fronts.define(self.store, "+Tasks", cares="cards")
            fronts.rename(self.store, "+Tasks", "+Quadro")
        self.assertEqual({key: self.saved_front()[key] for key in ("nome", "cuida", "emoji")},
                         dict(nome="+Quadro", cuida="cards", emoji="\U0001F4CB"))
        fronts.rename(self.store, "+Quadro", "+Tasks")
        self.assertEqual(self.saved_front()["emoji"], "\U0001F4CB")

    def test_front_saved_before_the_color_gets_a_free_one(self):
        path = self.root / "frentes" / "tasks.json"
        path.write_text(json.dumps(dict(nome="+Tasks", cards=[])), encoding="utf-8")
        fronts.define(self.store, "+Docs", color="azul")
        self.assertEqual([item["cor"] for item in fronts.listing(self.store)], ["azul", "verde"])

    # Dados
    def test_plan_keeps_only_the_order_and_the_stage_follows_the_card(self):
        saved = json.loads((self.root / "frentes" / "tasks.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["cards"], [dict(tarefa=task) for task in self.ids[:3]])
        self.assertEqual((saved["agente"], saved["assunto"]), ("$1@casa", "tasks"))
        before = (self.root / "frentes" / "tasks.json").read_bytes()
        self.assertEqual(fronts.resume(self.store, "tasks")["progresso"], "0 de 3")
        self.tasks.merge_confirmed = True
        self.tasks.edit(self.ids[0], dict(coluna="concluido"))
        self.assertEqual(fronts.resume(self.store, "tasks")["progresso"], "1 de 3")
        self.assertEqual((self.root / "frentes" / "tasks.json").read_bytes(), before)

    def test_invalid_plans_are_refused_and_keep_the_previous_one(self):
        epic = self.tasks.add("projeto", "Épico", nivel="epico")["id"]
        for cards, text in (([dict(card=None, titulo="Falta criar")], "sem card"), ([], "entre 1"),
                            ([self.numbers[0]] * 2, "repetido"), ([self.data(epic)["numero"]], "épico"), ([9999], "inexistente")):
            with self.subTest(text=text), self.assertRaisesRegex((ValueError, KeyError), text):
                fronts.define(self.store, "+Tasks", plan=self.plan(cards=cards))
        self.assertEqual(self.order(), self.ids[:3])
        with self.assertRaisesRegex(ValueError, "confidencial"):
            fronts.define(self.store, "Segredo")
        agents.create(self.store, "claude", "casa", "outro", None)
        with self.assertRaisesRegex(ValueError, "já está no plano"):
            fronts.define(self.store, "+Docs", plan=dict(agente=2, cards=[self.numbers[0]]))

    def test_positions_and_late_cards(self):
        self.tasks.edit(self.ids[1], dict(coluna="andamento"))
        fronts.include(self.store, "+Tasks", "@%d" % self.numbers[3], "seguida")
        self.assertEqual(self.order(), [self.ids[0], self.ids[1], self.ids[3], self.ids[2]])
        for position, expected in (("agora", 1), ("1", 0), ("fim", 3), ("50", 3)):
            fronts.include(self.store, "+Tasks", str(self.numbers[3]), position)
            self.assertEqual(self.order().index(self.ids[3]), expected, position)
        late = [card["tarefa"] for card in fronts.find(self.store, "tasks")["cards"] if card.get("entrou_depois")]
        self.assertEqual(late, [self.ids[3]])
        with self.assertRaisesRegex(ValueError, "Posição"):
            fronts.include(self.store, "+Tasks", str(self.numbers[3]), "ontem")

    def test_withdrawn_card_returns_to_backlog_and_shows_without_plan(self):
        self.tasks.edit(self.ids[0], dict(coluna="andamento"))
        fronts.withdraw(self.tasks, "+Tasks", self.numbers[0])
        self.assertEqual(self.data(self.ids[0])["coluna"], "backlog")
        self.assertEqual([item["numero"] for item in fronts.without_plan(self.store, "tasks")], [self.numbers[0], self.numbers[3]])
        with self.assertRaisesRegex(ValueError, "não está no plano"):
            fronts.withdraw(self.tasks, "+Tasks", self.numbers[0])

    # Quadro
    def test_board_plan_carries_the_colour_and_number_of_the_coordinator(self):
        front = Board(self.store).state()["frentes"][0]
        self.assertEqual((front["nome"], front["cor"], front["papel"]), ("+Tasks", fronts.listing(self.store)[0]["cor"], "coordenador"))

    def test_board_marks_who_waits_for_the_person(self):
        def waiting():
            return [card["id"] for card in Board(self.store).state()["frentes"][0]["cards"] if card["espera"]]
        self.assertEqual(waiting(), [])
        question = self.tasks.ask("Pode integrar?", self.ids[0])
        self.assertEqual(waiting(), [self.ids[0]])
        self.tasks.answer(question["id"], "sim")
        self.tasks.edit(self.ids[1], dict(aguardando="Você"))
        self.assertEqual(waiting(), [self.ids[1]])
        self.tasks.edit(self.ids[1], dict(aguardando="outra pessoa"))
        self.assertEqual(waiting(), [])
        self.tasks.edit(self.ids[2], dict(coluna="testes"))
        self.assertEqual(waiting(), [self.ids[2]])

    def test_board_ignores_archived_missing_and_broken_files(self):
        board = Board(self.store)
        before = board.fingerprint()
        self.tasks.forget(self.ids[0])
        (self.root / "frentes" / "quebrada.json").write_text("{", encoding="utf-8")
        (self.root / "frentes" / "lista.json").write_text("[]", encoding="utf-8")
        self.assertEqual([card["id"] for card in board.state()["frentes"][0]["cards"]], self.ids[1:3])
        self.assertNotEqual(board.fingerprint(), before)

    # Continuação
    def test_a_new_chat_takes_the_front_and_gets_only_what_it_needs(self):
        self.tasks.edit(self.ids[0], dict(coluna="andamento", proximo_passo="Fazer a tela"),
                        append="Desenvolvimento iniciado na branch 101-item.")
        self.tasks.edit(self.ids[1], dict(aguardando="outra pessoa"))
        caller = dict(sessao="s9", provedor="claude", conversa="chat-novo")
        code, result, synced = self.run_cli("frente", "continuar", "+Tasks", caller=caller)
        self.assertEqual((code, synced), (0, True))
        self.assertEqual({key: result["atual"][key] for key in ("numero", "branch", "falta")},
                         dict(numero=self.numbers[0], branch="101-item", falta="Fazer a tela"))
        self.assertEqual(result["proximo"]["numero"], self.numbers[2])
        self.assertEqual(result["documentos"], ["tasks/README.md"])
        self.assertTrue(any("Outro chat usou $1" in item for item in result["avisos"]), result["avisos"])
        self.assertEqual(agents.find_chat(self.store, "claude", "chat-novo")["numero"], 1)
        state = json.loads((self.root / "local" / "sessoes" / "s9.json").read_text(encoding="utf-8"))
        self.assertEqual((state["agente_id"], state["ativa"]), (1, self.ids[0]))

    def test_the_agent_number_leads_to_the_same_plan(self):
        for args in (("frente", "continuar", "$1"), ("agente", "retomar", "$1"), ("retomar", "$1"), ("frente", "mostrar", "tasks")):
            with self.subTest(args=args):
                code, result, _ = self.run_cli(*args)
                self.assertEqual((code, result["frente"], result["progresso"]), (0, "+Tasks", "0 de 3"))
        agents.create(self.store, "codex", "casa", "sem-frente", self.ids[3])
        self.assertIn("tarefas_recentes", self.run_cli("retomar", "$2")[1])

    def test_cli_reads_the_plan_file_and_refuses_misplaced_options(self):
        path = Path(self.tmp.name) / "plano.json"
        path.write_text(json.dumps(self.plan(cards=[self.numbers[3]])), encoding="utf-8")
        self.assertEqual(self.run_cli("frente", "definir", "+Tasks", "--plano", str(path))[0], 0)
        self.assertEqual(self.order(), [self.ids[3]])
        for args in (("frente", "incluir", "+Tasks"), ("frente", "mostrar", "+Tasks", "--posicao", "1"),
                     ("frente", "definir", "+Tasks", "--plano", "nao-existe.json"), ("frente", "mostrar", "outra")):
            with self.subTest(args=args):
                code, result, synced = self.run_cli(*args)
                self.assertEqual((code, synced), (1, False))
                self.assertIn("error", result)

    # Ponto de parada
    def test_unsent_code_is_recorded_once_and_warns_the_other_computer(self):
        base = Path(self.tmp.name)
        git = lambda folder, *args: subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)
        subprocess.run(["git", "init", "-q", "--bare", str(base / "remoto")], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(base / "repo")], check=True)
        repo, tree = base / "repo", base / "101"
        git(repo, "commit", "-q", "--allow-empty", "-m", "inicio")
        git(repo, "remote", "add", "origin", str(base / "remoto"))
        git(repo, "push", "-q", "origin", "main")
        git(repo, "worktree", "add", "-q", "-b", "101-item", str(tree))
        capture._write_session(capture._session_file(self.store, "s1"), dict(ativa=self.ids[0]))
        path = self.root / "frentes" / "paradas" / "casa.json"
        stop = lambda: capture.front_checkpoint(self.cfg, "s1", str(repo))  # a conversa está em outra pasta do repositório
        stop()
        self.assertEqual(fronts.resume(self.store, "tasks", "trabalho")["avisos"], [])
        (tree / "novo.txt").write_text("x", encoding="utf-8")
        stop()
        first = path.read_bytes()
        (tree / "outro.txt").write_text("x", encoding="utf-8")
        stop()
        self.assertEqual(path.read_bytes(), first)
        warning = fronts.resume(self.store, "tasks", "trabalho")["avisos"][0]
        for text in ("código sem commit", "computador casa", "101-item", "por lá"):
            self.assertIn(text, warning)
        git(tree, "add", "."); git(tree, "commit", "-q", "-m", "novo")
        stop()
        self.assertIn("commit sem envio", fronts.resume(self.store, "tasks", "casa")["avisos"][0])
        git(tree, "push", "-q", "origin", "101-item")
        stop()
        self.assertEqual(fronts.resume(self.store, "tasks", "casa")["avisos"], [])

    def test_card_outside_a_plan_or_folder_without_the_branch_records_nothing(self):
        for task, cwd in ((self.ids[3], str(self.root)), (self.ids[0], self.tmp.name), (self.ids[0], "")):
            self.assertFalse(fronts.checkpoint(self.store, "casa", task, cwd))
        self.assertFalse((self.root / "frentes" / "paradas").exists())

    # Tela
    @unittest.skipUnless(shutil.which("node"), "Node.js necessário para validar o site")
    def test_site_names_each_plan_only_when_the_front_has_several(self):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
const context = vm.createContext({ window: { addEventListener() {} }, document: { querySelector() { return null; }, addEventListener() {} } });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
process.stdout.write(JSON.stringify(vm.runInContext(`
  h = (tag, attrs, ...children) => ({ tag, attrs, children });
  const text = (node) => [node].flat(9).map((n) => n && typeof n === "object" ? text(n.children) : n ?? "").join("");
  const front = { nome: "+Loja", numero: 4, papel: "coordenador", cor: "verde" };
  app.estado = { colunas: [], tarefas: [{ id: "a", papel: "entrada", titulo: "A" }], frentes: [
    { ...front, id: "loja", cards: [{ id: "a" }] }, { ...front, id: "loja:x", rotulo: "Loja-2", titulo: "Vitrine", cards: [] }] };
  const [one, two] = boardPlans(app.estado);
  ({ um: text(planTag(one)), dois: text(planTag(two)), titulos: [planName(one), planName(two)], vazio: text(planQueue(two)) })
`, context)));
'''
        result = subprocess.run(["node", "-e", script, str(SITE)], check=True, capture_output=True, text=True, encoding="utf-8")
        found = json.loads(result.stdout)
        self.assertEqual((found["um"], found["dois"], found["titulos"]), ("%4+Loja", "Loja-2", ["%4 · +Loja", "Loja-2: Vitrine"]))
        self.assertIn("Nada na fila", found["vazio"])

    @unittest.skipUnless(shutil.which("node"), "Node.js necessário para validar o site")
    def test_site_lists_the_named_plans_of_a_front(self):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
const context = vm.createContext({ window: { addEventListener() {} }, document: { querySelector() { return null; }, addEventListener() {} } });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
process.stdout.write(JSON.stringify(vm.runInContext(`
  h = (tag, attrs, ...children) => ({ tag, attrs, children });
  const text = (node) => [node].flat(9).map((n) => n && typeof n === "object" ? text(n.children) + "|" : n ?? "").join("").replace(/[|]+/g, "|");
  const front = { nome: "+Loja", numero: 4, papel: "coordenador", cor: "verde" };
  app.estado = { colunas: [], tarefas: [{ id: "a", numero: 1, papel: "concluido", titulo: "Feita" }, { id: "b", numero: 2, papel: "entrada", titulo: "Aberta" }], frentes: [
    { ...front, id: "loja", rotulo: "Loja-1", titulo: "Vitrine", descricao: "Trocar a vitrine", cards: [{ id: "a" }, { id: "b" }] },
    { ...front, id: "loja:x", rotulo: "Loja-2", titulo: "Caixa", situacao: "planejando", cards: [] }] };
  const closed = text(frontPlans(boardPlans(app.estado)));
  pref = (key, fallback) => key === "quadro.plano" ? "loja" : fallback;
  ({ closed, open: text(frontPlans(boardPlans(app.estado))) })`, context)));
'''
        result = subprocess.run(["node", "-e", script, str(SITE)], check=True, capture_output=True, text=True, encoding="utf-8")
        found = json.loads(result.stdout)
        for expected in ("Vitrine", "Trocar a vitrine", "Em andamento · Loja-1", "Caixa", "Planejando · Loja-2"):
            self.assertIn(expected, found["closed"])
        self.assertNotIn("Aberta", found["closed"])
        self.assertIn("Aberta", found["open"])

    @unittest.skipUnless(shutil.which("node"), "Node.js necessário para validar o site")
    def test_site_shows_each_front_without_counts(self):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
const context = vm.createContext({ window: { addEventListener() {} }, document: { querySelector() { return null; }, addEventListener() {},
  createElement() { return { style: {}, setAttribute(k, v) { this[k] = v; } }; } } });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
process.stdout.write(JSON.stringify(vm.runInContext(`
  h = (tag, attrs, ...children) => ({ tag, attrs, children });
  const text = (node) => [node].flat(9).map((n) => n && typeof n === "object" ? text(n.children) : n ?? "").join("");
  app.estado = { colunas: [{ id: "testes", nome: "Testes" }, { id: "backlog", nome: "Backlog" }],
    tarefas: [{ id: "a", papel: "concluido", titulo: "A" }, { id: "b", papel: "validacao", coluna: "testes", titulo: "B" },
      { id: "x", papel: "arquivado", titulo: "X" }, { id: "c", papel: "entrada", coluna: "backlog", titulo: "C" }],
    frentes: [{ id: "tasks", nome: "+Tasks", numero: 58, papel: "coordenador", cards: [{ id: "a" }, { id: "x" }, { id: "b", espera: true }, { id: "c", depois: true }, { id: "sumiu" }] }] };
  const plan = boardPlans(app.estado)[0];
  ({ feitos: plan.feitos, espera: plan.espera, total: plan.itens.length, rotulo: text(planBadges({ id: "b" })), fora: planBadges({ id: "x" }).length,
     painel: text(frontPlans(boardPlans(app.estado))) })`, context)));
'''
        result = subprocess.run(["node", "-e", script, str(SITE)], check=True, capture_output=True, text=True, encoding="utf-8")
        found = json.loads(result.stdout)
        self.assertEqual([found[key] for key in ("feitos", "espera", "total", "rotulo", "fora")], [1, 1, 3, "%58+Tasks", 0])
        self.assertIn("BEspera vocêCConcluídosA", found["painel"].replace("PróximosB", "B"))
        for gone in (" de 3", "entrou depois", "espera você", "%58+Tasks1"):
            self.assertNotIn(gone, found["painel"])

    def test_rename_keeps_everything_and_the_old_name_still_finds_the_front(self):
        fronts.define(self.store, "+Tasks", developer="novo", machine="casa")
        fronts.create_plan(self.store, "+Tasks", "Telas")
        fronts.link(self.store, "+Tasks", 2, self.numbers[3])
        fronts.pause(self.store, "+Tasks", True)
        before = fronts.find(self.store, "+Tasks")
        files = sorted(path.relative_to(self.root).as_posix() for path in (self.root / "frentes").rglob("*.json"))
        result = fronts.rename(self.store, "+Tasks", "Quadro")
        self.assertEqual((result["de"], result["nome"], result["planos"]), ("+Tasks", "+Quadro", ["Tasks-2 -> Quadro-2"]))
        after = fronts.find(self.store, "+Quadro")
        self.assertEqual(after, dict(before, nome="+Quadro", nomes_antigos=["+Tasks"]))
        self.assertEqual(fronts.find(self.store, "tasks"), after)
        self.assertEqual([plan["plano"] for plan in fronts.plans(self.store, "+Tasks")], ["Quadro-1", "Quadro-2"])
        self.assertEqual(sorted(path.relative_to(self.root).as_posix() for path in (self.root / "frentes").rglob("*.json")), files)
        # o PC com a versão anterior acha nome e cards no mesmo arquivo, sem uma frente a mais
        saved = json.loads((self.root / "frentes" / "tasks.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["nome"], len(saved["cards"])), ("+Quadro", 3))
        fronts.define(self.store, "+Tasks", documents=["x.md"])  # o nome antigo altera a mesma frente
        self.assertEqual([item["nome"] for item in fronts.listing(self.store)], ["+Quadro"])

    def test_rename_refuses_a_taken_an_empty_and_another_fronts_old_name(self):
        fronts.define(self.store, "+Guia")
        fronts.define(self.store, "+Docs")
        fronts.rename(self.store, "+Docs", "+Manual")
        for new, reason in (("+Guia", "já é o nome"), ("docs", "nome antigo"), ("  +  ", "nome novo"), ("Segredo", "confidencial"),
                            ("x" * 41, "entre 1 e")):
            with self.assertRaisesRegex(ValueError, reason):
                fronts.rename(self.store, "+Tasks", new)
        self.assertEqual(fronts.find(self.store, "+Tasks")["nomes_antigos"], [])

    def test_rename_back_to_the_original_name_and_repeating_it_change_nothing_more(self):
        fronts.rename(self.store, "+Tasks", "+Quadro")
        path = self.root / "frentes" / "tasks.json"
        saved = path.read_text(encoding="utf-8")
        self.assertEqual(fronts.rename(self.store, "+Tasks", "+Quadro")["nomes_antigos"], ["+Tasks"])
        self.assertEqual(path.read_text(encoding="utf-8"), saved)
        self.assertEqual(fronts.rename(self.store, "+Quadro", "+Tasks")["nomes_antigos"], ["+Quadro"])
        self.assertEqual(fronts.find(self.store, "+Quadro")["nome"], "+Tasks")

    def test_rename_that_fails_leaves_one_front_and_can_be_run_again(self):
        with patch.object(fronts, "atomic_write", side_effect=OSError("disco")), self.assertRaises(OSError):
            fronts.rename(self.store, "+Tasks", "+Quadro")
        self.assertEqual([item["nome"] for item in fronts.listing(self.store)], ["+Tasks"])
        fronts.rename(self.store, "+Tasks", "+Quadro")
        self.assertEqual([item["nome"] for item in fronts.listing(self.store)], ["+Quadro"])

    def test_define_by_an_old_name_says_which_front_changed_and_refuses_a_plan(self):
        fronts.rename(self.store, "+Tasks", "+Quadro")
        changed = fronts.define(self.store, "+Tasks", documents=["x.md"], cares="quadro e fila")
        self.assertEqual(changed["avisos"], ["+Tasks é um nome antigo: a frente alterada é +Quadro"])
        cards = fronts.find(self.store, "+Quadro")["cards"]
        with self.assertRaisesRegex(ValueError, "use o nome atual"):
            fronts.define(self.store, "+Tasks", plan=self.plan())
        self.assertEqual(fronts.find(self.store, "+Quadro")["cards"], cards)
        self.assertNotIn("avisos", fronts.define(self.store, "+Quadro", plan=self.plan()))

    def test_rename_preview_shows_the_change_without_writing(self):
        path = self.root / "frentes" / "tasks.json"
        saved = path.read_text(encoding="utf-8")
        result = self.run_cli("frente", "renomear", "+Tasks", "+Quadro", "--previa")
        self.assertIn("+Quadro", json.dumps(result, ensure_ascii=False))
        self.assertIn("Atualize todos os PCs", json.dumps(result, ensure_ascii=False))
        self.assertEqual(path.read_text(encoding="utf-8"), saved)
        self.run_cli("frente", "renomear", "+Tasks", "+Quadro")
        self.assertEqual(fronts.find(self.store, "+Tasks")["nome"], "+Quadro")

    def test_renamed_front_keeps_purpose_routines_and_restore(self):
        fronts.rename(self.store, "+Tasks", "+Quadro")
        docs = Path(self.tmp.name) / "docs"
        (docs / "docs").mkdir(parents=True)
        (docs / "docs" / "frentes.json").write_text('{"frentes": [{"frente": "+Tasks", "serve": "Cuida."}]}', encoding="utf-8")
        self.assertEqual(fronts.cover(self.store, docs)[0]["para_que"], "Cuida.")
        self.assertEqual(routines._front(self.store, "+Quadro"), ("tasks", "Quadro"))
        self.assertEqual(routines._front(self.store, "tasks"), ("tasks", "Quadro"))
        self.assertIn("tasks", fronts.names(fronts.find(self.store, "+Quadro")))
        fronts.delete(self.store, "+Quadro")
        self.assertEqual(fronts.restore(self.store, "+Quadro")["nome"], "+Quadro")
        self.assertEqual(fronts.find(self.store, "+Tasks")["id"], "tasks")

    def test_a_front_file_that_cannot_be_read_is_never_written_over(self):
        path, other = self.root / "frentes/tasks.json", self.agent["numero"]
        good = json.loads(path.read_text(encoding="utf-8"))
        fronts.define(self.store, "+Loja")
        writers = dict(define=lambda: fronts.define(self.store, "+Tasks", cares="telas"), plan=lambda: fronts.define(self.store, None, plan=self.plan()),
                       novo=lambda: fronts.define(self.store, "Tasks", agent=str(other), developer="novo", machine="casa"),
                       include=lambda: fronts.include(self.store, "+Tasks", self.ids[3]), withdraw=lambda: fronts.withdraw(self.tasks, "+Tasks", self.ids[0]),
                       pause=lambda: fronts.pause(self.store, "+Tasks", True), rename=lambda: fronts.rename(self.store, "+Tasks", "+Quadro"),
                       take=lambda: fronts.rename(self.store, "+Loja", "+Tasks"), delete=lambda: fronts.delete(self.store, "+Tasks"),
                       plano=lambda: fronts.create_plan(self.store, "+Tasks", "Outro"), write=lambda: fronts._write(self.store, dict(good, id="tasks")))
        folder = self.root / "frentes/excluidas/tasks"
        folder.mkdir(parents=True)
        (folder / "20260101-000000-000000.json").write_text(json.dumps(dict(frente=good, planos={})), encoding="utf-8")
        writers.update(restore=lambda: fronts.restore(self.store, "+Tasks"), replace=lambda: fronts.restore(self.store, "+Tasks", replace=True))
        for broken in ('{"nome": "+Tasks", "cards": [', "[]", "", json.dumps(dict(good, agente=7)), json.dumps(dict(good, cards={})), json.dumps(dict(good, nome=5))):
            path.write_text(broken, encoding="utf-8")
            before = {file: file.read_bytes() for file in self.root.rglob("*.json")}
            for name, write in writers.items():
                with self.subTest(name, broken=broken[:30]):
                    with self.assertRaisesRegex((ValueError, KeyError), "frentes/tasks.json"):
                        write()
                    self.assertEqual({file: file.read_bytes() for file in self.root.rglob("*.json")}, before)

    def test_a_broken_file_of_a_renamed_front_is_found_by_its_name(self):
        fronts.rename(self.store, "+Tasks", "+Quadro")
        path = self.root / "frentes/tasks.json"
        good = path.read_text(encoding="utf-8")
        for broken in (json.dumps(dict(json.loads(good), agente=7)), good[:len(good) // 2]):
            path.write_text(broken, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "frentes/tasks.json"):
                fronts.define(self.store, "+Quadro")
            self.assertFalse((self.root / "frentes/quadro.json").exists())

    def test_an_optional_field_of_another_type_reads_as_empty_and_is_kept_by_the_next_writes(self):
        path = self.root / "frentes/tasks.json"
        good = json.loads(path.read_text(encoding="utf-8"))
        for field, value, empty in (("cuida", 7, None), ("assunto", ["a"], None), ("documentos", "doc", []), ("nomes_antigos", "x", []), ("desenvolvedor", ["$2"], None)):
            with self.subTest(field):
                path.write_text(json.dumps(dict(good, **{field: value, "cards": good["cards"] + ["solto"]})), encoding="utf-8")
                self.assertEqual((fronts.find(self.store, "+Tasks")[field], len(self.order())), (empty, 3))
                fronts.include(self.store, "+Tasks", self.ids[3])
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual((saved[field], len(self.order()), saved["cards"][-1]), (value, 4, "solto"))
                self.assertEqual({key: saved.get(key) for key in good if key not in ("cards", "atualizado", field)}, {key: good[key] for key in good if key not in ("cards", "atualizado", field)})
        path.write_text(json.dumps(dict(good, nomes_antigos="x", cuida=7)), encoding="utf-8")
        fronts.rename(self.store, "+Tasks", "+Quadro")  # o nome antigo entra no campo: o valor de antes vai para o lado
        fronts.define(self.store, "+Quadro", cares="telas")
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((saved["nomes_antigos"], saved["cuida"], saved["ilegiveis"], len(saved["cards"])), (["+Tasks"], "telas", dict(nomes_antigos="x", cuida=7), 3))


class PurposeTest(unittest.TestCase):
    def test_reads_what_each_front_is_for_from_the_docs(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(fronts.purposes(folder), {})
            (Path(folder) / "docs").mkdir()
            (Path(folder) / "docs" / "frentes.json").write_text(
                '{"frentes": [{"frente": "+Guia Novo", "serve": "Ensina a usar."}]}', encoding="utf-8")
            self.assertEqual(fronts.purposes(folder), {"guia-novo": "Ensina a usar."})
            self.assertEqual(fronts.purposes(None), {})
            (Path(folder) / "docs" / "frentes.json").write_text(
                '{"frentes": [{"frente": "+Um", "serve": null}, {"frente": "+Dois"}, 7, {"frente": "+Tres", "serve": "Serve."}]}', encoding="utf-8")
            self.assertEqual(fronts.purposes(folder), {"tres": "Serve."})


if __name__ == "__main__":
    unittest.main()
