"""Deterministic, line-oriented patchers for common legacy bugs (no LLM, no network).

patch(lang, source, fault) -> (new_source, description) or None. Every patch is re-run by the caller,
so a wrong guess is reported as unverified rather than trusted.
"""
from __future__ import annotations

import re

TAG = "AUTOFIX"
KEYWORDS = {"UNTIL", "WHILE", "NOT", "AND", "OR", "DO", "NULL", "TRUE", "FALSE"}


def _indent(line: str) -> str:
    return re.match(r"^\s*", line).group()


def _insert(lines: list[str], idx: int, new: list[str]) -> None:
    lines[idx:idx] = new


# ------------------------------------------------------------ infinite loops
LOOPS = {  # head regex (group 1 = condition), kind, end regex, increment/decrement templates
    "cobol": (r"^\s*PERFORM\s+UNTIL\s+(.+?)\.?\s*$", "until", r"^\s*END-PERFORM\b", "ADD 1 TO {v}", "SUBTRACT 1 FROM {v}"),
    "pli": (r"^\s*DO\s+WHILE\s*(.+?);?\s*$", "while", r"^\s*END\b", "{v} = {v} + 1;", "{v} = {v} - 1;"),
    "rexx": (r"^\s*do\s+while\s+(.+?)\s*$", "while", r"^\s*end\b", "{v} = {v} + 1", "{v} = {v} - 1"),
    "clist": (r"^\s*DO\s+WHILE\s+(.+?)\s*$", "while", r"^\s*END\b", "SET &{v} = &{v} + 1", "SET &{v} = &{v} - 1"),
    "c": (r"^\s*while\s*\((.+)\)\s*\{?\s*$", "while", None, "{v}++;", "{v}--;"),
}


def _modifies(line: str, v: str) -> bool:
    return bool(re.search(rf"(?<![\w-])&?{re.escape(v)}(?![\w-])\s*(?:=(?!=)|\+\+|--|[-+*/]=)", line, re.I)
                or re.search(rf"\b(?:TO|FROM|GIVING)\s+{re.escape(v)}\b|\bCOMPUTE\s+{re.escape(v)}\b|\bSET\s+&?{re.escape(v)}\b", line, re.I))


def _c_end(lines: list[str], h: int):
    depth, seen = 0, False
    for j in range(h, len(lines)):
        for ch in lines[j]:
            if ch == "{": depth, seen = depth + 1, True
            elif ch == "}": depth -= 1
        if seen and depth == 0: return j
    return None


def fix_loop(lang: str, lines: list[str], fault_line: int):
    head_re, kind, end_re, inc, dec = LOOPS[lang]
    for h in range(min(fault_line, len(lines)) - 1, -1, -1):
        m = re.match(head_re, lines[h], re.I)
        if not m: continue
        end = _c_end(lines, h) if lang == "c" else next((j for j in range(h + 1, len(lines)) if re.match(end_re, lines[j], re.I)), None)
        if end is None or not h < fault_line <= end + 1: continue
        cond = m.group(1)
        for v in re.findall(r"&?([A-Za-z_][\w-]*)", cond):
            if v.upper() in KEYWORDS or _modifies(re.sub(r"\"[^\"]*\"|'[^']*'", "", "\n".join(lines[h + 1:end])), v): continue
            op = re.search(rf"{re.escape(v)}\s*(<=|<|>=|>)", cond)
            if not op: continue
            up = (op.group(1)[0] == "<") == (kind == "while")
            _insert(lines, end, [_indent(lines[h]) + "    " + (inc if up else dec).format(v=v) + "   " + _comment(lang, "loop variable was never updated")])
            return f"Loop at line {h + 1} tests {v} but never changes it. Added {'increment' if up else 'decrement'} of {v}."
    return None


def _comment(lang: str, text: str) -> str:
    body = f"{TAG}: {text}"
    return {"cobol": f"*> {body}", "c": f"// {body}"}.get(lang, f"/* {body} */")

# ------------------------------------------------------------ per language
def _divisor(text: str):
    text = re.sub(r"\"[^\"]*\"|'[^']*'", "", text)
    m = (re.search(r"\bDIVIDE\s+(\S+)\s+INTO\b", text, re.I) or re.search(r"\bDIVIDE\s+\S+\s+BY\s+(\S+)", text, re.I)
         or re.search(r"(?:/|%)\s*&?\(?\s*([A-Za-z_][\w-]*)", text))
    return m.group(1).rstrip(".") if m else None


