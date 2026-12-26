import sys, unittest, traceback, collections
import os; sys.path.insert(0, os.getcwd())
from autorag.tests import test_app8b_repairs as t
orig = t.SameRightsReads._reads
def logged(self, q):
    seen = collections.Counter()
    check = self.gate.check
    def c(*a, **k):
        st = [f"{f.name}:{f.lineno}" for f in traceback.extract_stack()[-4:-1]]
        seen[">".join(st)] += 1
        return check(*a, **k)
    self.gate.check = c
    n = orig(self, q); self.gate.check = check
    print(q, n, sep=" | ", file=sys.stderr)
    for s, v in sorted(seen.items()): print("   ", v, s, file=sys.stderr)
    return n
t.SameRightsReads._reads = logged
m = getattr(t, "setUpModule", None); m and m()
unittest.TextTestRunner().run(t.SameRightsReads("test_waiting_word_and_unknown_word"))
