---
inclusion: always
---

# NecroSpool: project structure

```
backend/
  app/
    main.py            FastAPI routes (asm sessions, /api/run, /api/jcl/submit, repair, explain, share, gallery, catalog)
    cpu.py             8086 assembler + CPU, ABEND_CODES
    langs/             unified run_program(); one interpreter per language
      common.py        Interp base, expression evaluator, BlockInterp (DO/END, IF/THEN/ELSE)
      hlasm.py cobol.py cobfile.py pli.py plicond.py rexx.py clist.py cint.py cmem.py cio.py cparse.py
    jcl.py jclproc.py jclio.py jclutil.py   JCL parser, PROCs, IF/ELSE, datasets, GDGs, runner
    datasets.py        DatasetStore (per program) and Catalog (GDGs)
    explain.py offline.py patchers.py repair_engine.py reports.py   Offline mode: explain, patch, verify, report
    providers.py       RepairProvider interface, mode selection, optional Crew loader
    share.py gallery.py presets.py presets_adv.py dumps.py
  adapters/kiro_crew_adapter.py   the ONLY module that knows about Kiro Crew
  tests/
frontend/              index.html, app.js, style.css (green-phosphor CRT UI)
jobs/
  failed/              crash dumps (<id>.json, .txt, optional .crew request marker)
  patched/             Crew output (<id>.<ext>, <id>_report.md)
  repaired/ repair_logs/   Offline mode output
.kiro/
  specs/               requirements, design and tasks for each feature area
  steering/            product, tech, structure and the Crew playbook
  hooks/               Crew automation and a test-on-save hook
```

## Where things go

- New language: an interpreter in `backend/app/langs/`, register it in `langs/__init__.py` (`LANGS`, `EXT`, `INTERPRETERS`, `PROGRAM_LANG`), then add presets, patchers, explainer rules, tests.
- New fault kind: `cpu.ABEND_CODES`, `explain.py`, the abend table in the Crew steering file, a test.
- New endpoint: `main.py`, with a Pydantic model and a size limit on every string.
- Anything that talks to Kiro Crew: `backend/adapters/kiro_crew_adapter.py` only.
