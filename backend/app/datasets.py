"""Virtual datasets: the per-run store seen by programs, and the job catalog (plain datasets + GDGs)."""
from __future__ import annotations

import copy
import re

GDG_RE = re.compile(r"^([A-Z0-9@#$.\-]+)\(([+-]?\d+)\)$", re.I)
MAX_RECORDS = 5000


class DatasetError(Exception):
    """Allocation or open failure (abend S013)."""


class DatasetStore:
    """What a running program can reach: DD name -> list of records.

    Standalone runs (strict=False) create output files on demand. JCL steps (strict=True) only see the
    DDs the step allocated, so opening anything else is the classic 'DD statement missing' failure.
    """

    def __init__(self, files: dict | None = None, strict: bool = False):
        self.files: dict[str, list[str]] = {k.upper(): list(v) for k, v in (files or {}).items()}
        self.modes: dict[str, str] = {}
        self.strict = strict

    def attach(self, name: str, records: list[str], mode: str = "") -> None:
        self.files[name.upper()] = records  # shared reference: writes land in the job's dataset
        self.modes[name.upper()] = mode

    def input(self, name: str):
        return self.files.get(name.upper())

    def output(self, name: str, extend: bool = False):
        key = name.upper()
        if key not in self.files:
            if self.strict:
                return None
            self.files[key] = []
        elif not (extend or self.modes.get(key) == "MOD"):
            del self.files[key][:]
        return self.files[key]

    def snapshot(self) -> dict:
        return {k: list(v) for k, v in self.files.items()}


def gen_name(base: str, gen: int) -> str:
    return f"{base}.G{gen:04d}V00"


class Catalog:
    """In-memory system catalog shared by all jobs in this process. GDG generations are committed per job."""

    LIMIT = 5

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.datasets: dict[str, list[str]] = {}
        self.gdgs: dict[str, dict] = {}
        self.define_gdg("PAYROLL.MASTER", seed=[["SMITH     00100", "JONES     00250"], ["SMITH     00110", "JONES     00260"]])
        self.define_gdg("PAYROLL.BACKUP")

    def define_gdg(self, base: str, limit: int = LIMIT, seed: list | None = None) -> dict:
        g = self.gdgs.setdefault(base.upper(), {"limit": limit, "next": 1, "gens": []})
        for recs in seed or []:
            self.add_gen(base, recs, "SEED")
        return g

    def next_gen(self, base: str) -> int:
        return self.gdgs[base.upper()]["next"] if base.upper() in self.gdgs else 1

    def add_gen(self, base: str, records: list[str], job: str) -> int:
        g = self.define_gdg(base)
        n = g["next"]
        g["gens"].append({"gen": n, "records": list(records), "job": job})
        g["next"] = n + 1
        del g["gens"][:-g["limit"]]  # oldest generations roll off
        return n

    def resolve(self, base: str, rel: int):
        """Generation dict for a relative number <= 0, else None."""
        g = self.gdgs.get(base.upper())
        idx = len(g["gens"]) - 1 + rel if g else -1
        return g["gens"][idx] if g and 0 <= idx < len(g["gens"]) and rel <= 0 else None

    def clone(self) -> "Catalog":
        return copy.deepcopy(self)

    def view(self) -> dict:
        return {"gdgs": [{"base": b, "limit": g["limit"], "generations": [
                    {"gen": x["gen"], "name": gen_name(b, x["gen"]), "records": len(x["records"]), "job": x["job"]} for x in g["gens"]]}
                 for b, g in sorted(self.gdgs.items())],
                "datasets": [{"name": k, "records": len(v)} for k, v in sorted(self.datasets.items())]}


CATALOG = Catalog()
