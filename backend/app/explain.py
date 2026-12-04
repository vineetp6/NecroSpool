"""Rule-based fault analysis (offline; no LLM call). Used by Offline mode and as the fallback everywhere."""
from __future__ import annotations


def _h(v: int) -> str:
    return f"{v:04X}h"


def _state_line(cpu: dict | None, lang: str | None) -> str:
    """One-line register/variable summary appropriate for the language."""
    cpu = cpu or {}
    regs, vs = cpu.get("regs") or {}, cpu.get("vars") or {}
    if lang == "hlasm" or "R0" in regs:
        return "Registers: " + " ".join(f"R{i}={regs.get(f'R{i}', 0)}" for i in range(0, 6)) + f" PSW CC={cpu.get('psw_cc', 0)}."
    if "AX" in regs:
        return (f"Registers: AX={_h(regs.get('AX', 0))} BX={_h(regs.get('BX', 0))} "
                f"CX={_h(regs.get('CX', 0))} DX={_h(regs.get('DX', 0))}.")
    if vs:
        return "Variables: " + ", ".join(f"{k}={v}" for k, v in list(vs.items())[:6]) + "."
    return ""


FIXES = {
    ("DATA_EXCEPTION", "cobol"): "Give every PIC 9 field a VALUE clause (or MOVE/INITIALIZE it) before arithmetic, and never MOVE alphanumeric data into a numeric field.",
    ("DATA_EXCEPTION", "pli"): "Give FIXED DECIMAL variables an INIT value before using them.",
    ("DATA_EXCEPTION", "rexx"): "Assign a number to the variable before arithmetic. An unset REXX symbol evaluates to its own name.",
    ("DATA_EXCEPTION", "clist"): "SET the &variable to a number before arithmetic, and check it with &DATATYPE if the source is user input.",
    ("INVALID_POINTER", "hlasm"): "Load a valid base register (LA/L) before using D(B) addressing. Storage below X'100' is protected.",
    ("DIVIDE_BY_ZERO", "cobol"): "Test the divisor (IF X = 0) or use ON SIZE ERROR before DIVIDE/COMPUTE.",
    ("DIVIDE_BY_ZERO", "hlasm"): "Test the divisor with LTR/BZ before DR/D.",
    ("DIVIDE_BY_ZERO", "pli"): "Test the divisor, or add ON ZERODIVIDE so the program can recover instead of abending.",
    ("SUBSCRIPT_RANGE", "pli"): "Keep subscripts within the declared bounds, or add ON SUBSCRIPTRANGE to handle the condition.",
    ("FILE_ERROR", "pli"): "Add ON ENDFILE(file) before reading, so end of file sets a flag instead of abending.",
    ("INVALID_POINTER", "c"): "Make sure a pointer is non-NULL and points at live storage before it is dereferenced. Never use a pointer after free(), and never return the address of a local.",
}


