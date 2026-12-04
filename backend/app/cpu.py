"""Assembler and step-by-step interpreter for an educational 16-bit 8086 subset.

Model: flat 64 KiB memory. Code lives outside memory as a list of instructions,
so IP is an instruction index (and CALL pushes an instruction index). Data
declared with DB/DW is placed from DATA_START. The stack grows down from
STACK_TOP and is limited to STACK_LIMIT so runaway recursion is detectable.
"""
from __future__ import annotations

import re
import zlib
from collections import deque
from dataclasses import dataclass, field

MASK = {1: 0xFF, 2: 0xFFFF}
SIGN = {1: 0x80, 2: 0x8000}
DATA_START = 0x0100
STACK_TOP = 0xFFFE
STACK_LIMIT = 0xFE00
DEFAULT_MAX_STEPS = 100_000
MAX_OUTPUT = 65_536

REG16 = ["AX", "BX", "CX", "DX", "SI", "DI", "BP", "SP"]
REG8 = {
    "AL": ("AX", 0), "AH": ("AX", 8), "BL": ("BX", 0), "BH": ("BX", 8),
    "CL": ("CX", 0), "CH": ("CX", 8), "DL": ("DX", 0), "DH": ("DX", 8),
}
FLAGS = ["CF", "PF", "AF", "ZF", "SF", "OF"]

ABEND_CODES = {
    "DIVIDE_BY_ZERO": "S0C9",
    "DIVIDE_OVERFLOW": "S0C9",
    "STACK_OVERFLOW": "S878",
    "STACK_UNDERFLOW": "S0C4",
    "BAD_RETURN": "S0C4",
    "INFINITE_LOOP": "S322",
    "INVALID_INTERRUPT": "S0C1",
    "ASM_SYNTAX": "U0008",
    "PROGRAM_NOT_FOUND": "S806",
    "JCL_SYNTAX": "JCL ERROR",
    "DATA_EXCEPTION": "S0C7",
    "INVALID_POINTER": "S0C4",
    "SPECIFICATION": "S0C6",
    "INVALID_SVC": "S0C1",
    "UNDEFINED": "U0016",
    "SYNTAX_ERROR": "U0008",
    "SUBSCRIPT_RANGE": "S0C4",
    "HEAP_ERROR": "S0C4",
    "FILE_ERROR": "S001",
    "OPEN_ERROR": "S013",
    "DATASET_NOT_FOUND": "S013",
    "CONDITION": "U0100",
}

_COND_BASE = {
    "E": lambda f: f["ZF"],
    "NE": lambda f: not f["ZF"],
    "A": lambda f: not f["CF"] and not f["ZF"],
    "AE": lambda f: not f["CF"],
    "B": lambda f: f["CF"],
    "BE": lambda f: f["CF"] or f["ZF"],
    "G": lambda f: not f["ZF"] and f["SF"] == f["OF"],
    "GE": lambda f: f["SF"] == f["OF"],
    "L": lambda f: f["SF"] != f["OF"],
    "LE": lambda f: f["ZF"] or f["SF"] != f["OF"],
    "S": lambda f: f["SF"],
    "NS": lambda f: not f["SF"],
    "O": lambda f: f["OF"],
    "NO": lambda f: not f["OF"],
    "P": lambda f: f["PF"],
    "NP": lambda f: not f["PF"],
}
_COND_ALIAS = {
    "Z": "E", "NZ": "NE", "NBE": "A", "NB": "AE", "NC": "AE", "C": "B", "NAE": "B",
    "NA": "BE", "NLE": "G", "NL": "GE", "NGE": "L", "NG": "LE", "PE": "P", "PO": "NP",
}
COND = {"J" + k: v for k, v in _COND_BASE.items()}
COND.update({"J" + k: _COND_BASE[v] for k, v in _COND_ALIAS.items()})

