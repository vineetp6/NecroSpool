"""Sandboxed legacy ANSI C subset: int/char/long/float scalars, arrays, pointers, loops, functions, printf.

Memory is a word-addressed dict (one cell per element). Unmapped addresses, NULL, and cells freed when a
function returns raise S0C4. Call frames are tracked so recursion without a base case ends in S878.
"""
from __future__ import annotations

import re

from .common import Abend, Interp, Iterate, Leave, Return, split_top, truthy
from .cparse import HEADER, ID, RET, _clean, _norm, _split

class C(Interp):
    lang, cstyle, ci, ident = "c", True, False, ID

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.T = _norm(_split(_clean(source)))
        self.mem: dict[int, int] = {}
        self.nxt = 0x1000
        self.glob: dict = {}
        self.funcs: dict = {}
        self.inits: list = []
        i = 0
        while i < len(self.T):
            n, t = self.T[i]
            m = re.match(rf"^{RET}\s*\**\s*({ID})\s*\((.*)\)$", t)
            if m and i + 1 < len(self.T) and self.T[i + 1][1] == "{":
                end = self.bend(i + 1)
                self.funcs[m.group(1)] = (m.group(2), i + 1, end)
                i = end + 1
                continue
            if t not in ("{", "}") and not m:
                self.inits.append((n, t))
            i += 1

    def bend(self, i):
        d = 0
        for j in range(i, len(self.T)):
            d += (self.T[j][1] == "{") - (self.T[j][1] == "}")
            if d == 0: return j
        raise Abend("SYNTAX_ERROR", f"line {self.T[i][0]}: unbalanced braces")

    # ---- memory
    def alloc(self, n, init=0):
        a = self.nxt
        for k in range(n): self.mem[a + k] = init
        self.nxt += n + 1  # one unmapped guard cell after every object
        return a

    def intern(self, s):
        a = self.alloc(len(s) + 1)
        for k, ch in enumerate(s): self.mem[a + k] = ord(ch)
        return a

    def rd(self, a):
        a = int(a)
        if a not in self.mem: raise Abend("INVALID_POINTER", "NULL pointer dereference" if a == 0 else f"Invalid storage address 0x{a:04X}")
        return self.mem[a]

    def wr(self, a, v):
        a = int(a)
        if a not in self.mem: raise Abend("INVALID_POINTER", "Store through NULL pointer" if a == 0 else f"Invalid storage address 0x{a:04X}")
        self.mem[a] = self.intern(v) if isinstance(v, str) else v

    def var(self, name):
        return (self.frames[-1]["vars"] if self.frames else {}).get(name) or self.glob.get(name)

    def scope(self): return self.frames[-1]["vars"] if self.frames else self.glob

    def lookup(self, name):
        v = self.var(name)
        if v is None:
            if name == "NULL": return 0
            raise Abend("UNDEFINED", f"Identifier {name} is not declared")
        return v[0] if v[2] else self.rd(v[0])

    def addr(self, name):
        v = self.var(name)
        if v is None: raise Abend("UNDEFINED", f"Identifier {name} is not declared")
        return v[0]

    def deref(self, v): return self.rd(self.num(v))
    def index(self, name, i): return self.rd(int(self.lookup(name)) + int(self.num(i)))

    def arith(self, op, a, b):
        if op in ("/", "%") and isinstance(a, int) and isinstance(b, int):
            if b == 0: raise ZeroDivisionError
            q = abs(a) // abs(b) * (-1 if (a < 0) != (b < 0) else 1)
            return q if op == "/" else a - b * q
        return super().arith(op, a, b)

    # ---- calls
    def call(self, name, args):
        if name not in self.funcs:
            if name == "abs": return abs(args[0])
            raise Abend("UNDEFINED", f"Function {name} is not defined")
        params, lo, hi = self.funcs[name]
        self.push(name)
        scope = self.frames[-1]["vars"] = {}
        for p, a in zip(split_top(params), args):
            m = re.search(rf"(\**)\s*({ID})\s*(\[\s*\])?$", p)
            if m:
                scope[m.group(2)] = (self.alloc(1), 1, False)
                self.wr(scope[m.group(2)][0], a)
        try:
            self.run_range(lo + 1, hi)
            rv = 0
        except Return as r:
            rv = r.value
        for addr, n, _ in scope.values():
            for k in range(n): self.mem.pop(addr + k, None)  # frame storage dies: dangling pointers fault
        self.frames.pop()
        return rv

    def execute(self):
        for n, t in self.inits:
            self.tick(n, t); self.simple(t)
        if "main" not in self.funcs: raise Abend("UNDEFINED", "No main() function")
        rv = self.call("main", [])
        self.exit_code = int(rv) if isinstance(rv, (int, float)) else 0
        self.cc = self.exit_code

    # ---- statements
    def run_range(self, lo, hi):
        i = lo
        while i < hi: i = self.unit(i)

    def skip(self, i):
        t = self.T[i][1]
        if t == "{": return self.bend(i) + 1
        if re.match(r"^(if)\s*\(", t):
            j = self.skip(i + 1)
            return self.skip(j + 1) if j < len(self.T) and self.T[j][1] == "else" else j
        if t == "do": return self.skip(i + 1) + 1
        return self.skip(i + 1) if HEADER.match(t) else i + 1

    def unit(self, i):
        n, t = self.T[i]
        if t == "{":
            end = self.bend(i)
            self.run_range(i + 1, end)
            return end + 1
        if t == "}": return i + 1
        self.tick(n, t)
        nxt = self.skip(i)
        if t.startswith("if"):
            if truthy(self.ev(t[t.index("(") + 1:-1])): self.unit(i + 1)
            elif self.skip(i + 1) < len(self.T) and self.T[self.skip(i + 1)][1] == "else": self.unit(self.skip(i + 1) + 1)
        elif t.startswith(("while", "for")):
            init, cond, inc = ["", "", ""], t[t.index("(") + 1:-1], ""
            if t.startswith("for"):
                parts = (cond.split(";") + ["", "", ""])[:3]
                init, cond, inc = parts[0], parts[1], parts[2]
                if init.strip(): self.simple(init)
            while not cond.strip() or truthy(self.ev(cond)):
                self.tick(n, t)
                try: self.unit(i + 1)
                except Iterate: pass
                except Leave: break
                if inc.strip(): self.simple(inc)
        elif t == "do":
            cond = self.T[nxt - 1][1]
            while True:
                self.tick(n, t)
                try: self.unit(i + 1)
                except Iterate: pass
                except Leave: break
                if not truthy(self.ev(cond[cond.index("(") + 1:-1])): break
        else:
            self.simple(t)
        return nxt

    def simple(self, t):
        t = t.strip()
        if t in (";", ""): return
        if t == "break": raise Leave()
        if t == "continue": raise Iterate()
        if m := re.match(r"^return\b\s*(.*)$", t): raise Return(self.ev(m.group(1)) if m.group(1) else 0)
        if m := re.match(rf"^({RET})\b\s*(.+)$", t):
            for d in split_top(m.group(2)): self.declare(d)
        elif m := re.match(r"^printf\s*\((.*)\)$", t):
            args = split_top(m.group(1))
            vals = [self.ev(a) for a in args[1:]]
            f = args[0][1:-1].encode().decode("unicode_escape")
            def one(mm):
                if mm.group(2) == "%": return "%"
                v = vals.pop(0)
                k = mm.group(2)
                if k == "s": return v if isinstance(v, str) else self.cstr(v)
                if k == "c": return chr(int(v))
                if k == "x": return format(int(v), "x")
                if k == "f": return f"{float(v):.6f}"
                return str(int(v))
            self.emit(re.sub(r"%(-?\d*)(?:l)?([dicsxuf%])", one, f))
        elif m := re.match(r"^(\w+)(\+\+|--)$|^(\+\+|--)(\w+)$", t):
            name, op = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            a = self.addr(name); self.wr(a, self.rd(a) + (1 if op == "++" else -1))
        elif m := re.search(r"(?<![=!<>])([-+*/%]?)=(?!=)", t):
            a = self.lval(t[:m.start()])
            v = self.ev(t[m.end():])
            self.wr(a, self.arith(m.group(1), self.rd(a), v) if m.group(1) else v)
        else:
            self.ev(t)

    def cstr(self, a):
        s = []
        while (c := self.rd(a)) != 0: s.append(chr(c)); a += 1
        return "".join(s)

    def lval(self, left):
        left = left.strip()
        if left.startswith("*"): return int(self.num(self.ev(left[1:])))
        if m := re.match(rf"^({ID})\s*\[(.+)\]$", left): return int(self.lookup(m.group(1))) + int(self.num(self.ev(m.group(2))))
        return self.addr(left)

    def declare(self, d):
        m = re.match(rf"^(\**)\s*({ID})\s*(\[\s*(\d*)\s*\])?\s*(?:=\s*(.*))?$", d.strip())
        if not m: raise Abend("SYNTAX_ERROR", f"Unsupported declaration: {d}")
        name, init = m.group(2), m.group(5)
        if m.group(3) is None:
            a = self.alloc(1)
            self.scope()[name] = (a, 1, False)
            if init: self.wr(a, self.ev(init))
            return
        items = split_top(init[1:-1]) if init and init.startswith("{") else []
        text = init[1:-1] if init and init.startswith('"') else None
        size = int(m.group(4)) if m.group(4) else (len(items) or len(text or "") + 1)
        a = self.alloc(size)
        self.scope()[name] = (a, size, True)
        for k, it in enumerate(items[:size]): self.mem[a + k] = self.ev(it)
        for k, ch in enumerate(text or ""): self.mem[a + k] = ord(ch)

    def view(self):
        def vals(scope):
            out = {}
            for k, (a, n, arr) in scope.items():
                out[k] = [self.mem.get(a + j) for j in range(n)] if arr else self.mem.get(a)
            return out
        scopes = [("<global>", self.glob)] + [(f["name"], f["vars"]) for f in self.frames]
        return {"vars": vals(self.frames[-1]["vars"] if self.frames else self.glob),
                "globals": vals(self.glob),
                "stack": [{"name": f["name"], "line": f["line"], "vars": vals(f["vars"])} for f in reversed(self.frames)],
                "memory": [{"name": k, "addr": f"0x{a:04X}", "len": n, "value": str(vals({k: (a, n, arr)})[k])}
                           for _, sc in scopes for k, (a, n, arr) in sc.items()]}
