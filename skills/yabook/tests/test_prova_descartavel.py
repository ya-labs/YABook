import unittest


class ProvaDescartavel(unittest.TestCase):
    def test_quebrado_de_proposito(self):
        self.fail("Prova da suite obrigatoria; este PR nunca deve entrar")