ARITY = {
    "MOV": 2, "ADD": 2, "ADC": 2, "SUB": 2, "SBB": 2, "CMP": 2, "AND": 2, "OR": 2,
    "XOR": 2, "TEST": 2, "XCHG": 2, "LEA": 2, "SHL": 2, "SAL": 2, "SHR": 2, "SAR": 2,
    "ROL": 2, "ROR": 2,
    "INC": 1, "DEC": 1, "NEG": 1, "NOT": 1, "MUL": 1, "IMUL": 1, "DIV": 1, "IDIV": 1,
    "PUSH": 1, "POP": 1, "CALL": 1, "JMP": 1, "LOOP": 1, "JCXZ": 1, "INT": 1,
    "RET": 0, "NOP": 0, "HLT": 0, "CBW": 0, "CWD": 0, "CLC": 0, "STC": 0, "CMC": 0,
}
ARITY.update({k: 1 for k in COND})
JUMPS = set(COND) | {"JMP", "CALL", "LOOP", "JCXZ"}
NO_IMM_DEST = set(ARITY) - JUMPS - {"CMP", "TEST", "PUSH", "INT", "RET", "NOP", "HLT",
                                      "CBW", "CWD", "CLC", "STC", "CMC"}

IDENT = r"[A-Za-z_@$?][\w@$?]*"


class AsmError(Exception):
    def __init__(self, line: int, message: str):
        super().__init__(f"line {line}: {message}")
        self.line = line
        self.message = message


class Fault(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class Instr:
    op: str
    args: list
    line: int
    text: str


@dataclass
class Program:
    instrs: list[Instr]
    memory: bytearray
    data_end: int
    labels: dict[str, tuple[str, int]]
    source: str = ""


# ---------------------------------------------------------------- assembler

def _strip_comment(raw: str) -> str:
    quote = None
    for i, ch in enumerate(raw):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == ";":
            return raw[:i]
    return raw


def _split_commas(s: str) -> list[str]:
    parts, cur, depth, quote = [], [], 0, None
    for ch in s:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in "[(":
            depth += 1
            cur.append(ch)
        elif ch in "])":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts]


def _parse_num(s: str):
    u = s.strip().upper()
    if re.fullmatch(r"0X[0-9A-F]+", u):
        return int(u[2:], 16)
    if re.fullmatch(r"[0-9][0-9A-F]*H", u):
        return int(u[:-1], 16)
    if re.fullmatch(r"[01]+B", u):
        return int(u[:-1], 2)
    if re.fullmatch(r"\d+", u):
        return int(u)
    return None


def _eval(text: str, syms: dict[str, int], ln: int) -> int:
    s = re.sub(r"'(.)'|\"(.)\"", lambda m: str(ord(m.group(1) or m.group(2))), text.strip())
    if not s:
        raise AsmError(ln, "missing expression")
    total = 0
    for sign, term in re.findall(r"([+-]?)\s*([^+\-]+)", s):
        term = term.strip()
        v = _parse_num(term)
        if v is None:
            v = syms.get(term.upper())
            if v is None:
                raise AsmError(ln, f"undefined symbol '{term}'")
        total += -v if sign == "-" else v
    return total


def _parse_data(opstr: str, width: int, ln: int, syms: dict[str, int]):
    items, size = [], 0
    for tok in _split_commas(opstr):
        if not tok:
            raise AsmError(ln, "empty data item")
        m = re.match(r"^(.+?)\s+DUP\s*\((.*)\)$", tok, re.I)
        if m:
            cnt = _eval(m.group(1), syms, ln)
            if cnt < 0 or cnt > 0x8000:
                raise AsmError(ln, "bad DUP count")
            inner, isize = _parse_data(m.group(2), width, ln, syms)
            items.append(("dup", cnt, inner))
            size += cnt * isize
        elif len(tok) >= 2 and tok[0] in "'\"" and tok[-1] == tok[0] and len(tok) != 3:
            if width != 1:
                raise AsmError(ln, "string literals are only allowed in DB")
            b = tok[1:-1].encode("latin-1", "replace")
            items.append(("bytes", b))
            size += len(b)
        else:
            items.append(("expr", "0" if tok == "?" else tok, width))
            size += width
    return items, size


def _emit(items, mem: bytearray, addr: int, syms, ln) -> int:
    for it in items:
        if it[0] == "bytes":
            mem[addr:addr + len(it[1])] = it[1]
            addr += len(it[1])
        elif it[0] == "dup":
            for _ in range(it[1]):
                addr = _emit(it[2], mem, addr, syms, ln)
        else:
            v = _eval(it[1], syms, ln) & MASK[it[2]]
            for k in range(it[2]):
                mem[addr + k] = (v >> (8 * k)) & 0xFF
            addr += it[2]
    return addr


