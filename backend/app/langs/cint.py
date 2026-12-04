"""Sandboxed legacy ANSI C subset: scalars, arrays, pointers, structs (. and ->), malloc/calloc/free, loops,
functions, printf and stdio on virtual datasets.

Memory is word-addressed (see cmem.py). NULL, unmapped, freed and out-of-range accesses raise S0C4; double
free raises a heap fault (S0C4); recursion without a base case raises S878; blocks never freed are reported
as memory leaks when main() returns.
"""
from __future__ import annotations

import re

from .cio import CFiles
from .cmem import Memory, Structs
from .common import Abend, Interp, Iterate, Leave, Return, split_top, truthy
from .cparse import HEADER, ID, _clean, _norm, _split

BASIC = r"int|char|long|short|float|double|void|FILE"
PATH = re.compile(rf'"[^"]*"|\b({ID})((?:\s*(?:->|\.)\s*{ID})+)')
ADDR_PATH = re.compile(rf"(?<!&)&\s*({ID})((?:\s*(?:->|\.)\s*{ID})+)")
CAST = re.compile(rf"\(\s*(?:(?:struct\s+)?{ID})\s*\*+\s*\)\s*(?=[\w(])|\(\s*(?:unsigned\s+)?(?:int|char|long|short|float|double)\s*\)\s*(?=[\w(])")
SIZEOF = re.compile(r"sizeof\s*\(\s*([^()]+?)\s*\)")


