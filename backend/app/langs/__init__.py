"""Language registry and the unified run entry point.

run_program(lang, source) always returns the unified result dict documented in common.py, so callers
(API, JCL runner, repair engine) never care which interpreter ran.
"""
from __future__ import annotations

from collections import deque

from ..cpu import ABEND_CODES, CPU, DEFAULT_MAX_STEPS, AsmError, assemble
from ..datasets import DatasetStore
from .cint import C
from .clist import CLIST
from .cobol import Cobol
from .common import Abend, HEAD
from .hlasm import HLASM
from .pli import PLI
from .rexx import Rexx

LANGS = {"asm": "8086", "hlasm": "HLASM", "jcl": "JCL", "cobol": "COBOL", "pli": "PL/I",
         "rexx": "REXX", "clist": "CLIST", "c": "C"}
EXT = {"asm": "asm", "hlasm": "hlasm", "jcl": "jcl", "cobol": "cbl", "pli": "pli", "rexx": "rexx", "clist": "clist", "c": "c"}
INTERPRETERS = {"hlasm": HLASM, "cobol": Cobol, "pli": PLI, "rexx": Rexx, "clist": CLIST, "c": C}
# JCL program names -> language that executes the inline SYSIN source
PROGRAM_LANG = {"ASM86": "asm", "HLASM": "hlasm", "COBOL": "cobol", "PLI": "pli", "REXX": "rexx", "CLIST": "clist", "CC": "c"}


def _failure(lang: str, kind: str, message: str, line: int = 0) -> dict:
    fault = {"kind": kind, "message": message, "abend": ABEND_CODES.get(kind, "S0C1"), "ip": 0, "line": line, "instruction": None}
    return {"lang": lang, "status": "faulted", "steps": 0, "output": "", "cc": 0, "exit_code": None, "fault": fault,
            "state": {}, "stack_trace": [], "trace": [], "trace_tail": []}


def _run_asm(source: str, max_steps: int) -> dict:
    try:
        cpu = CPU(assemble(source), max_steps)
    except AsmError as e:
        return _failure("asm", "ASM_SYNTAX", e.message, e.line)
    head, tail = [], deque(maxlen=32)
    while cpu.status in ("ready", "running"):
        ins = cpu.prog.instrs[cpu.ip] if cpu.ip < len(cpu.prog.instrs) else None
        before = len(cpu.out)
        cpu.step()
        if ins is None:
            break
        e = {"step": cpu.steps + (1 if cpu.fault else 0), "line": ins.line, "text": ins.text,
             "state": {"regs": {**cpu.regs, "IP": cpu.ip}, "flags": dict(cpu.flags), "stack": cpu.stack_words(8)},
             "output": "".join(cpu.out[before:]), "cc": cpu.exit_code or 0, "fault": cpu.fault}
        if len(head) < HEAD: head.append(e)
        tail.append(e)
    snap = cpu.snapshot()
    trace = head if cpu.steps <= len(head) else head + [e for e in tail if e["step"] > len(head)]
    return {"lang": "asm", "status": snap["status"] if cpu.fault else "halted", "steps": cpu.steps, "output": snap["output"],
            "cc": cpu.exit_code or 0, "exit_code": cpu.exit_code, "fault": cpu.fault,
            "state": {"regs": snap["regs"], "flags": snap["flags"], "stack": snap["stack"], "stack_depth": snap["stack_depth"]},
            "stack_trace": [], "trace": trace, "trace_tail": list(tail)[-16:], "snapshot": snap}


def run_program(lang: str, source: str, max_steps: int | None = None, store: DatasetStore | None = None,
                datasets: dict | None = None) -> dict:
    """Run source in any supported language. `store` carries the DDs of a JCL step; `datasets` seeds a standalone run."""
    if lang == "asm":
        return _run_asm(source, max_steps or DEFAULT_MAX_STEPS)
    cls = INTERPRETERS.get(lang)
    if cls is None:
        raise ValueError(f"unsupported language '{lang}'")
    store = store or DatasetStore(datasets)
    try:
        interp = cls(source, max_steps=max_steps or 20_000)
        interp.ds = store
    except Abend as a:
        return _failure(lang, a.kind, a.message)
    except Exception as e:  # malformed source must never take the API down
        return _failure(lang, "SYNTAX_ERROR", f"{type(e).__name__}: {e}")
    res = interp.run()
    res["datasets"] = store.snapshot()
    return res
