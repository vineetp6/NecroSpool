"""JCL PROC support: inline //name PROC ... //PEND definitions and a few cataloged mock PROCs.

Expansion is textual and happens before parsing. Every expanded record keeps the line number of the
EXEC that called the PROC, so errors and in-stream data offsets still point into the user's deck.
"""
from __future__ import annotations

import re

from .jclutil import err, params, split_field

RESERVED = {"PGM", "PARM", "COND", "REGION", "TIME", "PROC"}
CATALOG_PROCS = {
    "RUNASM": {"params": {"MAXS": "100000"}, "body": ["//RUN      EXEC PGM=ASM86,PARM='MAXSTEPS=&MAXS'"]},
    "RUNCOB": {"params": {}, "body": ["//RUN      EXEC PGM=COBOL"]},
    "RUNPLI": {"params": {}, "body": ["//RUN      EXEC PGM=PLI"]},
    "RUNC": {"params": {}, "body": ["//RUN      EXEC PGM=CC"]},
    "NEWGEN": {"params": {"GDG": "PAYROLL.BACKUP"},
               "body": ["//ALLOC    EXEC PGM=IEFBR14", "//NEWGEN   DD DSN=&GDG.(+1),DISP=(NEW,CATLG)"]},
    "PAYRUN": {"params": {"PGMNAME": "COBOL", "OUT": "PAYROLL.WORK"},
               "body": ["//EXTRACT  EXEC PGM=&PGMNAME", "//OUTFILE  DD DSN=&OUT,DISP=(NEW,PASS)",
                        "//REPORT   EXEC PGM=&PGMNAME", "//INFILE   DD DSN=&OUT,DISP=(OLD,DELETE)"]},
}
SYMBOL = re.compile(r"(?<!&)&([A-Za-z@#$][A-Za-z0-9@#$]*)\.?")


def _join(lines: list[str], i: int):
    """Operands of the EXEC at lines[i], following continuation records. Returns (operands, extra_lines)."""
    m = re.match(r"^//(\S*)\s+EXEC\s+(.*)$", lines[i], re.I)
    operands, _c, _ok = split_field(m.group(2))
    j = i + 1
    while operands.endswith(",") and j < len(lines) and re.match(r"^// +\S", lines[j]):
        operands += split_field(lines[j][2:].strip())[0]
        j += 1
    return m.group(1), operands, j - i - 1


def _substitute(text: str, values: dict, unresolved: set) -> str:
    def rep(m):
        v = values.get(m.group(1).upper())
        if v is None:
            unresolved.add(m.group(1))
            return m.group(0)
        return v
    return SYMBOL.sub(rep, text)


def expand_procs(lines: list[str]):
    """Returns (records [(line_no, text)], errors, expansions)."""
    errors, expansions, procs = [], [], {}
    keep: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):  # pass A: pull out inline definitions
        m = re.match(r"^//(\S*)\s+PROC\b\s*(.*)$", lines[i], re.I)
        if not m:
            keep.append((i + 1, lines[i]))
            i += 1
            continue
        start, body, j = i + 1, [], i + 1
        while j < len(lines) and not re.match(r"^//\S*\s+PEND\b", lines[j], re.I):
            body.append(lines[j])
            j += 1
        if j >= len(lines):
            errors.append(err(start, "PROC_NO_PEND", "IEFC640I", f"PROC {m.group(1)} has no //PEND statement"))
        defaults = {k: v.strip("'") for k, v in params(split_field(m.group(2))[0]) if k}
        procs[m.group(1).upper()] = {"params": defaults, "body": body, "line": start}
        i = j + 1
    out: list[tuple[int, str]] = []
    texts = [t for _, t in keep]
    k = 0
    while k < len(keep):  # pass B: expand EXEC PROC calls
        ln, text = keep[k]
        if not re.match(r"^//\S*\s+EXEC\s+\S", text, re.I):
            out.append((ln, text))
            k += 1
            continue
        name, operands, extra = _join(texts, k)
        plist = params(operands)
        ref = next((v for key, v in plist if key == "PROC"), None)
        if ref is None and plist and plist[0][0] is None and plist[0][1].upper() in {*procs, *CATALOG_PROCS} \
                and not any(key == "PGM" for key, _ in plist):
            ref = plist[0][1]
        if ref is None:
            out.append((ln, text))
            k += 1
            continue
        proc = procs.get(ref.upper()) or CATALOG_PROCS.get(ref.upper())
        k += 1 + extra
        if proc is None:
            errors.append(err(ln, "PROC_NOT_FOUND", "IEFC641I", f"PROC '{ref}' is not defined or cataloged", proc=ref))
            continue
        values = {**{a.upper(): b for a, b in proc["params"].items()},
                  **{key: v.strip("'") for key, v in plist if key and key not in RESERVED}}
        call = (name or ref)[:8].upper()
        unresolved: set = set()
        n = 0
        for body_line in proc["body"]:
            t = _substitute(body_line, values, unresolved)
            m = re.match(r"^//(\S*)(\s+EXEC\b.*)$", t, re.I)
            if m:
                n += 1
                t = f"//{call}.{m.group(1) or f'STEP{n:02d}'}{m.group(2)}"
            out.append((ln, t))
        expansions.append({"call": call, "proc": ref.upper(), "line": ln, "params": values})
        if unresolved:
            errors.append(err(ln, "UNRESOLVED_SYMBOL", "IEFC642I",
                              "unresolved symbolic parameter(s): " + ", ".join("&" + s for s in sorted(unresolved)),
                              symbols=sorted(unresolved), proc=ref.upper()))
    return out, errors, expansions
