"""COBOL files/tables, PL/I conditions, REXX stems, HLASM storage, C structs/heap, JCL PROC/GDG/IF/dataset passing,
shareable dumps, the Haunted Job gallery, and the multi-step Crew loop."""
import base64
import json
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NECROSPOOL_JOBS_DIR", str(tmp_path))
    monkeypatch.delenv("ENABLE_KIRO_CREW", raising=False)
    from app.datasets import CATALOG
    CATALOG.reset()
    yield tmp_path
    CATALOG.reset()


from fastapi.testclient import TestClient  # noqa: E402

from app import share  # noqa: E402
from app.datasets import CATALOG  # noqa: E402
from app.gallery import G  # noqa: E402
from app.jcl import parse_jcl, run_job  # noqa: E402
from app.langs import run_program  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def fault(r):
    return (r["fault"]["kind"], r["fault"]["abend"]) if r["fault"] else None


def gens(base):
    return [g["gen"] for b in CATALOG.view()["gdgs"] if b["base"] == base for g in b["generations"]]


# =============================================================== COBOL files and tables
FILE_PROG = """
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT INFILE ASSIGN TO INDD FILE STATUS IS WS-FS.
           SELECT OUTFILE ASSIGN TO OUTDD.
       DATA DIVISION.
       FILE SECTION.
       FD INFILE.
       01 IN-REC.
           05 IN-NAME PIC X(8).
           05 IN-AMT  PIC 9(4).
       FD OUTFILE.
       01 OUT-REC PIC X(30).
       WORKING-STORAGE SECTION.
       01 WS-FS PIC XX.
       01 WS-EOF PIC X VALUE 'N'.
       01 WS-TOTAL PIC 9(6) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT INFILE.
           DISPLAY 'OPEN STATUS ' WS-FS.
           OPEN OUTPUT OUTFILE.
           PERFORM UNTIL WS-EOF = 'Y'
               READ INFILE
                   AT END MOVE 'Y' TO WS-EOF
                   NOT AT END PERFORM COPY-REC
               END-READ
           END-PERFORM.
           DISPLAY 'LAST STATUS ' WS-FS.
           CLOSE INFILE OUTFILE.
           DISPLAY 'TOTAL=' WS-TOTAL.
           STOP RUN.
       COPY-REC.
           ADD IN-AMT TO WS-TOTAL.
           MOVE IN-NAME TO OUT-REC.
           WRITE OUT-REC.
"""
SEED = {"INDD": ["SMITH   0100", "JONES   0250", "BROWN   0050"]}


def test_cobol_sequential_files_read_write_at_end():
    r = run_program("cobol", FILE_PROG, datasets=SEED)
    assert r["fault"] is None, r["fault"]
    assert r["output"] == "OPEN STATUS 00\nLAST STATUS 10\nTOTAL=000400\n"
    assert r["datasets"]["OUTDD"] == ["SMITH", "JONES", "BROWN"]
    assert r["state"]["files"][0]["open"] == "closed"


def test_cobol_group_record_fields_and_bad_numeric_data():
    r = run_program("cobol", FILE_PROG, datasets={"INDD": ["SMITH   01X0"]})  # junk in a PIC 9 field
    assert fault(r) == ("DATA_EXCEPTION", "S0C7") and "IN-AMT" in r["fault"]["message"]


def test_cobol_file_status_suppresses_open_abend_but_no_status_abends():
    ok = run_program("cobol", FILE_PROG, datasets={})  # INDD missing, FILE STATUS present
    assert "OPEN STATUS 35" in ok["output"]
    bare = run_program("cobol", FILE_PROG.replace(" FILE STATUS IS WS-FS", "").replace("DISPLAY 'OPEN STATUS ' WS-FS.", ""), datasets={})
    assert fault(bare) == ("OPEN_ERROR", "S013")


def test_cobol_read_without_at_end_abends_s001():
    src = FILE_PROG.replace(" FILE STATUS IS WS-FS", "").replace("DISPLAY 'OPEN STATUS ' WS-FS.", "").replace("DISPLAY 'LAST STATUS ' WS-FS.", "")
    src = src.replace("AT END MOVE 'Y' TO WS-EOF\n                   NOT AT END PERFORM COPY-REC", "NOT AT END PERFORM COPY-REC")
    assert fault(run_program("cobol", src, datasets=SEED)) == ("FILE_ERROR", "S001")


def test_cobol_write_to_input_file_and_read_from_closed_file():
    base = FILE_PROG.replace(" FILE STATUS IS WS-FS", "").replace("DISPLAY 'OPEN STATUS ' WS-FS.", "").replace("DISPLAY 'LAST STATUS ' WS-FS.", "")
    r = run_program("cobol", base.replace("OPEN OUTPUT OUTFILE.", "OPEN INPUT OUTFILE."), datasets=SEED)
    assert r["fault"] is None or r["fault"]["kind"] in ("OPEN_ERROR", "FILE_ERROR")
    assert fault(run_program("cobol", base.replace("OPEN INPUT INFILE.", ""), datasets=SEED)) == ("FILE_ERROR", "S001")


TABLE = """
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-T PIC 9(3) OCCURS 3 TIMES INDEXED BY IX.
       01 WS-I PIC 9 VALUE 1.
       01 WS-SUM PIC 9(4) VALUE 0.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM VARYING WS-I FROM 1 BY 1 UNTIL WS-I > 3
               COMPUTE WS-T(WS-I) = WS-I * 10
           END-PERFORM.
           ADD WS-T(1) WS-T(3) TO WS-SUM.
           DISPLAY WS-T(2) ' ' WS-SUM.
           MOVE 7 TO WS-T(SUBSCRIPT).
           STOP RUN.
"""


