"""The parent must trust the test process exit even after unittest printed OK."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import coverage_tests


class CoverageProcessTests(unittest.TestCase):
    def test_logs_and_exact_exit_code_survive_post_suite_failure(self):
        for code in (0, 1, -11, 3221225477):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                def finish(command, *, stdout, **_):
                    stdout.write(b"Ran 1 test\nOK\n")
                    return subprocess.CompletedProcess(command, code)

                with (
                    io.TextIOWrapper(io.BytesIO(), encoding="utf-8") as output,
                    patch.object(sys, "stdout", output),
                    patch.object(sys, "argv", ["coverage_tests", "--artifacts", folder]),
                    patch.object(coverage_tests, "checkout_state", return_value={"commit": "fixture"}),
                    patch.object(coverage_tests, "subprocess") as runner,
                ):
                    runner.run.side_effect = finish
                    self.assertEqual(coverage_tests.main(), int(code != 0))
                record, = Path(folder).glob("*/process.json")
                report = json.loads(record.read_text(encoding="utf-8"))
                self.assertEqual(report["returncode"], code)
                self.assertEqual(report["commit"], "fixture")
                self.assertIn("OK", record.with_name("tests.log").read_text())
