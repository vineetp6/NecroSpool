"""Unified trace schema, per-language run/fault coverage, presets, JCL COND/MISSING_DD, and the two-mode design."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("NECROSPOOL_JOBS_DIR", str(tmp_path))
    monkeypatch.delenv("ENABLE_KIRO_CREW", raising=False)
    return tmp_path


from fastapi.testclient import TestClient  # noqa: E402

from app.langs import LANGS, run_program  # noqa: E402
from app.main import app  # noqa: E402
from app.presets import P  # noqa: E402

client = TestClient(app)
TRACE_KEYS = {"step", "line", "text", "state", "output", "cc", "fault"}
RESULT_KEYS = {"lang", "status", "steps", "output", "cc", "fault", "state", "stack_trace", "trace"}


def run(lang, src, **kw):
    return client.post("/api/run", json={"lang": lang, "source": src, **kw}).json()


def preset(lang, name_part):
    return next(p for p in P if p["lang"] == lang and name_part in p["name"])["source"]


# ---------------------------------------------------------------- one working + one failing program per language
CASES = [
    # lang, working source, expected output, failing source, expected kind, expected abend
    ("hlasm", preset("hlasm", "Sum"), "15", preset("hlasm", "S0C9"), "DIVIDE_BY_ZERO", "S0C9"),
    ("cobol", preset("cobol", "Payroll"), "TOTAL=00015", preset("cobol", "S0C7"), "DATA_EXCEPTION", "S0C7"),
    ("pli", preset("pli", "Sum"), "BIG 15", preset("pli", "S0C9"), "DIVIDE_BY_ZERO", "S0C9"),
    ("rexx", preset("rexx", "Total"), "TOTAL=15", preset("rexx", "S0C9"), "DIVIDE_BY_ZERO", "S0C9"),
    ("clist", preset("clist", "Total"), "TOTAL IS 15", preset("clist", "S0C7"), "DATA_EXCEPTION", "S0C7"),
    ("c", preset("c", "Array sum"), "sum=15", preset("c", "NULL"), "INVALID_POINTER", "S0C4"),
    ("asm", preset("asm", "Hello"), "NECROSPOOL ONLINE", preset("asm", "Divide"), "DIVIDE_BY_ZERO", "S0C9"),
]


@pytest.mark.parametrize("lang,good,out,bad,kind,abend", CASES)
def test_language_works_and_faults(lang, good, out, bad, kind, abend):
    ok = run(lang, good)
    assert ok["fault"] is None and out in ok["output"], ok["fault"]
    assert RESULT_KEYS <= set(ok) and ok["trace"] and TRACE_KEYS <= set(ok["trace"][0])
    assert ok["dump_id"] is None
    bad_r = run(lang, bad)
    f = bad_r["fault"]
    assert (f["kind"], f["abend"]) == (kind, abend) and f["line"] > 0
    assert bad_r["dump_id"] and bad_r["explanation"]["title"]
    assert bad_r["trace"][-1]["fault"] == f  # unified trace carries the fault on the failing step


@pytest.mark.parametrize("lang", ["hlasm", "cobol", "pli", "rexx", "clist", "c"])
def test_infinite_loop_and_step_limit(lang):
    src = {"hlasm": "L1       B     L1\n", "cobol": preset("cobol", "S322"), "pli": preset("pli", "S322"),
           "rexx": preset("rexx", "S322"), "clist": preset("clist", "S322"), "c": preset("c", "S322")}[lang]
    r = run(lang, src, max_steps=500)
    assert r["fault"]["kind"] == "INFINITE_LOOP" and r["fault"]["abend"] == "S322"
    assert r["steps"] <= 500


def test_c_stack_overflow_has_stack_trace():
    r = run("c", preset("c", "recursion"))
    assert r["fault"]["kind"] == "STACK_OVERFLOW" and r["fault"]["abend"] == "S878"
    assert len(r["stack_trace"]) >= 10 and r["stack_trace"][0]["name"] == "f"


def test_hlasm_registers_psw_and_specification_exception():
    r = run("hlasm", "         LA R2,7\n         SR R2,R2\n         SVC 3\n")
    assert r["state"]["regs"]["R2"] == 0 and r["state"]["psw_cc"] == 0 and r["cc"] == 0
    odd = run("hlasm", "         LA R3,9\n         DR R3,R4\n")
    assert odd["fault"]["kind"] == "SPECIFICATION" and odd["fault"]["abend"] == "S0C6"
    assert run("hlasm", preset("hlasm", "S878"))["fault"]["kind"] == "STACK_OVERFLOW"
    assert run("hlasm", "         POP R1\n")["fault"]["kind"] == "STACK_UNDERFLOW"


def test_c_features_pointers_arrays_functions():
    src = """
