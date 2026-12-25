import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_memory_metric as metric


class MemoryMetricTest(unittest.TestCase):
    def test_hidden_request_never_copies_the_title_words(self):
        entry = dict(title="Fonte lnws_gvintegra grava status do pedido",
                     application="Ao conferir o status do pedido, veja a tabela de integração antes de gravar o retorno.")
        request = metric.hidden_request(entry)
        self.assertTrue(request)
        self.assertFalse(set(metric.fold(request)) & set(metric.fold(entry["title"])))
        self.assertIsNone(metric.hidden_request(dict(title="a b c", application="a b", content="c")))

    def test_clean_removes_editor_and_browser_text(self):
        text = "<ide_opened_file>arquivo aberto</ide_opened_file>\nconfira o hook"
        self.assertEqual(metric.clean(text), "confira o hook")

    def test_conversation_events_keep_order_and_skip_tool_results(self):
        rows = [dict(type="user", cwd="C:/x", message=dict(content="primeira mensagem")),
                dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read", input=dict(file_path="a/b.py"))])),
                dict(type="user", message=dict(content=[dict(type="tool_result")])),
                dict(type="user", isMeta=True, message=dict(content="meta"))]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            cwd, items = metric.events_of(path, 10)
        self.assertEqual((cwd, items), ("C:/x", [("prompt", "primeira mensagem"), ("fonte", "a/b.py")]))

    def test_whole_memory_reads_lines_and_the_old_json(self):
        for text in ("Regras\nMemória de Org / App:\n- A: b\nUse index", 'Memória: {"scope": []}\nUse index'):
            self.assertTrue(metric.whole_memory(text), text)
        for text in ("Memória: {\"scope\": [\nUse index", "Memória:\n- A: b", "Memória indisponível"):
            self.assertFalse(metric.whole_memory(text), text)

    def test_compare_reports_only_changed_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp) / "a.json", Path(tmp) / "d.json"
            before.write_text(json.dumps(dict(versao="1", fontes_com_registro=0, fontes=5)), encoding="utf-8")
            after.write_text(json.dumps(dict(versao="2", fontes_com_registro=3, fontes=5)), encoding="utf-8")
            args = type("A", (), dict(antes=str(before), depois=str(after)))
            self.assertEqual(metric.compare(args), dict(antes="1", depois="2", diferenca=dict(fontes_com_registro=3)))


if __name__ == "__main__":
    unittest.main()
