"""Conferência dos commits do Docs (#1012), sem Git: só o texto de um commit e o conteúdo dos arquivos."""
import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import docs_guard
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


if __name__ == "__main__":
    unittest.main()
