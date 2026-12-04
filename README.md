# NecroSpool

Retro 8086 assembly and mainframe JCL job-control simulator with a green-phosphor CRT UI.

## Run

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000. Tests: `.\.venv\Scripts\python -m pytest`.

## Languages

One run entry point (`POST /api/run`) and one result schema for every language: `steps`, `output`, `cc`, `fault {kind, abend, line, instruction}`, `state`, `stack_trace`, and a `trace` of `{step, line, text, state, output, cc, fault}` entries (first 200 steps plus the last 32).

| id | what is simulated |
|---|---|
| `asm` | 8086 (original engine, step debugger via `/api/asm/*`) |
| `hlasm` | System/370 style: R0-R15, PSW condition code, DC/DS storage, L/ST/A/S/M/D, BCT/BAL/BR, STM/LM, simulated SVC 1/2/3, PUSH/POP |
| `jcl` | JOB/EXEC/DD, `COND=(code,op)`, `EVEN`, `ONLY`, missing `SYSIN` DD detection, structured `abends` list. `PGM=` can be ASM86, HLASM, COBOL, PLI, REXX, CLIST, CC or IEFBR14 |
| `cobol` | WORKING-STORAGE, MOVE/ADD/SUBTRACT/MULTIPLY/DIVIDE/COMPUTE, IF/ELSE, PERFORM (para, TIMES, UNTIL, VARYING), DISPLAY. S0C7, S0C9 |
| `pli` | DECLARE, DO/DO WHILE, IF/THEN/ELSE, PUT LIST, procedures. S0C7, S0C9 |
| `rexx`, `clist` | SAY/WRITE, SET, PARSE, DO/END, IF, CALL/RETURN, string functions |
| `c` | ints, arrays, pointers, loops, functions, printf. NULL/dangling/out-of-range pointers abend S0C4, recursion abends S878 |

Every interpreter enforces a step limit (S322) and a call-depth limit (S878).

## Two modes

- **Offline (default).** No keys, no network. Line-by-line explainer, abend analyzer, and deterministic patchers that produce unified diffs (`patchers.py`, `repair_engine.py`). Each patch is re-run before it is called verified.
- **Kiro Crew (optional).** `ENABLE_KIRO_CREW=true` loads `backend/adapters/kiro_crew_adapter.py` behind the `RepairProvider` interface. Dumps go to `jobs/failed/<id>.json`; the crew writes `jobs/patched/<id>.md` and `jobs/patched/<id>.<ext>`; the adapter polls, re-runs the patch in the sandbox, and reports it as verified or unverified. `python -m adapters.kiro_crew_adapter <id>` acts as a stand-in crew for demos.

If the flag is unset or false, or the adapter file is missing or broken, `/api/config` reports `crew_enabled: false`, the UI hides the mode toggle, and all explain/repair requests use Offline mode. `app/` never imports the adapter at startup.
## Advanced features

**Interpreters**
- **COBOL:** `FILE-CONTROL`/`FD`, `OPEN`, `READ ... AT END / NOT AT END`, `WRITE`, `CLOSE`, `FILE STATUS`, group records, `OCCURS` tables with 1-based, range-checked subscripts (S0C4).
- **PL/I:** `ON ZERODIVIDE | CONVERSION | SUBSCRIPTRANGE | ENDFILE | ERROR | CONDITION(x)`, `SIGNAL`, `GO TO`, and `OPEN/READ/WRITE/CLOSE FILE(f)`. The trace shows each jump into an ON unit. After the handler, execution resumes after the statement that raised the condition. With no handler the condition becomes the matching abend.
- **REXX:** stems and compound symbols (`a.0`, `a.i`, `a.key`, `a. = 0`), `DROP`, and a stem table in the inspector.
- **HLASM:** `MVC`, `CLC`, `MVI`, `CLI`, base-displacement operands, `L'` length attributes, `NAME+n`, EBCDIC (cp037) storage, and a live hex/EBCDIC dump in the inspector.
- **C:** `struct`/`typedef`, `.` and `->`, `malloc`/`calloc`/`free`, a heap that tracks blocks, leak report at exit, double-free and use-after-free faults, and `fopen/fgets/fputs/fprintf/fclose` on datasets.

