import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_metricas
from tasks_runtime import panel


def day(dia, maquina, **extra):
    row = dict(versao=1, dia=dia, maquina=maquina,
               hook=dict(eventos={"PreToolUse": 10}, erros={"Stop": 1}, bloqueios={"Size ausente": 2},
                         liberados={"Size ausente": 1}, comandos={"plan": 1, "do dev ship": 2},
                         latencia_ms={"PreToolUse": dict(p50=10, p95=20, n=10)},
                         acoes_tasks={"anexo": {"pedida": 1, "espontanea": 1}},
                         issue_size_sync={"cli_issue_create": {"pendente": 1, "sincronizado": 2}}),
               contexto=dict(tokens=100, componentes={"memoria": 60, "regras": 40}, sessoes=1),
               memoria=dict(prompts=10, prompts_com_memoria=4, injetados=8, usados=2, tokens_injetados=500,
                            aprendizado=dict(aplicadas=3, descartadas=1, por_modo={"automatico": 3},
                                             por_gatilho={"agent": 2, "user": 1})),
               tarefas=dict(eventos={"editar": 5}, minutos=90, rodadas=3,
                            epicos_contexto=dict(elegiveis=5, em_dia=1, ausente=3, fora_do_padrao=1, sem_data=0,
                                                 desatualizado=0)),
               tokens=dict(turnos=2, requisicoes=6, entrada=100, cache_leitura=9800, cache_escrita=100, saida=50,
                           por_tarefa={"issue-x": dict(entrada=100, cache_leitura=9800, cache_escrita=100, saida=50)},
                           por_agente={"claude": dict(entrada=100, cache_leitura=9800, cache_escrita=100, saida=50)},
                           resposta=dict(n=2, mediana=1000, p90=2000)))
    row.update(extra)
    return row


class PanelTest(unittest.TestCase):
    def test_build_sums_days_and_machines_into_five_sections(self):
        data = panel.build([day("2026-12-10", "casa"), day("2026-12-11", "trabalho",
                                                           hook=dict(latencia_ms={"PreToolUse": dict(p50=40, p95=80, n=30)}))])
        self.assertEqual((data["dias"], data["de"], data["ate"]), (2, "2026-12-10", "2026-12-11"))
        self.assertEqual(data["maquinas"], {"casa": 1, "trabalho": 1})
        self.assertEqual(data["tarefas"]["horas"], 3.0)
        self.assertEqual(data["tarefas"]["origem"], {"anexo": {"pedida": 1, "espontanea": 1}})
        self.assertEqual(data["memoria"]["taxa_de_uso"], 0.25)
        self.assertEqual(data["memoria"]["aprendizado"]["por_gatilho"], {"agent": 4, "user": 2})
        self.assertEqual(data["plugin"]["latencia_ms"]["PreToolUse"], dict(n=40, p50=32.5, p95=65.0))
        self.assertEqual(data["plugin"]["bloqueios"], [dict(nome="Size ausente", total=2)])
        self.assertEqual(data["plugin"]["issue_size_sync"],
                         {"cli_issue_create": {"pendente": 1, "sincronizado": 2}})
        self.assertEqual(data["tokens"]["por_tarefa"], [dict(nome="issue-x", total=20100, saida=100)])
        self.assertEqual(data["tokens"]["contexto_injetado_pct"], 1.0)
        self.assertEqual(data["tokens"]["resposta"], dict(n=4, mediana=1000, p90=2000))
        self.assertEqual(data["comandos"]["mais_usados"][0], dict(nome="do dev ship", total=2))  # o 2º dia substitui o hook

    def test_old_summary_without_new_blocks_counts_as_zero(self):
        data = panel.build([dict(dia="2026-12-01", maquina="casa", hook={}, memoria={}, tarefas={})])
        self.assertEqual(data["tokens"]["turnos"], 0)
        self.assertEqual(data["tokens"]["resposta"], dict(n=0, mediana=None, p90=None))
        self.assertIsNone(data["memoria"]["taxa_de_uso"])
        self.assertIn("**Comandos**", panel.render(data))

    def test_render_is_short_and_handles_empty_period(self):
        text = panel.render(panel.build([day("2026-12-11", "casa")]))
        for section in ("**Tarefas**", "**Memória**", "**Plugin**", "**Tokens**", "**Comandos**"):
            self.assertIn(section, text)
        self.assertIn("1 pedidas, 1 espontâneas", text)
        self.assertIn("Épicos com contexto: 1 de 5 em dia (3 sem contexto, 1 fora do padrão)", text)
        self.assertIn("Resposta final: mediana 1,0 mil caracteres, p90 2,0 mil (2 respostas)", text)
        self.assertIn("Sincronização de Size por caminho: CLI: 1 pendentes, 2 sincronizados", text)
        self.assertLess(len(text), 2500)
        self.assertIn("Sem resumos", panel.render(panel.build([])))

    def test_command_reads_tasks_repository_and_filters_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "tasks"
            (root / "metricas").mkdir(parents=True)
            for machine in ("casa", "trabalho"):
                (root / "metricas" / f"2026-12-{machine}.jsonl").write_text(
                    json.dumps(day(__import__("datetime").date.today().isoformat(), machine)) + "\n", encoding="utf-8")
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps(dict(tasks=dict(root=str(root), machine="casa"))), encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(yabook_metricas.main(["--config", str(config), "--maquina", "trabalho", "--json"]), 0)
            self.assertEqual(json.loads(output.getvalue())["maquinas"], {"trabalho": 1})
            empty = Path(tmp) / "vazio.json"
            empty.write_text("{}", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(yabook_metricas.main(["--config", str(empty)]), 1)


if __name__ == "__main__":
    unittest.main()
