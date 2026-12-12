"""A stable external window for deterministic tests of keyboard dispatch."""
from contextlib import nullcontext
from unittest.mock import Mock, patch
from executor.keyboard_focus import PointerTarget, Window


def stable_keyboard_focus():
    focus = Mock()
    focus.current.return_value = Window(23)
    focus.at_point.return_value = PointerTarget(Window(23), 40, 60)
    focus.describe.return_value = ("Fixture", False)
    return patch("executor.agent_tools.keyboard_focus", side_effect=lambda: nullcontext(focus))


def fixture_approval(text):
    return {"Window": "Fixture (0x17)", "Text": text}
