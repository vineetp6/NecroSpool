"""COBOL subset: WORKING-STORAGE (PIC 9/X), OCCURS tables, sequential files, MOVE/ADD/SUBTRACT/MULTIPLY/DIVIDE/
COMPUTE, IF, PERFORM, DISPLAY.

Numeric fields without VALUE start as spaces, so arithmetic on them abends S0C7 like the real thing.
Table subscripts are 1-based and range-checked (S0C4). File I/O lives in cobfile.py.
"""
from __future__ import annotations

import math
import re

from .cobfile import CobolFiles
from .common import Abend, Interp, Stop, truthy

VERBS = {"GOBACK", "EXIT", "CONTINUE", "END-IF", "END-PERFORM", "END-READ", "ELSE", "STOP"}
PHRASES = [(r"\bIS\s+NOT\s+EQUAL\s+TO\b|\bNOT\s+EQUAL\s+TO\b", "<>"), (r"\bIS\s+GREATER\s+THAN\b|\bGREATER\s+THAN\b", ">"),
           (r"\bIS\s+LESS\s+THAN\b|\bLESS\s+THAN\b", "<"), (r"\bIS\s+EQUAL\s+TO\b|\bEQUAL\s+TO\b", "="),
           (r"\bNOT\s*=", "<>"), (r"\bNOT\s*>", "<="), (r"\bNOT\s*<", ">="), (r"\bTHEN\b", "")]
REF = re.compile(r"^([A-Za-z][\w-]*)\((.+)\)$")


def _expand(pic: str) -> str:
    return re.sub(r"(\w)\((\d+)\)", lambda m: m.group(1) * int(m.group(2)), pic.upper())


