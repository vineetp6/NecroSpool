"""REXX subset: SAY, assignment, PARSE, IF/THEN/ELSE, DO/END loops, CALL/RETURN, string BIFs.
Uninitialised symbols evaluate to their own name (as in REXX), so arithmetic on them is a data exception."""
from __future__ import annotations

import re

from .common import Abend, BlockInterp, Iterate, Leave, Return, Stop, fmt, normalize, split_top


def statements(src: str) -> list[tuple[int, str]]:
    src = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), src, flags=re.S)
    out = []
    for n, line in enumerate(src.splitlines(), 1):
        for part in split_top(line, ";") if ";" in line else [line.strip()]:
            m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", part)
            if m:
                out.append((n, m.group(1) + ":"))
                part = m.group(2)
            if part.strip():
                out.append((n, part.strip()))
    return normalize(out)


class Rexx(BlockInterp):
    lang = "rexx"
    ident = r"[A-Za-z_@#$!?][\w@#$!?]*"

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.T = statements(source)
        self.vars: dict = {}
        self.args: list[list] = [[]]
        self.labels = {t[:-1].upper(): i for i, (_, t) in enumerate(self.T) if re.fullmatch(r"[A-Za-z_]\w*:", t)}

    def lookup(self, name):
        n = name.upper()
        return self.vars.get(n, n)

    def assign(self, name, v): self.vars[name.upper()] = v

    def call(self, name, args):
        n = name.upper()
        if n in self.labels:
            return self.invoke(n, args)
        if n == "ARG":
            a = self.args[-1]
            return a[int(args[0]) - 1] if args and 0 < int(args[0]) <= len(a) else len(a) if not args else ""
        return super().call(name, args)

    def invoke(self, name, args):
        self.push(name)
        saved = self.vars
        self.args.append(list(args))
        try:
            self.run_range(self.labels[name] + 1, len(self.T))
            result = None
        except Return as r:
            result = r.value
        self.args.pop()
        self.frames.pop()
        self.vars = saved  # PROCEDURE gives the routine its own variable pool
        self.vars["RESULT"] = result if result is not None else "RESULT"
        return result if result is not None else ""

    def execute(self):
        try:
            self.run_range(0, len(self.T))
        except Stop:
            pass

    def unit(self, i):
        if re.fullmatch(r"[A-Za-z_]\w*:", self.T[i][1]):
            return i + 1
        return super().unit(i)

    def template(self, text, names):
        words = fmt(text).split(None, max(len(names) - 1, 0)) if names else []
        for k, nm in enumerate(names):
            if nm != ".":
                self.assign(nm, words[k] if k < len(words) else "")

    def simple(self, t):
        u = t.upper()
        if u == "SAY" or u.startswith("SAY "):
            self.emit((fmt(self.ev(t[4:])) if t[4:].strip() else "") + "\n")
        elif u == "NOP": pass
        elif u == "PROCEDURE" or u.startswith("PROCEDURE "): self.vars = {}
        elif u.startswith("PARSE "):
            m = re.match(r"^PARSE\s+(?:UPPER\s+)?(VAR|VALUE|ARG|PULL)\s*(.*)$", t, re.I)
            if not m: raise Abend("SYNTAX_ERROR", f"Bad PARSE: {t}")
            kind, rest = m.group(1).upper(), m.group(2)
            if kind == "VAR":
                name, _, tpl = rest.partition(" ")
                src = self.lookup(name)
            elif kind == "VALUE":
                expr, tpl = re.split(r"\s+WITH\s+", rest, maxsplit=1, flags=re.I)
                src = self.ev(expr)
            else:
                tpl, src = rest, " ".join(fmt(a) for a in self.args[-1]) if kind == "ARG" else ""
            self.template(src.upper() if re.match(r"^PARSE\s+UPPER", t, re.I) else src, tpl.split())
        elif u.startswith("CALL "):
            m = re.match(r"^CALL\s+(\w+)\s*(.*)$", t, re.I)
            self.call(m.group(1), [self.ev(a) for a in split_top(m.group(2).strip("() "))])
        elif u == "RETURN" or u.startswith("RETURN "): raise Return(self.ev(t[7:]) if t[7:].strip() else None)
        elif u == "EXIT" or u.startswith("EXIT "):
            self.exit_code = int(self.num(self.ev(t[5:]))) if t[5:].strip() else 0
            raise Stop()
        elif u == "LEAVE": raise Leave()
        elif u == "ITERATE": raise Iterate()
        elif m := re.match(r"^([A-Za-z_@#$!?][\w@#$!?]*)\s*=(?!=)\s*(.*)$", t):
            self.assign(m.group(1), self.ev(m.group(2)))
        else:
            raise Abend("SYNTAX_ERROR", f"Unsupported REXX instruction: {t}")

    def view(self):
        return {"vars": dict(self.vars), "stack": [dict(f) for f in reversed(self.frames)], "memory": []}