def test_cobol_tables_one_based_and_bounds():
    ok = run_program("cobol", TABLE.replace("MOVE 7 TO WS-T(SUBSCRIPT).", "MOVE 7 TO WS-T(3)."))
    assert ok["fault"] is None and ok["output"] == "020 0040\n"
    assert ok["state"]["vars"]["WS-T"] == ["010", "020", "007"]
    assert run_program("cobol", TABLE.replace("SUBSCRIPT", "WS-I"))["fault"]["kind"] == "SUBSCRIPT_RANGE"  # WS-I is 4 after the loop
    zero = run_program("cobol", TABLE.replace("SUBSCRIPT", "0"))
    assert fault(zero) == ("SUBSCRIPT_RANGE", "S0C4") and "1..3" in zero["fault"]["message"]


# =============================================================== PL/I conditions
def test_pli_on_unit_runs_handler_shows_jump_in_trace_and_resumes():
    r = run_program("pli", """
M: PROCEDURE OPTIONS(MAIN);
  DCL A FIXED BIN(31) INIT(7);
  DCL B FIXED BIN(31) INIT(0);
  DCL Q FIXED BIN(31) INIT(99);
  ON ZERODIVIDE BEGIN;
    PUT SKIP LIST('HANDLED');
    B = 1;
  END;
  Q = A / B;
  PUT SKIP LIST('NEXT', Q);
  Q = A / B;
  PUT SKIP LIST('Q', Q);
END M;
""")
    assert r["fault"] is None and r["output"] == "HANDLED\nNEXT 99\nQ 7\n"
    jumps = [e for e in r["trace"] if e["text"].startswith("ON-UNIT ZERODIVIDE")]
    assert len(jumps) == 1 and "handler at line 6" in jumps[0]["text"]
    assert r["state"]["handlers"] == {"ZERODIVIDE": 6}


@pytest.mark.parametrize("body,cond,kind,abend", [
    ("Q = 1 / Z;", "ZERODIVIDE", "DIVIDE_BY_ZERO", "S0C9"),
    ("T(9) = 1;", "SUBSCRIPTRANGE", "SUBSCRIPT_RANGE", "S0C4"),
    ("N = 'ABC';", "CONVERSION", "DATA_EXCEPTION", "S0C7"),
    ("READ FILE(IN) INTO(X);", "ENDFILE", "FILE_ERROR", "S001"),
])
def test_pli_unhandled_condition_falls_back_to_abend_and_handler_prevents_it(body, cond, kind, abend):
    prog = """
M: PROCEDURE OPTIONS(MAIN);
  DCL Z FIXED BIN(31) INIT(0);
  DCL Q FIXED BIN(31) INIT(0);
  DCL N FIXED BIN(31) INIT(0);
  DCL T(3) FIXED BIN(31) INIT(0);
  DCL X CHAR(8);
  OPEN FILE(IN) INPUT;
  READ FILE(IN) INTO(X);
  %ON%
  %BODY%
  PUT SKIP LIST('SURVIVED');
END M;
"""
    bare = run_program("pli", prog.replace("%ON%", "").replace("%BODY%", body), datasets={"IN": ["ONE"]})
    assert fault(bare) == (kind, abend)
    handled = run_program("pli", prog.replace("%ON%", f"ON {cond} PUT SKIP LIST('HANDLER RAN');").replace("%BODY%", body), datasets={"IN": ["ONE"]})
    assert handled["fault"] is None and handled["output"] == "HANDLER RAN\nSURVIVED\n"


def test_pli_signal_goto_and_catch_all_error_unit():
    r = run_program("pli", """
M: PROCEDURE OPTIONS(MAIN);
  DCL N FIXED BIN(31) INIT(0);
  ON CONDITION(BOOM) BEGIN;
    PUT SKIP LIST('BOOM HANDLED');
    GO TO DONE;
  END;
  SIGNAL CONDITION(BOOM);
  PUT SKIP LIST('SKIPPED');
DONE: PUT SKIP LIST('AT LABEL');
END M;
""")
    assert r["fault"] is None and r["output"] == "BOOM HANDLED\nAT LABEL\n"
    unhandled = run_program("pli", "M: PROCEDURE OPTIONS(MAIN);\n SIGNAL CONDITION(NOPE);\nEND M;\n")
    assert fault(unhandled) == ("CONDITION", "U0100")
    err = run_program("pli", "M: PROCEDURE OPTIONS(MAIN);\n DCL Z FIXED BIN(31) INIT(0);\n DCL Q FIXED BIN(31);\n ON ERROR PUT SKIP LIST('ERR UNIT');\n Q = 1 / Z;\nEND M;\n")
    assert err["fault"] is None and err["output"] == "ERR UNIT\n"


def test_pli_handler_that_raises_same_condition_does_not_loop():
    r = run_program("pli", "M: PROCEDURE OPTIONS(MAIN);\n DCL Z FIXED BIN(31) INIT(0);\n DCL Q FIXED BIN(31);\n ON ZERODIVIDE Q = 1 / Z;\n Q = 1 / Z;\nEND M;\n")
    assert fault(r) == ("DIVIDE_BY_ZERO", "S0C9")


# =============================================================== REXX stems
def test_rexx_stems_compound_symbols_default_and_drop():
    r = run_program("rexx", """/* REXX */
a.0 = 2
a.1 = 'x'; a.2 = 'y'
i = 2
say a.i || a.1
k = 'KEY'
b.k = 5
say b.key + 1
c. = 'none'
c.z = 'zed'
say c.z || '/' || c.q
drop a.
say a.1
""")
    assert r["fault"] is None, r["fault"]
    assert r["output"] == "yx\n6\nzed/none\nA.1\n"
    stems = r["state"]["stems"]
    assert stems["B."]["members"] == {"KEY": 5} and stems["C."]["default"] == "none" and "A." not in stems


