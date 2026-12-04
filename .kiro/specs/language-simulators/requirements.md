# Requirements: language simulators

## Introduction

NecroSpool runs small, deterministic subsets of legacy languages (8086, HLASM, COBOL, PL/I, REXX, CLIST, C) and reports faults as mainframe abends with a full trace and crash dump.

## Requirements

### R1. Unified execution result
**User story:** As a learner, I want every language to report results the same way, so that one UI can show any of them.

1. WHEN a program is run through `POST /api/run`, THE SYSTEM SHALL return `lang`, `status`, `steps`, `output`, `cc`, `fault`, `state`, `stack_trace` and `trace`.
2. THE SYSTEM SHALL record one trace entry per executed statement with `step`, `line`, `text`, `state`, `output`, `cc` and `fault`.
3. IF a program faults, THEN THE SYSTEM SHALL set `fault` to `{kind, abend, line, instruction, message}` and attach it to the last trace entry.

### R2. Bounded execution
**User story:** As an operator, I want runaway programs stopped, so that the server stays responsive.

1. WHEN a program exceeds its step budget, THE SYSTEM SHALL abend S322 (`INFINITE_LOOP`).
2. WHEN call depth exceeds the limit, THE SYSTEM SHALL abend S878 (`STACK_OVERFLOW`).
3. WHEN source cannot be parsed, THE SYSTEM SHALL return a structured fault and HTTP 200, never a 500.

### R3. COBOL files and tables
1. WHEN a program opens a file with `OPEN INPUT`, THE SYSTEM SHALL read from the DD's virtual dataset and run `AT END` at end of file.
2. IF a file has no `FILE STATUS` and an `OPEN`, `READ` or `WRITE` fails, THEN THE SYSTEM SHALL abend S013 (open) or S001 (I/O).
3. WHEN a table subscript is outside `1..OCCURS`, THE SYSTEM SHALL abend S0C4 (`SUBSCRIPT_RANGE`).
4. WHEN arithmetic uses a numeric field holding non-numeric data, THE SYSTEM SHALL abend S0C7.

### R4. PL/I conditions
1. WHEN `ZERODIVIDE`, `CONVERSION`, `SUBSCRIPTRANGE`, `ENDFILE`, `ERROR` or a user condition is raised and an `ON` unit exists, THE SYSTEM SHALL run the unit, show the jump in the trace and resume after the raising statement.
2. IF no `ON` unit handles the condition, THEN THE SYSTEM SHALL abend with the matching code.
3. IF an `ON` unit raises its own condition, THEN THE SYSTEM SHALL NOT loop.

### R5. REXX stems
1. THE SYSTEM SHALL resolve compound symbols (`a.i`, `a.key`) by substituting variable values for tail pieces.
2. WHEN `stem. = value` is executed, THE SYSTEM SHALL set the default for all members.
3. WHEN `DROP stem.` is executed, THE SYSTEM SHALL remove the stem and all members.
4. THE SYSTEM SHALL expose stems in the state so the inspector can list them.

### R6. HLASM storage
1. THE SYSTEM SHALL support `MVC`, `CLC`, `MVI`, `CLI` and base-displacement operands.
2. THE SYSTEM SHALL keep character data in EBCDIC and compare it in EBCDIC order.
3. WHEN storage below X'100' or outside 64 KiB is touched, THE SYSTEM SHALL abend S0C4.
4. THE SYSTEM SHALL expose a hex/EBCDIC view of storage in every trace entry.

### R7. C structs and heap
1. THE SYSTEM SHALL support `struct`, `typedef`, `.` and `->`.
2. WHEN `malloc` or `calloc` is called, THE SYSTEM SHALL track the block.
3. IF a block is freed twice, THEN THE SYSTEM SHALL fault (`HEAP_ERROR`, S0C4).
4. IF a freed block, NULL or an unmapped address is dereferenced, THEN THE SYSTEM SHALL abend S0C4 with a message naming the cause.
5. WHEN `main` returns and blocks are still allocated, THE SYSTEM SHALL report a memory leak as a warning without failing the run.
