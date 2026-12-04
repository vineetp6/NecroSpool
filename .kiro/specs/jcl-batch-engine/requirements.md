# Requirements: JCL batch engine

## Introduction

Jobs are decks of JOB, EXEC and DD statements. Each step runs a program in one of the simulated languages. This spec covers PROCs, conditional execution, GDGs and datasets passed between steps.

## Requirements

### R1. Parsing and errors
1. WHEN a deck has syntax errors, THE SYSTEM SHALL not run any step, return RC=12, and list each error with line, code and kind.
2. WHEN a step needs `//SYSIN DD *` and has none, THE SYSTEM SHALL report `MISSING_DD`.

### R2. PROCs
1. WHEN a deck defines `//name PROC ... //PEND`, THE SYSTEM SHALL expand `EXEC name` or `EXEC PROC=name` with `&SYMBOL` substitution (EXEC parameters override PROC defaults).
2. THE SYSTEM SHALL provide cataloged mock PROCs (`RUNASM`, `RUNCOB`, `RUNPLI`, `RUNC`, `NEWGEN`, `PAYRUN`).
3. WHEN `//procstep.ddname DD` follows a PROC call, THE SYSTEM SHALL attach or replace that DD on the named step.
4. IF a PROC is missing, a symbol is unresolved, `PEND` is absent or an override names no step, THEN THE SYSTEM SHALL report a JCL error on the calling line.
5. THE SYSTEM SHALL keep error line numbers and in-stream data offsets relative to the user's deck.

### R3. Conditional execution
1. THE SYSTEM SHALL honour `COND=(code,op)`, `EVEN` and `ONLY`.
2. WHEN `// IF (cond) THEN`, `// ELSE` and `// ENDIF` are present, THE SYSTEM SHALL run only the steps whose conditions hold. Conditions may test `step.RC`, `step.ABEND`, `step.ABENDCC`, `step.RUN`, combine with `&` and `|`, and nest.
3. WHEN an earlier step abended, THE SYSTEM SHALL still run steps inside an IF block whose condition is true, and flush other steps.
4. IF a condition names a step that did not run, THEN THE SYSTEM SHALL treat it as false.

### R4. Datasets and GDGs
1. WHEN a step writes a dataset with `DISP=(NEW,PASS)`, THE SYSTEM SHALL let a later step read it with `DISP=(OLD,...)`.
2. WHEN a disposition is `DELETE`, THE SYSTEM SHALL remove the dataset after the step.
3. WHEN `DSN=base(+1)` is created with `CATLG`, THE SYSTEM SHALL commit a new generation only if the job ends without an abend, and roll it back otherwise.
4. THE SYSTEM SHALL resolve `(0)` and `(-n)` against committed generations, keep at most the GDG limit, and abend S013 for a missing generation or dataset.
5. THE SYSTEM SHALL show dataset lineage (step, DD, DSN, resolved name, disposition, records, action) in the result.
6. WHEN a program opens a DD the step did not allocate, THE SYSTEM SHALL abend S013.
7. WHEN `persist=False`, THE SYSTEM SHALL leave the catalog unchanged.
