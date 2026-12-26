"""Conferência do Docs (#972): links e índice corrigidos, o resto só mostrado."""
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_docs

LONG = "A fila roda um item por vez, e a pessoa escolhe a ordem de todos os itens antes de a noite começar, sem exceção."
PAGES = {
    "README.md": "# Mapa\n\n- [Docs](docs/README.md)\n- [Tasks](tasks/README.md)\n",
    "docs/README.md": "# Docs\n\n- [Plano](plano.md#a-ordem)\n",
    "docs/plano.md": "# Plano\n\n[Mapa](../README.md), [Docs](README.md), [fora](https://exemplo.com/x.md).\n\n"
                     "`[exemplo](nada.md)`\n\n## A ordem\n\nTexto sobre a ordem.\n",
    "tasks/README.md": "# Tasks\n\nVer o [plano](../docs/plano.md).\n",
}


class DocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # um repositório só, copiado em cada teste: chamar o Git é o que demora
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.base = Path(temporary.name)
        model = cls("git")
        model.root = cls.base / "modelo"
        for name, text in PAGES.items():
            model.write(name, text)
        model.git("init", "-q")
        with open(model.root / ".git/config", "a", encoding="utf-8") as config:
            config.write("[user]\n\tname = Teste\n\temail = teste@example.com\n[core]\n\tautocrlf = false\n")
        model.commit()

    def setUp(self):
        self.root = self.base / self._testMethodName
        shutil.copytree(self.base / "modelo", self.root)

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: teste")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def read(self, name):
        return (self.root / name).read_bytes().decode("utf-8")

    def move(self, old, new):
        (self.root / new).parent.mkdir(parents=True, exist_ok=True)
        (self.root / old).rename(self.root / new)

    def assert_clean(self, result):
        self.assertEqual((result["a_corrigir"], result["para_ver"]), (dict(links=[], indice=[]), []))

    def test_docs_certo_nao_tem_achado_nem_alteracao(self):
        result = yabook_docs.check(self.root, correct=True)
        self.assert_clean(result)
        self.assertEqual((result["corrigido"]["arquivos"], result["repetidos"], self.git("status", "--short")), ([], [], ""))

    def test_mover_e_renomear_corrige_os_dois_lados_sem_git_add(self):
        self.move("docs/plano.md", "docs/planos/plano-novo.md")
        self.assertEqual(len(yabook_docs.check(self.root)["a_corrigir"]["links"]), 4)
        self.assertIn("(plano.md#a-ordem)", self.read("docs/README.md"))  # sem --corrigir, nada é gravado
        for _ in range(2):  # de novo, antes do commit, não pode mexer no que já ficou certo
            self.assert_clean(yabook_docs.check(self.root, correct=True))
            self.assertIn("(planos/plano-novo.md#a-ordem)", self.read("docs/README.md"))
            self.assertIn("(../docs/planos/plano-novo.md)", self.read("tasks/README.md"))
            self.assertIn("[Mapa](../../README.md), [Docs](../README.md)", self.read("docs/planos/plano-novo.md"))
            self.assertIn("`[exemplo](nada.md)`", self.read("docs/planos/plano-novo.md"))

    def test_mudanca_que_ja_esta_em_commit_e_corrigida_pelo_historico(self):
        self.move("docs/plano.md", "docs/meio.md"); self.commit()
        self.move("docs/meio.md", "tasks/fim.md"); self.commit()
        yabook_docs.check(self.root, correct=True)
        self.assertIn("(../tasks/fim.md#a-ordem)", self.read("docs/README.md"))
        self.assertIn("(fim.md)", self.read("tasks/README.md"))

    def test_pagina_nova_entra_no_indice_e_o_texto_continua(self):
        before = "# Tasks\r\n\r\nVer o [plano](../docs/plano.md).\r\n"
        self.write("tasks/README.md", before)
        self.write("tasks/rotina.md", "# Rotina\n")
        self.write("tasks/registros/visita.md", "Sem título.\n")
        self.assert_clean(yabook_docs.check(self.root, correct=True))
        after = before + "\r\n## Outras páginas\r\n\r\n- [visita](registros/visita.md)\r\n- [Rotina](rotina.md)\r\n"
        self.assertEqual(self.read("tasks/README.md"), after)
        self.write("tasks/semana.md", "# Semana\n")
        yabook_docs.check(self.root, correct=True)
        self.assertEqual(self.read("tasks/README.md"), after + "- [Semana](semana.md)\r\n")

    def test_corrigir_de_novo_nao_repete_o_indice(self):
        self.write("tasks/notas-c#.md", "# Notas de C#\n")
        self.write("tasks/100%25.md", "# Tudo\n")
        self.write("docs/README.md", PAGES["docs/README.md"] + "\n```\ncerca sem fim\n")
        self.write("docs/nova.md", "# Nova\n")
        for _ in range(2):
            result = yabook_docs.check(self.root, correct=True)
            self.assertEqual(self.read("tasks/README.md"), PAGES["tasks/README.md"] + "\n## Outras páginas\n\n"
                             "- [Tudo](100%2525.md)\n- [Notas de C#](notas-c%23.md)\n")
            self.assertNotIn("nova.md", self.read("docs/README.md"))  # dentro do código, o link não valeria
            self.assertEqual([item["pagina"] for item in result["a_corrigir"]["indice"]], ["docs/nova.md"])

    def test_link_por_referencia_e_em_html_e_corrigido_e_exemplo_em_lista_fica(self):
        text = ("# Tasks\n\n[plano][p] <a class=\"x\" href=\"%s#a-ordem\">ordem</a>\n\n[p]: %s \"Plano\"\n[nota]: texto comum\n[^1]: nota\n\n"
                "- item\n\n  ```md\n  [exemplo](../docs/plano.md)\n  ```\n\n> ```\n> [outro](../docs/plano.md)\n> ```\n")
        self.write("tasks/README.md", text % (("../docs/plano.md",) * 2)); self.commit()
        self.move("docs/plano.md", "docs/novo.md")
        self.assert_clean(yabook_docs.check(self.root, correct=True))
        self.assertEqual(self.read("tasks/README.md"), text % (("../docs/novo.md",) * 2))

    def test_titulo_depois_da_marca_bom_vale_como_secao(self):
        self.write("docs/plano.md", "\ufeff# A ordem\n")
        self.assert_clean(yabook_docs.check(self.root))

    def test_o_que_pede_decisao_so_aparece(self):
        self.write("docs/plano.md", PAGES["docs/plano.md"].replace("## A ordem", "## Ordem nova") + "\n[sumiu](velho.md)\n\n- " + LONG + "\n")
        self.write("tasks/README.md", PAGES["tasks/README.md"] + "\n" + LONG + "\n")
        before = {name: self.read(name) for name in PAGES}
        result = yabook_docs.check(self.root, correct=True)
        self.assertEqual({name: self.read(name) for name in PAGES}, before)
        self.assertEqual([(item["tipo"], item["pagina"], item["link"]) for item in result["para_ver"]],
                         [("seção", "docs/README.md", "plano.md#a-ordem"), ("link", "docs/plano.md", "velho.md")])
        self.assertEqual(result["repetidos"], [dict(paginas=["docs/plano.md", "tasks/README.md"], trechos=[
            dict(trecho=LONG, linhas={"docs/plano.md": 13, "tasks/README.md": 5})])])
        self.assertIn(LONG, yabook_docs.render(result))

    def test_pasta_sem_indice_vira_um_aviso_so(self):
        self.write("organizacao/um.md", "# Um\n")
        self.write("organizacao/dois.md", "# Dois\n")
        self.assertEqual([item["pagina"] for item in yabook_docs.check(self.root)["para_ver"]], ["organizacao/README.md"])

    def test_ligado_o_commit_ja_sai_corrigido(self):
        yabook_docs.connect(self.root)
        self.git("mv", "docs/plano.md", "docs/plano-novo.md")
        self.write("tasks/README.md", PAGES["tasks/README.md"] + "\nRascunho fora do commit.\n")
        self.write("tasks/solta.md", "# Ainda fora do commit\n")
        self.git("commit", "-q", "-m", "docs: renomeia")
        self.assertIn("(plano-novo.md#a-ordem)", self.git("show", "HEAD:docs/README.md"))
        self.assertEqual(self.git("show", "HEAD:tasks/README.md"), PAGES["tasks/README.md"])  # tinha alteração de fora
        self.assertEqual(self.git("status", "--short").split(), ["M", "tasks/README.md", "??", "tasks/solta.md"])

    def test_pasta_de_hooks_comum_a_outros_repositorios_e_recusada(self):
        shared = self.root.parent / (self.root.name + "-hooks")
        self.git("config", "core.hooksPath", shared.as_posix())
        with self.assertRaisesRegex(ValueError, "pasta comum"):
            yabook_docs.connect(self.root)
        self.assertFalse(shared.exists())
        self.git("config", "core.hooksPath", ".ganchos")
        self.assertTrue(Path(yabook_docs.connect(self.root)["ligado"]).is_relative_to(self.root))

    def test_link_sem_conserto_nao_impede_o_commit_e_hook_da_pessoa_fica(self):
        yabook_docs.connect(self.root)
        self.write("docs/plano.md", "# Plano\n\n[sumiu](velho.md)\n\n## A ordem\n")
        self.commit()
        hook = self.root / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(yabook_docs.main(["ligar", "--pasta", str(self.root)]), 1)
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")


if __name__ == "__main__":
    unittest.main()
