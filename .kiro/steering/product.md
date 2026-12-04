---
inclusion: always
---

# NecroSpool: product

NecroSpool is a retro, green-phosphor mainframe and 8086 lab. People run, break, explain and repair legacy programs without a mainframe, a license or API credits.

## Principles

- **Offline first.** Offline mode is the default and must work with no keys, no network and no LLM. Kiro Crew is optional and removable. Never make a feature depend on it.
- **Deterministic.** The same source gives the same trace, fault and dump every time. No randomness, no wall-clock behaviour in results.
- **Bounded.** Every interpreter has a step limit (S322) and a call-depth limit (S878). Bad input becomes a structured fault, never a server error.
- **Faults look like the real thing.** Use real abend codes (S0C7, S0C9, S0C4, S322, S878, S013, S001) and real causes, for example an uninitialised `PIC 9` field abends S0C7.
- **Verify every patch.** A patch is only "verified" after it is re-run in the simulator. Say so honestly when it is not.
- **Teach.** Messages explain the cause in plain English and point at a fix.

## Audience

Judges and learners. A demo must work in seconds from a clean checkout: pick a language, load a buggy preset, run, explain, auto-repair, apply, re-run.
