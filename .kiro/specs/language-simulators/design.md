# Design: language simulators

## Overview

`run_program(lang, source, max_steps, store, datasets)` in `backend/app/langs/__init__.py` is the single entry point. It builds the interpreter, injects a `DatasetStore`, runs it and returns the unified result. 8086 keeps its own CPU (`cpu.py`) and is adapted into the same shape.

```mermaid
flowchart LR
  API[/api/run/] --> RP[run_program]
  JCL[jcl.run_job] --> RP
  REPAIR[repair_engine] --> RP
  RP --> I[Interp subclass]
  I --> T[trace + state + fault]
  I --> DS[(DatasetStore)]
```

## Components

- **`common.py`**
  - `Interp`: step counting, trace entries (first 200 plus last 32), call frames, fault building. A step that raises is caught in `run()`.
  - `Hooks.ev()`: translates an expression to Python syntax, parses it with `ast` and walks it with a node whitelist. Hooks (`lookup`, `call`, `index`, `arith`, `cmp`) let each language define its own semantics.
  - `BlockInterp`: statement list with `IF/THEN/ELSE` units and `DO ... END` groups, shared by PL/I, REXX and CLIST.
- **COBOL** (`cobol.py`, `cobfile.py`): line-based statements. Numeric fields start as spaces, so use raises S0C7. Tables are lists with a 1-based `_slot()` bounds check. Files map to `DatasetStore` DDs. `FILE STATUS` turns errors into status codes.
- **PL/I** (`pli.py`, `plicond.py`): `ON` statements register a handler index. `unit()` catches `ZeroDivisionError`/`Abend`, maps it to a condition and runs the handler. `Goto` is an exception caught by `run_range` for labels in range.
- **REXX** (`rexx.py`): `key()` resolves compound symbols. `assign()` handles `stem.` defaults. `view()` groups stems.
- **HLASM** (`hlasm.py`): 64 KiB bytearray, cp037 text, `ss()` parses `NAME(len)` and `D(len,B)`. `view()` returns a hex/EBCDIC window of used storage.
- **C** (`cint.py`, `cmem.py`, `cio.py`, `cparse.py`): word-addressed memory dict, a heap with block records, struct layouts, a `__path` call that resolves `p->a.b`, and stdio on datasets.

## Data model

Fault kinds and abend codes live in `cpu.ABEND_CODES`. `explain.py` maps each kind to text, and `patchers.py` knows which kinds it can fix.

## Error handling

Constructors may raise `Abend`; `run_program` converts it to a fault result. Any other exception inside a run becomes `SYNTAX_ERROR`.

## Testing strategy

- `tests/test_langs.py`: one working program and one fault per language, loop limits, presets.
- `tests/test_advanced.py`: files, tables, `ON` units, stems, storage, heap, structs.
- Each preset flagged `buggy` must fault, and each `fixable` one must repair to VERIFIED.
