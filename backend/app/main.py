"""NecroSpool API: multi-language simulator, JCL job submission, crash dumps, and two-mode repair.

Mode A (Offline) is the default and needs nothing. Mode B (Kiro Crew) is optional and is reached only
through providers.get_provider(), so removing adapters/kiro_crew_adapter.py never affects boot.
"""
from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import dumps, gallery, presets, share
from .cpu import CPU, AsmError, assemble
from .datasets import CATALOG
from .explain import explain
from .jcl import run_job
from .langs import LANGS, run_program
from .offline import explain_source
from .providers import get_provider, load_crew

MAX_SESSIONS = 50
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

app = FastAPI(title="NecroSpool", version="1.0")
_lock = threading.Lock()
_sessions: "OrderedDict[str, dict]" = OrderedDict()


class LoadReq(BaseModel):
    source: str = Field(max_length=65536)
    max_steps: int = Field(100_000, ge=1, le=1_000_000)


class StepReq(BaseModel):
    count: int = Field(1, ge=1, le=10_000)


class JclReq(BaseModel):
    jcl: str = Field(max_length=65536)


class RepairReq(BaseModel):
    dump_id: str = Field(max_length=120)
    mode: str | None = Field(None, max_length=10)


class RunReq(BaseModel):
    lang: str = Field(max_length=10)
    source: str = Field(max_length=65536)
    max_steps: int | None = Field(None, ge=1, le=1_000_000)
    persist: bool = True
    datasets: dict[str, list[str]] | None = Field(None, description="seed datasets (DD name -> records) for a standalone run")


class ShareReq(BaseModel):
    lang: str = Field(max_length=10)
    source: str = Field(max_length=65536)
    title: str | None = Field(None, max_length=120)
    datasets: dict[str, list[str]] | None = None


class OpenShareReq(BaseModel):
    token: str = Field(max_length=130_000)


class ExplainReq(BaseModel):
    lang: str = Field("asm", max_length=10)
    source: str = Field("", max_length=65536)
    dump_id: str | None = Field(None, max_length=120)
    mode: str | None = Field(None, max_length=10)


def _session(sid: str) -> dict:
    s = _sessions.get(sid)
    if not s:
        raise HTTPException(404, "unknown session; load the program again")
    return s


def _view(s: dict) -> dict:
    cpu: CPU = s["cpu"]
    state = cpu.snapshot()
    out = {"ok": True, "session": s["id"], "state": state, "dump_id": None, "explanation": None}
    if cpu.fault:
        if not s["dump_id"]:
            s["explanation"] = explain(cpu.fault, state, None, "asm")
            payload = dumps.write_dump({"type": "ASM", "lang": "asm", "job": "ASMDEBUG", "step": None, "fault": cpu.fault,
                                        "cpu": state, "source": s["source"]})
            s["dump_id"] = payload["id"]
        out["dump_id"], out["explanation"] = s["dump_id"], s["explanation"]
    return out


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/asm/load")
def asm_load(req: LoadReq):
    try:
        cpu = CPU(assemble(req.source), req.max_steps)
    except AsmError as e:
        fault = {"kind": "ASM_SYNTAX", "message": e.message, "abend": "U0008", "line": e.line, "instruction": None}
        return {"ok": False, "error": {"line": e.line, "message": e.message}, "explanation": explain(fault)}
    sid = uuid.uuid4().hex
    with _lock:
        _sessions[sid] = {"id": sid, "cpu": cpu, "source": req.source, "dump_id": None, "explanation": None}
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
        return _view(_sessions[sid])


@app.post("/api/asm/{sid}/step")
def asm_step(sid: str, req: StepReq | None = None):
    with _lock:
        s = _session(sid)
        s["cpu"].run(req.count if req else 1)
        return _view(s)


@app.post("/api/asm/{sid}/run")
def asm_run(sid: str):
    with _lock:
        s = _session(sid)
        s["cpu"].run()
        return _view(s)


@app.post("/api/asm/{sid}/reset")
def asm_reset(sid: str):
    with _lock:
        s = _session(sid)
        s["cpu"].reset()
        s["dump_id"] = s["explanation"] = None
        return _view(s)


@app.post("/api/jcl/submit")
def jcl_submit(req: JclReq):
    with _lock:
        res = run_job(req.jcl)
    res.pop("failed_step", None)
    return res


