import datetime
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import capture, conversations, loose_hours, rounds
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

TODAY = datetime.datetime(2026, 12, 18, 9, 10, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))
CHAT = "cd40391b-cd53-4398-b6f7-0d21f4e7eb4a"
SESSION = hashlib.sha256(CHAT.encode()).hexdigest()


def days(count):
    return datetime.timedelta(days=count)


class LooseHoursTest(unittest.TestCase):
    """#878: horas sem tarefa resolvidas pela pessoa no painel Agora."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.cfg = dict(root=str(self.root), machine="trabalho")
        self.tasks = Tasks(self.store, self.cfg)
        self.tasks.add("tarefa", "A")
        self.tasks.add("tarefa", "B")

    def work(self, when, session=SESSION, text="continuar"):
        return capture.prompt(dict(tasks=self.cfg), session, when, text)

    def state(self, session=SESSION):
        return capture._read(capture._session_file(self.store, session), {})

    def hours(self):
        return sorted((row["data"], row["janela"], row["tarefa"]) for path in (self.root / "horas").glob("*.jsonl")
                      for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()))

    def resolve(self, target=None, **options):
        return loose_hours.resolve(self.store, self.cfg, SESSION, target, when=TODAY, apply=True, **options)

    def transcript(self, entry="claude-vscode", conversation=CHAT, text="oi"):
        path = Path(self.tmp.name) / (conversation + ".jsonl")
        rows = [dict(type="user", entrypoint=entry, timestamp=TODAY.isoformat(), message=dict(role="user", content=text)),
                dict(type="assistant", entrypoint=entry, timestamp=TODAY.isoformat(),
                     message=dict(role="assistant", stop_reason="end_turn", content=[dict(type="text", text="feito")]))]
        path.write_text("\n".join(json.dumps(row, separators=(",", ":")) for row in rows) + "\n", encoding="utf-8")
        return path

    def listing(self, files, now=TODAY, cfg=None):
        with patch.object(conversations, "_files", return_value=files), patch.object(rounds, "_codex_transcripts", return_value={}):
            return loose_hours.listing(self.store, cfg or self.cfg, now)

    def test_previous_days_are_kept_for_a_week(self):
        for count in (7, 6, 1, 0):
            self.work(TODAY - days(count))
        self.assertEqual([item[0] for item in self.state()["pendentes"]], ["2026-12-12", "2026-12-17", "2026-12-18"])

    def test_choice_by_the_agent_takes_only_today_and_keeps_the_rest(self):
        self.work(TODAY - days(1))
        self.work(TODAY)
        capture.set_active(self.store, SESSION, "tarefa-a", self.cfg, when=TODAY)
        self.assertEqual(self.hours(), [("2026-12-18", "09:00", "tarefa-a")])
        self.assertEqual(self.state()["pendentes"], [["2026-12-17", "09:00", 30]])
        self.work(TODAY + datetime.timedelta(minutes=30))
        self.assertEqual(self.state()["pendentes"], [["2026-12-17", "09:00", 30]])

    def test_general_work_in_an_epic_keeps_the_hours_to_resolve(self):
        epic = self.tasks.add("projeto", "Geral", projeto="9001", coluna="andamento", nivel="epico")["id"]
        self.work(TODAY)
        capture.set_active(self.store, SESSION, epic, self.cfg, when=TODAY)
        self.assertEqual(self.state()["pendentes"], [["2026-12-18", "09:00", 30]])

    def test_person_choice_records_each_window_on_its_day_once(self):
        self.work(TODAY - days(1))
        self.work(TODAY)
        capture.mark(self.store, "trabalho", "tarefa-b", TODAY)
        capture.mark(self.store, "trabalho", "tarefa-a", TODAY - days(1))
        result = self.resolve("@1")
        self.assertEqual((result["minutos"], result["tarefa"]), (60, "tarefa-a"))
        self.assertEqual(result["atribuidas"], [["2026-12-18", "09:00", 30]])  # a de ontem já estava na tarefa
        self.assertEqual(self.hours(), [("2026-12-17", "09:00", "tarefa-a"), ("2026-12-18", "09:00", "tarefa-a"),
                                        ("2026-12-18", "09:00", "tarefa-b")])
        self.assertEqual(self.state()["ativa"], "tarefa-a")
        self.assertNotIn("pendentes", self.state())
        capture.mark(self.store, "trabalho", "tarefa-b", TODAY)  # lançar em dia anterior não esquece as marcas de hoje
        self.assertEqual(len(self.hours()), 3)

    def test_person_choice_keeps_the_active_task_and_accepts_a_closed_one(self):
        self.work(TODAY - days(1))
        capture.set_active(self.store, SESSION, "tarefa-b", self.cfg, when=TODAY)
        self.resolve("tarefa-a")
        self.assertEqual(self.state()["ativa"], "tarefa-b")
        self.assertEqual(self.hours(), [("2026-12-17", "09:00", "tarefa-a")])
        other = "outra"
        self.work(TODAY, other)
        self.tasks.edit("tarefa-a", dict(coluna="concluido"))
        loose_hours.resolve(self.store, self.cfg, other, "tarefa-a", when=TODAY, apply=True)
        self.assertIn(("2026-12-18", "09:00", "tarefa-a"), self.hours())
        self.assertNotIn("ativa", self.state(other))

    def test_discard_stops_counting_until_a_new_choice(self):
        self.work(TODAY)
        self.resolve(discard=True)
        self.assertEqual(self.hours(), [])
        self.work(TODAY + datetime.timedelta(minutes=30))
        self.assertNotIn("pendentes", self.state())
        capture.set_active(self.store, SESSION, "tarefa-a", self.cfg, when=TODAY)
        self.work(TODAY + datetime.timedelta(minutes=60))
        self.assertEqual(self.hours(), [("2026-12-18", "10:00", "tarefa-a")])

    def test_preview_writes_nothing_and_changed_hours_are_refused(self):
        self.work(TODAY)
        plan = loose_hours.resolve(self.store, self.cfg, SESSION, "tarefa-a", when=TODAY)
        self.assertEqual((self.hours(), plan["minutos"]), ([], 30))
        self.work(TODAY + datetime.timedelta(minutes=30))
        with self.assertRaisesRegex(ValueError, "mudaram"):
            self.resolve("tarefa-a", approval_hash=plan["approval_hash"])
        with self.assertRaisesRegex(ValueError, "Política manual"):
            loose_hours.resolve(self.store, dict(self.cfg, policy="manual"), SESSION, "tarefa-a", apply=True, when=TODAY)
        with self.assertRaisesRegex(ValueError, "--descartar"):
            self.resolve()
        question = self.tasks.ask("Qual prazo?")["id"]
        with self.assertRaisesRegex(ValueError, "Pergunta"):
            self.resolve(question)
        self.assertEqual(self.hours(), [])

    def test_listing_has_only_chats_of_the_person_with_history_here(self):
        robot, silent = "0a40391b-cd53-4398-b6f7-0d21f4e7eb4a", "1b40391b-cd53-4398-b6f7-0d21f4e7eb4a"
        files = {CHAT: self.transcript(), robot: self.transcript("sdk-cli", robot)}
        for conversation in (CHAT, robot, silent):
            self.work(TODAY - days(1), hashlib.sha256(conversation.encode()).hexdigest())
        self.work(TODAY)
        found = self.listing(files)
        self.assertEqual([(item["conversa"], item["sessao"], item["minutos"], item["dias"], item["tarefa"]) for item in found],
                         [(CHAT, SESSION, 60, ["2026-12-17", "2026-12-18"], None)])
        self.assertEqual(self.listing(files, TODAY + days(8)), [])
        self.assertEqual(self.listing(files, cfg=dict(self.cfg, retroativo=False)), [])
        self.resolve("tarefa-a")
        self.assertEqual(self.listing(files), [])

    def test_cli_lists_and_resolves(self):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(dict(tasks=self.cfg)), encoding="utf-8")
        run = lambda *args: yabook_tasks.run(yabook_tasks.build_parser().parse_args(["--config", str(config), *args]))
        self.work(datetime.datetime.now().astimezone())
        files = {CHAT: self.transcript()}
        with patch.object(conversations, "_files", return_value=files), patch.object(rounds, "_codex_transcripts", return_value={}):
            result = run("conversas", "--desta-maquina")
            self.assertEqual(result["horas_sem_tarefa"][0]["sessao"], SESSION)
            self.assertIn("retro", result)
            self.assertEqual(list(run("conversas")), ["conversas"])
        plan = run("retroativo", "--sessao", SESSION, "--tarefa", "@1")
        run("retroativo", "--sessao", SESSION, "--tarefa", "@1", "--apply", "--approval-hash", plan["approval_hash"])
        self.assertEqual([row[2] for row in self.hours()], ["tarefa-a"])


if __name__ == "__main__":
    unittest.main()
