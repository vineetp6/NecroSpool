"""Crash-dump persistence under jobs/failed/."""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ID_RE = re.compile(r"^[A-Za-z0-9_@#$-]{1,120}$")


def jobs_dir() -> Path:
    return Path(os.environ.get("NECROSPOOL_JOBS_DIR", ROOT / "jobs"))


def failed_dir() -> Path:
    d = jobs_dir() / "failed"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_@#$-]", "_", s or "ANON")[:20]


def format_text(d: dict) -> str:
    f = d.get("fault", {})
    L = [
        "*" * 72,
        f" NECROSPOOL CRASH DUMP   {d['id']}",
        "*" * 72,
        f" JOB     : {d.get('job')}   STEP: {d.get('step') or '-'}   TYPE: {d.get('type')}",
        f" CREATED : {d.get('created')}",
        f" ABEND   : {f.get('abend')}   KIND: {f.get('kind')}",
        f" MESSAGE : {f.get('message')}",
    ]
    if f.get("line"):
        L.append(f" AT      : source line {f.get('line')}  ->  {f.get('instruction')}")
    cpu = d.get("cpu")
    if cpu:
        L += ["", "--- REGISTERS ---"]
        regs = cpu["regs"]
        L.append("  " + "  ".join(f"{k}={v:04X}" for k, v in regs.items()))
        L.append("  FLAGS: " + " ".join(f"{k}={v}" for k, v in cpu["flags"].items()))
        L += ["", f"--- STACK (depth {cpu.get('stack_depth', 0)} words, top first) ---"]
        L += [f"  {s['addr']:04X}: {s['value']:04X}" for s in cpu["stack"]] or ["  (empty)"]
        L += ["", "--- LAST INSTRUCTIONS ---"]
        L += [f"  #{t['step']:<6} IP={t['ip']:<4} L{t['line']:<4} {t['text']}" for t in cpu["trace"]]
        L += ["", f"--- OUTPUT ---", cpu.get("output") or "(none)"]
    st = d.get("state")
    if st and not cpu:
        regs = st.get("regs")
        if regs:
            L += ["", "--- REGISTERS ---", "  " + "  ".join(f"{k}={v}" for k, v in regs.items()), f"  PSW CC={st.get('psw_cc', 0)}"]
        L += ["", "--- VARIABLES ---"] + [f"  {k} = {v}" for k, v in (st.get("vars") or {}).items()]
        L += ["", "--- STACK TRACE (innermost first) ---"]
        L += [f"  {f.get('name')}  called at line {f.get('line')}" for f in d.get("stack_trace", [])] or ["  (no active calls)"]
        L += ["", "--- LAST STATEMENTS ---"] + [f"  #{t['step']:<6} L{t['line']:<4} {t['text']}" for t in d.get("trace", [])[-16:]]
        L += ["", "--- OUTPUT ---", d.get("output") or "(none)"]
    if d.get("jcl_errors"):
        L += ["", "--- JCL ERRORS ---"]
        L += [f"  L{e['line']}: {e['code']} {e['message']}" for e in d["jcl_errors"]]
    if d.get("jcl"):
        L += ["", "--- JCL ---"] + [f"{i:>4} {t}" for i, t in enumerate(d["jcl"].splitlines(), 1)]
    if d.get("source"):
        L += ["", "--- SOURCE ---"]
        L += [("%s%4d %s" % (">" if i == f.get("line") else " ", i, t))
              for i, t in enumerate(d["source"].splitlines(), 1)]
    return "\n".join(L) + "\n"


def write_dump(payload: dict) -> dict:
    now = datetime.now(timezone.utc)
    kind = payload.get("fault", {}).get("kind", "UNKNOWN")
    payload["id"] = f"{_safe(payload.get('job', ''))}_{now:%Y%m%d_%H%M%S}_{kind}_{uuid.uuid4().hex[:4]}"
    payload["created"] = now.isoformat(timespec="seconds")
    d = failed_dir()
    (d / f"{payload['id']}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (d / f"{payload['id']}.txt").write_text(format_text(payload), encoding="utf-8")
    return payload


def _path(dump_id: str, ext: str) -> Path:
    if not ID_RE.match(dump_id):
        raise FileNotFoundError(dump_id)
    p = failed_dir() / f"{dump_id}.{ext}"
    if not p.is_file():
        raise FileNotFoundError(dump_id)
    return p


def read_dump(dump_id: str) -> dict:
    return json.loads(_path(dump_id, "json").read_text(encoding="utf-8"))


def read_text(dump_id: str) -> str:
    return _path(dump_id, "txt").read_text(encoding="utf-8")


def list_dumps() -> list[dict]:
    out = []
    for p in sorted(failed_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"id": d["id"], "job": d.get("job"), "type": d.get("type"), "lang": d.get("lang"),
                        "kind": d["fault"]["kind"], "abend": d["fault"].get("abend"),
                        "created": d.get("created")})
        except (OSError, ValueError, KeyError):
            continue
    return out
