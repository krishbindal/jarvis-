"""Run the isolated MCP echo roundtrip and propagate its exit status."""
from pathlib import Path
import sys
import unittest

from core.mcp_hub import _MCP_AVAILABLE


def main() -> int:
    if not _MCP_AVAILABLE:
        print("Install requirements-mcp.txt to run the MCP verification.", file=sys.stderr)
        return 1
    suite = unittest.defaultTestLoader.discover(
        str(Path(__file__).resolve().parent / "tests"), pattern="test_mcp_hub.py"
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.testsRun and result.wasSuccessful() and not result.skipped else 1


if __name__ == "__main__":
    raise SystemExit(main())
