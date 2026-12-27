"""Tela Documentos (#974): lista, página, busca e proteção das rotas, com um Docs inventado."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import docs_screen, fronts, server
from tasks_runtime.store import TaskStore, scaffold

PLAN = """# Plano da vitrine

A vitrine mostra as **novidades** da loja.

## Em aberto

- **Cor:** falta escolher
  entre azul e verde.
  - detalhe que não conta
- **Decidido em 20/12:** a vitrine fica na frente.
- [x] Medir a parede
- [ ] Ver o card @12

### Prazo

1. Antes ou depois da festa?

## Ordem

- Isto não está em aberto

```
## Em aberto
- exemplo
```
"""
PAGES = {
    "README.md": "# Mapa da loja\n",
    "loja/README.md": "# Loja\n\nVeja a [vitrine](plano-da-vitrine.md).\n",
    "loja/plano-da-vitrine.md": PLAN,
    "loja/rascunho.md": "\ufeff# Loja: rascunho\n\n## 3. Falta decidir\n\n* Horário da mudança\n",
    "loja/cores.md": "# Cores\n\n## Em aberto\n\n- Só plano e rascunho contam\n\n## Paleta\n\nA vitrine usa [cores](x.md) de **verão**.\n",
    "loja/registros/plano-antigo.md": "# Plano antigo\n\n## Em aberto\n\n- Já passou\n",
    ".oculta/segredo.md": "# Segredo\n",
    "loja/.oculta/segredo.md": "# Segredo\n",
    "loja/planta.txt": "segredo\n",
}


class DocsScreenTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.addCleanup(docs_screen._cache.clear)
        base = Path(temporary.name).resolve()
        self.outside, self.docs = base / "fora", base / "docs"
        self.outside.mkdir()
        (self.outside / "segredo.md").write_text("# Segredo\n", encoding="utf-8")
        for name, text in PAGES.items():
            self.write(name, text)
        self.git("init", "-q", "-b", "main")
        self.commit("2026-12-01T10:00:00+00:00")
        scaffold(base / "tasks")
        self.store = TaskStore(base / "tasks")
        self.cfg = dict(machine="casa", plano=dict(docs=str(self.docs)))

    def write(self, name, text):
        path = self.docs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def git(self, *args, **env):
        subprocess.run(["git", "-c", "user.name=Teste", "-c", "user.email=teste@example.com", "-c", "core.autocrlf=false", *args],
                       cwd=self.docs, check=True, capture_output=True, env=dict(os.environ, **env))

    def commit(self, date):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: teste", GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date)

    def ask(self, path="/api/docs", **query):
        return docs_screen.answer(self.store, self.cfg, path, query)

    def names(self):
        return [page["caminho"] for page in self.ask()["paginas"]]

    def test_list_has_titles_dates_and_fronts_without_the_text(self):
        fronts.define(self.store, "Loja", color="verde")
        self.write("loja/cores.md", PAGES["loja/cores.md"] + "\nMais tons.\n")
        self.commit("2026-12-20T10:00:00+00:00")
        self.write("loja/nova.md", "Sem título\n")
        result = self.ask()
        pages = {page.pop("caminho"): page for page in result["paginas"]}
        self.assertEqual(sorted(pages), ["README.md", "loja/README.md", "loja/cores.md", "loja/nova.md", "loja/plano-da-vitrine.md", "loja/rascunho.md",
                                         "loja/registros/plano-antigo.md"])
        self.assertEqual(pages["loja/cores.md"], dict(titulo="Cores", nome="", alterada=1797760800, resumo="A vitrine usa cores de verão.", grupo=""))
        self.assertEqual(pages["loja/plano-da-vitrine.md"]["alterada"], 1796119200)
        self.assertEqual(pages["loja/rascunho.md"]["titulo"], "Loja: rascunho")
        self.assertEqual(pages["loja/nova.md"]["titulo"], "Nova")  # sem commit: vale a data do arquivo
        self.assertEqual(pages["loja/nova.md"]["alterada"], int((self.docs / "loja/nova.md").stat().st_mtime))
        self.assertEqual((result["frentes"]["loja"]["cor"], result["frentes"]["loja"]["nome"]), ("verde", "Loja"))
        self.assertNotIn("Mais tons", json.dumps(result, ensure_ascii=False))  # só a primeira frase vai na lista

    def test_open_points_come_from_plans_and_drafts(self):
        found = [(item["caminho"], item["secao"], item["texto"]) for item in self.ask()["pendentes"]]
        plan = "loja/plano-da-vitrine.md"
        self.assertEqual(found, [(plan, "Em aberto", "Cor: falta escolher entre azul e verde."), (plan, "Em aberto", "Ver o card @12"),
                                 (plan, "Em aberto", "Antes ou depois da festa?"), ("loja/rascunho.md", "3. Falta decidir", "Horário da mudança")])

    def test_settled_points_are_left_out(self):
        text = """# Plano

