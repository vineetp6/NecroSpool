import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("NECROSPOOL_JOBS_DIR", str(tmp_path))
    return tmp_path


from fastapi.testclient import TestClient  # noqa: E402

from app.cpu import CPU, assemble  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def run(src, **kw):
    cpu = CPU(assemble(src), **kw)
    cpu.run()
    return cpu


def test_arithmetic_and_flags():
    c = run("MOV AX, 0FFFFh\nADD AX, 1\nHLT")
    assert c.regs["AX"] == 0 and c.flags["CF"] == 1 and c.flags["ZF"] == 1
    c = run("MOV AL, 7Fh\nINC AL\nHLT")
    assert c.getreg("AL") == 0x80 and c.flags["OF"] == 1


def test_loop_and_output():
    c = run("""
        MOV CX, 3
        MOV AX, 0
    top: ADD AX, CX
        LOOP top
        MOV DX, OFFSET msg
        MOV AH, 9
        INT 21h
        HLT
    msg DB 'hi$'
    """)
    assert c.regs["AX"] & 0xFF == 6 or c.status == "halted"
    assert c.snapshot()["output"] == "hi"


def test_div_mul_stack():
    c = run("MOV AX, 100\nMOV BL, 7\nDIV BL\nPUSH AX\nPOP CX\nHLT")
    assert c.getreg("AL") == 14 and c.getreg("AH") == 2 and c.regs["CX"] == (2 << 8 | 14)
    c = run("MOV AX, 300\nMOV BX, 3\nMUL BX\nHLT")
    assert c.regs["AX"] == 900


def test_divide_by_zero():
    c = run("MOV AX, 5\nMOV BX, 0\nDIV BX\nHLT")
    assert c.fault["kind"] == "DIVIDE_BY_ZERO" and c.fault["line"] == 3


def test_stack_overflow():
    c = run("f: CALL f")
    assert c.fault["kind"] == "STACK_OVERFLOW"


def test_stack_underflow():
    assert run("POP AX").fault["kind"] == "STACK_UNDERFLOW"


def test_infinite_loop_detected_fast():
    c = run("t: JMP t")
    assert c.fault["kind"] == "INFINITE_LOOP" and c.steps < 10


def test_infinite_loop_budget():
    c = run("MOV AX, 0\nt: INC AX\nJMP t", max_steps=500)
    assert c.fault["kind"] == "INFINITE_LOOP" and "budget" in c.fault["message"]


GOOD_JCL = """//GOODJOB  JOB (ACCT),'OK',CLASS=A
//STEP1    EXEC PGM=ASM86
//SYSIN    DD *
        MOV DX, OFFSET m
        MOV AH, 9
        INT 21h
        HLT
m DB 'ALIVE$'
/*
//
"""


def test_jcl_ok_no_dump(jobs):
    r = client.post("/api/jcl/submit", json={"jcl": GOOD_JCL}).json()
    assert r["status"] == "COMPLETED" and r["steps"][0]["output"] == "ALIVE"
    assert not list((jobs / "failed").glob("*.json"))


BAD_JCL = """//NECROJOB1 JOB (ACCT),'X',CLASS=AB
//STEP1    EXEC PGN=ASM86
//SYSIN    DD *
        HLT
/*
//
"""


def test_jcl_syntax_errors_dump_and_repair(jobs):
    r = client.post("/api/jcl/submit", json={"jcl": BAD_JCL}).json()
    kinds = {e["kind"] for e in r["errors"]}
    assert {"NAME_TOO_LONG", "INVALID_VALUE", "INVALID_KEYWORD"} <= kinds
    assert r["status"] == "JCL ERROR" and r["rc"] == 12
    files = list((jobs / "failed").glob("*.json"))
    assert len(files) == 1
    rep = client.post("/api/repair", json={"dump_id": r["dump_id"]}).json()
    assert rep["verified"] and "PGM=ASM86" in rep["patched"]


ABEND_JCL = """//ABENDJOB JOB (ACCT),'X'
//STEP1    EXEC PGM=ASM86
//SYSIN    DD *
        MOV AX, 10
        MOV BX, 0
        DIV BX
        HLT
/*
//STEP2    EXEC PGM=IEFBR14
//
"""


def test_jcl_abend_dump_and_repair(jobs):
    r = client.post("/api/jcl/submit", json={"jcl": ABEND_JCL}).json()
    assert r["status"] == "ABEND" and r["steps"][0]["abend"] == "S0C9"
    assert r["steps"][1]["status"] == "FLUSHED"
    assert r["dump_id"] and (jobs / "failed" / f"{r['dump_id']}.json").exists()
    rep = client.post("/api/repair", json={"dump_id": r["dump_id"]}).json()
    assert rep["verified"] and "AUTOFIX" in rep["patched"]


def test_asm_session_step_fault_and_asm_repair(jobs):
    src = "MOV AX, 1\nMOV BX, 0\nDIV BX\nHLT"
    r = client.post("/api/asm/load", json={"source": src}).json()
    sid = r["session"]
    s = client.post(f"/api/asm/{sid}/step", json={"count": 1}).json()
    assert s["state"]["regs"]["AX"] == 1 and s["state"]["ip"] == 1
    s = client.post(f"/api/asm/{sid}/run").json()
    assert s["state"]["fault"]["kind"] == "DIVIDE_BY_ZERO" and s["dump_id"]
    rep = client.post("/api/repair", json={"dump_id": s["dump_id"]}).json()
    assert rep["verified"] and rep["target"] == "asm"


def test_loop_repair():
    src = "MOV CX, 0\nMOV AX, 0\ntop: ADD AX, 2\nCMP CX, 5\nJL top\nHLT"
    r = client.post("/api/asm/load", json={"source": src}).json()
    s = client.post(f"/api/asm/{r['session']}/run").json()
    assert s["state"]["fault"]["kind"] == "INFINITE_LOOP"
    rep = client.post("/api/repair", json={"dump_id": s["dump_id"]}).json()
    assert rep["verified"], rep["log"]


def test_asm_syntax_error_reported():
    r = client.post("/api/asm/load", json={"source": "MOV AX"}).json()
    assert r["ok"] is False and r["error"]["line"] == 1


def test_dump_id_traversal_rejected():
    assert client.get("/api/dumps/..%2F..%2Fsecret").status_code == 404
    assert client.post("/api/repair", json={"dump_id": "../x"}).status_code == 404
