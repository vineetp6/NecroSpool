"""Shareable crash dumps: a compact URL-safe token plus .json / .md bundles.

The token is zlib(JSON) in unpadded URL-safe base64. Decoding is size-capped so a hostile link cannot
expand into a decompression bomb.
"""
from __future__ import annotations

import base64
import json
import zlib
from datetime import datetime, timezone

from .jcl import run_job
from .langs import LANGS, run_program
from .reports import state_section

MAX_SOURCE = 65_536
MAX_DECODED = 262_144
MAX_TOKEN = 120_000
VERSION = 1


class ShareError(ValueError):
    pass


def build_bundle(lang: str, source: str, datasets: dict | None = None, title: str | None = None) -> dict:
    """Run the program deterministically (no dump files, no catalog changes) and capture the failing state."""
    if lang not in LANGS:
        raise ShareError(f"unsupported language '{lang}'")
    if len(source) > MAX_SOURCE:
        raise ShareError("source is too large to share")
    b = {"v": VERSION, "lang": lang, "title": title or "", "source": source, "datasets": datasets or {},
         "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if lang == "jcl":
        r = run_job(source, persist=False)
        a = r["abends"][0] if r["abends"] else None
        fault = None if r["status"] == "COMPLETED" else (
            {"abend": a["code"], "kind": a["kind"], "line": a["line"], "message": a["message"]} if a else
            {"abend": "JCL ERROR", "kind": "JCL_SYNTAX", "line": r["errors"][0]["line"], "message": f"{len(r['errors'])} JCL error(s)"})
        b.update(fault=fault,
                 output="\n".join(r["log"][-40:]), cc=r["rc"], steps=len(r["steps"]),
                 state={"job": {"status": r["status"], "rc": r["rc"], "steps": [{k: s[k] for k in ("name", "pgm", "status", "rc", "abend")} for s in r["steps"]],
                                "lineage": r["lineage"]}},
                 stack_trace=[], trace_tail=[])
    else:
        r = run_program(lang, source, datasets=datasets)
        snap = r.get("snapshot")
        b.update(fault=r["fault"], output=r["output"], cc=r["cc"], steps=r["steps"], state=snap if snap else r["state"],
                 stack_trace=r["stack_trace"], warnings=r.get("warnings", []),
                 trace_tail=[{k: e[k] for k in ("step", "line", "text")} for e in r.get("trace_tail", [])[-8:]])
    return b


def encode(bundle: dict) -> str:
    raw = zlib.compress(json.dumps(bundle, separators=(",", ":")).encode("utf-8"), 9)
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    if len(token) > MAX_TOKEN:
        raise ShareError("dump is too large for a permalink; download the .json bundle instead")
    return token


def decode(token: str) -> dict:
    if not token or len(token) > MAX_TOKEN:
        raise ShareError("invalid or oversized token")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        d = zlib.decompressobj()
        data = d.decompress(raw, MAX_DECODED)
        if d.unconsumed_tail:
            raise ShareError("decoded bundle is too large")
        b = json.loads(data.decode("utf-8"))
    except (ValueError, zlib.error) as e:
        if isinstance(e, ShareError):
            raise
        raise ShareError("token is not a NecroSpool dump") from e
    if not isinstance(b, dict) or b.get("v") != VERSION or b.get("lang") not in LANGS or not isinstance(b.get("source"), str):
        raise ShareError("token is not a NecroSpool dump")
    if len(b["source"]) > MAX_SOURCE:
        raise ShareError("source is too large")
    return b


def to_markdown(b: dict) -> str:
    f = b.get("fault") or {}
    L = [f"# NecroSpool shared dump: {b.get('title') or LANGS[b['lang']]}", "",
         f"- **Language:** {LANGS[b['lang']]}", f"- **Created:** {b.get('created')}", f"- **Steps executed:** {b.get('steps')}",
         f"- **Result:** " + (f"**{f.get('abend')} {f.get('kind')}** at line {f.get('line')}: {f.get('message')}" if f else "ran to completion"), "",
         "## Source", "", "```", b["source"].rstrip(), "```", ""]
    if b.get("output"):
        L += ["## Output", "", "```", b["output"].rstrip(), "```", ""]
    for w in b.get("warnings") or []:
        L += [f"> WARNING: {w}", ""]
    s = state_section({"state": b.get("state") or {}, "cpu": None})
    if s:
        L += ["## State at the end of the run", ""] + s
    if b.get("stack_trace"):
        L += ["## Stack trace", ""] + [f"{i}. `{fr.get('name')}` called at line {fr.get('line')}" for i, fr in enumerate(b["stack_trace"])] + [""]
    if b.get("trace_tail"):
        L += ["## Last statements", ""] + [f"- step {t['step']} line {t['line']}: `{t['text']}`" for t in b["trace_tail"]] + [""]
    L += ["_Open the permalink in NecroSpool, or paste the source above into the matching language, to reproduce this exactly._", ""]
    return "\n".join(L)