class Cobol(CobolFiles, Interp):
    lang = "cobol"
    ident = r"[A-Za-z][A-Za-z0-9-]*"

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.fields: dict[str, dict] = {}
        self.vars: dict[str, object] = {}
        self.P: list[tuple[int, str]] = []
        self.paras: dict[str, int] = {}
        self.init_files()
        mode, off, cur_fd, cur_group, fc = None, 0, None, None, []
        for n, raw in enumerate(source.splitlines(), 1):
            t = re.sub(r"\s*\*>.*$", "", raw).strip()
            if not t or t.startswith("*"):
                continue
            u = t.upper().rstrip(".")
            if u.startswith("ENVIRONMENT DIVISION"): mode = "env"
            elif u == "FILE-CONTROL": mode = "fc"
            elif u.startswith("DATA DIVISION"): mode = "data"
            elif u.startswith("PROCEDURE DIVISION"): mode = "proc"
            elif u.endswith(("DIVISION", "SECTION")) or u.startswith(("PROGRAM-ID", "AUTHOR")): continue
            elif mode == "fc": fc.append(t)
            elif mode == "data":
                fd = re.match(r"^FD\s+(\S+)", t, re.I)
                if fd:
                    cur_fd, cur_group = fd.group(1).rstrip(".").upper(), None
                    continue
                f = self._decl(n, t.rstrip("."), off)
                off += f["len"] * f.get("occurs", 1) if f else 0
                lv = re.match(r"^(\d+)\s+([A-Z0-9-]+)", t, re.I)
                if lv and int(lv.group(1)) == 1:
                    cur_group = None if f else lv.group(2).upper()
                    if not f: self.groups[cur_group] = []
                    if cur_fd and cur_fd not in self.fd_rec: self.fd_rec[cur_fd] = lv.group(2).upper()
                elif lv and f and cur_group in self.groups:
                    self.groups[cur_group].append(lv.group(2).upper())
            elif mode == "proc":
                if re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", u) and t.endswith(".") and u not in VERBS:
                    self.paras[u] = len(self.P)
                self.P.append((n, t.rstrip(".")))
        self.parse_select(" ".join(fc))
        self.link_records()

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
        init = init if num or isinstance(init, str) else str(init)
        occ = re.search(r"\bOCCURS\s+(\d+)", m.group(3), re.I)
        self.fields[name] = {"num": num, "digits": digits, "dec": dec, "signed": p.startswith("S"), "len": digits + dec if num else len(p),
                             "pic": pic.group(1), "offset": off}
        if occ:
            self.fields[name]["occurs"] = int(occ.group(1))
            self.vars[name] = [init] * int(occ.group(1))
            ix = re.search(r"INDEXED\s+BY\s+([A-Z0-9-]+)", m.group(3), re.I)
            if ix:
                self.fields[ix.group(1).upper()] = {"num": True, "digits": 4, "dec": 0, "signed": False, "len": 4, "pic": "9(4)", "offset": off}
                self.vars[ix.group(1).upper()] = 1
        else:
            self.vars[name] = init
        return self.fields[name]

    # ---- data access
    def _valid(self, n, v):
        f = self.fields[n]
        if f["num"] and isinstance(v, str):
            try: return self.num(v)
            except Abend: raise Abend("DATA_EXCEPTION", f"Field {n} (PIC {f['pic']}) holds non-numeric data {v!r}")
        return v

    def _slot(self, n, idx):
        occ = self.fields[n].get("occurs")
        if not occ: raise Abend("SYNTAX_ERROR", f"{n} is not a table, it cannot be subscripted")
        i = int(self.num(idx))
        if not 1 <= i <= occ:
            raise Abend("SUBSCRIPT_RANGE", f"Subscript {i} is out of range for {n} (valid range 1..{occ})")
        return i - 1

    def lookup(self, name):
        n = name.upper()
        if n in ("ZERO", "ZEROS", "ZEROES"): return 0
        if n in ("SPACE", "SPACES"): return ""
        if n not in self.fields: raise Abend("UNDEFINED", f"Data name {n} is not defined")
        if self.fields[n].get("occurs"): raise Abend("SYNTAX_ERROR", f"{n} is a table: a subscript is required")
        return self._valid(n, self.vars[n])

    def call(self, name, args):
        n = name.upper()
        if n in self.fields and self.fields[n].get("occurs"):
            return self._valid(n, self.vars[n][self._slot(n, args[0])])
        return super().call(name, args)

    def store(self, ref, v):
        m = REF.match(ref.strip())
        n, idx = (m.group(1).upper(), self.ev(m.group(2))) if m else (ref.strip().upper(), None)
        f = self.fields.get(n)
        if f is None: raise Abend("UNDEFINED", f"Data name {n} is not defined")
        if f["num"] and not isinstance(v, str):
            s = 10 ** f["dec"]
            r = abs(math.trunc(v * s)) % 10 ** (f["digits"] + f["dec"])
            r = -r if v < 0 and f["signed"] else r
            v = r // s if not f["dec"] else r / s
        elif not f["num"] and not isinstance(v, str):
            v = str(int(v) if float(v).is_integer() else v)
        v = v if f["num"] else str(v)[:f["len"]]
        if idx is not None: self.vars[n][self._slot(n, idx)] = v
        elif f.get("occurs"): self.vars[n] = [v] * f["occurs"]  # MOVE x TO table fills every element
        else: self.vars[n] = v

    def raw(self, text):
        t = text.strip()
        m = REF.match(t)
        if m and m.group(1).upper() in self.fields: return self.vars[m.group(1).upper()][self._slot(m.group(1).upper(), self.ev(m.group(2)))]
        return self.vars[t.upper()] if t.upper() in self.fields else self.ev(t)

    def _fmt(self, n, v):
        f = self.fields[n]
        if f["num"] and not isinstance(v, str):
            return str(abs(round(v * 10 ** f["dec"]))).zfill(f["digits"] + f["dec"])
        return str(v)

    def shown(self, name):
        v = self.vars[name]
        return [self._fmt(name, x) for x in v] if isinstance(v, list) else self._fmt(name, v)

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

    def read_unit(self, i):
        """READ f [INTO x] [AT END ...] [NOT AT END ...] [END-READ]; clauses may follow on later lines."""
        n, t = self.P[i]
        m = re.match(r"READ\s+(\S+?)(?:\s+INTO\s+(\S+?))?(\s+(?:NOT\s+)?AT\s+END\b.*)?$", t, re.I)
        if not m: raise Abend("SYNTAX_ERROR", f"line {n}: cannot parse READ statement")
        parts, j = ([m.group(3).strip()] if m.group(3) else []), i + 1
        nxt = self.P[j][1].upper() if j < len(self.P) else ""
        if nxt == "END-READ" and parts: j += 1
        elif (parts and nxt.startswith("NOT AT END")) or (not parts and nxt.startswith(("AT END", "NOT AT END"))):
            while True:
                if j >= len(self.P): raise Abend("SYNTAX_ERROR", f"line {n}: READ ... AT END has no END-READ")
                s = self.P[j][1]
                j += 1
                if s.upper() == "END-READ": break
                parts.append(s)
        at_end, not_end, cur = [], [], None
        for p in parts:
            mm = re.match(r"(NOT\s+)?AT\s+END\b\s*(.*)$", p, re.I)
            if mm:
                cur = not_end if mm.group(1) else at_end
                if mm.group(2): cur.append(mm.group(2))
            elif cur is not None: cur.append(p)
        eof = self.f_read(m.group(1))
        f = self._file(m.group(1))
        if not eof and m.group(2): self.store(m.group(2), self.record_text(f).rstrip())
        if eof and not f["status"] and not at_end:
            raise Abend("FILE_ERROR", f"READ of {m.group(1)} reached end of file and the statement has no AT END clause")
        for s in (at_end if eof else not_end):
            self.tick(n, s)
            self.simple(s)
        return j

    def unit(self, i):
        n, t = self.P[i]
        u = t.upper()
        if u in self.paras and self.paras[u] == i: return i + 1
        self.tick(n, t)
        if u.startswith("READ "): return self.read_unit(i)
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
        elif u in ("EXIT", "CONTINUE", "END-IF", "END-PERFORM", "END-READ", "ELSE"): pass
        elif u.startswith("DISPLAY "):
            parts = re.findall(r"'[^']*'|\"[^\"]*\"|[\w-]+\([^)]*\)|\S+", t[8:])
            self.emit("".join(self._display(p) for p in parts) + "\n")
        elif u.startswith("MOVE "):
            m = re.match(r"MOVE\s+(.+?)\s+TO\s+(.+)$", t, re.I)
            v = self.raw(m.group(1))
            for dst in m.group(2).split(): self.store(dst, v)
        elif u.startswith("COMPUTE "):
            m = re.match(r"COMPUTE\s+(\S+)(?:\s+ROUNDED)?\s*=\s*(.+)$", t, re.I)
            self.store(m.group(1), self.ev(m.group(2)))
        elif u.startswith("OPEN "):
            for mode, names in re.findall(r"(INPUT|OUTPUT|EXTEND)\s+((?:(?!\b(?:INPUT|OUTPUT|EXTEND)\b)\S+\s*)+)", u):
                self.f_open(mode, names.split())
        elif u.startswith("CLOSE "): self.f_close(u[6:].split())
        elif u.startswith("WRITE "):
            m = re.match(r"WRITE\s+(\S+)(?:\s+FROM\s+(\S+))?$", t, re.I)
            self.f_write(m.group(1), self.raw(m.group(2)) if m.group(2) else None)
        else:
            self.arith_stmt(t)

    def _display(self, p):
        if p[0] in "'\"": return p[1:-1]
        m = REF.match(p)
        if m and m.group(1).upper() in self.fields:
            n = m.group(1).upper()
            return self._fmt(n, self.vars[n][self._slot(n, self.ev(m.group(2)))])
        return self.shown(p.upper()) if p.upper() in self.fields else str(self.ev(p))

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
        return {"vars": shown, "stack": [dict(f) for f in reversed(self.frames)], "files": self.files_view(),
                "memory": [{"name": k, "offset": f["offset"], "len": f["len"] * f.get("occurs", 1),
                            "pic": f["pic"] + (f" OCCURS {f['occurs']}" if f.get("occurs") else ""), "value": str(shown[k])}
                           for k, f in self.fields.items()]}