## Em aberto
- Decidido: azul
- **Resolvida** ontem
- ✅ Pintar
- Nenhum
- Nada por enquanto.
- Cor da porta — **decidido:** verde
- [ ] Resolvido na festa
- Nadar no lago?
- Quem fica decidido a ajudar?

### Decidido
- Abrir às nove

#### Horário
- Fechar às seis

### Ainda não decidido
- Qual lona?

## Em aberto (decidido em 20/12)
- Mesa

## Falta decidir
- Cadeira
"""
        self.assertEqual([item["texto"] for item in docs_screen.open_items("plano.md", "Plano", text)],
                         ["Nadar no lago?", "Quem fica decidido a ajudar?", "Qual lona?", "Cadeira"])

    def test_edited_page_without_commit_uses_the_file_date(self):
        self.ask()
        self.write("loja/cores.md", "# Cores novas\n")
        os.utime(self.docs / "loja/cores.md", (1798000000, 1798000000))
        os.utime(self.docs / "README.md", (1798000000, 1798000000))  # só a data mudou, o texto é o do commit
        pages = {page["caminho"]: page["alterada"] for page in self.ask()["paginas"]}
        self.assertEqual((pages["loja/cores.md"], pages["README.md"]), (1798000000, 1796119200))
        self.commit("2026-12-20T10:00:00+00:00")
        pages = {page["caminho"]: page["alterada"] for page in self.ask()["paginas"]}
        self.assertEqual(pages["loja/cores.md"], 1797760800)

    def test_commit_of_a_text_already_read_does_not_make_it_new(self):
        self.write("loja/cores.md", "# Cores novas\n")
        os.utime(self.docs / "loja/cores.md", (1797760000, 1797760000))
        before = next(page["alterada"] for page in self.ask()["paginas"] if page["caminho"] == "loja/cores.md")
        self.commit("2026-12-20T10:00:00+00:00")
        after = next(page["alterada"] for page in self.ask()["paginas"] if page["caminho"] == "loja/cores.md")
        self.assertEqual((before, after), (1797760000, 1797760000))

    def test_commit_of_a_new_page_already_read_does_not_make_it_new(self):
        def changed():
            return next(page["alterada"] for page in self.ask()["paginas"] if page["caminho"] == "loja/nova.md")
        self.write("loja/nova.md", "# Nova\n")
        os.utime(self.docs / "loja/nova.md", (1797760000, 1797760000))
        before = changed()
        self.commit("2026-12-20T10:00:00+00:00")
        self.assertEqual((before, changed()), (1797760000, 1797760000))
        self.write("loja/nova.md", "# Nova\n\nOutro texto.\n")  # mudança de verdade: aparece antes e depois do commit
        os.utime(self.docs / "loja/nova.md", (1797770000, 1797770000))
        edited = changed()
        self.commit("2026-12-20T13:00:00+00:00")
        self.assertEqual((edited, changed()), (1797770000, 1797770000))

    def test_summary_is_the_first_sentence_without_markdown(self):
        for text, expected in (("---\na: b\n---\n# T\n\n> citação\n\n| a | b |\n|---|---|\n\nUma **frase** com [link](x.md). Outra.", "Uma frase com link."),
                               ("# T\n\n```\ncódigo\n```\n\n- Item um\n- Item dois\n", "Item um"), ("# T\n", ""), ("# T\n\nVersão 1.2 do plano.\n", "Versão 1.2 do plano."),
                               ("# T\n\n- Item\n\nTexto.\n", "Texto."), ("<b>Olá</b> <!-- x --> gente\nboa", "Olá gente boa")):
            with self.subTest(text=text):
                self.assertEqual(docs_screen.summary(text), expected)
        self.write("loja/cores.md", "# Cores\n\n" + "palavra " * 40)
        long = next(page["resumo"] for page in self.ask()["paginas"] if page["caminho"] == "loja/cores.md")
        self.assertTrue(long.endswith("palavra…") and len(long) <= 151)

    def test_optional_index_gives_group_and_summary(self):
        entries = [dict(caminho="loja/cores.md", grupo="Aparência", resumo="As **cores** da loja", titulo="Tinta e parede"), dict(caminho="loja/README.md", grupo="Básico"),
                   dict(caminho="outra/a.md", grupo="Básico"), dict(caminho="outra/b.md", grupo="Aparência"), dict(caminho="sumiu.md", grupo="Nada"), dict(caminho="README.md", grupo=7), "x", dict(grupo="y"), dict(caminho=["z"])]
        self.write("outra/a.md", "# A\n")
        self.write("outra/b.md", "# B\n")
        self.write(docs_screen.INDEX, json.dumps(dict(paginas=entries)))
        result = self.ask()
        pages = {page["caminho"]: (page["grupo"], page["resumo"]) for page in result["paginas"]}
        self.assertEqual((pages["loja/cores.md"], pages["loja/README.md"], pages["README.md"]), (("Aparência", "As cores da loja"), ("Básico", "Veja a vitrine."), ("", "")))
        self.assertEqual(result["grupos"], dict(loja=["Aparência", "Básico"], outra=["Básico", "Aparência"]))
        self.assertEqual(self.ask("/api/docs/pagina", caminho="loja/cores.md")["nome"], "Tinta e parede")
        self.assertEqual([item["caminho"] for item in self.ask("/api/docs/busca", q="tinta")["titulo"]["itens"]], ["loja/cores.md"])
        self.cfg["documentos_ocultos"] = ["Tinta"]
        self.assertNotIn("loja/cores.md", self.names())
        self.cfg["documentos_ocultos"] = ["Aparência"]
        self.assertEqual(self.ask()["grupos"], dict(loja=["Básico"], outra=["Básico"]))
        for broken in ("{", "[]", "{}", '{"paginas": 3}', '{"paginas": null}', "\ufeff"):
            with self.subTest(broken=broken):
                self.write(docs_screen.INDEX, broken)
                self.assertEqual(self.ask()["grupos"], {})

    def test_current_commit_is_read_without_a_process(self):
        expected = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.docs, capture_output=True, text=True).stdout.strip()
        never = unittest.mock.Mock(side_effect=AssertionError("abriu o Git"))
        self.assertEqual(docs_screen._head(self.docs, never), expected)
        self.git("pack-refs", "--all")
        self.assertEqual(docs_screen._head(self.docs, never), expected)
        self.git("checkout", "-q", "--detach")
        self.assertEqual(docs_screen._head(self.docs, never), expected)
        self.assertEqual(docs_screen._head(self.docs / "loja", docs_screen._git(self.docs / "loja")), expected)

    def test_failed_history_is_read_again(self):
        real, fail = docs_screen.card_docs._git, True

        def git(root):
            return lambda *args: subprocess.CompletedProcess(args, 1, "", "erro") if fail and args[0] == "log" else real(root)(*args)
        with patch.object(docs_screen.card_docs, "_git", git):
            self.assertNotEqual(self.ask()["paginas"][0]["alterada"], 1796119200)
            fail = False
            self.assertEqual(self.ask()["paginas"][0]["alterada"], 1796119200)

    def test_computer_without_git_uses_the_file_date(self):
        with patch.object(docs_screen.card_docs.processes, "run", side_effect=FileNotFoundError("git")):
            page = self.ask()["paginas"][0]
        self.assertEqual(page["alterada"], int((self.docs / page["caminho"]).stat().st_mtime))

    def test_large_page_is_listed_and_says_so(self):
        with patch.object(docs_screen, "MAX_BYTES", 100):
            self.assertIn("loja/plano-da-vitrine.md", self.names())
            page = self.ask("/api/docs/pagina", caminho="loja/plano-da-vitrine.md")
        self.assertEqual((page["grande"], page["texto"]), (True, ""))

    def test_page_opens_only_what_the_list_has(self):
        self.assertEqual(self.ask("/api/docs/pagina", caminho="loja/README.md")["texto"], PAGES["loja/README.md"])
        for name in ("../fora/segredo.md", "loja/../../fora/segredo.md", str(self.outside / "segredo.md"), "/etc/passwd.md", "loja\\README.md",
                     ".oculta/segredo.md", "loja/.oculta/segredo.md", "loja/planta.txt", "loja//README.md", "./README.md", "README.md\0.md",
                     "README.md::$DATA", "", "loja"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.ask("/api/docs/pagina", caminho=name)
        with self.assertRaises(KeyError):
            self.ask("/api/docs/pagina", caminho="loja/sumiu.md")

    def test_links_that_leave_the_folder_are_refused(self):
        try:
            os.symlink(self.outside / "segredo.md", self.docs / "loja/atalho.md")
            os.symlink(self.docs / ".oculta/segredo.md", self.docs / "loja/oculto.md")
            os.symlink(self.docs / "loja/cores.md", self.docs / "loja/dentro.md")
            os.symlink(self.outside, self.docs / "pasta", target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            # Sem permissão para link simbólico no Windows, a junção de pasta não precisa dela.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.docs / "pasta"), str(self.outside)], check=True, capture_output=True)
            self.addCleanup(os.rmdir, self.docs / "pasta")
        else:
            self.assertIn("loja/dentro.md", self.names())
        names = self.names()
        for name in ("loja/atalho.md", "loja/oculto.md", "pasta/segredo.md"):
            with self.subTest(name=name):
                self.assertNotIn(name, names)
                with self.assertRaises(KeyError):
                    self.ask("/api/docs/pagina", caminho=name)

    def test_search_finds_title_and_text_without_accents(self):
        result = self.ask("/api/docs/busca", q="A VITRINE da")
        self.assertEqual([item["caminho"] for item in result["titulo"]["itens"]], ["loja/plano-da-vitrine.md"])
        self.assertEqual((result["palavras"], result["texto"]["total"]), (["vitrine"], 2))
        found = self.ask("/api/docs/busca", q="verao")["texto"]["itens"]
        self.assertEqual(found, [dict(caminho="loja/cores.md", trecho=dict(secao="Paleta", texto="A vitrine usa cores de verão ."))])
        self.assertEqual(self.ask("/api/docs/busca", q="erao")["texto"]["total"], 0)  # só do começo da palavra
        for query in ("", "   ", "((", "[a-"):
            self.ask("/api/docs/busca", q=query)

    def test_second_reading_opens_only_the_changed_file_and_keeps_the_history(self):
        self.ask()
        self.write("loja/cores.md", "# Tons\n")
        opened, read = [], Path.read_text
        with patch.object(Path, "read_text", lambda path, *args, **kw: opened.append(path.name) or read(path, *args, **kw)), \
                patch.object(docs_screen.card_docs, "_git", wraps=docs_screen.card_docs._git) as git:
            calls = []
            real = git._mock_wraps
            git.side_effect = lambda root: lambda *args: calls.append(args[0]) or real(root)(*args)
            titles = {page["caminho"]: page["titulo"] for page in self.ask()["paginas"]}
        self.assertEqual(titles["loja/cores.md"], "Tons")
        self.assertEqual(([name for name in opened if name.endswith(".md")], calls), (["cores.md"], ["--no-optional-locks"]))

    def test_hidden_terms_stay_off_the_screen(self):
        fronts.define(self.store, "Loja Alfa", color="verde")
        for name, text in {"loja-alfa/README.md": "# Entrada\n\nvitrine\n", "loja-alfa/plano.md": "# Plano\n\n## Em aberto\n\n- Vitrine nova\n",
                           "loja/visita.md": "# Visita à LOJA ALFA\n\nVitrine boa.\n", "loja/loja-alfa-precos.md": "# Preços\n",
                           "loja/alfaiate.md": "# Loja Alfaiate\n",
                           "loja/notas.md": "# Notas\n\nVitrine da Loja Alfa. Ver [visita](visita.md) e [plano](../loja-alfa/plano.md).\n",
                           "loja/plano-geral.md": "# Plano geral\n\n## Em aberto\n\n- Ligar para a Loja Alfa\n- Pintar\n"}.items():
            self.write(name, text)
        everything = self.names()
        self.cfg["documentos_ocultos"] = ["Loja Alfa"]
        hidden = {"loja-alfa/README.md", "loja-alfa/plano.md", "loja/visita.md", "loja/loja-alfa-precos.md"}
        result = self.ask()
        self.assertEqual(set(everything) - {page["caminho"] for page in result["paginas"]}, hidden)
        self.assertIn("Pintar", [item["texto"] for item in result["pendentes"]])
        found = self.ask("/api/docs/busca", q="vitrine")
        shown = {item["caminho"]: item["trecho"] for part in ("titulo", "texto") for item in found[part]["itens"]}
        self.assertFalse(hidden & set(shown))
        self.assertIsNone(shown["loja/notas.md"])  # a página fica; o trecho com o termo, não
        self.assertNotRegex(json.dumps([result, found], ensure_ascii=False).lower(), r"loja[- ]alfa\b")
        for name in ("loja-alfa/plano.md", "loja-alfa/sumiu.md"):
            with self.assertRaisesRegex(KeyError, "Página não encontrada"):
                self.ask("/api/docs/pagina", caminho=name)
        notes = self.ask("/api/docs/pagina", caminho="loja/notas.md")
        self.assertIn("Loja Alfa", notes["texto"])
        self.assertEqual(notes["fora_da_lista"], ["loja/visita.md"])
        self.assertIn("Vitrine boa", self.ask("/api/docs/pagina", caminho="loja/visita.md")["texto"])
        for broken in (None, [], "Loja Alfa", {"a": 1}, 7, [None, 3, "", " - ", ["Loja Alfa"]]):
            with self.subTest(broken=broken):
                self.cfg["documentos_ocultos"] = broken
                self.assertEqual(self.names(), everything)
        del self.cfg["documentos_ocultos"]
        self.store.terms = ["Loja Alfa"]  # a lista que barra gravação não esconde nada
        self.assertEqual(self.names(), everything)
        self.assertEqual(self.ask("/api/docs/pagina", caminho="loja-alfa/plano.md")["titulo"], "Plano")

    def test_hidden_term_on_the_edge_of_a_cut_leaves_no_piece(self):
        def edge(size):  # o corte cai dentro de "Alfazema"
            return ("vitrine " + "x " * size)[:size - 9] + " Loja Alfazema azul"
        self.write("loja/resumo.md", "# Um\n\n" + edge(docs_screen.MAX_SUMMARY) + "\n")
        self.write("loja/busca.md", "# Dois\n\nCurto.\n\n" + edge(docs_screen.EXCERPT) + "\n")
        self.write("loja/plano.md", "# Plano\n\n## Em aberto\n\n- " + edge(docs_screen.MAX_ITEM) + "\n")
        self.write("loja/titulo.md", "# Quatro\n")
        self.write(docs_screen.INDEX, json.dumps(dict(paginas=[dict(caminho="loja/cores.md", grupo=edge(docs_screen.MAX_GROUP), resumo=edge(docs_screen.MAX_SUMMARY)),
                                                               dict(caminho="loja/titulo.md", titulo=edge(docs_screen.MAX_TITLE))])))
        both = lambda: json.dumps([self.ask(), self.ask("/api/docs/busca", q="vitrine")], ensure_ascii=False)
        self.assertGreaterEqual(both().count("Loja"), 6)
        self.cfg["documentos_ocultos"] = ["Loja Alfazema"]
        self.assertNotRegex(both(), r"x Loja|Alfa")
        self.assertNotIn("loja/titulo.md", self.names())

    def test_invalid_character_in_the_index_does_not_break_the_list(self):
        self.write(docs_screen.INDEX, r'{"paginas": [{"caminho": "loja/cores.md", "grupo": "\ud800", "resumo": "Tons\ud800 da loja", "titulo": "Tinta \ud83c\udfa8"},'
                   r' {"caminho": "\ud800.md", "grupo": "x"}]}')
        result = self.ask()
        json.dumps(result, ensure_ascii=False).encode("utf-8")
        page = next(page for page in result["paginas"] if page["caminho"] == "loja/cores.md")
        self.assertEqual((page["grupo"], page["resumo"], page["nome"]), ("", "Tons da loja", "Tinta \U0001f3a8"))

    def test_computer_without_docs_answers_without_error(self):
        for cfg in (dict(), dict(plano=dict(docs=str(self.outside / "sumiu")))):
            self.assertEqual(docs_screen.answer(self.store, cfg, "/api/docs", {}), dict(ligado=False))

    def test_folder_without_git_uses_the_file_date(self):
        with patch.object(docs_screen.card_docs, "_git", lambda root: lambda *args: subprocess.CompletedProcess(args, 128, "", "fatal")):
            page = next(page for page in self.ask()["paginas"] if page["caminho"] == "README.md")
        self.assertEqual(page["alterada"], int((self.docs / "README.md").stat().st_mtime))

    def test_routes_need_the_page_token_and_the_local_host(self):
        site = server.make_server(self.store, self.cfg, port=0)
        thread = threading.Thread(target=site.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (site.shutdown(), site.server_close(), thread.join()))
        port, token = site.server_address[1], site.RequestHandlerClass.token

        def get(path, **headers):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                return response.status, response.read().decode("utf-8")
            finally:
                connection.close()

        key = {"X-YABook-Token": token}
        for path in ("/api/docs", "/api/docs/pagina?caminho=README.md", "/api/docs/busca?q=loja"):
            with self.subTest(path=path):
                self.assertEqual(get(path)[0], 403)
                self.assertEqual(get(path, Host="exemplo.com", **key)[0], 403)
                self.assertEqual(get(path, **key)[0], 200)
        self.assertEqual(get("/api/docs/pagina?caminho=..%2Ffora%2Fsegredo.md", **key)[0], 400)
        self.assertEqual(get("/api/docs/pagina?caminho=sumiu.md", **key)[0], 404)
        self.assertEqual(get("/api/docs/outra", **key)[0], 404)

    def test_static_copy_never_carries_the_docs(self):
        with patch.object(docs_screen, "_load", side_effect=AssertionError("a cópia leu o Docs")):
            output = server.Board(self.store, self.cfg).export(self.outside)["arquivo"]
        self.assertNotIn("novidades", Path(output).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
