"""C source preprocessing: comments/#define removal, statement splitting, and control-header normalisation."""
from __future__ import annotations

import re

RET = r"(?:(?:const|static|unsigned|signed)\s+)*(?:int|char|long|short|float|double|void)"
ID = r"[A-Za-z_]\w*"
HEADER = re.compile(r"^(if|while|for)\s*\(")


def _clean(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), src, flags=re.S)
    src = re.sub(r"//[^\n]*", "", src)
    defs = {}
    src = re.sub(r"^[ \t]*#define[ \t]+(\w+)[ \t]+(.+)$", lambda m: defs.setdefault(m.group(1), m.group(2).strip()) and "", src, flags=re.M)
    src = re.sub(r"^[ \t]*#.*$", "", src, flags=re.M)
    for k, v in defs.items():
        src = re.sub(rf"\b{k}\b", v, src)
    return src


def _split(src: str) -> list[tuple[int, str]]:
    out, cur, line, start, q, depth, ib = [], [], 1, None, None, 0, 0
    for ch in src:
        if ch == "\n":
            line += 1
        if q:
            cur.append(ch)
            if ch == q and cur[-2:-1] != ["\\"]: q = None
            continue
        if ch in "'\"": q = ch
        elif ch == "(": depth += 1
        elif ch == ")": depth -= 1
        elif ib or (ch == "{" and "".join(cur).rstrip().endswith("=")): ib += (ch == "{") - (ch == "}")
        elif depth == 0 and ch in ";{}":
            txt = "".join(cur).strip()
            if txt: out.append((start or line, txt))
            elif ch == ";" and out and (HEADER.match(out[-1][1]) or out[-1][1] == "else"): out.append((line, ";"))
            if ch in "{}": out.append((line, ch))
            cur, start = [], None
            continue
        if start is None and not ch.isspace(): start = line
        cur.append(ch)
    return out


def _norm(entries):
    out = []
    for n, t in entries:
        m = re.match(r"^else\b\s*(.*)$", t)
        if m:
            out.append((n, "else"))
            out += _norm([(n, m.group(1))]) if m.group(1) else []
        elif HEADER.match(t):
            d = 0
            for k, ch in enumerate(t):
                d += (ch == "(") - (ch == ")")
                if ch == ")" and d == 0: break
            out.append((n, t[:k + 1]))
            out += _norm([(n, t[k + 1:].strip())]) if t[k + 1:].strip() else []
        else:
            out.append((n, t))
    return out
