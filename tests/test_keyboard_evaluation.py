"""The UI fixture must dispatch events received while waiting for a read."""
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.evaluate_keyboard_confirmation import text_windows


class KeyboardEvaluationTests(unittest.TestCase):
    def test_read_drains_input_queued_after_previous_update(self):
        fields = [Mock(), Mock()]
        values = ["Maple 17", "untouched"]
        fields[0].get.side_effect = lambda *_: values[0]
        fields[1].get.side_effect = lambda *_: values[1]
        root = Mock()
        pending = []

        def dispatch():
            while pending:
                pending.pop(0)()

        def commands():
            pending.append(lambda: values.__setitem__(0, "Maple 1"))
            yield "read"
            yield "close"

        root.update.side_effect = dispatch
        pipe = Mock()
        pipe.poll.return_value = True
        pipe.recv.side_effect = commands()
        tk = SimpleNamespace(Tk=lambda: root, Toplevel=Mock(), Text=Mock(side_effect=fields))
        with patch.dict(sys.modules, tkinter=tk):
            text_windows(pipe)
        self.assertEqual(pipe.send.call_args.args[0], ["Maple 1", "untouched"])
        root.destroy.assert_called_once()
        pipe.close.assert_called_once()
