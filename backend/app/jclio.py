"""JCL job-level data handling: IF/THEN/ELSE conditions, DD dispositions, GDG generations, dataset lineage."""
from __future__ import annotations

import re

from .datasets import GDG_RE, Catalog, DatasetError, gen_name
from .langs.common import Abend, Hooks, compile_expr, truthy

ATTRS = {"RC", "ABEND", "ABENDCC", "RUN"}
MNEMONICS = [(r"\bNOT\s*=", "<>"), (r"\bNE\b", "<>"), (r"\bEQ\b", "="), (r"\bGE\b", ">="), (r"\bGT\b", ">"),
             (r"\bLE\b", "<="), (r"\bLT\b", "<")]


def _prep(text: str) -> str:
    for pat, rep in MNEMONICS:
        text = re.sub(pat, rep, text, flags=re.I)
    return text


class IfCond(Hooks):
    """Evaluates an IF condition such as (STEP1.RC = 0 & STEP2.ABEND) against the steps that have run."""
    ident = r"[A-Za-z_@#$][\w@#$.]*"

    def __init__(self, results: dict):
        self.results = {k.upper(): v for k, v in results.items()}

    @classmethod
    def check(cls, text: str) -> None:
        compile_expr(_prep(text), cls.ident, True, False)  # raises Abend on bad syntax

    def lookup(self, name):
        parts = name.upper().split(".")
        if parts[-1] not in ATTRS:
            return name  # bare word such as an abend code (S0C9)
        attr, step = parts[-1], ".".join(parts[:-1])
        ran = [r for r in self.results.values() if r.get("ran")]
        if not step:
            r = {"rc": max([x["rc"] for x in ran] or [0]), "abend": any(x["abend"] for x in ran),
                 "abendcc": next((x["abendcc"] for x in ran if x["abend"]), ""), "ran": bool(ran)}
        else:
            r = self.results.get(step)
            if not r or not r.get("ran"):
                raise Abend("UNDEFINED", f"step {step} did not run")
        return {"RC": r["rc"], "ABEND": int(r["abend"]), "ABENDCC": r["abendcc"], "RUN": int(r["ran"])}[attr]

    def test(self, text: str) -> bool:
        try:
            return truthy(self.ev(_prep(text)))
        except (Abend, ZeroDivisionError, TypeError, ValueError):
            return False  # a relational expression on a step that never ran is false


def parse_disp(value: str | None, has_dsn: bool = True):
    """DISP=(status,normal,abnormal) with MVS defaults."""
    v = (value or "").strip().strip("()")
    parts = [p.strip().upper() for p in v.split(",")] if v else []
    status = parts[0] if parts and parts[0] else "NEW"
    normal = parts[1] if len(parts) > 1 and parts[1] else ("DELETE" if status == "NEW" else "KEEP")
    abnormal = parts[2] if len(parts) > 2 and parts[2] else normal
    return status, normal, abnormal


