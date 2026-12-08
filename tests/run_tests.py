"""Run the EZProp smoke and regression tests from a development environment."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
raise SystemExit(not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful())