def assemble(source: str) -> Program:
    syms: dict[str, int] = {}
    kinds: dict[str, str] = {}
    dsize: dict[str, int] = {}
    raw_instrs: list[tuple[int, str, str, str]] = []
    data_decls = []
    cursor = DATA_START

    def define(name: str, kind: str, val: int, ln: int):
        key = name.upper()
        if key in syms:
            raise AsmError(ln, f"duplicate label '{name}'")
        syms[key], kinds[key] = val, kind

    for ln, raw in enumerate(source.splitlines(), 1):
        text = _strip_comment(raw).strip()
        if not text or text.startswith("."):
            continue
        m = re.match(rf"^({IDENT})\s+EQU\s+(.+)$", text, re.I)
        if m:
            define(m.group(1), "equ", _eval(m.group(2), syms, ln), ln)
            continue
        label = None
        m = re.match(rf"^({IDENT})\s*:\s*(.*)$", text)
        if m:
            label, text = m.group(1), m.group(2).strip()
        else:
            m = re.match(rf"^({IDENT})\s+(DB|DW)\b\s*(.*)$", text, re.I)
            if m:
                label, text = m.group(1), f"{m.group(2)} {m.group(3)}"
        dm = re.match(r"^(DB|DW)\b\s*(.*)$", text, re.I)
        if dm:
            width = 1 if dm.group(1).upper() == "DB" else 2
            if not dm.group(2).strip():
                raise AsmError(ln, "DB/DW needs a value")
            items, size = _parse_data(dm.group(2), width, ln, syms)
            if label:
                define(label, "data", cursor, ln)
                dsize[label.upper()] = width
            data_decls.append((ln, cursor, items))
            cursor += size
            if cursor >= STACK_LIMIT:
                raise AsmError(ln, "data segment too large")
            continue
        if label:
            define(label, "code", len(raw_instrs), ln)
        if not text or re.match(r"^(ORG|END)\b", text, re.I):
            continue
        parts = text.split(None, 1)
        raw_instrs.append((ln, parts[0].upper(), parts[1].strip() if len(parts) > 1 else "", text))

    mem = bytearray(65536)
    for ln, addr, items in data_decls:
        _emit(items, mem, addr, syms, ln)

    def operand(t: str, ln: int, op: str):
        t = t.strip()
        if not t:
            raise AsmError(ln, "missing operand")
        size = None
        m = re.match(r"^(BYTE|WORD)\s+PTR\s+(.*)$", t, re.I)
        if m:
            size = 1 if m.group(1).upper() == "BYTE" else 2
            t = m.group(2).strip()
        m = re.match(r"^OFFSET\s+(.*)$", t, re.I)
        if m:
            return ("imm", _eval(m.group(1), syms, ln))
        up = t.upper()
        if up in REG16:
            return ("reg", up, 2)
        if up in REG8:
            return ("reg", up, 1)
        inner = None
        m = re.match(rf"^({IDENT})\s*\[(.*)\]$", t)
        if m:
            inner = f"{m.group(1)}+{m.group(2)}"
        elif t.startswith("[") and t.endswith("]"):
            inner = t[1:-1]
        elif up in kinds and kinds[up] == "data":
            inner = t
        if inner is not None:
            regs, disp, implicit = [], 0, None
            for sign, term in re.findall(r"([+-]?)\s*([^+\-]+)", inner):
                term = term.strip()
                if term.upper() in ("BX", "BP", "SI", "DI"):
                    regs.append(term.upper())
                else:
                    disp += (-1 if sign == "-" else 1) * _eval(term, syms, ln)
                    if term.upper() in dsize:
                        implicit = dsize[term.upper()]
            if len([r for r in regs if r in ("BX", "BP")]) > 1 or len([r for r in regs if r in ("SI", "DI")]) > 1:
                raise AsmError(ln, "invalid base/index register combination")
            return ("mem", size or implicit, tuple(regs), disp)
        if size:
            raise AsmError(ln, "PTR needs a memory operand")
        return ("imm", _eval(t, syms, ln))

    instrs: list[Instr] = []
    for ln, op, opstr, text in raw_instrs:
        if op not in ARITY:
            raise AsmError(ln, f"unknown instruction '{op}'")
        pieces = _split_commas(opstr) if opstr else []
        if len(pieces) != ARITY[op]:
            raise AsmError(ln, f"{op} expects {ARITY[op]} operand(s), got {len(pieces)}")
        args = [operand(p, ln, op) for p in pieces]
        if op in JUMPS:
            if args[0][0] != "imm":
                raise AsmError(ln, f"{op} target must be a code label")
            if not 0 <= args[0][1] <= len(raw_instrs):
                raise AsmError(ln, "jump target out of range")
        elif op in NO_IMM_DEST and args and args[0][0] == "imm":
            raise AsmError(ln, f"{op} destination cannot be an immediate")
        if len(args) == 2 and op not in ("SHL", "SAL", "SHR", "SAR", "ROL", "ROR", "LEA"):
            if args[0][0] == "mem" and args[1][0] == "mem":
                raise AsmError(ln, "memory-to-memory operands are not allowed")
            a, b = args
            if a[0] == "reg" and b[0] == "reg" and a[2] != b[2]:
                raise AsmError(ln, "operand size mismatch")
            for x, y in ((a, b), (b, a)):
                if x[0] == "reg" and y[0] == "mem" and y[1] and y[1] != x[2]:
                    raise AsmError(ln, "operand size mismatch")
        if op == "LEA" and not (args[0][0] == "reg" and args[0][2] == 2 and args[1][0] == "mem"):
            raise AsmError(ln, "LEA needs a 16-bit register and a memory operand")
        if op in ("PUSH", "POP") and args[0][0] == "reg" and args[0][2] != 2:
            raise AsmError(ln, f"{op} needs a 16-bit operand")
        if op in ("MUL", "IMUL", "DIV", "IDIV") and args[0][0] == "imm":
            raise AsmError(ln, f"{op} cannot take an immediate")
        instrs.append(Instr(op, args, ln, text))

    labels = {k: (kinds[k], v) for k, v in syms.items()}
    return Program(instrs, mem, cursor, labels, source)


