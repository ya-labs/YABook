import contextlib
import datetime
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_tasks
from tasks_runtime import sheet
from tasks_runtime.commands import Tasks
from tasks_runtime.server import Board
from tasks_runtime.store import TaskStore, scaffold

DAY = "2026-11-11"


class DistributeTest(unittest.TestCase):
    def test_exact_total_by_largest_remainder(self):
        self.assertEqual(sheet.distribute(dict(a=3, b=1), 8, 1), dict(a=6, b=2))
        result = sheet.distribute(dict(a=1, b=1, c=1), 8, 1)
        self.assertEqual(sum(result.values()), 8)
        self.assertEqual(sorted(result.values()), [2, 3, 3])
        self.assertEqual(sheet.distribute(dict(a=1, b=2), 8, 0.5), dict(a=2.5, b=5.5))
        self.assertEqual(sheet.distribute(dict(a=10, b=0.01), 8, 1), dict(a=8))
        self.assertEqual(sheet.distribute({}, 8, 1), {})


class SheetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "dados"
        scaffold(self.root)
        self.store = TaskStore(self.root)
        self.tasks = Tasks(self.store, dict(machine="trabalho"))
        self.tasks.add("demanda", "Ajustar limite", demanda="1001", projeto="2001")
        self.tasks.add("projeto", "Melhorias do aplicativo", projeto="2001")
        self.tasks.add("issue", "Corrigir sincronização", projeto="2001", issue=["org/repo#5"])
        self.tasks.add("especificacao", "Especificar relatório", demanda="3001")
        self.tasks.add("tarefa", "Evoluir o YABook")

    def tearDown(self):
        self.tmp.cleanup()

    def windows(self, machine, task, count, start=8):
        path = self.root / "horas" / ("2026-11-%s.jsonl" % machine)
        with path.open("a", encoding="utf-8") as stream:
            for index in range(count):
                minute = (start * 60) + 15 * index
                stream.write(json.dumps(dict(tipo="janela", data=DAY, janela="%02d:%02d" % (minute // 60, minute % 60),
                                             tarefa=task)) + "\n")

    def cli(self, *argv):
        config = Path(self.tmp.name) / "cfg.json"
        config.write_text(json.dumps(dict(tasks=dict(root=str(self.root), machine="trabalho"))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = yabook_tasks.main(["--config", str(config), *argv])
        return code, json.loads(out.getvalue())

    def test_day_sheet_counts_codes_and_keeps_extras_outside_total(self):
        self.windows("trabalho", "demanda-1001", 8)            # 2h
        self.windows("trabalho", "projeto-2001", 8, start=10)  # 2h
        self.windows("trabalho", "issue-corrigir-sincronizacao", 8, start=12)  # 2h no projeto 2001
        self.windows("casa", "demanda-1001", 8)                # mesmas janelas em outra máquina
        self.windows("trabalho", "tarefa-evoluir-o-yabook", 8, start=16)  # 2h extra
        with patch("tasks_runtime.commands.today", lambda: __import__("datetime").date(2026, 11, 11)):
            self.tasks.log("especificacao-3001", 2, "levantamento", day=DAY)
            self.tasks.edit("demanda-1001", append="ajuste aplicado")
        result = sheet.day_sheet(self.store, DAY)
        self.assertEqual(result["total"], 8)
        totals = {(r["tipo"], r["codigo"]): r["total"] for r in result["linhas"]}
        self.assertEqual(totals, {("projeto", "2001"): 4, ("demanda", "1001"): 2, ("especificacao", "3001"): 2})
        projeto = next(r for r in result["linhas"] if r["tipo"] == "projeto")
        self.assertEqual(sorted(projeto["tarefas"]), ["issue-corrigir-sincronizacao", "projeto-2001"])
        self.assertEqual(result["extras"], [dict(tarefa="tarefa-evoluir-o-yabook", titulo="Evoluir o YABook", horas=2, capturado=2, informado=0, registrado=2)])
        espec = next(r for r in result["linhas"] if r["tipo"] == "especificacao")
        self.assertIn("levantamento", espec["observacao"])
        self.assertEqual(espec["rotulo"], "Especificação")
        self.assertIsNone(espec["inicio"])

    def test_window_correction_is_reversible_and_deduplicated_across_machines(self):
        self.windows("trabalho", "demanda-1001", 2)
        self.windows("casa", "demanda-1001", 1)
        original = (self.root / "horas" / "2026-11-casa.jsonl").read_text(encoding="utf-8")
        correction = dict(janela="08:00", tarefa="demanda-1001", ignorar=True)
        sheet.correct_windows(self.store, "trabalho", DAY, [correction])
        result = sheet.day_sheet(self.store, DAY)
        self.assertEqual(result["linhas"][0]["estimado"], 0.25)
        self.assertEqual((self.root / "horas" / "2026-11-casa.jsonl").read_text(encoding="utf-8"), original)
        sheet.correct_windows(self.store, "casa", DAY, [dict(correction, janela="08:15")])
        result = sheet.day_sheet(self.store, DAY)
        self.assertEqual(result["linhas"], [])
        self.assertEqual(result["total"], 0)
        self.assertTrue(all(j["ignorar"] for j in result["janelas"]))
        sheet.correct_windows(self.store, "casa", DAY, [dict(correction, ignorar=False)])
        self.assertEqual(sheet.day_sheet(self.store, DAY)["linhas"][0]["estimado"], 0.25)
        with self.assertRaises(ValueError):
            sheet.correct_windows(self.store, "casa", DAY, [dict(correction, janela="09:00")])

    def test_machine_filter_applies_to_day_week_manual_notes_and_corrections(self):
        selected = "projeto-2001"
        other = "issue-corrigir-sincronizacao"
        self.windows("trabalho", selected, 2)
        self.windows("casa", other, 3)
        self.tasks.log(selected, 1, "nota do trabalho", day=DAY, machine="Trabalho")
        self.tasks.log(selected, 2, "nota de casa", day=DAY, machine="casa")
        config = self.root / "config.yml"
        config.write_text(config.read_text(encoding="utf-8").replace("ficha:\n", "ficha:\n  maquina: Trabalho\n"),
                          encoding="utf-8")
        sheet.correct_windows(self.store, "casa", DAY, [dict(janela="08:15", tarefa=selected, ignorar=True)])

        result = sheet.day_sheet(self.store, DAY)
        self.assertEqual(result["capturado_total"], 0.25)
        self.assertEqual(result["informado_total"], 1)
        self.assertEqual(result["acumulado_total"], 1.25)
        self.assertEqual([window["tarefa"] for window in result["janelas"]], [selected, selected])
        self.assertEqual(result["linhas"][0]["tarefas"], [selected])
        self.assertIn("nota do trabalho", result["linhas"][0]["observacao"])
        self.assertNotIn("nota de casa", result["linhas"][0]["observacao"])
        self.assertEqual(sheet.week_sheet(self.store, DAY)["dias"], [result])
        board_day = next(day for day in Board(self.store).week(DAY)["dias"] if day["data"] == DAY)
        self.assertEqual((board_day["horas"], board_day["informado"], board_day["acumulado"]), (0.25, 1, 1.25))

    def test_observation_uses_complement_only_when_available(self):
        self.windows("trabalho", "demanda-1001", 4)
        plain = sheet.day_sheet(self.store, DAY)["linhas"][0]
        self.assertNotIn("complemento", plain)
        self.assertEqual(plain["observacao"], "")  # chamado dispensa observação
        local = sheet.day_sheet(self.store, DAY, lambda i: "detalhe local" if i == "demanda-1001" else None)
        self.assertEqual(local["linhas"][0]["complemento"], "detalhe local")

    def test_project_observation_summarizes_the_day(self):
        self.tasks.edit("projeto-2001", dict(nivel="epico"))
        self.tasks.add("issue", "Consultar clientes em atraso", projeto="2001", pai="projeto-2001",
                       ficha="tela de clientes em atraso no Gerencial Online")
        self.tasks.add("issue", "Exportar positivação mensal", projeto="2001", pai="projeto-2001")
        self.windows("trabalho", "projeto-2001", 8)                                 # horas no épico
        self.windows("trabalho", "issue-consultar-clientes-em-atraso", 4, start=10)  # horas na história
        with patch("tasks_runtime.commands.today", lambda: __import__("datetime").date(2026, 11, 11)):
            self.tasks.log("issue-consultar-clientes-em-atraso", 1, "ajuste do filtro por vendedor", day=DAY)
        with patch("tasks_runtime.store.now", lambda: DAY + "T15:00:00-03:00"):
            self.tasks.edit("issue-exportar-positivacao-mensal", dict(coluna="testes"))  # alterada no dia, sem horas
            self.tasks.edit("issue-corrigir-sincronizacao", append="Registro interno que não vai para a ficha")
        row = next(r for r in sheet.day_sheet(self.store, DAY)["linhas"] if r["tipo"] == "projeto")
        self.assertTrue(row["observacao"].startswith("Desenvolvimento: "), row["observacao"])
        self.assertIn("tela de clientes em atraso no Gerencial Online", row["observacao"])
        self.assertIn("exportar positivação mensal", row["observacao"])
        self.assertIn("ajuste do filtro por vendedor", row["observacao"])
        self.assertNotIn("Melhorias do aplicativo", row["observacao"])   # épico cede lugar às histórias
        self.assertNotIn("Registro interno", row["observacao"])
        self.assertNotIn("2026", row["observacao"])
        self.assertTrue(row["observacao"].endswith("."))
        self.assertEqual(row["observacao"].count("; "), row["observacao"].count(";"))

    def test_empty_day(self):
        result = sheet.day_sheet(self.store, DAY)
        self.assertEqual((result["total"], result["linhas"], result["extras"]), (0, [], []))

    def test_legacy_confirmation_is_preserved_but_ignored_in_day_and_week(self):
        self.windows("trabalho", "demanda-1001", 4)
        legacy = self.root / "fichas" / "2026-11.jsonl"
        original = json.dumps(dict(data=DAY, linhas=[dict(tipo="projeto", codigo="2001", total=6,
                               observacao="antiga")], extras=[])) + "\n"
        legacy.write_text(original, encoding="utf-8")
        day = sheet.day_sheet(self.store, DAY)
        week = sheet.week_sheet(self.store, DAY)
        self.assertNotIn("confirmada", day)
        self.assertEqual([(r["tipo"], r["codigo"], r["total"]) for r in day["linhas"]], [("demanda", "1001", 1.5)])
        self.assertEqual(week["totais"], [dict(tipo="demanda", codigo="1001", total=1.5)])
        self.assertEqual(legacy.read_text(encoding="utf-8"), original)
        correction = dict(janela="%02d:00" % 8, tarefa="demanda-1001", ignorar=True)
        sheet.correct_windows(self.store, "trabalho", DAY, [correction])
        self.assertEqual(sheet.day_sheet(self.store, DAY)["linhas"][0]["estimado"], 0.75)
        sheet.correct_windows(self.store, "trabalho", DAY,
                              [dict(correction, janela="08:%02d" % minute) for minute in (15, 30, 45)])
        self.assertEqual(sheet.day_sheet(self.store, DAY)["linhas"], [])
        self.assertEqual(sheet.week_sheet(self.store, DAY)["totais"], [])
        self.assertEqual(legacy.read_text(encoding="utf-8"), original)

    def test_note_with_unicode_line_separator_keeps_the_hours(self):
        for separator in ("\u2028", "\u2029", "\x85"):
            self.tasks.log("demanda-1001", 1, "Primeira%ssegunda" % separator, day=DAY)
        self.assertEqual(sheet.activity(self.root, DAY)[0], {"demanda-1001": 3})

    def test_short_date_of_hours_and_sent_question_is_the_last_one(self):
        with patch("tasks_runtime.commands.today", return_value=datetime.date(2027, 1, 5)):
            self.assertEqual(self.tasks.log("demanda-1001", 2, day="31/12")["data"], "2026-12-31")
            self.assertEqual(self.tasks.log("demanda-1001", 2, day="05/01")["data"], "2027-01-05")
            question = self.tasks.ask("Qual o prazo?", sent="31/12")["id"]
            self.assertEqual(self.store.get(question)["data"]["enviada_em"], "2026-12-31")
            self.assertEqual(self.cli("sheet", "--data", "31/12")[1]["data"], "2026-12-31")
            path = self.root / "horas" / "2026-12-trabalho.jsonl"
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(tipo="janela", data="2026-12-31", janela="08:00", tarefa="demanda-1001")) + "\n")
            moved = self.cli("horas", "mover", "--data", "31/12", "--de", "demanda-1001", "--para", "projeto-2001")
            self.assertEqual(moved[1]["data"], "2026-12-31")
            for text, day in (("sexta", "2027-01-01"), ("segunda-feira", "2027-01-04"), ("terça", "2027-01-05")):
                self.assertEqual(self.tasks.log("demanda-1001", 1, day=text)["data"], day)  # hoje é terça
            self.tasks.edit("demanda-1001", dict(prazo="terça"))
            self.assertEqual(self.store.get("demanda-1001")["data"]["prazo"], "2027-01-12")
            self.tasks.edit("demanda-1001", dict(prazo="31/12"))  # prazo continua no futuro
            self.assertEqual(self.store.get("demanda-1001")["data"]["prazo"], "2027-12-31")

    def test_cli(self):
        self.windows("trabalho", "demanda-1001", 4)
        code, day = self.cli("sheet", "--data", DAY)
        self.assertEqual((code, day["total"]), (0, 1.5))
        code, week = self.cli("sheet", "--data", DAY, "--semana")
        self.assertEqual(week["totais"][0]["total"], 1.5)
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                self.cli("sheet", "--confirm")



if __name__ == "__main__":
    unittest.main()