def patch_cobol(lines, fault):
    k, ln = fault["kind"], fault["line"]
    if k == "DATA_EXCEPTION":
        m = re.search(r"Field (\S+)", fault["message"])
        for i, l in enumerate(lines):
            if m and re.match(rf"^\s*\d+\s+{re.escape(m.group(1))}\s", l, re.I) and "VALUE" not in l.upper():
                lines[i] = re.sub(r"\.?\s*$", " VALUE 0.", l, count=1)
                return f"Field {m.group(1)} had no VALUE clause, so it held spaces. Added VALUE 0."
    if k == "DIVIDE_BY_ZERO" and (d := _divisor(lines[ln - 1])):
        ind = _indent(lines[ln - 1])
        _insert(lines, ln - 1, [f"{ind}IF {d} = 0", f"{ind}    MOVE 1 TO {d}", f"{ind}END-IF"])
        return f"Guarded line {ln}: if {d} is 0 it is set to 1 before dividing (review this default)."
    if k == "SUBSCRIPT_RANGE" and (r := re.search(r"valid range 1\.\.(\d+)", fault["message"])):
        for i in range(ln - 1, -1, -1):  # an off-by-one loop bound: clamp UNTIL i > M to the table size
            m = re.match(r"^(\s*PERFORM\s+VARYING\s+\S+\s+FROM\s+\S+\s+BY\s+\S+\s+UNTIL\s+\S+\s*>\s*)(\d+)(.*)$", lines[i], re.I)
            if m and int(m.group(2)) > int(r.group(1)):
                lines[i] = f"{m.group(1)}{r.group(1)}{m.group(3)}"
                return f"Loop on line {i + 1} ran past the table. Its upper bound is now {r.group(1)}, the OCCURS count."
    if k == "INFINITE_LOOP": return fix_loop("cobol", lines, ln)


def patch_pli(lines, fault):
    k, ln = fault["kind"], fault["line"]
    if k == "DATA_EXCEPTION":
        m = re.search(r"variable (\w+)", fault["message"])
        for i, l in enumerate(lines):
            if m and re.search(rf"\b(?:DCL|DECLARE)\s+{m.group(1)}\b", l, re.I) and "INIT" not in l.upper():
                lines[i] = re.sub(r"\s*;\s*$", " INIT(0);", l)
                return f"{m.group(1)} was declared FIXED DECIMAL without INIT. Added INIT(0)."
    if k == "DIVIDE_BY_ZERO" and (d := _divisor(lines[ln - 1])):
        _insert(lines, ln - 1, [f"{_indent(lines[ln - 1])}IF {d} = 0 THEN {d} = 1;   /* {TAG} */"])
        return f"Guarded line {ln}: if {d} is 0 it is set to 1 before dividing (review this default)."
    if k == "SUBSCRIPT_RANGE" and (r := re.search(r"\(1:(\d+)\)", fault["message"])):
        for i in range(ln - 1, -1, -1):
            m = re.match(r"^(\s*DO\s+\w+\s*=\s*\d+\s+TO\s+)(\d+)(.*)$", lines[i], re.I)
            if m and int(m.group(2)) > int(r.group(1)):
                lines[i] = f"{m.group(1)}{r.group(1)}{m.group(3)}"
                return f"Loop on line {i + 1} ran past the array. Its upper bound is now {r.group(1)}, the declared size."
    if k == "INFINITE_LOOP": return fix_loop("pli", lines, ln)


def _patch_script(lang, lines, fault, guard, init):
    k, ln = fault["kind"], fault["line"]
    if k == "DIVIDE_BY_ZERO" and (d := _divisor(lines[ln - 1])):
        _insert(lines, ln - 1, [f"{_indent(lines[ln - 1])}{guard.format(v=d)}"])
        return f"Guarded line {ln}: if {d} is 0 it is set to 1 before dividing (review this default)."
    if k in ("DATA_EXCEPTION", "UNDEFINED"):
        m = re.search(r"'([\w.]+)' is not numeric|&(\w+) has no value", fault["message"])
        bad = (m.group(1) or m.group(2)) if m else None
        if not bad: return None
        for i, l in enumerate(lines):  # a variable assigned text instead of a number
            n = re.match(rf"^(\s*(?:SET\s+&?)?\w+\s*=\s*)['\"]?{re.escape(bad)}['\"]?\s*$", l, re.I)
            if n:
                lines[i] = n.group(1) + "0"
                return f"Replaced non-numeric value {bad} with 0 on line {i + 1}."
        _insert(lines, ln - 1, [f"{_indent(lines[ln - 1])}{init.format(v=bad)}"])
        return f"{bad} was used before it was set. Initialised it to 0 before line {ln}."
    if k == "INFINITE_LOOP": return fix_loop(lang, lines, ln)


