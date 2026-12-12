"""Make the pilot modules importable from the tests, and give the tests one shared fake model."""
import sys
from pathlib import Path

PILOT = Path(__file__).resolve().parent.parent
if str(PILOT) not in sys.path:
    sys.path.insert(0, str(PILOT))
