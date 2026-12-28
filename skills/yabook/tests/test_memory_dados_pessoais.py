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
    "CNPJ": ("11.222.333/0001-81", "11222333000181", "11222333/0001-81", "12.345.678/0001-90", "12.ABC.345/01DE-35", "11 222 333 0001 81",
             "11.222.333 / 0001-81", "12.abc.345/01de-35", "CNPJ11.222.333/0001-81"),
    "CPF": ("529.982.247-25", "52998224725", "529982247-25", "529 982 247 25", "123.456.789-00", "529.982.247‑25",
            "CPF529.982.247-25", "cpf_529.982.247-25", "/529.982.247-25", "529.982.247 - 25"),
    "e-mail": ("maria.souza@lojainventada.com.br", "<COMPRAS+1@Loja-Inventada.com>", "mailto:a@loja.io.", "https://loja.com/c?email=maria@loja.com.br", "ssh falhou, avisar maria@loja.com.br"),
    "telefone": ("(16) 98877-6655", "16 98877-6655", "+55 16 98877-6655", "+5516988776655", "98877-6655", "(16) 3344-5566", "+55 16 3344-5566",
                 "telefone 3344-5566", "celular: 16988776655", "WhatsApp do cliente: 16 988776655", "tel. 33445566",
                 "(16) 3344 5566", "(16) 33445566", "(16) 98877.6655", "16 3344-5566", "16/98877-6655", "telefone fixo 1633445566",
                 "celular do João: 16988776655", "telefone dela é 16988776655", "https://wa.me/5516988776655"),
}
COMMON = (
    "PR 1110, issue #1109 e commit 70161e0bb5a1", "safra 2024-2025 e anos 2019-2020", "contato em 2024-2025", "lote 20261228153000 às 15:30",
    "código 7891234567895 do produto", "pedido 16988776655", "total 1.234.567.890,12", "versão 0.81.5 e 10.0.26300", "ícone@2x.png e react@19.2.3",
    "git@github.com:org/app.git", "noreply@anthropic.com", "demo@example.com e teste@loja.invalid", "campo com máscara 000.000.000-00 e (99) 99999-9999",
    "máscara 00.000.000/0000-00", "f1b4df75-d227-459e-9723-4989d96846e2", "sessão 98877-66554", "192.168.100.200:5433", "0800 e ramal 4321",
    "arquivo_52998224725_v2.txt", "chamado 317508", "id 12345678901", "CEP 14010-000", "@tipos/node e @pessoa", "faixa 1000-2000 e porta 8000-8080",
    "ssh deploy@servidor.lojainventada.com.br", "scp x.txt maria@srv.lojainventada.com.br:/tmp", "root@srv.lojainventada.com.br",
    "postgres://app@db.lojainventada.com:5432/x", "getty@tty1.service", "org/acao@main.yml", "img@2x.pdf", "x@component.tsx",
    "linhas 21 2000-3000", "porta 11 5000-5432", "código 91234-5678", "celular 1080-1920", "whatsapp 20241228", "RELEASES/2026-12",
    "MANUAIS1/2026-12", "https://s3.abc.com/2026-12-28.log", "my.app.com/2026-12", "192.168.100-20", "total 123.456.789 - 10%",
    "build 11.91234.5678", "ssh -p 22 -i ~/.ssh/chave maria@srv.lojainventada.com.br", "20261228/0001-10",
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
        def rename(): self.batch["changes"][0]["id"] = "kn-cliente-16-98877-6655"
        for change in (lambda: self.value.update(content="CNPJ 11.222.333/0001-81"), lambda: self.value["triggers"].append("ligar para 16 98877-6655"),
                       lambda: self.value["evidence"][0].update(ref="conversa com maria@lojainventada.com.br"),
                       lambda: self.batch["assessment"].update(reason="Pedido do CPF 529.982.247-25"), rename,
                       lambda: self.value.update(contatos={"maria@lojainventada.com.br": "16 98877-6655"}), lambda: self.value.update(cpf=52998224725)):
            self.batch = copy.deepcopy(EXAMPLE); self.value = self.batch["changes"][0]["value"]
            change()
            for save in (self.save, lambda: self.vault.prepare(self.batch["changes"], self.batch["assessment"], "test")):
                with self.assertRaises(LoteError) as raised:
                    save()
                self.assertIn("não entra na memória", str(raised.exception))
                for data in ("11.222", "98877", "maria", "529.982", "529982"):
                    self.assertNotIn(data, str(raised.exception))
            self.assertEqual(self.vault.snapshot()["records"], {})
            self.assertEqual(list((self.vault.local / "proposals").glob("*")), [])

    def test_metadata_author_and_conflict_are_checked(self):
        with self.assertRaises(LoteError):
            learn(self.vault, copy.deepcopy(EXAMPLE), "maria@lojainventada.com.br", self.config, self.home)
        self.batch["learning"]["conflicts"] = ["O cliente do CPF 529.982.247-25 discorda"]
        with self.assertRaises(LoteError):
            self.save()
        with self.assertRaises(LoteError) as raised:
            self.vault.prepare([dict(collection="metadata", id="memory", value=dict(last_maintenance=dict(note="avisar maria@lojainventada.com.br")))],
                               EXAMPLE["assessment"], "test")
        self.assertIn("e-mail em last_maintenance.note", str(raised.exception))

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

    def test_old_data_in_the_application_does_not_block_a_correction(self):
        self.value["application"] = "Avisar quando o token expirar."
        self.save()
        path = self.vault.root / "records" / (self.id + ".json")
        record = json.loads(path.read_text(encoding="utf-8")); record["application"] = "Avisar 16 98877-6655."
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        old = record["application"]  # `lembrar --id` repete o campo na avaliação do lote
        self.vault.prepare([dict(collection="records", id=self.id, value=dict(self.value, application=old, content="Texto corrigido."))],
                           dict(self.batch["assessment"], verdict="update", application=old), "test")


if __name__ == "__main__":
    unittest.main()
