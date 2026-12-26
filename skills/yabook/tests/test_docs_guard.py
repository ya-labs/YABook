"""Conferência dos commits do Docs (#1012), sem Git: só o texto de um commit e o conteúdo dos arquivos."""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import docs_guard

NOISE = random.Random(1012).randbytes(200_000)


def as_diff(raw):
    """O que sobra dos bytes depois de o Git mostrar o diff e a saída virar texto."""
    return raw.decode("utf-8", "replace").replace("\r\n", "\n")


class DocsGuardTest(unittest.TestCase):
    def reasons(self, *files, terms=(), message="docs: prova", author="Pessoa pessoa@exemplo.net"):
        """Motivos de um commit com estes arquivos: (nome, bytes)."""
        return docs_guard._reasons(message, author, [(name, as_diff(raw)) for name, raw in files], files, docs_guard._term_patterns(terms))

    def test_term_is_not_searched_in_the_bytes_of_an_image(self):
        terms = ["acme", "banco", "caixa", "abc", "xyz", "k9"]
        self.assertTrue(any(pattern.search(as_diff(NOISE).replace("\0", "")) for pattern in docs_guard._term_patterns(terms)))
        self.assertEqual(self.reasons(("tela.png", b"\x89PNG\r\n\x1a\n" + NOISE), terms=terms), [])
        self.assertEqual(self.reasons(("foto.jpg", b"\xff\xd8\xffk9 sem byte nulo"), terms=terms), [])
        self.assertEqual(self.reasons(("tela_acme.png", NOISE), terms=terms), ["termo restrito"])
        self.assertEqual(self.reasons(("nota.txt", "Conta do Banco União".encode("utf-16")), terms=terms), ["termo restrito"])


if __name__ == "__main__":
    unittest.main()
