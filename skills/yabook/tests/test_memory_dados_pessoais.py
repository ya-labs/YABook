"""Dado de cliente com formato fixo não entra na memória. Todos os dados aqui são inventados."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from memory_runtime.core import Vault, write_json
from memory_runtime.dados_pessoais import find
from memory_runtime.learning import learn
from memory_runtime.lote import EXAMPLE, LoteError

DATA = {
    "CNPJ": ("11.222.333/0001-81", "11222333000181", "11222333/0001-81", "12.345.678/0001-90", "12.ABC.345/01DE-35", "11 222 333 0001 81"),
    "CPF": ("529.982.247-25", "52998224725", "529982247-25", "529 982 247 25", "123.456.789-00", "529.982.247‑25"),
    "e-mail": ("maria.souza@lojainventada.com.br", "<COMPRAS+1@Loja-Inventada.com>", "mailto:a@loja.io."),
    "telefone": ("(16) 98877-6655", "16 98877-6655", "+55 16 98877-6655", "+5516988776655", "98877-6655", "(16) 3344-5566", "+55 16 3344-5566",
                 "telefone 3344-5566", "celular: 16988776655", "WhatsApp do cliente: 16 988776655", "tel. 33445566"),
}
COMMON = (
    "PR 1110, issue #1109 e commit 70161e0bb5a1", "safra 2024-2025 e anos 2019-2020", "contato em 2024-2025", "lote 20261228153000 às 15:30",
    "código 7891234567895 do produto", "pedido 16988776655", "total 1.234.567.890,12", "versão 0.81.5 e 10.0.26300", "ícone@2x.png e react@19.2.3",
    "git@github.com:org/app.git", "noreply@anthropic.com", "demo@example.com e teste@loja.invalid", "campo com máscara 000.000.000-00 e (99) 99999-9999",
    "máscara 00.000.000/0000-00", "f1b4df75-d227-459e-9723-4989d96846e2", "sessão 98877-66554", "192.168.100.200:5433", "0800 e ramal 4321",
    "arquivo_52998224725_v2.txt", "chamado 317508", "id 12345678901", "CEP 14010-000", "@tipos/node e @pessoa", "faixa 1000-2000 e porta 8000-8080",
)


class PersonalDataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.vault = Vault(self.home / "memory"); self.vault.bootstrap("test")
        self.config = self.home / "config.json"
        write_json(self.config, {"memory_root": str(self.vault.root), "learning": {"mode": "automatic"},
                                 "projects": {str(self.home): ["Organização", "Projeto"]}})
        self.batch = copy.deepcopy(EXAMPLE)
        self.value = self.batch["changes"][0]["value"]
        self.id = self.batch["changes"][0]["id"]

    def save(self):
        return learn(self.vault, self.batch, "test", self.config, self.home)

    def test_the_four_formats_are_found_with_and_without_punctuation(self):
        for kind, examples in DATA.items():
            for text in examples:
                self.assertEqual({found for found, _ in find("O dado é %s, confira." % text)}, {kind}, text)

    def test_common_work_text_is_accepted(self):
        for text in COMMON:
            self.assertEqual(find(text), set(), text)

    def test_every_path_refuses_and_nothing_is_kept(self):
        for change in (lambda: self.value.update(content="CNPJ 11.222.333/0001-81"), lambda: self.value["triggers"].append("ligar para 16 98877-6655"),
                       lambda: self.value["evidence"][0].update(ref="conversa com maria@lojainventada.com.br"),
                       lambda: self.batch["assessment"].update(reason="Pedido do CPF 529.982.247-25")):
            self.batch = copy.deepcopy(EXAMPLE); self.value = self.batch["changes"][0]["value"]
            change()
            with self.assertRaises(LoteError) as raised:
                self.save()
            self.assertIn("não entra na memória", str(raised.exception))
            for data in ("11.222", "98877", "maria", "529.982"):
                self.assertNotIn(data, str(raised.exception))
            with self.assertRaises(LoteError):
                self.vault.prepare(self.batch["changes"], self.batch["assessment"], "test")
            self.assertEqual(self.vault.snapshot()["records"], {})
            self.assertEqual(list((self.vault.local / "proposals").glob("*")), [])

    def test_old_record_with_the_data_opens_and_can_be_corrected(self):
        self.save()
        path = self.vault.root / "records" / (self.id + ".json")
        record = json.loads(path.read_text(encoding="utf-8")); record["content"] = "Falar com 16 98877-6655 quando o token expira."
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.assertIn(self.id, self.vault.snapshot()["records"])
        edit = lambda text: self.vault.prepare([dict(collection="records", id=self.id, value=dict(self.value, content=text))],
                                               dict(self.batch["assessment"], verdict="update"), "test")
        edit("Falar com (16) 98877-6655 quando o token do envio expira.")  # o mesmo dado, escrito de outro jeito
        with self.assertRaises(LoteError):
            edit("Falar com 16 98877-6655 ou 16 97766-5544.")


if __name__ == "__main__":
    unittest.main()
