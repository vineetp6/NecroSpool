"""Markdown post-mortem reports, shared by Offline mode and the Kiro Crew adapter."""
from __future__ import annotations

from .langs import LANGS


def _table(headers: list[str], rows: list[list]) -> list[str]:
    if not rows:
        return []
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    return out + ["| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in r) + " |" for r in rows] + [""]


def state_section(dump: dict) -> list[str]:
    st = dump.get("cpu") or dump.get("state") or {}
    out: list[str] = []
    regs = st.get("regs")
    if regs:
        out += ["**Registers**", ""] + _table(["Register", "Value"], [[k, f"{v:#06x} ({v})" if isinstance(v, int) else v] for k, v in regs.items()])
    if st.get("flags"):
        out += ["**Flags:** " + ", ".join(f"{k}={v}" for k, v in st["flags"].items()), ""]
    if "psw_cc" in st:
        out += [f"**PSW condition code:** {st['psw_cc']}", ""]
    if st.get("vars"):
        out += ["**Variables**", ""] + _table(["Name", "Value"], [[k, v] for k, v in st["vars"].items()])
    if st.get("stems"):
        out += ["**Stems**", ""] + _table(["Stem", "Default", "Members"], [[k, v["default"], v["members"]] for k, v in st["stems"].items()])
    heap = [m for m in st.get("memory", []) if str(m.get("name", "")).startswith("heap#")]
    if heap:
        out += ["**Heap blocks**", ""] + _table(["Block", "Address", "Cells", "State", "Contents"],
                                               [[m["name"], m["addr"], m["len"], m.get("note", ""), m["value"]] for m in heap])
    if st.get("handlers"):
        out += ["**Active ON units:** " + ", ".join(f"{k} (line {v})" for k, v in st["handlers"].items()), ""]
    return out


def build_report(dump: dict, analysis: dict, log: list[dict], diff: str, verification: dict, *,
                 provider: str = "offline", verdict: str = "", iterations: list[dict] | None = None) -> str:
    f = dump.get("fault", {})
    lang = dump.get("lang") or ("jcl" if dump.get("jcl") else "asm")
    L = [f"# Crash report {dump.get('id', '')}", "",
         f"**Job:** {dump.get('job')}  |  **Language:** {LANGS.get(lang, lang)}  |  **Provider:** {provider}  |  **Verdict:** {verdict or 'n/a'}", "",
         "## 1. Executive Summary", ""]
    L.append(f"The job abended with **{f.get('abend')}** ({f.get('kind')}) at line {f.get('line')}: {f.get('message')}")
    n_it = len(iterations or [])
    if verification.get("ok") and diff:
        L.append(f"The Crew patched it in {n_it or 1} iteration(s) and the simulator now runs it to RC={verification.get('rc', 0)}.")
    elif verification.get("ok"):
        L.append("The program already runs cleanly; no change was needed.")
    else:
        L.append("No verified fix was produced. A human needs to review the diagnosis below.")
    L += ["", "## 2. Abend & Register/Heap Analysis", "", f"**{analysis.get('title', '')}**", ""]
    L += [f"- {x}" for x in analysis.get("lines", [])]
    if analysis.get("fix"):
        L.append(f"- **Suggested fix:** {analysis['fix']}")
    L.append("")
    if f.get("instruction"):
        L += [f"Failing statement (line {f.get('line')}): `{f['instruction']}`", ""]
    L += state_section(dump)
    if dump.get("stack_trace"):
        L += ["**Stack trace (innermost first)**", ""] + [f"{i}. `{fr.get('name')}` called at line {fr.get('line')}" for i, fr in enumerate(dump["stack_trace"])] + [""]
    L += ["## 3. Step-by-Step Patch Log", ""]
    if iterations:
        for it in iterations:
            L += [f"### Iteration {it['iteration']}", f"- Diagnosis: {it['diagnosis']}"]
            L += [f"- Plan step {i}: {p}" for i, p in enumerate(it["plan"], 1)]
            L += [f"- Applied: {a}" for a in it["applied"]]
            v = it.get("verification")
            L += [f"- Verification: {'PASS' if v and v['ok'] else 'FAIL'}" + (f" ({v['summary']})" if v else ""), ""]
    else:
        L += [f"- [{e['agent']}] {e['level']}: {e['msg']}" for e in log] + [""]
    L += ["## 4. Unified Diff", "", "```diff", diff or "(no changes)", "```", "", "## 5. Verification Output", "",
          f"Result: **{'PASS' if verification.get('ok') else 'FAIL'}**  RC={verification.get('rc', 'n/a')}", "", "```",
          (verification.get("output") or "(no output)").rstrip(), "```", ""]
    return "\n".join(L)