int twice(int x) { return x * 2; }
int main() {
    int a[3] = {4, 5, 6};
    int *p = a;
    int total = 0, i = 0;
    do { total += *(p + i); i++; } while (i < 3);
    printf("%d %d %c\\n", total, twice(a[1]), 65);
    return total % 7;
}
"""
    r = run("c", src)
    assert r["fault"] is None, r["fault"]
    assert r["output"] == "15 10 A\n" and r["exit_code"] == 1 and r["cc"] == 1


def test_c_dangling_pointer_after_return_is_s0c4():
    src = "int *leak() { int x = 5; return &x; }\nint main() { int *p = leak(); return *p; }\n"
    assert run("c", src)["fault"]["abend"] == "S0C4"


def test_c_out_of_bounds_is_s0c4():
    r = run("c", "int main() { int a[2] = {1, 2}; return a[5]; }\n")
    assert r["fault"]["abend"] == "S0C4"


def test_cobol_features():
    src = """
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-N PIC 9(3) VALUE 7.
       01 WS-R PIC 9(3) VALUE 0.
       01 WS-T PIC X(5) VALUE 'ABC'.
       PROCEDURE DIVISION.
       MAIN-PARA.
           PERFORM CALC-PARA 2 TIMES.
           COMPUTE WS-R = WS-R * 2 + 1.
           SUBTRACT 1 FROM WS-R.
           IF WS-R IS NOT EQUAL TO 0
               DISPLAY 'NZ'
           END-IF.
           DISPLAY 'R=' WS-R ' T=' WS-T.
           MOVE WS-T TO WS-N.
           ADD 1 TO WS-N.
           STOP RUN.
       CALC-PARA.
           ADD WS-N TO WS-R.
"""
    r = run("cobol", src)
    assert r["output"].startswith("NZ\nR=028") and r["fault"]["abend"] == "S0C7"  # (7+7)*2+1-1 = 28, then ABC in a numeric field


def test_pli_arrays_and_procedures():
    src = """
MAIN: PROCEDURE OPTIONS(MAIN);
  DCL A(3) FIXED BIN(31) INIT(2);
  DCL S FIXED BIN(31) INIT(0);
  DCL I FIXED BIN(31);
  DO I = 1 TO 3; A(I) = A(I) * I; S = S + A(I); END;
  CALL SHOW;
  A(9) = 1;
  SHOW: PROCEDURE;
    PUT SKIP LIST('S=', S);
  END SHOW;
END MAIN;
"""
    r = run("pli", src)
    assert r["output"] == "S= 12\n" and r["fault"]["abend"] == "S0C4"


def test_rexx_functions_parse_and_subroutines():
    src = """
/* REXX */
parse value 'hello big world' with a b c
say upper(a) || length(b) || word('x y z', 2)
say fact(5)
exit 3
fact: procedure
  parse arg n
  if n <= 1 then return 1
  return n * fact(n - 1)
