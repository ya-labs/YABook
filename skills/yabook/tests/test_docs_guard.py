"""Conferência dos commits do Docs (#1012), sem Git: só o texto de um commit e o conteúdo dos arquivos."""
import random
import subprocess
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import docs_guard
import yabook_pcs as pcs
from test_card_e_documento import docx, pdf

NOISE = random.Random(1012).randbytes(200_000)


def as_diff(raw):
    """O que sobra dos bytes depois de o Git mostrar o diff e a saída virar texto."""
    return raw.decode("utf-8", "replace").replace("\r\n", "\n")


class DocsGuardTest(unittest.TestCase):
    def reasons(self, *files, terms=(), message="docs: prova", author="Pessoa pessoa@exemplo.net"):
        """Motivos de um commit com estes arquivos: (nome, bytes)."""
        lines = [(name, as_diff(raw)) for name, raw in files]
        blobs = [(name, raw) for (name, raw), (_, text) in zip(files, lines) if docs_guard._opens(name, text)]
        return docs_guard._reasons(message, author, lines, blobs, docs_guard._term_patterns(terms))

    def test_term_is_not_searched_in_the_bytes_of_an_image(self):
        terms = ["acme", "banco", "caixa", "abc", "xyz", "k9"]
        self.assertTrue(any(pattern.search(as_diff(NOISE).replace("\0", "")) for pattern in docs_guard._term_patterns(terms)))
        self.assertEqual(self.reasons(("tela.png", b"\x89PNG\r\n\x1a\n" + NOISE), terms=terms), [])
        self.assertEqual(self.reasons(("foto.jpg", b"\xff\xd8\xffk9 sem byte nulo"), terms=terms), [])
        self.assertEqual(self.reasons(("tela_acme.png", NOISE), terms=terms), ["termo restrito"])
        self.assertEqual(self.reasons(("nota.txt", "Conta do Banco União".encode("utf-16")), terms=terms), ["termo restrito"])

    def test_file_that_cannot_be_read_is_held(self):
        with patch.object(docs_guard.doc_transfer, "_pdf_text", return_value=""):  # sem `pdftotext`, ou PDF só de imagem
            self.assertEqual(self.reasons(("nota.pdf", pdf("Fictex"))), ["PDF não conferido"])
        with patch.object(docs_guard.doc_transfer, "_pdf_text", return_value="Feito para a Fictex"):
            self.assertEqual(self.reasons(("nota.pdf", pdf("Fictex")), terms=["fictex"]), ["termo restrito"])
        for name in ("nota.docm", "modelo.DOTX"):  # Word com macro e modelo abrem como o `.docx`
            self.assertEqual(self.reasons((name, docx("Feito para a Fictex")), terms=["fictex"]), ["termo restrito"])
            self.assertEqual(self.reasons((name, docx("Texto comum"))), [])
        for name, raw in (("pacote.zip", docx("Fictex")), ("nota.doc", b"\xd0\xcf\x11\xe0" + NOISE), ("dados.bin", NOISE),
                          ("pequeno.7z", b"7z\xbc\xaf\x27\x1c")):
            self.assertEqual(self.reasons((name, raw)), ["arquivo não conferido"], name)
        self.assertEqual(self.reasons(("nota.docx", b"PK\x03\x04 pela metade")), ["arquivo que não deu para abrir"])

    def test_every_reason_of_the_commit_is_told(self):
        files = ("nota.md", b"senha: tigre2026\nFeito para a Fictex\n"), ("pacote.zip", NOISE), ("outro.zip", NOISE), ("a.docx", b"PK")
        self.assertEqual(self.reasons(*files, terms=["fictex"], author="Pessoa pessoa@fictex.example"), [
            "possível senha ou chave", "termo restrito", "termo restrito no autor", "arquivo que não deu para abrir", "arquivo não conferido"])

    def test_list_of_terms_can_be_required(self):
        """Em casa avisa e envia; com `exigir_termos`, no PC do trabalho, o Docs espera a lista."""
        git = lambda *args: subprocess.CompletedProcess(args, 0, "https://github.com/dono/docs.git\n", "")
        checks = dict(Checked=Mock(), _leak=Mock(return_value=""))
        with patch.multiple(pcs, **checks), patch.object(pcs.remote, "info", return_value=dict(private=True)):
            def refusal(tasks, **options):
                return pcs._refusal(dict(tasks=tasks, pcs_iguais=options), git, ".", "origin", "a..b")

            self.assertIsNone(refusal({}))
            self.assertIsNone(refusal({}, exigir_termos=False))
            code, reason = refusal({}, exigir_termos=True)
            self.assertEqual((code, reason), ("falta_termos", "falta a lista de termos restritos neste PC"))
            self.assertEqual(refusal(dict(terms="nao-existe.txt")), (code, reason))  # lista citada que sumiu, com ou sem a opção
        notice = pcs.describe(dict(repositorio="docs", codigo=code, desde="2026-12-26T10:00:00-03:00"),
                              datetime.fromisoformat("2026-12-26T10:00:00-03:00"))
        self.assertEqual(notice, "Docs com commit sem enviar: falta a lista de termos restritos neste PC")

    def test_common_sentences_about_passwords_are_sent(self):
        for text in ("A senha é pedida sempre que a pessoa entra", "O token expira em 30min, e a chave de API fica no cofre",
                     "Senha: nunca gravar no Docs", "Trocar a senha para outra mais forte até 2026-12-26", "Cada resposta usou 12000 tokens",
                     "Token: ver docs/guia-2.md e o card @925", "password = os.environ['SENHA2']", "senha: ${SENHA_BANCO}",
                     "Token: projetos/2026/guia2/pagina", "Chave de API: https://exemplo.net/v1/guia-2",
                     "O usuário informa a senha quando entra com usuário/senha", "A credencial usa SHA-256 e OAuth2, na v1.6.32",
                     "| Senha | Quem troca |\n| --- | --- |\n| banco | equipe |", "## Senha\n\nCombinada com cada equipe."):
            with self.subTest(text):
                self.assertFalse(docs_guard._secret(text))
        for text in ("senha do banco: tigre2026", "A senha para o painel é: Tigre#Azul", "DB_PASSWORD=abc123xyz", "| senha | tigre2026 |",
                     "tigre2026 é a senha do painel", "Senha\n\ntigre2026\n", "banco://root:tigre@servidor", "senha (tigre2026)",
                     "curl -H 'Authorization: Bearer abcdef0123456789'", "entra com admin/tigre", "https://exemplo.net/v1/guia?token=abc123xyz", "PIN: 4821", "chave glpat-" + "a1B2c3D4e5F6g7H8i9J0k1"):
            with self.subTest(text):
                self.assertTrue(docs_guard._secret(text))

    def test_large_text_is_checked_quickly(self):
        line = "A senha é pedida sempre que a pessoa entra, com o token do dia, e usa_nomes_longos_de_variavel no meio. "
        for text in ((line + "\n") * 10000, line * 10000, "a1" * 500000):
            started = time.perf_counter()
            self.assertFalse(docs_guard._secret(text + "\nfim"))
            self.assertLess(time.perf_counter() - started, 8)

    def test_plain_password_right_after_the_word_is_held(self):
        for text in ("senha: tigre", "password=correcthorsebattery", "**Senha:** tigre", "DB_PASSWORD=tigre", "- senha do banco: tigre.",
                     "Senha = `tigre`, usuário joao", "senha:tigre no painel"):
            with self.subTest(text):
                self.assertTrue(docs_guard._secret(text))
        for text in ("password: string", "password=None", "senha = args.senha", "password=ler_senha(campo)", "senha: {valor}", "Senha: obrigatória",
                     "Senha: cada equipe guarda a sua", "senha: senha", "Senhas: veja o cofre", "password = form[campo]"):
            with self.subTest(text):
                self.assertFalse(docs_guard._secret(text))

    def test_valid_document_and_card_numbers_are_held(self):
        for text in ("CPF 529.982.247-25", "52998224725", "Cartão 4111 1111 1111 1111", "4111111111111111"):
            with self.subTest(text):
                self.assertTrue(docs_guard._secret(text))
        for text in ("CPF 529.982.247-26", "Cartão 4111 1111 1111 1112", "111.111.111-11", "Execução 52020323836", "1766764800000"):
            with self.subTest(text):
                self.assertFalse(docs_guard._secret(text))


if __name__ == "__main__":
    unittest.main()
