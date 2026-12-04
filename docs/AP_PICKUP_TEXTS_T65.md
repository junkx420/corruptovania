# Per-pickup texts for Archipelago items (T65)

**Status: implemented behind an experimental YAML option (off by default), checked offline on PAL `RM3P01` and
NTSC-U `RM3E01` Rev 0, not yet seen in the game.** Proposed decision: E41 in `SPEC.md` (needs user approval). Part of
F10 ("per-location texts, like 2s2h"); extends E14, which keeps one shared text "Archipelago-Item" for every pickup
of another world.

With `pickup_texts: item_and_player` a pickup that holds an item of another world says, when collected,
`Map Bombs for Finder`; with `with_importance` it adds the importance: `Map Bombs for Finder (progression)`. Own MP3
items keep their normal texts. Everything happens at patch time (data files only); no DOL hook is involved (E16 and
E39 (3) allow exactly this).

## 1. How a pickup's text is resolved today

Traced from the patcher sources and the game data; the runtime path was traced in T62 (`AP_INGAME_MESSAGES_T62.md`
sections 1 and 3), so no new Ghidra work was needed.

| Step | Where | What |
| --- | --- | --- |
| Pickup object | area script layer, `PCKP` (`PickupLocations.cs`: `instance_id`) | Holds item type, amount, model (`0xC27FFA8F`), character, **scan** (`0xB94E9BE7`, a `SCAN` asset) and pickup effect. It does not hold a text. |
| Acquisition text | `MEMO` script object of the same location (`PickupLocation.memo_id`) | The pickup triggers it through a script connection. Property `0x9182250C` = STRG asset ID (8 bytes). `CScriptHUDMemo::AcceptScriptMsg` loads the STRG and shows its string as a HUD memo (type 0, `0x4AB3B95B` = 0 set by `should_modify_hud_type`) or as a modal box (type 1). |
| Patcher | `PickupPatches.add_pickup_patches` | Writes `Item.memo` of the shown item into the `MEMO` property and adds the STRG (plus model, scan, ...) to the area's dependency list, so the PAK of the area carries it (`PAK.gather_resources` takes it from the original PAKs or from `modified_resources`). |
| Item texts | `STRGModificationData.cs`, `StringPatches.cs` | 32 replacement STRGs with one English string each ("Missile Expansion acquired!"). The Archipelago placeholder (`ItemName.APItem` and the T61 tier variants) uses the synthetic STRG `0xABCDABCDABCD000A` "Archipelago-Item" (`Item.AP_ITEM_MEMO_ID`). |
| Scan | `Item.scan` | The Archipelago placeholder has **no scan** (`FFFFFFFFFFFFFFFF`): it cannot be scanned at all. Own items keep their vanilla `SCAN`. |

All 99 patched pickup locations have a `MEMO` object, including the `SpecialFunction` locations (boss drops and the
like), so every location can get its own text by changing one property.

### 1.1 STRG data on the discs

Census of every STRG in both regions (`pal_extract`, `ntsc_extract`, 2470 / 2403 STRGs):

- All game STRGs are version 3 and carry the same six languages in this order: **ENGL, JAPN, GERM, FREN, SPAN, ITAL**
  (NTSC-U too; its JAPN strings are English copies, PAL has Japanese ones). Strings are null-terminated UTF-8.
- A vanilla pickup STRG (e.g. Missile Expansion `0x4B4F9DC4253862CA`) has two strings per language: the short HUD
  text ("Missile Expansion acquired.") and the long modal text. The patcher's replacements have only string 0, which
  the HUD memo shows.
- The patcher's own STRGs (all item texts and "Archipelago-Item") have **only ENGL**. What the game shows for them in
  another PAL language was never checked (see the live checklist, step 6).

## 2. Design

### 2.1 Data flow

```
APWorld (output.py)          patch data (.apmp3)                 patch tool (patcher/)                 MP3Randomizer
pickup index -> item name,   "pickup_texts": {"12": {"item":     formats per language, sanitizes,     one STRG per pickup,
receiving player, tier  -->   "Map Bombs", "player": "Finder", --> shortens; writes pickup_texts.json --> MEMO of that pickup
(only AP placeholders)        "tier": "useful"}}                  and runs --pickup-texts FILE          points to it
                                                                  then checks the PAKs (2.5)
```

- **Patch data** (`patcher/patch_data.py`, key `pickup_texts`): raw names only. Formatting lives in the patch tool, so
  wording or font fixes need no new seed. The key is written only when the option is on and the slot has at least
  one pickup with an item of another world. Off: the `.apmp3` is byte-identical to the one before T65 (test).
- **One STRG per pickup, not per distinct text.** IDs `0xABCDABCDABCD0100 + index` (`0x..0101`-`0x..0163`), next to
  the existing synthetic range (`0x..000A`, T61 `0x..0010`-`0x..0036`). At most 99 STRGs of ~0.3 KB each, each in the
  PAK of its area only; deduplication would save nothing worth the extra mapping.
