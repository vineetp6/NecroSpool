"""Mode A: Offline / deterministic provider. No API keys, no network, no LLM."""
from __future__ import annotations

import re

from . import repair_engine
from .explain import explain
from .providers import RepairProvider

RULES = {
    "asm": [
        (r"\bMOV\s+(.+?)\s*,\s*([^;]+)", r"Copy \2 into \1."),
        (r"\b(ADD|ADC)\s+(.+?)\s*,\s*([^;]+)", r"\2 = \2 + \3. Sets carry, zero and sign flags."),
        (r"\b(SUB|SBB)\s+(.+?)\s*,\s*([^;]+)", r"\2 = \2 - \3. Sets carry, zero and sign flags."),
        (r"\bCMP\s+(.+?)\s*,\s*([^;]+)", r"Compare \1 with \2 (subtract without storing). Sets the flags for the next Jcc."),
        (r"\bJMP\s+(\w+)", r"Jump to \1."),
        (r"\bLOOP\s+(\w+)", r"Decrement CX and jump to \1 while CX is not 0."),
        (r"\bJ[A-Z]+\s+(\w+)", r"Conditional jump to \1, decided by the flags."),
        (r"\bI?DIV\s+([^;]+)", r"Divide AX (or DX:AX) by \1. A divisor of 0 abends S0C9."),
        (r"\b(MUL|IMUL)\s+([^;]+)", r"Multiply AL/AX by \2."),
        (r"\b(INC|DEC)\s+([^;]+)", r"\1 \2 by one."),
        (r"\bPUSH\s+([^;]+)", r"Push \1 on the stack (SP decreases by 2)."),
        (r"\bPOP\s+([^;]+)", r"Pop the top of the stack into \1."),
        (r"\bCALL\s+(\w+)", r"Push the return address and jump to \1."),
        (r"\bRET\b", r"Pop the return address and jump to it."),
        (r"\bINT\s+(\w+)", r"Software interrupt \1 (21h with AH=09 prints, AH=4Ch exits)."),
        (r"\bHLT\b", r"Stop the program."),
        (r"\b(DB|DW)\b", r"Define data in memory."),
    ],
    "hlasm": [
        (r"\bLA\s+R?(\d+)\s*,\s*(\S+)", r"Load the address/value \2 into R\1."),
        (r"\b(LR|LTR)\s+R?(\d+)\s*,\s*R?(\d+)", r"Copy R\3 into R\2 (LTR also sets the condition code)."),
        (r"\bL\s+R?(\d+)\s*,\s*(\S+)", r"Load the fullword at \2 into R\1."),
        (r"\bST\s+R?(\d+)\s*,\s*(\S+)", r"Store R\1 into the fullword at \2."),
        (r"\b(AR?|SR?)\s+R?(\d+)\s*,\s*(\S+)", r"Add or subtract \3 with R\2 and set the condition code (0 zero, 1 negative, 2 positive, 3 overflow)."),
        (r"\bCR?\s+R?(\d+)\s*,\s*(\S+)", r"Compare R\1 with \2 and set the condition code."),
        (r"\b(DR?)\s+R?(\d+)\s*,\s*(\S+)", r"Divide the R\2:R\2+1 pair by \3. Divisor 0 abends S0C9; R\2 must be even (S0C6)."),
        (r"\b(MR?)\s+R?(\d+)\s*,\s*(\S+)", r"Multiply into the even/odd pair starting at R\2."),
        (r"\bBCT\s+R?(\d+)\s*,\s*(\w+)", r"Subtract 1 from R\1 and branch to \2 if the result is not 0."),
        (r"\bBR\s+R?(\d+)", r"Branch to the address in R\1 (R14 = return)."),
        (r"\bBAL\s+R?(\d+)\s*,\s*(\w+)", r"Call \2, saving the return address in R\1."),
        (r"\bMVC\s+(\S+)\s*,\s*(\S+)", r"Move characters from \2 to \1 byte by byte, left to right (the length is in parentheses)."),
        (r"\bCLC\s+(\S+)\s*,\s*(\S+)", r"Compare the bytes at \1 with \2 in EBCDIC order and set the condition code (0 equal, 1 low, 2 high)."),
        (r"\b(MVI|CLI)\s+(\S+)\s*,\s*(\S+)", r"\1 works on one byte at \2 using the immediate value \3."),
        (r"\bB(?:[A-Z]{0,2})\s+(\w+)", r"Branch to \1 (conditional forms test the PSW condition code)."),
        (r"\bSVC\s+(\d+)", r"Supervisor call \1 (1 prints R1, 2 prints R0 bytes at R1, 3 exits)."),
        (r"\b(STM|LM)\b", r"Save or restore a range of registers."),
        (r"\b(PUSH|POP)\b", r"Simulator stack operation."),
        (r"\b(DC|DS)\b", r"Define or reserve storage."),
        (r"\b(START|CSECT|USING|END)\b", r"Assembler directive."),
    ],
    "jcl": [
        (r"^//\S*\s+JOB\b", "Start of the job. Its name is the first field."),
        (r"\bEXEC\b.*COND=", "Run a program. COND= bypasses the step when a previous return code matches the test."),
        (r"\bEXEC\b.*PGM=(\w+)", r"Run program \1."),
        (r"\bDD\s+\*", "In-stream data follows, up to /* or the next // statement."),
        (r"^//\s+IF\b(.*)", r"Start of a conditional block. The steps inside run only if\1 is true."),
        (r"^//\s+ELSE\b", "Steps below run when the IF condition was false."),
        (r"^//\s+ENDIF\b", "End of the IF/THEN/ELSE block."),
        (r"^//\S*\s+PROC\b", "Start of an inline PROC definition. Symbolic parameters (&NAME) take their defaults from here."),
        (r"^//\S*\s+PEND\b", "End of the PROC definition."),
        (r"\bEXEC\s+(?:PROC=)?(\w+)\s*(?:,|$)", r"Call PROC \1. Overrides such as //STEP.SYSIN DD * target a step inside the PROC."),
        (r"DSN=[\w.]+\(\+\d+\)", "A new generation of a GDG. It is cataloged only if the whole job ends without an abend."),
        (r"DSN=[\w.]+\((?:0|-\d+)\)", "An existing generation of a GDG: (0) is the latest, (-1) the one before."),
        (r"DISP=\((NEW|OLD|SHR|MOD),?(\w*)", r"Dataset status \1, disposition after the step: \2 (PASS hands it to a later step, CATLG catalogs it, DELETE removes it)."),
        (r"\bDD\s+SYSOUT", "Send output to the spool."),
        (r"\bDD\b", "Data definition: connects a name the program uses to a data set."),
        (r"^/\*", "End of in-stream data."),
        (r"^//\s*$", "End of job."),
    ],
    "cobol": [
        (r"^\s*\d+\s+(\S+)\s+PIC\s+(\S+?)(?:\s+VALUE\s+(.+?))?\.?\s*$", r"Declare \1 with picture \2 (initial value: \3). No VALUE means numeric fields start as spaces."),
        (r"\bSELECT\s+(\S+)\s+ASSIGN\s+(?:TO\s+)?(\S+)", r"Connect file \1 to the DD name \2."),
        (r"^\s*FD\s+(\S+)", r"Describe the record layout of file \1."),
        (r"\bOPEN\s+(INPUT|OUTPUT|EXTEND)\s+(.+?)\.?$", r"Open \2 for \1. A missing DD or dataset abends S013 unless FILE STATUS is set."),
        (r"\bREAD\s+(\S+)", r"Read the next record of \1. AT END runs when there are no more records."),
        (r"^\s*(?:NOT\s+)?AT\s+END\b", "Runs when the READ reached (or did not reach) end of file."),
        (r"\bWRITE\s+(\S+)", r"Append record \1 to its output file."),
        (r"\bCLOSE\s+(.+?)\.?$", r"Close \1."),
        (r"\bOCCURS\s+(\d+)", r"A table of \1 elements. Subscripts run from 1 to \1; anything else abends S0C4."),
        (r"\bMOVE\s+(.+?)\s+TO\s+(.+?)\.?$", r"Copy \1 into \2."),
        (r"\bADD\s+(.+?)\s+TO\s+(.+?)\.?$", r"\2 = \2 + \1."),
        (r"\bSUBTRACT\s+(.+?)\s+FROM\s+(.+?)\.?$", r"\2 = \2 - \1."),
        (r"\bMULTIPLY\s+(.+?)\s+BY\s+(.+?)\.?$", r"\2 = \2 * \1."),
        (r"\bDIVIDE\s+(.+?)\s+(?:INTO|BY)\s+(.+?)\.?$", r"Divide using \1 and \2. A zero divisor abends S0C9."),
        (r"\bCOMPUTE\s+(\S+)\s*=\s*(.+?)\.?$", r"\1 = \2. A zero divisor abends S0C9."),
        (r"\bDISPLAY\s+(.+?)\.?$", r"Write \1 to SYSOUT."),
        (r"\bPERFORM\s+UNTIL\s+(.+)", r"Repeat the block until \1 is true. The loop body must change something in that test."),
        (r"\bPERFORM\s+VARYING\s+(\S+)", r"Counted loop driven by \1."),
        (r"\bPERFORM\s+(\S+)", r"Run paragraph or block \1."),
        (r"\bEND-(IF|PERFORM)\b", "End of the block."),
        (r"^\s*IF\s+(.+)", r"Test whether \1."),
        (r"\bELSE\b", "Alternative branch."),
        (r"\bSTOP RUN|GOBACK", "End the program."),
        (r"\b(IDENTIFICATION|DATA|PROCEDURE) DIVISION|SECTION|PROGRAM-ID", "Structure header."),
    ],
    "pli": [
        (r"\b(?:DCL|DECLARE)\s+(\w+)\s+(.*)", r"Declare \1 as \2. FIXED DECIMAL without INIT holds invalid data (S0C7 on use)."),
        (r"\bDO\s+WHILE\s*(.+)", r"Loop while \1 is true."),
        (r"\bDO\s+(\w+)\s*=\s*(.+)", r"Counted loop: \1 = \2."),
        (r"\bPROCEDURE\b", "Start of a procedure."),
        (r"^\s*END\b", "End of a DO group or procedure."),
        (r"^\s*ON\s+(\w+)", r"Establish an ON unit for the \1 condition. When it is raised this handler runs instead of an abend."),
        (r"^\s*SIGNAL\s+(\w+)", r"Raise the \1 condition on purpose."),
        (r"^\s*(?:OPEN|READ|WRITE|CLOSE)\s+FILE\((\w+)\)", r"File operation on \1. READ at end of file raises ENDFILE."),
        (r"\bIF\s+(.+?)\s+THEN", r"Test whether \1."),
        (r"\bPUT\b.*LIST", "Write the listed values to SYSPRINT."),
        (r"\bCALL\s+(\w+)", r"Call procedure \1."),
        (r"^\s*(\w+)\s*=\s*(.+);", r"Assign \2 to \1. Dividing by 0 abends S0C9."),
    ],
    "rexx": [
        (r"^\s*say\b\s*(.*)", r"Write \1 to the terminal."),
        (r"\bdo\s+while\s+(.+)", r"Loop while \1 is true."),
        (r"\bdo\s+(\w+)\s*=\s*(.+)", r"Counted loop: \1 = \2."),
        (r"^\s*end\b", "End of a DO block."),
        (r"^\s*if\b(.+?)\bthen", r"Test whether\1."),
        (r"^\s*drop\b\s*(.*)", r"Unset \1. Dropping a stem (name.) removes all its members."),
        (r"^\s*(\w+)\.\s*=\s*(.+)", r"Set the default value of every member of stem \1. to \2."),
        (r"^\s*(\w+\.\w+)\s*=\s*(.+)", r"Assign \2 to the compound variable \1. The tail after the dot is resolved from variables first."),
        (r"^\s*parse\b\s*(.*)", r"Split a string into variables: \1."),
        (r"^\s*call\s+(\w+)", r"Call routine \1."),
        (r"^\s*(return|exit)\b", "Leave the routine or the exec."),
        (r"^\s*(\w+)\s*=\s*(.+)", r"Assign \2 to \1. An unset variable evaluates to its own name."),
    ],
    "clist": [
        (r"^\s*SET\s+&(\w+)\s*=\s*(.+)", r"Set &\1 to \2."),
        (r"^\s*WRITE(NR)?\s+(.*)", r"Write \2 to the terminal."),
        (r"\bDO\s+WHILE\s+(.+)", r"Loop while \1 is true."),
        (r"\bDO\s+&(\w+)\s*=\s*(.+)", r"Counted loop on &\1."),
        (r"^\s*END\b", "End of a DO block."),
        (r"^\s*IF\b(.+?)\bTHEN", r"Test whether\1."),
        (r"^\s*EXIT\b", "End the CLIST."),
        (r"^\s*PROC\b", "Declare the CLIST parameters."),
    ],
    "c": [
        (r"^\s*(?:int|char|long|short|float|double)\s+\*+\s*(\w+)", r"Declare pointer \1. A NULL or dangling pointer abends S0C4 when used."),
        (r"^\s*(?:int|char|long|short|float|double)\s+(\w+)\s*\[(\d*)\]", r"Declare array \1 (\2 elements)."),
        (r"^\s*(?:int|char|long|short|float|double|void)\s+(\w+)\s*\(.*\)\s*\{?\s*$", r"Define function \1."),
        (r"^\s*(?:int|char|long|short|float|double)\s+(\w+)", r"Declare variable \1."),
        (r"^\s*(?:typedef\s+)?struct\b[^;(]*$", "Define a struct type. Each member takes one memory cell here."),
        (r"\bmalloc\s*\(|\bcalloc\s*\(", "Allocate a heap block. Every block must be freed exactly once or it is reported as a leak."),
        (r"\bfree\s*\(", "Release a heap block. Using it afterwards, or freeing it twice, abends S0C4."),
        (r"\bf(?:open|close|puts|printf|gets)\s*\(", "Stdio call on a virtual dataset (the file name is the DD name)."),
        (r"\w+\s*->\s*\w+", "Member access through a pointer. A NULL or freed pointer abends S0C4."),
        (r"^\s*while\s*\((.+)\)", r"Loop while \1 is true."),
        (r"^\s*for\s*\((.+)\)", r"Loop: \1."),
        (r"^\s*if\s*\((.+)\)", r"Test whether \1."),
        (r"^\s*return\b(.*);", r"Return\1 to the caller."),
        (r"^\s*printf\b", "Write formatted text to stdout."),
        (r"^\s*\*\s*\w+\s*=", "Store through a pointer. Faults with S0C4 if the pointer is NULL or invalid."),
        (r"^\s*\w+\s*(?:\[.*\])?\s*[-+*/%]?=", "Assignment. Division by 0 abends S0C9."),
    ],
}
COMMENT = {"asm": r"^\s*;", "hlasm": r"^\*", "jcl": r"^//\*", "cobol": r"^\s*\*", "pli": r"^\s*/\*", "rexx": r"^\s*/\*",
           "clist": r"^\s*/\*", "c": r"^\s*(//|/\*)"}


