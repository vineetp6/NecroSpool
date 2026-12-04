# Requirements: two-mode repair, Kiro Crew loop, sharing and gallery

## Introduction

Every explain and repair action works offline. Kiro Crew is an optional second mode that spools dumps to files and picks up a report and patch from another agent. Dumps can be shared by link, and a gallery teaches with curated failures.

## Requirements

### R1. Two modes
1. THE SYSTEM SHALL default to Offline mode, which needs no keys or network.
2. WHERE `ENABLE_KIRO_CREW=true` and the adapter imports cleanly, THE SYSTEM SHALL offer Crew mode and report `crew_enabled: true` from `/api/config`.
3. IF Crew is disabled, deleted or broken, THEN THE SYSTEM SHALL route explain and repair to Offline mode with a note, hide the mode toggle, and create no spool files.
4. THE SYSTEM SHALL NOT import the adapter at startup.

### R2. Offline repair
1. THE SYSTEM SHALL produce a unified diff for common bugs (S0C7 initialisation, divide-by-zero guards, loop counters, JCL syntax, subscript bounds, heap double free and use after free).
2. THE SYSTEM SHALL mark a patch VERIFIED only after re-running it in the simulator, and say NOT REPAIRED when no safe patch exists.
3. THE SYSTEM SHALL return a markdown report with Executive Summary, Abend & Register/Heap Analysis, Step-by-Step Patch Log, Unified Diff and Verification Output.

### R3. Crew loop
1. WHEN Crew mode is requested, THE SYSTEM SHALL write `jobs/failed/<id>.crew` and return PENDING until output appears.
2. THE CREW LOOP SHALL ingest the dump, diagnose, build a multi-step plan, apply it, verify it in the simulator and retry, up to 3 iterations.
3. THE CREW LOOP SHALL write `jobs/patched/<id>.<ext>` and `jobs/patched/<id>_report.md`.
4. WHEN the adapter polls, THE SYSTEM SHALL re-verify the patch itself and never trust the Crew's claim.
5. WHERE `NECROSPOOL_URL` is set, THE CREW LOOP SHALL verify through the HTTP API and fall back to in-process if it is unreachable.

### R4. Kiro automation
1. THE PROJECT SHALL provide steering with the Crew diagnostic rules, abend taxonomy and verification checklist.
2. THE PROJECT SHALL provide hooks: SessionStart and PostFileCreate run the Crew watcher, and Stop blocks the turn while a Crew-requested job still fails, at most 3 times per dump.
3. WHEN Crew is not in use or the adapter is missing, THE HOOK SCRIPTS SHALL print nothing and exit 0.

### R5. Shareable dumps
1. WHEN the user presses SHARE DUMP, THE SYSTEM SHALL return a URL-safe token plus `.json` and `.md` bundles containing language, source, fault, state, output, stack trace and last statements.
2. WHEN a link is opened, THE SYSTEM SHALL load the language and source, re-run it and report whether the same fault was reproduced.
3. IF a token is malformed, foreign, oversized or a decompression bomb, THEN THE SYSTEM SHALL reject it with HTTP 422.
4. THE SYSTEM SHALL NOT write dump files or change the catalog when building a share bundle.

### R6. Haunted Job gallery
1. THE SYSTEM SHALL list curated failures with title, language, difficulty, learning objective and a hint.
2. THE SYSTEM SHALL keep the expected outcome server-side and not return it from `/api/gallery`.
3. WHEN the user presses LOAD IN CRT, THE SYSTEM SHALL load the language, source and any seed datasets.
