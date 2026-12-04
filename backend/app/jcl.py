"""JCL parser and job runner.

Statements: JOB, EXEC PGM=/PROC=, DD (in-stream, DSN/DISP, SYSOUT, DUMMY), IF/ELSE/ENDIF, inline PROCs and
cataloged mock PROCs, COND=, GDG generations and dataset passing between steps.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

from . import dumps
from .cpu import ABEND_CODES
from .datasets import CATALOG, DatasetError, DatasetStore
from .explain import explain
from .jclio import IfCond, JobData
from .jclproc import expand_procs
from .jclutil import err as _err, params as _params, split_field as _split_field
from .langs import PROGRAM_LANG, run_program
from .langs.common import Abend

NAME_RE = re.compile(r"^[A-Z@#$][A-Z0-9@#$]{0,7}$", re.I)
QUAL_RE = re.compile(r"^[A-Z@#$][A-Z0-9@#$]{0,7}(\.[A-Z@#$][A-Z0-9@#$]{0,7})?$", re.I)
JOB_KEYS = {"CLASS", "MSGCLASS", "MSGLEVEL", "NOTIFY", "TIME", "REGION", "TYPRUN", "PRTY", "USER"}
EXEC_KEYS = {"PGM", "PARM", "COND", "REGION", "TIME", "PROC"}
DD_KEYS = {"DSN", "DSNAME", "DISP", "SYSOUT", "DCB", "UNIT", "SPACE", "VOL", "LRECL", "RECFM", "BLKSIZE"}
DD_FLAGS = {"*", "DATA", "DUMMY"}
PROGRAMS = set(PROGRAM_LANG) | {"IEFBR14"}
COND_OPS = {"GT": lambda a, b: a > b, "GE": lambda a, b: a >= b, "EQ": lambda a, b: a == b,
            "NE": lambda a, b: a != b, "LT": lambda a, b: a < b, "LE": lambda a, b: a <= b}
COND_TEST = re.compile(r"\(\s*(\d+)\s*,\s*(GT|GE|EQ|NE|LT|LE)\s*(?:,\s*[\w.]+\s*)?\)", re.I)
MAX_JCL_LINES = 2000

_job_counter = itertools.count(1)


@dataclass
class DD:
    name: str
    line: int
    inline: list[str] | None = None
    start: int = 0  # 1-based line number of first inline record
    params: list = field(default_factory=list)


@dataclass
class Step:
    name: str
    pgm: str
    line: int
    parm: str = ""
    cond: str = ""
    dds: list[DD] = field(default_factory=list)
    ifpath: list = field(default_factory=list)  # [(condition text, branch is THEN)]


@dataclass
class JobSpec:
    name: str = ""
    steps: list[Step] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    expansions: list[dict] = field(default_factory=list)


def parse_cond(v: str):
    """COND= value -> (tests [(code, op)], 'EVEN'|'ONLY'|'', valid)."""
    tests = [(int(c), op.upper()) for c, op in COND_TEST.findall(v)]
    rest = COND_TEST.sub("", v)
    flags = re.findall(r"\b(EVEN|ONLY)\b", rest, re.I)
    rest = re.sub(r"\b(EVEN|ONLY)\b", "", rest, flags=re.I)
    return tests, (flags[0].upper() if flags else ""), (not re.sub(r"[(),\s]", "", rest) and bool(tests or flags) and len(flags) <= 1)


def _attach_override(spec: JobSpec, dd: DD, ln: int) -> bool:
    """//procstep.ddname DD overrides or adds a DD on a step of an expanded PROC."""
    ps, _, ddname = dd.name.partition(".")
    target = next((s for s in reversed(spec.steps) if s.name.upper() == ps.upper() or s.name.upper().endswith("." + ps.upper())), None)
    if target is None:
        spec.errors.append(_err(ln, "OVERRIDE_NO_STEP", "IEFC643I", f"no step '{ps}' to override DD '{ddname}'"))
        return False
    dd.name = ddname
    target.dds = [d for d in target.dds if d.name.upper() != ddname.upper()] + [dd]
    return True


