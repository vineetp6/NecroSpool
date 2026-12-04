"""Presets for files, tables, ON conditions, stems, MVC/EBCDIC, structs and heap, PROCs, GDGs and IF/THEN/ELSE."""
from __future__ import annotations

from .presets import add

FILEPROG = """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. FILEDEMO.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT WORKFILE ASSIGN TO WORKDD.
       DATA DIVISION.
       FILE SECTION.
       FD WORKFILE.
       01 WORK-REC.
           05 W-NAME PIC X(8).
           05 W-AMT  PIC 9(4).
       WORKING-STORAGE SECTION.
       01 WS-I PIC 9 VALUE 0.
       01 WS-EOF PIC X VALUE 'N'.
       01 WS-TOTAL PIC 9(6) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN OUTPUT WORKFILE.
           PERFORM VARYING WS-I FROM 1 BY 1 UNTIL WS-I > 3
               MOVE 'ITEM' TO W-NAME
               COMPUTE W-AMT = WS-I * 100
               WRITE WORK-REC
           END-PERFORM.
           CLOSE WORKFILE.
           OPEN INPUT WORKFILE.
           PERFORM UNTIL WS-EOF = 'Y'
               READ WORKFILE
                   AT END MOVE 'Y' TO WS-EOF
                   NOT AT END ADD W-AMT TO WS-TOTAL
               END-READ
           END-PERFORM.
           CLOSE WORKFILE.
           DISPLAY 'TOTAL=' WS-TOTAL.
           STOP RUN.
"""

add("cobol", "Files: write then read back a sequential file (clean run)", FILEPROG)
add("cobol", "Files: OPEN INPUT of a dataset that does not exist (S013)", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. NOFILE.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT INFILE ASSIGN TO NOSUCH.
       DATA DIVISION.
       FILE SECTION.
       FD INFILE.
       01 IN-REC PIC X(10).
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT INFILE.
           DISPLAY 'NEVER REACHED'.
           STOP RUN.
""", True)
add("cobol", "Tables: subscript out of range (S0C4)", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. TABLES.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-SQ PIC 9(4) OCCURS 5 TIMES.
       01 WS-I PIC 9(2) VALUE 1.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM VARYING WS-I FROM 1 BY 1 UNTIL WS-I > 6
               COMPUTE WS-SQ(WS-I) = WS-I * WS-I
           END-PERFORM.
           DISPLAY 'SQUARES DONE'.
           STOP RUN.
""", True, True)
add("pli", "Conditions: ON ZERODIVIDE handler (clean run)", """
SAFE: PROCEDURE OPTIONS(MAIN);
  DCL A FIXED BIN(31) INIT(10);
  DCL B FIXED BIN(31) INIT(0);
  DCL Q FIXED BIN(31) INIT(0);
  ON ZERODIVIDE BEGIN;
    PUT SKIP LIST('RECOVERED');
    B = 5;
  END;
  Q = A / B;
  Q = A / B;
  PUT SKIP LIST('Q', Q);
END SAFE;
""")
add("pli", "Conditions: unhandled SUBSCRIPTRANGE (S0C4)", """
ARR: PROCEDURE OPTIONS(MAIN);
  DCL T(3) FIXED BIN(31) INIT(0);
  DCL I FIXED BIN(31) INIT(0);
  DO I = 1 TO 5;
    T(I) = I * 2;
  END;
  PUT SKIP LIST('DONE');
END ARR;
""", True, True)
add("rexx", "Stems: compound variables (clean run)", """
/* REXX */
item.0 = 3
item.1 = 'apple'
item.2 = 'pear'
item.3 = 'fig'
do i = 1 to item.0
  say i || ':' || item.i
end
count. = 0
count.red = count.red + 2
say 'RED=' || count.red || ' BLUE=' || count.blue
drop item.
say item.1
""")
add("rexx", "Stems: unset tail in arithmetic (S0C7)", """
/* REXX */
price.1 = 10
price.2 = 20
sum = 0
do i = 1 to 3
  sum = sum + price.i
end
say 'SUM=' || sum
""", True, True)
add("hlasm", "Storage: MVC, CLC and EBCDIC (clean run)", """
MAIN     MVC   OUT(5),MSG
         CLC   OUT(5),MSG
         BE    SAME
         SVC   3
SAME     LA    R1,OUT
         LA    R0,5
         SVC   2
         SVC   3
MSG      DC    C'HELLO'
OUT      DS    CL8
         END
""")
add("hlasm", "Storage: MVC through an unloaded base register (S0C4)", """
MAIN     LA    R4,0
         MVC   0(5,R4),MSG
         SVC   3
MSG      DC    C'HELLO'
         END
""", True)
add("c", "Structs and heap: linked list (clean run)", """
struct node { int val; struct node *next; };
int main() {
    struct node *head = NULL;
    struct node *n;
    int i, sum = 0;
    for (i = 1; i <= 3; i++) {
        n = (struct node *)malloc(sizeof(struct node));
        n->val = i * 10;
        n->next = head;
        head = n;
    }
    n = head;
    while (n != NULL) {
        struct node *dead = n;
        sum += n->val;
        n = n->next;
        free(dead);
    }
    printf("sum=%d\\n", sum);
    return 0;
}
""")
add("c", "Structs and heap: double free (S0C4)", """
int main() {
    int *buf = (int *)malloc(4);
    buf[0] = 7;
    free(buf);
    free(buf);
    return 0;
}
""", True, True)
add("c", "Structs and heap: use after free (S0C4)", """
int main() {
    int *p = (int *)malloc(2);
    *p = 42;
    free(p);
    printf("value=%d\\n", *p);
    return 0;
}
""", True, True)
add("jcl", "PROC: cataloged RUNCOB with override (clean run)", """
//PROCJOB  JOB (ACCT),'PROC',CLASS=A
//STEP1    EXEC RUNCOB
//RUN.SYSIN DD *
       IDENTIFICATION DIVISION.
       PROCEDURE DIVISION.
       MAIN-PARA.
           DISPLAY 'HELLO FROM A PROC'.
           STOP RUN.
/*
//
""")
add("jcl", "PROC: inline definition with symbolic parameters (clean run)", """
//INLINE   JOB (ACCT),'INLINE PROC',CLASS=A
//MYPROC   PROC PGMX=REXX
//GO       EXEC PGM=&PGMX
//         PEND
//STEP1    EXEC PROC=MYPROC,PGMX=REXX
//GO.SYSIN DD *
say 'SYMBOLIC PGM WORKED'
/*
//
""")
add("jcl", "PROC: misspelled step in override (JCL error)", """
//POLTER   JOB (ACCT),'PROC',CLASS=A
//STEP1    EXEC RUNCOB
//RUNN.SYSIN DD *
       PROCEDURE DIVISION.
           STOP RUN.
/*
//
""", True)
add("jcl", "IF/THEN/ELSE: cleanup after an abend", """
//IFJOB    JOB (ACCT),'IF',CLASS=A
//STEP1    EXEC PGM=REXX
//SYSIN    DD *
d = 0
say 10 / d
/*
// IF (STEP1.ABEND) THEN
//CLEANUP  EXEC PGM=IEFBR14
// ELSE
//REPORT   EXEC PGM=IEFBR14
// ENDIF
//
""", True, True)
_W = """       IDENTIFICATION DIVISION.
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
           MOVE 'RECORD ONE' TO OUT-REC.
           WRITE OUT-REC.
           MOVE 'RECORD TWO' TO OUT-REC.
           WRITE OUT-REC.
           CLOSE OUTFILE.
           STOP RUN."""