@app.get("/api/dumps")
def dumps_list():
    return dumps.list_dumps()


@app.get("/api/dumps/{dump_id}")
def dumps_get(dump_id: str):
    try:
        return dumps.read_dump(dump_id)
    except FileNotFoundError:
        raise HTTPException(404, "dump not found")


@app.get("/api/dumps/{dump_id}/text", response_class=PlainTextResponse)
def dumps_text(dump_id: str):
    try:
        return dumps.read_text(dump_id)
    except FileNotFoundError:
        raise HTTPException(404, "dump not found")


@app.get("/api/config")
def config():
    """Crew controls are only advertised when the adapter is enabled AND importable."""
    return {"crew_enabled": load_crew() is not None, "default_mode": "offline",
            "languages": [{"id": k, "label": v} for k, v in LANGS.items()]}


@app.get("/api/presets")
def get_presets():
    return presets.P


@app.post("/api/run")
def run(req: RunReq):
    """Run any supported language and return the unified result (trace, state, output, cc, fault)."""
    if req.lang not in LANGS:
        raise HTTPException(422, f"unsupported language '{req.lang}'")
    if req.lang == "jcl":
        with _lock:
            res = run_job(req.source, persist=req.persist)
        res.pop("failed_step", None)
        res["lang"] = "jcl"
        return res
    res = run_program(req.lang, req.source, req.max_steps, datasets=req.datasets)
    snap = res.pop("snapshot", None)
    res["dump_id"], res["explanation"] = None, None
    fault = res["fault"]
    if fault:
        res["explanation"] = explain(fault, snap or res["state"], None, req.lang)
        if req.persist:
            payload = {"type": req.lang.upper(), "lang": req.lang, "job": f"{req.lang.upper()}RUN", "step": None,
                       "fault": fault, "source": req.source, "cpu": snap}
            if not snap:
                payload.update(state=res["state"], stack_trace=res["stack_trace"], trace=res["trace_tail"], output=res["output"])
            res["dump_id"] = dumps.write_dump(payload)["id"]
    return res


@app.get("/api/gallery")
def get_gallery():
    return [{k: v for k, v in g.items() if k != "expect"} for g in gallery.G]


@app.get("/api/catalog")
def get_catalog():
    return CATALOG.view()


@app.post("/api/catalog/reset")
def reset_catalog():
    with _lock:
        CATALOG.reset()
    return CATALOG.view()


@app.post("/api/share")
def share_dump(req: ShareReq):
    """Serialize language, source and the failing state into a URL-safe token plus .json/.md bundles."""
    try:
        with _lock:
            bundle = share.build_bundle(req.lang, req.source, req.datasets, req.title)
        token = share.encode(bundle)
    except share.ShareError as e:
        raise HTTPException(422, str(e))
    return {"token": token, "hash": "#share=" + token, "bundle": bundle, "markdown": share.to_markdown(bundle), "bytes": len(token)}


@app.post("/api/share/open")
def open_share(req: OpenShareReq):
    try:
        return {"bundle": share.decode(req.token)}
    except share.ShareError as e:
        raise HTTPException(422, str(e))


@app.post("/api/explain")
def explain_endpoint(req: ExplainReq):
    provider, mode, note = get_provider(req.mode)
    if req.dump_id:
        try:
            data = provider.explain(dumps.read_dump(req.dump_id))
        except FileNotFoundError:
            raise HTTPException(404, "dump not found")
    else:
        data = {"mode": mode, "provider": provider.name, "analysis": None, "stack_trace": [],
                "line_notes": explain_source(req.lang, req.source)}
    data["note"] = note
    return data


@app.post("/api/repair")
def repair(req: RepairReq):
    try:
        dump = dumps.read_dump(req.dump_id)
    except FileNotFoundError:
        raise HTTPException(404, "dump not found")
    provider, mode, note = get_provider(req.mode)
    res = provider.repair(dump)
    res["note"] = note
    return res


@app.get("/api/crew/status/{dump_id}")
def crew_status(dump_id: str):
    crew = load_crew()
    if crew is None:
        return {"enabled": False, "status": "disabled"}
    try:
        return {"enabled": True, **crew.poll(dump_id)}
    except FileNotFoundError:
        raise HTTPException(404, "dump not found")


if FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="ui")
