"""Offline fallback for the fixture-free test suite; normal command is pytest."""
import importlib.util
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
passed = failed = 0
for path in sorted((ROOT / "tests").glob("test_*.py")):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in sorted(dir(module)):
        if name.startswith("test_"):
            try:
                getattr(module, name)()
                print("PASS", path.name, name)
                passed += 1
            except Exception:
                traceback.print_exc()
                print("FAIL", path.name, name)
                failed += 1
print(f"{passed} passed, {failed} failed")
raise SystemExit(bool(failed))
