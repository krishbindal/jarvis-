"""Exercise local preference learning in isolation. No provider calls or tool execution."""
from pathlib import Path
import tempfile
from unittest.mock import patch

from memory.database import MemoryDB
from memory import personality


def test_learning_loop():
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "fixture.db")
        MemoryDB(path)
        with patch.object(personality, "DB_PATH", path):
            personality.learn_from_interaction("Call me Robin", "")
            personality.learn_from_interaction("I prefer short answers", "")
            assert personality.get_user_name() == "Robin"
            assert personality.get_preference("general_pref") == "short answers"
    print("Local preference learning and retrieval passed in a temporary database.")


if __name__ == "__main__":
    test_learning_loop()
