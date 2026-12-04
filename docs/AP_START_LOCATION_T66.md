# Starting location option (T66)

As of 2026-12-04 · branch `claude/t66-start-location-d95cef` · proposed decision E41 (needs user approval)

T66 adds the YAML option `starting_location`. The default keeps the current start at G.F.S. Valhalla, Docking Bay 5.
Seven ship landing sites on other planets are offered as **experimental** choices. A default seed is unchanged: the
same placements and patch data (test `test_default_world_is_unchanged`). The extra starts passed every offline check
below. None has run in a real game yet, so the live checklist in section 7 decides whether they stay experimental.

## 1. How a start works in the patched game

The patcher treats every start the same way, including the default Valhalla start. `MP3Randomizer` receives
`--starting-location custom <world> <area>`, and the AP patch data has carried this key since v1. Older patch tools
therefore build these patch files correctly.

| Patch | What it does | Source |
|---|---|---|
| New-game teleporter | Points both `TEL1` objects in the front-end world (MREA `0xD5190403C6FCA59C`) at the start world and room. A new game loads that room directly. | `StartPatches.add_starting_location_patch` |
| Starting inventory | Writes the 30 inventory properties into **every** `SPWN` of the start room: items, capacities and `HyperModeOriginal`. | `StartPatches.add_starting_items_patch` |
| Map reveal | Adds a timer and 22 `AVMC` objects to the start room. They reveal the planet maps. | `StartPatches.add_reveal_map_patch` |
| Story state | `is_intro_skipped` is true for every `custom` start. All AP seeds therefore receive the same Norion post-invasion and layer patches. | `MP3Randomizer.cs:47`, `Patches.add_patches` |

No other patch depends on the start. The intro does not grant the Ship, Hypermode or a planet unlock that another
start would miss. The ship's navigation and the starting inventory come from the same global patches and from the
`SPWN` of the start room. Corruptovania offers these rooms as starting locations in its own preset editor. Its
"Landing Sites" quick fill selects every ship landing site except Olympus, the Leviathan seeds and Phaaze.

## 2. Candidates and checks

The database marks one node in almost every room as `valid_starting_location`, among them 15 ship nodes. T66
considered only ship landing sites: the start sits next to the ship, and the escape logic (E18, E22) measures every
way out to a ship. The following were excluded:

- G.F.S. Olympus, the three Leviathan seeds and Phaaze. These areas belong to the intro or the endgame.
- Save stations and room doors. Without a ship at the start the network would stay locked until the Command Visor.
  The escape rules (E18, E22) assume that a reached ship works.

| Option value | Ship node | Start room on the active layer (PAL, original → patched) | Generation probe |
|---|---|---|---|
| `valhalla_docking_bay_5` (default) | G.F.S. Valhalla / Docking Bay 5 | Default, Ship Landing | 100 + 50 seeds, 0 failures |
| `norion_docking_hub_alpha` | Norion / Docking Hub Alpha | Default, Intro Conversation, Landing Cinematic → Default, **Ship Landing**, Grapple Pull, Post Impact | 100 + 50, 0 |
| `bryyo_cliffside_airdock` | Bryyo - Reptilicus / Cliffside Airdock | Default, Seed Flyby → Default, Ship Landing | 100 + 50, 0 |
| `bryyo_thorn_jungle_airdock` | Bryyo - Reptilicus / Thorn Jungle Airdock | Ship Landing (no base-layer `SPWN`) | 100 + 50, 0 |
| `bryyo_fiery_airdock` | Bryyo - Fire / Fiery Airdock | Ship Landing (no base-layer `SPWN`) | 100 + 50, 0 |
| `elysia_main_docking_bay` | SkyTown, Elysia - Main / Main Docking Bay (`Samus Ship (Catch.)`) | Default, Ship Landing | 100 + 50, 0 |
| `pirate_homeworld_landing_site_alpha` | Pirate Homeworld - Research / Landing Site Alpha | Default, Ship Landing | 100 + 50, 0 |
| `pirate_homeworld_landing_site_bravo` | Pirate Homeworld - Command / Landing Site Bravo | Default, Ship Landing | 100 + 50, 0 |

Column 3 lists the default-active layers of the start room in the PAL `MLVL` that hold an `SPWN`. The
"patched" entries come from a `MP3Randomizer --ap-mode` run with the Norion start. The other rooms are
unchanged by the patch, so NTSC-U has the same `SPWN` sets. "Generation probe" counts solo seeds with
Archipelago's restrictive fill, in two sets: all starting items kept, then no removable starting item. Each seed
had to fill every location, beat the game, and reach every location after the fill (`accessibility: full`).

Excluded after the converter check (section 3), because their ship needs an unlock event (`is_unlocked`), which
a start in that room does not set:

| Landing site | Unlock event | What changed in a conversion with this start |
|---|---|---|
| Norion / Cargo Dock A | `Cargo Dock A Visited` | Diagnostics only, but the ship node is still locked at the start |
| SkyTown, Elysia - Main / Landing Site A | `Landing Site A Unlocked` | Escape and re-entry rules of 37 locations and 8 events |
| Pirate Homeworld - Mines / Landing Site Charlie | `Landing Site Charlie Cleanup` | Escape rules of 71 locations, `Phazon Harvesting Walkway Destroyed` |

## 3. Logic

- **Entry:** the `Menu → Start` entrance leads to the chosen ship node (`regions.create_regions(world, tricks,
  start)`). `reachable_graph` and the event sources take the start as a parameter.
