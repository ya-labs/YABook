"""Catálogo de cargos (#1156): papéis de chat, ajudantes de agents/, previstos e pausados, lidos por programa."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from tasks_runtime import role_sheet

FIELDS = {"cargo", "icone", "frase", "texto", "ganho", "categoria", "chat", "ajudante", "disponivel", "estado", "porque"}


class CatalogoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.agents = self.root / "agents"; self.agents.mkdir()
        env = patch.dict(os.environ, dict(YABOOK_CONFIG=str(self.root / "cfg" / "config.json")))
        env.start(); self.addCleanup(env.stop)

    def helper(self, stem, description, body):
        (self.agents / (stem + ".md")).write_text(
            "---\nname: %s\ndescription: %s\nmodel: opus\n---\n%s\n" % (stem, description, body), encoding="utf-8")

    def by_name(self, **kwargs):
        return {item["cargo"]: item for item in role_sheet.catalogo(agents_dir=self.agents, **kwargs)}

    def test_helper_comes_from_frontmatter(self):
        self.helper("critico", "Critica um plano.", "Nível: Em teste.\nSó leitura.")
        item = self.by_name()["Crítico"]
        self.assertEqual(item["frase"], "Critica um plano.")
        self.assertEqual(item["texto"], "Nível: Em teste.\nSó leitura.")
        self.assertEqual((item["categoria"], item["chat"], item["ajudante"]), ("descartável", False, True))
        self.assertEqual((item["estado"], item["disponivel"], item["icone"]), ("ativo", True, "\u2696\ufe0f"))

    def test_chat_roles_use_the_hook_sheet(self):
        found = self.by_name()
        sheet, _ = role_sheet.render(dict(papel="desenvolvedor"))
        self.assertEqual(found["Desenvolvedor"]["texto"], sheet)
        self.assertEqual(found["Desenvolvedor"]["icone"], "\U0001F4BB")
        for name in ("Orquestrador", "Coordenador", "Desenvolvedor", "Desenhista de telas"):
            self.assertEqual((found[name]["categoria"], found[name]["chat"], found[name]["estado"]), ("fixo", True, "ativo"))
        paused = found["Cliente YABook"]
        self.assertEqual((paused["estado"], paused["disponivel"]), ("pausado", False))

    def test_designer_is_one_role_and_the_file_only_marks_the_helper(self):
        found = self.by_name()
        self.assertNotIn("Desenhista", found)
        designer = found["Desenhista de telas"]
        self.assertEqual((designer["icone"], designer["chat"], designer["categoria"], designer["estado"], designer["ajudante"]),
                         ("\U0001F3A8", True, "fixo", "ativo", False))
        self.helper("desenhista-de-telas", "Desenha uma tela.", "Corpo.")
        found = role_sheet.catalogo(agents_dir=self.agents)
        same = [item for item in found if item["cargo"].startswith("Desenhista")]
        self.assertEqual([item["cargo"] for item in same], ["Desenhista de telas"])
        self.assertEqual((same[0]["ajudante"], same[0]["chat"], same[0]["estado"]), (True, True, "ativo"))
        self.assertEqual(same[0]["texto"], role_sheet.render(dict(papel="desenhista"))[0])

    def test_planned_becomes_active_when_the_file_exists(self):
        planned = ("assistente", "Assistente", "\U0001F916", "Ajuda.", "Ganho.")
        with patch.object(role_sheet, "PLANNED", (planned,)):
            self.assertEqual(self.by_name()["Assistente"]["estado"], "previsto")
            self.helper("assistente", "Ajuda.", "Corpo.")
            same = [item for item in role_sheet.catalogo(agents_dir=self.agents) if item["cargo"] == "Assistente"]
        self.assertEqual(len(same), 1)
        self.assertEqual((same[0]["estado"], same[0]["disponivel"], same[0]["texto"]), ("ativo", True, "Corpo."))

    def test_why_with_and_without_the_file(self):
        self.helper("critico", "Critica.", "Corpo.")
        self.assertIsNone(self.by_name()["Crítico"]["porque"])
        why = self.root / "cfg" / role_sheet.WHY_NAME
        why.parent.mkdir()
        why.write_text("## CRITICO\nEvita decisão sem conta.\n\n## Desenvolvedor\nUm por frente.\n", encoding="utf-8")
        found = self.by_name()  # o padrão é a pasta do config
        self.assertEqual(found["Crítico"]["porque"], "Evita decisão sem conta.")
        self.assertEqual(found["Desenvolvedor"]["porque"], "Um por frente.")
        self.assertIsNone(found["Orquestrador"]["porque"])
        other = self.root / "outro.md"
        other.write_text("## Orquestrador\nOutro motivo.\n", encoding="utf-8")
        self.assertEqual(self.by_name(why=other)["Orquestrador"]["porque"], "Outro motivo.")

    def test_old_designer_section_still_gives_the_why(self):
        why = self.root / "porque.md"
        why.write_text("## Desenhista\nTela antes do código.\n", encoding="utf-8")
        self.assertEqual(self.by_name(why=why)["Desenhista de telas"]["porque"], "Tela antes do código.")
        why.write_text("## Desenhista\nAntigo.\n\n## Desenhista de Telas\nNovo.\n", encoding="utf-8")
        self.assertEqual(self.by_name(why=why)["Desenhista de telas"]["porque"], "Novo.")  # o nome completo ganha

    def test_long_section_comes_whole_with_its_subheadings(self):
        why = self.root / "porque.md"
        body = "Começo.\n\n### Decisões\n" + "x" * 3000 + "\nFim."
        why.write_text("## Pesquisador\n" + body + "\n\n## Crítico\nOutro.\n", encoding="utf-8")
        self.helper("pesquisador", "Acha.", "Corpo.")
        found = self.by_name(why=why)
        self.assertEqual(found["Pesquisador"]["porque"], body)
        self.assertNotIn("decisoes", role_sheet.why_sections(why))  # ### não abre cargo novo

    def test_file_over_the_limit_is_not_read(self):
        why = self.root / "porque.md"
        self.helper("pesquisador", "Acha.", "Corpo.")
        why.write_text("## Pesquisador\nCurto.\n" + "y" * role_sheet.LOCAL_SIZE, encoding="utf-8")
        self.assertTrue(self.by_name(why=why)["Pesquisador"]["porque"].startswith("Curto."))  # o limite do papeis.md não vale aqui
        why.write_text("## Pesquisador\nCurto.\n" + "y" * role_sheet.WHY_FILE_SIZE, encoding="utf-8")
        self.assertIsNone(self.by_name(why=why)["Pesquisador"]["porque"])

    def test_frontmatter_strips_quotes_and_joins_blocks(self):
        meta, body = role_sheet.frontmatter(
            "---\nname: 'critico'\ndescription: \"Critica: um plano.\"\nfolded: >\n  primeira\n  segunda\n"
            "literal: |\n  um\n  dois\nsolta:\n  continua: nao\nmodel: opus\n---\nCorpo.\n")
        self.assertEqual(meta, dict(name="critico", description="Critica: um plano.", folded="primeira segunda",
                                    literal="um\ndois", solta="", model="opus"))
        self.assertNotIn("continua", meta)  # linha de continuação não vira chave
        self.assertEqual(body, "Corpo.")

    def test_folded_description_is_one_line(self):
        (self.agents / "critico.md").write_text("---\ndescription: >-\n  Critica um\n  plano.\n---\nCorpo.\n", encoding="utf-8")
        self.assertEqual(self.by_name()["Crítico"]["frase"], "Critica um plano.")

    def test_fence_must_be_alone_on_the_line(self):
        for text in ("---\nname: x\nCorpo sem fechamento.\n", "----\nname: x\n----\nCorpo.\n",
                     "--- \u00e9\nname: x\n---\nCorpo.\n"):
            self.assertEqual(role_sheet.frontmatter(text), ({}, text.strip()))
        self.assertEqual(role_sheet.frontmatter("--- \nname: x\n---\t\nCorpo.")[0], dict(name="x"))

    def test_bom_is_ignored(self):
        (self.agents / "critico.md").write_bytes("---\ndescription: Critica.\n---\nCorpo.\n".encode("utf-8-sig"))
        why = self.root / "porque.md"
        why.write_bytes("## Crítico\nMotivo.\n".encode("utf-8-sig"))
        item = self.by_name(why=why)["Crítico"]
        self.assertEqual((item["frase"], item["texto"], item["porque"]), ("Critica.", "Corpo.", "Motivo."))

    def test_fields_always_present(self):
        (self.agents / "sem-frontmatter.md").write_text("Só corpo.\n", encoding="utf-8")
        found = role_sheet.catalogo(agents_dir=self.agents)
        self.assertIn("Sem frontmatter", [item["cargo"] for item in found])
        for item in found + role_sheet.catalogo():  # o diretório real do plugin também
            self.assertEqual(set(item), FIELDS, item["cargo"])
            self.assertIn(item["categoria"], ("fixo", "descartável"))
            self.assertIn(item["estado"], ("ativo", "previsto", "pausado"))
            self.assertEqual(item["disponivel"], item["estado"] == "ativo")
            self.assertNotEqual(item["chat"], item["ajudante"])
            self.assertTrue(item["icone"] and item["ganho"] is not None and "\n" not in item["frase"])

    def test_real_helpers_have_icon_and_gain(self):
        for item in role_sheet.catalogo():
            self.assertTrue(item["ganho"], item["cargo"])
            self.assertNotEqual(item["icone"], role_sheet.HELPER_ICON, item["cargo"])


if __name__ == "__main__":
    unittest.main()
