import contextlib
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import capture, events, metrics
from tasks_runtime.store import TaskStore, scaffold
from test_tasks_store import GIT_ENV

DAY = datetime.date(2026, 12, 11)


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.stats = self.base / "config" / "hook-stats.jsonl"
        self.stats.parent.mkdir()
        self.write_stats(
            dict(ts="2026-12-11T10:00:00", event="UserPromptSubmit", ids=["a", "b"], tokens=120,
                 componentes=dict(memoria=120, regras=40), sessao="s1"),
            dict(ts="2026-12-11T10:01:00", event="UserPromptSubmit", sessao="s1"),
            dict(ts="2026-12-11T10:02:00", event="PreToolUse", result="deny",
                 reason="YABook: edição direta em branch protegida; crie a branch."),
            dict(ts="2026-12-11T10:03:00", event="tasks.stop", result="ok", ms=40.0),
            dict(ts="2026-12-11T10:04:00", event="tasks.stop", result="erro", ms=80.0),
            dict(ts="2026-12-11T10:05:00", event="MemoriaUso", injetados=2, usados=["a"]),
            dict(ts="2026-12-11T10:06:00", event="IssueSizeSync", source="cli_issue_create", status="pendente"),
            dict(ts="2026-12-11T10:07:00", event="IssueSizeSync", source="cli_issue_create", status="sincronizado"),
            dict(ts="2026-12-11T10:08:00", event="IssueSizeSync", source="hook_issue_create", status="falhou"),
            dict(ts="2026-12-10T23:59:00", event="SessionStart", componentes=dict(regras=500), sessao="s0"),
        )

    def write_stats(self, *items):
        self.stats.write_text("".join(json.dumps(item) + "\n" for item in items), encoding="utf-8")

    def test_summary_counts_hook_memory_context_and_tasks_of_the_day(self):
        (self.root / "eventos").mkdir(exist_ok=True)
        (self.root / "eventos" / "2026-12-casa.jsonl").write_text(
            json.dumps(dict(ts="2026-12-11T09:00:00-03:00", acao="criar", tarefa="t1")) + "\n"
            + json.dumps(dict(ts="2026-12-10T09:00:00-03:00", acao="mover", tarefa="t1")) + "\n", encoding="utf-8")
        (self.root / "horas").mkdir(exist_ok=True)
        (self.root / "horas" / "2026-12-casa.jsonl").write_text(
            json.dumps(dict(tipo="janela", data="2026-12-11", janela="09:00", minutos=30, tarefa="t1")) + "\n"
            + json.dumps(dict(tipo="janela", data="2026-12-10", janela="09:00", minutos=30, tarefa="t1")) + "\n",
            encoding="utf-8")
        (self.root / "rodadas" / "t1").mkdir(parents=True)
        (self.root / "rodadas" / "t1" / "casa.jsonl").write_text(json.dumps(dict(ts="2026-12-11T11:00:00-03:00")) + "\n",
                                                                 encoding="utf-8")
        stats = list(metrics._lines(self.stats))
        summary = metrics.summarize(self.root, "Casa", "2026-12-11", stats)
        self.assertEqual(summary["maquina"], "casa")
        self.assertEqual(summary["hook"]["bloqueios"], {"edição direta em branch protegida": 1})
        self.assertEqual(summary["hook"]["erros"], {"tasks.stop": 1})
        self.assertEqual(summary["hook"]["latencia_ms"]["tasks.stop"]["n"], 2)
        self.assertEqual(summary["hook"]["issue_size_sync"], {
            "cli_issue_create": {"pendente": 1, "sincronizado": 1},
            "hook_issue_create": {"falhou": 1},
        })
        self.assertEqual(summary["memoria"], dict(prompts=2, prompts_com_memoria=1, injetados=2,
                                                  tokens_injetados=120, usados=1))
        self.assertEqual(summary["contexto"], dict(tokens=160, componentes=dict(memoria=120, regras=40), sessoes=1))
        self.assertEqual(summary["tarefas"], dict(eventos=dict(criar=1), minutos=30, rodadas=1, epicos_contexto=None))
        self.assertNotIn("SessionStart", summary["hook"]["eventos"])

    def test_refresh_is_idempotent_throttled_and_skips_idle_days(self):
        written = metrics.refresh(self.root, "casa", self.stats, today=DAY, force=True)
        self.assertEqual(written, ["2026-12-10", "2026-12-11"])
        path = self.root / "metricas" / "2026-12-casa.jsonl"
        before = path.read_text(encoding="utf-8")
        self.assertEqual(metrics.refresh(self.root, "casa", self.stats, today=DAY, force=True), [])
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(len(before.splitlines()), 2)
        self.write_stats(*[dict(ts="2026-12-11T12:00:00", event="UserPromptSubmit")] * 12)
        self.assertEqual(metrics.refresh(self.root, "casa", self.stats, today=DAY), [])  # dentro do intervalo
        self.assertEqual(metrics.refresh(self.root, "casa", self.stats, today=DAY, force=True), ["2026-12-11"])
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["dia"] for row in rows], ["2026-12-10", "2026-12-11"])
        self.assertEqual(rows[1]["memoria"]["prompts"], 12)

    def test_day_that_left_the_hook_log_keeps_its_counts(self):
        def day():
            rows = metrics._lines(self.root / "metricas" / "2026-12-casa.jsonl")
            return next(row for row in rows if row["dia"] == "2026-12-11")
        metrics.refresh(self.root, "casa", self.stats, today=DAY, force=True)
        full = day()
        later = DAY + datetime.timedelta(days=1)
        last = dict(ts="2026-12-11T10:01:00", event="UserPromptSubmit", sessao="s1")
        for remaining in ([], [last]):  # o registro girou: o dia sumiu ou ficou pela metade
            self.write_stats(*remaining, dict(ts="2026-12-12T08:00:00", event="SessionStart"))
            (self.root / "horas").mkdir(exist_ok=True)
            (self.root / "horas" / "2026-12-casa.jsonl").write_text(
                json.dumps(dict(tipo="janela", data="2026-12-11", janela="09:00", minutos=30, tarefa="t1")) + "\n",
                encoding="utf-8")
            metrics.refresh(self.root, "casa", self.stats, today=later, force=True)
            for group in ("hook", "contexto", "memoria"):
                self.assertEqual(day()[group], full[group], (group, remaining))
            self.assertEqual(day()["tarefas"]["minutos"], 30)  # o que não vem do registro continua atualizando
        self.write_stats(*[last] * 20)
        metrics.refresh(self.root, "casa", self.stats, today=later, force=True)
        self.assertEqual(day()["hook"]["eventos"], {"UserPromptSubmit": 20})

    def test_read_joins_machines_and_filters_one(self):
        metrics.refresh(self.root, "casa", self.stats, today=DAY, force=True)
        metrics.write(self.root, dict(versao=1, dia="2026-12-11", maquina="trabalho", hook={}, tarefas={}))
        both = metrics.read(self.root, days=1, today=DAY)
        self.assertEqual([(row["dia"], row["maquina"]) for row in both], [("2026-12-11", "casa"), ("2026-12-11", "trabalho")])
        self.assertEqual([row["maquina"] for row in metrics.read(self.root, days=1, machine="Trabalho", today=DAY)],
                         ["trabalho"])

    def test_stop_commits_metrics_with_the_turn_and_ignores_local_marker(self):
        env = patch.dict(os.environ, GIT_ENV)
        env.start(); self.addCleanup(env.stop)
        git = lambda *args: subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True)
        git("init", "-q", "-b", "main"); git("add", "-A"); git("commit", "-q", "-m", "inicio")
        events.record(self.root, "casa", "agente", "criar", tarefa="t1")
        cfg = dict(tasks=dict(root=str(self.root), machine="casa"))
        result = capture.stop(cfg, self.stats.parent / "config.json", spawn=False)
        self.assertTrue(result["commit"])
        files = git("ls-files").stdout.splitlines()
        self.assertTrue(any(name.startswith("metricas/") for name in files), files)
        self.assertFalse(any(name.startswith("local/") for name in files))

    def test_summary_counts_memory_learning_of_this_machine(self):
        memory = self.base / "memoria"
        (memory / "history").mkdir(parents=True)
        receipt = lambda machine: dict(created_at="2026-12-11T15:00:00+00:00", actor="claude", machine=machine,
                                       assessment=dict(learning=dict(trigger="agent", mode="automatic")))
        for name, machine in (("P-1", "casa"), ("P-2", "trabalho"), ("P-3", None)):
            (memory / "history" / (name + ".json")).write_text(json.dumps(receipt(machine)), encoding="utf-8")
        summary = metrics.summarize(self.root, "casa", "2026-12-11", [], memory_root=memory)
        self.assertEqual(summary["memoria"]["aprendizado"]["aplicadas"], 1)
        self.assertNotIn("aprendizado", metrics.summarize(self.root, "casa", "2026-12-11", [])["memoria"])

    def test_unreadable_month_is_not_rewritten(self):
        for day in ("2026-12-10", "2026-12-11"):
            metrics.write(self.root, dict(maquina="casa", dia=day, tarefas={}))
        path = self.root / "metricas" / "2026-12-casa.jsonl"
        real = Path.read_text

        def denied(target, *args, **options):
            if target == path:
                raise PermissionError(13, "Acesso negado")
            return real(target, *args, **options)

        with patch.object(Path, "read_text", denied), contextlib.suppress(OSError):
            metrics.write(self.root, dict(maquina="casa", dia="2026-12-12", tarefas={}))
        days = [json.loads(line)["dia"] for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(days[:2], ["2026-12-10", "2026-12-11"])

    def test_stats_path_follows_config(self):
        self.assertEqual(metrics.stats_path(self.base / "c" / "config.json"), self.base / "c" / "hook-stats.jsonl")


if __name__ == "__main__":
    unittest.main()