def explain_source(lang: str, source: str) -> list[dict]:
    """Line-by-line plain-English notes. Deterministic, regex-driven."""
    out = []
    for n, raw in enumerate(source.splitlines(), 1):
        if not raw.strip():
            continue
        if re.match(COMMENT.get(lang, r"^$"), raw):
            out.append({"line": n, "text": raw, "note": "Comment."})
            continue
        note = None
        for pat, tpl in RULES.get(lang, []):
            m = re.search(pat, raw, re.I)
            if m:
                note = re.sub(r"\s+", " ", m.expand(tpl)).strip()
                break
        out.append({"line": n, "text": raw, "note": note or "No rule for this statement."})
    return out


def dump_lang(dump: dict) -> str:
    return dump.get("lang") or ("jcl" if dump.get("jcl") else "asm")


class OfflineProvider(RepairProvider):
    name = "offline"

    def explain(self, dump: dict) -> dict:
        lang = dump_lang(dump)
        state = dump.get("cpu") or dump.get("state")
        src = dump.get("jcl") if lang == "jcl" else dump.get("source", "")
        return {"mode": "offline", "provider": "offline",
                "analysis": explain(dump["fault"], state, dump.get("jcl_errors"), lang),
                "stack_trace": dump.get("stack_trace", []), "line_notes": explain_source(lang, src or "")}

    def repair(self, dump: dict) -> dict:
        res = repair_engine.repair_dump(dump)
        res.update(mode="offline", provider="offline", pending=False)
        return res
