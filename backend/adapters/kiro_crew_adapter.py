"""Mode B: Kiro Crew adapter. The ONLY module that knows about Kiro Crew.

Protocol (plain files, so any agent can take part):
  1. NecroSpool writes the crash dump  jobs/failed/<job_id>.json  (+ .txt) and a marker  jobs/failed/<job_id>.crew.
  2. The Kiro Crew agent reads the dump and writes, into jobs/patched/:
        <job_id>.md        markdown diagnosis report (optional)
        <job_id>.<ext>     full patched source (asm, hlasm, jcl, cbl, pli, rexx, clist, c)
  3. This adapter polls jobs/patched/, re-runs the patch in the offline sandbox to verify it, and returns it.

Delete this file, or leave ENABLE_KIRO_CREW unset, and the rest of the app runs in Offline mode.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app import dumps, repair_engine
from app.langs import EXT
from app.offline import dump_lang, explain_source
from app.providers import RepairProvider


class KiroCrewProvider(RepairProvider):
    name = "crew"

    def __init__(self, jobs_dir: str | Path | None = None):
        self._jobs = Path(jobs_dir) if jobs_dir else None

    # ---- spool locations
    @property
    def root(self) -> Path:
        return self._jobs or dumps.jobs_dir()

    @property
    def failed_dir(self) -> Path:
        d = self.root / "failed"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def patched_dir(self) -> Path:
        d = self.root / "patched"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- spooling and polling
    def submit(self, dump: dict) -> Path:
        """Make sure the dump is in jobs/failed/ and leave a request marker for the agent."""
        body = self.failed_dir / f"{dump['id']}.json"
        if not body.exists():
            body.write_text(json.dumps(dump, indent=2), encoding="utf-8")
        marker = self.failed_dir / f"{dump['id']}.crew"
        if not marker.exists():
            marker.write_text(json.dumps({"id": dump["id"], "lang": dump_lang(dump), "ext": EXT[dump_lang(dump)],
                                          "requested": datetime.now(timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")
        return body

    def poll(self, dump_id: str) -> dict:
        if not dumps.ID_RE.match(dump_id):
            raise FileNotFoundError(dump_id)
        dump = dumps.read_dump(dump_id)
        lang = dump_lang(dump)
        report, patched = self.patched_dir / f"{dump_id}.md", self.patched_dir / f"{dump_id}.{EXT[lang]}"
        original = dump.get("jcl") if lang == "jcl" else dump.get("source", "")
        out = {"status": "ready" if patched.is_file() or report.is_file() else "pending", "provider": "crew", "lang": lang,
               "report": report.read_text(encoding="utf-8") if report.is_file() else None,
               "patched": patched.read_text(encoding="utf-8") if patched.is_file() else None, "diff": "", "verified": False}
        if out["patched"] is not None:
            out["diff"] = repair_engine.unified_diff(original or "", out["patched"], f"source.{EXT[lang]}")
            out["verified"] = repair_engine.verify(lang, out["patched"])
        return out

    # ---- RepairProvider
    def explain(self, dump: dict) -> dict:
        self.submit(dump)
        p = self.poll(dump["id"])
        lang = dump_lang(dump)
        if p["report"]:
            analysis = {"title": "KIRO CREW REPORT", "lines": p["report"].splitlines()[:60], "fix": ""}
        else:
            analysis = {"title": "WAITING FOR KIRO CREW", "lines": [f"Dump spooled to jobs/failed/{dump['id']}.json.",
                        f"Waiting for jobs/patched/{dump['id']}.md"], "fix": "Switch to Offline mode for an instant analysis."}
        src = dump.get("jcl") if lang == "jcl" else dump.get("source", "")
        return {"mode": "crew", "provider": "crew", "analysis": analysis, "status": p["status"], "report": p["report"],
                "stack_trace": dump.get("stack_trace", []), "line_notes": explain_source(lang, src or "")}

    def repair(self, dump: dict) -> dict:
        lang = dump_lang(dump)
        self.submit(dump)
        p = self.poll(dump["id"])
        stamp = datetime.now().strftime("%H:%M:%S")
        log = [{"ts": stamp, "agent": "KIRO CREW", "level": "INFO",
                "msg": f"Dump spooled: jobs/failed/{dump['id']}.json"}]
        if p["patched"] is None:
            log.append({"ts": stamp, "agent": "KIRO CREW", "level": "WARN",
                        "msg": f"Waiting for jobs/patched/{dump['id']}.{EXT[lang]}. Poll again, or switch to Offline mode."})
        else:
            log.append({"ts": stamp, "agent": "KIRO CREW", "level": "OK", "msg": "Patch received from the crew."})
            log.append({"ts": stamp, "agent": "VERIFIER", "level": "OK" if p["verified"] else "WARN",
                        "msg": "Sandbox re-run is clean." if p["verified"] else "Sandbox re-run still fails: review before applying."})
        verdict = "PENDING" if p["patched"] is None else ("VERIFIED" if p["verified"] else "UNVERIFIED")
        return {"dump_id": dump["id"], "target": lang, "lang": lang, "mode": "crew", "provider": "crew",
                "pending": p["patched"] is None, "verified": p["verified"], "verdict": verdict, "patched": p["patched"],
                "diff": p["diff"], "report": p["report"], "log": log, "files": {}}


def create_provider() -> RepairProvider:
    return KiroCrewProvider()


def simulate_crew(dump_id: str, jobs_dir: str | Path | None = None) -> dict:
    """Demo/test stand-in for the real agent: uses the offline engine to write the same files a crew would."""
    prov = KiroCrewProvider(jobs_dir)
    dump = dumps.read_dump(dump_id)
    res = repair_engine.repair_dump(dump)
    lang = dump_lang(dump)
    if res["patched"] is not None:
        (prov.patched_dir / f"{dump_id}.{EXT[lang]}").write_text(res["patched"], encoding="utf-8")
    report = [f"# Crash report {dump_id}", "", f"**Fault:** {dump['fault']['abend']} {dump['fault']['kind']} at line {dump['fault'].get('line')}",
              "", "## Log"] + [f"- [{e['agent']}] {e['msg']}" for e in res["log"]]
    (prov.patched_dir / f"{dump_id}.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    return res


if __name__ == "__main__":  # python -m adapters.kiro_crew_adapter <dump_id>   (demo agent)
    import sys
    print(json.dumps({"verdict": simulate_crew(sys.argv[1])["verdict"]}) if len(sys.argv) > 1 else "usage: <dump_id>")
