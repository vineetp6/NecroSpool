# Design: JCL batch engine

## Overview

```mermaid
flowchart TD
  T[deck text] --> P[jclproc.expand_procs]
  P --> R[records: line_no, text]
  R --> PJ[jcl.parse_jcl]
  PJ --> S[JobSpec: steps, DDs, errors]
  S --> RJ[jcl.run_job]
  RJ --> JD[jclio.JobData]
  RJ --> IC[jclio.IfCond]
  RJ --> RP[langs.run_program]
  JD --> CAT[(datasets.CATALOG)]
```

## Components

- **`jclutil.py`**: statement splitting (`split_field`), parameter parsing, error constructor.
- **`jclproc.py`**: pass A removes `PROC ... PEND` definitions. Pass B expands `EXEC` calls into records `(call_line, text)` with step names prefixed `CALL.STEP`. Because each record keeps the calling line, `parse_jcl` needs no knowledge of expansion.
- **`jcl.py`**: parser loop over records, IF stack (`ifpath` stored on each step), dotted DD overrides (`_attach_override`), `run_job`.
- **`jclio.IfCond`**: reuses the `Hooks.ev` evaluator. Mnemonic operators (`EQ`, `GE`, ...) are rewritten first. Unknown words evaluate as text, so `ABENDCC = S0C9` works.
- **`jclio.JobData`**: `alloc(step)` returns `{DD: (records, mode)}` and records lineage. `finish_step(ok)` applies dispositions. `commit()` and `rollback()` run once at the end of the job.
- **`datasets.Catalog`**: GDG bases with generation lists, a plain dataset map, `clone()` for dry runs. `DatasetStore` is what a running program sees; `strict=True` inside a job.

## Key decisions

- **Textual PROC expansion** keeps the parser simple. The cost is that symbolics are plain text substitution, which matches real JCL.
- **Commit at job end, not step end.** This is the behaviour the spec asks for and it makes rollback easy to demonstrate. It is simpler than real MVS catalog timing.
- **Verification uses a catalog clone.** Repair and share runs must never change shared state.

## Error handling

Allocation failures raise `DatasetError`, which becomes an S013 abend on the step. Parse problems never raise; they produce error records.

## Testing strategy

`tests/test_advanced.py` covers PROC expansion and errors, line mapping, IF/ELSE (including nested and after-abend), dataset passing and lineage, GDG commit, rollback, limit and `(−n)`, and the catalog endpoints. `tests/test_langs.py` still covers `COND`, `EVEN`, `ONLY` and missing DDs.
