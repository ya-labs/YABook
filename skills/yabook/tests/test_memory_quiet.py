import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import quiet
from memory_runtime.core import Vault
from memory_runtime.retrieval import retrieve

VOICE = "Spoken on a voice call, by a caller who may not know of the latest messages above: "
LONG = ("ontem comprei pão manteiga queijo presunto tomate alface cebola batata cenoura arroz feijão farinha açúcar "
        "café leite, falei com o supervisor e deixei o envio na mesa")


class QuietTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.vault = Vault(Path(self.tmp.name) / "v")
        self.vault.bootstrap("demo")
        records = dict(
            K1=("Checklist do supervisor", "O checklist não chega quando o envio falha.", ["checklist não chega"]),
            K2=("Cada coisa no lugar", "Tudo fica sempre dentro da mesma gaveta.", ["cada coisa"]))
        changes = [dict(collection="records", id=key, value=dict(
            title=title, scope=["Org", "App"], kind="knowledge", state="confirmed", content=content, triggers=triggers,
            application="Investigar", evidence=[dict(type="code", ref="fixture", level="static")]))
            for key, (title, content, triggers) in records.items()]
        proposal = self.vault.prepare(changes, dict(verdict="add", reason="t", utility="t", application="t",
                                                    evidence_status="t"), "test")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        self.options = dict(budget=3500, excerpt=300, floor=3, limit=2)

    def ids(self, search, text):
        return [item["id"] for item in search(self.vault, text, [["Org", "App"]], **self.options)["knowledge"]]

    def test_voice_preface_and_filler_leave_the_search(self):
        text = quiet.focused(VOICE + "Tipo, cada checklist do supervisor não chega quando envio, né?")
        self.assertEqual(quiet.terms(text), {"checklist", "supervisor", "chega", "envio"})

    def test_short_message_keeps_its_words(self):
        for text in ("Me exporta tudo que você lembra", "onde fica a configuração do mapa?"):
            self.assertEqual(quiet.focused(text), text)

    def test_filler_inside_a_technical_name_stays(self):
        text = quiet.focused("cada erro do fonte cada/tudo.p e do tipo_antes aparece na tela do supervisor")
        self.assertIn("cada/tudo.p", text)
        self.assertIn("tipo_antes", text)
        self.assertFalse(text.startswith("cada"))

    def test_filler_words_alone_do_not_bring_a_record(self):
        text = "tipo, cada tela fica com tudo misturado, sempre a mesma cor, botão, borda e fundo"
        self.assertEqual(self.ids(retrieve, text), ["K2"])
        self.assertEqual(self.ids(quiet.quiet, text), [])

    def test_long_message_needs_more_strength(self):
        self.assertEqual(self.ids(quiet.quiet, "o checklist do supervisor sumiu"), ["K1"])
        self.assertEqual(self.ids(retrieve, LONG), ["K1"])
        result = quiet.quiet(self.vault, LONG, [["Org", "App"]], **self.options)
        self.assertEqual((result["knowledge"], result["topics"], result["silenced"]), ([], [], True))
        self.assertNotIn("others", result)
        asked = LONG + "; o checklist não chega quando o envio falha"
        self.assertEqual(self.ids(quiet.quiet, asked), ["K1"])

    def test_hook_uses_it_only_when_turned_on(self):
        env = patch.dict(os.environ, YABOOK_CONFIG=self.tmp.name + "/config.json",
                         YABOOK_STATE=self.tmp.name + "/sessions", YABOOK_QUEUE=self.tmp.name + "/queue")
        env.start(); self.addCleanup(env.stop)
        event = dict(session_id="s1", cwd=self.tmp.name, hook_event_name="UserPromptSubmit", prompt=LONG)
        for value, calls in ((None, 0), ("sim", 0), (True, 1)):
            hook.write_json(hook.config_path(), dict(memory_root=str(self.vault.root),
                                                     **({} if value is None else dict(memory_quiet=value))))
            silent = dict(knowledge=[], topics=[], already_delivered=0, strength=2, silenced=True)
            with patch.object(quiet, "quiet", return_value=silent) as called, patch.object(hook, "git", return_value=""):
                context = hook.run(event)
            self.assertEqual(called.call_count, calls, value)
        self.assertNotIn("Pistas fracas", json.dumps(context, ensure_ascii=False))
        row = json.loads((Path(self.tmp.name) / "hook-stats.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertTrue(row["calada"])


if __name__ == "__main__":
    unittest.main()
