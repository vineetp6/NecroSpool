"""Sample programs. 'buggy' presets fail on purpose; 'fixable' ones have a deterministic offline patch."""
from __future__ import annotations

P = []


def add(lang, name, source, buggy=False, fixable=False, datasets=None):
    P.append({"lang": lang, "name": name, "buggy": buggy, "fixable": fixable, "source": source.strip("\n") + "\n",
              "datasets": datasets or {}})


# ---- 8086
add("asm", "Hello (clean run)", """
; prints a message and sums 1..5
        MOV CX, 5
        MOV AX, 0
again:  ADD AX, CX
        LOOP again
        MOV DX, OFFSET msg
        MOV AH, 9
        INT 21h
        HLT
msg     DB 'NECROSPOOL ONLINE$'
""")
add("asm", "Divide by zero", """
        MOV AX, 100
        MOV BX, 5
        MOV CX, 5
next:   SUB BX, CX          ; BX becomes 0
        DIV BX              ; S0C9
        HLT
""", True, True)
add("asm", "Stack overflow", """
; recursion with no base case
        MOV AX, 1
        CALL recurse
        HLT
recurse: INC AX
        CALL recurse
        RET
""", True)
add("asm", "Infinite loop", """
; CX is compared but never changed
        MOV CX, 0
        MOV AX, 0
spin:   ADD AX, 2
        CMP CX, 5
        JL spin
        HLT
""", True, True)

# ---- HLASM
add("hlasm", "Sum 1..5 (clean run)", """
         START 0
MAIN     LA    R3,5
         SR    R2,R2
LOOP     AR    R2,R3
         BCT   R3,LOOP
         LR    R1,R2
         SVC   1
         SVC   3
         END
""")
add("hlasm", "S0C9 divide by zero", """
MAIN     LA    R2,0
         LA    R3,100
         LA    R4,0
         DR    R2,R4
         SVC   3
         END
""", True, True)
add("hlasm", "S0C4 bad address", """
MAIN     LA    R5,0
         L     R1,0(R5)
         SVC   3
         END
""", True)
add("hlasm", "S878 stack overflow", """
MAIN     LA    R1,1
LOOP     PUSH  R1
         B     LOOP
         END
""", True)

# ---- JCL
add("jcl", "Good job", """
//NECRO001 JOB (ACCT),'GOOD JOB',CLASS=A
//STEP1    EXEC PGM=ASM86
//SYSIN    DD *
        MOV DX, OFFSET msg
        MOV AH, 9
        INT 21h
        HLT
msg     DB 'JOB COMPLETE$'
/*
//STEP2    EXEC PGM=IEFBR14
//
""")
add("jcl", "COND bypass", """
//NECRO002 JOB (ACCT),'COND',CLASS=A
//STEP1    EXEC PGM=ASM86
//SYSIN    DD *
        MOV AX, 4C08h
        INT 21h
/*
//STEP2    EXEC PGM=ASM86,COND=(4,LT)
//SYSIN    DD *
        HLT
/*
//STEP3    EXEC PGM=ASM86,COND=EVEN
//SYSIN    DD *
        HLT
/*
//
""")
add("jcl", "JCL syntax errors", """
//NECROJOB1 JOB (ACCT),'BAD JCL',CLASS=AB
//STEP1    EXEC PGN=ASM86
//SYSIN    DD *
        MOV AX, 1
        HLT
/*
//
""", True, True)
add("jcl", "Abend S0C9 in step", """
//NECRO003 JOB (ACCT),'ABEND',CLASS=A
//STEP1    EXEC PGM=ASM86
//SYSIN    DD *
        MOV AX, 10
        MOV BX, 0
        DIV BX
        HLT
/*
//STEP2    EXEC PGM=IEFBR14
//
""", True, True)
add("jcl", "Runaway job (S322)", """
//NECRO004 JOB (ACCT),'LOOP',CLASS=A
//STEP1    EXEC PGM=ASM86,PARM='MAXSTEPS=2000'
//SYSIN    DD *
        MOV CX, 0
spin:   ADD AX, 2
        CMP CX, 5
        JL spin
        HLT
/*
//
""", True, True)
add("jcl", "Missing SYSIN DD", """
//NECRO005 JOB (ACCT),'NO DD',CLASS=A
//STEP1    EXEC PGM=COBOL
//SYSPRINT DD SYSOUT=*
//
""", True)