def test_rexx_stems_visible_in_every_step_state_and_data_exception():
    r = run_program("rexx", "/* REXX */\nitem.1 = 4\nitem.2 = 6\ntotal = item.1 + item.2 + item.3\n")
    assert fault(r) == ("DATA_EXCEPTION", "S0C7") and "ITEM.3" in r["fault"]["message"]
    assert r["trace"][-1]["state"]["stems"]["ITEM."]["members"] == {"1": 4, "2": 6}


def test_rexx_stem_loop_over_count():
    r = run_program("rexx", "/* REXX */\nn.0 = 3\ndo i = 1 to n.0\n  n.i = i * i\nend\nsay n.1 + n.2 + n.3\n")
    assert r["output"] == "14\n"


# =============================================================== HLASM storage
def test_hlasm_mvc_clc_mvi_ebcdic_and_dump_view():
    r = run_program("hlasm", """
MAIN     MVC   OUT(5),MSG
         MVC   OUT+5(1),=C'!'
         CLC   OUT(5),MSG
         BNE   BAD
         MVI   FLAG,C'Y'
         LA    R1,OUT
         LA    R0,6
         SVC   2
         SVC   3
BAD      SVC   3
MSG      DC    C'HELLO'
OUT      DS    CL8
FLAG     DS    C
         END
""")
    assert r["fault"] is None and r["output"] == "HELLO!\n"
    mem = r["state"]["mem"]
    assert mem["hex"].startswith("C8C5D3D3D6")  # EBCDIC H E L L O
    assert mem["ebcdic"].startswith("HELLOHELLO!") and r["state"]["mem_labels"]["MSG"] == 0x200 and r["state"]["mem"]["base"] == 512
    assert r["trace"][2]["state"]["mem"]["hex"] != r["trace"][0]["state"]["mem"]["hex"]  # memory changes step by step


def test_hlasm_clc_uses_ebcdic_order_and_sets_condition_code():
    src = "MAIN     CLC   A(1),B\n         SVC   3\nA        DC    C'a'\nB        DC    C'A'\n         END\n"
    r = run_program("hlasm", src)
    assert r["state"]["psw_cc"] == 1  # EBCDIC: lower case sorts before upper case


def test_hlasm_base_displacement_and_range_faults():
    ok = run_program("hlasm", "MAIN     LA    R3,TAB\n         L     R4,4(R3)\n         LR    R1,R4\n         SVC   1\n         SVC   3\nTAB      DC    F'10',F'20'\n         END\n")
    assert ok["output"] == "20\n"
    assert fault(run_program("hlasm", "MAIN     LA R5,0\n         MVC 0(4,R5),=C'ABCD'\n         END\n")) == ("INVALID_POINTER", "S0C4")
    assert fault(run_program("hlasm", "MAIN     MVC A(300),B\nA DS CL300\nB DS CL300\n         END\n")) == ("SPECIFICATION", "S0C6")


# =============================================================== C structs and heap
C_LIST = """
typedef struct node { int val; struct node *next; } Node;
struct pt { int x; int y; };
int main() {
    struct pt p = {3, 4};
    struct pt *pp = &p;
    Node *a = (Node *)malloc(sizeof(Node));
    Node *b = (Node *)malloc(sizeof(Node));
    int *v = (int *)calloc(3, sizeof(int));
    a->val = 5; a->next = b; b->val = 6; b->next = NULL;
    v[2] = a->next->val;
    pp->x += p.y;
    printf("%d %d %d %d\\n", a->val + a->next->val, p.x, v[2], v[0]);
    free(a); free(b); free(v);
    return 0;
}
"""


def test_c_structs_dot_arrow_malloc_calloc_free():
    r = run_program("c", C_LIST)
    assert r["fault"] is None, r["fault"]
    assert r["output"] == "11 7 6 0\n" and r["warnings"] == []
    heap = [m for m in r["state"]["memory"] if m["name"].startswith("heap#")]
    assert len(heap) == 3 and all(m["note"].startswith("FREED") for m in heap)


def test_c_memory_leak_reported_at_exit_with_block_details():
    r = run_program("c", C_LIST.replace("free(a); free(b); free(v);", "free(a);"))
    assert r["fault"] is None and len(r["warnings"]) == 1
    assert "MEMORY LEAK: 2 heap block(s)" in r["warnings"][0] and "#2" in r["warnings"][0]
    assert any(m["note"].startswith("LEAKED") for m in r["state"]["memory"] if m["name"].startswith("heap#"))


@pytest.mark.parametrize("body,kind,text", [
    ("int *p = (int *)malloc(1); free(p); free(p);", "HEAP_ERROR", "Double free"),
    ("int *p = (int *)malloc(1); free(p); *p = 1;", "INVALID_POINTER", "Use after free"),
    ("struct s { int a; }; ", "", ""),
    ("int *p = NULL; *p = 1;", "INVALID_POINTER", "NULL pointer"),
    ("int *p = (int *)malloc(2); p[2] = 1;", "INVALID_POINTER", "Invalid storage address"),
    ("int x = 5; free(&x);", "HEAP_ERROR", "not the start of a heap block"),
])
def test_c_heap_faults(body, kind, text):
    r = run_program("c", f"int main() {{ {body} return 0; }}\n")
    if kind:
        assert fault(r) == (kind, "S0C4") and text in r["fault"]["message"], r["fault"]


def test_c_null_struct_pointer_and_use_after_free_through_member():
    src = "struct n { int v; };\nint main() { struct n *p = NULL; p->v = 1; return 0; }\n"
    r = run_program("c", src)
    assert fault(r) == ("INVALID_POINTER", "S0C4") and "p->v" in r["fault"]["message"]
    src = "struct n { int v; };\nint main() { struct n *p = (struct n *)malloc(sizeof(struct n)); p->v = 1; free(p); return p->v; }\n"
    assert "Use after free" in run_program("c", src)["fault"]["message"]


