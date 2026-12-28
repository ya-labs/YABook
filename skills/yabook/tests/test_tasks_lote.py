"""`task lote` (#1015): o mesmo resultado das ações avulsas, numa chamada, sem gravar pela metade."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import real_config
import yabook_tasks
from tasks_runtime import lote, reminders
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:\d{2})?")


class LoteTest(unittest.TestCase):
    def setUp(self):
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            if name in os.environ:
                self.addCleanup(os.environ.__setitem__, name, os.environ.pop(name))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        scheduled = patch("tasks_runtime.sync_worker.schedule")
        self.schedule = scheduled.start()
        self.addCleanup(scheduled.stop)
        self.store, self.config = self.base("lote")

    def base(self, name):
        root, config = self.tmp / name / "dados", self.tmp / name / "config.json"
        scaffold(root)
        real_config.write(config, tasks_root=root)
        store = TaskStore(root)
        tasks = Tasks(store, dict(machine="casa"))
        for title in ("Ligar a tela", "Medir o gasto"):
            tasks.add("tarefa", title, coluna="pronto")
        return store, config

    def cli(self, *argv, config=None, stdin=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch("sys.stdin", io.StringIO(stdin or "")):
            code = yabook_tasks.main(["--config", str(config or self.config), *argv])
        return code, output.getvalue()

    def batch(self, actions):
        return self.cli("lote", stdin=json.dumps(actions, ensure_ascii=False))

    def cards(self, store):
        """Os cards sem as datas, que mudam de uma base para a outra."""
        return [STAMP.sub("", json.dumps(dict(item["data"], corpo=item.get("body", "")), sort_keys=True, ensure_ascii=False))
                for item in sorted(TaskStore(store.root).list(), key=lambda item: item["data"]["numero"])]

    def files(self, store):
        return {path.relative_to(store.root).as_posix(): path.read_bytes() for path in store.root.rglob("*")
                if path.is_file() and path.relative_to(store.root).parts[0] != "local"}

    ACTIONS = [
        dict(acao="registrar", card="@1", texto="tela ligada"),
        dict(acao="proximo-passo", card="@1", texto="medir"),
        dict(acao="anotar", card="@2", titulo="Medida", texto="-5% de gasto"),
        dict(acao="mover", card="@2", coluna="andamento"),
        dict(acao="editar", card="@2", prazo="2027-01-10", ref=["yabook:a", "yabook:b"]),
        dict(acao="concluir", card="@1", cobertura_size="completa"),
        dict(acao="lembrete", texto="conferir a medida", destino="maquina:qualquer"),
    ]
    SINGLE = [
        ["edit", "@1", "--append=tela ligada"],
        ["edit", "@1", "--proximo-passo=medir"],
        ["anotacao", "@2", "criar", "--titulo=Medida", "--texto=-5% de gasto"],
        ["edit", "@2", "--coluna=andamento"],
        ["edit", "@2", "--prazo=2027-01-10", "--ref=yabook:a", "--ref=yabook:b"],
        ["edit", "@1", "--coluna=concluido", "--cobertura-size=completa"],
        ["lembrete", "add", "--texto=conferir a medida", "--destino=maquina:qualquer"],
    ]

    def test_one_call_does_what_the_single_commands_do(self):
        single_store, single_config = self.base("avulso")
        single = [self.cli(*argv, config=single_config) for argv in self.SINGLE]
        self.assertEqual([code for code, _ in single], [0] * len(single), single)
        self.schedule.reset_mock()
        code, output = self.batch(self.ACTIONS)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.cards(self.store), self.cards(single_store))
        self.assertEqual([item["texto"] for item in reminders.pending(self.store.root)], ["conferir a medida"])
        self.assertEqual(len(output.splitlines()), len(self.ACTIONS))
        self.schedule.assert_called_once()
        size = sum(len(text) for _, text in single)
        sys.__stderr__.write("\n  avulso: %d chamadas, %d caracteres; lote: 1 chamada, %d caracteres\n"
                             % (len(single), size, len(output)))
        self.assertLess(len(output), size / 5)

    def test_one_refused_action_writes_nothing_and_says_which(self):
        before = self.files(self.store)
        for bad, reason in ((dict(acao="mover", card="@9", coluna="andamento"), "@9"),
                            (dict(acao="mover", card="@2", coluna="nenhuma"), "nenhuma"),
                            (dict(acao="editar", card="@2", size="9"), "size"),
                            (dict(acao="executar", card="@2"), "desconhecida"),
                            (dict(acao="registrar", card="@2", texto="x", comando="forget"), "comando"),
                            (dict(acao="registrar", card="--help", texto="x"), "card"),
                            (dict(acao="capturar"), "lote")):
            code, output = self.batch([self.ACTIONS[0], self.ACTIONS[6], bad])
            self.assertEqual(code, 1, output)
            self.assertTrue(output.startswith("Nada gravado.\n3 recusada"), output)
            self.assertIn(reason, output)
        self.assertEqual(self.files(self.store), before)
        self.schedule.assert_not_called()

    def test_rules_of_the_single_command_apply_inside_the_batch(self):
        code, output = self.cli("edit", "@1", "--coluna=concluido", "--motivo-conclusao=repassada")
        self.assertEqual(code, 1, output)
        reason = json.loads(output)["error"]
        code, output = self.batch([dict(acao="concluir", card="@1", motivo_conclusao="repassada")])
        self.assertEqual(code, 1, output)
        self.assertIn(reason[:60], output)

    def test_failure_in_the_middle_says_what_went_in_and_the_repeat_does_not_duplicate(self):
        real = yabook_tasks.run

        def broken(args):
            if args.command == "anotacao" and Path(args.config) == self.config:
                raise OSError("disco cheio")
            return real(args)

        with patch.object(yabook_tasks, "run", broken):
            code, output = self.batch(self.ACTIONS[:4])
        self.assertEqual(code, 1, output)
        self.assertEqual([line.split()[:2] for line in output.splitlines()[:3]], [["1", "ok"], ["2", "ok"], ["3", "falhou"]])
        self.assertIn("disco cheio", output)
        code, output = self.batch(self.ACTIONS[:4])
        self.assertEqual(code, 0, output)
        self.assertEqual([line.split()[1] for line in output.splitlines()], ["já", "já", "ok", "ok"])
        again = self.batch(self.ACTIONS[:4])
        self.assertEqual(again[1].count("já aplicada"), 4)
        body = TaskStore(self.store.root).get(self.store.resolve("@1"))["body"]
        self.assertEqual(body.count("tela ligada"), 1)

    def test_interrupted_action_is_not_redone_and_is_reported(self):
        real = yabook_tasks.run

        def killed(args):
            if args.command == "edit" and Path(args.config) == self.config:
                raise KeyboardInterrupt
            return real(args)

        with patch.object(yabook_tasks, "run", killed), self.assertRaises(KeyboardInterrupt):
            self.batch(self.ACTIONS[:1])
        code, output = self.batch(self.ACTIONS[:1])
        self.assertEqual(code, 1, output)
        self.assertIn("1 incerta", output)

    def test_capture_goes_through_task_capture(self):
        item = dict(tipo="tarefa", titulo="Publicar a medida", size=1, descricao="")
        code, output = self.batch([dict(acao="capturar", lote=dict(itens=[item]))])
        single_store, single_config = self.base("avulso")
        path = self.tmp / "captura.json"
        path.write_text(json.dumps(dict(itens=[item])), encoding="utf-8")
        other, text = self.cli("capture", "--input", str(path), "--apply", config=single_config)
        self.assertEqual(code, other, output + text)
        self.assertEqual(self.cards(self.store), self.cards(single_store))


if __name__ == "__main__":
    unittest.main()
