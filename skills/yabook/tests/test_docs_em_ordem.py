"""Conferência do Docs (#972): links e índice corrigidos, o resto só mostrado."""
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    # Na dúvida, o link fica como está e aparece para a pessoa
    def details(self, result):
        return [(item["pagina"], item["link"], item["detalhe"]) for item in result["para_ver"]]

    def correct_after(self, *edits, staged=False):
        """Corrige com outro chat gravando depois da leitura e antes da gravação."""
        docs = yabook_docs.Docs(self.root, staged)
        docs.check_links()
        original = docs.check_index

        def other_chat():
            for name, text in edits:
                self.write(name, text)
            return original()
        with patch.object(docs, "check_index", side_effect=other_chat):
            return docs.correct()

    def test_o_que_outro_chat_escreveu_no_meio_continua_na_pagina(self):
        self.move("docs/plano.md", "docs/novo.md")
        self.write("docs/solta.md", "# Solta\n")
        done = self.correct_after(("tasks/README.md", "# Tasks\n\nFrase nova.\n\nVer o [plano](../docs/plano.md).\n"),
                                  ("docs/README.md", PAGES["docs/README.md"] + "\nOutra frase.\n"))
        self.assertEqual(self.read("tasks/README.md"), "# Tasks\n\nFrase nova.\n\nVer o [plano](../docs/novo.md).\n")
        self.assertEqual(self.read("docs/README.md"), "# Docs\n\n- [Plano](novo.md#a-ordem)\n\nOutra frase.\n\n"
                                                      "## Outras páginas\n\n- [Solta](solta.md)\n")
        self.assertEqual((len(done["links"]), len(done["indice"]), done["adiados"]), (2, 1, []))

    def test_troca_que_nao_cabe_no_texto_novo_nao_e_gravada(self):
        self.move("docs/plano.md", "docs/novo.md")
        changed = "# Tasks\n\nVer o [plano](../docs/plano.md) e, de novo, o [plano](../docs/plano.md).\n"
        done = self.correct_after(("tasks/README.md", changed))
        self.assertEqual(self.read("tasks/README.md"), changed)
        self.assertEqual((done["adiados"], done["arquivos"]), (["tasks/README.md"], ["docs/README.md"]))
        self.assertNotIn("tasks/README.md", [item["pagina"] for item in done["links"]])

    def test_no_commit_o_que_outro_chat_escreveu_no_meio_fica_fora(self):
        self.git("mv", "docs/plano.md", "docs/novo.md")
        text = PAGES["tasks/README.md"] + "\nFrase nova.\n"
        done = self.correct_after(("tasks/README.md", text), staged=True)
        self.assertEqual(self.read("tasks/README.md"), text)
        self.assertEqual((done["adiados"], done["arquivos"]), (["tasks/README.md"], ["docs/README.md"]))

    def test_falha_na_gravacao_deixa_a_pagina_inteira(self):
        self.move("docs/plano.md", "docs/novo.md")
        with patch.object(yabook_docs.os, "replace", side_effect=PermissionError("em uso")), patch.object(yabook_docs.time, "sleep"):
            result = yabook_docs.check(self.root, correct=True)
        self.assertEqual(self.read("docs/README.md"), PAGES["docs/README.md"])
        self.assertIn(("docs/README.md", "a página mudou ou está em uso e não foi gravada; rode de novo"),
                      [(item["pagina"], item["detalhe"]) for item in result["para_ver"]])
        self.assertEqual([path.name for path in self.root.rglob(".writing-*")], [])

    def test_link_certo_para_pagina_de_mesmo_nome_da_pasta_antiga_fica(self):
        self.write("docs/nota.md", "# Nota\n"); self.write("tasks/nota.md", "# Outra nota\n")
        self.write("docs/guia.md", "# Guia\n\nVer a [nota](nota.md).\n"); self.commit()
        self.move("docs/guia.md", "tasks/guia.md")
        text = "# Guia\n\nTexto refeito na pasta nova.\n\nVer a [nota](nota.md).\n"
        self.write("tasks/guia.md", text)
        yabook_docs.check(self.root, correct=True)
        self.assertEqual(self.read("tasks/guia.md"), text)

    def test_pagina_so_movida_continua_abrindo_a_nota_da_pasta_antiga(self):
        self.write("docs/nota.md", "# Nota\n"); self.write("tasks/nota.md", "# Outra nota\n")
        self.write("docs/guia.md", "# Guia\n\nVer a [nota](nota.md).\n"); self.commit()
        self.move("docs/guia.md", "tasks/guia.md")
        yabook_docs.check(self.root, correct=True)
        self.assertIn("[nota](../docs/nota.md)", self.read("tasks/guia.md"))

    def test_pagina_apagada_nao_vira_outra_parecida(self):
        lines = "".join("- Passo %d da visita fictícia.\n" % number for number in range(20))
        self.write("tasks/visita-um.md", "# Visita um\n\n" + lines)
        self.write("tasks/README.md", PAGES["tasks/README.md"] + "\n[visita](visita-um.md)\n"); self.commit()
        (self.root / "tasks/visita-um.md").unlink()
        self.write("tasks/visita-dois.md", "# Visita dois\n\n" + lines)
        for committed in (False, True):
            if committed:
                self.commit()
            result = yabook_docs.check(self.root, correct=True)
            self.assertIn("[visita](visita-um.md)", self.read("tasks/README.md"))
            self.assertEqual(self.details(result), [("tasks/README.md", "visita-um.md", "o arquivo não existe; pode ser tasks/visita-dois.md")])

    def test_pagina_movida_e_ja_corrigida_ainda_vale_como_a_mesma(self):
        self.move("docs/plano.md", "docs/planos/plano.md")
        page = PAGES["docs/plano.md"].replace("../README.md", "../../README.md").replace("(README.md)", "(../README.md)")
        self.write("docs/planos/plano.md", page); self.commit()
        self.assert_clean(yabook_docs.check(self.root, correct=True))
        self.assertIn("(../docs/planos/plano.md)", self.read("tasks/README.md"))

    def test_nome_reaproveitado_nao_leva_a_pagina_antiga(self):
        self.move("docs/plano.md", "docs/antigo.md")
        self.write("docs/README.md", "# Docs\n\n[antigo](antigo.md)\n"); self.write("tasks/README.md", "# Tasks\n"); self.commit()
        self.write("docs/plano.md", "# Assunto novo\n")
        self.write("tasks/README.md", "# Tasks\n\n[novo](../docs/plano.md)\n"); self.commit()
        (self.root / "docs/plano.md").unlink()
        for committed in (False, True):
            if committed:
                self.commit()
            result = yabook_docs.check(self.root, correct=True)
            self.assertIn("[novo](../docs/plano.md)", self.read("tasks/README.md"))
            self.assertEqual([item["link"] for item in result["para_ver"]], ["../docs/plano.md"])

    def test_nome_reaproveitado_sem_commit_nao_leva_a_pagina_antiga(self):
        self.move("docs/plano.md", "docs/antigo.md")
        self.write("docs/README.md", "# Docs\n\n[antigo](antigo.md)\n"); self.write("tasks/README.md", "# Tasks\n"); self.commit()
        self.write("tasks/README.md", "# Tasks\n\n[novo](../docs/plano.md)\n")  # a página nova existiu e sumiu sem commit
        result = yabook_docs.check(self.root, correct=True)
        self.assertIn("[novo](../docs/plano.md)", self.read("tasks/README.md"))
        self.assertEqual(self.details(result), [("tasks/README.md", "../docs/plano.md", "o arquivo não existe; pode ser docs/antigo.md")])

    def test_troca_de_nomes_em_cadeia_aparece_para_a_pessoa(self):
        self.write("docs/dois.md", "# Dois\n\nTexto da segunda página, bem diferente da primeira.\n")
        self.write("tasks/README.md", PAGES["tasks/README.md"] + "\n[dois](../docs/dois.md)\n"); self.commit()
        self.move("docs/dois.md", "docs/tres.md"); self.move("docs/plano.md", "docs/dois.md")
        for _ in range(2):
            result = yabook_docs.check(self.root, correct=True)
            self.assertIn("[plano](../docs/dois.md)", self.read("tasks/README.md"))
            self.assertIn("[dois](../docs/dois.md)", self.read("tasks/README.md"))
            self.assertEqual(self.details(result), [("tasks/README.md", "../docs/dois.md", "outra página ficou com este nome; a antiga está em docs/tres.md")])

    def test_link_com_aspas_simples_e_imagem_dentro_de_link(self):
        text = "# Tasks\n\n[a](%s 'Plano') [![capa](%s)](%s)\n"
        self.write("docs/capa.png", "imagem inventada\n")
        self.write("tasks/README.md", text % ("../docs/plano.md", "../docs/capa.png", "../docs/plano.md")); self.commit()
        self.move("docs/plano.md", "docs/novo.md"); self.move("docs/capa.png", "docs/figuras/capa.png")
        yabook_docs.check(self.root, correct=True)
        self.assertEqual(self.read("tasks/README.md"), text % ("../docs/novo.md", "../docs/figuras/capa.png", "../docs/novo.md"))

    def test_indice_do_git_ocupado_nao_altera_pagina_no_commit(self):
        self.git("mv", "docs/plano.md", "docs/novo.md")
        (self.root / ".git/index.lock").write_text("", encoding="utf-8")
        with patch.object(yabook_docs.time, "sleep"), self.assertRaisesRegex(ValueError, "índice do Git está ocupado"):
            yabook_docs.before_commit(self.root)
        self.assertEqual(self.read("docs/README.md"), PAGES["docs/README.md"])

    def test_commit_comum_nao_le_o_historico_por_link_ja_quebrado_em_outra_pagina(self):
        self.move("docs/plano.md", "docs/novo.md"); self.commit()
        self.write("solta.md", "# Solta\n"); self.git("add", "solta.md")
        with patch.object(yabook_docs, "git", side_effect=yabook_docs.git) as called:
            yabook_docs.before_commit(self.root)
        self.assertNotIn("log", [call.args[1] for call in called.call_args_list])
        self.assertIn("(plano.md#a-ordem)", self.read("docs/README.md"))
        self.write("docs/README.md", PAGES["docs/README.md"] + "\nMais.\n"); self.git("add", "docs/README.md")
        yabook_docs.before_commit(self.root)  # a página está no commit: aqui o histórico corrige
        self.assertIn("(novo.md#a-ordem)", self.read("docs/README.md"))

    def test_commit_de_um_arquivo_diz_o_que_ficou_sem_corrigir(self):
        yabook_docs.connect(self.root)
        self.git("mv", "docs/plano.md", "docs/novo.md")
        result = subprocess.run(["git", "commit", "-q", "-m", "docs: renomeia", "--", "docs/plano.md", "docs/novo.md"], cwd=self.root,
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 link(s) para corrigir", result.stderr)
        self.assertEqual(self.git("status", "--short"), "")
        self.assert_clean(yabook_docs.check(self.root, correct=True))


if __name__ == "__main__":
    unittest.main()