class JobData:
    """Allocations and dispositions for one job. Nothing touches the catalog until commit()."""

    def __init__(self, catalog: Catalog, job: str):
        self.cat, self.job = catalog, job
        self.temp: dict[str, list] = {}
        self.pending: dict[tuple, list] = {}
        self.catlg: set = set()
        self.cat_new: dict[str, list] = {}
        self.cat_del: set = set()
        self.lineage: list[dict] = []
        self.sysout: dict[tuple, list] = {}
        self._step: list[dict] = []

    # ---- allocation
    def alloc(self, step) -> dict:
        """DD name -> (records list, mode). Raises DatasetError when a dataset cannot be allocated."""
        self._step, files = [], {}
        for dd in step.dds:
            nm = (dd.name or "").upper()
            p = dict((k, v) for k, v in dd.params if k)
            flags = [v.upper() for k, v in dd.params if k is None]
            if nm == "SYSIN" and dd.inline is not None:
                continue
            if "DUMMY" in flags:
                files[nm] = ([], "")
            elif dd.inline is not None:
                files[nm] = (list(dd.inline), "")
                self._note(step, nm, "(in-stream)", "(in-stream)", "", "READ", dd.inline)
            elif "SYSOUT" in p:
                files[nm] = (self.sysout.setdefault((step.name, nm), []), "")
            elif p.get("DSN") or p.get("DSNAME"):
                disp = parse_disp(p.get("DISP"))
                files[nm] = (self._resolve(step, nm, (p.get("DSN") or p.get("DSNAME")).upper(), disp), "MOD" if disp[0] == "MOD" else "")
        return files

    def _note(self, step, dd, dsn, resolved, disp, action, recs, key=None, d=None):
        rec = {"step": step.name, "dd": dd, "dsn": dsn, "resolved": resolved, "disp": disp, "action": action,
               "records": len(recs), "_list": recs, "_key": key, "_d": d}
        self.lineage.append(rec)
        self._step.append(rec)

    def _resolve(self, step, dd, dsn, disp):
        status = disp[0]
        label = ",".join(disp[:2])
        g = GDG_RE.match(dsn)
        if g:
            base, rel = g.group(1).upper(), int(g.group(2))
            if rel > 0:
                key = (base, rel)
                if status == "NEW":
                    self.pending[key] = []
                elif key not in self.pending:
                    raise DatasetError(f"IEC141I 013-18 {dsn}: generation was not created earlier in this job")
                lst = self.pending[key]
                resolved = gen_name(base, self.cat.next_gen(base) + rel - 1)
                self._note(step, dd, dsn, resolved, label, "CREATED" if status == "NEW" else "READ", lst, ("gdg", key), disp)
                return lst
            gen = self.cat.resolve(base, rel)
            if gen is None:
                raise DatasetError(f"IEC141I 013-18 {dsn}: generation not found in catalog (GDG {base})")
            self._note(step, dd, dsn, gen_name(base, gen["gen"]), label, "READ" if status in ("OLD", "SHR") else "UPDATED", gen["records"], ("gen", base), disp)
            return gen["records"]
        key = dsn
        if status == "NEW":
            self.temp[key] = []
            self.cat_new.pop(key, None)
            lst, action = self.temp[key], "CREATED"
        else:
            lst = self.temp.get(key) if key in self.temp else self.cat.datasets.get(key)
            if lst is None:
                raise DatasetError(f"IEC141I 013-18 {dsn}: data set not found")
            action = "READ" if status in ("OLD", "SHR") else "EXTENDED"
        self._note(step, dd, dsn, key, label, action, lst, ("ds", key), disp)
        return lst

    # ---- dispositions
    def finish_step(self, ok: bool) -> None:
        for rec in self._step:
            if rec["_d"] is None:
                continue
            lst, d = rec["_list"], (rec["_d"][1] if ok else rec["_d"][2])
            rec["records"] = len(lst)
            kind, ident = rec["_key"]
            if kind == "gdg":
                if d == "DELETE" or (not ok and rec["action"].startswith("CREATED") and d != "CATLG"):
                    self.pending.pop(ident, None)
                    rec["action"] += " > DELETED"
                elif d == "CATLG":
                    self.catlg.add(ident)
                    rec["action"] += " > CATLG"
                else:
                    rec["action"] += " > PASS" if d == "PASS" else " > KEPT"
            elif kind == "ds":
                if d == "DELETE" or (not ok and rec["action"] == "CREATED"):
                    self.temp.pop(ident, None)
                    if ident in self.cat.datasets:
                        self.cat_del.add(ident)
                    rec["action"] += " > DELETED"
                elif d == "CATLG":
                    self.cat_new[ident] = lst
                    rec["action"] += " > CATLG"
                elif d == "PASS":
                    rec["action"] += " > PASSED"
        self._step = []

    def commit(self) -> None:
        for key in sorted(self.pending, key=lambda k: (k[0], k[1])):
            if key in self.catlg:
                n = self.cat.add_gen(key[0], self.pending[key], self.job)
                self._mark(key, f"COMMITTED as {gen_name(key[0], n)}")
        for k, v in self.cat_new.items():
            self.cat.datasets[k] = list(v)
        for k in self.cat_del:
            self.cat.datasets.pop(k, None)

    def rollback(self) -> None:
        for key in self.pending:
            self._mark(key, "ROLLED BACK (job abended)")
        for rec in self.lineage:
            if rec["_key"] and rec["_key"][0] == "ds" and rec["_key"][1] in self.cat_new:
                rec["action"] += " > ROLLED BACK"

    def _mark(self, key, text):
        for rec in self.lineage:
            if rec["_key"] == ("gdg", key):
                rec["action"] += f" > {text}"

    def view(self) -> list[dict]:
        return [{k: v for k, v in r.items() if not k.startswith("_")} for r in self.lineage]
