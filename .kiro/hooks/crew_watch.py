#!/usr/bin/env python
"""Hand crash dumps to the Kiro Crew loop. Used as a Kiro hook command and as a stand-alone file watcher.

    python .kiro/hooks/crew_watch.py --once [--quiet]     process every dump the Crew was asked about, then exit
    python .kiro/hooks/crew_watch.py --watch [seconds]    keep polling jobs/failed/ (run it in a spare terminal)

A dump is "requested" when NecroSpool wrote jobs/failed/<id>.crew (Kiro Crew mode in the UI). With Crew disabled,
or backend/adapters/kiro_crew_adapter.py deleted, this script prints nothing and exits 0, so it is always safe to run.
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def main(argv: list[str]) -> int:
    try:
        from adapters.kiro_crew_adapter import KiroCrewProvider
    except Exception:  # adapter removed or broken: nothing to do
        return 0
    prov = KiroCrewProvider()
    watch = "--watch" in argv
    wait = float(argv[argv.index("--watch") + 1]) if watch and len(argv) > argv.index("--watch") + 1 else 2.0
    while True:
        for dump_id in prov.pending_ids():
            r = prov.process(dump_id)
            print(f"KIRO CREW: {dump_id} -> {r['verdict']} after {r['iterations']} iteration(s). "
                  f"Report: jobs/patched/{dump_id}_report.md", flush=True)
        if not watch:
            return 0
        time.sleep(wait)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(0)
