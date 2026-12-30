import unittest


class BrokenOnPurposeTest(unittest.TestCase):
    def test_broken_on_purpose(self):
        self.fail("quebrado de propósito, para provar que a suíte dividida reprova (#1268)")
