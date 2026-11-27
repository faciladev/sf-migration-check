import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from sfmc.cli import main

from .helpers import EXAMPLES


def quiet(argv):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        code = main(argv)
    return code, err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp(prefix="sfmc-cli-"))

    def test_simulate_on_example_finds_problems(self):
        code, _ = quiet(["simulate", "-m", str(EXAMPLES / "mapping.json"), "-o", str(self.out)])
        self.assertEqual(code, 1)
        self.assertTrue((self.out / "simulate.md").exists())

    def test_reports_leave_out_values_unless_asked(self):
        quiet(["simulate", "-m", str(EXAMPLES / "mapping.json"), "-o", str(self.out)])
        self.assertNotIn("jo.mensah@", (self.out / "simulate-issues.csv").read_text())
        quiet(["simulate", "-m", str(EXAMPLES / "mapping.json"), "-o", str(self.out), "--show-values"])
        self.assertIn("jo.mensah@", (self.out / "simulate-issues.csv").read_text())

    def test_reconcile_on_example(self):
        code, _ = quiet(["reconcile", "-m", str(EXAMPLES / "mapping.json"),
                         "-t", str(EXAMPLES / "target"), "-o", str(self.out)])
        self.assertEqual(code, 1)
        report = (self.out / "reconcile.md").read_text()
        self.assertIn("not explained (1):** `P-2005`", report)

    def test_bad_input_exits_2(self):
        code, err = quiet(["simulate", "-m", str(self.out / "nope.json")])
        self.assertEqual(code, 2)
        self.assertIn("no mapping file", err)


if __name__ == "__main__":
    unittest.main()