_R = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. READER.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT INFILE ASSIGN TO INDD.
       DATA DIVISION.
       FILE SECTION.
       FD INFILE.
       01 IN-REC PIC X(20).
       WORKING-STORAGE SECTION.
       01 WS-N PIC 99 VALUE 0.
       01 WS-EOF PIC X VALUE 'N'.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT INFILE.
           PERFORM UNTIL WS-EOF = 'Y'
               READ INFILE
                   AT END MOVE 'Y' TO WS-EOF
                   NOT AT END ADD 1 TO WS-N
               END-READ
           END-PERFORM.
           DISPLAY 'READ ' WS-N ' RECORDS'.
           STOP RUN."""
add("jcl", "GDG + file passing: write (+1), read it back (clean run)", f"""
//GDGJOB   JOB (ACCT),'GDG',CLASS=A
//STEP1    EXEC PGM=COBOL
//SYSIN    DD *
{_W}
/*
//OUTDD    DD DSN=PAYROLL.MASTER(+1),DISP=(NEW,CATLG)
//STEP2    EXEC PGM=COBOL
//SYSIN    DD *
{_R}
/*
//INDD     DD DSN=PAYROLL.MASTER(+1),DISP=OLD
//
""")
add("jcl", "GDG rollback: a later abend uncatalogs the new generation", f"""
//GDGBAD   JOB (ACCT),'GDG',CLASS=A
//STEP1    EXEC PGM=COBOL
//SYSIN    DD *
{_W}
/*
//OUTDD    DD DSN=PAYROLL.MASTER(+1),DISP=(NEW,CATLG)
//STEP2    EXEC PGM=REXX
//SYSIN    DD *
d = 0
say 1 / d
/*
//
""", True, True)
add("jcl", "DISP=(NEW,PASS) then (OLD,DELETE) between steps (clean run)", f"""
//PASSJOB  JOB (ACCT),'PASS',CLASS=A
//STEP1    EXEC PGM=COBOL
//SYSIN    DD *
{_W}
/*
//OUTDD    DD DSN=PAYROLL.WORK,DISP=(NEW,PASS)
//STEP2    EXEC PGM=COBOL
//SYSIN    DD *
{_R}
/*
//INDD     DD DSN=PAYROLL.WORK,DISP=(OLD,DELETE)
//
""")
add("jcl", "Missing dataset: GDG generation (0) of an empty base (S013)", """
//NOGEN    JOB (ACCT),'NO GEN',CLASS=A
//STEP1    EXEC PGM=COBOL
//SYSIN    DD *
       PROCEDURE DIVISION.
           STOP RUN.
/*
//INDD     DD DSN=PAYROLL.BACKUP(0),DISP=SHR
//
""", True)
