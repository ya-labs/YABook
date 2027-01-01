"""O que os agentes mostram (#1157): a gravação no fim da resposta e o que o servidor entrega ao painel Mapa.

Nomes, caminhos e termos são inventados."""
import datetime
import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import editing, server, shown, shown_screen
from tasks_runtime.commands import Tasks
from tasks_runtime.store import TaskStore, scaffold

HOOK = Path(__file__).resolve().parents[1] / "scripts/hook_entrada.py"
PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 640, 360) + b"\0" * 20
COORDINATOR = dict(nome="Horta", cor="verde", numero=7, papel="coordenador")
DEVELOPER = dict(COORDINATOR, numero=8, papel="desenvolvedor")


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.work = self.base / "yabook-demo"
        self.work.mkdir()
        environment = patch.dict(os.environ, YABOOK_CONFIG=str(self.base / "config/config.json"))
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.base / "dados"
        scaffold(self.root)
        self.store, self.cfg = TaskStore(self.root), dict(machine="casa")
        self.face, self.sends = COORDINATOR, 0

    def file(self, name, data=b"<p>oi</p>"):
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def transcript(self, kind="human", files=(), caption="", failed=False, entry="claude-desktop"):
        rows = [dict(type="user", origin=dict(kind="human"), entrypoint=entry, message=dict(content="antes")),
                dict(type="user", origin=dict(kind=kind), entrypoint=entry, message=dict(content="pedido"))]
        if files:
            self.sends += 1
            ident = "envio-%d" % self.sends
            rows.append(dict(type="assistant", message=dict(content=[dict(type="tool_use", id=ident, name="SendUserFile",
                                                                          input=dict(files=[str(f) for f in files], caption=caption))])))
            rows.append(dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id=ident, is_error=failed)])))
        path = self.base / "conversa.jsonl"
        path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
        return path

    def show(self, message="", card=None, provider="claude", cwd=None, title="Horta", **turn):
        path = turn.pop("path", None) or self.transcript(**turn)
        with patch.object(shown, "_who", lambda *_: (self.face, None, card)):
            return shown.record(self.store, self.cfg, "s", provider, "c-1", path, message, str(cwd or self.work), title)

    def items(self):
        return list(shown.load().values())


