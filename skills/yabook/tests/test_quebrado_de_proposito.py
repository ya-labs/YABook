import os
import unittest


class BrokenOnPurposeTest(unittest.TestCase):
    def test_broken_on_purpose_only_in_the_first_attempt(self):
        self.assertNotEqual(os.environ.get("GITHUB_RUN_ATTEMPT"), "1", "quebrado de propósito, só na primeira (#1268)")
