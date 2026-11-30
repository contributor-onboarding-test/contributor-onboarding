import unittest
from contextlib import redirect_stderr
from io import StringIO

from onboarding import safe


class TestSafe(unittest.TestCase):
    def test_error_message_is_not_logged(self):
        def main():
            raise ValueError("https://api.github.com/users/someone/starred")

        stderr = StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(safe.run(main), 1)
        self.assertIn("Failed with ValueError", stderr.getvalue())
        self.assertIn("in main", stderr.getvalue())
        self.assertNotIn("someone", stderr.getvalue())

    def test_result_is_returned(self):
        self.assertEqual(safe.run(lambda: 0), 0)
