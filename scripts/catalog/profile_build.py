"""Where the seconds of one Build go: python scripts/catalog/profile_build.py <database>"""
import cProfile, pstats, sys, time

import prove
import world as w

db = prove.database(sys.argv[1])
profile = cProfile.Profile()
started = time.monotonic()
profile.enable()
w.start(db)
profile.disable()
print("build seconds under profile", round(time.monotonic() - started, 1))
stats = pstats.Stats(profile)
stats.sort_stats("cumulative").print_stats("autorag", 45)
stats.sort_stats("tottime").print_stats(25)
stats.print_callers("fetch|execute")
