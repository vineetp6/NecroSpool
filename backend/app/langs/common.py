"""Shared machinery for the lightweight language interpreters.

Unified trace entry (one per executed statement):
    {"step", "line", "text", "state", "output", "cc", "fault"}
Unified result:
    {"lang", "status", "steps", "output", "cc", "exit_code", "fault", "state", "stack_trace", "trace"}
"""
from __future__ import annotations

import ast
import math
import re
import sys
from collections import deque

from ..cpu import ABEND_CODES

sys.setrecursionlimit(6000)
MAX_OUT = 65_536
HEAD = 200


class Abend(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


class Stop(Exception): pass
class Leave(Exception): pass
class Iterate(Exception): pass


class Return(Exception):
    def __init__(self, value=None):
        self.value = value


# ------------------------------------------------------------ expressions
_TOK = (r"\s*(?:(?P<num>\d+\.\d+|\.\d+|\d+)|(?P<str>'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\")|(?P<id>IDENT)"
        r"|(?P<op>\|\||&&|<>|\^=|\\=|!=|==|<=|>=|\*\*|//|[-+*/%<>=()\[\],!&|~^\\]))")
_CACHE: dict = {}
_OPMAP = {"<>": "!=", "^=": "!=", "\\=": "!=", "\\": " not ", "^": " not ", "!": " not ",
          "||": "@", "&&": " and ", "&": " and ", "|": " or ", "=": "==", "//": "%", "%": "//"}
_CMAP = {"&&": " and ", "||": " or ", "!": " not "}
OPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
       ast.Pow: "**", ast.MatMult: "@", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^"}
CMPS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}


def compile_expr(text: str, ident: str, ci: bool, cstyle: bool):
    key = (text, ident, ci, cstyle)
    if key in _CACHE:
        return _CACHE[key]
    rx, pos, out, names, prev = re.compile(_TOK.replace("IDENT", ident)), 0, [], {}, "("
    text = text.strip()
    while pos < len(text):
        m = rx.match(text, pos)
        if not m or m.end() == pos:
            raise Abend("SYNTAX_ERROR", f"cannot parse expression near '{text[pos:pos + 12]}'")
        pos = m.end()
        if m.group("num"):
            out.append(m.group("num")); prev = "v"
        elif m.group("str"):
            s = m.group("str"); body = s[1:-1].replace(s[0] * 2, s[0])
            if cstyle and s[0] == "'":  # C char literal is an int
                body = {"\\n": "\n", "\\t": "\t", "\\0": "\0", "\\\\": "\\", "\\'": "'"}.get(body, body)
                out.append(str(ord(body[:1] or "\0")))
            else:
                out.append(repr(body))
            prev = "v"
        elif m.group("id"):
            n = m.group("id").upper() if ci else m.group("id")
            if ci and n in ("AND", "OR", "NOT"):
                out.append(" " + n.lower() + " "); prev = "o"
            else:
                enc = names.setdefault(n, f"V{len(names)}")
                out.append(enc); prev = "v"
        else:
            op = m.group("op")
            if cstyle:
                op = _CMAP.get(op, op)
                if op in ("*", "&") and prev in ("(", "o"):
                    op = "~" if op == "*" else "+"
            else:
                op = _OPMAP.get(op, op)
            out.append(op)
            prev = "v" if op in (")", "]") else ("(" if op in ("(", ",", "[") else "o")
    try:
        tree = ast.parse(" ".join(out), mode="eval").body
    except SyntaxError:
        raise Abend("SYNTAX_ERROR", f"invalid expression '{text}'")
    _CACHE[key] = (tree, {v: k for k, v in names.items()})
    return _CACHE[key]


def fmt(v) -> str:
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        v = int(v)
    return str(v)


def truthy(v) -> bool:
    return v not in (0, 0.0, "0", "", None, False)


