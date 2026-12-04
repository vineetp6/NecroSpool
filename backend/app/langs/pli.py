"""PL/I subset: DECLARE (FIXED DEC/BIN, CHAR, arrays, INIT), assignment, DO/END loops, IF/THEN/ELSE,
PUT LIST, internal PROCEDUREs with CALL. Uninitialised FIXED DECIMAL data abends S0C7 on use."""
from __future__ import annotations

import re

from .common import Abend, BlockInterp, Iterate, Leave, Return, Stop, fmt, normalize, split_top
from .plicond import PliConditions, label_entries, split_on


def _statements(src: str) -> list[tuple[int, str]]:
    src = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), src, flags=re.S)
    out, cur, line, start, q = [], [], 1, None, None
    for ch in src:
        if ch == "\n":
            line += 1
        if q:
            q = None if ch == q else q
        elif ch in "'\"":
            q = ch
        elif ch == ";":
            out.append((start or line, "".join(cur).strip())); cur, start = [], None
            continue
        if start is None and not ch.isspace():
            start = line
        cur.append(ch)
    return [(n, t) for n, t in out if t]


class PLI(PliConditions, BlockInterp):
    lang = "pli"

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.init_cond()
        self.T, self.labels = label_entries(split_on(normalize(_statements(source))))
        self.vars: dict = {}
        self.kind: dict = {}
        self.layout: list = []
        self.procs: dict[str, int] = {}
        off = 0
        for i, (n, t) in enumerate(self.T):
            m = re.match(r"^(?:DCL|DECLARE)\s+(.*)$", t, re.I)
            if m:
                for d in split_top(m.group(1)):
                    off += self._declare(d, off)
            m = re.match(r"^(\w+)\s*:\s*PROC", t, re.I)
            if m:
                self.procs[m.group(1).upper()] = i

    def _declare(self, d: str, off: int) -> int:
        m = re.match(r"^(\w+)\s*(?:\((\d+)\))?\s*(.*)$", d)
        name, dims, attrs = m.group(1).upper(), m.group(2), m.group(3)
        ini = re.search(r"\bINIT(?:IAL)?\s*\((.*)\)", attrs, re.I)
        ch = re.search(r"\bCHAR(?:ACTER)?\s*\((\d+)\)", attrs, re.I)
        kind = "char" if ch else "dec" if re.search(r"\bDEC(IMAL)?\b", attrs, re.I) else "bin"
        size = int(ch.group(1)) if ch else 4
        zero = "" if kind in ("char", "dec") else 0
        first = self.ev(ini.group(1)) if ini else zero
        self.kind[name] = kind
        self.vars[name] = [first if ini else zero for _ in range(int(dims))] if dims else first
        self.layout.append({"name": name, "offset": off, "len": size * int(dims or 1), "pic": attrs.strip()})
        return size * int(dims or 1)

    def opens(self, u): return bool(re.match(r"^(\w+\s*:\s*PROC|BEGIN\b)", u))

    def lookup(self, name):
        n = name.upper()
        if n not in self.vars: raise Abend("UNDEFINED", f"Variable {n} is not declared")
        v = self.vars[n]
        if self.kind[n] == "dec" and isinstance(v, str):
            try: return self.num(v)
            except Abend: raise Abend("DATA_EXCEPTION", f"FIXED DECIMAL variable {n} holds invalid data {v!r}")
        return v

    def call(self, name, args):
        n = name.upper()
        if n in self.vars and isinstance(self.vars[n], list):
            i = int(self.num(args[0]))
            if not 1 <= i <= len(self.vars[n]): self.raise_cond("SUBSCRIPTRANGE", f"Subscript {i} out of range for {n}(1:{len(self.vars[n])})")
            return self.vars[n][i - 1]
        return super().call(name, args)

    def assign(self, name, v, idx=None):
        n = name.upper()
        if n not in self.vars: raise Abend("UNDEFINED", f"Variable {n} is not declared")
        v = fmt(v) if self.kind[n] == "char" else v
        if self.kind[n] in ("dec", "bin") and isinstance(v, str): v = self.num(v)  # CONVERSION if not numeric
        if idx is None: self.vars[n] = v
        else:
            if not 1 <= idx <= len(self.vars[n]): self.raise_cond("SUBSCRIPTRANGE", f"Subscript {idx} out of range for {n}(1:{len(self.vars[n])})")
            self.vars[n][idx - 1] = v

    def execute(self):
        main = next((i for i, (_, t) in enumerate(self.T) if re.search(r"OPTIONS\s*\(\s*MAIN", t, re.I)), None)
        if main is None and self.procs:
            main = min(self.procs.values())
        try:
            if main is None: self.run_range(0, len(self.T))
            else: self.run_range(main + 1, self.match_end(main))
        except Stop:
            pass

    def simple(self, t):
        u = t.upper()
        m = re.match(r"^PUT\s+(?:SKIP\s*(?:\(\d+\))?\s*)?(?:LIST\s*\((.*)\))?$", t, re.I)
        if m:
            self.emit(" ".join(fmt(self.ev(a)) for a in split_top(m.group(1) or "")) + "\n")
        elif re.match(r"^(DCL|DECLARE)\b", u): pass
        elif m := re.match(r"^CALL\s+(\w+)", t, re.I):
            name = m.group(1).upper()
            if name not in self.procs: raise Abend("UNDEFINED", f"Procedure {name} is not defined")
            self.push(name)
            try: self.run_range(self.procs[name] + 1, self.match_end(self.procs[name]))
            except Return: pass
            self.frames.pop()
        elif u in ("STOP", "EXIT"): raise Stop()
        elif u == "RETURN": raise Return()
        elif u == "LEAVE": raise Leave()
        elif u == "ITERATE": raise Iterate()
        elif u == "NULL" or u.startswith("END"): pass
        elif self.cond_stmt(t): pass
        elif m := re.match(r"^(\w+)\s*(?:\((.+?)\))?\s*=(?!=)\s*(.+)$", t):
            idx = int(self.num(self.ev(m.group(2)))) if m.group(2) else None
            self.assign(m.group(1), self.ev(m.group(3)), idx)
        else:
            raise Abend("SYNTAX_ERROR", f"Unsupported PL/I statement: {t}")

    def view(self):
        return {"vars": {k: (list(v) if isinstance(v, list) else v) for k, v in self.vars.items()},
                "stack": [dict(f) for f in reversed(self.frames)],
                "handlers": {c: self.T[h][0] for c, h in self.handlers.items()},
                "files": [{"name": k, "mode": f["mode"], "position": f["pos"], "records": len(f["data"])} for k, f in self.pfiles.items()],
                "memory": [dict(l, value=str(self.vars[l["name"]])) for l in self.layout]}