def test_c_stdio_on_virtual_datasets():
    src = """
int main() {
    FILE *o = fopen("OUTDD", "w");
    char line[16];
    int n = 0;
    fprintf(o, "rec %d\\n", 1);
    fputs("rec two\\n", o);
    fclose(o);
    o = fopen("OUTDD", "r");
    while (fgets(line, 16, o) != 0) n++;
    printf("%d records\\n", n);
    return 0;
}
"""
    r = run_program("c", src)
    assert r["fault"] is None and r["datasets"]["OUTDD"] == ["rec 1", "rec two"]
    assert fault(run_program("c", 'int main() { FILE *f = fopen("NOPE", "r"); fclose(f); return 0; }\n')) == ("INVALID_POINTER", "S0C4")


# =============================================================== JCL: PROC, IF, GDG, DISP
def job(text, persist=False):
    return run_job(text, persist=persist)


def test_jcl_inline_proc_with_symbolic_parameters_and_dd_override():
    r = job("""//J JOB (A)
//MYPROC PROC PGMX=REXX,TEXT=DEFAULT
//GO     EXEC PGM=&PGMX
//       PEND
//STEP1  EXEC PROC=MYPROC,TEXT=OVERRIDDEN
//GO.SYSIN DD *
say 'HI'
/*
//
""")
    assert r["status"] == "COMPLETED" and r["steps"][0]["name"] == "STEP1.GO" and r["steps"][0]["output"] == "HI\n"
    assert r["expansions"][0]["params"]["TEXT"] == "OVERRIDDEN" and r["expansions"][0]["params"]["PGMX"] == "REXX"
    swapped = job("//J JOB (A)\n//MYPROC PROC PGMX=REXX\n//GO EXEC PGM=&PGMX\n//     PEND\n//S EXEC MYPROC,PGMX=ASM86\n//GO.SYSIN DD *\n HLT\n/*\n//\n")
    assert swapped["steps"][0]["pgm"] == "ASM86" and swapped["status"] == "COMPLETED"


def test_jcl_cataloged_proc_and_errors():
    ok = job("//J JOB (A)\n//S1 EXEC PROC=RUNASM,MAXS=50\n//RUN.SYSIN DD *\nl: JMP l\n/*\n//\n")
    assert ok["status"] == "ABEND" and ok["abends"][0]["code"] == "S322" and ok["steps"][0]["steps"] <= 50
    kinds = lambda text: {e["kind"] for e in parse_jcl(text).errors}  # noqa: E731
    assert "PROC_NOT_FOUND" in kinds("//J JOB (A)\n//S EXEC PROC=NOSUCH\n//\n")
    assert "UNRESOLVED_SYMBOL" in kinds("//J JOB (A)\n//P PROC\n//G EXEC PGM=&WHO\n//  PEND\n//S EXEC P\n//\n")
    assert "PROC_NO_PEND" in kinds("//J JOB (A)\n//P PROC\n//G EXEC PGM=IEFBR14\n")
    assert "OVERRIDE_NO_STEP" in kinds("//J JOB (A)\n//S EXEC RUNCOB\n//WRONG.SYSIN DD *\nx\n/*\n//\n")


def test_jcl_proc_error_lines_and_inline_data_offsets_still_point_into_the_deck():
    text = "//J JOB (A)\n//P PROC\n//G EXEC PGM=REXX\n//   PEND\n//S EXEC P\n//G.SYSIN DD *\nsay 1/0\n/*\n//\n"
    spec = parse_jcl(text)
    sysin = spec.steps[0].dds[0]
    assert text.split("\n")[sysin.start - 1] == "say 1/0" and sysin.inline == ["say 1/0"]


def test_jcl_if_then_else_endif_conditions():
    base = """//J JOB (A)
//S1 EXEC PGM=ASM86
//SYSIN DD *
  MOV AX, 4C%RC%h
  INT 21h
/*
// IF (S1.RC = 0) THEN
//OKSTEP EXEC PGM=IEFBR14
// ELSE
//BADSTEP EXEC PGM=IEFBR14
// ENDIF
// IF (S1.RC GE 4 | S1.ABEND) THEN
//HIGH EXEC PGM=IEFBR14
// ENDIF
//
"""
    zero = job(base.replace("%RC%", "00"))
    assert [s["status"] for s in zero["steps"]] == ["OK", "OK", "BYPASSED", "BYPASSED"]
    eight = job(base.replace("%RC%", "08"))
    assert [s["status"] for s in eight["steps"]] == ["OK", "BYPASSED", "OK", "OK"] and eight["rc"] == 8


def test_jcl_if_runs_cleanup_after_abend_and_not_in_if_steps_are_flushed():
    r = job("""//J JOB (A)
//S1 EXEC PGM=REXX
//SYSIN DD *
say 1/0
/*
//FLUSHED EXEC PGM=IEFBR14
// IF (ABEND) THEN
//CLEAN EXEC PGM=IEFBR14
// IF (S1.ABENDCC = S0C9) THEN
//NESTED EXEC PGM=IEFBR14
// ENDIF
// ENDIF
//
""")
    assert [s["status"] for s in r["steps"]] == ["ABEND", "FLUSHED", "OK", "OK"]
    never = job("//J JOB (A)\n//S1 EXEC PGM=IEFBR14\n// IF (NOSUCH.RC = 0) THEN\n//X EXEC PGM=IEFBR14\n// ENDIF\n//\n")
    assert never["steps"][1]["status"] == "BYPASSED"  # a relational test on a step that never ran is false


def test_jcl_if_syntax_errors():
    kinds = lambda text: {e["kind"] for e in parse_jcl(text).errors}  # noqa: E731
    assert "IF_NO_THEN" in kinds("//J JOB (A)\n// IF (S1.RC = 0)\n//S1 EXEC PGM=IEFBR14\n// ENDIF\n//\n")
    assert "IF_MISMATCH" in kinds("//J JOB (A)\n//S1 EXEC PGM=IEFBR14\n// ENDIF\n//\n")
    assert "UNTERMINATED_IF" in kinds("//J JOB (A)\n// IF (RC = 0) THEN\n//S1 EXEC PGM=IEFBR14\n//\n")
    assert "INVALID_CONDITION" in kinds("//J JOB (A)\n// IF (RC = ) THEN\n//S1 EXEC PGM=IEFBR14\n// ENDIF\n//\n")


