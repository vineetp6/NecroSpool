"""COBOL subset: WORKING-STORAGE (PIC 9/X), MOVE/ADD/SUBTRACT/MULTIPLY/DIVIDE/COMPUTE, IF, PERFORM, DISPLAY.

Numeric fields without VALUE start as spaces, so arithmetic on them abends S0C7 like the real thing.
"""
from __future__ import annotations

import math
import re

from .common import Abend, Interp, Stop, truthy

VERBS = {"GOBACK", "EXIT", "CONTINUE", "END-IF", "END-PERFORM", "ELSE", "STOP"}
PHRASES = [(r"\bIS\s+NOT\s+EQUAL\s+TO\b|\bNOT\s+EQUAL\s+TO\b", "<>"), (r"\bIS\s+GREATER\s+THAN\b|\bGREATER\s+THAN\b", ">"),
           (r"\bIS\s+LESS\s+THAN\b|\bLESS\s+THAN\b", "<"), (r"\bIS\s+EQUAL\s+TO\b|\bEQUAL\s+TO\b", "="),
           (r"\bNOT\s*=", "<>"), (r"\bNOT\s*>", "<="), (r"\bNOT\s*<", ">="), (r"\bTHEN\b", "")]


def _expand(pic: str) -> str:
    return re.sub(r"(\w)\((\d+)\)", lambda m: m.group(1) * int(m.group(2)), pic.upper())


