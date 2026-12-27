import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import whole
from memory_runtime.core import Vault
from memory_runtime.views import clue_text

FILL = " ".join(f"Passo de número {n} fala de outro assunto qualquer." for n in range(60))


def item(identifier, content, **more):
    return dict(id=identifier, revision=1, title="Registro " + identifier, content=content, **more)


def trim(*items, total=whole.TOTAL):
    return whole.trim(dict(knowledge=list(items), topics=[]), total)["knowledge"]


class WholeTest(unittest.TestCase):
    def test_short_record_goes_whole_and_leaves_room_to_the_long_one(self):
        short = item("A", "Use o depósito do fundo. Nunca o da frente.", conditions="Só no inverno.", application="Ao guardar.")
        done = trim(short, item("B", FILL))
        self.assertEqual(done[0], short)
        self.assertGreater(len(done[1]["content"]), whole.TOTAL / 2)

    def test_long_text_goes_from_the_beginning_to_the_end_of_a_sentence(self):
        done = trim(item("A", FILL), total=400)[0]["content"]
        self.assertRegex(done, r"^Passo de número 0 .*qualquer\. … \[cortado\]$")

    def test_conditions_keep_their_place_before_a_long_content(self):
        for size in (1, 2, 4):
            records = [item(str(n), FILL, conditions="Não vale no depósito da frente, exceto aos sábados.",
                            application=FILL) for n in range(size)]
            for record in trim(*records):
                self.assertEqual(record["conditions"], records[0]["conditions"])
                self.assertTrue(record["content"].startswith("Passo de número 0"))

    def test_conditions_that_do_not_fit_say_how_to_open_the_record(self):
        name = "registro-inventado-de-nome-comprido-para-o-teste"
        for total in (460, 700, whole.TOTAL):
            for text in (FILL, "sem-espaço" * 300):
                done = trim(item(name, FILL, conditions=text, application=FILL), total=total)[0]
                self.assertTrue(done["conditions"].endswith(f"… [cortado; abra com show {name}]"), done)

    def test_cut_list_after_a_never_shows_the_cut(self):
        text = "Nunca guarde na frente:\n" + "\n".join(f"- caixa do tipo {n}" for n in range(200))
        done = trim(item("A", text), total=400)[0]["content"]
        self.assertRegex(done, r"^Nunca guarde na frente:\n(- caixa do tipo \d+\n?)+ … \[cortado\]$")
        inline = "Nunca guarde na frente: " + ", ".join(f"caixa {n}" for n in range(300)) + "."
        self.assertTrue(trim(item("A", inline), total=400)[0]["content"].endswith("… [cortado]"))

    def test_code_block_keeps_its_lines(self):
        text = "Rode:\n```\nabrir porta\n  fechar porta\n```\nDepois confira."
        self.assertEqual(trim(item("A", text), item("B", FILL))[0]["content"], text)

    def test_total_is_never_exceeded(self):
        texts = (FILL, 'Diga "sim" e \\não\\.\n' * 300, "palavra " * 1000, "x" * 8000, "Curto.")
        for total in (500, 900, whole.TOTAL):
            for title in ("T", "Título enorme " * 400):
                for text in texts:
                    records = [dict(item(str(n), text, conditions=text, application=text), title=title) for n in range(4)]
                    result = whole.trim(dict(knowledge=records, topics=[]), total)
                    self.assertLessEqual(len(clue_text(result)), total)
                    self.assertTrue(result["knowledge"] and all(r["content"] for r in result["knowledge"]))
        topics = [dict(id=str(n), title="Título enorme " * 400, summary="Resumo.") for n in range(3)]
        self.assertLessEqual(len(clue_text(whole.trim(dict(knowledge=[], topics=topics)))), whole.TOTAL)

    def test_one_huge_sentence_loses_its_end(self):
        done = trim(item("A", "palavra " * 1000), total=400)[0]["content"]
        self.assertRegex(done, r"^(palavra )+… \[cortado\]$")

    def test_file_name_and_step_number_do_not_end_a_sentence(self):
        text = "Abra config.json na pasta. 1) Salve. 2) Feche."
        self.assertEqual([text[:found.start()] for found in whole.END.finditer(text)],
                         ["Abra config.json na pasta.", "Abra config.json na pasta. 1) Salve."])

    def test_many_short_lines_are_fast(self):
        text = "ab\n" * 2667
        start = time.perf_counter()
        trim(*(item(str(n), text, conditions=text, application=text) for n in range(4)))
        self.assertLess(time.perf_counter() - start, 0.1)

    def test_weak_clue_delivers_nothing(self):
        for strength, amount in ((3, 0), (4, 1)):
            found = dict(strength=strength, knowledge=[item("A", "Texto.")], topics=[], others=[dict(id="B")], already_delivered=0)
            with patch.object(whole, "focus", return_value=found) as search:
                result = whole.whole(None, "pergunta", limit=2, floor=3, excerpt=300, budget=3500)
            self.assertEqual((len(result["knowledge"]), "others" in result), (amount, False))
            self.assertEqual((search.call_args.kwargs["limit"], search.call_args.kwargs["floor"]), (4, 4))

    def test_hook_uses_it_only_when_turned_on(self):
        with tempfile.TemporaryDirectory() as folder:
            vault = Vault(Path(folder) / "v")
            vault.bootstrap("demo")
            event = dict(session_id="s1", cwd=folder, hook_event_name="UserPromptSubmit",
                         prompt="onde guardo as caixas novas do depósito da frente?")
            empty = dict(knowledge=[], topics=[], already_delivered=0, strength=9)
            with patch.dict(os.environ, YABOOK_CONFIG=folder + "/config.json", YABOOK_STATE=folder + "/sessions",
                            YABOOK_QUEUE=folder + "/queue"), patch.object(hook, "git", return_value=""):
                for value, calls in ((None, 0), ("sim", 0), (True, 1)):
                    hook.write_json(hook.config_path(), dict(memory_root=str(vault.root),
                                                             **({} if value is None else dict(memory_whole=value))))
                    with patch.object(whole, "whole", return_value=dict(empty)) as called:
                        hook.run(event)
                    self.assertEqual(called.call_count, calls, value)


if __name__ == "__main__":
    unittest.main()