WRITER = """       ENVIRONMENT DIVISION.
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
           MOVE 'ONE' TO OUT-REC.
           WRITE OUT-REC.
           MOVE 'TWO' TO OUT-REC.
           WRITE OUT-REC.
           CLOSE OUTFILE.
           STOP RUN."""
READER = """       ENVIRONMENT DIVISION.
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
           DISPLAY 'N=' WS-N.
           STOP RUN."""


def deck(out_dsn, in_dsn, out_disp="(NEW,PASS)", in_disp="OLD", extra=""):
    return f"""//J JOB (A)
//S1 EXEC PGM=COBOL
//SYSIN DD *
{WRITER}
/*
//OUTDD DD DSN={out_dsn},DISP={out_disp}
//S2 EXEC PGM=COBOL
//SYSIN DD *
{READER}
/*
//INDD DD DSN={in_dsn},DISP={in_disp}
{extra}//
"""


def test_jcl_dataset_passing_new_pass_then_old_delete_and_lineage():
    r = job(deck("WORK.DATA", "WORK.DATA", in_disp="(OLD,DELETE)"))
    assert r["status"] == "COMPLETED" and r["steps"][1]["output"] == "N=02\n"
    lin = {(x["step"], x["dd"]): x for x in r["lineage"]}
    assert lin[("S1", "OUTDD")]["action"].startswith("CREATED") and lin[("S1", "OUTDD")]["records"] == 2
    assert lin[("S2", "INDD")]["action"].startswith("READ") and "DELETED" in lin[("S2", "INDD")]["action"]
    assert lin[("S1", "OUTDD")]["dsn"] == "WORK.DATA"


def test_jcl_dataset_not_found_abends_s013_and_new_without_pass_is_deleted_after_step():
    missing = job(deck("WORK.A", "WORK.B"))
    assert missing["abends"][0]["code"] == "S013" and missing["steps"][1]["status"] == "ABEND"
    deleted = job(deck("WORK.A", "WORK.A", out_disp="NEW"))  # NEW alone means DELETE at end of step
    assert deleted["abends"][0]["code"] == "S013"


def test_jcl_missing_dd_at_run_time_is_open_error_s013():
    r = job(deck("WORK.A", "WORK.A").replace("//INDD DD DSN=WORK.A,DISP=OLD\n", "//WRONGDD DD DSN=WORK.A,DISP=OLD\n"))
    assert r["abends"][0]["code"] == "S013" and "INDD" in r["abends"][0]["message"] and "DD statement is missing" in r["abends"][0]["message"]


def test_gdg_generations_commit_on_success_and_relative_references():
    assert gens("PAYROLL.MASTER") == [1, 2]
    r = job(deck("PAYROLL.MASTER(+1)", "PAYROLL.MASTER(+1)", "(NEW,CATLG)"), persist=True)
    assert r["status"] == "COMPLETED" and gens("PAYROLL.MASTER") == [1, 2, 3]
    names = {x["step"]: x["resolved"] for x in r["lineage"]}
    assert names["S1"] == "PAYROLL.MASTER.G0003V00" == names["S2"]
    prev = job("""//J JOB (A)
//S1 EXEC PGM=COBOL
//SYSIN DD *
%s
/*
//INDD DD DSN=PAYROLL.MASTER(-1),DISP=SHR
//S2 EXEC PGM=COBOL
//SYSIN DD *
%s
/*
//INDD DD DSN=PAYROLL.MASTER(0),DISP=SHR
//
""" % (READER, READER), persist=True)
    assert prev["steps"][0]["output"] == "N=02\n" and prev["steps"][1]["output"] == "N=02\n"  # (-1) is generation 2, (0) is generation 3
    assert [x["resolved"] for x in prev["lineage"]] == ["PAYROLL.MASTER.G0002V00", "PAYROLL.MASTER.G0003V00"]
    assert gens("PAYROLL.MASTER") == [1, 2, 3]  # reads do not create generations


def test_gdg_rolls_back_when_a_later_step_abends_and_verification_runs_never_commit():
    bad = deck("PAYROLL.MASTER(+1)", "PAYROLL.MASTER(+1)", "(NEW,CATLG)").replace("N=", "N=").replace(READER, "say 1/0")
    bad = bad.replace("PGM=COBOL\n//SYSIN DD *\nsay", "PGM=REXX\n//SYSIN DD *\nsay")
    r = job(bad, persist=True)
    assert r["status"] == "ABEND" and gens("PAYROLL.MASTER") == [1, 2]
    assert "ROLLED BACK" in r["lineage"][0]["action"]
    dry = job(deck("PAYROLL.MASTER(+1)", "PAYROLL.MASTER(+1)", "(NEW,CATLG)"), persist=False)
    assert dry["status"] == "COMPLETED" and gens("PAYROLL.MASTER") == [1, 2]


def test_gdg_limit_rolls_off_oldest_and_bad_generation_abends():
    for _ in range(5):
        job("//J JOB (A)\n//S EXEC PGM=IEFBR14\n//NEW DD DSN=PAYROLL.BACKUP(+1),DISP=(NEW,CATLG)\n//\n", persist=True)
    assert gens("PAYROLL.BACKUP") == [1, 2, 3, 4, 5]
    job("//J JOB (A)\n//S EXEC PGM=IEFBR14\n//NEW DD DSN=PAYROLL.BACKUP(+1),DISP=(NEW,CATLG)\n//\n", persist=True)
    assert gens("PAYROLL.BACKUP") == [2, 3, 4, 5, 6]
    r = job("//J JOB (A)\n//S EXEC PGM=IEFBR14\n//OLD DD DSN=PAYROLL.MASTER(-7),DISP=SHR\n//\n")
    assert r["abends"][0]["code"] == "S013" and "generation not found" in r["abends"][0]["message"]


