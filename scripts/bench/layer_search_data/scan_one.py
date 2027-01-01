"""The literal scan and the core purity scan on layer_search.py alone (the whole engine has older findings)."""
from autorag.tests import test_core_purity as purity
from autorag.tests import test_literal_scan as literal

path = literal._ENGINE_DIR / "layer_search.py"  # noqa: SLF001
case = purity.TestCorePurity
case.setUpClass()
found = [f"{v.line} {v.kind} {v.detail}" for v in literal.scan_python_file(path)]
found += [str(v) for v in purity.scan_python_file_for_purity(path, case._forbidden_terms)]  # noqa: SLF001
print("layer_search.py findings:", found)
raise SystemExit(1 if found else 0)
