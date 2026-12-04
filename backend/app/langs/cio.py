"""C stdio on virtual datasets: fopen/fclose/fputs/fprintf/fgets/feof, plus printf-style formatting."""
from __future__ import annotations

import re

from .common import Abend, split_top


class CFiles:
    """Mixin for C. Expects: ds (DatasetStore), ev, rd, wr, cstr."""

    def init_files(self):
        self.handles: dict[int, dict] = {}

    def cformat(self, fmt_text: str, vals: list) -> str:
        def one(mm):
            if mm.group(2) == "%": return "%"
            v = vals.pop(0)
            k = mm.group(2)
            if k == "s": return v if isinstance(v, str) else self.cstr(v)
            if k == "c": return chr(int(v))
            if k == "x": return format(int(v), "x")
            if k == "f": return f"{float(v):.6f}"
            return str(int(v))
        return re.sub(r"%(-?\d*)(?:l)?([dicsxuf%])", one, fmt_text.encode().decode("unicode_escape"))

    def text_arg(self, v) -> str:
        return v.encode().decode("unicode_escape") if isinstance(v, str) else self.cstr(v)

    def file_call(self, name: str, args: list):
        """Returns (handled, value) for the stdio functions."""
        if name == "fopen":
            dd, mode = re.sub(r"^DD:", "", self.text_arg(args[0]), flags=re.I).upper(), self.text_arg(args[1])
            data = self.ds.input(dd) if mode.startswith("r") else self.ds.output(dd, extend=mode.startswith("a"))
            if data is None: return True, 0  # NULL, as in C
            h = len(self.handles) + 1
            self.handles[h] = {"dd": dd, "mode": mode, "data": data, "pos": 0}
            return True, h
        if name in ("fclose", "feof", "fputs", "fgets"):
            h = self.handles.get(int(args[-1] if name != "fputs" else args[1]))
            if h is None: raise Abend("INVALID_POINTER", f"{name}() called with a NULL or closed FILE pointer")
            if name == "fclose":
                self.handles.pop(int(args[0]))
                return True, 0
            if name == "feof": return True, int(h["pos"] >= len(h["data"]))
            if name == "fputs":
                self.put_text(h, self.text_arg(args[0]))
                return True, 0
            if h["pos"] >= len(h["data"]): return True, 0  # EOF: fgets returns NULL
            rec = h["data"][h["pos"]]
            h["pos"] += 1
            for k, ch in enumerate((rec + "\n")[:max(int(args[1]) - 1, 0)]): self.wr(int(args[0]) + k, ord(ch))
            self.wr(int(args[0]) + min(len(rec) + 1, max(int(args[1]) - 1, 0)), 0)
            return True, int(args[0])
        return False, None

    def put_text(self, h: dict, text: str) -> None:
        if not h["mode"].startswith(("w", "a")): raise Abend("FILE_ERROR", f"write to {h['dd']} opened read-only")
        for line in text.split("\n")[:-1] if text.endswith("\n") else text.split("\n"):
            h["data"].append(line)

    def fprintf_stmt(self, inner: str) -> None:
        args = split_top(inner)
        h = self.handles.get(int(self.ev(args[0])))
        if h is None: raise Abend("INVALID_POINTER", "fprintf() on a NULL or closed FILE pointer")
        self.put_text(h, self.cformat(args[1][1:-1], [self.ev(a) for a in args[2:]]))