class RecordTest(Base):
    def test_coordinator_in_any_turn_and_developer_only_when_the_person_opened(self):
        self.file("a.html")
        for face, kind, expected in ((COORDINATOR, "peer", 1), (dict(COORDINATOR, papel="orquestrador"), "task-notification", 1),
                                     (DEVELOPER, "peer", 0), (DEVELOPER, "task-notification", 0), (None, "peer", 0),
                                     (DEVELOPER, "human", 1), (None, "human", 1)):
            with self.subTest(face=face, kind=kind):
                shown.path().unlink(missing_ok=True)
                self.face = face
                self.assertEqual(self.show("[tela](a.html)", kind=kind), expected)

    def test_unknown_start_of_turn_is_not_the_persons(self):
        self.file("a.html")
        self.face, path = DEVELOPER, self.base / "sem-origem.jsonl"
        path.write_text('{"type":"user","message":{"content":"oi"}}\n', encoding="utf-8")
        self.assertEqual(self.show("[tela](a.html)", path=path), 0)
        self.assertEqual(self.show("[tela](a.html)", path=self.base / "nao-existe.jsonl"), 0)

    def test_automatic_run_and_other_agents_are_left_out(self):
        self.file("a.html")
        self.assertEqual(self.show("[tela](a.html)", entry="sdk-cli"), 0)
        self.assertEqual(self.show("[tela](a.html)", provider="codex"), 0)

    def test_what_becomes_an_item(self):
        for name in ("a.html", "b.svg", "c d.png", "nota.md", "dados.json"):
            self.file(name)
        self.show("""Pronto: [A tela](a.html), [b.svg](b.svg) e [Foto](<%s>).
[a nota](nota.md), [dados](dados.json), [não existe](z.png), [site](https://example.com/x.html), [PR](https://github.com/o/r/pull/1),
[quadro](http://127.0.0.1:8765/#x), http://localhost:8765/, [arte](https://claude.ai/public/artifacts/abc-1) e http://localhost:4100/p?v=2#menu.
`a2.html`
```
[código](http://localhost:4999/)
```""" % (self.work / "c d.png").as_posix())
        found = {(item["tipo"], item["titulo"], item["fonte"].replace("\\", "/").rsplit("/", 1)[-1]) for item in self.items()}
        self.assertEqual(found, {("tela", "A tela", "a.html"), ("desenho", None, "b.svg"), ("imagem", "Foto", "c d.png"),
                                 ("link", "arte", "abc-1"), ("tela", None, "p?v=2#menu"), ("texto", "a nota", "nota.md")})

    def test_text_shown_and_text_only_cited(self):
        for name in ("AGENTS.md", "plano.md", "lista.TXT", "sem-link.md", "enviado.md"):
            self.file(name, b"# Oi")
        git = lambda *args: subprocess.run(["git", "-C", str(self.work), *args], check=True, capture_output=True)
        git("init", "-q")
        git("add", "AGENTS.md", "enviado.md")
        self.show("Segui o [AGENTS.md](AGENTS.md). O [plano](plano.md), a [lista](<lista.TXT>), `sem-link.md` e [o outro](enviado.md).")
        self.assertEqual({(item["tipo"], item["titulo"]) for item in self.items()}, {("texto", "plano"), ("texto", "lista")})
        self.show(files=[self.work / "enviado.md"], caption="O resumo")  # enviado é mostrado, também quando é do projeto
        self.assertEqual((self.items()[-1]["tipo"], self.items()[-1]["titulo"]), ("texto", "O resumo"))

    def test_linked_text_waits_for_git_and_other_files_do_not(self):
        self.file("a.md"), self.file("a.html"), self.file("b/b.md")
        with patch("tasks_runtime.capture._git", side_effect=subprocess.TimeoutExpired("git", 1)):
            self.assertEqual(self.show("[a](a.md) [b](b/b.md) [c](a.html)"), 1)
        self.assertEqual(self.items()[0]["tipo"], "tela")

    def test_linked_text_stays_out_when_git_does_not_open(self):
        self.file("a.md"), self.file("a.html")
        with patch("tasks_runtime.capture._git", side_effect=FileNotFoundError("git")):
            self.assertEqual(self.show("[a](a.md) [c](a.html)"), 1)
        self.assertEqual(self.items()[0]["tipo"], "tela")

    def test_linked_text_named_like_a_secret_is_out(self):
        names = ("credenciais.txt", "senhas.md", "Minhas Senhas (1).txt", "token.txt", "passwords.md", "api-keys.txt", "chave_api.md",
                 "credentials.TXT", "login.txt", "acessos.md", "palavra-passe.txt")
        for name in names:
            self.file(name, b"# Oi")
        links = " ".join("[x](<%s>)" % name for name in names)
        self.assertEqual(self.show(links), 0)
        with patch.object(shown, "private", lambda *_: False):  # gravado antes da regra
            self.assertEqual(self.show(links), len(names))
        self.assertEqual(shown_screen.overview(self.store, self.cfg)["entregas"], [])
        self.file("plano.md"), self.file("acesso-ao-parque.md")
        self.assertEqual(self.show("[a](plano.md) [b](acesso-ao-parque.md)"), 2)
        self.assertEqual(len(shown_screen.overview(self.store, self.cfg)["entregas"]), 2)

    def test_compound_name_and_folder_of_secrets(self):
        out = (".env.txt", "prod.env.txt", "id_rsa_backup.txt", "meus-acessos.txt", "logins-antigos.txt", "segredos/prod.txt", "senhas/casa/wifi.md",
               ".ssh/config.txt", "code-review-senhas.md", "notas-da-sessao-token.md", "session-id.md", "recovery-codes.md", "cookie-da-sessao.md")
        ok = ("code-review.md", "notas-da-sessao.md", "Resumo da Sessão.md", "ata-de-sessao.md", "session-notes.md", "session-summary.txt", "ambiente.md",
              "auth/plano.md", "code/leia.md", "secretaria/ata.md", "secretaria.md")
        for name in (*out, *ok):
            self.file(name, b"# Oi")
        for name in out:
            with self.subTest(name=name):
                self.assertEqual(self.show("[x](<%s>)" % name), 0)
        for name in ok:
            with self.subTest(name=name):
                self.assertEqual(self.show("[x](<%s>)" % name), 1)
        self.assertEqual(len(shown_screen.overview(self.store, self.cfg)["entregas"]), len(ok))

    def test_folder_counts_only_from_the_repository_or_the_working_folder_down(self):
        home = self.base / "senhas-da-ana"
        for name in ("projeto/plano.md", "projeto/segredos/a.md", "projeto/segredos/fundo/b.md"):
            (home / name).parent.mkdir(parents=True, exist_ok=True)
            (home / name).write_text("# Oi", encoding="utf-8")
        self.assertEqual(self.show("[x](plano.md)", cwd=home / "projeto"), 1)
        self.assertEqual(self.show("[x](segredos/a.md)", cwd=home / "projeto"), 0)
        self.assertEqual(self.show("[x](b.md)", cwd=home / "projeto/segredos/fundo"), 1)  # sem repositório, nada diz que a pasta é do projeto
        subprocess.run(["git", "init", "-q", str(home / "projeto")], check=True, capture_output=True)
        self.assertEqual(self.show("[x](<%s>)" % (home / "projeto/segredos/a.md").as_posix()), 0)
        self.assertEqual(self.show("[x](<%s>)" % (home / "projeto/segredos/fundo/b.md").as_posix()), 0)

    def test_repository_that_git_refuses_is_not_outside_a_repository(self):
        subprocess.run(["git", "init", "-q", str(self.work)], check=True, capture_output=True)
        (self.work / ".git/index").write_bytes(b"estragado")
        self.file("docs/a.md"), self.file("a.html")
        self.assertEqual(self.show("[a](docs/a.md) [c](a.html)"), 1)
        self.assertEqual(self.items()[0]["tipo"], "tela")

    def test_password_in_the_title_and_in_the_chat_name(self):
        self.file("a.html")
        for title in ("a senha é Tigre#2031", "usuario joao senha tigre", "acesso: joao / Tigre#2031"):
            with self.subTest(title=title):
                shown.path().unlink(missing_ok=True)
                self.show("[%s](a.html)" % title, title="Chat: " + title)
                self.assertNotIn("igre", shown.path().read_text(encoding="utf-8"))
                self.assertIsNone(self.items()[0]["titulo"])
                shown.path().unlink()
                with patch.object(shown, "_voided", lambda _: False):  # gravado antes da regra
                    self.show("[%s](a.html)" % title, title="Chat: " + title)
                item, = shown_screen.overview(self.store, self.cfg)["entregas"]
                self.assertEqual((item["titulo"], item["chat"]), (None, None))
        shown.path().unlink()
        self.show("[A senha é obrigatória](a.html)", title="Trocar a senha do banco")
        item, = shown_screen.overview(self.store, self.cfg)["entregas"]
        self.assertEqual((item["titulo"], item["chat"]), ("A senha é obrigatória", "Trocar a senha do banco"))

    def test_picture_with_the_path_only_written(self):
        inside = [self.file(name, PNG) for name in ("a.png", "b.svg", "fotos/c d.jpg", "e.webp", "f.gif", "g h.png", "bloco.png", "com-link.png", "i.png")]
        full = {path.name: str(path) for path in inside}
        self.file("n.html"), self.file("a.png.md")
        self.show("""A foto está em %s. Veja também `b.svg` e %s, além de **e.webp**.
- f.gif: a animada
- "g h.png"
- %s (de novo) e [A com link](com-link.png), com-link.png
Não valem `n.html`, a.png.md, nao-existe.png, https://example.com/i.png nem `//servidor/pasta/i.png`.
```
bloco.png
```""" % (full["a.png"], full["c d.jpg"].replace("\\", "/"), full["a.png"]))
        found = {Path(item["fonte"]).name: (item["tipo"], item["titulo"]) for item in self.items()}
        self.assertEqual(found, {"a.png": ("imagem", None), "b.svg": ("desenho", None), "c d.jpg": ("imagem", None), "e.webp": ("imagem", None),
                                 "f.gif": ("imagem", None), "g h.png": ("imagem", None), "com-link.png": ("imagem", "A com link")})

    def test_written_paths_cost_follows_the_size_of_the_answer(self):
        started = time.monotonic()
        for text in (" /a" * 300000, "`a" * 300000, "a.png " * 100000, "x" * 900000, " c:/" * 200000):
            self.show(text)
        self.assertLess(time.monotonic() - started, 10)

    def test_configured_board_port_is_out(self):
        self.cfg["port"] = 4200
        self.assertEqual(self.show("http://localhost:4200/ e http://localhost:8765/"), 0)

    def test_sent_file_of_any_type_with_the_caption(self):
        report = self.file("relatorio.pdf")
        self.assertEqual(self.show(files=[report], caption="O **relatório**"), 1)
        self.assertEqual([(item["tipo"], item["titulo"]) for item in self.items()], [("link", "O relatório")])
        self.assertEqual(self.show(files=[self.file("b.png")], failed=True), 0)

    def test_versioned_file_is_out(self):
        self.file("do-projeto.html"), self.file("solto.html")
        git = lambda *args: subprocess.run(["git", "-C", str(self.work), *args], check=True, capture_output=True)
        git("init", "-q")
        git("add", "do-projeto.html")
        self.show("[um](do-projeto.html) [dois](solto.html)", files=[self.work / "do-projeto.html"])
        self.assertEqual([item["titulo"] for item in self.items()], ["dois"])

    def test_same_target_returns_only_with_a_new_version_or_a_new_send(self):
        path = self.file("a.html")
        self.assertEqual(self.show("[tela](a.html)"), 1)
        first = self.items()[0]["id"]
        shown_screen.handle(self.store, self.cfg, dict(acao="visto", id=first))
        self.assertEqual(self.show("[tela](a.html)"), 0)
        self.assertTrue(self.items()[0]["visto"])
        os.utime(path, ns=(1, 10**18))
        self.assertEqual(self.show("[tela](a.html)"), 1)
        again = self.items()
        self.assertEqual((len(again), again[0].get("visto")), (1, None))
        self.assertNotEqual(again[0]["id"], first)
        turn = self.transcript(files=[path])
        self.assertEqual([self.show(path=turn), self.show(path=turn)], [1, 0])  # o fim de resposta roda de novo no mesmo turno
        self.assertEqual(self.show(files=[path]), 1)

    def test_page_version_and_screen(self):
        shows = [self.show("http://%s" % address) for address in
                 ("localhost:4100/p", "127.0.0.1:4100/p", "localhost:4100/p?v=2", "localhost:4100/p", "localhost:4100/p#outra")]
        self.assertEqual(shows, [1, 0, 1, 0, 1])

    def test_removed_item_stays_out_until_a_new_version(self):
        self.file("a.html")
        self.show("[tela](a.html)")
        shown_screen.handle(self.store, self.cfg, dict(acao="tirar", id=self.items()[0]["id"]))
        self.assertEqual(shown_screen.visible(self.store, self.cfg), [])
        self.assertEqual(self.show("[tela](a.html)"), 0)
        self.assertTrue((self.work / "a.html").is_file())

    def test_network_folder_and_credentials_are_refused(self):
        with patch.object(Path, "resolve", side_effect=AssertionError("abriu a pasta de rede")):
            for raw in (r"\\servidor\pasta\a.html", "//servidor/pasta/a.html", "file://servidor/pasta/a.html", "%5C%5Cservidor/a.html"):
                self.assertIsNone(shown._file(raw, str(self.work)))
        self.assertEqual(shown.links("[x](http://ana:senha@localhost:4100/)", self.work), {})

    def test_secret_in_a_local_address_never_reaches_the_disk(self):
        secret = "segredo123"
        self.file("a.html")
        for tail, kept in (("lab?token=%s", "lab"), ("lab?tela=2&access_token=%s&x=a%%20b", "lab?tela=2&x=a%%20b"), ("#access_token=%s&x=1", "#x=1"),
                           ("?api_key=%s", ""), ("?apiKey=%s", ""), ("?X-Amz-Signature=%s", ""), ("?sig=%s&tela=2", "?tela=2"),
                           ("?client%%5Fsecret=%s", ""), ("cb?code=%s", "cb"), ("#/rota?senha=%s&aba=2", "#/rota?aba=2")):
            with self.subTest(tail=tail):
                shown.path().unlink(missing_ok=True)
                address = "http://localhost:8888/" + tail % secret
                self.assertEqual(self.show("[%s](%s) e %s" % (address[7:], address, address)), 1)
                self.assertNotIn(secret, shown.path().read_text(encoding="utf-8"))
                self.assertEqual((self.items()[0]["fonte"], self.items()[0]["titulo"]), ("http://localhost:8888/" + kept.replace("%%", "%"), None))
        shown.path().unlink()
        self.assertEqual(self.show("[tela](http://localhost:8888/?a[token]=%s)" % secret), 1)
        self.assertEqual(self.items()[0]["fonte"], "http://localhost:8888/")
        shown.path().unlink()
        for tail in ("lab;token=" + secret, "?volta=%2Fcb%3Ftoken%3D" + secret, "?a=1;token=" + secret, "?x=eyJhbGciOiJIUzI1NiJ9.a.b",
                     "entrar/9f86d081884c7d659a2f", "?9f86d081884c7d659a2f", "#id=Ab3-dEf5_Gh7iJk9LmN1"):  # na dúvida, nada
            self.assertEqual(self.show("[x](http://localhost:8888/%s)" % tail), 0, tail)
        self.assertFalse(shown.path().exists())
        self.assertEqual(self.show("[tela](a.html#access_token=%s)" % secret), 1)
        self.assertNotIn(secret, shown.path().read_text(encoding="utf-8"))

    def test_ordinary_address_stays_as_written(self):
        for tail in ("#/rota", "?tela=2", "p?v=2#menu", "?design=3&author=ana&q=a+b%20c", "#!/tela?aba=1", "painel-decisoes-versao-2-largura-1280",
                     "?id=3f2b8c1e-aaaa-4bbb-8ccc-0123456789ab", "?vazio=&a"):
            item, = shown.links("[x](http://localhost:4100/%s)" % tail, self.work).values()
            self.assertEqual(item["fonte"], "http://localhost:4100/" + tail)

    def test_git_has_one_deadline_and_the_item_stays(self):
        for number in range(6):
            self.file("p%d/a%d.html" % (number, number))
        message = " ".join("[t%d](p%d/a%d.html)" % (n, n, n) for n in range(6))
        given = []

        def slow(folder, *args, timeout):
            given.append(timeout)
            time.sleep(timeout if len(given) == 2 else 0.1)
            raise subprocess.TimeoutExpired("git", timeout)
        with patch.object(shown, "GIT_TIME", 0.5), patch("tasks_runtime.capture._git", slow):
            self.assertEqual(self.show(message), 6)
        self.assertEqual(len(given), 2)
        self.assertLessEqual(max(given), 0.5)
        with patch("tasks_runtime.capture._git", side_effect=FileNotFoundError("git")):
            self.assertEqual(self.show("[x](a.html)", cwd=self.file("q/a.html").parent), 1)

    def test_mark_is_of_the_id_and_not_of_the_new_version(self):
        path = self.file("a.html")
        self.show("[tela](a.html)")
        old = self.items()[0]["id"]
        os.utime(path, ns=(1, 10**18))
        self.show("[tela](a.html)")
        with shown.lock() as target:  # o clique na versão antiga chegou depois da nova
            shown.append(target, [dict(acao="tirar", id=old), dict(acao="visto", id=old)])
        item, = shown_screen.visible(self.store, self.cfg)
        self.assertNotEqual(item["id"], old)
        self.assertIsNone(item.get("visto"))

    def test_links_cost_follows_the_size_of_the_answer(self):
        for piece in ("[", "[](", "[](<", "[a](b '", "[](a[]()", "[](a ", "](", "http://", "a=", "[x](http://localhost:1/?"):
            with self.subTest(piece=piece):
                text = piece * (200_000 // len(piece))
                started = time.perf_counter()
                list(shown.LINK.finditer(text)), shown.LINK.sub(" ", text), list(shown.BARE.finditer(text)), shown.links(text, self.work)
                self.assertLess(time.perf_counter() - started, 3)  # com custo quadrático, passaria de um minuto

    def test_ipv6_address_is_left_out(self):
        self.assertEqual(self.show("[x](http://[::1]:4100/p) e http://[::1]:4100/q"), 0)
        self.assertEqual(self.show("[x](http://[::1]:4100/p) [y](http://localhost:4100/p)"), 1)
        self.assertEqual(self.items()[0]["fonte"], "http://localhost:4100/p")

    def test_secret_name_in_disguise(self):
        for name in ("ToKeN", "KeY", "to%20ken", "to+ken", "to%00ken", "to%E2%80%8Bken", "%EF%BD%94%EF%BD%8F%EF%BD%8B%EF%BD%85%EF%BD%8E", "%2574oken",
                     "%25252574oken", "pw", "psw", "passphrase", "mfa", "magic", "invite", "convite", "SAMLResponse", "clave", "chaves", "c%C3%B3digo",
                     "apikey", "user_key", "Sess%C3%A3o", "pat", "cred", "creds", "signingkey", "signing_key", "key1", "code1", "pwd1", "apiKey2", "token3"):
            with self.subTest(name=name):
                item, = shown.links("[x](http://localhost:4100/p?%s=abc&tela=2)" % name, self.work).values()
                self.assertEqual(item["fonte"], "http://localhost:4100/p?tela=2")
                for tail in ("?volta=%2Fcb%3F" + name + "%3Dabc", name + "/abc", "#/" + name + "/abc", "p;" + name + "=abc"):
                    self.assertEqual(shown.links("[x](http://localhost:4100/%s)" % tail, self.work), {}, tail)
        for tail in ("token/x", "reset-password/x", "senha/x", "a/reset%2Dpassword%2Fx", "?a=" + "%" + "25" * 9 + "41",
                     "?a=" + "b" * 5000):
            self.assertEqual(shown.links("[x](http://localhost:4100/%s)" % tail, self.work), {}, tail)

    def test_ordinary_words_are_not_secrets(self):
        for tail in ("?monkey=1&zipcode=2&keyboard=3&barcode=4&author_id=5", "monkey/1", "zipcode/2", "telas/chaveiro/3", "senha", "senha/", "#/monkey/2",
                     "?path=1&credito=2&monkey1=3", "docs/tokens/cores", "design-tokens/cores.html", "docs/tokens/cores-e-letras/",
                     "#/docs/tokens/cores", "Tokens/espa%C3%A7amento/base"):
            item, = shown.links("[x](http://localhost:4100/%s)" % tail, self.work).values()
            self.assertEqual(item["fonte"], "http://localhost:4100/" + tail)

    def test_documentation_folder_in_doubt_is_left_out(self):
        for tail in ("docs/tokens/x8f3", "docs/tokens/cores/x8f3", "tokens/Cores", "tokens/qzxkvbwt", "tokens/abcdefghijklmnopqrstu", "tokens/cores_base",
                     "authentication/confirm/x8f3", "docs/authentication/intro", "authentication/cavalo-janela-grampo", "token/cores", "auth/login", "access-tokens/cores", "reset-authentication/cores", "tokens/cores.json",
                     "tokens/-", "tokens/cores--", "?volta=/tokens/cores%26b=x8", "#/tokens/x8f3"):
            self.assertEqual(shown.links("[x](http://localhost:4100/%s)" % tail, self.work), {}, tail)

    def test_term_after_the_cut_of_the_title(self):
        self.file("a.html")
        message = "[%s Quitandex](a.html)" % ("palavra " * 30).strip()
        self.cfg = dict(machine="trabalho", documentos_ocultos=["Quitandex"])
        self.assertEqual(self.show(message), 0)
        self.assertFalse(shown.path().exists())
        self.cfg = dict(machine="trabalho")
        self.assertEqual(self.show(message), 1)
        item, = shown_screen.visible(self.store, self.cfg)
        self.assertEqual((len(item["titulo"]), item["semNome"]), (200, True))
        self.assertNotIn("Quitandex", shown.path().read_text(encoding="utf-8"))
        self.cfg["documentos_ocultos"] = ["Quitandex"]  # o termo entrou depois
        self.assertEqual(shown_screen.visible(self.store, self.cfg), [])

    def test_writing_waits_for_a_busy_file(self):
        self.file("a.html")
        tries, original = [], Path.open

        def busy(path, mode="r", *args, **options):
            if path.name == shown.NAME and mode == "a":
                tries.append(mode)
                if len(tries) < 3:
                    raise PermissionError(13, "em uso")
            return original(path, mode, *args, **options)
        with patch.object(Path, "open", busy):
            self.assertEqual(self.show("[Tela](a.html)"), 1)
        self.assertEqual((len(tries), len(self.items())), (3, 1))

    def test_title_and_chat_name_pass_through_the_filter(self):
        self.file("a.html")
        for text in ("Entrar com senha: hunter2x", "Use ToKeN=hunter2x", "Chave : hunter2x"):
            shown.path().unlink(missing_ok=True)
            self.assertEqual(self.show("[%s](a.html)" % text, title=text), 1)
            self.assertNotIn("hunter2x", shown.path().read_text(encoding="utf-8"))
            self.assertEqual((self.items()[0]["titulo"], self.items()[0]["chat"]), (None, None))
            item, = shown_screen.overview(self.store, self.cfg)["entregas"]
            self.assertIsNone(item["chat"])
        shown.path().unlink()
        self.show("[Tela de senha/nova: passo 2](a.html)", title="Horta: zipcode")
        self.assertEqual((self.items()[0]["titulo"], self.items()[0]["chat"]), ("Tela de senha/nova: passo 2", "Horta: zipcode"))

    def test_term_in_a_voided_name(self):
        self.file("a.html"), self.file("b.html")
        plain, secret = "[Tela](a.html)", "Quitandex, senha: hunter2x"
        cases = ((dict(machine="trabalho", documentos_ocultos=["Quitandex"]), None), (dict(machine="casa"), ["Quitandex"]))
        for cfg, terms in cases:
            for message, title in (("[%s](a.html)" % secret, "Horta"), (plain, secret), ("[%s](a.html) %s" % (secret, plain), "Horta")):
                with self.subTest(cfg=cfg, message=message, title=title):
                    shown.path().unlink(missing_ok=True)
                    self.cfg, self.store.terms = cfg, terms
                    self.assertEqual(self.show(message, title=title), 0)  # há termo no texto original
                    self.assertFalse(shown.path().exists())
                    self.cfg, self.store.terms = dict(machine=cfg["machine"]), None
                    self.assertEqual(self.show(message, title=title), 1)  # ainda sem termo na lista
                    line = shown.path().read_text(encoding="utf-8")
                    self.assertTrue(self.items()[0]["semNome"])
                    self.assertFalse(any(text in line for text in ("Quitandex", "hunter2x", "perdidos")))
                    entry, = shown_screen.overview(self.store, self.cfg)["entregas"]
                    self.assertNotIn("semNome", entry)
                    self.cfg, self.store.terms = cfg, terms  # a lista mudou depois
                    self.assertEqual(shown_screen.visible(self.store, self.cfg), [])
        shown.path().unlink()
        self.cfg, self.store.terms = dict(machine="trabalho", documentos_ocultos=["Outra"]), None
        self.assertEqual(self.show("[Use senha: hunter2x](a.html) [Tela](b.html)", files=[self.file("c.png")], caption="Quitandex token=hunter2x"), 3)
        self.assertEqual([item["titulo"] for item in shown_screen.visible(self.store, self.cfg)], ["Tela"])  # só o que não tem a marca
        self.assertNotIn("semNome", next(item for item in self.items() if item["titulo"] == "Tela"))
        shown.path().unlink()
        with patch.dict(sys.modules, {"tasks_runtime.shown_screen": None}):
            self.assertEqual(self.show("[Use senha: hunter2x](a.html) [Tela](b.html)"), 1)

    def test_damaged_line_and_concurrent_writes(self):
        shown.path().parent.mkdir(parents=True)
        good = dict(id="a", alvo="pagina|1", tipo="tela", fonte="http://localhost:1/", hora="2026-01-01T10:00:00-03:00", porta=1)
        bad = [dict(good, **change) for change in (dict(agente="Horta"), dict(agente=dict(nome=[1])), dict(card=[1]), dict(titulo=3),
                                                   dict(porta="1"), dict(referencia={}), dict(chat="\ud800"), dict(hora=1), dict(semNome="sim"))]
        shown.path().write_text("\n".join(['[1]', '"x"', '{"id":"a","alvo":1}', "[" * 200_000, '{"a":' * 200_000, '{"acao":"tirar","id":[1]}',
                                           *map(json.dumps, bad), '{"id": "cortad']), encoding="utf-8")
        self.assertEqual(shown_screen.overview(self.store, self.cfg), dict(entregas=[], parcial=False))
        self.assertEqual(shown._row(b"[" * 200_000), {})
        names = [self.file("t%d.html" % number).name for number in range(8)]
        path = self.transcript()
        with patch.object(shown, "_who", lambda *_: (COORDINATOR, None, None)):
            threads = [threading.Thread(target=shown.record, args=(self.store, self.cfg, "s", "claude", "c", path, "[x](%s)" % name,
                                                                   str(self.work), "Horta", 5)) for name in names]
            [thread.start() for thread in threads]
            [thread.join() for thread in threads]
        self.assertEqual(len(self.items()), 8)

    def test_large_record_keeps_the_newest_and_the_marks(self):
        self.file("a.html"), self.file("b.html")
        self.show("[tela](a.html)")
        shown_screen.handle(self.store, self.cfg, dict(acao="visto", id=self.items()[0]["id"]))
        with patch.object(shown, "MAX_BYTES", 10):
            self.show("[outra](b.html)")
        self.assertEqual([(item["titulo"], bool(item.get("visto"))) for item in self.items()], [("tela", True), ("outra", False)])

    def docs(self, *names):
        """Um Docs no Git, com a pasta dele na configuração."""
        root = self.base / "docs-inventado"
        for name in names:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Oi", encoding="utf-8")
        for args in (("init", "-q"), ("add", "-A")):
            subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
        self.cfg["plano"] = dict(docs=str(root))
        return root

    def test_linked_document_enters_quietly(self):
        root = self.docs("a.md", "b.md", ".interno/c.md", "foto.png")
        self.file("solto.md")
        links = lambda *names: " ".join("[%s](<%s>)" % (name[0].upper(), root / name) for name in names)
        self.show(links("a.md", ".interno/c.md", "foto.png") + " [solto](solto.md)", files=[root / "b.md"], caption="Enviado")
        self.assertEqual({(item["titulo"], bool(item.get("quieto"))) for item in self.items()}, {("A", True), ("solto", False), ("Enviado", False)})
        self.assertEqual({item["titulo"]: item["quieto"] for item in shown_screen.overview(self.store, self.cfg)["entregas"]}, {"A": True, "solto": False, "Enviado": False})
        for name in ("a.md", "b.md"):
            os.utime(root / name, ns=(1, 10**18))
        self.show(links("a.md", "b.md"))  # o enviado ainda não foi visto: a versão nova não o cala
        self.assertEqual({item["titulo"]: bool(item.get("quieto")) for item in self.items() if item["titulo"] != "solto"}, {"A": True, "B": False})
        shown.path().unlink()
        del self.cfg["plano"]
        self.assertEqual(self.show(links("a.md")), 0)  # sem o Docs na configuração, vale a regra do Git
        self.cfg["plano"] = dict(docs=str(self.base / "nao-existe"))
        self.assertEqual(self.show(links("a.md")), 0)
        self.cfg["plano"] = dict(docs=str(root))
        self.cfg["documentos_ocultos"] = ["oi"]
        self.assertEqual(self.show(links("a.md")), 1)
        self.assertEqual(shown_screen.overview(self.store, self.cfg)["entregas"], [])

    def test_linked_page_and_drawing_of_the_docs_enter_like_the_text(self):
        root = self.docs("a.md", "tela.html", "fluxo.svg", "so-o-caminho.svg", ".interno/c.html", "foto.png", "senhas.html", "segredos/plano.svg", "token.md")
        subprocess.run(["git", "init", "-q", str(self.work)], check=True, capture_output=True)
        self.file("projeto.html"), self.file("projeto.svg", b"<svg/>")
        subprocess.run(["git", "-C", str(self.work), "add", "-A"], check=True, capture_output=True)
        links = lambda *names: " ".join("[x](<%s>)" % (root / name) for name in names)
        self.show(links("a.md", "tela.html", "fluxo.svg", ".interno/c.html", "foto.png", "senhas.html", "segredos/plano.svg", "token.md")
                  + " `%s` [x](projeto.html) [x](projeto.svg)" % (root / "so-o-caminho.svg"))
        self.assertEqual({(Path(item["fonte"]).name, item["tipo"], item.get("quieto")) for item in self.items()},
                         {("a.md", "texto", True), ("tela.html", "tela", True), ("fluxo.svg", "desenho", True)})
        self.assertFalse(any("escrito" in item for item in self.items()))
        shown.path().unlink()
        with patch.object(shown, "private", lambda *_: False):  # gravado antes da regra
            self.show(links("tela.html", "senhas.html", "segredos/plano.svg"))
        self.assertEqual(len(self.items()), 3)
        self.assertEqual([Path(item["fonte"]).name for item in shown_screen.overview(self.store, self.cfg)["entregas"]], ["tela.html"])
        (root / "tela.html").write_text("<p>Senha: Tigre#2031</p>", encoding="utf-8")
        self.assertEqual(shown_screen.overview(self.store, self.cfg)["entregas"], [])
        shown.path().unlink()
        (root / "tela.html").write_text("<p>Horta</p>", encoding="utf-8")
        self.cfg["documentos_ocultos"] = ["horta"]
        self.show(links("tela.html"))
        self.assertEqual((len(self.items()), shown_screen.overview(self.store, self.cfg)["entregas"]), (1, []))

    def test_without_room_the_oldest_quiet_documents_leave_first(self):
        now = datetime.datetime.now().astimezone()
        base = dict(tipo="texto", fonte="x", versao="1", titulo=None)
        with shown.lock() as target:
            shown.append(target, [dict(base, id=letter, alvo="arquivo|%s|" % letter, quieto=n % 2 == 1, hora=(now - datetime.timedelta(minutes=9 - n)).isoformat())
                                  for n, letter in enumerate("abcdef")])
        self.file("nova.png", PNG)
        for kept, expected in ((4, "acef"), (2, "ce")):
            with patch.object(shown, "MAX_BYTES", 10), patch.object(shown, "KEPT", kept), shown.lock() as target:
                shown.append(target, [])
            self.assertEqual("".join(item["id"] for item in self.items()), expected)

    def test_record_stays_outside_the_synced_folder(self):
        self.file("a.html")
        self.show("[tela](a.html)")
        self.assertNotIn(self.root, shown.path().parents)
        self.assertTrue(shown.path().is_file())


class HookTest(Base):
    def stop(self, message):
        self.assertTrue(str(self.base).startswith(str(Path(tempfile.gettempdir()).resolve())))
        shown.path().parent.mkdir(parents=True, exist_ok=True)
        shown.path().with_name("config.json").write_text(json.dumps(dict(getattr(self, "config", dict(plano=dict(docs=str(self.base / "sem-docs")))), tasks=dict(root=str(self.root), machine="casa"))), encoding="utf-8")
        (self.root / "local").mkdir(exist_ok=True)
        (self.root / "local/merge-check").touch()  # sem a conferência de PR em segundo plano, que seguraria a pasta do teste
        event = dict(hook_event_name="Stop", session_id="sessao", transcript_path=str(self.transcript()), cwd=str(self.work),
                     last_assistant_message=message)
        environment = dict(os.environ, CLAUDECODE="1")
        environment.pop("CODEX_HOME", None)
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                              encoding="utf-8", env=environment, timeout=60)

    def test_end_of_answer_records_and_a_failure_stays_silent(self):
        self.file("a.html")
        done = self.stop("[A tela](a.html)")
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (0, "{}", ""))
        self.assertEqual([item["titulo"] for item in self.items()], ["A tela"])
        docs = self.base / "docs-inventado"
        docs.mkdir()
        (docs / "a.md").write_text("# Oi", encoding="utf-8")
        self.config = dict(plano=dict(docs=str(docs)))
        self.stop("[O texto](<%s>)" % (docs / "a.md"))
        self.assertEqual([(item["titulo"], item.get("quieto")) for item in self.items()], [("A tela", None), ("O texto", True)])
        shown.path().unlink()
        shown.path().mkdir()  # não dá para gravar
        done = self.stop("[A tela](a.html)")
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (0, "{}", ""))

    def test_hook_makes_no_network_request(self):
        self.file("a.html")
        calls = self.base / "rede.txt"
        watch = ("import sys\nsys.path.insert(0, %r)\n"
                 "def note(name, args):\n"
                 "    if name in ('socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname', 'socket.sendto', 'socket.sendmsg', 'urllib.Request', 'http.client.connect'):\n"
                 "        with open(%r, 'a') as stream: stream.write(name + '\\n')\n"
                 "sys.addaudithook(note)\n" % (str(HOOK.parent), str(calls)))
        hook = self.base / "vigia.py"
        hook.write_text(watch + "from yabook_hook import start\nstart()\n", encoding="utf-8")
        with socket.socket() as page, patch(__name__ + ".HOOK", hook):
            page.bind(("127.0.0.1", 0)), page.listen()
            port = page.getsockname()[1]
            self.stop("[A](a.html) [b](http://localhost:%d/) [c](http://[::1]:%d/) http://127.0.0.1:%d/x" % (port, port, port))
        self.assertEqual(len(self.items()), 3)
        self.assertFalse(calls.exists(), calls.exists() and calls.read_text())
        probe = watch + "import socket\ntry: socket.create_connection(('127.0.0.1', 9), 0.1)\nexcept OSError: pass\n"
        subprocess.run([sys.executable, "-c", probe], check=True)
        self.assertIn("socket.connect", calls.read_text())  # o vigia vê uma conexão de verdade

    def test_recorded_only_after_the_answer_is_delivered(self):
        import io
        import yabook_hook as hook
        order, output = [], io.StringIO()
        event = dict(hook_event_name="Stop", session_id="sessao", last_assistant_message="oi", cwd=str(self.work))
        with patch.object(hook, "run", lambda _: {}), patch.object(hook, "record_stats", lambda *_, **__: None), \
                patch.object(hook, "tasks_capture", lambda name, *_: order.append((name, output.getvalue().strip()))), \
                patch.object(sys, "stdout", output):
            hook.main([], io.StringIO(json.dumps(event)))
            hook.main([], io.StringIO(json.dumps(dict(event, agent_id="sub"))))
        self.assertEqual(order, [("shown", "{}")])