def parse_jcl(text: str) -> JobSpec:
    spec = JobSpec()
    raw_lines = text.replace("\r\n", "\n").split("\n")
    if len(raw_lines) > MAX_JCL_LINES:
        spec.errors.append(_err(1, "TOO_LONG", "IEFC600I", f"deck exceeds {MAX_JCL_LINES} records"))
        return spec
    recs, perrs, spec.expansions = expand_procs(raw_lines)
    spec.errors += perrs
    seen_job = False
    reported_no_job = False
    cur: Step | None = None
    step_names: set[str] = set()
    ifstack: list[list] = []
    i = 0
    while i < len(recs):
        ln, raw = recs[i][0], recs[i][1].rstrip()
        i += 1
        if not raw.strip() or raw.startswith("//*") or raw.startswith("/*"):
            continue
        if not raw.startswith("//"):
            spec.errors.append(_err(ln, "NO_PREFIX", "IEFC605I", "statement does not begin with // or /*"))
            continue
        if raw == "//":
            break  # null statement ends the job
        m = re.match(r"^//(\S*)\s+(\S+)\s*(.*)$", raw)
        if not m:
            spec.errors.append(_err(ln, "NO_OPERATION", "IEFC605I", "operation field is missing"))
            continue
        name, op, rest = m.group(1), m.group(2).upper(), m.group(3)
        operands, _comment, ok = _split_field(rest)
        while operands.endswith(",") and i < len(recs) and re.match(r"^// +\S", recs[i][1]):
            more, _c, ok2 = _split_field(recs[i][1][2:].strip())
            operands += more
            ok = ok and ok2
            i += 1
        if not ok:
            spec.errors.append(_err(ln, "UNBALANCED", "IEFC609I", "unbalanced quote or parenthesis in operand field"))
        if name and not QUAL_RE.match(name):
            if len(name) > 8 and NAME_RE.match(name[:8]):
                spec.errors.append(_err(ln, "NAME_TOO_LONG", "IEFC622I",
                                        f"name '{name}' is longer than 8 characters", name=name))
            else:
                spec.errors.append(_err(ln, "INVALID_NAME", "IEFC622I", f"invalid name '{name}'", name=name))
        params = _params(operands) if operands else []

        if op not in ("JOB", "EXEC", "DD", "IF", "ELSE", "ENDIF"):
            spec.errors.append(_err(ln, "BAD_OPERATION", "IEFC605I",
                                    f"unidentified operation field '{op}'", operation=op))
            continue
        if op == "JOB":
            if seen_job:
                spec.errors.append(_err(ln, "DUPLICATE_JOB", "IEFC601I", "only one JOB statement is allowed"))
                continue
            seen_job = True
            spec.name = name
            if not name:
                spec.errors.append(_err(ln, "NO_NAME", "IEFC622I", "JOB statement needs a name"))
            for k, v in params:
                if k is None:
                    continue
                if k not in JOB_KEYS:
                    spec.errors.append(_err(ln, "INVALID_KEYWORD", "IEFC630I",
                                            f"invalid JOB keyword '{k}'", keyword=k, allowed=sorted(JOB_KEYS)))
                elif k in ("CLASS", "MSGCLASS") and not re.fullmatch(r"[A-Z0-9]", v, re.I):
                    spec.errors.append(_err(ln, "INVALID_VALUE", "IEFC631I",
                                            f"{k} must be a single character, got '{v}'", keyword=k, value=v))
            continue
        if not seen_job and not reported_no_job:
            reported_no_job = True
            spec.errors.append(_err(ln, "MISSING_JOB", "IEFC601I", "first statement must be a JOB statement"))
        if op == "IF":
            t = re.match(r"^(.*?)\s*\bTHEN\s*$", rest, re.I)
            if not t or not t.group(1).strip():
                spec.errors.append(_err(ln, "IF_NO_THEN", "IEFC650I", "IF statement must have the form: IF (condition) THEN"))
                ifstack.append(["FALSE", True, ln])
                continue
            try:
                IfCond.check(t.group(1))
            except Abend as a:
                spec.errors.append(_err(ln, "INVALID_CONDITION", "IEFC651I", f"bad IF condition: {a.message}"))
            ifstack.append([t.group(1).strip(), True, ln])
            continue
        if op in ("ELSE", "ENDIF"):
            if not ifstack:
                spec.errors.append(_err(ln, "IF_MISMATCH", "IEFC652I", f"{op} without a matching IF"))
            elif op == "ELSE":
                ifstack[-1][1] = False
            else:
                ifstack.pop()
            continue
        if op == "EXEC":
            sname = name or f"STEP{len(spec.steps) + 1:02d}"
            if sname.upper() in step_names:
                spec.errors.append(_err(ln, "DUPLICATE_STEP", "IEFC623I", f"duplicate step name '{sname}'"))
            step_names.add(sname.upper())
            pgm = ""
            parm = ""
            cond = ""
            for k, v in params:
                if k == "PGM":
                    pgm = v.upper()
                elif k == "PARM":
                    parm = v.strip("'")
                elif k == "COND":
                    cond = v
                    if not parse_cond(v)[2]:
                        spec.errors.append(_err(ln, "INVALID_VALUE", "IEFC631I",
                                                f"invalid COND= value '{v}' (use (code,GT|GE|EQ|NE|LT|LE), EVEN or ONLY)",
                                                keyword="COND", value=v))
                elif k == "PROC":
                    spec.errors.append(_err(ln, "UNSUPPORTED_PROC", "IEFC629I", "PROC execution is not supported"))
                elif k is None and v:
                    spec.errors.append(_err(ln, "INVALID_KEYWORD", "IEFC630I",
                                            f"positional operand '{v}' is not valid on EXEC", keyword=v, allowed=sorted(EXEC_KEYS)))
                elif k not in EXEC_KEYS:
                    spec.errors.append(_err(ln, "INVALID_KEYWORD", "IEFC630I",
                                            f"invalid EXEC keyword '{k}'", keyword=k, allowed=sorted(EXEC_KEYS)))
            if not pgm and not any(e["line"] == ln and e["kind"] in ("UNSUPPORTED_PROC",) for e in spec.errors):
                spec.errors.append(_err(ln, "EXEC_NO_PGM", "IEFC628I", "EXEC statement has no PGM= operand"))
            cur = Step(sname, pgm, ln, parm, cond, ifpath=[(c, b) for c, b, _ in ifstack])
            spec.steps.append(cur)
            continue
        # DD
        if cur is None:
            spec.errors.append(_err(ln, "DD_BEFORE_EXEC", "IEFC607I", "DD statement appears before any EXEC"))
            continue
        dd = DD(name, ln, params=params)
        for k, v in params:
            if k is None:
                if v.upper() not in DD_FLAGS:
                    spec.errors.append(_err(ln, "INVALID_KEYWORD", "IEFC630I",
                                            f"invalid DD operand '{v}'", keyword=v, allowed=sorted(DD_KEYS | DD_FLAGS)))
            elif k not in DD_KEYS:
                spec.errors.append(_err(ln, "INVALID_KEYWORD", "IEFC630I",
                                        f"invalid DD keyword '{k}'", keyword=k, allowed=sorted(DD_KEYS)))
        if any(k is None and v.upper() in ("*", "DATA") for k, v in params):
            data, start, closed = [], recs[i][0] if i < len(recs) else ln + 1, False
            while i < len(recs):
                if recs[i][1].startswith("/*"):
                    i += 1
                    closed = True
                    break
                if recs[i][1].startswith("//"):
                    closed = True
                    break
                data.append(recs[i][1])
                i += 1
            if not closed:
                spec.errors.append(_err(ln, "UNTERMINATED_DD", "IEFC611I", "in-stream data is missing the /* delimiter"))
            dd.inline, dd.start = data, start
        if "." in name:
            _attach_override(spec, dd, ln)
        else:
            cur.dds.append(dd)

    for _c, _b, line in ifstack:
        spec.errors.append(_err(line, "UNTERMINATED_IF", "IEFC653I", "IF statement has no matching ENDIF"))
    if not spec.steps and not any(e["kind"] == "MISSING_JOB" for e in spec.errors):
        spec.errors.append(_err(max(1, len(raw_lines)), "NO_STEPS", "IEFC610I", "job has no EXEC statements"))
    for st in spec.steps:
        if st.pgm in PROGRAM_LANG and not any(d.name.upper() == "SYSIN" and d.inline is not None for d in st.dds):
            spec.errors.append(_err(st.line, "MISSING_DD", "IEFC612I",
                                    f"step {st.name} ({st.pgm}) needs a //SYSIN DD * with source (DD statement missing)",
                                    dd="SYSIN", step=st.name))
    spec.errors.sort(key=lambda e: e["line"])
    return spec


