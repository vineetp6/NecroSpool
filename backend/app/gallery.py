"""The "Haunted Job" teaching gallery: curated mainframe disasters with a learning objective and a hint.

Each entry's `expect` is checked by the test suite so the gallery never drifts from the simulator.
"""
from __future__ import annotations

G: list[dict] = []


def haunt(id, title, lang, difficulty, objective, hint, source, expect, datasets=None):
    G.append({"id": id, "title": title, "lang": lang, "difficulty": difficulty, "objective": objective, "hint": hint,
              "source": source.strip("\n") + "\n", "expect": expect, "datasets": datasets or {}})


haunt("phantom-s0c7-payroll", "The Phantom S0C7 Payroll", "cobol", "EASY",
      "Learn why arithmetic on an uninitialised PIC 9 field abends S0C7.",
      "WORKING-STORAGE is not zeroed. Which numeric field has no VALUE clause?", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. PAYROLL.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-HOURS PIC 9(3) VALUE 40.
       01 WS-RATE  PIC 9(3) VALUE 25.
       01 WS-BONUS PIC 9(4).
       01 WS-GROSS PIC 9(6) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           COMPUTE WS-GROSS = WS-HOURS * WS-RATE.
           ADD WS-BONUS TO WS-GROSS.
           DISPLAY 'GROSS=' WS-GROSS.
           STOP RUN.
""", {"kind": "DATA_EXCEPTION", "abend": "S0C7"})

haunt("off-by-one-ossuary", "The Off-By-One Ossuary", "cobol", "MEDIUM",
      "COBOL tables are 1-based and a subscript past the OCCURS count abends S0C4.",
      "The table holds 5 entries. How many times does the loop run?", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. BONES.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-BONE PIC 9(3) OCCURS 5 TIMES.
       01 WS-I PIC 9(2) VALUE 1.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM VARYING WS-I FROM 1 BY 1 UNTIL WS-I > 6
               MOVE WS-I TO WS-BONE(WS-I)
           END-PERFORM.
           DISPLAY 'BONES FILLED'.
           STOP RUN.
""", {"kind": "SUBSCRIPT_RANGE", "abend": "S0C4"})

