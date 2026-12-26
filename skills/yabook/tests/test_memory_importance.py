import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from memory_runtime import authority, importance, maintenance
from memory_runtime.core import Vault


class ImportanceTest(unittest.TestCase):
    """#600: importância por registro a partir das entregas, dos usos e das marcas de retorno."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Vault(Path(self.tmp.name) / "v")
        self.vault.bootstrap("demo")
        self.stats = Path(self.tmp.name) / "hook-stats.jsonl"
        rows = []
        for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
            # "usado" entregue e usado nos três dias; "ignorado" entregue e nunca usado.
            rows.append(dict(ts=day + "T10:00:00", event="UserPromptSubmit", host="claude", ids=["usado", "ignorado"]))
            rows.append(dict(ts=day + "T10:05:00", event="MemoriaUso", host="claude", usados=["usado"]))
        # Mesma leitura (dia e host) repetida não conta duas vezes; outro host conta.
        rows.append(dict(ts="2026-12-12T11:00:00", event="UserPromptSubmit", host="claude", ids=["ignorado"]))
        rows.append(dict(ts="2026-12-12T11:00:00", event="UserPromptSubmit", host="codex", ids=["ignorado"]))
        self.stats.write_text("\n".join(json.dumps(r) for r in rows) + "\nlinha quebrada\n", encoding="utf-8")

    def test_used_record_outranks_ignored_one_and_readings_are_distinct(self):
        counts = importance.readings(self.stats)
        self.assertEqual(counts["usado"], dict(entregas=3, usos=3, ultimo_uso="2026-12-12"))
        self.assertEqual(counts["ignorado"], dict(entregas=4, usos=0, ultimo_uso=None))
        values = importance.values(self.vault, self.stats)
        self.assertEqual(values["usado"], 0.8)
        self.assertEqual(values["ignorado"], round(1 / 6, 4))
        self.assertGreater(values["usado"], importance.NEUTRAL)
        self.assertNotIn("nunca-visto", values)

    def test_wrong_or_outdated_mark_drops_to_minimum_and_can_be_cleared(self):
        importance.mark(self.vault, "usado", "errado")
        self.assertEqual(importance.values(self.vault, self.stats)["usado"], 0.0)
        self.assertEqual(authority.factor(dict(id="usado", state="confirmed"), 1.0,
                                          importance.values(self.vault, self.stats)), authority.LOW)
        importance.mark(self.vault, "usado", "limpar")
        self.assertEqual(importance.values(self.vault, self.stats)["usado"], 0.8)
        importance.mark(self.vault, "novo", "util")
        self.assertEqual(importance.values(self.vault, self.stats)["novo"], round(2 / 3, 4))
        with self.assertRaises(ValueError):
            importance.mark(self.vault, "usado", "talvez")

    def test_damaged_marks_file_is_not_overwritten(self):
        importance.mark(self.vault, "usado", "errado")
        importance.mark(self.vault, "ignorado", "util")
        path = self.vault.local / importance.FILE
        damaged = path.read_bytes()[:-3]  # gravação interrompida
        path.write_bytes(damaged)
        try:
            importance.mark(self.vault, "novo", "util")
        except ValueError:
            pass  # recusar ou guardar cópia: o que não pode é perder as outras marcas
        self.assertIn(damaged, [p.read_bytes() for p in self.vault.local.glob("*") if p.is_file()])

    def test_cleanup_lists_marked_and_rarely_useful_records(self):
        importance.mark(self.vault, "usado", "desatualizado")
        self.assertEqual(maintenance._feedback(self.vault, self.stats),
                         dict(marked_stale=["usado"], rarely_useful=["ignorado"]))
        self.assertEqual([row["id"] for row in importance.table(self.vault, self.stats)], ["usado", "ignorado"])


if __name__ == "__main__":
    unittest.main()