# ---- COBOL
add("cobol", "Payroll total (clean run)", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. PAYROLL.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-TOTAL PIC 9(5) VALUE 0.
       01 WS-I PIC 9(2) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM VARYING WS-I FROM 1 BY 1 UNTIL WS-I > 5
               ADD WS-I TO WS-TOTAL
           END-PERFORM.
           IF WS-TOTAL > 10
               DISPLAY 'TOTAL=' WS-TOTAL
           ELSE
               DISPLAY 'SMALL'
           END-IF.
           STOP RUN.
""")
add("cobol", "S0C7 uninitialised field", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. BADDATA.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-COUNT PIC 9(3).
       01 WS-RATE  PIC 9(3) VALUE 5.
       PROCEDURE DIVISION.
       MAIN-PARA.
           ADD WS-RATE TO WS-COUNT.
           DISPLAY 'COUNT=' WS-COUNT.
           STOP RUN.
""", True, True)
add("cobol", "S0C9 divide by zero", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. DIVZERO.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-A PIC 9(4) VALUE 100.
       01 WS-B PIC 9(4) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           DIVIDE WS-B INTO WS-A.
           DISPLAY 'A=' WS-A.
           STOP RUN.
""", True, True)
add("cobol", "S322 runaway PERFORM", """
       IDENTIFICATION DIVISION.
       PROGRAM-ID. SPIN.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-I PIC 9(2) VALUE 1.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM UNTIL WS-I > 3
               DISPLAY 'I=' WS-I
           END-PERFORM.
           STOP RUN.
""", True, True)

# ---- PL/I
add("pli", "Sum loop (clean run)", """
SUMIT: PROCEDURE OPTIONS(MAIN);
  DCL TOTAL FIXED DEC(5) INIT(0);
  DCL I FIXED BIN(31) INIT(0);
  DO I = 1 TO 5;
    TOTAL = TOTAL + I;
  END;
  IF TOTAL > 10 THEN PUT SKIP LIST('BIG', TOTAL);
  ELSE PUT SKIP LIST('SMALL', TOTAL);
END SUMIT;
""")
add("pli", "S0C7 uninitialised decimal", """
BADDATA: PROCEDURE OPTIONS(MAIN);
  DCL TOTAL FIXED DEC(5);
  TOTAL = TOTAL + 1;
  PUT SKIP LIST('TOTAL', TOTAL);
END BADDATA;
""", True, True)
add("pli", "S0C9 divide by zero", """
DIVZERO: PROCEDURE OPTIONS(MAIN);
  DCL A FIXED BIN(31) INIT(100);
  DCL B FIXED BIN(31) INIT(0);
  DCL Q FIXED BIN(31) INIT(0);
  Q = A / B;
  PUT SKIP LIST('Q', Q);
END DIVZERO;
""", True, True)
add("pli", "S322 runaway DO WHILE", """
SPIN: PROCEDURE OPTIONS(MAIN);
  DCL I FIXED BIN(31) INIT(0);
  DO WHILE (I < 5);
    PUT SKIP LIST('I', I);
  END;
END SPIN;
""", True, True)

# ---- REXX
add("rexx", "Total (clean run)", """
/* REXX */
total = 0
do i = 1 to 5
  total = total + i
end
say 'TOTAL=' || total
parse value 'alpha beta gamma' with first second .
say 'SECOND=' || second
""")
add("rexx", "S0C9 divide by zero", """
/* REXX */
amount = 10
divisor = 0
say amount / divisor
""", True, True)
add("rexx", "S0C7 uninitialised variable", """
/* REXX */
say 'START'
total = amount + 1
say total
""", True, True)
add("rexx", "S322 runaway DO WHILE", """
/* REXX */
i = 1
do while i < 5
  say 'I=' || i
end
""", True, True)

# ---- CLIST
add("clist", "Total (clean run)", """
PROC 0
SET &TOTAL = 0
SET &I = 1
DO WHILE &I <= 5
  SET &TOTAL = &TOTAL + &I
  SET &I = &I + 1
END
WRITE TOTAL IS &TOTAL
EXIT CODE(0)
""")
add("clist", "S0C9 divide by zero", """
PROC 0
SET &AMOUNT = 100
SET &ZERO = 0
SET &RATE = &AMOUNT / &ZERO
WRITE RATE IS &RATE
""", True, True)
add("clist", "S0C7 non-numeric arithmetic", """
PROC 0
SET &N = ABC
SET &M = &N + 1
WRITE M IS &M
""", True, True)
add("clist", "S322 runaway DO WHILE", """
PROC 0
SET &I = 1
DO WHILE &I < 5
  WRITE I IS &I
END
""", True, True)

# ---- C
add("c", "Array sum (clean run)", """
int sum(int *a, int n) {
    int i, total = 0;
    for (i = 0; i < n; i++) {
        total += a[i];
    }
    return total;
}
int main() {
    int data[5] = {1, 2, 3, 4, 5};
    printf("sum=%d\\n", sum(data, 5));
    return 0;
}
""")
add("c", "S0C4 NULL pointer", """
int main() {
    int *p = NULL;
    *p = 42;
    printf("value=%d\\n", *p);
    return 0;
}
""", True, True)
add("c", "S0C9 divide by zero", """
int main() {
    int a = 100;
    int b = 0;
    printf("q=%d\\n", a / b);
    return 0;
}
""", True, True)
add("c", "S322 runaway while", """
int main() {
    int i = 0;
    while (i < 10) {
        printf("i=%d\\n", i);
    }
    return 0;
}
""", True, True)
add("c", "S878 runaway recursion", """
int f(int n) {
    return f(n + 1);
}
int main() {
    f(1);
    return 0;
}
""", True)


from . import presets_adv  # noqa: E402,F401  (registers the advanced presets)
