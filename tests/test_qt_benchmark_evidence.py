"""Benchmark metadata and widget outcomes must describe the measured checkout."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from scripts.ci_headless_benchmark import check_dashboard, checkout_state


class BenchmarkEvidenceTests(unittest.TestCase):
    def test_unversioned_source_has_unknown_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(checkout_state(Path(folder)), {"commit": None, "worktree_dirty": None})

    @unittest.skipUnless(shutil.which("git"), "Git is needed to create a fixture repository")
    def test_clean_modified_and_nested_directory_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def git(*args):
                return subprocess.check_output(["git", "-C", folder, *args], text=True).strip()

            git("init", "-q")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "fixture")
            head = git("rev-parse", "HEAD")
            self.assertEqual(checkout_state(root), {"commit": head, "worktree_dirty": False})
            (root / "new.py").write_text("pass")
            self.assertEqual(checkout_state(root), {"commit": head, "worktree_dirty": True})
            nested = root / "source-archive"
            nested.mkdir()
            self.assertIsNone(checkout_state(nested)["commit"])

    def test_failed_widget_checks_are_reported(self):
        window = Mock()
        window.command_input.text.return_value = "wrong value"
        window.console.toPlainText.return_value = "literal user text"
        window.status_label.text.return_value = "unchanged status"
        checks = check_dashboard(window)
        self.assertFalse(checks["command_prefill"])
        self.assertFalse(checks["literal_text_not_html"])
        self.assertFalse(checks["failure_and_success_states_checked"])
