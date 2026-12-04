#!/usr/bin/env python
"""Kiro Stop hook: do not let the agent finish while a Crew-requested job still fails verification.

For every jobs/failed/<id>.crew marker this re-runs jobs/patched/<id>.<ext> in the simulator. If any job is not
yet clean (RC=0), it prints {"decision": "block", "reason": ...} so Kiro starts another turn. Each dump is
blocked at most MAX_BLOCKS times, so the loop ends even if a bug cannot be fixed. With no Crew requests (or the
adapter deleted) it prints nothing and exits 0.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
MAX_BLOCKS = 3


def main() -> int:
    try:
        from adapters.kiro_crew_adapter import KiroCrewProvider
    except Exception:
        return 0
    prov = KiroCrewProvider()
    failing, escalate = [], []
    for marker in sorted(prov.failed_dir.glob("*.crew")):
        dump_id = marker.stem
        try:
            p = prov.poll(dump_id)
        except FileNotFoundError:
            continue
        if p["verified"] or (p["report"] and "NO CHANGE NEEDED" in p["report"]):
            continue
        counter = prov.patched_dir / f"{dump_id}.stop_blocks"
        n = int(counter.read_text() or 0) if counter.exists() else 0
        if n >= MAX_BLOCKS:
            escalate.append(dump_id)
            continue
        counter.write_text(str(n + 1))
        state = "no patch yet" if p["patched"] is None else "the patch still fails in the simulator"
        failing.append(f"{dump_id}: {state}")
    if failing:
        reason = ("Crash dumps without a verified fix (job must end RC=0): " + "; ".join(failing) +
                  ". Follow .kiro/steering/crew-mainframe-ops.md: diagnose jobs/failed/<id>.json, write jobs/patched/<id>.<ext> "
                  "and jobs/patched/<id>_report.md, verify, and retry (max 3 iterations). "
                  "Or run: python .kiro/hooks/crew_watch.py --once")
        print(json.dumps({"decision": "block", "reason": reason}))
    elif escalate:
        print("Crew gave up on: " + ", ".join(escalate) + ". Escalate these to a human.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