"""
    r = run("rexx", src)
    assert r["fault"] is None, r["fault"]
    assert r["output"] == "HELLO3y\n120\n" and r["exit_code"] == 3


def test_rexx_runaway_recursion_is_stack_overflow():
    r = run("rexx", "say boom(1)\nexit\nboom: procedure\n  parse arg n\n  return boom(n + 1)\n")
    assert r["fault"]["kind"] == "STACK_OVERFLOW"


def test_clist_functions():
    src = "PROC 0\nSET &S = ABCDEF\nSET &L = &LENGTH(&S)\nIF &L > 5 THEN WRITE LONG &L\nELSE WRITE SHORT\n"
    assert run("clist", src)["output"] == "LONG 6\n"


def test_syntax_errors_become_structured_faults_not_500s():
    for lang in ("hlasm", "cobol", "pli", "rexx", "clist", "c"):
        r = client.post("/api/run", json={"lang": lang, "source": "@@@ ((( ;;; }}}"})
        assert r.status_code == 200 and r.json()["fault"]["kind"] in ("SYNTAX_ERROR", "UNDEFINED", "DATA_EXCEPTION")


def test_unknown_language_rejected():
    assert client.post("/api/run", json={"lang": "fortran", "source": "x"}).status_code == 422


# ---------------------------------------------------------------- presets: every language has a buggy job
def test_every_language_has_a_buggy_preset():
    for lang in LANGS:
        assert any(p["lang"] == lang and p["buggy"] for p in P), lang
    assert client.get("/api/presets").json() == P


@pytest.mark.parametrize("p", P, ids=lambda p: f"{p['lang']}:{p['name']}")
def test_presets_behave_and_fixable_ones_repair(p, jobs):
    r = run(p["lang"], p["source"])
    failed = r["fault"] is not None if p["lang"] != "jcl" else r["status"] != "COMPLETED"
    assert failed == p["buggy"], r.get("fault") or r.get("status")
    if p["fixable"]:
        rep = client.post("/api/repair", json={"dump_id": r["dump_id"]}).json()
        assert rep["verified"] and rep["verdict"] == "VERIFIED" and rep["diff"].startswith("--- a/"), rep["log"]
        # "Apply Patch & Re-Run": the patched source now runs clean
        again = run(p["lang"], rep["patched"], persist=False)
        assert (again["fault"] is None) if p["lang"] != "jcl" else again["status"] == "COMPLETED"
    elif p["buggy"]:
        rep = client.post("/api/repair", json={"dump_id": r["dump_id"]}).json()
        assert not rep["verified"] and rep["verdict"] == "NOT REPAIRED"


# ---------------------------------------------------------------- dumps
def test_crash_dump_contains_abend_line_state_and_stack_trace(jobs):
    r = run("c", preset("c", "recursion"))
    d = client.get(f"/api/dumps/{r['dump_id']}").json()
    assert d["fault"]["abend"] == "S878" and d["fault"]["line"] and d["state"]["vars"] is not None and d["stack_trace"]
    txt = client.get(f"/api/dumps/{r['dump_id']}/text").text
    assert "STACK TRACE" in txt and "S878" in txt
    assert (jobs / "failed" / f"{r['dump_id']}.json").exists()


# ---------------------------------------------------------------- JCL: COND, missing DD, other languages, abend list
COND_JCL = """//CONDJOB  JOB (A),'C'
//S1       EXEC PGM=ASM86
//SYSIN    DD *
        MOV AX, 4C08h
        INT 21h
