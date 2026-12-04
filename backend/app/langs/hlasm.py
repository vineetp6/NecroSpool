"""HLASM (System/370 style) subset: R0-R15, PSW condition code, storage, branches, SVCs."""
from __future__ import annotations

import re

from .common import Abend, Interp, split_top

LOW, MEM_SIZE, STACK_MAX = 0x100, 0x10000, 32
MASKS = {"B": 15, "BE": 8, "BZ": 8, "BNE": 7, "BNZ": 7, "BL": 4, "BM": 4, "BH": 2, "BP": 2,
         "BNL": 11, "BNM": 11, "BNH": 13, "BNP": 13, "BO": 1, "BNO": 14, "NOP": 0}
IGNORED = {"START", "CSECT", "USING", "DROP", "END", "TITLE", "PRINT", "ENTRY", "EXTRN", "LTORG", "AMODE", "RMODE", "SPACE", "EJECT"}


def s32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def _operand_field(s: str) -> str:
    q = False
    for i, ch in enumerate(s):
        if ch == "'":
            q = not q
        elif ch.isspace() and not q:
            return s[:i]
    return s


class HLASM(Interp):
    lang = "hlasm"

    def __init__(self, source, **kw):
        super().__init__(source, **kw)
        self.R = [0] * 16
        self.R[14] = -1  # return-to-OS sentinel
        self.mem = bytearray(MEM_SIZE)
        self.labels: dict[str, int] = {}
        self.data: dict[str, int] = {}
        self.cursor, self.pc, self.stack, self.code, self.lits, self.lens = 0x200, 0, [], [], {}, {}
        self._assemble()

    # ---- assembly
    def _define(self, name, val, ln):
        if name.upper() in self.labels:
            raise Abend("SYNTAX_ERROR", f"line {ln}: duplicate symbol {name}")
        self.labels[name.upper()] = val

    def _data(self, op, field, label, ln):
        if op == "DS" and re.match(r"^0", field):
            self.cursor = (self.cursor + 3) & ~3 if field[1:2] == "F" else self.cursor
            if label: self._define(label, self.cursor, ln)
            return
        for k, item in enumerate(split_top(field)):
            m = re.match(r"^(\d*)([FHCX])L?(\d*)(?:'(.*)')?$", item, re.I)
            if not m:
                raise Abend("SYNTAX_ERROR", f"line {ln}: bad storage operand '{item}'")
            rep, t, ln_, val = int(m.group(1) or 1), m.group(2).upper(), m.group(3), m.group(4)
            if t == "F" and not ln_: self.cursor = (self.cursor + 3) & ~3
            if t == "H" and not ln_: self.cursor = (self.cursor + 1) & ~1
            if k == 0 and label:
                self._define(label, self.cursor, ln); self.data[label.upper()] = self.cursor
            for _ in range(rep):
                if t == "C":
                    b = (val or "").encode("cp037", "replace")  # storage is EBCDIC
                    size = int(ln_) if ln_ else (len(b) if op == "DC" else 1)
                    data = b.ljust(size)[:size]
                elif t == "X":
                    b = bytes.fromhex(val or "00")
                    size = int(ln_) if ln_ else len(b)
                    data = b.rjust(size, b"\0")[-size:]
                else:
                    size = int(ln_) if ln_ else (4 if t == "F" else 2)
                    data = (int(val or 0) & ((1 << 8 * size) - 1)).to_bytes(size, "big")
                if op == "DC":
                    self.mem[self.cursor:self.cursor + size] = data
                if k == 0 and label and label.upper() not in self.lens:
                    self.lens[label.upper()] = size  # the L' length attribute
                self.cursor += size
    def _assemble(self):
        for ln, raw in enumerate(self.source.splitlines(), 1):
            if raw.startswith("*") or not raw.strip():
                continue
            m = re.match(r"^(\S+)?\s+(\S+)\s*(.*)$", raw.rstrip())
            if not m:
                raise Abend("SYNTAX_ERROR", f"line {ln}: cannot parse '{raw.strip()}'")
            label, op, rest = m.group(1), m.group(2).upper(), _operand_field(m.group(3).strip())
            if op in ("DC", "DS"):
                self._data(op, rest, label, ln)
            elif op == "EQU":
                self._define(label, int(rest), ln)
            elif op in IGNORED:
                continue
            else:
                if label: self._define(label, len(self.code), ln)
                self.code.append((ln, op, split_top(rest), f"{op} {rest}".strip()))

    # ---- operand helpers
    def reg(self, tok: str) -> int:
        m = re.fullmatch(r"R?(\d+)", tok.strip(), re.I)
        if not m or int(m.group(1)) > 15:
            raise Abend("SYNTAX_ERROR", f"bad register '{tok}'")
        return int(m.group(1))

    def sym(self, tok: str) -> int:
        tok = tok.strip()
        m = re.fullmatch(r"L'(\w+)", tok, re.I)
        if m and m.group(1).upper() in self.lens: return self.lens[m.group(1).upper()]
        if re.fullmatch(r"-?\d+", tok): return int(tok)
        m = re.fullmatch(r"(\w+)\s*([+-])\s*(\d+)", tok)
        if m and m.group(1).upper() in self.labels: return self.labels[m.group(1).upper()] + (1 if m.group(2) == "+" else -1) * int(m.group(3))
        if tok.upper() in self.labels: return self.labels[tok.upper()]
        raise Abend("UNDEFINED", f"undefined symbol '{tok}'")

    def ea(self, tok: str) -> int:
        tok = tok.strip()
        m = re.match(r"^=([FHCX])'(.*)'$", tok, re.I)
        if m:  # literal pool entry (allocated once per distinct literal)
            if tok not in self.lits:
                k, body = m.group(1).upper(), m.group(2)
                data = (body.encode("cp037", "replace") if k == "C" else bytes.fromhex(body) if k == "X"
                        else (int(body) & ((1 << (32 if k == "F" else 16)) - 1)).to_bytes(4 if k == "F" else 2, "big"))
                if k in "FH": self.cursor = (self.cursor + len(data) - 1) & ~(len(data) - 1)
                self.lits[tok], self.cursor = self.cursor, self.cursor + len(data)
                self.mem[self.lits[tok]:self.lits[tok] + len(data)] = data
                self.lens[tok.upper()] = len(data)
            return self.lits[tok]
        m = re.match(r"^([^()]*)\((.*)\)$", tok)
        if not m:
            return self.sym(tok)
        parts = [p.strip() for p in m.group(2).split(",")]
        regs = [R for R in (self.R[self.reg(p)] if self.reg(p) else 0 for p in parts if p)]
        return (self.sym(m.group(1)) if m.group(1).strip() else 0) + sum(regs)

    def ss(self, tok: str):
        """SS-format first operand: NAME(len), D(len), or D(len,B). A bare NAME uses its length attribute."""
        m = re.match(r"^([^()]*)\(\s*(\w+)\s*(?:,\s*(\w+)\s*)?\)$", tok.strip())
        if not m:
            if tok.strip().upper() not in self.lens: raise Abend("SYNTAX_ERROR", f"{tok}: length required (use NAME(len))")
            return self.sym(tok), self.lens[tok.strip().upper()]
        base = self.R[self.reg(m.group(3))] if m.group(3) and self.reg(m.group(3)) else 0
        return (self.sym(m.group(1)) if m.group(1).strip() else 0) + base, self.sym(m.group(2))

    def imm_byte(self, tok: str) -> int:
        m = re.fullmatch(r"([CX])'(.*)'", tok.strip(), re.I)
        if m: return (m.group(2).encode("cp037")[:1] if m.group(1).upper() == "C" else bytes.fromhex(m.group(2))[:1])[0]
        return self.sym(tok) & 0xFF

    def rw(self, a: int) -> int:
        self._chk(a, 4)
        return int.from_bytes(self.mem[a:a + 4], "big", signed=True)

    def ww(self, a: int, v: int):
        self._chk(a, 4)
        self.mem[a:a + 4] = (v & 0xFFFFFFFF).to_bytes(4, "big")

    def _chk(self, a: int, n: int):
        if a < LOW or a + n > MEM_SIZE:
            raise Abend("INVALID_POINTER", f"Addressing/protection exception at storage address {a & 0xFFFFFFFF:08X}")

    def setcc(self, v: int):
        self.cc = 3 if not -(1 << 31) <= v < (1 << 31) else (0 if v == 0 else 1 if v < 0 else 2)
        return s32(v)

    # ---- execution
    def execute(self):
        while 0 <= self.pc < len(self.code):
            ln, op, a, text = self.code[self.pc]
            self.tick(ln, text)
            self.pc = self.step(op, a)
            if self.pc < 0:
                return

    def step(self, op, a) -> int:
        R, nxt = self.R, self.pc + 1
        rr = op in ("LR", "LTR", "AR", "SR", "CR", "MR", "DR")
        if op in MASKS or op == "BC":
            mask = MASKS.get(op, 0) if op != "BC" else self.sym(a[0])
            if mask & (8 >> self.cc):
                return self.sym(a[-1])
        elif op == "BCT" or op == "BCTR":
            i = self.reg(a[0]); R[i] = s32(R[i] - 1)
            if R[i] != 0:
                return self.sym(a[1])
        elif op in ("BR", "BALR", "BAL"):
            if op == "BR":
                t = R[self.reg(a[0])]
                if t == -1: return -1
                if not 0 <= t <= len(self.code): raise Abend("INVALID_POINTER", f"BR to invalid address {t}")
                if self.frames: self.frames.pop()
                return t
            R[self.reg(a[0])] = nxt
            if op == "BAL":
                self.push(a[1]); return self.sym(a[1])
            return nxt
        elif op == "LA": R[self.reg(a[0])] = s32(self.ea(a[1]))
        elif op in ("L", "LR", "LTR"):
            v = R[self.reg(a[1])] if rr else self.rw(self.ea(a[1]))
            R[self.reg(a[0])] = v
            if op == "LTR": self.setcc(v)
        elif op == "ST": self.ww(self.ea(a[1]), R[self.reg(a[0])])
        elif op in ("A", "AR", "S", "SR", "C", "CR"):
            x = R[self.reg(a[0])]
            y = R[self.reg(a[1])] if rr else self.rw(self.ea(a[1]))
            if op[0] == "C":
                self.cc = 0 if x == y else 1 if x < y else 2
            else:
                R[self.reg(a[0])] = self.setcc(x + y if op[0] == "A" else x - y)
        elif op in ("M", "MR", "D", "DR"):
            i = self.reg(a[0])
            if i % 2: raise Abend("SPECIFICATION", f"{op} needs an even register pair, got R{i}")
            y = R[self.reg(a[1])] if rr else self.rw(self.ea(a[1]))
            if op[0] == "M":
                p = R[i + 1] * y
                R[i], R[i + 1] = s32(p >> 32), s32(p)
            else:
                if y == 0: raise Abend("DIVIDE_BY_ZERO", "Fixed-point divide exception: divisor is zero")
                n = (R[i] << 32) | (R[i + 1] & 0xFFFFFFFF)
                q = abs(n) // abs(y) * (-1 if (n < 0) != (y < 0) else 1)
                if not -(1 << 31) <= q < (1 << 31): raise Abend("DIVIDE_BY_ZERO", "Fixed-point divide exception: quotient too large")
                R[i], R[i + 1] = s32(n - q * y), q
        elif op in ("SLL", "SRL"):
            i, n = self.reg(a[0]), self.sym(a[1]) & 63
            R[i] = s32((R[i] << n) if op == "SLL" else ((R[i] & 0xFFFFFFFF) >> n))
        elif op in ("MVC", "CLC"):
            dst, n = self.ss(a[0])
            src = self.ea(a[1])
            if not 1 <= n <= 256: raise Abend("SPECIFICATION", f"{op} length {n} is outside 1..256")
            self._chk(dst, n); self._chk(src, n)
            if op == "MVC":
                for k in range(n): self.mem[dst + k] = self.mem[src + k]  # left to right, so overlapping MVC propagates
            else:
                x, y = bytes(self.mem[dst:dst + n]), bytes(self.mem[src:src + n])
                self.cc = 0 if x == y else 1 if x < y else 2  # EBCDIC collating sequence
        elif op in ("MVI", "CLI"):
            dst, b = self.ea(a[0]), self.imm_byte(a[1])
            self._chk(dst, 1)
            if op == "MVI": self.mem[dst] = b
            else: self.cc = 0 if self.mem[dst] == b else 1 if self.mem[dst] < b else 2
        elif op in ("STM", "LM"):
            lo, hi, base = self.reg(a[0]), self.reg(a[1]), self.ea(a[2])
            for k in range((hi - lo) % 16 + 1):
                r = (lo + k) % 16
                if op == "STM": self.ww(base + 4 * k, R[r])
                else: R[r] = self.rw(base + 4 * k)
        elif op == "PUSH":  # simulator extension: PUSH Rn / POP Rn on a 32-word stack
            if len(self.stack) >= STACK_MAX: raise Abend("STACK_OVERFLOW", f"Stack exhausted at {STACK_MAX} words")
            self.stack.append(R[self.reg(a[0])])
        elif op == "POP":
            if not self.stack: raise Abend("STACK_UNDERFLOW", "POP on an empty stack")
            R[self.reg(a[0])] = self.stack.pop()
        elif op == "SVC":
            n = self.sym(a[0])
            if n == 1: self.emit(f"{R[1]}\n")
            elif n == 2:
                self._chk(R[1] & 0xFFFFFFFF, max(R[0], 1))
                self.emit(bytes(self.mem[R[1]:R[1] + R[0]]).decode("cp037") + "\n")
            elif n == 3:
                self.exit_code = R[15]; return -1
            else: raise Abend("INVALID_SVC", f"SVC {n} is not supported (use 1=print R1, 2=print R0 bytes at R1, 3=exit)")
        else:
            raise Abend("SYNTAX_ERROR", f"unknown operation '{op}'")
        return nxt

    def view(self) -> dict:
        regs = {f"R{i}": v for i, v in enumerate(self.R)}
        end = min(self.cursor, 0x200 + 512)
        raw = bytes(self.mem[0x200:end])
        text = "".join(c if c.isprintable() and ord(c) < 0x7F else "." for c in raw.decode("cp037"))
        return {"regs": regs, "psw_cc": self.cc, "ip": self.pc,
                "mem": {"base": 0x200, "hex": raw.hex().upper(), "ebcdic": text},
                "mem_labels": {k: v for k, v in self.data.items()},
                "stack": [{"addr": i, "value": v} for i, v in enumerate(reversed(self.stack))],
                "vars": {k: self.rw(v) if v + 4 <= MEM_SIZE else 0 for k, v in self.data.items()}}
