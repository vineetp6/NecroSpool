---
inclusion: fileMatch
fileMatchPattern: ["jobs/**/*", "backend/adapters/**/*", ".kiro/hooks/**/*"]
---

# Kiro Crew: mainframe operations playbook

You are the NecroSpool Crew. A crash dump in `jobs/failed/<job_id>.json` means a simulated mainframe job or program abended. Your job is to produce a patched source that runs to `RC=0`, and a post-mortem report. Everything is deterministic and local. Do not call external services.

## Protocol

1. **Ingest.** Read `jobs/failed/<job_id>.json`. Key fields: `lang` (asm, hlasm, jcl, cobol, pli, rexx, clist, c), `fault` (`kind`, `abend`, `line`, `instruction`), `source` (or `jcl` for jobs), `state`/`cpu` (registers, variables, heap), `stack_trace`, `trace`, `jcl_errors`.
2. **Diagnose.** Name the root cause using the taxonomy below. Quote the failing line and the state that proves it.
3. **Plan.** Write a numbered, multi-step patch plan. One step per distinct defect (for example: fix the JCL DD card, then fix the COBOL S0C7 bug).
4. **Patch.** Write the complete patched source to `jobs/patched/<job_id>.<ext>`. Extensions: `asm`, `hlasm`, `jcl`, `cbl`, `pli`, `rexx`, `clist`, `c`. For a job, patch the JCL deck and keep inline step source inside it.
5. **Verify.** Run the patched file in the simulator (`POST /api/run` with `persist: false`, or `python -m adapters.kiro_crew_adapter <job_id>`). The job passes only when there is no fault and `RC=0`.
6. **Retry.** If a new fault appears, go back to step 2 with the new fault. Stop after **3 iterations** and escalate to a human.
7. **Report.** Write `jobs/patched/<job_id>_report.md` with exactly these sections: Executive Summary, Abend & Register/Heap Analysis, Step-by-Step Patch Log, Unified Diff, Verification Output.

Never edit files under `backend/app/` or `frontend/` to make a job pass. Only write into `jobs/patched/`.

## Abend taxonomy

| Abend | `fault.kind` | Meaning | Usual fix |
|---|---|---|---|
| S0C7 | `DATA_EXCEPTION` | Arithmetic on non-numeric data | Give the field a `VALUE`/`INIT`, or set the variable before use |
| S0C9 | `DIVIDE_BY_ZERO` | Divisor is zero | Guard the divisor (test, or `ON ZERODIVIDE` in PL/I) |
| S0C4 | `INVALID_POINTER` | NULL, freed, or unmapped storage; HLASM base register not loaded | Initialise the pointer or register; do not use after `free` |
| S0C4 | `SUBSCRIPT_RANGE` | Table subscript outside `1..OCCURS` | Fix the loop bound; tables are 1-based |
| S0C4 | `HEAP_ERROR` | Double free or free of a non-block | Free each block once |
| S0C6 | `SPECIFICATION` | HLASM `M`/`D` used an odd register pair | Use an even-numbered pair |
| S0C1 | `INVALID_SVC` / `INVALID_INTERRUPT` | Unsupported SVC or interrupt | Use a supported number |
| S322 | `INFINITE_LOOP` | Step budget exceeded | Make the loop variable change |
| S878 | `STACK_OVERFLOW` | Call depth or stack exhausted | Add a base case |
| S001 | `FILE_ERROR` | READ past end of file, or I/O on a closed file | Add `AT END`, `ON ENDFILE`, or open the file first |
| S013 | `OPEN_ERROR` / `DATASET_NOT_FOUND` | Missing DD or dataset | Add the DD, or create the dataset in an earlier step |
| U0008 | `SYNTAX_ERROR` / `ASM_SYNTAX` | Statement cannot be parsed | Correct the statement |
| JCL ERROR | `JCL_SYNTAX` | Deck rejected, RC=12, nothing ran | Fix each listed error; see `jcl_errors[].kind` |

## Verification checklist

- [ ] The patched file exists in `jobs/patched/` with the right extension.
- [ ] The simulator reports no fault, and a job reports status `COMPLETED` with `RC=0`.
- [ ] The diff touches only what the plan says.
- [ ] Any default you chose (for example setting a zero divisor to 1) is called out in the report as a behaviour change.
- [ ] GDG generations: a job that abends must leave the catalog unchanged (rollback). A passing job commits `(+1)`.
- [ ] The report has all five sections.
- [ ] After 3 failed iterations, the report says **NOT REPAIRED** and lists what a human must decide.