def split_top(s: str, sep: str = ",") -> list[str]:
    parts, cur, depth, q = [], [], 0, None
    for ch in s:
        if q:
            q = None if ch == q else q
        elif ch in "'\"":
            q = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append("".join(cur).strip()); cur = []; continue
        cur.append(ch)
    parts.append("".join(cur).strip())
    return [p for p in parts if p != ""]


FUNCS = {
    "LENGTH": lambda s: len(fmt(s)), "ABS": lambda n: abs(n), "MAX": lambda *a: max(a), "MIN": lambda *a: min(a),
    "UPPER": lambda s: fmt(s).upper(), "REVERSE": lambda s: fmt(s)[::-1], "WORDS": lambda s: len(fmt(s).split()),
    "WORD": lambda s, n: (fmt(s).split() + [""] * int(n))[int(n) - 1],
    "SUBSTR": lambda s, a, n=None: fmt(s)[int(a) - 1:(int(a) - 1 + int(n)) if n is not None else None],
    "LEFT": lambda s, n: fmt(s)[:int(n)].ljust(int(n)), "RIGHT": lambda s, n: fmt(s)[-int(n):].rjust(int(n)) if int(n) else "",
    "POS": lambda a, b: fmt(b).find(fmt(a)) + 1, "COPIES": lambda s, n: fmt(s) * int(n), "STRIP": lambda s: fmt(s).strip(),
}


