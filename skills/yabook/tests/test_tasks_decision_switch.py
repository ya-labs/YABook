"""Ligar e desligar na tela a notificação de cada decisão (#1230): a chave no config.json e o que ela muda no aviso."""
import datetime
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]

from tasks_runtime import accounts, decision_alert, decisions, editing, init, server  # noqa: E402
from tasks_runtime.store import TaskStore, scaffold  # noqa: E402

ROUTE = "api/avisos/decisoes"


def ago(minutes):
    return (datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutes)).isoformat()


class SwitchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="yabook-aviso-", ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = self.root / "config.json"
        self.full = dict(memory_root="fora", tasks=dict(machine="casa", root="dados", policy="manual", novo={"é": [1, 2]}), pcs_iguais=dict(ligado=True))
        self.config.write_text(json.dumps(self.full, ensure_ascii=False), encoding="utf-8")
        scaffold(self.root / "dados")
        self.store, self.items, self.shown = TaskStore(self.root / "dados"), [], []
        for item in (patch.dict(os.environ, YABOOK_CONFIG=str(self.config)),
                     patch.object(accounts, "notify", lambda text, title, link: self.shown.append(title)),
                     patch.object(decisions, "overview", lambda *a, **k: dict(decisoes=[dict(item) for item in self.items]))):
            item.start()
            self.addCleanup(item.stop)
        self.watch = self.board()
        self.watch.tick()  # a primeira volta só registra o que já existia

    def board(self):
        return decision_alert.Watch(self.store, dict(self.full["tasks"]), "u", config=str(self.config))

    def ask(self, key, minutes):
        self.items.append(dict(chave=key, marca=None, chat=None, origem="chat", em=ago(minutes), espera_desde=ago(minutes), nome=key, resumo="r"))

    def age(self, key, minutes):
        """O tempo passa: a espera fica velha o bastante para avisar."""
        next(item for item in self.items if item["chave"] == key)["espera_desde"] = ago(minutes)

    def switch(self, on):
        return decision_alert.handle(self.store, str(self.config), dict(ligado=on))

    def edit(self, on):
        """Alguém muda o arquivo por fora."""
        init.write_config(self.config, dict(self.full, tasks=dict(self.full["tasks"], avisar_decisoes=on)))

    def ticks(self, watch=None, times=3):
        for _ in range(times):
            (watch or self.watch).tick()
        return self.shown

    # Aviso ------------------------------------------------------------------
    def test_off_is_silent_and_on_again_warns_only_what_is_new(self):
        self.switch(False)
        self.ask("velha", 30), self.ask("jovem", 2)
        before = self.watch.mark
        self.assertEqual(self.ticks(), [])
        self.assertNotEqual(self.watch.mark, before)  # o número e a lista continuam
        self.switch(True)
        self.age("jovem", 11)
        self.assertEqual(self.ticks(), [])
        self.ask("nova", 0)
        with patch("tasks_runtime.waiting.young", return_value=False):
            self.assertEqual(self.ticks(), ["Decisão: nova"])

    def test_off_and_on_between_two_ticks(self):
        self.ask("esperando", 30)
        self.watch.tick()
        self.assertEqual(self.watch.waiting, {"esperando"})  # avisaria na próxima volta
        self.ask("jovem", 2)
        self.switch(False), self.switch(True)
        self.assertEqual(self.ticks(), [])
        self.age("jovem", 11)
        self.assertEqual(self.ticks(), [])

    def test_a_decision_that_arrives_right_after_turning_on_still_warns(self):
        self.switch(False), self.ticks()
        self.switch(True)
        moment = datetime.datetime.now().astimezone() + datetime.timedelta(seconds=2)
        self.items.append(dict(chave="nova", marca=None, chat=None, origem="chat", em=moment.isoformat(), espera_desde=moment.isoformat(), nome="nova", resumo="r"))
        with patch("tasks_runtime.waiting.young", return_value=False):
            self.assertEqual(self.ticks(), ["Decisão: nova"])

    def test_the_file_changed_outside_counts_at_once_and_after_restart(self):
        self.edit(False)
        self.ask("a", 30)
        self.assertEqual(self.ticks(), [])
        self.assertEqual(self.ticks(self.board()), [])
        self.ask("b", 30)  # chega com o quadro fechado, e a chave é religada antes de abrir
        self.edit(True)
        self.assertEqual(self.ticks(self.board()), [])

    def test_two_boards_follow_the_same_switch(self):
        other = self.board()
        other.tick()
        self.switch(False)
        self.ask("a", 30)
        self.ticks(), self.ticks(other)
        self.switch(True)
        self.ticks(), self.ticks(other)
        self.assertEqual(self.shown, [])

    def test_turning_off_during_the_reading_holds_the_alert(self):
        self.ask("a", 30)
        self.watch.tick()

        def slow(*args, **kwargs):
            self.switch(False)
            return dict(decisoes=list(self.items))
        with patch.object(decisions, "overview", slow):
            self.watch.tick()
        self.assertEqual(self.ticks(), [])

    def test_unreadable_file_keeps_the_last_choice(self):
        self.switch(False), self.ticks()
        self.config.write_text("{", encoding="utf-8")
        self.ask("a", 30)
        self.assertEqual(self.ticks(), [])

    def test_off_does_not_rewrite_the_record_at_every_tick(self):
        self.switch(False), self.ticks()
        with patch.object(decisions, "save_state") as save:
            self.ticks()
        save.assert_not_called()

    # Gravação ---------------------------------------------------------------
    def test_only_this_key_changes(self):
        self.assertEqual(self.switch(False), dict(ligado=False))
        self.assertEqual(json.loads(self.config.read_text(encoding="utf-8")), dict(self.full, tasks=dict(self.full["tasks"], avisar_decisoes=False)))

    def test_writes_together_lose_nothing(self):
        failures = []

        def run(n):
            try:
                self.switch(bool(n % 2))
            except Exception as error:
                failures.append(error)
        threads = [threading.Thread(target=run, args=(n,)) for n in range(12)]
        [thread.start() for thread in threads], [thread.join() for thread in threads]
        self.assertEqual(failures, [])
        saved = json.loads(self.config.read_text(encoding="utf-8"))
        saved["tasks"].pop("avisar_decisoes", None)
        self.assertEqual(saved, self.full)

    def test_unreadable_file_is_not_overwritten(self):
        for text in ("{", "[]", "{}", '{"tasks": 3}'):
            self.config.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Nada foi alterado"):
                self.switch(False)
            self.assertEqual(self.config.read_text(encoding="utf-8"), text)
        self.config.unlink()
        with self.assertRaises(ValueError):
            self.switch(False)
        self.assertFalse(self.config.exists())

    def test_route_needs_the_token_answers_only_the_switch_and_does_not_sync(self):
        synced = []
        site = server.make_server(self.store, dict(self.full["tasks"]), port=0, writer=editing.handle, schedule_sync=lambda: synced.append(1), config=str(self.config))
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        server.start_background(site)
        token = site.RequestHandlerClass.token

        def call(body=None, key=token):
            request = urllib.request.Request("http://127.0.0.1:%d/%s" % (site.server_address[1], ROUTE), headers={"X-YABook-Token": key},
                                             data=None if body is None else json.dumps(body).encode())
            try:
                with urllib.request.urlopen(request) as answer:
                    return answer.status, json.load(answer)
            except urllib.error.HTTPError as error:
                return error.code, json.load(error)
        self.assertEqual(call(), (200, dict(ligado=True)))
        self.assertEqual(call(dict(ligado=False)), (200, dict(ligado=False)))
        self.assertEqual(call(), (200, dict(ligado=False)))
        self.assertEqual([call(key="x")[0], call(dict(ligado=True), key="x")[0], call(dict(ligado="não"))[0], call([])[0]], [403, 403, 400, 400])
        with patch.object(init, "write_config", side_effect=PermissionError(13, "negado", str(self.config))):
            status, answer = call(dict(ligado=True))
        self.assertEqual((status, answer), (400, dict(error=decision_alert.UNWRITTEN)))  # sem o caminho do arquivo
        self.assertEqual(call(), (200, dict(ligado=False)))
        self.assertEqual(synced, [])


if __name__ == "__main__":
    unittest.main()
