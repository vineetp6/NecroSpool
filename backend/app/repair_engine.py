"""Offline repair engine: a deterministic job-repair pipeline (triage, diagnose, patch, verify, scribe).

Every patch is verified by re-running the patched program in the emulator.
Nothing here calls an LLM; the agents are rule-based.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime

from . import dumps
from .cpu import CPU, COND, JUMPS, REG8, AsmError, assemble
from .explain import explain
from . import patchers, reports
from .jcl import parse_jcl, run_job
from .langs import EXT, run_program

IDENT = r"[A-Za-z_@$?][\w@$?]*"
MAX_ROUNDS = 5


# ---------------------------------------------------------------- helpers

def _split_label(line: str):
    m = re.match(rf"^(\s*)(?:({IDENT})\s*:\s*)?(.*)$", line)
    return m.group(1), m.group(2), m.group(3)


def _insert_before(lines: list[str], idx: int, new: list[str]) -> None:
    indent, label, rest = _split_label(lines[idx])
    block = [indent + n for n in new]
    if label:
        lines[idx:idx + 1] = [f"{label}:"] + block + [indent + rest]
    else:
        lines[idx:idx + 1] = block + [lines[idx]]


def check_asm(source: str):
    """Returns ('ok'|'fault'|'syntax', snapshot_or_error)."""
    try:
        cpu = CPU(assemble(source))
    except AsmError as e:
        return "syntax", e
    cpu.run()
    return ("fault" if cpu.fault else "ok"), cpu.snapshot()


def _reg_parent(name: str) -> str:
    return REG8[name][0] if name in REG8 else name


def patch_asm(source: str, snap: dict | None, fault: dict):
    """Return (new_source, description) or None when no safe automatic patch exists."""
    if not snap or not fault.get("line"):
        return None
    lines = source.split("\n")
    idx = fault["line"] - 1
    if not 0 <= idx < len(lines):
        return None
    kind = fault["kind"]
    prog = assemble(source)
    ins = prog.instrs[snap["ip"]] if snap["ip"] < len(prog.instrs) else None

    if kind in ("DIVIDE_BY_ZERO", "DIVIDE_OVERFLOW") and ins and ins.op in ("DIV", "IDIV"):
        m = re.match(rf"^\s*(?:{IDENT}\s*:\s*)?(I?DIV)\s+([^;]+?)\s*(;.*)?$", lines[idx], re.I)
        if not m:
            return None
        opnd = m.group(2)
        if kind == "DIVIDE_BY_ZERO":
            tag = f"__DIVOK_{fault['line']}"
            indent, label, rest = _split_label(lines[idx])
            new = [f"CMP {opnd}, 0        ; AUTOFIX: guard against zero divisor",
                   f"JNE {tag}",
                   f"MOV {opnd}, 1        ; AUTOFIX: safe default divisor"]
            head = [f"{label}:"] if label else []
            lines[idx:idx + 1] = head + [indent + n for n in new] + [f"{tag}:", indent + rest]
            return "\n".join(lines), (f"Guarded line {fault['line']}: if {opnd} is 0 it is set to 1 before {ins.op}. "
                                      "This changes program behaviour; review the default.")
        byte = CPU.size_of(ins.args) == 1
        if ins.op == "DIV":
            fix = "XOR AH, AH        ; AUTOFIX: clear high half of dividend" if byte else \
                  "XOR DX, DX        ; AUTOFIX: clear high half of dividend"
        else:
            fix = "CBW               ; AUTOFIX: sign-extend dividend" if byte else \
                  "CWD               ; AUTOFIX: sign-extend dividend"
        _insert_before(lines, idx, [fix])
        return "\n".join(lines), f"Extended the dividend before line {fault['line']} so the quotient fits."

    if kind == "INFINITE_LOOP":
        jmp = None
        for t in reversed(snap["trace"]):
            j = prog.instrs[t["ip"]]
            if j.op in JUMPS and j.op != "CALL" and j.args[0][1] <= t["ip"]:
                jmp = (t["ip"], j)
                break
        if not jmp or not (jmp[1].op in COND or jmp[1].op == "LOOP"):
            return None
        j_ip, j = jmp
        body = prog.instrs[j.args[0][1]:j_ip + 1]
        cmps = [b for b in body if b.op == "CMP" and b.args[0][0] == "reg" and b.args[1][0] == "imm"]
        if not cmps:
            return None
        cmp_i = cmps[-1]
        reg = _reg_parent(cmp_i.args[0][1])
        for b in body:
            if b is cmp_i or b.op in ("TEST", "PUSH", "JMP") or b.op in COND:
                continue
            if b.args and b.args[0][0] == "reg" and _reg_parent(b.args[0][1]) == reg and b.op != "CMP":
                return None  # the register is already modified in the body
        cur = snap["regs"][reg]
        delta = "INC" if cur < (cmp_i.args[1][1] & 0xFFFF) else "DEC"
        _insert_before(lines, cmp_i.line - 1, [f"{delta} {cmp_i.args[0][1]}        ; AUTOFIX: loop counter was never updated"])
        return "\n".join(lines), (f"The loop tests {cmp_i.args[0][1]} on line {cmp_i.line} but never changes it. "
                                  f"Added {delta} {cmp_i.args[0][1]} before the comparison.")
    return None


def patch_jcl(text: str, errors: list[dict]):
    lines = text.split("\n")
    notes: list[str] = []
    prepend, close = False, False
    for e in errors:
        idx, k, d = e["line"] - 1, e["kind"], e.get("data", {})
        if k == "MISSING_JOB":
            prepend = True
            continue
        if k == "UNTERMINATED_DD":
            close = True
            continue
        if not 0 <= idx < len(lines):
            continue
        before = lines[idx]
        if k == "NO_PREFIX" and before.startswith("/") and not before.startswith("//"):
            lines[idx] = "/" + before
        elif k == "NAME_TOO_LONG":
            lines[idx] = before.replace("//" + d["name"], "//" + d["name"][:8], 1)
        elif k == "BAD_OPERATION":
            close_m = difflib.get_close_matches(d["operation"].upper(), ["JOB", "EXEC", "DD"], 1, 0.5)
            if close_m:
                lines[idx] = re.sub(rf"^(//\S*\s+){re.escape(d['operation'])}\b", rf"\g<1>{close_m[0]}", before, 1, re.I)
        elif k == "INVALID_KEYWORD":
            close_m = difflib.get_close_matches(d["keyword"].upper(), d["allowed"], 1, 0.6)
            if close_m:
                lines[idx] = re.sub(rf"(?<![\w']){re.escape(d['keyword'])}=", close_m[0] + "=", before, 1, re.I)
        elif k == "INVALID_VALUE":
            lines[idx] = before.replace(f"{d['keyword']}={d['value']}", f"{d['keyword']}={d['value'][0]}", 1)
        if lines[idx] != before:
            notes.append(f"L{e['line']} {e['kind']}: '{before.strip()}' -> '{lines[idx].strip()}'")
    if close:
        lines.append("/*")
        notes.append("Appended /* to close the in-stream data set")
    if prepend:
        lines.insert(0, "//KIROJOB  JOB (ACCT),'AUTOFIX',CLASS=A")
        notes.append("Inserted a JOB statement at the top of the deck")
    return "\n".join(lines), notes


# ------------------------------------------------------------- orchestration

def patch_source(lang: str, source: str, fault: dict, state: dict | None):
    """Dispatch to the 8086 patcher or the text patchers. Returns (new_source, description) or None."""
    if lang == "asm":
        return patch_asm(source, state, fault)
    return patchers.patch(lang, source, fault)


def check_lang(lang: str, source: str):
    """('ok'|'fault'|'syntax', result). The result always has 'fault' and 'steps' for faults/ok runs."""
    if lang == "asm":
        return check_asm(source)
    res = run_program(lang, source)
    return ("fault" if res["fault"] else "ok"), res


def verify_detail(lang: str, text: str) -> dict:
    """Re-run a program or job in the simulator. Returns {ok, rc, summary, output}."""
    if lang == "jcl":
        r = run_job(text.replace("\r\n", "\n"), persist=False)
        return {"ok": r["status"] == "COMPLETED", "rc": r["rc"], "output": "\n".join(r["log"][-14:]),
                "summary": f"job {r['status']} RC={r['rc']:04d}"}
    status, res = check_lang(lang, text)
    if status == "ok":
        return {"ok": True, "rc": res.get("exit_code") or 0, "output": res.get("output", ""), "summary": f"ran {res['steps']} steps clean"}
    if status == "syntax":
        return {"ok": False, "rc": 12, "output": "", "summary": f"syntax error on line {res.line}: {res.message}"}
    f = res["fault"]
    return {"ok": False, "rc": 8, "output": res.get("output", ""), "summary": f"{f['abend']} {f['kind']} at line {f['line']}"}


def verify(lang: str, text: str) -> bool:
    """True when the (patched) program or job now runs cleanly. Used by every provider."""
    return verify_detail(lang, text)["ok"]

class _Log:
    def __init__(self):
        self.entries: list[dict] = []

    def say(self, agent: str, msg: str, level: str = "INFO"):
        self.entries.append({"ts": datetime.now().strftime("%H:%M:%S"), "agent": agent, "level": level, "msg": msg})


def _repair_src(lang: str, source: str, log: _Log):
    current = source.replace("\r\n", "\n")
    for rnd in range(1, MAX_ROUNDS + 1):
        status, res = check_lang(lang, current)
        if status == "ok":
            log.say("VERIFIER", f"Round {rnd}: program runs to completion in {res['steps']} steps.", "OK")
            return current, True
        if status == "syntax":
            log.say("PATCHER", f"Assembler error on line {res.line}: {res.message}. Cannot patch automatically.", "WARN")
            return current, False
        fault = res["fault"]
        log.say("DIAGNOSTICIAN", f"Round {rnd}: {fault['abend']} {fault['kind']} at line {fault['line']} ({fault['instruction']}).")
        patch = patch_source(lang, current, fault, res)
        if not patch:
            log.say("PATCHER", f"No safe automatic patch for {fault['kind']}. Escalating to a human.", "WARN")
            return current, False
        current, desc = patch
        log.say("PATCHER", desc)
    log.say("VERIFIER", "Round limit reached without a clean run.", "WARN")
    return current, False


def _repair_jcl(text: str, log: _Log):
    current = text.replace("\r\n", "\n")
    for rnd in range(1, MAX_ROUNDS + 1):
        spec = parse_jcl(current)
        if spec.errors:
            log.say("DIAGNOSTICIAN", f"Round {rnd}: {len(spec.errors)} JCL error(s): " +
                    "; ".join(f"L{e['line']} {e['kind']}" for e in spec.errors[:6]))
            new, notes = patch_jcl(current, spec.errors)
            if new == current:
                log.say("PATCHER", "No automatic fix for the remaining JCL errors. Escalating to a human.", "WARN")
                return current, False
            for n in notes:
                log.say("PATCHER", n)
            current = new
            continue
        res = run_job(current, persist=False)
        if res["status"] == "COMPLETED":
            log.say("VERIFIER", f"Round {rnd}: job {res['name']} ended RC={res['rc']:04d}.", "OK")
            return current, True
        fs = res["failed_step"]
        if not fs:
            log.say("DIAGNOSTICIAN", f"Step abended with {res['steps'][-1].get('abend')} outside the program body.", "WARN")
            log.say("PATCHER", "No automatic fix. Escalating to a human.", "WARN")
            return current, False
        f = fs["fault"]
        log.say("DIAGNOSTICIAN", f"Round {rnd}: step {fs['name']} abended {f['abend']} ({f['kind']}) at source line {f['line']}.")
        patch = patch_source(fs["lang"], fs["source"], f, fs["cpu"] if fs["lang"] == "asm" else fs["result"])
        if not patch:
            log.say("PATCHER", f"No safe automatic patch for {f['kind']}. Escalating to a human.", "WARN")
            return current, False
        new_src, desc = patch
        log.say("PATCHER", f"Step {fs['name']}: {desc}")
        lines = current.split("\n")
        lines[fs["start"] - 1:fs["start"] - 1 + fs["count"]] = new_src.split("\n")
        current = "\n".join(lines)
    log.say("VERIFIER", "Round limit reached without a clean run.", "WARN")
    return current, False


def unified_diff(original: str, patched: str, name: str = "source") -> str:
    return "\n".join(difflib.unified_diff(original.splitlines(), patched.splitlines(), f"a/{name}", f"b/{name}", lineterm=""))


def repair_dump(dump: dict) -> dict:
    log = _Log()
    fault = dump["fault"]
    lang = dump.get("lang") or ("jcl" if dump.get("jcl") else "asm")
    is_jcl = lang == "jcl"
    original = dump["jcl"] if is_jcl else dump.get("source", "")
    log.say("TRIAGE", f"Picked up dump {dump['id']}: job {dump.get('job')}, {fault['abend']} / {fault['kind']}.")
    ex = explain(fault, dump.get("cpu") or dump.get("state"), dump.get("jcl_errors"), lang)
    log.say("DIAGNOSTICIAN", ex["title"] + ". " + " ".join(ex["lines"][:2]))
    patched, verified = _repair_jcl(original, log) if is_jcl else _repair_src(lang, original, log)
    changed = patched != original.replace("\r\n", "\n")
    paths = {}
    if verified and changed:
        out_dir = dumps.jobs_dir() / "repaired"
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / f"{dump['id']}.{EXT[lang]}"
        p.write_text(patched, encoding="utf-8")
        paths["patched"] = str(p)
    verdict = "VERIFIED" if verified and changed else ("NO CHANGE NEEDED" if verified else "NOT REPAIRED")
    log.say("SCRIBE", f"Verdict: {verdict}.", "OK" if verified else "WARN")
    log_dir = dumps.jobs_dir() / "repair_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    lp = log_dir / f"{dump['id']}.log"
    lp.write_text("\n".join(f"{e['ts']} [{e['agent']}] {e['level']}: {e['msg']}" for e in log.entries) + "\n",
                  encoding="utf-8")
    paths["log"] = str(lp)
    diff = unified_diff(original, patched, f"source.{EXT[lang]}") if changed else ""
    report = reports.build_report(dump, ex, log.entries, diff, verify_detail(lang, patched), provider="offline", verdict=verdict)
    return {"dump_id": dump["id"], "target": lang, "lang": lang, "verified": verified and changed,
            "verdict": verdict, "patched": patched if changed else None, "original": original,
            "diff": diff, "report": report, "log": log.entries, "files": paths}