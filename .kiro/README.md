# .kiro

How Kiro is used in NecroSpool.

| Folder | What it holds |
|---|---|
| `specs/` | Requirements (EARS), design and task lists for the three feature areas: `language-simulators`, `jcl-batch-engine`, `crew-repair-and-sharing`. The specs describe the system as built; open tasks are marked `[ ]`. |
| `steering/` | `product.md`, `tech.md` and `structure.md` (always included), and `crew-mainframe-ops.md` (the Crew playbook, included when working on `jobs/`, the adapter or the hooks). |
| `hooks/` | `crew-session-start`, `crew-on-dump` and `crew-stop-verify` drive the Kiro Crew loop. `tests-on-save` runs pytest after backend edits. The `.py` files are the commands the hooks call. |

Hooks run `python` from the project root. The test hook needs `pytest`, `fastapi` and `httpx` importable by that Python (`pip install -r backend/requirements.txt`). The Crew hooks need only the standard library and do nothing unless Kiro Crew mode was requested.