def test_catalog_endpoints():
    job("//J JOB (A)\n//S EXEC PGM=IEFBR14\n//NEW DD DSN=PAYROLL.BACKUP(+1),DISP=(NEW,CATLG)\n//\n", persist=True)
    cat = client.get("/api/catalog").json()
    assert next(g for g in cat["gdgs"] if g["base"] == "PAYROLL.BACKUP")["generations"][0]["name"] == "PAYROLL.BACKUP.G0001V00"
    reset = client.post("/api/catalog/reset").json()
    assert not next(g for g in reset["gdgs"] if g["base"] == "PAYROLL.BACKUP")["generations"]


def test_jcl_submit_api_exposes_lineage_catalog_and_expansions():
    r = client.post("/api/jcl/submit", json={"jcl": deck("PAYROLL.MASTER(+1)", "PAYROLL.MASTER(+1)", "(NEW,CATLG)")}).json()
    assert r["lineage"] and r["catalog"]["gdgs"] and r["expansions"] == [] and gens("PAYROLL.MASTER") == [1, 2, 3]


# =============================================================== shareable dumps
def test_share_token_round_trip_preserves_language_source_fault_and_state():
    src = "/* REXX */\nitem.1 = 4\nsay item.1 + item.2\n"
    r = client.post("/api/share", json={"lang": "rexx", "source": src, "title": "Stem ghost"}).json()
    assert r["hash"] == "#share=" + r["token"] and set(r["token"]) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    b = client.post("/api/share/open", json={"token": r["token"]}).json()["bundle"]
    assert (b["lang"], b["source"], b["title"]) == ("rexx", src, "Stem ghost")
    assert b["fault"]["abend"] == "S0C7" and b["state"]["stems"]["ITEM."]["members"] == {"1": 4} and b["trace_tail"]
    assert b == r["bundle"] and 0 < r["bytes"] < 4000  # compact enough for a URL


def test_share_markdown_bundle_is_readable_and_covers_heap_and_job_state():
    md = client.post("/api/share", json={"lang": "c", "source": "int main() { int *p = (int *)malloc(2); return 0; }\n"}).json()["markdown"]
    assert md.startswith("# NecroSpool shared dump") and "MEMORY LEAK" in md and "Heap blocks" in md and "```" in md
    j = client.post("/api/share", json={"lang": "jcl", "source": deck("PAYROLL.MASTER(+1)", "PAYROLL.MASTER(+1)", "(NEW,CATLG)")}).json()
    assert j["bundle"]["fault"] is None and j["bundle"]["state"]["job"]["lineage"] and gens("PAYROLL.MASTER") == [1, 2]  # sharing never commits


def test_share_rejects_tampered_foreign_and_oversized_tokens():
    for bad in ["", "not-a-token", "A" * 50]:
        assert client.post("/api/share/open", json={"token": bad}).status_code == 422
    foreign = base64.urlsafe_b64encode(zlib.compress(json.dumps({"v": 9, "lang": "c", "source": "x"}).encode())).decode().rstrip("=")
    assert client.post("/api/share/open", json={"token": foreign}).status_code == 422
    nolang = base64.urlsafe_b64encode(zlib.compress(json.dumps({"v": 1, "lang": "cobolish", "source": "x"}).encode())).decode().rstrip("=")
    assert client.post("/api/share/open", json={"token": nolang}).status_code == 422
    bomb = base64.urlsafe_b64encode(zlib.compress(b'{"v":1,"lang":"c","source":"' + b"A" * 5_000_000 + b'"}', 9)).decode().rstrip("=")
    assert client.post("/api/share/open", json={"token": bomb}).status_code == 422
    assert client.post("/api/share", json={"lang": "fortran", "source": "x"}).status_code == 422


def test_share_encode_decode_unit():
    b = share.build_bundle("asm", "MOV AX, 1\nMOV BX, 0\nDIV BX\n")
    assert share.decode(share.encode(b)) == b and b["fault"]["abend"] == "S0C9" and b["state"]["regs"]["AX"] == 1


# =============================================================== Haunted Job gallery
def test_gallery_endpoint_hides_answers_and_has_every_language():
    g = client.get("/api/gallery").json()
    assert len(g) >= 12 and all("expect" not in x for x in g)
    assert {x["lang"] for x in g} >= {"asm", "hlasm", "jcl", "cobol", "pli", "rexx", "c"}
    assert all(x["difficulty"] in ("EASY", "MEDIUM", "HARD") and x["objective"] and x["hint"] and x["source"] for x in g)
    assert {"phantom-s0c7-payroll", "cursed-gdg-rollback", "leaking-heap-crypt", "unhandled-pli-abyss"} <= {x["id"] for x in g}


@pytest.mark.parametrize("g", G, ids=lambda g: g["id"])
def test_every_haunted_job_behaves_as_documented(g):
    exp = g["expect"]
    if g["lang"] == "jcl":
        before = gens("PAYROLL.MASTER")
        r = client.post("/api/run", json={"lang": "jcl", "source": g["source"]}).json()
        assert r["status"] == exp["status"]
        if "abend" in exp: assert r["abends"][0]["code"] == exp["abend"]
        if "step_statuses" in exp: assert [s["status"] for s in r["steps"]] == exp["step_statuses"]
        if "error_kind" in exp: assert exp["error_kind"] in {e["kind"] for e in r["errors"]}
        if "gdg_unchanged" in exp: assert gens(exp["gdg_unchanged"]) == before
        return
    r = client.post("/api/run", json={"lang": g["lang"], "source": g["source"], "datasets": g["datasets"] or None}).json()
    if "kind" in exp:
        assert (r["fault"]["kind"], r["fault"]["abend"]) == (exp["kind"], exp["abend"])
        assert exp.get("message_contains", "") in r["fault"]["message"]
    else:
        assert r["fault"] is None
    if "warning" in exp: assert any(exp["warning"] in w for w in r["warnings"])
    if "trace_contains" in exp: assert any(exp["trace_contains"] in e["text"] for e in r["trace"])


