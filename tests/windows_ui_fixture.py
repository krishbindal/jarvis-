"""Small recording implementation of the Windows control interface."""
from unittest.mock import Mock


class Control:
    IsPassword = False
    IsOffscreen = False
    IsEnabled = True
    NativeWindowHandle = 23
    ProcessId = 42
    ControlTypeName = "ButtonControl"
    sibling = None

    def __init__(self, name, *children, control_id="", runtime_id=1):
        self.Name = name
        self.AutomationId = control_id
        self.runtime_id = runtime_id
        self.first = children[0] if children else None
        for left, right in zip(children, children[1:]):
            left.sibling = right
        self.pattern = Mock()
        self.pattern.Invoke.return_value = True

    def GetRuntimeId(self):
        return [42, self.runtime_id]

    def GetPattern(self, pattern_id):
        assert pattern_id == 10000
        return self.pattern

    def GetFirstChildControl(self):
        return self.first

    def GetNextSiblingControl(self):
        return self.sibling
