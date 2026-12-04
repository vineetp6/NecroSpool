"""COBOL sequential-file support: FILE-CONTROL / FD parsing and OPEN, READ ... AT END, WRITE, CLOSE.

Files live in the run's DatasetStore, so a COBOL step in a JCL job reads and writes real DD datasets.
A FILE STATUS variable turns I/O errors into status codes (as in COBOL); without one they abend.
"""
from __future__ import annotations

import re

from .common import Abend

STATUS_OK, STATUS_EOF = "00", "10"


class CobolFiles:
    """Mixin for Cobol. Expects: fields, vars, groups, store(), shown(), ds."""

    def init_files(self):
        self.cfiles: dict[str, dict] = {}
        self.groups: dict[str, list[str]] = {}
        self.fd_rec: dict[str, str] = {}

    def parse_select(self, text: str):
        for stmt in text.split("."):
            m = re.search(r"SELECT\s+(?:OPTIONAL\s+)?(\S+)\s+ASSIGN\s+(?:TO\s+)?(\S+)", stmt, re.I)
            if m:
                dd = re.sub(r"^(?:UT-S-|S-|UT-)", "", m.group(2).strip("'\""), flags=re.I)
                st = re.search(r"FILE\s+STATUS\s+(?:IS\s+)?(\S+)", stmt, re.I)
                self.cfiles[m.group(1).upper()] = {"assign": dd.upper(), "status": st.group(1).upper() if st else None,
                                                   "rec": None, "open": None, "data": None, "pos": 0}

    def link_records(self):
        for fd, rec in self.fd_rec.items():
            if fd in self.cfiles:
                self.cfiles[fd]["rec"] = rec

    def _file(self, name: str) -> dict:
        f = self.cfiles.get(name.strip().upper())
        if f is None:
            raise Abend("UNDEFINED", f"File {name} has no SELECT/FD entry")
        return f

    def _status(self, f: dict, code: str, kind: str = "FILE_ERROR", msg: str = "") -> bool:
        """Record a file status. Returns True when execution continues; abends if there is no FILE STATUS and code is an error."""
        if f["status"]:
            self.store(f["status"], code)
            return True
        if code not in (STATUS_OK, STATUS_EOF):
            raise Abend(kind, f"{msg} (file status {code})")
        return True

    # ---- record area <-> record text
    def load_record(self, f: dict, text: str) -> None:
        rec, kids = f["rec"], self.groups.get(f["rec"])
        if not kids:
            self.vars[rec] = text[:self.fields[rec]["len"]].rstrip()
            return
        pos = 0
        for c in kids:
            fld = self.fields[c]
            seg = text[pos:pos + fld["len"]].ljust(fld["len"])
            pos += fld["len"]
            if fld["num"]:
                s = seg.strip()
                self.vars[c] = (int(s) if not fld["dec"] else int(s) / 10 ** fld["dec"]) if s.isdigit() else seg  # junk stays junk
            else:
                self.vars[c] = seg.rstrip()

    def record_text(self, f: dict) -> str:
        rec, kids = f["rec"], self.groups.get(f["rec"])
        if not kids:
            return str(self.vars[rec]).ljust(self.fields[rec]["len"])[:self.fields[rec]["len"]]
        return "".join(self.shown(c) if self.fields[c]["num"] and not isinstance(self.vars[c], str)
                       else str(self.vars[c]).ljust(self.fields[c]["len"])[:self.fields[c]["len"]] for c in kids)

    # ---- statements
    def f_open(self, mode: str, names: list[str]) -> None:
        for name in names:
            f = self._file(name)
            if f["open"]:
                self._status(f, "41", "OPEN_ERROR", f"File {name} is already open")
                continue
            data = self.ds.input(f["assign"]) if mode == "INPUT" else self.ds.output(f["assign"], extend=(mode == "EXTEND"))
            if data is None:
                self._status(f, "35" if mode == "INPUT" else "37", "OPEN_ERROR",
                             f"IEC130I {f['assign']} DD statement is missing or the dataset was not found")
                continue
            f.update(open=mode, data=data, pos=0)
            self._status(f, STATUS_OK)

    def f_read(self, name: str) -> bool:
        """Reads the next record into the record area. Returns True at end of file."""
        f = self._file(name)
        if f["open"] != "INPUT":
            self._status(f, "47", "FILE_ERROR", f"READ on file {name} that is not open for input")
            return False
        if f["pos"] >= len(f["data"]):
            self._status(f, STATUS_EOF)
            if not f["status"]:
                f["eof_seen"] = True
            return True
        self.load_record(f, f["data"][f["pos"]])
        f["pos"] += 1
        self._status(f, STATUS_OK)
        return False

    def f_write(self, rec: str, source: str | None) -> None:
        f = next((x for x in self.cfiles.values() if x["rec"] == rec.upper()), None)
        if f is None:
            raise Abend("UNDEFINED", f"{rec} is not a record of any file")
        if f["open"] not in ("OUTPUT", "EXTEND"):
            self._status(f, "48", "FILE_ERROR", f"WRITE on file {rec} that is not open for output")
            return
        if source is not None:
            self.load_record(f, str(source)) if self.groups.get(f["rec"]) else self.store(rec, source)
        f["data"].append(self.record_text(f).rstrip())
        self._status(f, STATUS_OK)

    def f_close(self, names: list[str]) -> None:
        for name in names:
            f = self._file(name)
            f["open"] = None
            self._status(f, STATUS_OK)

    def files_view(self) -> list[dict]:
        return [{"name": n, "assign": f["assign"], "open": f["open"] or "closed", "position": f["pos"],
                 "records": len(f["data"]) if f["data"] is not None else 0} for n, f in self.cfiles.items()]
