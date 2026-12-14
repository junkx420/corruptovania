# CLAUDE.md – Prime3AP (Metroid Prime 3: Corruption for Archipelago)

Fork of Randovania. Work happens on branch `archipelago`; never push to `upstream`. Machine-specific paths and the
local tool setup are in the `CLAUDE.md` of the parent project folder (not in any repo).

## Where things are
- `apworld/metroidprime3/` – the APWorld (options, logic, output) and the client (`client/`); patch tool in `patcher/`.
- `apworld/tools/` – converters, checks, release builder (`release/build_release.py`), live helpers (`live/`).
- `tools/prime3_patcher/` – C# MP3Randomizer and its tests; the single-file EXE is checked in under
  `randovania/data/gollop_mp3_patcher/` and must be rebuilt after source changes.
- `SPEC.md` – goal, architecture, rules (§3a) and decisions E1–E42. `STATUS.md` – open tasks; finished ones are in
  `docs/STATUS_ARCHIVE.md`. Both have very long table lines: read them with Grep/sed, edit them with scripts (CRLF).
- `docs/AP_*.md` – one document per topic or task (memory map, patch tool, client, DeathLink, …).

## Tests
- APWorld: in an Archipelago 0.6.8 checkout whose `worlds/metroidprime3` links to `apworld/metroidprime3`:
  `AP_TEST_WORLDS=metroidprime3 python -m pytest -q -n 8 worlds/metroidprime3/test test/general`
- Tools: `python -m pytest -q apworld/tools` (Randovania venv). Patcher: `dotnet test tools/prime3_patcher/MP3Randomizer.Tests`
- Static checks: `ruff check` and `pyright` on `apworld/` (CI job, see `.github/workflows/apworld-tests.yml`).
- Option fuzzing: Archipelago-fuzzer (`fuzz.py -g metroidprime3`) in a throwaway Archipelago worktree, never in the repo.

## Rules
- Code, comments, commits and project docs in English; talk to the user in German.
- Never commit ISOs, game files, builds or personal paths. Never modify the original ISOs or saves.
- New experimental options stay off by default and must leave seeds and patch files byte-identical when off.
- Push, releases and anything public only with the user's explicit approval. Live tests in PrimeHack only with the user
  as operator, one emulator at a time, disposable profiles that carry the user's full settings.
