---
inclusion: always
---

# NecroSpool: technology and conventions

## Stack

- Backend: Python 3.12, FastAPI, Pydantic, Uvicorn. Standard library only for the interpreters.
- Frontend: vanilla HTML, CSS and JavaScript in `frontend/`, served by FastAPI. No build step, no external fonts or CDNs.
- Tests: pytest with FastAPI's `TestClient`. No network in tests.

## Commands

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
.\.venv\Scripts\python -m pytest
```

Use the venv's `python -m`, not a bare `pip`. In `cmd`, `$env:X` does not work; use `set X=value`. Do not put `#` comments on a command line that users may paste into `cmd`.

## Conventions

- Keep each interpreter small and bounded. Shared machinery lives in `backend/app/langs/common.py`. Split big features into helper modules (`cobfile.py`, `plicond.py`, `cmem.py`, `cio.py`, `cparse.py`) instead of growing one file.
- Expressions are parsed into Python's AST and walked with a whitelist. Never use `eval` or `exec` on user input.
- Every fault has `{kind, abend, line, instruction, message}`. Add new kinds to `ABEND_CODES` in `cpu.py`, to `explain.py`, and to the table in `.kiro/steering/crew-mainframe-ops.md`.
- Dump ids and paths from the network are validated (`dumps.ID_RE`) before touching the filesystem. Decoding user tokens is size-capped.
- Verification runs use `persist=False`: no dump files and no catalog changes.
- The app must not import `backend/adapters/` at startup. Kiro Crew is reached only through `providers.get_provider()`.
- Frontend: build DOM with `textContent`/`createElement`; never put untrusted text in `innerHTML`.
- When editing text with quotes from PowerShell, prefer the editor tools over inline `-replace` strings.

## Testing rules

- Each language needs at least one passing program and one fault test.
- Every preset with `buggy: true` must fault, and every `fixable: true` preset must repair to VERIFIED. `tests/test_langs.py` enforces this.
- Every gallery entry has an `expect` block that `tests/test_advanced.py` checks.
