"""Low-level JCL statement helpers shared by the parser, PROC expander and runner."""
from __future__ import annotations


def err(line, kind, code, message, **data):
    e = {"line": line, "kind": kind, "code": code, "message": message}
    if data:
        e["data"] = data
    return e


def split_field(s: str):
    """Split 'OPERANDS comment' honoring quotes and parentheses. Returns (operands, comment, ok)."""
    quote, depth = False, 0
    for i, ch in enumerate(s):
        if ch == "'":
            quote = not quote
        elif not quote and ch == "(":
            depth += 1
        elif not quote and ch == ")":
            depth -= 1
        elif ch.isspace() and not quote and depth == 0:
            return s[:i], s[i:].strip(), True
    return s, "", not quote and depth == 0


def params(operands: str):
    parts, cur, quote, depth = [], [], False, 0
    for ch in operands:
        if ch == "'":
            quote = not quote
        elif not quote and ch == "(":
            depth += 1
        elif not quote and ch == ")":
            depth -= 1
        if ch == "," and not quote and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    out = []
    for p in parts:
        if "=" in p and not p.startswith(("'", "(")):
            k, v = p.split("=", 1)
            out.append((k.upper(), v))
        else:
            out.append((None, p))
    return out
