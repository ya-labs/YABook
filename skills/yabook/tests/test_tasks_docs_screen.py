"""Tela Documentos (#974): lista, página, busca e proteção das rotas, com um Docs inventado."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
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
        self.assertEqual(pages["loja/cores.md"], dict(titulo="Cores", criada=1796119200, alterada=1797760800))
        self.assertEqual(pages["loja/plano-da-vitrine.md"]["alterada"], 1796119200)
        self.assertEqual(pages["loja/rascunho.md"]["titulo"], "Loja: rascunho")
        self.assertEqual(pages["loja/nova.md"]["titulo"], "Nova")  # sem commit: vale a data do arquivo
        self.assertEqual(pages["loja/nova.md"]["alterada"], int((self.docs / "loja/nova.md").stat().st_mtime))
        self.assertEqual((result["frentes"]["loja"]["cor"], result["frentes"]["loja"]["nome"]), ("verde", "Loja"))
        self.assertNotIn("novidades", json.dumps(result, ensure_ascii=False))

    def test_open_points_come_from_plans_and_drafts(self):
        found = [(item["caminho"], item["secao"], item["texto"]) for item in self.ask()["pendentes"]]
        plan = "loja/plano-da-vitrine.md"
        self.assertEqual(found, [(plan, "Em aberto", "Cor: falta escolher entre azul e verde."), (plan, "Em aberto", "Ver o card @12"),
                                 (plan, "Em aberto", "Antes ou depois da festa?"), ("loja/rascunho.md", "3. Falta decidir", "Horário da mudança")])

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
        self.assertEqual((opened, calls), (["cores.md"], ["rev-parse"]))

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
