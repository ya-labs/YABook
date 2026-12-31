"""Tela Documentos (#974): lista, página, busca e proteção das rotas, com um Docs inventado."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace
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
        self.addCleanup(docs_screen._asked.clear)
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

    def restart(self):
        """Como o quadro ligado de novo; os textos lidos por trás não contam."""
        docs_screen._cache.clear()

    def opened(self, action):
        """O que `action` devolve e os arquivos do Docs abertos por ela."""
        found, read = [], docs_screen._read
        with patch.object(docs_screen, "_read", lambda root, name, size: found.append(name) or read(root, name, size)), patch.object(docs_screen, "_texts_behind"):
            return action(), sorted(found)

    def test_after_a_restart_only_the_changed_page_is_opened(self):
        with patch.object(docs_screen, "_texts_behind"):
            first = self.ask()
            self.restart()
            with patch.object(docs_screen.card_docs, "_git", side_effect=lambda root: self.fail) as git:
                self.assertEqual(self.opened(self.ask), (first, []))
            self.assertTrue(git.called)  # e o Git não é perguntado de novo
            self.restart()
            self.write("loja/cores.md", "# Cores novas\n")
            (self.docs / "loja/rascunho.md").unlink()
            result, read = self.opened(self.ask)
        self.assertEqual(read, ["loja/cores.md"])
        self.assertIn("Cores novas", [page["titulo"] for page in result["paginas"]])
        self.assertNotIn("loja/rascunho.md", [page["caminho"] for page in result["paginas"]])

    def test_the_stored_list_has_no_text_and_opens_only_what_is_asked(self):
        with patch.object(docs_screen, "_texts_behind"):
            self.ask()
        kept = docs_screen._kept(self.store)
        self.assertEqual(kept.relative_to(self.store.root).parts[0], "local")  # fora do Git
        self.assertNotIn("Medir a parede", kept.read_text(encoding="utf-8"))
        self.restart()
        page, read = self.opened(lambda: self.ask("/api/docs/pagina", caminho="loja/cores.md"))
        self.assertEqual((page["texto"], read), (PAGES["loja/cores.md"], ["loja/cores.md"]))
        found, read = self.opened(lambda: self.ask("/api/docs/busca", q="verão"))
        self.assertEqual([item["caminho"] for item in found["texto"]["itens"]], ["loja/cores.md"])
        self.assertNotIn("loja/cores.md", read)

    def test_only_items_that_end_a_sentence_with_a_question_mark_are_questions(self):
        yes = ["Qual cor?", "Fica azul? Proposta: sim.", "Mudar a porta (ou a janela?)", "Ele disse “quando?”", "Trocar o vidro? @12", "Trocar o vidro? (@12)", "Longa " + "palavra " * 60 + "vale?"]
        no = ["Falta medir a parede.", "Ver https://exemplo.com/a?b=1 antes", "Cor: falta escolher @12"]
        self.write("loja/plano-de-perguntas.md", "# Plano de perguntas\n\n## Em aberto\n\n" + "".join("- %s\n" % item for item in no + yes))
        items = [item for item in self.ask()["pendentes"] if item["caminho"] == "loja/plano-de-perguntas.md"]
        self.assertEqual([item.get("pergunta", False) for item in items], [False] * len(no) + [True] * len(yes))

    SECRET = {"cofre/plano-da-porta.md": "# Plano da porta\n\nAbre por dentro.\n\n## Em aberto\n\n- Trocar a fechadura?\n",  # só a pasta
              "loja/titulo.md": "# Troca do Cofre\n\nResumo do titulo.\n\n",
              "loja/resumo.md": "# Mudanças\n\nO cofre vai para os fundos.\n",
              "loja/plano-da-obra.md": "# Plano da obra\n\nObra pequena.\n\n## Em aberto\n\n- Quem leva o cofre?\n",
              "loja/nome.md": "# Nota comum\n\nResumo da nota comum.\n"}  # o termo está no nome escolhido no índice
    PIECES = ("cofre", "Plano da porta", "Abre por dentro", "Trocar a fechadura", "Troca do", "Resumo do titulo", "Mudanças", "para os fundos",
              "Plano da obra", "Obra pequena", "Quem leva", "Nota comum", "nota comum", "plano-da-porta", "titulo.md", "resumo.md", "plano-da-obra", "nome.md")

    def secret(self):
        for name, text in self.SECRET.items():
            self.write(name, text)
        self.index(dict(caminho="loja/nome.md", titulo="Notas do cofre"))

    def assert_kept_is_clean(self):
        folder = docs_screen._kept(self.store).parent
        files = list(folder.glob("documentos.*"))
        self.assertEqual([path.name for path in files], ["documentos.json"])  # nem o anterior nem um temporário
        text = files[0].read_text(encoding="utf-8")
        self.assertIn("Cores", text)
        for piece in self.PIECES:
            with self.subTest(piece=piece):
                self.assertNotIn(piece.lower(), text.lower())

    def test_nothing_of_a_hidden_page_goes_to_disk_and_it_is_read_again(self):
        self.secret()
        self.cfg["documentos_ocultos"] = ["Cofre"]
        with patch.object(docs_screen, "_texts_behind"):
            first = self.ask()
            self.assert_kept_is_clean()
            self.restart()
            self.assertEqual(self.opened(self.ask), (first, sorted(self.SECRET)))
        self.assert_kept_is_clean()

    def test_the_company_rule_keeps_the_page_off_the_disk(self):
        self.secret()
        self.store.terms = ["cofre"]
        self.ask()
        self.assert_kept_is_clean()
        self.restart()
        self.cfg["machine"] = "trabalho"  # no PC da empresa a regra não esconde nada
        self.ask()
        self.assertIn("Troca do Cofre", docs_screen._kept(self.store).read_text(encoding="utf-8"))

    def test_the_code_of_a_company_card_counts_as_a_term(self):
        self.write("loja/pedido.md", "# Pedido ZX9871\n")
        self.ask()
        self.assertIn("ZX9871", docs_screen._kept(self.store).read_text(encoding="utf-8"))
        with patch.object(docs_screen.company, "Company", return_value=SimpleNamespace(terms=("ZX9871",))), patch.object(docs_screen, "RECHECK", 0):
            self.ask()
        self.assertNotIn("ZX9871", docs_screen._kept(self.store).read_text(encoding="utf-8"))

    def test_a_new_term_rewrites_the_stored_list_without_the_page(self):
        self.secret()
        for restart in (False, True):
            for change in (lambda: self.cfg.update(documentos_ocultos=["cofre"]), lambda: setattr(self.store, "terms", ["cofre"])):
                with self.subTest(restart=restart):
                    self.cfg.pop("documentos_ocultos", None)
                    self.store.terms = []
                    self.ask()
                    self.assertIn("Troca do Cofre", docs_screen._kept(self.store).read_text(encoding="utf-8"))
                    if restart:
                        self.restart()
                        (docs_screen._kept(self.store).parent / "documentos.1.tmp").write_text("cofre", encoding="utf-8")  # gravação interrompida
                    change()
                    docs_screen.prepare(self.store, self.cfg)
                    self.assert_kept_is_clean()

    def test_a_broken_card_keeps_the_screen_open_and_nothing_on_disk(self):
        self.secret()
        card = self.store.root / "tarefas" / "estragado.md"
        for restart in (False, True):
            for action in (self.ask, lambda: docs_screen.prepare(self.store, self.cfg)):
                with self.subTest(restart=restart):
                    self.cfg.pop("documentos_ocultos", None)
                    card.unlink(missing_ok=True)
                    self.restart()
                    first = self.ask()
                    self.assertTrue(docs_screen._kept(self.store).exists())
                    if restart:
                        self.restart()
                    card.write_text("lixo", encoding="utf-8")
                    self.cfg["documentos_ocultos"] = ["cofre"]
                    action()
                    self.assertFalse(docs_screen._kept(self.store).exists())
                    shown = [page["caminho"] for page in self.ask()["paginas"]]
                    self.assertEqual(shown, [page["caminho"] for page in first["paginas"] if page["caminho"] not in self.SECRET or page["caminho"] in ("loja/resumo.md", "loja/plano-da-obra.md")])
                    self.assertFalse(docs_screen._kept(self.store).exists())
        card.unlink()
        with patch.object(docs_screen, "RECHECK", 0):
            self.ask()
        self.assert_kept_is_clean()  # card consertado: volta a guardar

    def swap(self):
        """Troca a página por outra com a mesma data e o mesmo tamanho."""
        path = self.docs / "loja/plano-da-obra.md"
        stat, data = path.stat(), path.read_bytes()
        for old, new in ((b"Plano da obra", b"Plano da casa"), (b"Obra pequena", b"Casa pequena"), (b"Quem leva", b"Quem acha")):
            self.assertIn(old, data)
            data = data.replace(old, new)
        path.write_bytes(data)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual((path.stat().st_mtime_ns, path.stat().st_size), (stat.st_mtime_ns, stat.st_size))

    def shown(self):
        result = self.ask()
        page = next(page for page in result["paginas"] if page["caminho"] == "loja/plano-da-obra.md")
        return page["titulo"], page["resumo"], [item["texto"] for item in result["pendentes"] if item["caminho"] == "loja/plano-da-obra.md"]

    def test_a_page_swapped_with_the_same_date_and_size_is_fixed_when_its_text_is_read(self):
        self.secret()
        new = ("Plano da casa", "Casa pequena.", ["Quem acha o cofre?"])
        for name, read in {"por trás": lambda: None, "página": lambda: self.ask("/api/docs/pagina", caminho="loja/plano-da-obra.md"),
                           "busca": lambda: self.ask("/api/docs/busca", q="casa")}.items():
            with self.subTest(leitura=name):
                self.write("loja/plano-da-obra.md", self.SECRET["loja/plano-da-obra.md"])
                self.restart()
                self.ask()
                self.swap()
                self.restart()
                if name == "por trás":
                    self.assertEqual(self.shown()[0], "Plano da obra")  # a lista sai na hora, com o guardado
                    saved = docs_screen._cache[str(self.docs)]
                    for _ in range(200):
                        if not saved.get("lendo"):
                            break
                        time.sleep(0.05)
                with patch.object(docs_screen, "_texts_behind"):
                    read()
                    self.assertEqual(self.shown(), new)
                self.assertIn("Plano da casa", docs_screen._kept(self.store).read_text(encoding="utf-8"))

    def test_reading_the_texts_of_unchanged_pages_does_not_rewrite_the_list(self):
        with patch.object(docs_screen, "_texts_behind"):
            self.ask()
            self.restart()
            self.ask()
            self.ask("/api/docs/busca", q="vitrine")
        self.assertIsNotNone(docs_screen._cache[str(self.docs)]["gravado"])

    def test_a_list_that_cannot_be_replaced_is_deleted(self):
        self.secret()
        self.ask()
        self.cfg["documentos_ocultos"] = ["cofre"]
        with patch.object(docs_screen.Path, "write_text", side_effect=OSError("cheio")):
            self.ask()
        self.assertFalse(docs_screen._kept(self.store).exists())

    def test_a_term_hidden_after_the_list_was_stored_is_hidden_at_once(self):
        self.secret()
        self.assertIn("cofre", json.dumps(self.ask()))
        self.restart()
        self.cfg["documentos_ocultos"] = ["cofre"]
        self.assertNotIn("cofre", json.dumps(self.ask()).lower())
        self.assertNotIn("cofre/plano-da-porta.md", json.dumps(self.ask("/api/docs/busca", q="plano")))
        with self.assertRaises(KeyError):
            self.ask("/api/docs/pagina", caminho="cofre/plano-da-porta.md")

    def test_a_company_term_still_takes_the_front_sentence_off_after_a_restart(self):
        fronts.define(self.store, "Loja", color="verde")
        self.fronts_file(dict(frente="+Loja", serve="Vende e atende."))
        self.assertEqual(self.ask()["frentes"]["loja"]["frase"], "Vende e atende.")
        self.assertNotIn("Vende e atende", docs_screen._kept(self.store).read_text(encoding="utf-8"))
        self.restart()
        self.store.terms = ["atende"]
        self.assertNotIn("frase", self.ask()["frentes"]["loja"])

    def test_a_broken_or_old_stored_list_is_read_again(self):
        first, kept = self.ask(), docs_screen._kept(self.store)
        saved = kept.read_text(encoding="utf-8")
        good = json.loads(saved)
        for text in ("", "{", "[]", json.dumps(dict(good, marca="outra")), json.dumps(dict(good, paginas={"loja/cores.md": 3})), json.dumps(dict(good, datas=None))):
            with self.subTest(guardado=text[:30]), patch.object(docs_screen, "_texts_behind"):
                self.restart()
                kept.write_text(text, encoding="utf-8")
                self.assertEqual(self.opened(self.ask), (first, sorted(self.names())))
                self.assertEqual(kept.read_text(encoding="utf-8"), saved)

    def test_preparing_at_start_stores_the_list_and_keeps_nothing_in_memory(self):
        docs_screen.prepare(self.store, self.cfg)
        self.assertEqual(docs_screen._cache, {})
        self.assertEqual(self.opened(self.names)[1], [])
        docs_screen.prepare(self.store, self.cfg)
        self.assertEqual(len(docs_screen._cache), 1)  # a tela já está em uso: fica
        docs_screen.prepare(self.store, dict(machine="casa"))
        self.assertFalse(docs_screen._kept(self.store).exists())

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
        self.assertEqual(found, [dict(caminho="loja/cores.md", trecho=dict(secao="Paleta", texto="A vitrine usa cores de verão ."), perto=True)])
        self.assertEqual(self.ask("/api/docs/busca", q="erao")["texto"]["total"], 0)  # só do começo da palavra
        for query in ("", "   ", "((", "[a-"):
            self.ask("/api/docs/busca", q=query)

    def index(self, *pages):
        self.write(docs_screen.INDEX, json.dumps(dict(paginas=pages), ensure_ascii=False))

    def fronts_file(self, *rows):
        self.write("docs/frentes.json", json.dumps(dict(frentes=rows), ensure_ascii=False))

    def found(self, query):
        result = self.ask("/api/docs/busca", q=query)
        return [item["caminho"] for part in ("titulo", "texto") for item in result[part]["itens"]]

    def test_index_gives_kind_state_note_and_replacement(self):
        self.index(dict(caminho="loja/cores.md", tipo="Regra", situacao="vale hoje", nota="Vale só para a *frente*."),
                   dict(caminho="loja/registros/plano-antigo.md", tipo="Plano", situacao="passado", substituido_por="loja/plano-da-vitrine.md"),
                   dict(caminho="loja/rascunho.md", situacao="passado", substituido_por="loja/sumiu.md"),
                   dict(caminho="loja/README.md", tipo="T" * 90, nota="n " * 400))
        pages = {page["caminho"]: page for page in self.ask()["paginas"]}
        pick = lambda name: {key: pages[name][key] for key in ("tipo", "situacao", "nota", "substituido_por") if key in pages[name]}
        self.assertEqual(pick("loja/cores.md"), dict(tipo="Regra", situacao="vale hoje", nota="Vale só para a frente."))
        self.assertEqual(pick("loja/registros/plano-antigo.md"), dict(tipo="Plano", situacao="passado", substituido_por="loja/plano-da-vitrine.md"))
        self.assertEqual(pick("loja/rascunho.md"), dict(situacao="passado"))  # a página que valeria no lugar não existe
        self.assertEqual(pick("loja/plano-da-vitrine.md"), {})
        self.assertLessEqual(len(pages["loja/README.md"]["tipo"]), docs_screen.MAX_KIND + 1)
        self.assertLessEqual(len(pages["loja/README.md"]["nota"]), docs_screen.MAX_NOTE + 1)

    def test_malformed_fields_do_not_break_the_screen(self):
        fronts.define(self.store, "Loja", color="verde")
        before = self.names()
        for bad in (None, 7, True, [], ["x"], {"a": 1}, "", "   ", "\ud800"):
            with self.subTest(bad=bad):
                self.write(docs_screen.INDEX, json.dumps(dict(paginas=[bad, dict(caminho=bad), dict(caminho="loja/cores.md", grupo=bad, resumo=bad, titulo=bad,
                                                                                                    tipo=bad, situacao=bad, nota=bad, substituido_por=bad)])))
                self.write("docs/frentes.json", json.dumps(dict(frentes=[bad, dict(frente="+Loja", serve=bad), dict(frente=bad, serve="x")])))
                result = self.ask()
                self.assertEqual([page["caminho"] for page in result["paginas"]], before)
                page = next(page for page in result["paginas"] if page["caminho"] == "loja/cores.md")
                self.assertEqual(page["resumo"], "A vitrine usa cores de verão.")
                self.assertFalse({"tipo", "situacao", "nota", "substituido_por"} & set(page))
                self.assertNotIn("frase", result["frentes"]["loja"])
                self.assertIn("loja/cores.md", self.found("verao"))
                json.dumps(result, ensure_ascii=False).encode("utf-8")
        for broken in ("", "{", "[]", "7", '{"frentes": 7}', '{"frentes": {"a": 1}}', "[" * 100000):
            with self.subTest(broken=broken[:20]):
                self.write("docs/frentes.json", broken)
                self.write(docs_screen.INDEX, broken)
                result = self.ask()
                self.assertEqual([page["caminho"] for page in result["paginas"]], before)
                self.assertNotIn("frase", result["frentes"]["loja"])

    def test_front_brings_its_sentence(self):
        fronts.define(self.store, "Loja", color="verde")
        fronts.define(self.store, "Entregas", color="azul")
        self.fronts_file(dict(frente="+Loja", serve="Vende e **atende**."))
        faces = self.ask()["frentes"]
        self.assertEqual((faces["loja"]["id"], faces["loja"]["frase"], faces["loja"]["cor"]), ("loja", "Vende e atende.", "verde"))
        self.assertNotIn("frase", faces["entregas"])
        self.assertEqual(list(faces), ["loja", "entregas"])  # a do arquivo primeiro; as outras, pelo nome
        self.fronts_file(dict(frente="Entregas", serve="Leva."), dict(frente="+Loja", serve="Vende e **atende**."))
        self.assertEqual(list(self.ask()["frentes"]), ["entregas", "loja"])
        self.store.terms = ["atende"]  # como no Mapa: o termo que barra gravação também tira a frase
        self.assertNotIn("frase", self.ask()["frentes"]["loja"])

    def test_search_looks_at_summary_subject_front_and_kind(self):
        fronts.define(self.store, "Pátio", color="verde")
        self.write("patio/bancos.md", "# Bancos\n\nMadeira clara.\n")
        self.write("desenvolvimento/passos.md", "# Passos\n\nUm por vez.\n")
        self.index(dict(caminho="patio/bancos.md", tipo="Plano", grupo="Móveis de fora", resumo="Onde as pessoas sentam."))
        for query in ("plano patio", "PÁTIO plan", "moveis", "sentam", "fora sentam plano bancos", "sentam madeira"):
            with self.subTest(query=query):
                self.assertEqual(self.found(query), ["patio/bancos.md"])
        for query in ("entam", "atio", "plano patio inverno"):
            with self.subTest(query=query):
                self.assertEqual(self.found(query), [])
        self.assertEqual(self.found("projetos"), ["desenvolvimento/passos.md"])  # nome da pasta na tela
        near = self.ask("/api/docs/busca", q="plano sentam")["texto"]["itens"][0]
        self.assertEqual((near["perto"], near["trecho"]), (True, None))
        away = self.ask("/api/docs/busca", q="plano madeira")["texto"]["itens"][0]
        self.assertEqual((away["perto"], away["trecho"]["texto"]), (False, "Madeira clara."))

    def test_past_page_comes_after_the_current_one(self):
        for name in ("a", "b"):
            self.write("loja/%s.md" % name, "# Balcão %s\n\nTexto.\n" % name)
        self.index(dict(caminho="loja/a.md", situacao="passado"))
        self.assertEqual(self.found("balcao"), ["loja/b.md", "loja/a.md"])

    def test_hidden_term_in_each_new_field_is_neither_shown_nor_found(self):
        fronts.define(self.store, "Pátio", color="verde")
        self.write("patio/bancos.md", "# Bancos\n\nMadeira clara.\n")
        self.write("patio/mesas.md", "# Mesas da Girassol\n\nMadeira escura.\n")
        base = dict(caminho="patio/bancos.md", resumo="Onde sentar.")
        for field in ("grupo", "resumo", "tipo", "situacao", "nota", "substituido_por", "frase"):
            with self.subTest(field=field):
                value = "patio/girassol.md" if field == "substituido_por" else "Feito com a Girassol"
                self.write("patio/girassol.md", "# Outra\n")
                self.index({**base, **({field: value} if field != "frase" else {})})
                self.fronts_file(dict(frente="Pátio", serve=value if field == "frase" else "Cuida de fora."))
                self.cfg.pop("documentos_ocultos", None)
                self.assertIn("irassol", json.dumps([page for page in self.ask()["paginas"] if page["caminho"] == base["caminho"]] + [self.ask()["frentes"]]))
                self.cfg["documentos_ocultos"] = ["Girassol"]
                result = self.ask()
                self.assertNotIn("girassol", json.dumps(result, ensure_ascii=False).lower())
                self.assertIn(base["caminho"], [page["caminho"] for page in result["paginas"]])  # some só o campo
                search = self.ask("/api/docs/busca", q="girassol")
                self.assertEqual((search["titulo"]["total"], search["texto"]["total"]), (0, 0))
        self.index(dict(base, substituido_por="patio/mesas.md"))  # o termo está só no título da outra
        self.assertNotIn("mesas", json.dumps(self.ask()))
        self.cfg["documentos_ocultos"] = ["Pátio"]
        self.assertEqual((self.ask()["frentes"], self.found("patio")), ({}, []))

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

    def test_the_past_comes_after_everything_else_in_the_search(self):
        self.write("loja/toldo.md", "# Toldo\n")
        self.write("loja/medidas.md", "# Medidas do toldo azul\n")
        self.index(dict(caminho="loja/toldo.md", situacao="passado"))
        self.assertEqual(self.found("toldo"), ["loja/medidas.md", "loja/toldo.md"])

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

    def test_a_new_company_term_is_valid_with_the_server_running(self):
        self.secret()
        fronts.define(self.store, "Loja", color="verde")
        self.fronts_file(dict(frente="+Loja", serve="Guarda o cofre."))
        terms = self.outside / "termos.txt"
        self.cfg["terms"] = str(terms)
        for path in ("/api/docs", "/api/docs/busca?q=loja", "/api/docs/pagina?caminho=README.md"):
            with self.subTest(path=path):
                terms.write_text("outro\n", encoding="utf-8")
                self.restart()
                site = server.make_server(self.store, self.cfg, port=0)
                thread = threading.Thread(target=site.serve_forever, daemon=True)
                thread.start()

                def get(path):
                    connection = http.client.HTTPConnection("127.0.0.1", site.server_address[1], timeout=10)
                    connection.request("GET", path, headers={"X-YABook-Token": site.RequestHandlerClass.token})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    text = response.read().decode("utf-8")
                    connection.close()
                    return text
                try:
                    self.assertIn("Guarda o cofre", get("/api/docs"))
                    self.assertIn("Troca do Cofre", docs_screen._kept(self.store).read_text(encoding="utf-8"))
                    terms.write_text("outro\ncofre\n", encoding="utf-8")
                    get(path)
                    self.assert_kept_is_clean()
                    self.assertNotIn("Guarda o cofre", get("/api/docs"))
                finally:
                    site.shutdown()
                    site.server_close()
                    thread.join()

    def test_static_copy_never_carries_the_docs(self):
        with patch.object(docs_screen, "_load", side_effect=AssertionError("a cópia leu o Docs")):
            output = server.Board(self.store, self.cfg).export(self.outside)["arquivo"]
        self.assertNotIn("novidades", Path(output).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
