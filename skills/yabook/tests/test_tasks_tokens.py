import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import capture, metrics, rounds, tokens


def claude(message_id, model=None, **usage):
    return dict(type="assistant", requestId="req-" + message_id,
                message=dict({"model": model} if model else {}, id=message_id, role="assistant", content=[dict(type="text", text="segredo")], usage=usage))


def codex(total, inputs, cached, output):
    return dict(type="event_msg", payload=dict(type="token_count", info=dict(
        total_token_usage=dict(total_tokens=total),
        last_token_usage=dict(input_tokens=inputs, cached_input_tokens=cached, output_tokens=output))))


def codex_model(kind, model):
    return dict(type=kind, payload=dict(model=model))


class TokensTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def write(self, name, rows):
        path = self.base / name
        with path.open("a", encoding="utf-8") as stream:
            for row in rows:
                stream.write((row if isinstance(row, str) else json.dumps(row)) + "\n")
        return path

    def test_claude_counts_each_message_once_and_reads_iterations(self):
        path = self.write("claude.jsonl", [
            dict(type="user", message=dict(role="user", content="oi")),
            claude("m1", input_tokens=5, cache_read_input_tokens=100, cache_creation_input_tokens=10, output_tokens=7),
            claude("m1", input_tokens=5, cache_read_input_tokens=100, cache_creation_input_tokens=10, output_tokens=7),
            claude("m2", input_tokens=0, output_tokens=0, iterations=[
                dict(input_tokens=2, cache_read_input_tokens=50, cache_creation_input_tokens=3, output_tokens=4)]),
            "{linha quebrada", "[]"])
        self.assertEqual(tokens.turn(path), dict(entrada=7, cache_leitura=150, cache_escrita=13, saida=11, requisicoes=2))

    def test_codex_ignores_repeated_events_and_splits_cache(self):
        path = self.write("codex.jsonl", [codex(110, 100, 60, 10), codex(110, 100, 60, 10),
                                          dict(type="event_msg", payload=dict(type="token_count", info=None)),
                                          codex(230, 110, 100, 10)])
        self.assertEqual(tokens.turn(path), dict(entrada=50, cache_leitura=160, cache_escrita=0, saida=20, requisicoes=2))

    def test_turn_reads_only_after_start_offset(self):
        path = self.write("t.jsonl", [claude("m1", input_tokens=1, output_tokens=1)])
        start = tokens.offset(path)
        self.write("t.jsonl", [claude("m2", input_tokens=3, output_tokens=4)])
        self.assertEqual(tokens.turn(path, start)["saida"], 4)
        self.assertEqual(tokens.turn(self.base / "ausente.jsonl")["requisicoes"], 0)

    def test_claude_model_single_mixed_and_unknown(self):
        one = self.write("um.jsonl", [claude("m1", "claude-a", input_tokens=1, output_tokens=2)] * 2)
        self.assertEqual(tokens.turn(one)["modelo"], "claude-a")
        self.assertNotIn("modelos", tokens.turn(one))
        mixed = tokens.turn(self.write("varios.jsonl", [
            claude("m1", "claude-a", input_tokens=1, output_tokens=2), claude("m2", "claude-b", input_tokens=3, output_tokens=9),
            claude("m3", "<synthetic>", input_tokens=0, output_tokens=0), claude("m4", "claude-a", input_tokens=1, output_tokens=2)]))
        self.assertEqual(mixed["modelo"], "claude-b")
        self.assertEqual({key: (item["entrada"], item["saida"], item["requisicoes"]) for key, item in mixed["modelos"].items()},
                         {"claude-a": (2, 4, 2), "claude-b": (3, 9, 1)})
        unknown = self.write("sem.jsonl", [claude("m1", input_tokens=1, output_tokens=2)])
        self.assertFalse({"modelo", "modelos"} & set(tokens.turn(unknown)))
        self.assertIsNone(tokens.last_model(unknown))
        partial = tokens.turn(self.write("sem.jsonl", [claude("m2", "claude-a", input_tokens=1, output_tokens=1)]))
        self.assertEqual((partial["requisicoes"], partial["modelo"], partial["modelos"]["claude-a"]["requisicoes"]), (2, "claude-a", 1))

    def test_codex_model_by_request_or_by_turn(self):
        by_request = tokens.turn(self.write("novo.jsonl", [
            codex_model("turn_context", "gpt-a"), codex_model("token_usage_record", "gpt-a"), codex(110, 100, 60, 10),
            codex_model("token_usage_record", "gpt-b"), codex(230, 110, 100, 30), codex(230, 110, 100, 30)]))
        self.assertEqual((by_request["modelo"], sorted(by_request["modelos"])), ("gpt-b", ["gpt-a", "gpt-b"]))
        self.assertEqual(by_request["modelos"]["gpt-b"]["saida"], 30)
        by_turn = self.write("antigo.jsonl", [codex_model("turn_context", "gpt-a"), codex(110, 100, 60, 10)])
        self.assertEqual((tokens.turn(by_turn)["modelo"], tokens.last_model(by_turn)), ("gpt-a", "gpt-a"))

    def test_round_carries_the_model_and_old_round_stays_valid(self):
        store, when = type("Store", (), dict(root=self.base))(), datetime.datetime(2026, 12, 19, 10).astimezone()
        add = lambda **extra: rounds.record(store, "casa", "t", "claude", "c", "", "Feito.", when, **extra)
        self.assertEqual([add(model="a")["modelo"], add(model="a", models=dict(a={}, b={}))["modelos"]], ["a", ["a", "b"]])
        self.assertNotIn("modelo", add())
        self.assertEqual(len(rounds.history(store, "t")), 3)

    def test_end_of_turn_records_tokens_for_the_turn_task_once(self):
        root = self.base / "dados"
        (root / "local" / "turnos").mkdir(parents=True)
        transcript = self.write("s.jsonl", [claude("old", input_tokens=9, output_tokens=9)])
        turn = dict(desde="2026-12-11T10:00:00-03:00", agente="claude", tarefa="issue-x", transcricao=str(transcript),
                    inicio=tokens.offset(transcript))
        self.write("s.jsonl", [claude("new", "claude-a", input_tokens=2, cache_read_input_tokens=40, output_tokens=5)])
        store = type("Store", (), dict(root=root))()
        capture._record_tokens(store, dict(machine="Casa"), "abc", turn, reply="resposta segredo")
        rows = [json.loads(line) for path in (root / "tokens").glob("*-casa.jsonl")
                for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["tarefa"], row["entrada"], row["cache_leitura"], row["saida"]) for row in rows],
                         [("issue-x", 2, 40, 5)])
        self.assertEqual((rows[0]["resposta_chars"], rows[0]["modelo"]), (16, "claude-a"))
        self.assertNotIn("segredo", json.dumps(rows))
        old = dict(turn); old.pop("inicio")
        capture._record_tokens(store, dict(machine="Casa"), "abc", old)
        self.assertEqual(sum(1 for path in (root / "tokens").glob("*.jsonl")
                             for _ in path.read_text(encoding="utf-8").splitlines()), 1)

    def test_daily_summary_totals_tokens_by_task_and_context_share(self):
        root = self.base / "dados"
        (root / "tokens").mkdir(parents=True)
        rows = [dict(ts="2026-12-11T10:00:00-03:00", sessao="a", agente="claude", tarefa="issue-x",
                     entrada=10, cache_leitura=980, cache_escrita=10, saida=50, requisicoes=2, resposta_chars=900),
                dict(ts="2026-12-11T11:00:00-03:00", sessao="b", agente="codex", tarefa=None,
                     entrada=0, cache_leitura=0, cache_escrita=0, saida=5, requisicoes=1, resposta_chars=300),
                dict(ts="2026-12-11T12:00:00-03:00", sessao="b", agente="codex", tarefa=None,
                     entrada=0, cache_leitura=0, cache_escrita=0, saida=5, requisicoes=1, resposta_chars=2000)]
        (root / "tokens" / "2026-12-casa.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        stats = [dict(ts="2026-12-11T10:00:00", event="UserPromptSubmit", componentes=dict(regras=20))]
        summary = metrics.summarize(root, "casa", "2026-12-11", stats)["tokens"]
        self.assertEqual((summary["turnos"], summary["sessoes"], summary["saida"]), (3, 2, 60))
        self.assertEqual(summary["por_tarefa"]["issue-x"]["cache_leitura"], 980)
        self.assertEqual(summary["por_tarefa"]["sem tarefa"]["saida"], 10)
        self.assertEqual(summary["resposta"], dict(n=3, mediana=900, p90=2000))
        self.assertEqual(summary["contexto_injetado_pct"], 2.0)


if __name__ == "__main__":
    unittest.main()
