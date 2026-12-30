import sys
import unittest


class BrokenOnPurposeTest(unittest.TestCase):
    def test_broken_on_purpose_only_in_310(self):
        self.assertNotEqual(sys.version_info[:2], (3, 10), "quebrado de propósito, para provar a reprovação (#1268)")
