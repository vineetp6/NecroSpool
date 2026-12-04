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
## What it does

- **8086 interpreter** (`backend/app/cpu.py`): assembler plus step-by-step CPU for a 16-bit subset (MOV/ALU/shift/MUL/DIV, PUSH/POP, CALL/RET, Jcc/LOOP, INT 20h and INT 21h AH=02/09/4C, DB/DW/DUP/EQU). IP is an instruction index, not a byte address, and there is one flat 64 KiB segment.
- **Fault detection**: divide by zero and divide overflow (S0C9), stack overflow (S878, stack limited to 255 words), stack underflow and bad RET (S0C4), infinite loops (S322: exact machine-state repeat on a backward branch, or a step budget), bad interrupts (S0C1).
- **JCL** (`backend/app/jcl.py`): `JOB`, `EXEC PGM=`, `DD *` / `DD SYSOUT=` etc., continuation lines, `/*` and `//` delimiters. Programs: `ASM86` (runs the inline `SYSIN` source, `PARM='MAXSTEPS=n'`) and `IEFBR14`. Syntax errors stop the job with RC=12. An abend flushes later steps.
- **Crash dumps**: every fault writes `jobs/failed/<job>_<time>_<kind>_<id>.json` and a readable `.txt`.
- **Explanations**: `explain.py` is rule-based and offline. It is the place to plug in an LLM.
- **Offline repair engine** (`repair_engine.py`): triage, diagnose, patch, verify, scribe. It patches divide-by-zero, divide overflow, loops whose compared register is never updated, and common JCL errors (long names, bad keywords/operations, bad CLASS, missing JOB, unterminated `DD *`). Each patch is verified by re-running it in the emulator. Stack overflows and other faults are escalated to a human. Logs go to `jobs/repair_logs/`, verified patches to `jobs/repaired/`.

Set `NECROSPOOL_JOBS_DIR` to move the `jobs/` directory.