haunt("file-wraith", "The File Wraith", "cobol", "MEDIUM",
      "A sequential READ with no AT END clause abends when the file runs out of records.",
      "What does READ do at end of file if nothing handles it?", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. WRAITH.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT INFILE ASSIGN TO INDD.
       DATA DIVISION.
       FILE SECTION.
       FD INFILE.
       01 IN-REC PIC X(10).
       WORKING-STORAGE SECTION.
       01 WS-N PIC 9 VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT INFILE.
           PERFORM 5 TIMES
               READ INFILE
               ADD 1 TO WS-N
           END-PERFORM.
           DISPLAY 'READ ' WS-N.
           STOP RUN.
""", {"kind": "FILE_ERROR", "abend": "S001"}, {"INDD": ["ALPHA", "BETA", "GAMMA"]})

haunt("unhandled-pli-abyss", "The Unhandled PL/I Abyss", "pli", "MEDIUM",
      "An unhandled ZERODIVIDE condition becomes an S0C9 abend. An ON unit lets the program recover.",
      "Add ON ZERODIVIDE before the divide so the program can set a safe value and carry on.", """
ABYSS: PROCEDURE OPTIONS(MAIN);
  DCL TOTAL FIXED BIN(31) INIT(1000);
  DCL COUNT FIXED BIN(31) INIT(0);
  DCL AVG FIXED BIN(31) INIT(0);
  AVG = TOTAL / COUNT;
  PUT SKIP LIST('AVERAGE', AVG);
END ABYSS;
""", {"kind": "DIVIDE_BY_ZERO", "abend": "S0C9"})

haunt("obedient-handler", "The Obedient Handler", "pli", "EASY",
      "Watch an ON unit run: the trace shows the jump into the handler and back.",
      "Step through it and find the ON-UNIT entry in the trace.", """
SAFE: PROCEDURE OPTIONS(MAIN);
  DCL A FIXED BIN(31) INIT(10);
  DCL B FIXED BIN(31) INIT(0);
  DCL Q FIXED BIN(31) INIT(0);
  ON ZERODIVIDE BEGIN;
    PUT SKIP LIST('RECOVERED FROM ZERODIVIDE');
    B = 5;
  END;
  Q = A / B;
  Q = A / B;
  PUT SKIP LIST('Q', Q);
END SAFE;
""", {"status": "COMPLETED", "trace_contains": "ON-UNIT ZERODIVIDE"})

haunt("stem-seance", "The Stem Seance", "rexx", "MEDIUM",
      "REXX stems are associative; an unset compound symbol evaluates to its own name, so arithmetic on it fails.",
      "Which tail of ITEM. was never assigned? Look at the stem table in the inspector.", """
/* REXX */
item.0 = 3
item.1 = 10
item.2 = 20
item.3 = 30
total = 0
do i = 1 to item.0 + 1
  total = total + item.i
end
say 'TOTAL=' || total
""", {"kind": "DATA_EXCEPTION", "abend": "S0C7"})

haunt("haunted-base-register", "The Haunted Base Register", "hlasm", "HARD",
      "A base register that was never loaded addresses protected storage and abends S0C4.",
      "MVC uses D(L,B). Which register is the base, and was it ever loaded?", """
MAIN     LA    R3,MSG
         MVC   OUT(5),0(R3)
         LA    R4,0
         MVC   0(5,R4),MSG
         SVC   3
MSG      DC    C'HELLO'
OUT      DS    CL8
         END
""", {"kind": "INVALID_POINTER", "abend": "S0C4"})

haunt("leaking-heap-crypt", "The Leaking Heap Crypt", "c", "MEDIUM",
      "Every malloc needs a free. Unfreed blocks are reported as a leak when main() returns.",
      "Count the malloc calls and the free calls. Which list nodes are never released?", """
struct node { int val; struct node *next; };
int main() {
    struct node *head = NULL;
    struct node *n;
    int i;
    for (i = 1; i <= 3; i++) {
        n = (struct node *)malloc(sizeof(struct node));
        n->val = i;
        n->next = head;
        head = n;
    }
    printf("built a list of 3 nodes\\n");
    return 0;
}
""", {"status": "COMPLETED", "warning": "MEMORY LEAK"})

haunt("twice-buried-block", "The Twice-Buried Block", "c", "MEDIUM",
      "Freeing the same heap block twice corrupts the allocator.",
      "Two different cleanup paths both free the buffer.", """
int main() {
    int *buf = (int *)malloc(4);
    buf[0] = 7;
    printf("buf=%d\\n", buf[0]);
    free(buf);
    free(buf);
    return 0;
}
""", {"kind": "HEAP_ERROR", "abend": "S0C4"})

haunt("dangling-grave", "The Dangling Grave", "c", "HARD",
      "Using a pointer after free() reads storage that no longer belongs to you.",
      "The printf runs after the free. Which should come first?", """
int main() {
    int *p = (int *)malloc(2);
    *p = 42;
    free(p);
    printf("value=%d\\n", *p);
    return 0;
}
""", {"kind": "INVALID_POINTER", "abend": "S0C4", "message_contains": "Use after free"})

haunt("runaway-seance", "The Runaway Seance", "asm", "EASY",
      "A loop whose counter never changes never ends. The step limit stops it (S322).",
      "Which register does the compare test, and does anything change it?", """
        MOV CX, 0
        MOV AX, 0
spin:   ADD AX, 2
        CMP CX, 5
        JL spin
        HLT
""", {"kind": "INFINITE_LOOP", "abend": "S322"})

haunt("stack-of-skulls", "The Stack of Skulls", "asm", "MEDIUM",
      "Recursion with no base case pushes return addresses until the stack overflows (S878).",
      "Where does recurse stop calling itself?", """
        MOV AX, 1
        CALL recurse
        HLT
recurse: INC AX
        CALL recurse
        RET
""", {"kind": "STACK_OVERFLOW", "abend": "S878"})

_WRITER = """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. WRITER.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT OUTFILE ASSIGN TO OUTDD.
       DATA DIVISION.
       FILE SECTION.
       FD OUTFILE.
       01 OUT-REC PIC X(20).
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN OUTPUT OUTFILE.
           MOVE 'NEW MASTER RECORD 1' TO OUT-REC.
           WRITE OUT-REC.
           MOVE 'NEW MASTER RECORD 2' TO OUT-REC.
           WRITE OUT-REC.
           CLOSE OUTFILE.
           STOP RUN.
""".strip("\n")
_BAD_READER = """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. READER.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-TOTAL PIC 9(4).
       PROCEDURE DIVISION.
       MAIN-PARA.
           ADD 1 TO WS-TOTAL.
           STOP RUN.
""".strip("\n")

haunt("cursed-gdg-rollback", "The Cursed GDG Rollback", "jcl", "HARD",
      "A new GDG generation is only cataloged if the whole job succeeds. If a later step abends, it rolls back.",
      "STEP1 writes PAYROLL.MASTER(+1) fine. After the run, open the catalog: did a new generation appear?", f"""
//CURSED   JOB (ACCT),'GDG ROLLBACK',CLASS=A
//STEP1    EXEC PGM=COBOL
//SYSIN    DD *
{_WRITER}
/*
//OUTDD    DD DSN=PAYROLL.MASTER(+1),DISP=(NEW,CATLG)
//STEP2    EXEC PGM=COBOL
//SYSIN    DD *
{_BAD_READER}
/*
//
""", {"status": "ABEND", "abend": "S0C7", "gdg_unchanged": "PAYROLL.MASTER"})

haunt("conditional-curse", "The Conditional Curse", "jcl", "MEDIUM",
      "IF/THEN/ELSE steps can run after an abend, so a job can clean up after itself.",
      "Which step runs because STEP1 abended, and which is bypassed?", """
//CURSE    JOB (ACCT),'IF THEN ELSE',CLASS=A
//STEP1    EXEC PGM=REXX
//SYSIN    DD *
say 10 / 0
/*
// IF (STEP1.ABEND) THEN
//CLEANUP  EXEC PGM=IEFBR14
// ELSE
//REPORT   EXEC PGM=IEFBR14
// ENDIF
//
""", {"status": "ABEND", "abend": "S0C9", "step_statuses": ["ABEND", "OK", "BYPASSED"]})

haunt("proc-poltergeist", "The PROC Poltergeist", "jcl", "MEDIUM",
      "A DD override must name the step inside the PROC. A misspelled override leaves the real step with no SYSIN.",
      "RUNCOB's step is called RUN. What did the override call it?", """
//POLTER   JOB (ACCT),'PROC',CLASS=A
//STEP1    EXEC RUNCOB
//RUNN.SYSIN DD *
       IDENTIFICATION DIVISION.
       PROCEDURE DIVISION.
       MAIN-PARA.
           DISPLAY 'HELLO FROM A PROC'.
           STOP RUN.
/*
//
""", {"status": "JCL ERROR", "error_kind": "OVERRIDE_NO_STEP"})