def explain(fault: dict, cpu: dict | None = None, jcl_errors: list | None = None, lang: str | None = None) -> dict:
    kind = fault.get("kind", "UNKNOWN")
    where = f"line {fault['line']} ({fault['instruction']})" if fault.get("line") and fault.get("instruction") else (
        f"line {fault['line']}" if fault.get("line") else "the job")
    state = _state_line(cpu, lang)
    title, lines, fix = kind, [fault.get("message", "")], ""
    abend = fault.get("abend", "")

    if kind == "DIVIDE_BY_ZERO":
        title = f"{abend} DIVIDE BY ZERO"
        lines = [f"The program stopped at {where} because the divisor was 0.", state]
        fix = "Compare the divisor with 0 and branch around the divide, or make sure it is loaded before the divide."
    elif kind == "DIVIDE_OVERFLOW":
        title = "S0C9 DIVIDE OVERFLOW"
        lines = [f"The quotient of {where} is too big for AL (byte DIV) or AX (word DIV).", state]
        fix = "Clear DX (XOR DX,DX) before an unsigned word DIV, or AH before a byte DIV. Use CWD/CBW before IDIV."
    elif kind == "STACK_OVERFLOW":
        title = f"{abend} STACK OVERFLOW"
        lines = [f"The stack ran out of room at {where}.", fault.get("message", ""),
                 "Usual causes: a recursive call with no base case, or a PUSH inside a loop with no matching POP."]
        fix = "Add a termination test before the recursive call, or POP what the loop PUSHes."
    elif kind == "STACK_UNDERFLOW":
        title = f"{abend} STACK UNDERFLOW"
        lines = [f"{where} removed a word from an empty stack.",
                 "There are more POP or RET instructions than PUSH or CALL instructions on this path."]
        fix = "Balance every PUSH with a POP, and make sure RET is only reached through CALL."
    elif kind == "BAD_RETURN":
        title = "S0C4 BAD RETURN ADDRESS"
        lines = [f"RET at {where} popped a value that is not an instruction address.",
                 "The stack was probably changed between CALL and RET (unbalanced PUSH/POP)."]
        fix = "Make sure the stack pointer is back to where CALL left it before RET."
    elif kind == "INFINITE_LOOP":
        title = "S322 RUNAWAY JOB (INFINITE LOOP)"
        trace = (cpu or {}).get("trace", [])
        recent = ", ".join(sorted({f"L{t['line']}" for t in trace[-8:]}))
        lines = [fault.get("message", ""), f"The last statements executed came from {recent or 'the loop at ' + where}.", state]
        fix = "Check that the variable tested by the loop condition is changed inside the loop body."
    elif kind == "DATA_EXCEPTION":
        title = f"{abend} DATA EXCEPTION"
        lines = [f"Arithmetic at {where} used data that is not a valid number.", fault.get("message", ""), state]
        fix = "Initialise the field before use and validate input before arithmetic."
    elif kind == "INVALID_POINTER":
        title = f"{abend} ADDRESSING EXCEPTION"
        lines = [f"{where} touched storage the program does not own.", fault.get("message", ""), state]
        fix = "Check the pointer or base register before using it."
    elif kind == "SUBSCRIPT_RANGE":
        title = f"{abend} SUBSCRIPT OUT OF RANGE"
        lines = [f"{where} used a table subscript outside the declared bounds.", fault.get("message", ""), state,
                 "Subscripts are 1-based in COBOL and PL/I: a table declared OCCURS 5 has valid subscripts 1 to 5."]
        fix = "Check the subscript against the OCCURS count before using it (a loop that runs one step too far is the usual cause)."
    elif kind == "HEAP_ERROR":
        title = f"{abend} HEAP FAULT"
        lines = [f"{where} corrupted the heap.", fault.get("message", ""), state]
        fix = "Free each malloc/calloc block exactly once, and set the pointer to NULL after free()."
    elif kind in ("FILE_ERROR", "OPEN_ERROR"):
        title = f"{abend} " + ("OPEN ERROR" if kind == "OPEN_ERROR" else "I/O ERROR")
        lines = [f"{where} could not use a file.", fault.get("message", "")]
        fix = "Check the DD statement name matches the program, the dataset exists, and OPEN/READ/WRITE use the right mode. Test FILE STATUS to handle errors without abending."
    elif kind == "DATASET_NOT_FOUND":
        title = "S013 DATA SET NOT FOUND"
        lines = [fault.get("message", ""), "The step could not allocate a dataset named on a DD statement."]
        fix = "Create the dataset earlier in the job (DISP=(NEW,PASS) or (NEW,CATLG)), or correct the DSN or GDG generation number."
    elif kind == "CONDITION":
        title = "U0100 UNHANDLED CONDITION"
        lines = [f"{where} raised a condition that no ON unit handled.", fault.get("message", "")]
        fix = "Add an ON unit for the condition, or fix the statement that raises it."
    elif kind == "SPECIFICATION":
        title = "S0C6 SPECIFICATION EXCEPTION"
        lines = [f"{where} used an operand that violates an architecture rule.", fault.get("message", "")]
        fix = "M and D (and MR/DR) need an even-numbered register pair: use R0, R2, R4 and so on."
    elif kind == "INVALID_INTERRUPT" or kind == "INVALID_SVC":
        title = "S0C1 OPERATION EXCEPTION"
        lines = [fault.get("message", "")]
        fix = "Use only the supported interrupt/SVC numbers."
    elif kind == "UNDEFINED":
        title = "U0016 UNDEFINED NAME"
        lines = [f"{where} refers to a name that was never defined.", fault.get("message", "")]
        fix = "Declare or SET the name before it is used, and check the spelling."
    elif kind in ("ASM_SYNTAX", "SYNTAX_ERROR"):
        title = "U0008 SYNTAX ERROR"
        lines = [fault.get("message", "")]
        fix = "Correct the statement on the reported source line."
    elif kind == "PROGRAM_NOT_FOUND":
        title = "S806 PROGRAM NOT FOUND"
        lines = [fault.get("message", ""), "Available programs: ASM86, HLASM, COBOL, PLI, REXX, CLIST, CC, IEFBR14."]
        fix = "Correct the PGM= value on the EXEC statement."
    elif kind == "JCL_SYNTAX":
        title = "JCL ERROR (RC=12, JOB NOT RUN)"
        lines = [f"The job card deck has {len(jcl_errors or [])} error(s); nothing was executed."]
        lines += [f"L{e['line']}: {e['code']} {e['message']}" for e in (jcl_errors or [])[:8]]
        fix = "Fix the statements listed above and resubmit."
    fix = FIXES.get((kind, lang), fix)
    return {"title": title, "lines": [x for x in lines if x], "fix": fix}