# ------------------------------------------------------------------ runner

def _parm_max_steps(parm: str):
    m = re.search(r"MAXSTEPS=(\d+)", parm, re.I)
    return int(m.group(1)) if m else None


def run_job(text: str, persist: bool = True) -> dict:
    """Run a job deck. With persist=False no dump files are written and the catalog is left untouched
    (used by repair verification)."""
    spec = parse_jcl(text)
    job_id = f"JOB{next(_job_counter):05d}"
    name = spec.name or "UNNAMED"
    log = [f"{job_id} $HASP100 {name:<8} ON INTRDR", f"{job_id} $HASP373 {name:<8} STARTED"]
    catalog = CATALOG if persist else CATALOG.clone()
    res = {"job_id": job_id, "name": name, "steps": [], "log": log, "errors": spec.errors,
           "dump_id": None, "explanation": None, "status": "COMPLETED", "rc": 0, "failed_step": None,
           "expansions": spec.expansions, "lineage": [], "catalog": None, "abends": []}

    def record_fault(fault, step, cpu_snap, source, extra=None, lang=None):
        payload = {"type": "JCL", "lang": "jcl", "job": name, "step": step, "fault": fault, "cpu": cpu_snap,
                   "source": source, "jcl": text}
        payload.update(extra or {})
        if persist:
            payload = dumps.write_dump(payload)
            res["dump_id"] = payload["id"]
            log.append(f"{job_id} IEF450I CRASH DUMP WRITTEN jobs/failed/{payload['id']}.json")
        res["explanation"] = explain(fault, cpu_snap or (extra or {}).get("state"), spec.errors, lang)

    if spec.errors:
        res.update(status="JCL ERROR", rc=12)
        log.append(f"{job_id} IEFC452I {name} - JOB NOT RUN - JCL ERROR")
        for e in spec.errors:
            log.append(f"{job_id}   L{e['line']:<4} {e['code']} {e['message']}")
        fault = {"kind": "JCL_SYNTAX", "message": f"{len(spec.errors)} JCL error(s)",
                 "abend": ABEND_CODES["JCL_SYNTAX"], "line": spec.errors[0]["line"], "instruction": None}
        record_fault(fault, None, None, None, {"jcl_errors": spec.errors})
        res["catalog"] = catalog.view()
        return res

    jd = JobData(catalog, name)
    abended, rcs, results = False, [], {}
    for st in spec.steps:
        sres = {"name": st.name, "pgm": st.pgm, "status": "OK", "rc": 0, "abend": None, "output": "", "steps": 0,
                "cond": st.cond, "if": " AND ".join(("" if b else "NOT ") + c for c, b in st.ifpath),
                "dds": [{"name": d.name or "(concat)", "line": d.line,
                         "type": "INSTREAM" if d.inline is not None else ("DUMMY" if any(v and v.upper() == "DUMMY" for k, v in d.params if k is None) else "DATASET/SYSOUT"),
                         "records": len(d.inline) if d.inline is not None else None,
                         "dsn": next((v for k, v in d.params if k in ("DSN", "DSNAME")), None),
                         "disp": next((v for k, v in d.params if k == "DISP"), None)} for d in st.dds]}
        res["steps"].append(sres)
        tests, flag, _ = parse_cond(st.cond)
        skip = None
        if st.ifpath:
            ic = IfCond(results)
            if not all(ic.test(c) == b for c, b in st.ifpath):
                skip = ("BYPASSED", f"{job_id} IEF202I {name} {st.name} - STEP BYPASSED: IF/THEN/ELSE condition not met.")
        elif abended and flag not in ("EVEN", "ONLY"):
            skip = ("FLUSHED", f"{job_id} IEF272I {name} {st.name} - STEP WAS NOT EXECUTED.")
        if not skip and flag == "ONLY" and not abended:
            skip = ("BYPASSED", f"{job_id} IEF202I {name} {st.name} - STEP BYPASSED: COND=ONLY and no prior abend.")
        if not skip and any(COND_OPS[op](code, rc) for code, op in tests for rc in rcs):
            skip = ("BYPASSED", f"{job_id} IEF202I {name} {st.name} - STEP BYPASSED BECAUSE OF CONDITION CODES.")
        if skip:
            sres["status"] = skip[0]
            log.append(skip[1])
            continue
        fault_obj, snap, source, result, lang = None, None, None, None, PROGRAM_LANG.get(st.pgm)
        try:
            files = jd.alloc(st)
        except DatasetError as e:
            files = {}
            fault_obj = {"kind": "DATASET_NOT_FOUND", "message": str(e), "abend": ABEND_CODES["DATASET_NOT_FOUND"],
                         "line": st.line, "instruction": f"EXEC PGM={st.pgm}"}
        if fault_obj:
            pass
        elif st.pgm == "IEFBR14":
            pass
        elif lang:
            sysin = next(d for d in st.dds if d.name.upper() == "SYSIN" and d.inline is not None)
            source = "\n".join(sysin.inline)
            store = DatasetStore(strict=True)
            for dd_name, (records, mode) in files.items():
                store.attach(dd_name, records, mode)
            result = run_program(lang, source, _parm_max_steps(st.parm), store=store)
            snap = result.get("snapshot") if lang == "asm" else None
            sres["output"], sres["steps"] = result["output"], result["steps"]
            fault_obj = result["fault"]
            if not fault_obj:
                sres["rc"] = result["exit_code"] or 0
        else:
            fault_obj = {"kind": "PROGRAM_NOT_FOUND", "message": f"PGM={st.pgm} not found in the program library",
                         "abend": ABEND_CODES["PROGRAM_NOT_FOUND"], "line": st.line, "instruction": None}
        for (sname, dd_name), recs in jd.sysout.items():
            if sname == st.name and recs:
                sres["output"] += "".join(r + "\n" for r in recs)
                recs.clear()
        jd.finish_step(fault_obj is None)
        results[st.name.upper()] = {"rc": sres["rc"] if not fault_obj else 8, "ran": True, "abend": bool(fault_obj),
                                    "abendcc": fault_obj["abend"] if fault_obj else ""}
        if fault_obj:
            abended = True
            sres.update(status="ABEND", abend=fault_obj["abend"], rc=8)
            res.update(status="ABEND", rc=max(res["rc"], 8))
            res["abends"].append({"step": st.name, "code": fault_obj["abend"], "kind": fault_obj["kind"],
                                  "line": fault_obj.get("line"), "message": fault_obj["message"]})
            log.append(f"{job_id} IEA995I SYMPTOM DUMP OUTPUT  SYSTEM COMPLETION CODE={fault_obj['abend']}")
            log.append(f"{job_id} IEF450I {name} {st.name} - ABEND={fault_obj['abend']} {fault_obj['kind']}")
            extra = {"lang": "jcl"}
            if result:
                extra.update(state=result["state"], stack_trace=result["stack_trace"], trace=result["trace_tail"], output=result["output"])
            if result and res["failed_step"] is None:
                res["failed_step"] = {"name": st.name, "start": sysin.start, "count": len(sysin.inline), "lang": lang,
                                      "source": source, "fault": fault_obj, "cpu": snap, "result": result}
            if not res["dump_id"]:
                record_fault(fault_obj, st.name, snap, source, extra, lang)
        else:
            rcs.append(sres["rc"])
            res["rc"] = max(res["rc"], sres["rc"])
            log.append(f"{job_id} IEF142I {name} {st.name} - STEP WAS EXECUTED - COND CODE {sres['rc']:04d}")
            for line in sres["output"].splitlines():
                log.append(f"{job_id} SYSOUT  {line}")
            for w in (result or {}).get("warnings", []):
                log.append(f"{job_id} IEF451I {st.name} WARNING: {w}")
    if abended:
        jd.rollback()
        log.append(f"{job_id} IEF404I GDG/dataset changes rolled back (job abended)")
    else:
        jd.commit()
    res["lineage"], res["catalog"] = jd.view(), catalog.view()
    if res["status"] == "COMPLETED":
        log.append(f"{job_id} $HASP395 {name:<8} ENDED")
    else:
        log.append(f"{job_id} $HASP395 {name:<8} ENDED - RC={res['rc']:04d}")
    return res