class Hooks:
    """Evaluation hooks; interpreters override lookup/call and sometimes arith."""
    ident, ci, cstyle = r"[A-Za-z_@#$][\w@#$]*", True, False

    def lookup(self, name): raise Abend("UNDEFINED", f"undefined name '{name}'")
    def addr(self, name): raise Abend("SYNTAX_ERROR", "address-of is not supported here")
    def deref(self, v): raise Abend("SYNTAX_ERROR", "dereference is not supported here")
    def index(self, name, i): return self.call(name, [i])

    def call(self, name, args):
        f = FUNCS.get(name.upper())
        if not f:
            raise Abend("UNDEFINED", f"unknown function '{name}'")
        return f(*args)

    def num(self, v):
        if isinstance(v, (int, float)):
            return v
        try:
            s = str(v).strip()
            return int(s) if re.fullmatch(r"[+-]?\d+", s) else float(s)
        except ValueError:
            raise Abend("DATA_EXCEPTION", f"'{v}' is not numeric")

    def arith(self, op, a, b):
        if op == "@":
            return fmt(a) + fmt(b)
        a, b = self.num(a), self.num(b)
        if op == "+": return a + b
        if op == "-": return a - b
        if op == "*": return a * b
        if op == "**": return a ** int(b)
        if op in ("/", "//", "%") and b == 0:
            raise ZeroDivisionError
        if op == "/": return a / b
        if op == "//": return math.trunc(a / b)
        if op == "%": return a - b * math.trunc(a / b)
        a, b = int(a), int(b)
        return a & b if op == "&" else a | b if op == "|" else a ^ b

    def cmp(self, op, a, b):
        try:
            a, b = self.num(a), self.num(b)
        except Abend:
            a, b = fmt(a), fmt(b)
        return {"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]

    def ev(self, text):
        tree, names = compile_expr(text, self.ident, self.ci, self.cstyle)

        def go(n):
            t = type(n)
            if t is ast.Constant: return n.value
            if t is ast.Name: return self.lookup(names[n.id])
            if t is ast.BinOp: return self.arith(OPS[type(n.op)], go(n.left), go(n.right))
            if t is ast.UnaryOp:
                o = type(n.op)
                if o is ast.Not: return int(not truthy(go(n.operand)))
                if o is ast.USub: return -self.num(go(n.operand))
                if o is ast.UAdd:
                    return self.addr(names[n.operand.id]) if isinstance(n.operand, ast.Name) else go(n.operand)
                if o is ast.Invert: return self.deref(go(n.operand))
            if t is ast.Compare:
                left = go(n.left)
                for op, c in zip(n.ops, n.comparators):
                    right = go(c)
                    if not self.cmp(CMPS[type(op)], left, right): return 0
                    left = right
                return 1
            if t is ast.BoolOp:
                for v in n.values:
                    r = truthy(go(v))
                    if r == isinstance(n.op, ast.Or): return int(r)
                return int(not isinstance(n.op, ast.Or))
            if t is ast.Call and isinstance(n.func, ast.Name): return self.call(names[n.func.id], [go(a) for a in n.args])
            if t is ast.Subscript and isinstance(n.value, ast.Name): return self.index(names[n.value.id], go(n.slice))
            raise Abend("SYNTAX_ERROR", "unsupported expression")
        return go(tree)


# ------------------------------------------------------------ interpreter base
class Interp(Hooks):
    lang = "?"

    def __init__(self, source: str, max_steps: int = 20_000, max_depth: int = 40):
        self.source, self.max_steps, self.max_depth = source, max_steps, max_depth
        self.steps, self.line, self.text, self.cc = 0, 0, "", 0
        self.out: list[str] = []
        self.out_len = self._mark = 0
        self.frames: list[dict] = []
        self.head: list[dict] = []
        self.tail: deque = deque(maxlen=32)
        self._last = None
        self.exit_code = None
        self.ds = None  # DatasetStore, injected by run_program
        self.warnings: list[str] = []

    def view(self) -> dict: return {}
    def execute(self): raise NotImplementedError

    def emit(self, s: str):
        if self.out_len < MAX_OUT:
            self.out.append(s); self.out_len += len(s)

    def _finish_entry(self):
        e = self._last
        if e:
            e["output"], e["cc"], e["state"] = "".join(self.out[self._mark:]), self.cc, self.view()
            self._mark = len(self.out)

    def tick(self, line: int, text: str):
        self._finish_entry()
        self.steps += 1
        self.line, self.text = line, text
        if self.steps > self.max_steps:
            self._last = None
            raise Abend("INFINITE_LOOP", f"Step budget of {self.max_steps} statements exceeded (runaway job)")
        e = {"step": self.steps, "line": line, "text": text, "state": None, "output": "", "cc": self.cc, "fault": None}
        if len(self.head) < HEAD:
            self.head.append(e)
        self.tail.append(e)
        self._last = e

    def push(self, name: str):
        if len(self.frames) >= self.max_depth:
            raise Abend("STACK_OVERFLOW", f"Call stack exhausted at depth {len(self.frames)} calling {name}")
        self.frames.append({"name": name, "line": self.line})

    def _fault(self, kind: str, msg: str) -> dict:
        return {"kind": kind, "message": msg, "abend": ABEND_CODES.get(kind, "S0C1"), "ip": self.steps,
                "line": self.line, "instruction": self.text}

    def run(self) -> dict:
        fault = None
        try:
            self.execute()
        except (Stop, Return):
            pass
        except Abend as a:
            fault = self._fault(a.kind, a.message)
        except ZeroDivisionError:
            fault = self._fault("DIVIDE_BY_ZERO", "Divide by zero")
        except RecursionError:
            fault = self._fault("STACK_OVERFLOW", "Call stack exhausted")
        except (TypeError, ValueError, OverflowError) as e:
            fault = self._fault("DATA_EXCEPTION", f"Invalid data in operation: {e}")
        except Exception as e:  # interpreter-level failure: report as a structured fault, never crash the API
            fault = self._fault("SYNTAX_ERROR", f"{type(e).__name__}: {e}")
        if fault and self._last:
            self._last["fault"] = fault
        self._finish_entry()
        return self.result(fault)

    def result(self, fault) -> dict:
        n = len(self.head)
        trace = self.head if self.steps <= n else self.head + [e for e in self.tail if e["step"] > n]
        return {"lang": self.lang, "status": "faulted" if fault else "halted", "steps": min(self.steps, self.max_steps),
                "output": "".join(self.out), "cc": self.cc, "exit_code": self.exit_code, "fault": fault,
                "state": self.view(), "stack_trace": [dict(f) for f in reversed(self.frames)],
                "trace": trace, "trace_tail": list(self.tail)[-16:], "warnings": list(self.warnings)}


# ------------------------------------------------------------ DO/END style blocks
def normalize(entries: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Split 'IF c THEN stmt' and 'ELSE stmt' so each unit sits on its own entry."""
    out = []
    for line, t in entries:
        t = t.strip()
        m = re.match(r"^(IF\b.+?\bTHEN)\b\s*(.*)$", t, re.I) or re.match(r"^(ELSE)\b\s*(.*)$", t, re.I)
        if m:
            out.append((line, m.group(1)))
            if m.group(2):
                out += normalize([(line, m.group(2))])
        elif t:
            out.append((line, t))
    return out


class BlockInterp(Interp):
    """Executes a flat statement list with IF/THEN/ELSE units and DO ... END groups."""
    T: list = []

    def opens(self, u: str) -> bool: return False
    def is_do(self, u: str) -> bool: return bool(re.match(r"^DO\b", u))
    def simple(self, t: str): raise NotImplementedError
    def assign(self, name: str, v): raise NotImplementedError

    def match_end(self, i: int) -> int:
        d = 0
        for j in range(i, len(self.T)):
            u = self.T[j][1].upper()
            if self.is_do(u) or self.opens(u):
                d += 1
            elif re.match(r"^END\b", u):
                d -= 1
                if d == 0:
                    return j
        raise Abend("SYNTAX_ERROR", f"line {self.T[i][0]}: block has no END")

    def skip(self, i: int) -> int:
        u = self.T[i][1].upper()
        if u.startswith("IF ") and u.endswith(" THEN"):
            j = self.skip(i + 1)
            return self.skip(j + 1) if j < len(self.T) and self.T[j][1].upper() == "ELSE" else j
        return self.match_end(i) + 1 if (self.is_do(u) or self.opens(u)) else i + 1

    def run_range(self, lo: int, hi: int):
        i = lo
        while i < hi:
            i = self.unit(i)

    def unit(self, i: int) -> int:
        line, t = self.T[i]
        u = t.upper()
        self.tick(line, t)
        if u.startswith("IF ") and u.endswith(" THEN"):
            after = self.skip(i + 1)
            if truthy(self.ev(t[3:-5])):
                self.unit(i + 1)
            elif after < len(self.T) and self.T[after][1].upper() == "ELSE":
                self.unit(after + 1)
            return self.skip(i)
        if self.is_do(u):
            end = self.match_end(i)
            for _ in self.loop(t[2:].strip()):
                self.tick(line, t)
                try:
                    self.run_range(i + 1, end)
                except Iterate:
                    continue
                except Leave:
                    break
            return end + 1
        if self.opens(u):
            return self.match_end(i) + 1
        self.simple(t)
        return i + 1

    def loop(self, h: str):
        m = re.match(r"^(\S+?)\s*=\s*(.+?)\s+TO\s+(.+?)(?:\s+BY\s+(.+?))?$", h, re.I)
        if m:
            var = m.group(1)
            cur, lim = self.num(self.ev(m.group(2))), self.num(self.ev(m.group(3)))
            step = self.num(self.ev(m.group(4))) if m.group(4) else 1
            while cur <= lim if step > 0 else cur >= lim:
                self.assign(var, cur)
                yield
                cur = self.num(self.ev(var)) + step
            self.assign(var, cur)
        elif re.match(r"^WHILE\b", h, re.I):
            while truthy(self.ev(h[5:])):
                yield
        elif re.match(r"^UNTIL\b", h, re.I):
            yield
            while not truthy(self.ev(h[5:])):
                yield
        elif h.upper() == "FOREVER":
            while True:
                yield
        elif h in ("", ";"):
            yield
        else:
            for _ in range(int(self.num(self.ev(h)))):
                yield