def test_gallery_hints_do_not_leak_the_fix_text():
    for g in G:
        assert "AUTOFIX" not in g["hint"] and len(g["hint"]) < 200


# =============================================================== multi-step Crew loop and Kiro hooks
MULTI = """//BADLONGNAM JOB (A),'MULTI'
//STEP1    EXEC PGN=COBOL
//SYSIN    DD *
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-A PIC 9(3).
       01 WS-B PIC 9(3) VALUE 0.
       01 WS-C PIC 9(3) VALUE 9.
       PROCEDURE DIVISION.
       MAIN-PARA.
           ADD 1 TO WS-A.
           DIVIDE WS-B INTO WS-C.
           DISPLAY 'DONE'.
           STOP RUN.
/*
//
"""


def make_dump(jcl):
    r = run_job(jcl, persist=True)
    assert r["dump_id"]
    return r["dump_id"]


def test_crew_agent_multi_step_plan_and_iterative_retry(env):
    from adapters.kiro_crew_adapter import KiroCrewProvider
    did = make_dump(MULTI)
    out = KiroCrewProvider(env).process(did)
    assert out["verdict"] == "VERIFIED" and out["iterations"] == 3
    patched = (env / "patched" / f"{did}.jcl").read_text()
    assert "//BADLONGN JOB" in patched and "PGM=COBOL" in patched and "VALUE 0" in patched and "MOVE 1 TO WS-B" in patched
    assert run_job(patched, persist=False)["status"] == "COMPLETED"
    report = (env / "patched" / f"{did}_report.md").read_text()
    for section in ("## 1. Executive Summary", "## 2. Abend & Register/Heap Analysis", "## 3. Step-by-Step Patch Log",
                    "## 4. Unified Diff", "## 5. Verification Output"):
        assert section in report
    assert "### Iteration 3" in report and "```diff" in report and "-//STEP1    EXEC PGN=COBOL" in report and "Result: **PASS**" in report
    assert "Plan step 1" in report and "Plan step 2" in report  # the first iteration has a multi-step plan


def test_crew_agent_gives_up_after_max_iterations_and_reports_not_repaired(env, monkeypatch):
    import adapters.kiro_crew_adapter as crew
    monkeypatch.setattr(crew, "MAX_ITER", 2)
    did = make_dump(MULTI)
    out = crew.KiroCrewProvider(env).process(did)
    assert out["verdict"] == "NOT REPAIRED" and out["iterations"] == 2
    assert "Verdict:** NOT REPAIRED" in (env / "patched" / f"{did}_report.md").read_text()


def test_crew_agent_escalates_when_no_patch_exists(env):
    from adapters.kiro_crew_adapter import KiroCrewProvider
    did = run_program_dump("asm", "recurse: CALL recurse\n")
    out = KiroCrewProvider(env).process(did)
    assert out["verdict"] == "NOT REPAIRED" and out["iterations"] == 1 and out["patched"] is None
    assert "SKIPPED" in (env / "patched" / f"{did}_report.md").read_text()


def run_program_dump(lang, src):
    return client.post("/api/run", json={"lang": lang, "source": src}).json()["dump_id"]


def test_crew_agent_uses_simulator_over_http_when_url_is_set_and_falls_back_when_down(env, monkeypatch):
    import adapters.kiro_crew_adapter as crew
    monkeypatch.setenv("NECROSPOOL_URL", "http://127.0.0.1:9")  # nothing listens here
    v = crew.Simulator().run("cobol", "       PROCEDURE DIVISION.\n           DISPLAY 'X'.\n           STOP RUN.\n")
    assert v["ok"] and "via" not in v["summary"]  # unreachable simulator: in-process fallback
    calls = []

    class FakeResp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"fault": None, "output": "X\n", "exit_code": 0}).encode()

    monkeypatch.setattr(crew.urllib.request, "urlopen", lambda req, timeout=0: (calls.append(req.full_url), FakeResp())[1])
    v = crew.Simulator().run("cobol", "x")
    assert calls == ["http://127.0.0.1:9/api/run"] and v["ok"] and "via http://127.0.0.1:9" in v["summary"]


def test_crew_mode_end_to_end_with_report_tab_data(env, monkeypatch):
    monkeypatch.setenv("ENABLE_KIRO_CREW", "true")
    did = make_dump(MULTI)
    pending = client.post("/api/repair", json={"dump_id": did, "mode": "crew"}).json()
    assert pending["pending"] and (env / "failed" / f"{did}.crew").exists()
    from adapters.kiro_crew_adapter import simulate_crew
    simulate_crew(did)
    done = client.post("/api/repair", json={"dump_id": did, "mode": "crew"}).json()
    assert done["verified"] and done["report"].startswith("# Crash report") and "Iteration 1" in done["report"]
    st = client.get(f"/api/crew/status/{did}").json()
    assert st["status"] == "ready" and "## 4. Unified Diff" in st["report"]


def test_offline_repair_also_returns_a_structured_report(env):
    did = run_program_dump("cobol", next(g for g in G if g["id"] == "phantom-s0c7-payroll")["source"])
    rep = client.post("/api/repair", json={"dump_id": did}).json()
    assert rep["verified"] and "## 5. Verification Output" in rep["report"] and "Result: **PASS**" in rep["report"]
    assert "WS-BONUS" in rep["report"] and "Provider:** offline" in rep["report"]


