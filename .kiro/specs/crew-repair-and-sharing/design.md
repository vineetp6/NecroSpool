# Design: two-mode repair, Crew loop, sharing, gallery

## Provider seam

```mermaid
flowchart LR
  UI --> API[/api/explain, /api/repair, /api/crew/status/]
  API --> GP[providers.get_provider mode]
  GP -->|offline or fallback| OFF[OfflineProvider]
  GP -->|ENABLE_KIRO_CREW + importable| CREW[KiroCrewProvider]
  OFF --> RE[repair_engine + patchers + reports]
  CREW --> FS[(jobs/failed, jobs/patched)]
  AGENT[Crew agent / watcher] --> FS
  CREW --> RE
```

`providers.py` defines `RepairProvider` (`explain`, `repair`, `poll`). `load_crew()` imports `adapters.kiro_crew_adapter` lazily inside a try/except and returns `None` on any failure. `get_provider("crew")` falls back to `OfflineProvider` with a note.

## Crew adapter

- `KiroCrewProvider.submit()` guarantees `<id>.json` exists and writes `<id>.crew` once. With `CREW_AUTORUN=true` it also starts the loop in a thread.
- `CrewAgent.run()`:
  1. `diagnose` returns one of: JCL errors, a step abend (with the failing step's source and state), a program fault, or nothing.
  2. `plan` turns that into ordered `(description, function)` pairs. JCL fixes that insert lines run last so earlier line numbers stay valid.
  3. Each function patches the text and returns a note, or no change.
  4. `Simulator.run` verifies. A new fault starts the next iteration. The loop ends on success, on no change, or after `MAX_ITER` (3).
- `process()` writes the patch, the report (`reports.build_report`) and an `.attempts` counter.
- `poll()` re-runs the patched file with `repair_engine.verify`.

## Kiro files

- `.kiro/steering/crew-mainframe-ops.md` (`fileMatch` on `jobs/**`, the adapter and the hooks) is the playbook a Crew agent follows.
- `crew_watch.py` processes pending `.crew` markers (`--once` or `--watch`). `crew_stop_check.py` prints `{"decision":"block",...}` while verification fails and counts blocks in `<id>.stop_blocks`.
- Kiro file triggers only see agent-made changes, so app-written dumps are handled by SessionStart and the watcher.

## Share and gallery

- `share.build_bundle` runs the program with `persist=False`, so nothing is written. `encode` is `zlib` then URL-safe base64 without padding. `decode` bounds output with `decompressobj.decompress(data, MAX)` and validates version, language and size.
- The UI opens `#share=<token>`, posts it to `/api/share/open`, loads the bundle, re-runs and compares the fault kind and line.
- `gallery.py` holds entries plus `expect` blocks. `/api/gallery` strips `expect`.

## Testing strategy

`tests/test_advanced.py`: a three-iteration Crew run (JCL errors, S0C7, S0C9), the iteration cap, escalation, HTTP verification with a stub, Crew round trip, hooks as subprocesses (silent with no requests, block then pass, give up after 3, inert without the adapter), hook and steering file validity, share round trip and hostile tokens, and every gallery entry.
