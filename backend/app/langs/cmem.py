"""Memory model for the C interpreter: word-addressed cells, a tracked heap, and struct layouts.

One cell holds one int, char or pointer, so sizeof(int) is 1 and a struct is one cell per member.
"""
from __future__ import annotations

import re

from .common import Abend

HEAP_BASE, HEAP_END = 0x8000, 0x8000 + 4096


class Memory:
    def __init__(self):
        self.mem: dict[int, int] = {}
        self.nxt, self.heap_nxt, self.next_id = 0x1000, HEAP_BASE, 1
        self.blocks: dict[int, dict] = {}

    def alloc(self, n: int, init=0) -> int:
        a = self.nxt
        for k in range(n): self.mem[a + k] = init
        self.nxt += n + 1  # one unmapped guard cell after every object
        return a

    def intern(self, s: str) -> int:
        a = self.alloc(len(s) + 1)
        for k, ch in enumerate(s): self.mem[a + k] = ord(ch)
        return a

    def _bad(self, a: int, verb: str) -> Abend:
        if a == 0: return Abend("INVALID_POINTER", f"NULL pointer dereference ({verb})")
        b = next((b for b in self.blocks.values() if b["freed"] and b["addr"] <= a < b["addr"] + b["size"]), None)
        if b: return Abend("INVALID_POINTER", f"Use after free: heap block #{b['id']} (0x{b['addr']:04X}) was freed at line {b['free_line']}")
        return Abend("INVALID_POINTER", f"Invalid storage address 0x{a:04X} ({verb})")

    def rd(self, a):
        a = int(a)
        if a not in self.mem: raise self._bad(a, "read")
        return self.mem[a]

    def wr(self, a, v):
        a = int(a)
        if a not in self.mem: raise self._bad(a, "store")
        self.mem[a] = self.intern(v) if isinstance(v, str) else v

    # ---- heap
    def malloc(self, n, line: int) -> int:
        size = max(1, int(n))
        if self.heap_nxt + size + 1 > HEAP_END: return 0  # out of heap: malloc returns NULL
        a = self.heap_nxt
        for k in range(size): self.mem[a + k] = 0
        self.blocks[a] = {"id": self.next_id, "addr": a, "size": size, "freed": False, "line": line, "free_line": None}
        self.next_id += 1
        self.heap_nxt += size + 1
        return a

    def free(self, p, line: int) -> None:
        p = int(p)
        if p == 0: return
        b = self.blocks.get(p)
        if b is None: raise Abend("HEAP_ERROR", f"free(0x{p:04X}): not the start of a heap block")
        if b["freed"]: raise Abend("HEAP_ERROR", f"Double free of heap block #{b['id']} (first freed at line {b['free_line']})")
        for k in range(b["size"]): self.mem.pop(p + k, None)
        b["freed"], b["free_line"] = True, line

    def leaks(self) -> list[dict]:
        return [b for b in self.blocks.values() if not b["freed"]]

    def heap_rows(self, final: bool = False) -> list[dict]:
        return [{"name": f"heap#{b['id']}", "addr": f"0x{b['addr']:04X}", "len": b["size"],
                 "value": "(freed)" if b["freed"] else str([self.mem.get(b["addr"] + k) for k in range(min(b["size"], 8))]),
                 "note": ("FREED @L%s" % b["free_line"]) if b["freed"] else ("LEAKED" if final else "LIVE") + f" (malloc @L{b['line']})"}
                for b in self.blocks.values()]


class Structs:
    """struct definitions and typedef aliases."""

    def __init__(self):
        self.defs: dict[str, dict] = {}
        self.alias: dict[str, str] = {}

    def define(self, tag: str, member_decls: list[str]) -> None:
        members, off = {}, 0
        for d in member_decls:
            m = re.match(r"^(struct\s+\w+|\w+)\s*(\*?)\s*(\w+)(?:\[(\d+)\])?$", d.strip())
            if not m: raise Abend("SYNTAX_ERROR", f"unsupported struct member: {d}")
            stype = self.of(m.group(1))
            size = int(m.group(4)) if m.group(4) else self.size(stype) if stype and not m.group(2) else 1
            members[m.group(3)] = (off, size, stype, bool(m.group(2)))
            off += size
        self.defs[tag] = {"size": off, "members": members}

    def of(self, type_text: str):
        m = re.match(r"struct\s+(\w+)", type_text.strip())
        return m.group(1) if m else self.alias.get(type_text.strip())

    def size(self, tag: str) -> int:
        if tag not in self.defs: raise Abend("SYNTAX_ERROR", f"struct {tag} is not defined")
        return self.defs[tag]["size"]

    def member(self, tag: str, name: str):
        if tag not in self.defs or name not in self.defs[tag]["members"]:
            raise Abend("SYNTAX_ERROR", f"struct {tag} has no member '{name}'")
        return self.defs[tag]["members"][name]
