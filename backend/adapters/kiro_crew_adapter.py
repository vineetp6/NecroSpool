"""Mode B: Kiro Crew adapter. The ONLY module that knows about Kiro Crew.

Protocol (plain files, so any agent can take part):
  1. NecroSpool writes the crash dump  jobs/failed/<job_id>.json  (+ .txt) and a marker  jobs/failed/<job_id>.crew.
  2. The Crew picks it up (the file watcher in .kiro/hooks/, the SessionStart hook, or a Kiro agent following
     .kiro/steering/crew-mainframe-ops.md) and writes, into jobs/patched/:
        <job_id>_report.md   structured post-mortem (markdown)
        <job_id>.<ext>       full patched source (asm, hlasm, jcl, cbl, pli, rexx, clist, c)
  3. This adapter polls jobs/patched/, re-runs the patch in the simulator, and reports it as verified or not.

CrewAgent below is the deterministic reference implementation of the loop the Crew follows:
  ingest dump -> diagnose -> multi-step patch plan -> apply -> verify in the simulator -> retry (max 3 iterations).

Delete this file, or leave ENABLE_KIRO_CREW unset, and the rest of the app runs in Offline mode.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from app import dumps, repair_engine, reports
from app.explain import explain
from app.jcl import parse_jcl, run_job
from app.langs import EXT
from app.offline import dump_lang, explain_source
from app.providers import RepairProvider

MAX_ITER = 3
FIX_ORDER = {"MISSING_JOB": 2, "UNTERMINATED_DD": 1}  # fixes that insert lines go last so earlier line numbers stay valid


class Simulator:
    """Verification target: the running FastAPI app when NECROSPOOL_URL is set, else the in-process simulator."""

    def run(self, lang: str, text: str) -> dict:
        url = os.environ.get("NECROSPOOL_URL", "").rstrip("/")
        if url:
            try:
                req = urllib.request.Request(url + "/api/run", json.dumps({"lang": lang, "source": text, "persist": False}).encode(),
                                             {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    r = json.load(resp)
                if lang == "jcl":
                    return {"ok": r["status"] == "COMPLETED", "rc": r["rc"], "output": "\n".join(r["log"][-14:]),
                            "summary": f"job {r['status']} RC={r['rc']:04d} (via {url})"}
                f = r["fault"]
                return {"ok": f is None, "rc": r.get("exit_code") or 0, "output": r["output"],
                        "summary": "clean run (via %s)" % url if f is None else f"{f['abend']} {f['kind']} at line {f['line']} (via {url})"}
            except Exception:  # simulator not reachable: fall back to in-process
                pass
        return repair_engine.verify_detail(lang, text)


class CrewAgent:
    """Iterative repair loop with a visible multi-step plan. Writes the patched file and the markdown report."""

    def __init__(self, provider: "KiroCrewProvider", simulator: Simulator | None = None):
        self.p, self.sim = provider, simulator or Simulator()

    # ---- (2) diagnose
    def diagnose(self, lang: str, text: str):
        if lang == "jcl":
            spec = parse_jcl(text)
            if spec.errors:
                return {"kind": "jcl", "errors": spec.errors, "summary": f"{len(spec.errors)} JCL error(s): " + ", ".join(sorted({e["kind"] for e in spec.errors}))}
            res = run_job(text, persist=False)
            if res["status"] == "COMPLETED":
                return None
            fs = res["failed_step"]
            if fs:
                f = fs["fault"]
                return {"kind": "step", "fs": fs, "summary": f"step {fs['name']} ({fs['lang']}) abended {f['abend']} {f['kind']} at line {f['line']}"}
            a = res["abends"][0] if res["abends"] else {"code": "?", "kind": "?", "step": "?"}
            return {"kind": "job", "summary": f"step {a['step']} abended {a['code']} {a['kind']} outside program source"}
        status, res = repair_engine.check_lang(lang, text)
        if status == "ok":
            return None
        if status == "syntax":
            return {"kind": "syntax", "summary": f"assembler error on line {res.line}: {res.message}"}
        f = res["fault"]
        return {"kind": "program", "fault": f, "state": res, "summary": f"{f['abend']} {f['kind']} at line {f['line']}"}

    # ---- (3) plan: a list of (description, function text -> (new_text, note))
    def plan(self, lang: str, fail: dict) -> list[tuple[str, object]]:
        if fail["kind"] == "jcl":
            errs = sorted(fail["errors"], key=lambda e: FIX_ORDER.get(e["kind"], 0))
            return [(f"fix {e['kind']} (line {e['line']}): {e['message']}", self._jcl_fix(e)) for e in errs]
        if fail["kind"] == "step":
            fs = fail["fs"]
            return [(f"fix {fs['fault']['kind']} in step {fs['name']} ({fs['lang']}) at source line {fs['fault']['line']}", self._step_fix(fs))]
        if fail["kind"] == "program":
            f = fail["fault"]
            return [(f"fix {f['kind']} at line {f['line']}", lambda t: self._src_fix(lang, t, f, fail["state"]))]
        return [(f"no automatic fix for: {fail['summary']}", lambda t: (t, None))]

    @staticmethod
    def _jcl_fix(e):
        def fn(t):
            new, notes = repair_engine.patch_jcl(t, [e])
            return new, ("; ".join(notes) if notes else None)
        return fn

    @staticmethod
    def _src_fix(lang, text, fault, state):
        patch = repair_engine.patch_source(lang, text, fault, state)
        return (patch[0], patch[1]) if patch else (text, None)

    def _step_fix(self, fs):
        def fn(t):
            patch = repair_engine.patch_source(fs["lang"], fs["source"], fs["fault"], fs["cpu"] if fs["lang"] == "asm" else fs["result"])
            if not patch:
                return t, None
            lines = t.split("\n")
            lines[fs["start"] - 1:fs["start"] - 1 + fs["count"]] = patch[0].split("\n")
            return "\n".join(lines), patch[1]
        return fn

    # ---- (1) ingest, (4) verify, (5) retry
    def run(self, dump: dict) -> dict:
        lang = dump_lang(dump)
        original = (dump["jcl"] if lang == "jcl" else dump.get("source", "")).replace("\r\n", "\n")
        text, iterations, verification = original, [], None
        for n in range(1, MAX_ITER + 1):
            fail = self.diagnose(lang, text)
            if fail is None:
                verification = verification or self.sim.run(lang, text)
                break
            plan = self.plan(lang, fail)
            entry = {"iteration": n, "diagnosis": fail["summary"], "plan": [d for d, _ in plan], "applied": [], "verification": None}
            changed = False
            for desc, fn in plan:
                new, note = fn(text)
                entry["applied"].append(note if note and new != text else f"SKIPPED ({desc}): no safe automatic patch")
                changed |= new != text
                text = new
            verification = self.sim.run(lang, text) if changed else {"ok": False, "rc": 8, "output": "", "summary": "no change was possible"}
            entry["verification"] = verification
            iterations.append(entry)
            if verification["ok"] or not changed:
                break
        return {"lang": lang, "original": original, "patched": text, "iterations": iterations,
                "verification": verification or {"ok": False, "rc": 8, "output": "", "summary": "not run"}}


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

    def _report_path(self, dump_id: str) -> Path:
        new, old = self.patched_dir / f"{dump_id}_report.md", self.patched_dir / f"{dump_id}.md"
        return new if new.is_file() or not old.is_file() else old

    # ---- spooling and polling
    def submit(self, dump: dict) -> Path:
        """Make sure the dump is in jobs/failed/ and leave a request marker for the Crew."""
        body = self.failed_dir / f"{dump['id']}.json"
        if not body.exists():
            body.write_text(json.dumps(dump, indent=2), encoding="utf-8")
        marker = self.failed_dir / f"{dump['id']}.crew"
        if not marker.exists():
            marker.write_text(json.dumps({"id": dump["id"], "lang": dump_lang(dump), "ext": EXT[dump_lang(dump)],
                                          "requested": datetime.now(timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")
            if os.environ.get("CREW_AUTORUN", "false").lower() in ("1", "true", "yes", "on"):
                threading.Thread(target=self.process, args=(dump["id"],), daemon=True).start()
        return body

    def pending_ids(self) -> list[str]:
        return [p.stem for p in sorted(self.failed_dir.glob("*.crew")) if not self._report_path(p.stem).is_file()]

    def process(self, dump_id: str) -> dict:
        """Run the Crew loop for one dump and write jobs/patched/<id>.<ext> and <id>_report.md."""
        dump = dumps.read_dump(dump_id)
        lang = dump_lang(dump)
        out = CrewAgent(self).run(dump)
        changed = out["patched"] != out["original"]
        diff = repair_engine.unified_diff(out["original"], out["patched"], f"source.{EXT[lang]}") if changed else ""
        ver = out["verification"]
        verdict = "VERIFIED" if ver["ok"] and changed else ("NO CHANGE NEEDED" if ver["ok"] else "NOT REPAIRED")
        analysis = explain(dump["fault"], dump.get("cpu") or dump.get("state"), dump.get("jcl_errors"), lang)
        report = reports.build_report(dump, analysis, [], diff, ver, provider="kiro-crew", verdict=verdict, iterations=out["iterations"])
        if changed:
            (self.patched_dir / f"{dump_id}.{EXT[lang]}").write_text(out["patched"], encoding="utf-8")
        (self.patched_dir / f"{dump_id}_report.md").write_text(report, encoding="utf-8")
        att = self.patched_dir / f"{dump_id}.attempts"
        att.write_text(str(int(att.read_text() or 0) + 1 if att.exists() else 1), encoding="utf-8")
        return {"dump_id": dump_id, "verdict": verdict, "iterations": len(out["iterations"]), "patched": out["patched"] if changed else None,
                "report": report, "log": [{"ts": datetime.now().strftime("%H:%M:%S"), "agent": "KIRO CREW", "level": "OK" if ver["ok"] else "WARN",
                                           "msg": f"iteration {it['iteration']}: {it['diagnosis']} -> {'PASS' if it['verification'] and it['verification']['ok'] else 'FAIL'}"}
                                          for it in out["iterations"]]}

    def process_pending(self) -> list[dict]:
        return [self.process(i) for i in self.pending_ids()]

    def poll(self, dump_id: str) -> dict:
        if not dumps.ID_RE.match(dump_id):
            raise FileNotFoundError(dump_id)
        dump = dumps.read_dump(dump_id)
        lang = dump_lang(dump)
        report, patched = self._report_path(dump_id), self.patched_dir / f"{dump_id}.{EXT[lang]}"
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
            analysis = {"title": "KIRO CREW REPORT", "lines": [l for l in p["report"].splitlines() if l.strip()][:40], "fix": ""}
        else:
            analysis = {"title": "WAITING FOR KIRO CREW", "lines": [f"Dump spooled to jobs/failed/{dump['id']}.json.",
                        f"Waiting for jobs/patched/{dump['id']}_report.md"], "fix": "Switch to Offline mode for an instant analysis."}
        src = dump.get("jcl") if lang == "jcl" else dump.get("source", "")
        return {"mode": "crew", "provider": "crew", "analysis": analysis, "status": p["status"], "report": p["report"],
                "stack_trace": dump.get("stack_trace", []), "line_notes": explain_source(lang, src or "")}

    def repair(self, dump: dict) -> dict:
        lang = dump_lang(dump)
        self.submit(dump)
        p = self.poll(dump["id"])
        stamp = datetime.now().strftime("%H:%M:%S")
        log = [{"ts": stamp, "agent": "KIRO CREW", "level": "INFO", "msg": f"Dump spooled: jobs/failed/{dump['id']}.json"}]
        if p["patched"] is None and p["report"] is None:
            log.append({"ts": stamp, "agent": "KIRO CREW", "level": "WARN",
                        "msg": f"Waiting for jobs/patched/{dump['id']}.{EXT[lang]} and {dump['id']}_report.md. Poll again, or switch to Offline mode."})
        elif p["patched"] is None:
            log.append({"ts": stamp, "agent": "KIRO CREW", "level": "WARN", "msg": "The crew reported but produced no patch. See the report."})
        else:
            log.append({"ts": stamp, "agent": "KIRO CREW", "level": "OK", "msg": "Patch received from the crew."})
            log.append({"ts": stamp, "agent": "VERIFIER", "level": "OK" if p["verified"] else "WARN",
                        "msg": "Sandbox re-run is clean." if p["verified"] else "Sandbox re-run still fails: review before applying."})
        pending = p["patched"] is None and p["report"] is None
        verdict = "PENDING" if pending else ("NOT REPAIRED" if p["patched"] is None else ("VERIFIED" if p["verified"] else "UNVERIFIED"))
        return {"dump_id": dump["id"], "target": lang, "lang": lang, "mode": "crew", "provider": "crew",
                "pending": pending, "verified": p["verified"], "verdict": verdict, "patched": p["patched"],
                "diff": p["diff"], "report": p["report"], "log": log, "files": {}}


def create_provider() -> RepairProvider:
    return KiroCrewProvider()


def simulate_crew(dump_id: str, jobs_dir: str | Path | None = None) -> dict:
    """Run the Crew loop locally for one dump (used by the demo CLI, the file watcher and the tests)."""
    return KiroCrewProvider(jobs_dir).process(dump_id)


if __name__ == "__main__":  # python -m adapters.kiro_crew_adapter <dump_id> | --pending | --watch
    import sys
    args = sys.argv[1:]
    prov = KiroCrewProvider()
    if args and args[0] == "--watch":
        while True:
            for r in prov.process_pending():
                print(json.dumps({"dump_id": r["dump_id"], "verdict": r["verdict"]}), flush=True)
            time.sleep(float(args[1]) if len(args) > 1 else 2.0)
    elif args and args[0] == "--pending":
        print(json.dumps([{"dump_id": r["dump_id"], "verdict": r["verdict"]} for r in prov.process_pending()]))
    elif args:
        print(json.dumps({"verdict": prov.process(args[0])["verdict"]}))
    else:
        print("usage: <dump_id> | --pending | --watch [interval]")