class C(CFiles, Interp):
    lang, cstyle, ci, ident = "c", True, False, ID

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.M, self.S = Memory(), Structs()
        self.mem = self.M.mem
        self.rd, self.wr, self.alloc, self.intern = self.M.rd, self.M.wr, self.M.alloc, self.M.intern
        self.T = _norm(_split(_clean(source)))
        self.glob: dict = {}
        self.funcs: dict = {}
        self.inits: list = []
        self.init_files()
        self.RET = self._ret()
        i = 0
        while i < len(self.T):
            n, t = self.T[i]
            m = re.match(r"^(typedef\s+)?struct(?:\s+(\w+))?$", t)
            if m and i + 1 < len(self.T) and self.T[i + 1][1] == "{":
                end = self.bend(i + 1)
                tag = m.group(2) or f"anon{len(self.S.defs)}"
                self.S.define(tag, [self.T[k][1] for k in range(i + 2, end)])
                i = end + 1
                if m.group(1) and i < len(self.T) and re.fullmatch(r"\w+", self.T[i][1]):
                    self.S.alias[self.T[i][1]] = tag
                    self.RET = self._ret()
                    i += 1
                continue
            m = re.match(rf"^{self.RET}\s*\**\s*({ID})\s*\((.*)\)$", t)
            if m and i + 1 < len(self.T) and self.T[i + 1][1] == "{":
                end = self.bend(i + 1)
                self.funcs[m.group(1)] = (m.group(2), i + 1, end)
                i = end + 1
                continue
            if t not in ("{", "}") and not m:
                self.inits.append((n, t))
            i += 1

    def _ret(self) -> str:
        extra = "".join("|" + a for a in self.S.alias)
        return rf"(?:(?:const|static|unsigned|signed)\s+)*(?:struct\s+\w+|{BASIC}{extra})"

    def bend(self, i):
        d = 0
        for j in range(i, len(self.T)):
            d += (self.T[j][1] == "{") - (self.T[j][1] == "}")
            if d == 0: return j
        raise Abend("SYNTAX_ERROR", f"line {self.T[i][0]}: unbalanced braces")

    # ---- variables: scope[name] = (addr, cells, is_array, struct_tag, is_pointer)
    def scope(self): return self.frames[-1]["vars"] if self.frames else self.glob

    def var(self, name):
        return (self.frames[-1]["vars"] if self.frames else {}).get(name) or self.glob.get(name)

    def lookup(self, name):
        v = self.var(name)
        if v is None:
            if name == "NULL": return 0
            raise Abend("UNDEFINED", f"Identifier {name} is not declared")
        return v[0] if v[2] or (v[3] and not v[4]) else self.rd(v[0])

    def addr(self, name):
        v = self.var(name)
        if v is None: raise Abend("UNDEFINED", f"Identifier {name} is not declared")
        return v[0]

    def deref(self, v): return self.rd(self.num(v))
    def index(self, name, i): return self.rd(int(self.lookup(name)) + int(self.num(i)))

    def path_addr(self, name, path):
        """Address of p->a.b->c style member chains, with NULL checks at each pointer hop."""
        v = self.var(name)
        if v is None: raise Abend("UNDEFINED", f"Identifier {name} is not declared")
        steps, tag, text = re.findall(r"(->|\.)(\w+)", path), v[3], name
        if tag is None: raise Abend("SYNTAX_ERROR", f"{name} is not a struct or struct pointer")
        base = self.rd(v[0]) if steps[0][0] == "->" else v[0]
        for k, (op, mem) in enumerate(steps):
            if op == "->" and base == 0:
                raise Abend("INVALID_POINTER", f"NULL pointer dereference: {text}{op}{mem}")
            off, _size, mtype, mptr = self.S.member(tag, mem)
            a, text = base + off, f"{text}{op}{mem}"
            if k == len(steps) - 1: return a
            if steps[k + 1][0] == "->": base = self.rd(a)
            else: base = a
            tag = mtype
            if tag is None: raise Abend("SYNTAX_ERROR", f"{text} is not a struct")

    def sizeof(self, text):
        text = text.strip()
        tag = self.S.of(text)
        if tag: return self.S.size(tag)
        if re.fullmatch(BASIC, text): return 1
        v = self.var(text.lstrip("*"))
        return (self.S.size(v[3]) if text.startswith("*") and v[3] else v[1]) if v else 1

    def ev(self, text):
        t = CAST.sub("", text)
        t = SIZEOF.sub(lambda m: str(self.sizeof(m.group(1))), t)
        t = ADDR_PATH.sub(lambda m: f'__addr("{m.group(1)}","{re.sub(chr(92) + "s+", "", m.group(2))}")', t)
        t = PATH.sub(lambda m: m.group(0) if not m.group(1) else f'__path("{m.group(1)}","{re.sub(chr(92) + "s+", "", m.group(2))}")', t)
        return super().ev(t)

    def arith(self, op, a, b):
        if op in ("/", "%") and isinstance(a, int) and isinstance(b, int):
            if b == 0: raise ZeroDivisionError
            q = abs(a) // abs(b) * (-1 if (a < 0) != (b < 0) else 1)
            return q if op == "/" else a - b * q
        return super().arith(op, a, b)

    # ---- calls
    def call(self, name, args):
        if name == "__path": return self.rd(self.path_addr(*args))
        if name == "__addr": return self.path_addr(*args)
        if name == "malloc": return self.M.malloc(args[0], self.line)
        if name == "calloc": return self.M.malloc(int(args[0]) * int(args[1]), self.line)
        if name == "free": return self.M.free(args[0], self.line)
        handled, val = self.file_call(name, args)
        if handled: return val
        if name not in self.funcs:
            if name == "abs": return abs(args[0])
            raise Abend("UNDEFINED", f"Function {name} is not defined")
        params, lo, hi = self.funcs[name]
        self.push(name)
        scope = self.frames[-1]["vars"] = {}
        for p, a in zip(split_top(params), args):
            m = re.match(rf"^\s*({self.RET})\b\s*(\**)\s*({ID})\s*(\[\s*\])?\s*$", p)
            if m:
                tag = self.S.of(m.group(1))
                scope[m.group(3)] = (self.alloc(1), 1, False, tag, bool(m.group(2)))
                self.wr(scope[m.group(3)][0], a)
        try:
            self.run_range(lo + 1, hi)
            rv = 0
        except Return as r:
            rv = r.value
        for addr, n, *_ in scope.values():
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
        leaks = self.M.leaks()
        if leaks:
            self.warnings.append(f"MEMORY LEAK: {len(leaks)} heap block(s), {sum(b['size'] for b in leaks)} cell(s) never freed: "
                                 + ", ".join(f"#{b['id']} 0x{b['addr']:04X} ({b['size']} cells, malloc at line {b['line']})" for b in leaks))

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
        if (m := re.match(rf"^({self.RET})\b\s*(.+)$", t)) and not re.match(rf"^{self.RET}\s*\**\s*{ID}\s*\(", t):
            tag = self.S.of(m.group(1))
            for d in split_top(m.group(2)): self.declare(d, tag)
        elif m := re.match(r"^printf\s*\((.*)\)$", t):
            args = split_top(m.group(1))
            self.emit(self.cformat(args[0][1:-1], [self.ev(a) for a in args[1:]]))
        elif m := re.match(r"^fprintf\s*\((.*)\)$", t): self.fprintf_stmt(m.group(1))
        elif m := re.match(rf"^({ID}(?:\s*(?:->|\.)\s*{ID})*)\s*(\+\+|--)$|^(\+\+|--)\s*({ID})$", t):
            target, op = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            a = self.lval(target); self.wr(a, self.rd(a) + (1 if op == "++" else -1))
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
        if m := re.match(rf"^({ID})((?:\s*(?:->|\.)\s*{ID})+)$", left): return self.path_addr(m.group(1), re.sub(r"\s+", "", m.group(2)))
        if m := re.match(rf"^({ID})\s*\[(.+)\]$", left): return int(self.lookup(m.group(1))) + int(self.num(self.ev(m.group(2))))
        return self.addr(left)

    def declare(self, d, tag=None):
        m = re.match(rf"^(\**)\s*({ID})\s*(\[\s*(\d*)\s*\])?\s*(?:=\s*(.*))?$", d.strip())
        if not m: raise Abend("SYNTAX_ERROR", f"Unsupported declaration: {d}")
        isptr, name, init = bool(m.group(1)), m.group(2), m.group(5)
        items = split_top(init[1:-1]) if init and init.startswith("{") else []
        if m.group(3) is not None:
            text = init[1:-1] if init and init.startswith('"') else None
            size = int(m.group(4)) if m.group(4) else (len(items) or len(text or "") + 1)
            a = self.alloc(size)
            self.scope()[name] = (a, size, True, tag, False)
            for k, it in enumerate(items[:size]): self.mem[a + k] = self.ev(it)
            for k, ch in enumerate(text or ""): self.mem[a + k] = ord(ch)
        elif tag and not isptr:  # a struct object: one cell per member
            size = self.S.size(tag)
            a = self.alloc(size)
            self.scope()[name] = (a, size, False, tag, False)
            for k, it in enumerate(items[:size]): self.mem[a + k] = self.ev(it)
        else:
            a = self.alloc(1)
            self.scope()[name] = (a, 1, False, tag, isptr)
            if init: self.wr(a, self.ev(init))

    def view(self):
        def vals(scope):
            out = {}
            for k, (a, n, arr, tag, ptr) in scope.items():
                if tag and not ptr and not arr:
                    out[k] = {mn: self.mem.get(a + mm[0]) for mn, mm in self.S.defs[tag]["members"].items()}
                else:
                    out[k] = [self.mem.get(a + j) for j in range(n)] if arr else self.mem.get(a)
            return out
        scopes = [("<global>", self.glob)] + [(f["name"], f["vars"]) for f in self.frames]
        rows = [{"name": k, "addr": f"0x{a:04X}", "len": n, "value": str(vals({k: (a, n, arr, tag, ptr)})[k]),
                 "note": (f"struct {tag}" if tag else "") + (" *" if ptr else "")}
                for _, sc in scopes for k, (a, n, arr, tag, ptr) in sc.items()]
        return {"vars": vals(self.frames[-1]["vars"] if self.frames else self.glob), "globals": vals(self.glob),
                "stack": [{"name": f["name"], "line": f["line"], "vars": vals(f["vars"])} for f in reversed(self.frames)],
                "memory": rows + self.M.heap_rows(final=not self.frames and self.steps > 0 and bool(self.exit_code is not None)),
                "files": [{"name": h["dd"], "mode": h["mode"], "position": h["pos"], "records": len(h["data"])} for h in self.handles.values()]}