/*
//S2       EXEC PGM=ASM86,COND=(4,LT)
//SYSIN    DD *
        HLT
/*
//S3       EXEC PGM=ASM86,COND=(9,LT)
//SYSIN    DD *
        HLT
/*
//
"""


def test_jcl_cond_bypasses_steps():
    r = client.post("/api/jcl/submit", json={"jcl": COND_JCL}).json()
    assert [s["status"] for s in r["steps"]] == ["OK", "BYPASSED", "OK"] and r["rc"] == 8 and r["status"] == "COMPLETED"


def test_jcl_cond_even_and_only_after_abend():
    jcl = """//EVENJOB  JOB (A),'C'
//S1       EXEC PGM=REXX
//SYSIN    DD *
say 1/0
/*
//S2       EXEC PGM=IEFBR14
//S3       EXEC PGM=IEFBR14,COND=EVEN
//S4       EXEC PGM=IEFBR14,COND=ONLY
//
"""
    r = client.post("/api/jcl/submit", json={"jcl": jcl}).json()
    assert [s["status"] for s in r["steps"]] == ["ABEND", "FLUSHED", "OK", "OK"]
    assert r["abends"][0]["code"] == "S0C9" and r["abends"][0]["step"] == "S1"
    ok = client.post("/api/jcl/submit", json={"jcl": jcl.replace("say 1/0", "say 1")}).json()
    assert [s["status"] for s in ok["steps"]] == ["OK", "OK", "OK", "BYPASSED"]


def test_jcl_invalid_cond_is_a_syntax_error():
    r = client.post("/api/jcl/submit", json={"jcl": "//J JOB (A)\n//S EXEC PGM=IEFBR14,COND=(4,XX)\n//\n"}).json()
    assert r["status"] == "JCL ERROR" and any(e["kind"] == "INVALID_VALUE" for e in r["errors"])


def test_jcl_missing_dd_detected_and_not_auto_patched():
    r = client.post("/api/jcl/submit", json={"jcl": preset("jcl", "Missing SYSIN")}).json()
    e = next(e for e in r["errors"] if e["kind"] == "MISSING_DD")
    assert e["data"]["dd"] == "SYSIN" and r["rc"] == 12


def test_jcl_runs_every_language_via_pgm():
    body = {"HLASM": "         LA R1,3\n         SVC 1\n         SVC 3", "COBOL": preset("cobol", "Payroll"),
            "PLI": preset("pli", "Sum"), "REXX": "say 'r'", "CLIST": "WRITE c", "CC": "int main() { printf(\"c\"); return 0; }"}
    for pgm, src in body.items():
        r = client.post("/api/jcl/submit", json={"jcl": f"//J JOB (A)\n//S EXEC PGM={pgm}\n//SYSIN DD *\n{src}\n/*\n//\n"}).json()
        assert r["status"] == "COMPLETED" and r["steps"][0]["output"], (pgm, r["log"])


def test_jcl_abend_in_cobol_step_is_repaired():
    jcl = f"//J JOB (A)\n//S EXEC PGM=COBOL\n//SYSIN DD *\n{preset('cobol', 'S0C7')}/*\n//\n"
    r = client.post("/api/jcl/submit", json={"jcl": jcl}).json()
    assert r["abends"][0]["code"] == "S0C7"
    rep = client.post("/api/repair", json={"dump_id": r["dump_id"]}).json()
    assert rep["verified"] and "VALUE 0" in rep["patched"]


# ---------------------------------------------------------------- explainer
def test_offline_line_by_line_explainer():
    r = client.post("/api/explain", json={"lang": "cobol", "source": preset("cobol", "S0C7")}).json()
    notes = {n["line"]: n["note"] for n in r["line_notes"]}
    assert r["mode"] == "offline" and "spaces" in notes[5] and "S0C9" not in notes[5]
    asm = client.post("/api/explain", json={"lang": "asm", "source": "MOV AX, 5\nDIV BX\n; hi"}).json()["line_notes"]
    assert "Copy 5 into AX" in asm[0]["note"] and "S0C9" in asm[1]["note"] and asm[2]["note"] == "Comment."


def test_offline_explain_with_dump_gives_root_cause_and_stack(jobs):
    r = run("c", preset("c", "recursion"))
    e = client.post("/api/explain", json={"lang": "c", "dump_id": r["dump_id"]}).json()
    assert "S878" in e["analysis"]["title"] and e["stack_trace"] and e["line_notes"]


# ---------------------------------------------------------------- two-mode design / removable Kiro Crew
def test_crew_disabled_by_default_everything_routes_offline(jobs):
    cfg = client.get("/api/config").json()
    assert cfg["crew_enabled"] is False and cfg["default_mode"] == "offline"
    r = run("cobol", preset("cobol", "S0C7"))
    rep = client.post("/api/repair", json={"dump_id": r["dump_id"], "mode": "crew"}).json()
    assert rep["mode"] == "offline" and rep["verified"] and "not available" in rep["note"]
    ex = client.post("/api/explain", json={"dump_id": r["dump_id"], "mode": "crew"}).json()
    assert ex["mode"] == "offline" and ex["analysis"]["title"]
    assert client.get(f"/api/crew/status/{r['dump_id']}").json() == {"enabled": False, "status": "disabled"}
    assert not (jobs / "patched").exists()  # nothing is spooled for the crew


def test_crew_flag_false_explicit(monkeypatch):
    monkeypatch.setenv("ENABLE_KIRO_CREW", "false")
    assert client.get("/api/config").json()["crew_enabled"] is False


def test_crew_enabled_but_adapter_deleted_still_boots(monkeypatch):
    monkeypatch.setenv("ENABLE_KIRO_CREW", "true")
    monkeypatch.setitem(sys.modules, "adapters.kiro_crew_adapter", None)  # import now raises ImportError
    assert client.get("/api/config").json()["crew_enabled"] is False
    r = run("c", preset("c", "NULL"))
    rep = client.post("/api/repair", json={"dump_id": r["dump_id"], "mode": "crew"}).json()
    assert rep["mode"] == "offline" and rep["verified"]


def test_app_does_not_import_adapter_at_startup():
    import subprocess
    code = "import sys; sys.path.insert(0, '.'); import app.main; print('adapters.kiro_crew_adapter' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
    assert out.stdout.strip() == "False", out.stderr


def test_crew_round_trip_via_jobs_patched(monkeypatch, jobs):
    monkeypatch.setenv("ENABLE_KIRO_CREW", "true")
    assert client.get("/api/config").json()["crew_enabled"] is True
    r = run("pli", preset("pli", "S0C7"))
    did = r["dump_id"]
    # 1. nothing from the crew yet: pending, and the dump is spooled in jobs/failed
    rep = client.post("/api/repair", json={"dump_id": did, "mode": "crew"}).json()
    assert rep["mode"] == "crew" and rep["pending"] and rep["verdict"] == "PENDING" and rep["patched"] is None
    assert (jobs / "failed" / f"{did}.json").exists() and (jobs / "failed" / f"{did}.crew").exists()
    assert client.get(f"/api/crew/status/{did}").json()["status"] == "pending"
    # 2. the crew drops a report and a patched file into jobs/patched
    from adapters.kiro_crew_adapter import simulate_crew
    simulate_crew(did)
    st = client.get(f"/api/crew/status/{did}").json()
    assert st["status"] == "ready" and st["verified"] and "Crash report" in st["report"]
    rep = client.post("/api/repair", json={"dump_id": did, "mode": "crew"}).json()
    assert rep["verified"] and rep["verdict"] == "VERIFIED" and "INIT(0)" in rep["patched"] and rep["diff"]
    ex = client.post("/api/explain", json={"dump_id": did, "mode": "crew"}).json()
    assert ex["mode"] == "crew" and ex["analysis"]["title"] == "KIRO CREW REPORT"
    # 3. a bad crew patch is reported as unverified, never trusted
    (jobs / "patched" / f"{did}.pli").write_text("X: PROCEDURE OPTIONS(MAIN);\n DCL T FIXED DEC(3);\n T = T + 1;\nEND X;\n")
    assert client.post("/api/repair", json={"dump_id": did, "mode": "crew"}).json()["verdict"] == "UNVERIFIED"
    # 4. offline mode keeps working while crew is enabled
    assert client.post("/api/repair", json={"dump_id": did}).json()["verified"]


def test_crew_status_rejects_traversal(monkeypatch):
    monkeypatch.setenv("ENABLE_KIRO_CREW", "true")
    assert client.get("/api/crew/status/..%2Fx").status_code == 404