class Cobol(Interp):
    lang = "cobol"
    ident = r"[A-Za-z][A-Za-z0-9-]*"

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.fields: dict[str, dict] = {}
        self.vars: dict[str, object] = {}
        self.P: list[tuple[int, str]] = []
        self.paras: dict[str, int] = {}
        mode, off = None, 0
        for n, raw in enumerate(source.splitlines(), 1):
            t = re.sub(r"\s*\*>.*$", "", raw).strip()
            if not t or t.startswith("*"):
                continue
            u = t.upper().rstrip(".")
            if u.startswith("DATA DIVISION"): mode = "data"
            elif u.startswith("PROCEDURE DIVISION"): mode = "proc"
            elif u.endswith(("DIVISION", "SECTION")) or u.startswith(("PROGRAM-ID", "AUTHOR")): continue
            elif mode == "data":
                f = self._decl(n, t.rstrip("."), off)
                off += f["len"] if f else 0
            elif mode == "proc":
                if re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", u) and t.endswith(".") and u not in VERBS:
                    self.paras[u] = len(self.P)
                self.P.append((n, t.rstrip(".")))

    def _decl(self, n, t, off):
        m = re.match(r"^(\d+)\s+([A-Z0-9-]+)(.*)$", t, re.I)
        pic = re.search(r"\bPIC(?:TURE)?\s+(?:IS\s+)?(\S+)", m.group(3), re.I) if m else None
        if not m or not pic or m.group(1) == "88":
            return None
        name, p = m.group(2).upper(), _expand(pic.group(1))
        num = bool(re.fullmatch(r"S?9+(V9+)?", p))
        dec = len(p.split("V")[1]) if num and "V" in p else 0
        digits = p.count("9") - dec if num else len(p)
        val = re.search(r"\bVALUE\s+(?:IS\s+)?(.+)$", m.group(3), re.I)
        v = "" if not val else val.group(1).strip()
        if val and v.upper() in ("ZERO", "ZEROS", "ZEROES"): init = 0
        elif val and v.upper() in ("SPACE", "SPACES"): init = ""
        elif val and v[:1] in "'\"": init = v[1:-1]
        elif val: init = float(v) if "." in v else int(v)
        else: init = ""  # uninitialised storage: spaces
        self.fields[name] = {"num": num, "digits": digits, "dec": dec, "signed": p.startswith("S"), "len": digits + dec if num else len(p),
                             "pic": pic.group(1), "offset": off}
        self.vars[name] = init if num or isinstance(init, str) else str(init)
        return self.fields[name]

    # ---- data access
    def lookup(self, name):
        n = name.upper()
        if n in ("ZERO", "ZEROS", "ZEROES"): return 0
        if n in ("SPACE", "SPACES"): return ""
        f = self.fields.get(n)
        if f is None: raise Abend("UNDEFINED", f"Data name {n} is not defined")
        v = self.vars[n]
        if f["num"] and isinstance(v, str):
            try: return self.num(v)
            except Abend: raise Abend("DATA_EXCEPTION", f"Field {n} (PIC {f['pic']}) holds non-numeric data {v!r}")
        return v

    def store(self, name, v):
        n = name.upper()
        f = self.fields.get(n)
        if f is None: raise Abend("UNDEFINED", f"Data name {n} is not defined")
        if f["num"] and not isinstance(v, str):
            s = 10 ** f["dec"]
            r = abs(math.trunc(v * s)) % 10 ** (f["digits"] + f["dec"])
            r = -r if v < 0 and f["signed"] else r
            v = r // s if not f["dec"] else r / s
        elif not f["num"] and not isinstance(v, str):
            v = str(int(v) if float(v).is_integer() else v)
        self.vars[n] = v if f["num"] else str(v)[:f["len"]]

    def raw(self, text):
        t = text.strip()
        return self.vars[t.upper()] if t.upper() in self.fields else self.ev(t)

    def shown(self, name):
        f, v = self.fields[name], self.vars[name]
        if f["num"] and not isinstance(v, str):
            return str(abs(round(v * 10 ** f["dec"]))).zfill(f["digits"] + f["dec"])
        return str(v)

    # ---- control flow
    def cond(self, t):
        t = re.sub(r"(\S+)\s+IS\s+(NOT\s+)?NUMERIC", lambda m: str(int(self._numeric(m.group(1)) != bool(m.group(2)))), t, flags=re.I)
        for pat, rep in PHRASES:
            t = re.sub(pat, rep, t, flags=re.I)
        return truthy(self.ev(t))

    def _numeric(self, name):
        try: self.num(self.vars[name.upper()]); return True
        except (Abend, KeyError): return False

    def inline(self, u):
        return bool(re.match(r"PERFORM\s+(VARYING\b|UNTIL\b|\S+\s+TIMES$)", u))

    def find(self, i, is_open, closer, mid=None):
        d, els = 0, None
        for j in range(i, len(self.P)):
            u = self.P[j][1].upper()
            if is_open(u): d += 1
            elif u == closer or u.startswith(closer + " "):
                d -= 1
                if d == 0: return els, j
            elif mid and u == mid and d == 1: els = j
        raise Abend("SYNTAX_ERROR", f"line {self.P[i][0]}: missing {closer}")

    def run_range(self, lo, hi):
        i = lo
        while i < hi:
            i = self.unit(i)

    def run_para(self, name):
        if name not in self.paras: raise Abend("UNDEFINED", f"Paragraph {name} is not defined")
        self.push(name)
        s = self.paras[name]
        e = min([v for v in self.paras.values() if v > s] + [len(self.P)])
        self.run_range(s + 1, e)
        self.frames.pop()

    def execute(self):
        if not self.P: raise Abend("SYNTAX_ERROR", "No PROCEDURE DIVISION statements found")
        try: self.run_range(0, len(self.P))
        except Stop: pass

    def unit(self, i):
        n, t = self.P[i]
        u = t.upper()
        if u in self.paras and self.paras[u] == i: return i + 1
        self.tick(n, t)
        if u.startswith("IF "):
            els, end = self.find(i, lambda x: x.startswith("IF "), "END-IF", "ELSE")
            if self.cond(t[3:]): self.run_range(i + 1, els or end)
            elif els: self.run_range(els + 1, end)
            return end + 1
        m = re.match(r"PERFORM\s+(VARYING\s+(\S+)\s+FROM\s+(.+?)\s+BY\s+(.+?)\s+UNTIL\s+(.+)|UNTIL\s+(.+)|(\S+)\s+TIMES)$", t, re.I)
        if m:
            end = self.find(i, self.inline, "END-PERFORM")[1]
            def body():
                self.tick(n, t); self.run_range(i + 1, end)
            if m.group(2):
                self.store(m.group(2), self.ev(m.group(3)))
                while not self.cond(m.group(5)):
                    body(); self.store(m.group(2), self.ev(m.group(2)) + self.ev(m.group(4)))
            elif m.group(6):
                while not self.cond(m.group(6)): body()
            else:
                for _ in range(int(self.num(self.ev(m.group(7))))): body()
            return end + 1
        self.simple(t)
        return i + 1

    def simple(self, t):
        u = t.upper()
        m = re.match(r"PERFORM\s+([A-Z0-9-]+)(?:\s+(\S+)\s+TIMES|\s+UNTIL\s+(.+))?$", u)
        if m:
            if m.group(2):
                for _ in range(int(self.num(self.ev(m.group(2))))): self.run_para(m.group(1))
            elif m.group(3):
                while not self.cond(m.group(3)): self.run_para(m.group(1))
            else:
                self.run_para(m.group(1))
        elif u in ("STOP RUN", "GOBACK", "EXIT PROGRAM"): raise Stop()
        elif u in ("EXIT", "CONTINUE", "END-IF", "END-PERFORM", "ELSE"): pass
        elif u.startswith("DISPLAY "):
            parts = re.findall(r"'[^']*'|\"[^\"]*\"|\S+", t[8:])
            self.emit("".join(p[1:-1] if p[0] in "'\"" else (self.shown(p.upper()) if p.upper() in self.fields else str(self.ev(p)))
                              for p in parts) + "\n")
        elif u.startswith("MOVE "):
            m = re.match(r"MOVE\s+(.+?)\s+TO\s+(.+)$", t, re.I)
            v = self.raw(m.group(1))
            for dst in m.group(2).split(): self.store(dst, v)
        elif u.startswith("COMPUTE "):
            m = re.match(r"COMPUTE\s+(\S+)(?:\s+ROUNDED)?\s*=\s*(.+)$", t, re.I)
            self.store(m.group(1), self.ev(m.group(2)))
        else:
            self.arith_stmt(t)

    def arith_stmt(self, t):
        pats = [(r"ADD\s+(.+?)\s+TO\s+(.+?)(?:\s+GIVING\s+(\S+))?$", "+"), (r"SUBTRACT\s+(.+?)\s+FROM\s+(.+?)(?:\s+GIVING\s+(\S+))?$", "-"),
                (r"MULTIPLY\s+(.+?)\s+BY\s+(.+?)(?:\s+GIVING\s+(\S+))?$", "*"), (r"DIVIDE\s+(.+?)\s+INTO\s+(.+?)(?:\s+GIVING\s+(\S+))?$", "/"),
                (r"DIVIDE\s+(.+?)\s+BY\s+(\S+)\s+GIVING\s+(\S+)$", "b/")]
        for pat, op in pats:
            m = re.match(pat, t, re.I)
            if not m: continue
            a = m.group(1).split()
            val = a[0] if len(a) == 1 else None
            x = self.ev(val) if val else sum(self.num(self.ev(p)) for p in a)
            if op == "b/":
                return self.store(m.group(3), self.arith("/", x, self.ev(m.group(2))))
            for dst in ([m.group(3)] if m.group(3) else m.group(2).split()):
                base = m.group(2).split()[0] if m.group(3) else dst
                cur = self.ev(base)
                self.store(dst, self.arith(op, cur, x))
            return
        raise Abend("SYNTAX_ERROR", f"Unsupported COBOL statement: {t}")

    def view(self):
        shown = {k: self.shown(k) for k in self.fields}
        return {"vars": shown, "stack": [dict(f) for f in reversed(self.frames)],
                "memory": [{"name": k, "offset": f["offset"], "len": f["len"], "pic": f["pic"], "value": shown[k]}
                           for k, f in self.fields.items()]}
