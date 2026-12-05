import os
import sys
import logging
from pathlib import Path
import unittest

# Add project root to path
sys.path.append(os.getcwd())

from brain.ai_engine import interpret_command
from config import MODEL_NAME, GROQ_API_KEY, GEMINI_API_KEY

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("VERIFY")

def test_ai_fallback():
    print("\n--- [AI FALLBACK TEST] ---")
    print(f"Current Model: {MODEL_NAME}")
    print(f"Groq API Key set: {'Yes' if GROQ_API_KEY else 'No'}")
    print(f"Gemini API Key set: {'Yes' if GEMINI_API_KEY else 'No'}")
    
    test_input = "Open calculator and then tell me what time it is."
    print(f"Testing input: '{test_input}'")
    
    try:
        # This will hit Groq first, then Gemini if Groq fails/is rate limited
        result = interpret_command(test_input)
        print("\n[RESULT]")
        print(f"Action: {result.get('action')}")
        print(f"Message: {result.get('message')}")
        if "steps" in result:
            print("Steps:")
            for s in result['steps']:
                print(f"  - {s}")
        return bool(result.get("steps"))
    except Exception as e:
        print(f"AI Interpretation failed: {e}")
        return False

def test_vision_logic():
    tests_dir = Path(__file__).resolve().parents[1] / "tests"
    suite = unittest.defaultTestLoader.discover(str(tests_dir), pattern="test_screen_observations.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.testsRun > 0 and result.wasSuccessful()


if __name__ == "__main__":
    ai_ok = test_ai_fallback()
    vis_ok = test_vision_logic()
    
    print("\n--- [FINAL VERDICT] ---")
    if ai_ok and vis_ok:
        print("Interpreter smoke check and synthetic screen tests passed.")
    else:
        print("Verification encountered issues.")
        sys.exit(1)