- Which pickups get a text: exactly those shown as an Archipelago placeholder (`layout.AP_ITEMS`), i.e. items of other
  worlds (also item link groups) and the rare own item the patcher cannot show. Both validators (Python and C#)
  reject a text for a pickup that shows a real MP3 item.

### 2.2 Languages

Every text STRG carries all six disc languages in vanilla order, so the game finds a string whatever language it
selects (also if it does not fall back to ENGL). The connecting words and importance words are translated:

| Language | Text | Importance words |
| --- | --- | --- |
| ENGL, JAPN | `{item} for {player}` | progression, useful, filler |
| GERM | `{item} für {player}` | Fortschritt, nützlich, Füller |
| FREN | `{item} pour {player}` | progression, utile, remplissage |
| SPAN | `{item} para {player}` | progresión, útil, relleno |
| ITAL | `{item} per {player}` | progressione, utile, riempitivo |

JAPN gets the English text: neither disc offers Japanese in its menus, and a Japanese font may lack Latin letters.
Item and player names stay as Archipelago spells them (they are names, not translatable). Traps are shown as filler,
as in the T61 colors (E38): the text must not reveal a trap.

### 2.3 Length limits

The longest vanilla pickup HUD text has 32 characters ("Ship Missile Expansion acquired."). Item names are shortened
to 32 characters, player names to 16 (Archipelago's own maximum), each with a trailing `...`. The longest possible
text is therefore 32 + 6 + 16 + 15 = 69 characters (`... para ... (progresión)`). Whether the HUD memo pane wraps or
clips such a line is not known from the code (T62 section 3.4 does not cover the text layout); live step 4 checks it.
The C# side only rejects broken input: control characters, empty texts and texts over 255 UTF-8 bytes.

### 2.4 Characters outside the game font

Archipelago names can contain any Unicode character; a glyph the font lacks could render as nothing, a box or worse.
The patch tool therefore writes only characters that the game's own European texts already use in **both** regions
(census of all STRGs, both regions, without JAPN):

- ASCII `0x20`-`0x7E` except `# $ & * + < = > @ [ \ ] ^ `` ` `` { | } ~` (no vanilla text uses them; `&` also starts
  the text markup such as `&just=center;`),
- `¡ª´º¿ÁÄÇÈÉÍÓÖÚÜßàáâäçèéêìíîïñòóôöùúûüœ’` (`ë`, `…`, `“”` occur in one region only and are left out).

Everything else goes through, in order: a small replacement table (`&` → ` and `, `[{<` → `(`, `]}>` → `)`, `+ ~` →
`-`, `| \` → `/`, `#` → `No.`, typographic quotes and dashes to ASCII, `…` → `...`), then Unicode decomposition with
the accents dropped (`ë` → `e`), else `?`. Whitespace collapses to single spaces. A name that becomes empty shows `?`.
Examples: `Fïnder&Co名` → `Fïnder and Co?`, `名前` → `??`.

### 2.5 Old tools

- **Old patch tool, new patch file:** `pickup_texts` is an unknown key, so patch tools before T65 refuse the file
  ("unknown keys: ['pickup_texts']") instead of building an ISO without the texts. Same mechanism as `death_link`.
- **New patch tool, old MP3Randomizer** (the v0.5.0 tools ZIP, an old `tools_folder`, the checked-in EXE): old builds
  ignore unknown command line flags. The patch tool therefore checks after the run that every text STRG is in a
  patched PAK and otherwise stops with: "MP3Randomizer.exe did not write the pickup texts (missing for pickups [...]).
  The patch tools in use are too old for the pickup_texts option (the v0.5.0 tools and older do not know it). Use
  newer tools, or generate the seed again with pickup_texts: off." Checked offline (section 4).
- Until a tools ZIP with the new EXE is published and pinned (`patcher/tools.py`), the option only works with a
  locally built EXE. It stays off by default and marked experimental, as E38 did.

### 2.6 Scan texts: not part of T65

The task asked for scan texts too. The Archipelago placeholder has no scan at all (section 1), and a per-pickup scan
needs new `SCAN` assets (with their own STRG and scan parameters). The patcher has no `SCAN` writer and the format is
not documented in this repository. Pickups of other worlds therefore stay unscannable; own items keep their vanilla
scan. A follow-up would have to reverse the MP3 `SCAN` format first.

## 3. Implementation

| Part | File | What |
| --- | --- | --- |
| YAML option | `options.py` `PickupTexts` | `pickup_texts: off / item_and_player / with_importance`, default `off`, placement neutral (`PLACEMENT_NEUTRAL_OPTIONS`). |
| Patch data | `output.py` `pickup_texts`, `pickup_tier`; `patcher/patch_data.py` | optional key `pickup_texts`, validated (index 1-99, AP placeholder only, item ≤ 200 and player ≤ 64 characters, tier `progression`/`useful`/`filler`). |
| Formatting | `patcher/pickup_texts.py` | templates, sanitizer, shortening, MP3Randomizer JSON (`format: metroidprime3-pickup-texts`, `version: 1`), PAK check. |
| Patch tool | `patcher/build.py`, `patcher/cli.py` | writes the JSON into the work folder, passes `--pickup-texts FILE`, checks the PAKs; `--dry-run` prints the texts. |
| Patcher | `ApPickupTexts.cs`, `Configuration.cs`, `MP3Randomizer.cs`, `Patches.cs`, `PickupPatches.cs` | flag `--pickup-texts`, strict JSON validation, one uncompressed STRG per pickup (`STRG.export`), MEMO override and dependency per listed pickup. Without the flag nothing changes. |
| Offline checker | `apworld/tools/check_pickup_texts.py` | see section 4. |

## 4. Offline verification (2026-12-04)

Seed: test generation `[MP3, ChecksFinder, MP3]`, seed 11, slot 1 with `pickup_texts: with_importance`, player 2
renamed to `Fïnder&Co名` to exercise the sanitizer: 51 pickup texts (9 for player 2, 42 for player 3). Tools: the
v0.5.0 tools with `MP3Randomizer.exe` replaced by a single-file build of this branch. Outputs only in
`MP3 Archi\t65_texts\` (outside the repo).

| Check | PAL `RM3P01` | NTSC-U `RM3E01` |
| --- | --- | --- |
| Patch tool build (`python -m worlds.metroidprime3.patcher`, seed ID read back) | OK, "51 pickups name their Archipelago item" | OK, same |
| `apworld/tools/check_pickup_texts.py` on the extracted PAKs: 51 STRGs present, header and six languages in vanilla order, every string decodes to the expected text; exactly one `MEMO` per text references it, its area PAK holds the STRG and lists it as dependency; no stray text IDs | OK (51 / 51 / 51) | OK (51 / 51 / 51) |
| Same checker on the unpatched PAKs (negative control) | fails as expected (0 STRGs, 0 references) | – |
| Same patch with the v0.5.0 tools (old EXE) | stops after MP3Randomizer: "MP3Randomizer.exe did not write the pickup texts (missing for pickups ...). The patch tools in use are too old for the pickup_texts option ..."; no ISO written | – |
| New EXE without `--pickup-texts` vs. v0.5.0 EXE, same layout and flags (`pickup_texts: off` seed) | all 11 output files (10 PAKs + `Standard.ntwk`) SHA-256-identical | – |

Sample texts from the dry run (`--dry-run` prints them): `Energy Tank for Tester3 (progression)` /
`Energy Tank für Tester3 (Fortschritt)`, `Ship Missile Expansion for Tester3 (filler)`, and for the renamed player
`... for Fïnder and Co? (progression)`. Tests: patcher C# 63 passed (21 new), APWorld + `test/general` 1298 passed,
126 skipped (17 new tests in `test_pickup_texts.py`), `apworld/tools` 253 passed, 12 skipped.

## 5. Live checklist (needs the user)

Build the ISO from an `.apmp3` with `pickup_texts: with_importance` and a long player name in the multiworld, with a
tools folder that holds the new `MP3Randomizer.exe`.

1. PAL, game language English: collect the first pickup that holds an item of another world. The HUD shows
   `<item> for <player> (<importance>)` instead of "Archipelago-Item", for the usual memo duration.
2. Collect an own MP3 item: its normal text ("... acquired!") and its effect are unchanged.
3. The client still reports the location check for the pickup from step 1 (text change only).
4. Find a pickup with a long text (item name near 32 characters): note whether the line wraps, is clipped or
   overflows the memo pane. Screenshot.
5. A pickup at a `SpecialFunction` location (Energy Cell sockets, e.g. Norion - Generator B, pickup 9) shows its
   text too.
6. PAL, switch the Wii system language to German (and once French): the text uses `für` / `pour`; umlauts and
   accents render. Note what the shared "Archipelago-Item" and the own item texts show in that language (ENGL only).
7. NTSC-U: repeat steps 1 and 2.
8. A name with replaced characters (e.g. `and`, `?`) renders without boxes or missing glyphs.

## 6. Risks and open points

- **Memo pane layout** (step 4): texts can be up to 69 characters, twice the longest vanilla pickup text. If the pane
  clips, lower `MAX_ITEM_CHARS` in `patcher/pickup_texts.py` (no seed change needed).
- **Font coverage** is inferred from vanilla text usage, not read from the `FONT` resources. The HUD font shows the
  vanilla German/French/Spanish/Italian memos, so the risk is low.
- **Spoilers:** the text names the item before the location check reaches the server (on collection, not from a
  distance); with `with_importance` the importance too. Players who want no extra information keep the option off.
- **Tools release:** needs a new tools ZIP and pin before the option is usable outside development (2.5).
- **Scan texts** not implemented (2.6).