def patch_rexx(lines, fault):
    return _patch_script("rexx", lines, fault, f"if {{v}} = 0 then {{v}} = 1   /* {TAG} */", f"{{v}} = 0   /* {TAG} */")


def patch_clist(lines, fault):
    return _patch_script("clist", lines, fault, f"IF &{{v}} = 0 THEN SET &{{v}} = 1   /* {TAG} */", f"SET &{{v}} = 0   /* {TAG} */")


def patch_c(lines, fault):
    k, ln = fault["kind"], fault["line"]
    if k == "INVALID_POINTER":
        for i in range(ln - 1, -1, -1):  # NULL-initialised pointer: point it at a real variable
            m = re.match(r"^(\s*)int\s*\*\s*(\w+)\s*=\s*(?:NULL|0)\s*;", lines[i])
            if m:
                lines[i:i + 1] = [f"{m.group(1)}int {m.group(2)}_buf = 0;   // {TAG}", f"{m.group(1)}int *{m.group(2)} = &{m.group(2)}_buf;"]
                return f"Pointer {m.group(2)} was NULL. It now points at a local variable."
    if k == "HEAP_ERROR" and "Double free" in fault["message"]:
        lines[ln - 1] = f"{_indent(lines[ln - 1])}// {TAG}: removed double free: {lines[ln - 1].strip()}"
        return f"Line {ln} freed a block that was already freed. Removed the second free()."
    if k == "INVALID_POINTER" and (f := re.search(r"freed at line (\d+)", fault["message"])) and int(f.group(1)) < ln:
        fl = int(f.group(1))
        moved = lines[fl - 1].strip()
        _insert(lines, ln, [f"{_indent(lines[ln - 1])}{moved}   // {TAG}: free moved after the last use"])
        lines[fl - 1] = f"{_indent(lines[fl - 1])}// {TAG}: free moved below line {ln}"
        return f"The block was used on line {ln} after the free() on line {fl}. Moved the free() to after the use."
    if k == "DIVIDE_BY_ZERO" and (d := _divisor(lines[ln - 1])):
        _insert(lines, ln - 1, [f"{_indent(lines[ln - 1])}if ({d} == 0) {d} = 1;   // {TAG}"])
        return f"Guarded line {ln}: if {d} is 0 it is set to 1 before dividing (review this default)."
    if k == "INFINITE_LOOP": return fix_loop("c", lines, ln)


def patch_hlasm(lines, fault):
    ln = fault["line"]
    m = re.match(r"^(\S+)?\s+DR\s+R?(\d+)\s*,\s*R?(\d+)", lines[ln - 1] if ln else "", re.I)
    if fault["kind"] == "DIVIDE_BY_ZERO" and m:
        label, reg, tag = m.group(1), f"R{m.group(3)}", f"DIVOK{ln}"[:8]
        rest = re.sub(r"^\S+", "", lines[ln - 1])
        lines[ln - 1:ln] = [f"{label or '':<9}LTR   {reg},{reg}      {TAG}: guard zero divisor", f"         BNZ   {tag}",
                            f"         LA    {reg},1", f"{tag:<9}{rest.strip()}"]
        return f"Guarded line {ln}: if {reg} is 0 it is set to 1 before DR (review this default)."


PATCHERS = {"cobol": patch_cobol, "pli": patch_pli, "rexx": patch_rexx, "clist": patch_clist, "c": patch_c, "hlasm": patch_hlasm}


def patch(lang: str, source: str, fault: dict):
    fn = PATCHERS.get(lang)
    if not fn or not fault or not fault.get("line"): return None
    lines = source.split("\n")
    if fault["line"] > len(lines): return None
    desc = fn(lines, fault)
    return ("\n".join(lines), desc) if desc else None
