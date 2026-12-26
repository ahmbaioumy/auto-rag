"""Where the seconds of one Build go, sampled (no slowdown): python scripts/catalog/profile_build.py <database>"""
import collections, sys, threading, time

import prove
import world as w

db = prove.database(sys.argv[1])
main = threading.main_thread().ident
inclusive, leaf, stacks = collections.Counter(), collections.Counter(), collections.Counter()
done = threading.Event()
STEP = 0.05


def sample():
    while not done.wait(STEP):
        frame = sys._current_frames().get(main)
        names = []
        while frame is not None:
            path = frame.f_code.co_filename.replace("\\", "/")
            names.append(f"{path.rsplit('/', 1)[-1]}:{frame.f_code.co_name}")
            frame = frame.f_back
        inclusive.update(set(names))
        leaf[" < ".join(names[:4])] += 1


thread = threading.Thread(target=sample, daemon=True)
thread.start()
started = time.monotonic()
w.start(db)
seconds = time.monotonic() - started
done.set()
thread.join()
total = max(sum(leaf.values()), 1)
print("build seconds", round(seconds, 1))
for name, n in inclusive.most_common(70):
    print(f"IN {n / total * seconds:7.1f} {name}")
for name, n in leaf.most_common(30):
    print(f"LEAF {n / total * seconds:7.1f} {name}")