**JCL**
- Inline `//name PROC ... //PEND` and cataloged PROCs (`RUNASM`, `RUNCOB`, `RUNPLI`, `RUNC`, `NEWGEN`, `PAYRUN`) with `&SYMBOL` substitution; `//procstep.DD` overrides.
- `// IF (STEP1.RC = 0 | STEP2.ABEND) THEN`, `// ELSE`, `// ENDIF` (nesting, `ABENDCC`, `RUN`). Steps inside an IF block can run after an abend.
- GDGs: `NAME(+1)`, `(0)`, `(-1)`. A job that ends without an abend commits new generations; an abend rolls them back. Verification and share runs never touch the catalog (`GET /api/catalog`, `POST /api/catalog/reset`).
- `DISP=(NEW,PASS)`, `(OLD,DELETE)`, `(NEW,CATLG)` pass datasets between steps, with lineage in the inspector.

**Kiro Crew loop** (`backend/adapters/kiro_crew_adapter.py`): ingest, diagnose, multi-step plan, apply, verify in the simulator (or over HTTP when `NECROSPOOL_URL` is set), retry up to 3 iterations. It writes `jobs/patched/<id>.<ext>` and `jobs/patched/<id>_report.md` (Executive Summary, Abend & Register/Heap Analysis, Step-by-Step Patch Log, Unified Diff, Verification Output). Offline mode produces the same report. Both render in the REPORT tab.

**Kiro automation** (`.kiro/`):
- `steering/crew-mainframe-ops.md`: the playbook, abend taxonomy and verification checklist, loaded when working on `jobs/`, the adapter or the hooks.
- `hooks/crew-session-start.json` (SessionStart), `crew-on-dump.json` (PostFileCreate) and `crew-stop-verify.json` (Stop) call `crew_watch.py` and `crew_stop_check.py`. The Stop hook blocks the end of a turn while a Crew-requested job still fails verification, at most 3 times per dump.
- Kiro file triggers only see files the agent creates. Dumps written by the running app are picked up by the SessionStart hook or by `python .kiro/hooks/crew_watch.py --watch` in a spare terminal.
- With `ENABLE_KIRO_CREW` unset, or the adapter deleted, every script prints nothing and exits 0.

**Share and teach**
- **SHARE DUMP** serializes language, source, fault and state into a URL-safe token (`#share=...`), plus `.json` and `.md` downloads. Opening the link re-runs the program and reports whether the same fault is reproduced.
- **GALLERY** has 15 "Haunted Jobs" with difficulty, learning objective, a hidden hint and **LOAD IN CRT**.
## What it does

- **8086 interpreter** (`backend/app/cpu.py`): assembler plus step-by-step CPU for a 16-bit subset (MOV/ALU/shift/MUL/DIV, PUSH/POP, CALL/RET, Jcc/LOOP, INT 20h and INT 21h AH=02/09/4C, DB/DW/DUP/EQU). IP is an instruction index, not a byte address, and there is one flat 64 KiB segment.
- **Fault detection**: divide by zero and divide overflow (S0C9), stack overflow (S878, stack limited to 255 words), stack underflow and bad RET (S0C4), infinite loops (S322: exact machine-state repeat on a backward branch, or a step budget), bad interrupts (S0C1).
- **JCL** (`backend/app/jcl.py`): `JOB`, `EXEC PGM=`, `DD *` / `DD SYSOUT=` etc., continuation lines, `/*` and `//` delimiters. Programs: `ASM86` (runs the inline `SYSIN` source, `PARM='MAXSTEPS=n'`) and `IEFBR14`. Syntax errors stop the job with RC=12. An abend flushes later steps.
- **Crash dumps**: every fault writes `jobs/failed/<job>_<time>_<kind>_<id>.json` and a readable `.txt`.
- **Explanations**: `explain.py` is rule-based and offline. It is the place to plug in an LLM.
- **Offline repair engine** (`repair_engine.py`): triage, diagnose, patch, verify, scribe. It patches divide-by-zero, divide overflow, loops whose compared register is never updated, and common JCL errors (long names, bad keywords/operations, bad CLASS, missing JOB, unterminated `DD *`). Each patch is verified by re-running it in the emulator. Stack overflows and other faults are escalated to a human. Logs go to `jobs/repair_logs/`, verified patches to `jobs/repaired/`.

Set `NECROSPOOL_JOBS_DIR` to move the `jobs/` directory.