- **Teleporter network:** the converter gives the start node a free source of `Teleporter Network: default`, as it
  does for Valhalla. Ship travel is therefore free from the first second at every start. For another start the
  APWorld moves that free source, so Valhalla's ship node needs the Command Visor like every other landing site
  (`regions._sources_for_start`, which mirrors `convert_db.network_sources_for_start`). The event location labels
  match a conversion with that start.
- **E18, E22, E24 unchanged:** `convert_db.py --check-starts 4` converts the database once per extra start. It fails
  if anything differs from the default data other than `START_LOCATION`, the moved network source and two
  diagnostic location keys (`escape_triggered_events`, `escape_assumed_events`). For the seven starts nothing else
  differs: connections, dangerous events with their escape gates, re-entry gates, location rules, `missable`
  (Olympus 1 and 2 stay `after_goal` and excluded), items and usable tricks. The default data therefore serve all
  seven starts. The check must run again whenever the database or the derivation changes. The tools test runs it
  for Norion and, with `MP3_START_CHECK=1`, confirms that Landing Site A is rejected.
- **Starting items:** no new required items. Every start reaches every location and the goal with all items
  (`test_every_location_reachable_from_every_start`). Starting items stay as chosen (E23).
- **Fill:** a non-default start has its own first sphere. `pre_fill` runs the T31 opening chain for every
  non-default start, not only for reduced starting items, and T29's early Screw Attack stays limited to default
  seeds. The chain only places the player's own items where the logic already allows them.
- **Goal:** unchanged (Aurora Unit 313). It is reachable from every start (same test).
- **Random:** Archipelago's built-in `random` value of a `Choice` picks one of the eight values for the slot.

## 4. Client, boot smoke and Universal Tracker

- Client: nothing assumes Docking Bay 5. The flag block finder knows every world's SAVW (`SAVW_INFO`). Inventory
  delivery, the seed check and DeathLink do not depend on the room.
- `slot_data`: `start_location` holds the chosen node. `options.starting_location` holds the option key (only for a non-default start, so default slot_data stay unchanged) so that
  Universal Tracker rebuilds the same start (`test_tracker` variant "start on Norion").
- Boot smoke (`apworld/tools/boot_smoke.py`): its input recording only fits the default start. It still refuses
  other starts with `UNSUPPORTED_START`, and the message now points here. The live checklist below replaces it
  for other starts.

## 5. Implementation

| File | Change |
|---|---|
| `apworld/tools/convert_db.py` | `EXTRA_STARTS`, `starts.py` output (`STARTS`: node, region, patcher `starting_location`), static checks per start, `Converter(start)`, `check_start_variant`, `--check-starts N` |
| `apworld/metroidprime3/data/starts.py` | generated |
| `apworld/metroidprime3/options.py` | `StartingLocation` (experimental, default Valhalla) |
| `apworld/metroidprime3/regions.py` | start parameter, `event_sources(start)`, `START_NODES` |
| `apworld/metroidprime3/__init__.py` | `start_key`/`start_node`, opening chain, `slot_data`, UT passthrough |
| `apworld/metroidprime3/output.py` | patch data `starting_location` from `starts.py` |
| tests | `test/test_starting_location.py`, `test_tracker.py` variant, tools tests for `starts.py` and the start check |

Extended fill tests: `MP3_EXTENDED_FILL_TESTS=1` runs 200 seeds per start, 50 per start with small starting items
and 20 with tricks.

## 6. Offline verification (step 4)

Seed 6601 (solo, `starting_location: norion_docking_hub_alpha`) was patched onto the PAL ISO with the branch's
patch tool. The tool used the checked-in `MP3Randomizer.exe` and read back the game ID and seed ID. The output is
outside the repo at `MP3 Archi\t66_start\T66_norion_PAL.iso`. `MP3Randomizer` was also run directly on the
extracted PAL paks, once with this start and once with the default start as a control. Results of the
`savw_parser` comparison:

- Start room `0x161F24A2D748EA44` (Docking Hub Alpha): all 16 `SPWN` carry the new inventory properties. The control
  run changed all 12 `SPWN` in Docking Bay 5.
- 22 `AVMC` objects were added to the start room (map reveal).
- Both front-end `TEL1` objects point at Norion `0x6FB8EF2A9523C343` / `0x161F24A2D748EA44`.
- After the patch the start room has `Ship Landing` and `Post Impact` active and no longer has `Intro Conversation`.
  This comes from the existing Norion patches.

Not verifiable offline: where exactly Samus spawns, whether the ship model is present and can be entered, and
whether a cinematic plays. Section 7 covers these points.

## 7. Live checklist (needs the user, PrimeHack)

1. Generate a solo seed with `starting_location: norion_docking_hub_alpha` with this branch's APWorld, patch the PAL
   ISO, host it locally, then start PrimeHack and the client.
2. Start a new game. Samus should appear in Docking Hub Alpha next to the ship, with no intro sequence and no hang.
   Note the spawn position.
3. Client: connected, seed check OK, starting items present (HUD, Charge Beam/Space Jump/Morph Ball/Bombs), the
   log reports the flag block of Norion.
4. Collect the nearest check. The server receives it.
5. Enter the ship and fly to another planet without the Command Visor, then to Valhalla Docking Bay 5 and back.
6. Save on the ship and reload: the game spawns at the ship with the inventory intact.
7. Repeat steps 2–3 for `elysia_main_docking_bay` (ship in the docking clamp), `bryyo_thorn_jungle_airdock` (no
   base-layer spawn) and `pirate_homeworld_landing_site_alpha`.
8. Repeat steps 2–3 for one start on NTSC-U Rev 0.

If a start fails steps 2, 3 or 5, remove it from `EXTRA_STARTS` and the option, then regenerate `starts.py`.