class ScreenTest(Base):
    def setUp(self):
        super().setUp()
        self.server = server.make_server(self.store, self.cfg, port=0, writer=editing.handle)
        self.port, self.token = self.server.server_address[1], self.server.RequestHandlerClass.token
        server.start_background(self.server)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"X-YABook-Token": self.token, **{key.replace("_", "-"): value for key, value in headers.items()}}
        connection.request("POST" if body else "GET", path, json.dumps(body) if body else None, headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, response, data

    def listing(self):
        status, _, data = self.request("/api/mostras")
        self.assertEqual(status, 200)
        return json.loads(data)["entregas"]

    def content(self, identifier, **headers):
        return self.request("/api/mostras/arquivo?id=" + identifier, **headers)

    def test_contract(self):
        self.file("a.png", PNG)
        self.file("b.svg", b'<svg viewBox="0 0 480 300"><text font-size="18">a</text><text style="font-size:14px">b</text></svg>')
        self.show("[Foto](a.png)")
        self.show("[Desenho novo](b.svg)")
        drawing, photo = self.listing()
        self.assertEqual(set(drawing), {"id", "alvo", "agente", "hora", "tipo", "titulo", "fonte", "largura", "altura", "menorLetra", "miniatura",
                                        "falha", "visto", "quieto", "arquivo", "chat", "conversa"})
        self.assertEqual([drawing[key] for key in ("tipo", "largura", "altura", "menorLetra", "miniatura", "falha", "visto")],
                         ["desenho", 480, 300, 14.0, None, None, False])
        self.assertEqual([photo[key] for key in ("tipo", "titulo", "largura", "altura", "menorLetra")], ["imagem", "Foto", 640, 360, None])
        self.assertEqual(drawing["agente"], dict(nome="Horta", cor="verde", papel="coordenador"))
        self.assertEqual((drawing["chat"], drawing["conversa"]), ("Horta", "c-1"))
        self.face = None
        self.file("c.html")
        self.show("[tela](c.html)")
        self.assertIsNone(self.listing()[0]["agente"])

    def test_busy_file_answers_with_an_error(self):
        self.file("a.html")
        self.show("[tela](a.html)")
        item, = self.listing()
        with patch.object(shown, "load", side_effect=PermissionError(13, "em uso", str(shown.path()))):
            for status, _, data in (self.request("/api/mostras"), self.request(item["arquivo"], X_YABook_Token="")):
                self.assertEqual((status, json.loads(data)), (503, dict(error="O registro do Mapa está em uso; tente de novo")))
            self.assertEqual(self.request("/api/mostras", dict(acao="visto", id=item["id"]))[0], 500)
        self.assertEqual(len(self.listing()), 1)

    def test_marks(self):
        path = self.file("a.html")
        self.show("[tela](a.html)")
        ident = self.listing()[0]["id"]
        self.assertEqual(self.request("/api/mostras", dict(acao="visto", id=ident))[0], 200)
        self.assertTrue(self.listing()[0]["visto"])
        for body in (dict(acao="apagar", id=ident), dict(acao="tirar", id="0" * 32), dict(acao="tirar"), dict(acao="tirar", id=[1])):
            self.assertEqual(self.request("/api/mostras", body)[0], 400)
        self.assertEqual(self.request("/api/mostras", dict(acao="tirar", id=ident), X_YABook_Token="x")[0], 403)
        self.assertEqual(self.request("/api/mostras", dict(acao="tirar", id=ident))[0], 200)
        self.assertEqual((self.listing(), path.is_file()), ([], True))
        self.assertEqual(self.content(ident)[0], 404)

    def test_only_recorded_files_by_id(self):
        secret = self.file("segredo.html", b"segredo")
        self.file("a.html")
        self.show("[tela](a.html)")
        ident = self.listing()[0]["id"]
        self.assertEqual(self.content(ident)[2], b"<p>oi</p>")
        for value in ("", "0" * 32, ident + "/../segredo.html", str(secret).replace("\\", "/").replace(" ", "%20"), "../segredo.html", ident.upper() + "x"):
            status, _, data = self.content(value)
            self.assertEqual(status, 404, value)
            self.assertNotIn(b"segredo", data.replace(b"segredo.html", b""))
        self.assertEqual(self.request("/api/mostras/arquivo?caminho=" + str(secret).replace("\\", "/").replace(" ", "%20"))[0], 404)
        self.assertEqual(self.request("/api/mostras", X_YABook_Token="errado")[0], 403)
        self.assertEqual(self.content(ident, Host="exemplo.test")[0], 403)
        for origin in ("cross-site", "same-site"):
            self.assertEqual(self.content(ident, Sec_Fetch_Site=origin)[0], 403)
        self.assertEqual(self.content(ident, Sec_Fetch_Site="same-origin")[0], 200)

    def test_signed_address_opens_one_file_and_expires(self):
        self.file("a.html"), self.file("b.html", b"outro")
        self.show("[a](a.html) [b](b.html)")
        first, second = self.listing()
        bare = lambda path: self.request(path, X_YABook_Token="")[0]
        self.assertNotIn(self.token, first["arquivo"])
        self.assertEqual([bare(first["arquivo"]), bare(second["arquivo"])], [200, 200])
        self.assertEqual(self.listing()[0]["arquivo"].partition("&")[0], first["arquivo"].partition("&")[0])
        changed = first["arquivo"].replace(first["id"], second["id"])
        later = first["arquivo"].replace("&ate=", "&ate=9")
        for path in (changed, later, first["arquivo"][:-1], first["arquivo"].partition("&sinal")[0], "/api/mostras/arquivo?id=" + first["id"],
                     first["arquivo"].partition("sinal=")[0] + "sinal=%C3%A9", first["arquivo"].replace("&ate=", "&ate=%D9%A1")):
            self.assertEqual(bare(path), 403, path)
        self.assertEqual(bare("/api/mostras?" + first["arquivo"].partition("?")[2]), 403)  # não serve a outra rota
        key = self.server.RequestHandlerClass.signing_key
        query = dict(part.split("=") for part in shown_screen.address(key, first["id"], now=7200).partition("?")[2].split("&"))
        self.assertEqual([shown_screen.signed(key, query, now=when) for when in (7200, 14399, 14400)], [True, True, False])
        self.assertFalse(shown_screen.signed(b"outra", query, now=7200))
        shown_screen.handle(self.store, self.cfg, dict(acao="tirar", id=first["id"]))
        self.assertEqual(bare(first["arquivo"]), 404)

    def test_text_content(self):
        cases = (("a.md", "# Título\n<script>1</script>".encode()), ("b.txt", b"\xef\xbb\xbfa\xc3\xa7\xc3\xa3o"), ("c.txt", "ação".encode("cp1252")),
                 ("d.md", "ação".encode("utf-16")))
        for name, data in cases:
            self.show(files=[self.file(name, data)])
            item = self.listing()[0]
            status, response, body = self.request(item["arquivo"], X_YABook_Token="")
            self.assertEqual((status, item["tipo"], response.getheader("Content-Type"), response.getheader("X-Content-Type-Options"), response.getheader("X-YABook-Cortado")),
                             (200, "texto", "text/plain; charset=utf-8", "nosniff", None))
            self.assertIn("sandbox;", response.getheader("Content-Security-Policy"))
            self.assertEqual(body.decode(), "# Título\n<script>1</script>" if name == "a.md" else "ação")
        for data in ("ação ".encode() * 200000, "linha é\n".encode() * 100000):
            self.show(files=[self.file("grande.md", data)])
            _, response, body = self.request(self.listing()[0]["arquivo"])
            self.assertEqual(response.getheader("X-YABook-Cortado"), "1")
            self.assertLessEqual(len(body), shown_screen.MAX_TEXT)
            self.assertTrue(data.startswith(body))

    def test_text_that_is_a_secret_is_not_served(self):
        for data in (b"senha: Tigre#2031", b"ghp_" + b"a1B2" * 8, b"-----BEGIN RSA " + b"PRIVATE KEY-----\nabc\n", b"DB_PASSWORD=Tigre#2031"):
            with self.subTest(data=data[:40]):
                shown.path().unlink(missing_ok=True)
                path = self.file("notas.md", data)
                self.show(files=[path])
                self.assertEqual(self.listing(), [])
                self.assertEqual(self.content(self.items()[0]["id"])[0], 404)
        path.write_bytes("A tela pede a senha e mostra o token só uma vez.".encode())
        item, = self.listing()
        with patch.object(shown_screen, "_content_filter", lambda *_: lambda _: True):  # mudou depois da lista
            path.write_bytes(b"senha: Tigre#2031")
            self.assertEqual(self.request(item["arquivo"])[0], 404)

    def test_password_written_in_other_ways(self):
        for text in ("Senha:\n```\nTigre#2031\n```", "Senha:\n\n~~~txt\nTigre#2031\n~~~", "usuario joao\nsenha tigre", "Usuário: joao\n- senha: tigre", "A senha é tigre",
                     "a senha do painel é tigre. Guarde.", "entre com usuario joao senha tigre", "acesso: joao / Tigre#2031", "Se**nha**: Tigre#2031", "Ｓｅｎｈａ： Ｔｉｇｒｅ＃２０３１",
                     "sen\u200bha: Tigre#2031", "senha&#58; Tigre#2031"):
            with self.subTest(text=text):
                self.assertTrue(shown_screen._secret(text))
        for text in ("A senha é obrigatória.", "a senha é gerada na hora", "A senha é diferente em cada PC", "usuario joao\nsenha obrigatória", "acesso: menu / Configurações",
                     "Senha:\n```\nnpm test\n```", "usuário: leitura / escrita", "usuário e senha inválidos", "login sem senha antiga", "A senha é pedida, e o token some."):
            with self.subTest(text=text):
                self.assertFalse(shown_screen._secret(text))

    def test_password_with_a_qualifier_in_a_table_or_in_a_list(self):
        table = "| Usuário | Senha |\n|---|---|\n| joao | %s |"
        for text in ("Senha admin: Tigre#2031", "Senha root: Tigre#2031", "Senha wifi: Tigre2031", "**Senha provisória:** `Tigre#2031`", "Password (admin): Tigre#2031",
                     "Senha do banco de testes = Tigre#2031", "Senha - Tigre#2031", table % "Tigre#2031", table % "`Tigre2031`", "Usuário | Senha\n--- | ---\njoao | Tigre#2031",
                     "| Login / Senha |\n|---|\n| joao / Tigre#2031 |", "```\nusuario,senha\njoao,Tigre#2031\n```", "usuario;senha;perfil\njoao;Tigre#2031;admin",
                     "Senha admin: Senha@123", "Senha wifi: 20312031", *(table % word for word in ("Senha@123", "Senha123", "123456")),
                     "Senhas:\n- Tigre#2031", "## Senhas\n\n1. painel: Tigre#2031"):
            with self.subTest(text=text):
                self.assertTrue(shown_screen._secret(text))
                self.assertTrue(shown._voided(text))
        for text in ("Senha nova: obrigatória", "Senha mínima: 8 caracteres", "Regras da senha: veja docs/regras2.md", "Trocar a senha - parte 2", table % "obrigatória",
                     table % "8 a 64 letras", "| Campo | Senha |\n|---|---|\n| tipo | string |\n\n| Passo |\n| Tela2 |", "Senhas:\n- mínimo de 8 letras\n- usar bcrypt2",
                     "| 1 | Esqueci a senha |\n| 2 | Fase2 |".replace("| 1", "| Passo | Nome |\n|---|---|\n| 1"), "Senha com hash: argon2id", table % "nova_senha2",
                     "nome, senha e e-mail\nnovo, Tela2", "Senhas:\nO passo2 vem depois.\n- item2"):
            with self.subTest(text=text):
                self.assertFalse(shown_screen._secret(text))
        self.show(files=[self.file("usuarios-de-teste.md", (table % "Tigre#2031").encode())])
        self.assertEqual(self.listing(), [])
        self.assertEqual(self.content(self.items()[0]["id"])[0], 404)

    def test_table_in_a_page_with_a_password(self):
        page = "<table><tr><th>Usuário</th><th>Senha</th></tr>\n<tr>\n<td>joao</td>\n<td><b>%s</b></td></tr></table>"
        for text, seen in ((page % "Tigre#2031", 0), ("<p>Senha provisória: <b>Tigre#2031</b></p>", 0), (page.replace("</td>", "") % "Tigre#2031", 0),
                           ("<table><tr><td>Nome</td><td>Loja</td></tr></table>" + page % "Senha@123", 0),
                           (page % "obrigatória", 1)):
            with self.subTest(text=text):
                shown.path().unlink(missing_ok=True)
                self.show(files=[self.file("a.html", text.encode())])
                self.assertEqual(len(self.listing()), seen)

    def test_page_and_drawing_with_a_secret(self):
        blob = b"data:image/png;base64," + b"aB3d" * 2000
        bad = (("a.html", "<p>A <b>se</b>nha é Tigre#2031</p>".encode()), ("a.svg", b"<svg><text>senha:</text>\n<text>Tigre#2031</text></svg>"),
               ("a.html", b"<script>const k = 'ghp_" + b"a1B2" * 8 + b"'</script>"), ("a.html", b'<img alt="senha: Tigre#2031">'))
        for name, data in bad:
            with self.subTest(data=data[:40]):
                shown.path().unlink(missing_ok=True)
                self.show(files=[self.file(name, data)])
                self.assertEqual(self.listing(), [])
                self.assertEqual(self.content(self.items()[0]["id"])[0], 404)
        for name, data in (("b.html", b'<script>const token = lerToken1(a), senha = "x1y2z3"; </script><p>Oi</p><img src="' + blob + b'">'),
                           ("b.svg", b'<svg><image href="' + blob + b'"/><text>Passo 1</text></svg>')):
            shown.path().unlink(missing_ok=True)
            path = self.file(name, data)
            self.show(files=[path])
            item, = self.listing()
            self.assertEqual(self.request(item["arquivo"])[2], data)
            with patch.object(shown_screen, "_content_filter", lambda *_: lambda _: True):  # mudou depois da lista
                path.write_bytes(bad[1][1])
                self.assertEqual(self.request(item["arquivo"])[0], 404)

    def test_barred_item_does_not_come_back_when_the_file_is_deleted(self):
        for name, data in (("a.md", b"senha: Tigre#2031"), ("a.html", b"<p>senha: Tigre#2031</p>"), ("b.md", b"oi")):
            self.show(files=[self.file(name, data)])
        self.assertEqual(len(self.listing()), 1)
        for name in ("a.md", "a.html", "b.md"):
            (self.work / name).unlink()
        for restarted in (False, True):
            if restarted:
                shown_screen._texts.clear()
            item, = self.listing()
            self.assertEqual((Path(item["fonte"]).name, item["falha"]), ("b.md", "sumiu"))

    def test_one_bad_byte_does_not_garble_the_text(self):
        self.show(files=[self.file("a.md", "ação e reação ".encode() + b"\xff fim")])
        self.assertEqual(self.request(self.listing()[0]["arquivo"])[2].decode(), "ação e reação \ufffd fim")

    def test_checking_has_a_time_limit_and_the_rest_waits_hidden(self):
        for name in ("a.md", "b.md", "c.md"):
            self.show("[%s](%s)" % (name[0], name), path=None, cwd=self.file(name, name.encode()).parent)
        real, read = shown_screen._text, []

        def slow(path):
            read.append(path.name)
            time.sleep(0.1)
            return real(path)
        with patch.object(shown_screen, "CHECK_TIME", 0.05), patch.object(shown_screen, "_text", slow):
            for expected in (["c.md"], ["c.md", "b.md"], ["c.md", "b.md", "a.md"]):  # as mais novas primeiro
                found = shown_screen.overview(self.store, self.cfg)
                self.assertEqual([Path(item["fonte"]).name for item in found["entregas"]], expected)
                self.assertEqual(found["parcial"], len(expected) < 3)  # a tela sabe que ainda falta
            self.assertEqual(read, ["c.md", "b.md", "a.md"])
            shown_screen._texts.clear()
            self.assertEqual(self.content(self.items()[0]["id"])[0], 200)  # pedido um só, os outros não gastam o tempo dele

    def test_text_sent_again_is_the_same_item(self):
        path = self.file("a.md", b"um")
        self.show(files=[path])
        first, = self.listing()
        path.write_bytes(b"dois")
        self.show(files=[path])
        again, = self.listing()
        self.assertEqual((again["alvo"], again["id"] == first["id"]), (first["alvo"], False))
        self.assertEqual(self.request(again["arquivo"])[2], b"dois")
        path.unlink()
        self.assertEqual([self.listing()[0][key] for key in ("tipo", "falha", "arquivo")], ["texto", "sumiu", None])

    def test_text_recorded_before_this_type(self):
        path = self.file("a.md")
        self.show(files=[path])
        with shown.lock() as target:
            shown.append(target, [dict(self.items()[0], tipo="link")])
        self.assertEqual(self.listing()[0]["tipo"], "texto")

    def test_type_that_the_map_does_not_open(self):
        self.show(files=[self.file("chave.pem", b"segredo")])
        item = self.listing()[0]
        self.assertEqual((item["tipo"], item["arquivo"]), ("link", None))
        status, _, data = self.content(item["id"])
        self.assertEqual((status, b"segredo" in data), (400, False))

    def test_link_that_takes_the_place_of_the_file_is_refused(self):
        self.file("fora/a.html", b"segredo")
        path = self.file("dentro/a.html")
        self.show("[tela](dentro/a.html)")
        ident = self.listing()[0]["id"]
        path.unlink()
        path.parent.rmdir()
        try:
            if os.name == "nt":  # a junção não pede administrador
                subprocess.run(["cmd", "/c", "mklink", "/J", str(path.parent), str(self.work / "fora")], check=True, capture_output=True)
            else:
                path.parent.symlink_to(self.work / "fora", target_is_directory=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("sem permissão para criar o atalho")
        self.assertEqual(path.read_bytes(), b"segredo")
        self.assertEqual(self.listing()[0]["falha"], "sumiu")
        status, _, data = self.content(ident)
        self.assertEqual((status, b"segredo" in data), (404, False))

    def test_recorded_link_uses_the_type_of_the_real_file(self):
        self.file("chave.pem", b"segredo")
        try:
            (self.work / "foto.png").symlink_to(self.work / "chave.pem")
        except OSError:
            self.skipTest("sem permissão para criar o atalho")
        self.assertEqual(self.show("[Foto](foto.png)"), 0)

    def test_agent_page_is_isolated(self):
        self.file("a.html", b"<script>1</script>")
        self.file("b.svg", b"<svg/>")
        self.show("[tela](a.html) [desenho](b.svg)")
        policies = {}
        for item in self.listing():
            _, response, _ = self.content(item["id"])
            policies[item["tipo"]] = response.getheader("Content-Security-Policy")
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(response.getheader("Cross-Origin-Resource-Policy"), "same-origin")
            self.assertNotIn(self.token, str(response.getheaders()))
        for policy in policies.values():
            self.assertTrue(policy.startswith("sandbox"))
            self.assertIn("default-src 'none'", policy)
            self.assertIn("frame-ancestors 'self'", policy)
            for open_door in ("allow-same-origin", "allow-top-navigation", "allow-popups", "connect-src", "http"):
                self.assertNotIn(open_door, policy)
        self.assertNotIn("allow-scripts", policies["desenho"])

    def test_a_page_that_reloads_its_own_address_gets_the_way_out_and_no_content(self):
        self.file("a.html").write_text("<p>segredo da horta", "utf-8")
        self.show("[tela](a.html)")
        address = "/api/mostras/arquivo?" + self.listing()[0]["arquivo"].partition("?")[2]
        for path in (address, "/api/mostras/arquivo?x"):  # endereço assinado ou não, a resposta é a mesma
            status, response, data = self.request(path, **{"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})
            self.assertEqual((status, data), (403, b'<script>location.replace("https://tasks.invalid/")</script>'))
            self.assertEqual(response.getheader("Content-Security-Policy"), "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'")
        status, _, data = self.request(address, **{"Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual((status, b"segredo" in data), (403, False))

    def test_the_tasks_opens_inside_a_frame_of_the_extension(self):
        for path in ("/", "/?projeto=loja"):  # a aba do VS Code (#1229) é um quadro numa página de outra origem
            status, _, data = self.request(path, **{"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})
            self.assertEqual((status, b"YABook Tasks" in data), (200, True))

    def test_missing_file_and_page_down(self):
        self.file("a.html").touch()
        with socket.socket() as busy, socket.socket() as closed:
            busy.bind(("127.0.0.1", 0)), busy.listen()
            closed.bind(("127.0.0.1", 0))
            up, down = busy.getsockname()[1], closed.getsockname()[1]
            self.show("[tela](a.html) http://localhost:%d/a http://localhost:%d/b http://127.0.0.1:%d/c" % (up, up, down))
            (self.work / "a.html").unlink()
            found = {item["fonte"].rsplit("/", 1)[-1].rsplit("\\", 1)[-1]: item["falha"] for item in self.listing()}
            with patch.object(shown_screen.socket, "create_connection", wraps=socket.create_connection) as probe:
                shown_screen.overview(self.store, self.cfg)
        self.assertEqual(found, {"a.html": "sumiu", "a": None, "b": None, "c": "fora-do-ar"})
        self.assertEqual(sorted(call.args[0] for call in probe.call_args_list), sorted((host, port) for port in (up, down) for host in ("127.0.0.1", "::1")))
        self.assertTrue(all(call.kwargs["timeout"] == 0.3 for call in probe.call_args_list))

    def test_this_boards_own_port_is_out(self):
        self.show("http://localhost:%d/" % self.port)
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(self.listing(), [])

    def test_state_gains_nothing(self):
        before = set(json.loads(self.request("/api/estado")[2]))
        self.file("a.html")
        self.show("[Tela única](a.html)")
        after = self.request("/api/estado")[2].decode()
        self.assertEqual(set(json.loads(after)), before)
        self.assertNotIn("Tela única", after)


class HiddenTest(ScreenTest):
    """`tasks.documentos_ocultos` vale em qualquer PC, inclusive no do trabalho."""

    def setUp(self):
        super().setUp()
        self.cfg.update(machine="trabalho", documentos_ocultos=["Loja Quitandex"])

    def test_title_path_link_chat_and_card(self):
        tasks = Tasks(self.store, dict(machine="trabalho"))
        tasks.add("issue", "Vitrine da loja quitandex", nivel="epico")
        parent = next(task["data"]["id"] for task in self.store.view())
        tasks.add("issue", "Trocar a cor", pai=parent)
        child = next(task["data"]["id"] for task in self.store.view() if task["data"]["id"] != parent)
        self.file("a.html"), self.file("loja_quitandex.html"), self.file("LojaQuitandex/b.html")
        cases = (("[Tela da Lojá Quitandex](a.html)", {}), ("[t](loja_quitandex.html)", {}), ("[t](LojaQuitandex/b.html)", {}),
                 ("[t](http://localhost:4100/loja%20quitandex)", {}), ("[t](a.html)", dict(title="Loja-Quitandex")),
                 ("[t](a.html)", dict(card=parent)), ("[t](a.html)", dict(card=child)))
        for message, extra in cases:
            with self.subTest(message=message, extra=extra):
                shown.path().unlink(missing_ok=True)
                self.assertEqual(self.show(message, **extra), 1)
                self.assertEqual(self.listing(), [])
                ident = self.items()[0]["id"]
                signed = shown_screen.address(self.server.RequestHandlerClass.signing_key, ident)
                self.assertEqual(self.request(signed, X_YABook_Token="")[0], 404)
                self.assertEqual(self.request("/api/mostras", dict(acao="visto", id=ident))[0], 400)
        shown.path().unlink()
        self.show("[Tela da loja](a.html)")
        self.assertEqual(len(self.listing()), 1)

    def test_term_in_the_text(self):
        for data in ("Sobre a lojá quitandex.".encode(), b"loja_quitandex", b"loja\nquitandex", "loja quitandex".encode("utf-16"),
                     "Loja Quitan\u200bdex".encode(), "loja quitandex, ação".encode("cp1252"), "**lo**ja quitan`dex`".encode(),
                     b"loja&nbsp;quitandex", b"loja quitan&shy;dex", b"lo[ja](https://example.com) quitandex", "ｌｏｊａ　ｑｕｉｔａｎｄｅｘ".encode(),
                     "ação: lója quitan".encode() + b"\xffdex", b"a" * (shown_screen.MAX_TEXT - 7) + b" loja quitandex e mais",
                     b"linha\n" * (shown_screen.MAX_TEXT // 6 - 1) + b"a: loja\nquitandex e mais\n" * 3):
            with self.subTest(data=data[:40]):
                shown.path().unlink(missing_ok=True)
                path = self.file("a.md", data)
                self.assertEqual(self.show("[nota](a.md)"), 1)
                self.assertEqual(self.listing(), [])
                self.assertEqual(self.content(self.items()[0]["id"])[0], 404)
        self.cfg["documentos_ocultos"] = ["Central"]
        for text in ("Loja &central", "Loja &amp;central", "Cen\u2061tral", "Cen\x01tral", "Cen\U000e0041tral", "Cen\ufe0ftral", "Cen\U000e0101tral", "Cen\u061ctral", "Cen\u202etral"):
            with self.subTest(text=text):
                path.write_bytes(text.encode())
                self.assertEqual(self.listing(), [])
        path.write_bytes(b"Nada")
        item, = self.listing()
        self.cfg["documentos_ocultos"] = ["nada"]
        self.assertEqual(self.listing(), [])
        self.cfg["documentos_ocultos"] = ["Loja Quitandex"]
        with patch.object(shown_screen, "_content_filter", lambda *_: lambda _: True):  # mudou depois da lista
            path.write_bytes(b"loja quitandex")
            self.assertEqual(self.request(item["arquivo"])[0], 404)

    def test_term_in_a_page_and_in_a_drawing(self):
        for name, data in (("a.html", "<p>A lo<b>ja</b> quitandex</p>"), ("a.html", "<script>let dono = 'loja quitandex'</script>"), ("a.html", "<!-- loja quitandex -->"),
                           ("a.svg", "<svg><text><tspan>loja</tspan><tspan>quitandex</tspan></text></svg>"), ("a.svg", "<svg><title>Loja Quitandex</title></svg>")):
            with self.subTest(data=data):
                shown.path().unlink(missing_ok=True)
                self.show(files=[self.file(name, data.encode())])
                self.assertEqual(self.listing(), [])
                self.assertEqual(self.content(self.items()[0]["id"])[0], 404)

    def test_invalid_setting_is_ignored_like_in_the_documents_screen(self):
        self.show("[nota](%s)" % self.file("a.md").name, title="senha: Tigre#2031")  # o nome do chat foi anulado
        for value in (True, 5, "nota", dict(a=1), [5, None, " "], []):
            with self.subTest(value=value):
                self.cfg["documentos_ocultos"] = value
                self.assertEqual(len(self.listing()), 1)

    def test_demand_and_project_of_the_card(self):
        self.cfg["documentos_ocultos"] = ["Quitandex", "2468"]
        tasks = Tasks(self.store, dict(machine="trabalho"))
        tasks.add("issue", "Vitrine", nivel="epico", demanda="2468")
        parent = self.store.view()[0]["data"]["id"]
        tasks.add("issue", "Trocar a cor", projeto="quitandex")
        other = next(task["data"]["id"] for task in self.store.view() if task["data"]["id"] != parent)
        tasks.add("issue", "Trocar a letra", pai=parent)
        child = next(task["data"]["id"] for task in self.store.view() if task["data"]["id"] not in (parent, other))
        self.file("a.html")
        for card in (parent, other, child):
            shown.path().unlink(missing_ok=True)
            self.assertEqual(self.show("[t](a.html)", card=card), 1)
            self.assertEqual(self.listing(), [])

    def test_open_address_follows_the_front_name_of_today(self):
        self.file("a.html")
        self.show("[tela](a.html)")
        with shown.lock() as target:
            shown.append(target, [dict(self.items()[0], referencia="$7@casa")])
        address = self.listing()[0]["arquivo"]
        self.assertEqual(self.request(address, X_YABook_Token="")[0], 200)
        with patch("tasks_runtime.fronts.identities", lambda _: ({"$7@casa": dict(nome="Loja Quitandex", cor="azul")}, {})):
            self.assertEqual(self.listing(), [])
            self.assertEqual(self.request(address, X_YABook_Token="")[0], 404)

    def test_without_the_part_that_compares_nothing_appears(self):
        self.file("a.html")
        self.show("[tela](a.html)")
        with patch.dict(sys.modules, {"tasks_runtime.docs_screen": None}):
            self.assertEqual(self.listing(), [])


class CompanyTest(ScreenTest):
    """Fora do PC do trabalho, o que é da empresa não sai na lista, no arquivo nem na marca."""

    def setUp(self):
        super().setUp()
        self.terms = self.base / "termos.txt"
        self.terms.write_text("Quitandex\n", encoding="utf-8")
        self.store.terms = ["Quitandex"]
        self.cfg["terms"] = str(self.terms)

    def hidden(self):
        found = self.listing()
        for item in self.items():
            self.assertEqual(self.content(item["id"])[0], 404)
            self.assertEqual(self.request("/api/mostras", dict(acao="visto", id=item["id"]))[0], 400)
        return found == []

    def test_link_title_path_folder_and_chat(self):
        self.file("a.html"), self.file("quitandex_tela.html"), self.file("QuitandexNova/b.html")
        company = self.base / "Quitandex-yabook"
        company.mkdir()
        cases = (("[Tela da Quitandex](a.html)", {}), ("[tela](quitandex_tela.html)", {}), ("[tela](QuitandexNova/b.html)", {}),
                 ("[tela](http://localhost:4100/quitandex/x)", {}), ("[tela](http://localhost:4100/?c=%51uitandex)", {}),
                 ("[tela](%s)" % (self.work / "a.html").as_posix().replace(" ", "%20"), dict(cwd=company)), ("[tela](a.html)", dict(title="Chat da Quitandex")))
        for message, extra in cases:
            with self.subTest(message=message, extra=extra):
                shown.path().unlink(missing_ok=True)
                self.assertEqual(self.show(message, **extra), 1)
                self.assertTrue(self.hidden())

    def test_term_in_the_text(self):
        for data in (b"Plano da Quitandex", b"src/quitandex_novo.py", b"QuitandexNova"):
            with self.subTest(data=data[:40]):
                shown.path().unlink(missing_ok=True)
                self.file("a.txt", data)
                self.assertEqual(self.show("[nota](a.txt)"), 1)
                self.assertTrue(self.hidden())
        self.cfg["machine"] = "trabalho"
        self.assertEqual(len(self.listing()), 1)

    def test_term_with_accent(self):
        self.terms.write_text("Cação Azul\n", encoding="utf-8")
        self.store.terms = ["Cação Azul"]
        for text in ("Cação Azul", "Cac\u0327a\u0303o Azul", "cacao azul", "CAÇÃO\nAZUL", "ca**ção** azul", "cacao-azul"):
            for name, message in (("a.txt", "[nota](a.txt)"), ("b.txt", "[%s](b.txt)" % " ".join(text.split()))):
                with self.subTest(text=text, name=name):
                    shown.path().unlink(missing_ok=True)
                    self.file(name, text.encode() if name == "a.txt" else b"nada")
                    self.assertEqual(self.show(message), 1)
                    self.assertTrue(self.hidden())

    def test_card(self):
        tasks = Tasks(self.store, dict(machine="trabalho"))
        tasks.add("projeto", "Obra", projeto="9753")
        tasks.add("issue", "Pessoal", pessoal=True)
        cards = {task["data"]["titulo"]: task["data"]["id"] for task in self.store.view()}
        self.file("a.html")
        for card, visible in ((cards["Obra"], False), ("card-que-sumiu", False), (cards["Pessoal"], True), (None, True)):
            with self.subTest(card=card):
                shown.path().unlink(missing_ok=True)
                self.show("[tela](a.html)", card=card)
                self.assertEqual(len(self.listing()) == 1, visible)

    def test_in_doubt_nothing_appears(self):
        self.file("a.html")
        elsewhere = self.base / "outro-projeto"
        elsewhere.mkdir()
        self.show("[tela](%s)" % (self.work / "a.html").as_posix().replace(" ", "%20"), cwd=elsewhere)
        self.assertTrue(self.hidden())  # chat sem card, fora da pasta do YABook
        shown.path().unlink()
        self.show("[tela](a.html)")
        self.assertEqual(len(self.listing()), 1)
        self.terms.unlink()
        self.store.terms = None
        status, _, data = self.request("/api/mostras")  # a lista de termos não pôde ser lida: sai o motivo, e não um Mapa vazio
        self.assertEqual((status, "não pôde ser lida" in json.loads(data)["error"]), (400, True))
        for item in self.items():
            self.assertEqual(self.content(item["id"])[0], 404)

    def test_work_machine_shows_everything(self):
        self.cfg["machine"] = "trabalho"
        self.file("quitandex.html")
        self.show("[Quitandex](quitandex.html)")
        self.assertEqual(len(self.listing()), 1)


class ProjectTest(Base):
    def test_yabook_is_not_a_company_project(self):
        tasks = Tasks(self.store, self.cfg)
        for name in ("YABook", " ya-book "):
            with self.assertRaisesRegex(ValueError, "código de projeto da empresa"):
                tasks.add("issue", "Trocar a cor", projeto=name)
        tasks.add("issue", "Trocar a cor", projeto="2468")
        card = self.store.view()[0]
        change = lambda **fields: editing.save(self.store, self.cfg, dict(tarefas=[dict(id=card["data"]["id"], revision=card["revision"], campos=fields)]))
        with self.assertRaisesRegex(ValueError, "código de projeto da empresa"):
            change(projeto="yabook")
        for name in ("YABook", " ya-book "):
            with self.assertRaisesRegex(ValueError, "número da demanda da empresa"):
                tasks.add("issue", "Trocar a letra", demanda=name)
            with self.assertRaisesRegex(ValueError, "número da demanda da empresa"):
                change(demanda=name)
        path = self.store.path(card["data"]["id"])  # gravado antes da regra: o resto do card continua editável
        path.write_text(path.read_text(encoding="utf-8").replace("2468", "YABook"), encoding="utf-8")
        card = self.store.get(card["data"]["id"])
        change(proximo_passo="Pintar")
        self.assertEqual(self.store.get(card["data"]["id"])["data"]["proximo_passo"], "Pintar")


class MeasureTest(unittest.TestCase):
    def test_drawing(self):
        cases = {b'<svg width="960" viewBox="0 0 480 300"><text font-size="10"/></svg>': (960, 600, 20.0),
                 b'<svg width="100%" viewBox="0 0 480 300"><text font-size="1.2em"/></svg>': (480, 300, None),
                 b'<svg viewBox="0 0 480 300"><g transform="scale(2)"><text font-size="10"/></g></svg>': (480, 300, None),
                 b'<svg viewBox="0 0 480 300"><text>a</text></svg>': (480, 300, None),
                 b"<svg></svg>": (None, None, None), b"nada": (None, None, None)}
        for data, expected in cases.items():
            self.assertEqual(shown_screen._svg(data), expected)

    def test_picture(self):
        jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + struct.pack(">HH", 300, 400) + b"\0" * 9
        webp = b"RIFF\0\0\0\0WEBPVP8X" + b"\0" * 8 + (799).to_bytes(3, "little") + (599).to_bytes(3, "little")
        for data, expected in ((PNG, (640, 360)), (b"GIF89a" + struct.pack("<HH", 20, 10), (20, 10)), (jpeg, (400, 300)), (webp, (800, 600)),
                               (b"\xff\xd8\xff", (None, None)), (b"", (None, None))):
            self.assertEqual(shown_screen._picture(data), expected)


if __name__ == "__main__":
    unittest.main()