# -------------------------------------------------------------- interpreter

def _signed(v: int, size: int) -> int:
    return v - (MASK[size] + 1) if v & SIGN[size] else v


class CPU:
    def __init__(self, program: Program, max_steps: int = DEFAULT_MAX_STEPS):
        self.prog = program
        self.max_steps = max(1, min(int(max_steps), 5_000_000))
        self.reset()

    def reset(self):
        self.regs = {r: 0 for r in REG16}
        self.regs["SP"] = STACK_TOP
        self.flags = {f: 0 for f in FLAGS}
        self.mem = bytearray(self.prog.memory)
        self.ip = 0
        self.steps = 0
        self.status = "ready"
        self.out: list[str] = []
        self.out_len = 0
        self.trace: deque = deque(maxlen=16)
        self.fault: dict | None = None
        self.exit_code: int | None = None
        self.seen: set = set()
        self.outside_writes = 0
        self._next = 0

    # ---- register / memory access
    def getreg(self, name: str) -> int:
        if name in REG8:
            r, sh = REG8[name]
            return (self.regs[r] >> sh) & 0xFF
        return self.regs[name]

    def setreg(self, name: str, v: int):
        if name in REG8:
            r, sh = REG8[name]
            self.regs[r] = (self.regs[r] & ~(0xFF << sh) & 0xFFFF) | ((v & 0xFF) << sh)
        else:
            self.regs[name] = v & 0xFFFF

    def ea(self, a) -> int:
        return (sum(self.regs[r] for r in a[2]) + a[3]) & 0xFFFF

    def mread(self, addr: int, size: int) -> int:
        v = self.mem[addr]
        if size == 2:
            v |= self.mem[(addr + 1) & 0xFFFF] << 8
        return v

    def mwrite(self, addr: int, size: int, v: int):
        if not (DATA_START <= addr < self.prog.data_end or addr >= STACK_LIMIT):
            self.outside_writes += 1
        self.mem[addr] = v & 0xFF
        if size == 2:
            self.mem[(addr + 1) & 0xFFFF] = (v >> 8) & 0xFF

    def get(self, a, size: int) -> int:
        if a[0] == "imm":
            return a[1] & MASK[size]
        if a[0] == "reg":
            return self.getreg(a[1])
        return self.mread(self.ea(a), size)

    def put(self, a, size: int, v: int):
        v &= MASK[size]
        if a[0] == "reg":
            self.setreg(a[1], v)
        else:
            self.mwrite(self.ea(a), size, v)

    @staticmethod
    def size_of(args) -> int:
        for x in args:
            if x[0] == "reg":
                return x[2]
        for x in args:
            if x[0] == "mem" and x[1]:
                return x[1]
        return 2

    # ---- stack
    def push(self, v: int):
        sp = self.regs["SP"] - 2
        if sp < STACK_LIMIT:
            depth = (STACK_TOP - self.regs["SP"]) // 2
            raise Fault("STACK_OVERFLOW",
                        f"Stack exhausted after {depth} words (SP={self.regs['SP']:04X}h, limit {STACK_LIMIT:04X}h)")
        self.regs["SP"] = sp
        self.mwrite(sp, 2, v)

    def pop(self) -> int:
        sp = self.regs["SP"]
        if sp >= STACK_TOP:
            raise Fault("STACK_UNDERFLOW", "POP/RET executed with an empty stack")
        v = self.mread(sp, 2)
        self.regs["SP"] = sp + 2
        return v

    # ---- flags
    def _szp(self, res: int, size: int):
        f = self.flags
        f["ZF"] = int(res == 0)
        f["SF"] = int(bool(res & SIGN[size]))
        f["PF"] = int(bin(res & 0xFF).count("1") % 2 == 0)

    def _add(self, x, y, c, size):
        m, f = MASK[size], self.flags
        full = x + y + c
        res = full & m
        f["CF"] = int(full > m)
        f["OF"] = int(bool((x ^ res) & (y ^ res) & SIGN[size]))
        f["AF"] = int(bool((x ^ y ^ res) & 0x10))
        self._szp(res, size)
        return res

    def _sub(self, x, y, c, size):
        m, f = MASK[size], self.flags
        full = x - y - c
        res = full & m
        f["CF"] = int(full < 0)
        f["OF"] = int(bool((x ^ y) & (x ^ res) & SIGN[size]))
        f["AF"] = int(bool((x ^ y ^ res) & 0x10))
        self._szp(res, size)
        return res

    # ---- control flow
    def _jump(self, target: int):
        if target <= self.ip:
            self._loop_check(target)
        self._next = target

    def _loop_check(self, target: int):
        p = self.prog
        key = (target, tuple(self.regs.values()), tuple(self.flags.values()),
               zlib.crc32(self.mem[DATA_START:p.data_end]),
               zlib.crc32(self.mem[self.regs["SP"]:STACK_TOP + 2]), self.outside_writes)
        if key in self.seen:
            raise Fault("INFINITE_LOOP",
                        f"Machine state repeated exactly at instruction {target}; the program can never terminate")
        self.seen.add(key)

    # ---- execution
    def step(self):
        if self.status in ("halted", "faulted"):
            return
        if self.ip >= len(self.prog.instrs):
            self.status = "halted"
            return
        ins = self.prog.instrs[self.ip]
        try:
            if self.steps >= self.max_steps:
                raise Fault("INFINITE_LOOP",
                            f"Instruction budget of {self.max_steps} steps exceeded (CPU time limit)")
            self.status = "running"
            self.trace.append({"step": self.steps, "ip": self.ip, "line": ins.line, "text": ins.text})
            self._next = self.ip + 1
            self._exec(ins)
            self.steps += 1
            self.ip = self._next
            if self.ip >= len(self.prog.instrs) and self.status == "running":
                self.status = "halted"
        except Fault as f:
            self.status = "faulted"
            self.fault = {"kind": f.kind, "message": f.message, "abend": ABEND_CODES.get(f.kind, "S0C1"),
                          "ip": self.ip, "line": ins.line, "instruction": ins.text}

    def run(self, limit: int | None = None):
        n = 0
        while self.status in ("ready", "running"):
            if limit is not None and n >= limit:
                break
            self.step()
            n += 1

    def _exec(self, ins: Instr):
        op, a = ins.op, ins.args
        if op in COND:
            if COND[op](self.flags):
                self._jump(a[0][1])
            return
        getattr(self, "x_" + op)(a)

    def x_MOV(self, a):
        s = self.size_of(a)
        self.put(a[0], s, self.get(a[1], s))

    def x_XCHG(self, a):
        s = self.size_of(a)
        x, y = self.get(a[0], s), self.get(a[1], s)
        self.put(a[0], s, y)
        self.put(a[1], s, x)

    def x_LEA(self, a):
        self.put(a[0], 2, self.ea(a[1]))

    def _arith(self, a, kind):
        s = self.size_of(a)
        x, y = self.get(a[0], s), self.get(a[1], s)
        c = self.flags["CF"] if kind in ("adc", "sbb") else 0
        res = self._add(x, y, c, s) if kind in ("add", "adc") else self._sub(x, y, c, s)
        if kind != "cmp":
            self.put(a[0], s, res)

    def x_ADD(self, a): self._arith(a, "add")
    def x_ADC(self, a): self._arith(a, "adc")
    def x_SUB(self, a): self._arith(a, "sub")
    def x_SBB(self, a): self._arith(a, "sbb")
    def x_CMP(self, a): self._arith(a, "cmp")

    def _logic(self, a, fn, store=True):
        s = self.size_of(a)
        res = fn(self.get(a[0], s), self.get(a[1], s)) & MASK[s]
        self.flags["CF"] = self.flags["OF"] = 0
        self._szp(res, s)
        if store:
            self.put(a[0], s, res)

    def x_AND(self, a): self._logic(a, lambda x, y: x & y)
    def x_OR(self, a): self._logic(a, lambda x, y: x | y)
    def x_XOR(self, a): self._logic(a, lambda x, y: x ^ y)
    def x_TEST(self, a): self._logic(a, lambda x, y: x & y, store=False)

    def _incdec(self, a, delta):
        s = self.size_of(a)
        cf = self.flags["CF"]
        x = self.get(a[0], s)
        res = self._add(x, 1, 0, s) if delta > 0 else self._sub(x, 1, 0, s)
        self.flags["CF"] = cf
        self.put(a[0], s, res)

    def x_INC(self, a): self._incdec(a, 1)
    def x_DEC(self, a): self._incdec(a, -1)

    def x_NEG(self, a):
        s = self.size_of(a)
        self.put(a[0], s, self._sub(0, self.get(a[0], s), 0, s))

    def x_NOT(self, a):
        s = self.size_of(a)
        self.put(a[0], s, ~self.get(a[0], s))

    def _shift(self, a, kind):
        s = self.size_of(a[:1])
        m, sign = MASK[s], SIGN[s]
        count = self.get(a[1], 1) & 0x1F
        v = self.get(a[0], s)
        if count == 0:
            return
        for _ in range(count):
            if kind in ("shl", "sal"):
                self.flags["CF"] = int(bool(v & sign)); v = (v << 1) & m
            elif kind == "shr":
                self.flags["CF"] = v & 1; v >>= 1
            elif kind == "sar":
                self.flags["CF"] = v & 1; v = (v >> 1) | (v & sign)
            elif kind == "rol":
                b = int(bool(v & sign)); v = ((v << 1) | b) & m; self.flags["CF"] = b
            else:
                b = v & 1; v = (v >> 1) | (sign if b else 0); self.flags["CF"] = b
        if kind in ("shl", "sal", "shr", "sar"):
            self._szp(v, s)
        self.put(a[0], s, v)

    def x_SHL(self, a): self._shift(a, "shl")
    def x_SAL(self, a): self._shift(a, "sal")
    def x_SHR(self, a): self._shift(a, "shr")
    def x_SAR(self, a): self._shift(a, "sar")
    def x_ROL(self, a): self._shift(a, "rol")
    def x_ROR(self, a): self._shift(a, "ror")

    def _mul(self, a, signed):
        s = self.size_of(a)
        src = self.get(a[0], s)
        acc = self.regs["AX"] & MASK[s]
        if signed:
            res = _signed(acc, s) * _signed(src, s)
            overflow = not (-SIGN[s] <= res < SIGN[s])
        else:
            res = acc * src
            overflow = res > MASK[s]
        res &= (1 << (8 * s * 2)) - 1
        if s == 1:
            self.regs["AX"] = res
        else:
            self.regs["AX"], self.regs["DX"] = res & 0xFFFF, res >> 16
        self.flags["CF"] = self.flags["OF"] = int(overflow)

    def x_MUL(self, a): self._mul(a, False)
    def x_IMUL(self, a): self._mul(a, True)

    def _div(self, a, signed):
        s = self.size_of(a)
        src = self.get(a[0], s)
        name = "IDIV" if signed else "DIV"
        if src == 0:
            raise Fault("DIVIDE_BY_ZERO", f"{name} by zero (divisor operand is 0)")
        raw = self.regs["AX"] if s == 1 else (self.regs["DX"] << 16) | self.regs["AX"]
        if signed:
            n = _signed(raw, 2 * s)
            d = _signed(src, s)
            q = abs(n) // abs(d) * (-1 if (n < 0) != (d < 0) else 1)
            r = n - q * d
            ok = -SIGN[s] <= q < SIGN[s]
        else:
            q, r = divmod(raw, src)
            ok = q <= MASK[s]
        if not ok:
            raise Fault("DIVIDE_OVERFLOW", f"{name} quotient does not fit in {8 * s} bits")
        if s == 1:
            self.regs["AX"] = ((r & 0xFF) << 8) | (q & 0xFF)
        else:
            self.regs["AX"], self.regs["DX"] = q & 0xFFFF, r & 0xFFFF

    def x_DIV(self, a): self._div(a, False)
    def x_IDIV(self, a): self._div(a, True)

    def x_CBW(self, a):
        al = self.getreg("AL")
        self.regs["AX"] = al | (0xFF00 if al & 0x80 else 0)

    def x_CWD(self, a):
        self.regs["DX"] = 0xFFFF if self.regs["AX"] & 0x8000 else 0

    def x_PUSH(self, a): self.push(self.get(a[0], 2))
    def x_POP(self, a): self.put(a[0], 2, self.pop())

    def x_CALL(self, a):
        self.push(self.ip + 1)
        self._next = a[0][1]

    def x_RET(self, a):
        v = self.pop()
        if v > len(self.prog.instrs):
            raise Fault("BAD_RETURN", f"RET popped {v:04X}h, which is not a valid return address")
        self._next = v

    def x_JMP(self, a): self._jump(a[0][1])

    def x_LOOP(self, a):
        self.regs["CX"] = (self.regs["CX"] - 1) & 0xFFFF
        if self.regs["CX"]:
            self._jump(a[0][1])

    def x_JCXZ(self, a):
        if self.regs["CX"] == 0:
            self._jump(a[0][1])

    def x_NOP(self, a): pass
    def x_CLC(self, a): self.flags["CF"] = 0
    def x_STC(self, a): self.flags["CF"] = 1
    def x_CMC(self, a): self.flags["CF"] ^= 1

    def x_HLT(self, a):
        self.status = "halted"

    def _emit(self, ch: str):
        if self.out_len < MAX_OUTPUT:
            self.out.append(ch)
            self.out_len += len(ch)

    def x_INT(self, a):
        n = a[0][1]
        ah = self.getreg("AH")
        if n == 0x20:
            self.exit_code = 0
            self.status = "halted"
        elif n == 0x21 and ah == 0x02:
            self._emit(chr(self.getreg("DL")))
        elif n == 0x21 and ah == 0x09:
            addr = self.regs["DX"]
            for _ in range(4096):
                ch = self.mem[addr]
                if ch == 0x24:
                    break
                self._emit(chr(ch))
                addr = (addr + 1) & 0xFFFF
            else:
                raise Fault("INVALID_INTERRUPT", "INT 21h/09 string has no '$' terminator")
        elif n == 0x21 and ah == 0x4C:
            self.exit_code = self.getreg("AL")
            self.status = "halted"
        else:
            raise Fault("INVALID_INTERRUPT", f"Unsupported INT {n:02X}h with AH={ah:02X}h")

    # ---- inspection
    def stack_words(self, limit: int = 16) -> list[dict]:
        out, sp = [], self.regs["SP"]
        while sp < STACK_TOP and len(out) < limit:
            out.append({"addr": sp, "value": self.mread(sp, 2)})
            sp += 2
        return out

    def snapshot(self) -> dict:
        ins = self.prog.instrs[self.ip] if self.ip < len(self.prog.instrs) else None
        regs = dict(self.regs)
        regs["IP"] = self.ip
        return {
            "status": self.status,
            "steps": self.steps,
            "ip": self.ip,
            "line": ins.line if ins else None,
            "instruction": ins.text if ins else None,
            "regs": regs,
            "flags": dict(self.flags),
            "stack": self.stack_words(),
            "stack_depth": (STACK_TOP - self.regs["SP"]) // 2,
            "output": "".join(self.out),
            "exit_code": self.exit_code,
            "fault": self.fault,
            "trace": list(self.trace),
        }
