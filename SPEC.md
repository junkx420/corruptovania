# SPEC – Metroid Prime 3 Archipelago (draft)

As of 2026-12-03 · Status: **E1–E37 decided**

## 1. Goal

Metroid Prime 3: Corruption as a playable Archipelago game (multiworld): items of MP3 end up in other worlds, items of other worlds in MP3, progress is synchronised live via an AP server.

Non-goal (for now): further development of Corruptovania as a standalone Randovania fork, macOS builds, Discord bot/server parts of Randovania.

## 2. Starting point (superficial survey)

| Area | Place | Use for AP |
|---|---|---|
| Logic database (regions, rooms, requirements, tricks) | `randovania/games/prime3/logic_database/*.json` | source for regions/locations/rules |
| Pickup database, item pool | `randovania/games/prime3/pickup_database`, `generator/` | source for the item list |
| Export/patch data | `randovania/games/prime3/exporter/` (`patch_data_factory.py`, `game_exporter.py`, `toolchain.py`) | creates the patch JSON for the patcher |
| ISO patcher (C#/.NET 8) | `tools/prime3_patcher/MP3Randomizer` | writes items into the game; needs AP placeholder items |
| Dolphin memory connection | `randovania/game_connection/connector/corruption_remote_connector.py` (152 lines), `executor/dolphin_executor.py` | basis for the AP client (read location checks, give items) |
| Licence | GPLv3 (`LICENSE`) | derived parts must stay GPLv3 |

Findings T01 (details `docs/AP_DEV_SETUP.md`): the patcher must be built as **win-x86** (`lzokay.dll` is 32-bit). No code checks game ID/hash. MP3Update/Deflicker hdiffs only work on NTSC-U. The exporter still uses the checked-in EXE.

Notes: Python ≥ 3.12. There is no Archipelago code at all in the repo. Last commit 2026-08-16. Upstream remote `origin` = Schwork-Corruption/corruptovania (no fork of our own set up).

## 3. Architecture (fixed by E1)

```
Archipelago (generator)                         Player PC
┌────────────────────────────┐                 ┌───────────────────────────────┐
│ apworld "metroidprime3"    │  .apmp3 patch   │ Patch tool                    │
│ - items.py / locations.py  │ ──────────────▶ │  patch JSON → MP3Randomizer   │
│ - regions/rules (generated │                 │  → patched ISO                │
│   from Corruptovania DB)   │                 │                               │
│ - options.py               │                 │ AP client (MP3Client)         │
└────────────────────────────┘                 │  Dolphin memory ⇄ AP server   │
              ▲                                │  (send checks, give items)    │
              │ converter script (once/CI)     └───────────────────────────────┘
   Corruptovania logic_database/*.json
```

Building blocks:
1. **DB converter**: reads Corruptovania JSON, creates AP regions, locations, rules (requirement trees → AP rule lambdas). Trick level as an AP option.
2. **APWorld**: items, locations, options, goal (Dark Samus/Phaaze), filler items, `fill_slot_data`.
3. **Patch path**: AP result → Corruptovania patch JSON → `MP3Randomizer`. Items of other worlds as a neutral "AP item" (model + text) in the game.
4. **Client**: read the world's flag block (location checks, E8), write items into the inventory via target/current reconciliation (E9, E11), check the seed ID (T18), optionally DeathLink.

## 3a. Working rules for workers

- Work happens on branch `archipelago`, remote `origin` = `junkx420/corruptovania`. `upstream` = original repo; never push there.
- Every worker commits only the files released to them and pushes at the end. Several workers share one working tree: commit only your own files, then `git pull --rebase --autostash origin archipelago`, then push. Never stash, reset or check out other workers' changes. Resolve conflicts in STATUS.md without changing other workers' rows.
- Never into the repo: ISOs, game files, Dolphin, personal paths, builds (`build/`, `venv/`).
- Project language is English: code, comments, log messages, tests, docs, SPEC/STATUS (E21). Workers talk to the user in German.
- The APWorld must not depend on Randovania at runtime. The converter creates self-contained Python data.

## 4. Features in order

| # | Feature | Depends on |
|---|---|---|
| F1 | Own fork + working dev environment (Corruptovania generates + exports a seed locally) | – |
| F2 | Document the memory mapping: inventory addresses, pickup/location flags, game state (ingame/menu) | F1 |
| F3 | DB converter Corruptovania → AP data structures | F1 |
| F4 | APWorld skeleton: items, locations, rules, goal; generates a solo seed without errors | F3 |
| F5 | Patch path: AP placement → patched ISO, items of other worlds as AP placeholders | F4 |
| F6 | AP client: send location checks | F2 |
| F7 | AP client: give received items into the game, resumption after restart | F6 |
| F8 | End-to-end test: 2-player multiworld (MP3 + any game) played through to the goal | F5, F7 |
| F9 | Extending options: starting location, starting items, trick level, Energy Cell goal (not in the MVP, see E3) | F8 |
| F10 | DeathLink, in-game messages via DOL hook (received items, warnings), own simple AP model + per-location texts (user wish, like 2s2h), release package + release repo of its own (E20) | F8 |

## 5. Open decisions

| ID | Question | Proposal | Status |
|---|---|---|---|
| E1 | Architecture | **Standalone APWorld**, logic converted from the Corruptovania DB, Corruptovania only as patcher | decided 2026-11-23 |
| E2 | Target platform/game version | **Dolphin only**, only the version the patcher supports today. T01: implicitly NTSC-U RM3E01. PAL RM3P01 works without MP3Update/Deflicker. Trilogy does not work. **PrimeHack** (Dolphin fork with mouse control) counts as a supported emulator, used for testing from T10 on | decided 2026-11-23 |
| E3 | MVP scope | **Item shuffle only, default starting location, fixed goal Dark Samus.** Starting location, trick level, DeathLink only in F9/F10 | decided 2026-11-23 |
| E4 | Repo hosting | **Fork `junkx420/corruptovania`, working branch `archipelago`** (default branch). `main` stays a mirror of upstream. The APWorld lives in the same repo under `apworld/metroidprime3/`, the converter under `apworld/tools/` | decided 2026-11-23 |
| E5 | Licence of the APWorld | **GPLv3** (logic data derived from Corruptovania) | decided 2026-11-24 |
| E7 | MVP region: PAL RM3P01 (available ISO, without MP3Update) or NTSC-U RM3E01 (patcher target version, ISO missing)? | **PAL RM3P01 for the MVP.** Add NTSC-U as soon as a dump is available (addresses of other regions from code, not checked live) | decided 2026-11-23 |
| E6 | Client basis | **AP `CommonClient` + `dolphin-memory-engine`**, addresses from docs/AP_MEMORY_MAP.md; the client lives in the APWorld (`apworld/metroidprime3/client/`) | decided 2026-11-24 |
| E8 | Location checks | Flag block of the world (1024 bytes in the heap): signature search after loading/world change, remember the address, check the signature on every query. No DOL hook in the MVP | accepted 2026-11-23 (F-01) |
| E9 | Item giving | Direct writing of amount/capacity to `PS + 0x54 + slot*0xC`, only when the player is ingame (CPlayer vtable) and `PowerBeam.capacity > 0` | accepted 2026-11-23 (F-01) |
| E10 | Remote items | All 99 locations give nothing locally (`item_type FF FF FF FF`, 0/0). Own items come from the server too, `items_handling = 0b111` | accepted 2026-11-23 (F-01) |
| E11 | Received items | No stored index. Target value per slot = starting items from `slot_data` + effect of all received items, **set absolutely, only raised, limited to `max_capacity` of the DOL table** (the save stores only as many bits per slot as the maximum needs; anything above is cut off). Exceptions (T19): Suit fixed to the valid value from `docs/AP_SLOT_LIMITS.md` (Suit amount 13 freezes the game); Energy Cells: amount = received − inserted (slots 52–61), never give inserted cells again. Death/Continue resets the inventory to the save; the reconciliation gives again afterwards | accepted 2026-11-25 (T19/T15) |
| E12 | Byte↔location table | Generated statically from SAVW + MREA, applies to all seeds, self-contained Python data, checked live by spot check (T12, T13) | accepted 2026-11-23 (F-01) |
| E13 | Number of locations | 99 locations (pickup index 1–99), location 0 is dropped | accepted 2026-11-23 (F-01) |
| E14 | Pickup display | Pickups of other worlds: existing neutral model, one shared text "Archipelago-Item". Own pickups show the real item. Texts per location after the MVP | accepted 2026-11-23 (F-01) |
| E15 | Missile-required | Off in the AP patch, the client reproduces the launcher lock | accepted 2026-11-23 (F-01) |
| E16 | DOL hook | Only if T11 finds an item that does not work via direct writing | accepted; T11: condition not met, no hook in the MVP; exception limited to DeathLink: E33 |
| E17 | Location 0 / pool size | Location 0 (never patched) is according to the DB only reachable after "Aurora Unit 313"; its vanilla item Hypermode is useless for the logic. **Hypermode goes into the AP pool, one Missile Expansion goes out instead; the pool stays 99.** Location 0 is not a location in AP | revised 2026-11-24 (F-02) |
| E18 | "before event X" | Counts as satisfied in the logic. Dangerous is every event that occurs negated somewhere (derived from the data). The converter computes an `escape_requirement` per dangerous event (way back from the event node to the ship in the state "after X", cycle-free: events that require X are replaced by their own requirement) and **attaches it to every connection into the event node** (entering triggers the event). The APWorld needs no special logic for it. The player fixes triggering too early by reloading. No patcher change in the MVP | accepted 2026-11-24 (F-02 + re-check) |
| E19 | Check of the flag table | 89 locations certain, 10 SpecialFunction locations "probable" (T12). Instead of visiting all 10 live: the client has a learning/log mode (when ItemPercentage rises, it logs newly set flag bytes) and reports differences from the table; checking happens in playtests. T13 checks only easily reachable locations | decided 2026-11-24 |
| E20 | Release repo | Until the playtest everything stays in the fork. For the beta release (F10) a repo of its own `junkx420/Prime3AP` (description "Metroid Prime 3: Corruption for Archipelago") with only APWorld, client, patch tool, guide, GPLv3; `.apworld` and EXE as GitHub release assets. The fork stays the source for logic and patcher | decided 2026-11-25 |
| E21 | Project language | **English** for all project content (code, comments, logs, tests, docs, SPEC/STATUS); conversation with the user stays German | decided 2026-11-25 (user) |
| E22 | Dead-end locations (T08 B5: Leviathan cores) | The converter computes for **every pickup node** an `escape_requirement` (path back to the ship/teleporter network, same machinery as E18) and ANDs it onto that location's access rule when it is not trivially satisfied. Logic then never expects a location the player cannot leave. Side effect: the exit item cannot be placed at its own dead end (accepted). Additionally the client warns when the player enters a Leviathan seed without the exit item (T26) | decided 2026-11-25 |
| E23 | Options for the beta (pulled forward from F9, user wish) | (1) **Starting items:** YAML option chooses which of the default starting items the player keeps; Power Beam, Combat Visor and Scan Visor always stay (client needs PowerBeam > 0, scanning is mandatory); removable: Charge Beam, Space Jump Boots, Morph Ball, Morph Ball Bombs. Removed items go into the pool, Missile Expansions leave it (pool stays 99). AP `start_inventory` works on top. (2) **Tricks:** YAML option for a global trick level (off … advanced, Corruptovania levels 0–5) plus optional per-trick overrides; only tricks the converter rates as usable (enough uses in the DB, no unknown requirement types) are offered, marked experimental. (3) **Data independent of the setup:** the converter must not bake starting items or trick levels into `escape_requirement`/E18 gates/E22 rules; starting items appear as normal item requirements, trick leaves stay in the trees and are evaluated by the APWorld per slot. Escape requirements are computed **without tricks** (stricter, always safe). Start location stays fixed (MVP) | decided 2026-11-25 (user wish) |
| E24 | State-dependent access (T36) | Compare the targets of each "before X" edge before and after X, crediting events forced on every way back to a ship. Where re-entry needs more items without tricks, AND the post-event path onto every edge into X alongside its E18 escape gate (Vaccine). If only a pickup needs the extra rule, AND it onto that location's E22 rule instead (91). This keeps a location available when progression sends the player back after an event. Record trick-only cost increases for review. Flag AP pickups accessible in the intro and otherwise only after the goal with `missable: "after_goal"` (Olympus 1 and 2, since server-granted Missiles can bypass the pickup). Follow-up after T31: APWorld places only filler there using `EXCLUDED`, with an optional client warning before departure | decided 2026-11-26 (accepted as proposed by T36) |
| E25 | Energy Tank refill (T27 B1 follow-up) | Keep E11 inventory reconciliation. A newly accepted AP Energy Tank receipt can grant one full refill after confirming that the grant increased slot 20 amount and capacity on the matching seed with a settled live player. Calculate the maximum as `99 + 100 × slot 20 amount` on verified builds. Inventory restoration, starting inventory and unverified receipt history carry no refill entitlement. Use the accepted receipt position scoped to seed, team and slot for in-session deduplication. Treat the initial history after a client restart as the baseline until a durable receipt policy is decided. T48 verifies NTSC-U before enabling writes there. T43 covers deliveries across restarts and interrupted writes | decided 2026-11-27 for v0.4.1, superseded by E31 for v0.4.2 |
| E26 | Active location flag block (T14 follow-up to E8) | Keep the current signature scan and OR merge while T44 validates the GameState world table as an active-block selector. T14 identified the active Valhalla copy on PAL and observed no false OR result in the sampled states. Revisit selection after testing distinct saves, pointer relocation and live NTSC-U. Compare the rooted block against the pickup state and raw OR output before server deduplication | decided 2026-11-27 |
| E27 | v0.4.1 scope | Ship the one-time Energy Tank refill from T48 as a client fix on builds verified live. Keep generation, patch format and the pinned v0.4.0 tools dependency compatible. T47 builds the APWorld, records regional coverage, and smoke-tests the packaged client with Archipelago 0.6.8. E18 remains in effect for the traps confirmed by T21. T43–T46 and the F10 feature ideas remain follow-ups. Publish only after explicit user approval | decided 2026-11-28 |
| E28 | Local boot smoke test (T42) | First verify that PrimeHack can start a patched ISO and begin a new game with repeatable automated input in a disposable emulator profile. A reliable script may cover the boot portion of the release checklist. Run it locally with user-provided discs, outside CI, with exclusive use of PrimeHack. The packaged-client checks in T47 still cover Archipelago behavior | decided 2026-11-28 |
| E29 | v0.4.1 boot verification (T42 result) | Use the four local T42 cases as T47's boot checklist on the release candidate: PAL with Deflicker on and off, and NTSC-U with MP3Update and Deflicker on and off. The DTM uses a disposable profile with PrimeHack gameplay modifications disabled and ends after the first registered shot at Docking Bay 5. T47 separately tests the packaged AP client in Archipelago 0.6.8, including a check and an Energy Tank delivery | decided 2026-11-28 |
| E30 | DeathLink (F10) | Plan an opt-in integration with Archipelago DeathLink. A confirmed local death sends one event. A received event applies only in a verified, active game state and must never be echoed back as a local death. T50 identifies candidate death signals and an in-game application method, and defines the live verification needed on PAL and NTSC-U before implementation | decided 2026-11-29 |
| E31 | Refill when the game regains an Energy Tank (T51) | On the verified PAL and NTSC-U Rev 0 builds, refill to `99 + 100 × confirmed slot 20 amount` once whenever E11 grants or restores a missing tank and exact read-back confirms an increase in slot 20 amount and capacity. This includes restoration from known AP history after loading an older save or savestate, restarting the game or client, or reconnecting. Inventory already at its target grants no refill. Keep the seed, player-state, energy plausibility and read-back checks. Use the inventory increase as the trigger, so T43 receipt persistence is unnecessary for refills. Package the fix as v0.4.2 (T52), with explicit user approval before publication | decided 2026-11-29 (user request) |
| E32 | DeathLink detection and application evidence (T53) | Use the alive-bit transition corroborated by the same CPlayer's advancing death timer as the detection baseline. T53 observed it for ordinary damage on both regions and for PAL corruption, including death at positive energy. Exclude an energy-only write as an incoming trigger because it failed to reach Game Over on either tested build. Verify a native damage request in T54 and active-play gating in T55 before enabling the integration | decided 2026-11-29 |
| E33 | DeathLink hook (T54) | Exception to E16, limited to DeathLink: a small DOL hook in the player tick calls the native damage wrapper with a request built on its own stack frame (T54 mechanism A, demonstrated by debugger calls on PAL and NTSC-U Rev 0). The client triggers it through a one-shot mailbox. The hook is patched in only when the seed enables DeathLink, so other seeds keep their current executable. T55 determines the active-play gates first, T56 builds the hook, T57 integrates the client. Re-arming must not rely on the CPlayer pointer alone, because Continue can reuse it. The requested damage must allow for the unexplained 1.3 factor. In-game texts stay outside this exception | decided 2026-12-01 (user approval) |
| E34 | DeathLink gates and request (T55) | (1) T56 uses the record from the [T55 report](docs/AP_DEATHLINK_T55.md#recommended-request-for-t56): word 0 `0x00104003` (flag `0x4000`), damage 5.0, the player's ID in all three slots. The flag is proven by one lethal PAL call in Hypermode only. Live checks on NTSC-U, standing and in Morph Ball on both regions, at energy below 6.5 and on difficulty 2 are a release condition. (2) A remote death in active Hypermode may show the corruption sequence with the blue Game Over. (3) The hook fires only after 30 consecutive frames with the T55 gate, the client writes a request only after two matching polls with an advancing frame counter. Phaaze stays blocked until the ending is tested. (4) The cockpit gate (`P+0x34EC` bit `0x20`) stays strict, even if a control hint in normal play delays a request. | decided 2026-12-01 (user approval) |
| E35 | DeathLink mailbox rules (T56a) | (1) A request expires after 60 counted frames. (2) A savestate with a pending request may fire it once more within that lease. T57 must detect the rollback and must not send that death. (3) Released versions reject DeathLink seeds with an unknown-key error. T57 names the minimum world version in the player guide and the example YAML. (4) The tools pin stays, because the hook is part of the `.apworld`. Only `world_version` rises, with the T57 release and its own publication approval. Details: [T56](docs/AP_DEATHLINK_T56.md) | decided 2026-12-01 (project lead) |
| E36 | Difficulty 2 for the DeathLink release condition (T56b) | For an experimental beta the simulated difficulty 2 of T56b (value set in the debugger, 4 of 4 requests killed) satisfies the difficulty part of E34. It is not a measurement on a real save and must not be described as one. The real check moves to T58. The T56b points not checked (30 minutes in one session, frame time, mouse controls, remaining patch combinations) move to the live part of T57 | decided 2026-12-01 (user approval) |
| E37 | Close T57b after the PAL live run | The operator ended the live session after point 10 of the T57b checklist. PAL points 1–7 and 10 passed, 8 and 9 passed in the parts that can be done by hand ([results](docs/AP_DEATHLINK_T57.md#t57b-results-pal-2026-12-03)). T57 counts as done for PAL. The rest moves to T60: NTSC-U points 1–4 and 10 with the client, the open finding of point 6, points 11–16. Before DeathLink is published (world 0.5.0, own approval), at least the NTSC-U part of T60 runs, because the client has not met a real NTSC-U game yet. T59 fixes the emulator detection for `PrimeHack.exe` | decided 2026-12-03 (user closed the session; release condition by the project lead) |
| E39 | In-game messages (F10, T62) | **Proposed, needs user approval.** (Numbered E39 because T61 proposed E38 on branch `claude/ap-item-models-7d1644`.) (1) Second exception to E16, limited to in-game text: an opt-in YAML option patches a fixed hook (code in `.init` `0x80004B34`–`0x80004D34`, mailbox and a 256-byte UTF-16BE buffer in `0x80005568`–`0x80005734`, same addresses in both regions) that calls the native `DisplayHudMemo` (PAL `0x801C72E0`, NTSC-U `0x801C6480`) with text the client writes as data. The client never writes code. Seeds without the option keep their current DOL. (2) Type 0 memo only, never the modal message box. The hook shows nothing while another memo, an active message or a deferred hint is up, and checks the HUD, its memo pane and the T55 gates H5, H7, H8; the client applies the T57 two-poll gate and a lease as in E35. (3) Independently of (1), the patcher may write per-location "Sent X to Player" STRGs at patch time (pak change, inside E16). (4) Implementation only after the debugger check of [T62](docs/AP_INGAME_MESSAGES_T62.md#81-debugger-check-before-any-build-optional-both-regions) passes on both regions; publication needs its own approval | proposed 2026-12-04 (T62) |
