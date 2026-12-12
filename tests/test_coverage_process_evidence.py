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
                    folder = Path(stdout.name).parent
                    coverage_tests.write_record(folder / "unittest.json", {"successful": True, "tests": 1})
                    coverage_tests.write_record(folder / "shutdown.json", {"threads": []})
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
                self.assertTrue(report["atexit_reached"])
                self.assertTrue(report["unittest"]["successful"])
                self.assertIn("OK", record.with_name("tests.log").read_text())

    def test_zero_exit_without_finished_suite_is_a_failure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(coverage_tests, "subprocess") as runner:
            runner.run.return_value = subprocess.CompletedProcess([], 0)
            with (
                patch.object(coverage_tests, "checkout_state", return_value={}),
                patch.object(sys, "stdout", io.StringIO()),
                patch.object(sys, "stderr", io.StringIO()),
            ):
                self.assertEqual(coverage_tests.run_coverage(Path.cwd(), folder, "test*.py", "qt"), 1)
            record, = Path(folder).glob("*/process.json")
            report = json.loads(record.read_text())
            self.assertIsNone(report["unittest"])
            self.assertFalse(report["atexit_reached"])
            self.assertEqual(report["returncode"], 0)
            self.assertEqual(Path(runner.run.call_args.kwargs["env"]["COVERAGE_FILE"]).parent, record.parent)

    def test_split_attempts_every_group_and_propagates_failure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            sys, "argv", ["coverage_tests", "--group", "split", "--artifacts", folder]
        ), patch.object(coverage_tests, "run_coverage", side_effect=[0, 1, 0, 0]) as run:
            self.assertEqual(coverage_tests.main(), 1)
            self.assertEqual(tuple(call.args[-1] for call in run.call_args_list), coverage_tests.GROUPS)

    def test_groups_are_disjoint_and_honor_filename_filter(self):
        for path in Path("tests").glob("test*.py"):
            selected = [group for group in coverage_tests.GROUPS
                        if coverage_tests.GroupLoader(group)._match_path(path.name, path, "test*.py")]
            self.assertEqual(len(selected), 1)
            self.assertFalse(coverage_tests.GroupLoader(selected[0])._match_path(path.name, path, "missing*.py"))

    def test_passing_windows_diagnostics_cannot_mask_original_failure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            sys, "argv", ["coverage_tests", "--artifacts", folder]
        ), patch.object(sys, "platform", "win32"), patch.object(
            coverage_tests, "run_coverage", side_effect=[1, 0, 0, 0, 0]
        ) as run:
            self.assertEqual(coverage_tests.main(), 1)
            self.assertEqual(tuple(call.args[-1] for call in run.call_args_list), ("all", *coverage_tests.GROUPS))
