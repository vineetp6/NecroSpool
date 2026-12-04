"""CLIST subset (TSO command procedures): SET &VAR, WRITE, IF/THEN/ELSE, DO/END loops, EXIT, &-functions.
References to unset &variables abend (U0016); arithmetic on non-numeric text is a data exception."""
from __future__ import annotations

import re

from .common import Abend, Stop, fmt
from .rexx import Rexx


class CLIST(Rexx):
    lang = "clist"

    def ev(self, text):
        text = re.sub(r"&SUBSTR\(\s*([^:,]+):([^,]+),\s*([^)]+)\)", r"SUBSTR(\3,\1,(\2)-(\1)+1)", text, flags=re.I)
        text = re.sub(r"&([A-Za-z_]\w*)\s*\(", r"\1(", text)  # &LENGTH(...) is a function call
        return super().ev(re.sub(r"&(?=[A-Za-z_])", "V__", text))

    def lookup(self, name):
        n = name.upper()
        if not n.startswith("V__"): return name  # unquoted CLIST text is a literal
        n = n[3:]
        if n not in self.vars: raise Abend("UNDEFINED", f"Variable &{n} has no value")
        return self.vars[n]

    def assign(self, name, v): self.vars[name.upper().lstrip("&")] = v

    def call(self, name, args):
        if name.upper() in ("EVAL", "STR"): return args[0] if args else ""
        return super().call(name, args)

    def simple(self, t):
        u = t.upper()
        if m := re.match(r"^SET\s+&?(\w+)\s*=\s*(.*)$", t, re.I):
            self.assign(m.group(1), self.ev(m.group(2)))
        elif m := re.match(r"^WRITE(NR)?(?:\s+(.*))?$", t, re.I):
            text = re.sub(r"&(\w+)", lambda x: fmt(self.lookup("V__" + x.group(1))), m.group(2) or "")
            self.emit(text + ("" if m.group(1) else "\n"))
        elif u.startswith("EXIT"):
            m = re.search(r"CODE\((.*?)\)", t, re.I)
            self.exit_code = int(self.num(self.ev(m.group(1)))) if m else 0
            raise Stop()
        elif re.match(r"^(PROC\b|CONTROL\b|GLOBAL\b)", u): pass
        else:
            raise Abend("SYNTAX_ERROR", f"Unsupported CLIST statement: {t}")