def test_disabled_crew_never_creates_spool_files_for_new_features(env):
    did = make_dump(MULTI)
    rep = client.post("/api/repair", json={"dump_id": did, "mode": "crew"}).json()
    assert rep["mode"] == "offline" and not (env / "patched").exists() and not list((env / "failed").glob("*.crew"))


def hook(script, env_dir, cwd=ROOT):
    return subprocess.run([sys.executable, str(ROOT / ".kiro" / "hooks" / script)], capture_output=True, text=True, cwd=cwd,
                          env={**__import__("os").environ, "NECROSPOOL_JOBS_DIR": str(env_dir)}, input="{}")


def test_hook_scripts_are_silent_no_ops_without_crew_requests(env):
    for s in ("crew_watch.py", "crew_stop_check.py"):
        r = hook(s, env)
        assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (s, r.stderr)


def test_file_watcher_hook_processes_requested_dumps_and_stop_hook_gates_on_verification(env):
    from adapters.kiro_crew_adapter import KiroCrewProvider
    did = make_dump(MULTI)
    prov = KiroCrewProvider(env)
    prov.submit(dumps_read(did))
    blocked = hook("crew_stop_check.py", env)
    decision = json.loads(blocked.stdout)
    assert blocked.returncode == 0 and decision["decision"] == "block" and did in decision["reason"] and "RC=0" in decision["reason"]
    watched = hook("crew_watch.py", env)
    assert "VERIFIED after 3 iteration(s)" in watched.stdout and f"{did}_report.md" in watched.stdout
    assert hook("crew_stop_check.py", env).stdout == ""  # verified: the agent may stop


def dumps_read(did):
    from app import dumps
    return dumps.read_dump(did)


def test_stop_hook_gives_up_after_three_blocks(env):
    from adapters.kiro_crew_adapter import KiroCrewProvider
    did = make_dump(MULTI)
    KiroCrewProvider(env).submit(dumps_read(did))
    outs = [hook("crew_stop_check.py", env).stdout for _ in range(4)]
    assert all("block" in o for o in outs[:3]) and "Escalate" in outs[3] and "block" not in outs[3]


def test_hooks_are_inert_when_the_adapter_is_deleted(tmp_path, env):
    proj = tmp_path / "proj"
    (proj / ".kiro" / "hooks").mkdir(parents=True)
    (proj / "backend").mkdir()
    for s in ("crew_watch.py", "crew_stop_check.py"):
        shutil.copy(ROOT / ".kiro" / "hooks" / s, proj / ".kiro" / "hooks" / s)
        r = subprocess.run([sys.executable, str(proj / ".kiro" / "hooks" / s)], capture_output=True, text=True, cwd=proj)
        assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_kiro_hook_and_steering_files_are_valid():
    triggers = set()
    for f in sorted((ROOT / ".kiro" / "hooks").glob("*.json")):
        d = json.loads(f.read_text())
        assert d["version"] == "v1" and d["hooks"]
        for h in d["hooks"]:
            assert h["name"] and h["trigger"] in {"SessionStart", "PostFileCreate", "PostFileSave", "Stop"} and h["action"]["type"] == "command"
            script = [w for w in h["action"]["command"].split() if w.startswith(".kiro/")]
            assert all((ROOT / s).is_file() for s in script)
            triggers.add(h["trigger"])
    assert triggers == {"SessionStart", "PostFileCreate", "PostFileSave", "Stop"}
    steer = (ROOT / ".kiro" / "steering" / "crew-mainframe-ops.md").read_text()
    assert steer.startswith("---\ninclusion: fileMatch") and "jobs/**/*" in steer
    for must in ("Abend taxonomy", "Verification checklist", "3 iterations", "_report.md", "S0C7", "S0C9", "S0C4", "S322", "S878"):
        assert must in steer
    import re
    assert re.search(re.compile(json.loads((ROOT / ".kiro/hooks/crew-on-dump.json").read_text())["hooks"][0]["matcher"]), "jobs/failed/x.json")
    assert re.search(json.loads((ROOT / ".kiro/hooks/crew-on-dump.json").read_text())["hooks"][0]["matcher"], "jobs\\failed\\x.crew")


def test_crew_adapter_does_not_leak_into_core_imports():
    code = "import sys; sys.path.insert(0, '.'); import app.main, app.share, app.gallery, app.jclio; print([m for m in sys.modules if m.startswith('adapters')])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=BACKEND)
    assert out.stdout.strip() == "[]", out.stderr


def test_kiro_specs_and_steering_are_complete():
    specs = sorted(p.name for p in (ROOT / ".kiro" / "specs").iterdir() if p.is_dir())
    assert specs == ["crew-repair-and-sharing", "jcl-batch-engine", "language-simulators"]
    for s in specs:
        req = (ROOT / ".kiro" / "specs" / s / "requirements.md").read_text()
        assert "**User story:**" in req or "THE SYSTEM SHALL" in req
        assert "```mermaid" in (ROOT / ".kiro" / "specs" / s / "design.md").read_text() or "## Components" in (ROOT / ".kiro" / "specs" / s / "design.md").read_text()
        tasks = (ROOT / ".kiro" / "specs" / s / "tasks.md").read_text()
        assert "- [x]" in tasks
    for name, mode in (("product", "always"), ("tech", "always"), ("structure", "always"), ("crew-mainframe-ops", "fileMatch")):
        assert (ROOT / ".kiro" / "steering" / f"{name}.md").read_text().startswith(f"---\ninclusion: {mode}")
    hook = json.loads((ROOT / ".kiro" / "hooks" / "tests-on-save.json").read_text())["hooks"][0]
    import re
    assert re.search(hook["matcher"], "backend/app/jcl.py") and re.search(hook["matcher"], "backend\\adapters\\x.py")
    assert not re.search(hook["matcher"], "frontend/app.js") and not re.search(hook["matcher"], "backend/tests/test_app.py")