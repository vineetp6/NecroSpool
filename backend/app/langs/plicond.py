"""PL/I conditions: ON units, SIGNAL, GOTO, and sequential FILE I/O that raises ENDFILE.

An ON unit is a single statement or a BEGIN ... END block. When a condition is raised the handler runs, the
trace shows the jump, and execution resumes after the statement that raised it. With no handler the
condition becomes the matching abend (ZERODIVIDE S0C9, CONVERSION S0C7, SUBSCRIPTRANGE S0C4, ENDFILE S001).
"""
from __future__ import annotations

import re

from .common import Abend

KIND_OF = {"ZERODIVIDE": "DIVIDE_BY_ZERO", "CONVERSION": "DATA_EXCEPTION", "SUBSCRIPTRANGE": "SUBSCRIPT_RANGE",
           "ENDFILE": "FILE_ERROR", "ERROR": "CONDITION"}
COND_OF = {v: k for k, v in KIND_OF.items() if k != "ERROR"}
ON_RE = re.compile(r"^ON\s+(?:CONDITION\s*\(\s*(\w+)\s*\)|(\w+)(?:\s*\(\s*\w+\s*\))?)\s*(.*)$", re.I)


class Goto(Exception):
    def __init__(self, label: str):
        self.label = label


def split_on(entries):
    """'ON cond stmt' -> ('ON cond'), (stmt)."""
    out = []
    for n, t in entries:
        m = ON_RE.match(t)
        if m:
            out.append((n, "ON " + (m.group(1) or m.group(2)).upper()))
            if m.group(3): out.append((n, m.group(3)))
        else:
            out.append((n, t))
    return out


def label_entries(entries):
    """Strip 'LABEL:' prefixes (except PROCEDURE/BEGIN), returning the new list and label -> index."""
    out, labels = [], {}
    for n, t in entries:
        m = re.match(r"^(\w+)\s*:\s*(.*)$", t)
        if m and not re.match(r"^(PROC|BEGIN)", m.group(2), re.I):
            labels[m.group(1).upper()] = len(out)
            out.append((n, m.group(2) or "NULL"))
        else:
            out.append((n, t))
    return out, labels


class PliConditions:
    """Mixin for PLI (needs T, tick, ev, assign, match_end, skip, ds)."""

    def init_cond(self):
        self.handlers: dict[str, int] = {}
        self.active: set[str] = set()
        self.pfiles: dict[str, dict] = {}
        self.labels: dict[str, int] = {}

    def cond_of(self, e):
        if getattr(e, "cond", None): return e.cond
        if isinstance(e, ZeroDivisionError): return "ZERODIVIDE"
        return COND_OF.get(getattr(e, "kind", ""))

    def raise_cond(self, cond: str, msg: str):
        a = Abend(KIND_OF.get(cond, "CONDITION"), msg)
        a.cond = cond
        raise a

    def skip(self, i):
        if re.match(r"^ON\s+\w+$", self.T[i][1], re.I): return super().skip(i + 1)
        return super().skip(i)

    def run_range(self, lo, hi):
        i = lo
        while i < hi:
            try:
                i = self.unit(i)
            except Goto as g:
                tgt = self.labels.get(g.label)
                if tgt is None: raise Abend("UNDEFINED", f"GO TO target {g.label} is not a label")
                if not lo <= tgt < hi: raise
                i = tgt

    def unit(self, i):
        n, t = self.T[i]
        if re.match(r"^ON\s+\w+$", t, re.I):
            self.tick(n, t)
            self.handlers[t.split()[1].upper()] = i + 1
            return self.skip(i + 1)
        if t.upper() == "BEGIN":
            end = self.match_end(i)
            self.tick(n, t)
            self.run_range(i + 1, end)
            return end + 1
        try:
            return super().unit(i)
        except (ZeroDivisionError, Abend) as e:
            cond = self.cond_of(e)
            key = cond if cond in self.handlers else ("ERROR" if "ERROR" in self.handlers and cond else None)
            if key is None or key in self.active: raise
            h = self.handlers[key]
            self.tick(n, f"ON-UNIT {key} raised ({getattr(e, 'message', 'divide by zero')}) -> handler at line {self.T[h][0]}")
            self.active.add(key)
            try: self.unit(h)
            finally: self.active.discard(key)
            return self.skip(i)

    # ---- statements handled by PLI.simple
    def cond_stmt(self, t: str) -> bool:
        m = re.match(r"^SIGNAL\s+(?:CONDITION\s*\(\s*(\w+)\s*\)|(\w+))", t, re.I)
        if m:
            self.raise_cond((m.group(1) or m.group(2)).upper(), f"SIGNAL {(m.group(1) or m.group(2)).upper()} statement")
        m = re.match(r"^GO\s*TO\s+(\w+)$", t, re.I)
        if m: raise Goto(m.group(1).upper())
        m = re.match(r"^OPEN\s+FILE\s*\(\s*(\w+)\s*\)\s*(INPUT|OUTPUT)?", t, re.I)
        if m:
            name, mode = m.group(1).upper(), (m.group(2) or "INPUT").upper()
            data = self.ds.input(name) if mode == "INPUT" else self.ds.output(name)
            if data is None: raise Abend("OPEN_ERROR", f"IEC130I {name} DD statement is missing or the dataset was not found")
            self.pfiles[name] = {"mode": mode, "data": data, "pos": 0}
            return True
        m = re.match(r"^READ\s+FILE\s*\(\s*(\w+)\s*\)\s*INTO\s*\(\s*(\w+)\s*\)$", t, re.I)
        if m:
            f = self._pfile(m.group(1), "INPUT")
            if f["pos"] >= len(f["data"]): self.raise_cond("ENDFILE", f"ENDFILE({m.group(1).upper()}): no more records")
            f["pos"] += 1
            self.assign(m.group(2), f["data"][f["pos"] - 1])
            return True
        m = re.match(r"^WRITE\s+FILE\s*\(\s*(\w+)\s*\)\s*FROM\s*\(\s*(.+)\s*\)$", t, re.I)
        if m:
            self._pfile(m.group(1), "OUTPUT")["data"].append(str(self.ev(m.group(2))))
            return True
        m = re.match(r"^CLOSE\s+FILE\s*\(\s*(\w+)\s*\)$", t, re.I)
        if m:
            self.pfiles.pop(m.group(1).upper(), None)
            return True
        return False

    def _pfile(self, name: str, mode: str) -> dict:
        f = self.pfiles.get(name.upper())
        if not f or f["mode"] != mode:
            raise Abend("FILE_ERROR", f"I/O on FILE({name.upper()}) which is not open for {mode}")
        return f
