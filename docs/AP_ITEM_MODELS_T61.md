# T61: Archipelago item pickups colored by importance

Goal (user): a pickup that holds an item of another world shows how important that item is.
Progression (incl. progression+useful) = vivid and colorful, useful = desaturated with a little color,
filler and traps = fully gray. Proposed decision: [SPEC E38](../SPEC.md) (needs user approval).

Status: prototype behind the YAML option `colored_archipelago_items` (default off). Offline checks pass;
the look in the running game is not verified yet (live check by the user, see [Live check](#live-check)).

## 1. Where the classification is known and how the model is chosen today

| Step | Code | What happens |
|---|---|---|
| Generation | `apworld/metroidprime3/output.py` `displayed_pickups` | Every MP3 location → displayed name. Own item → its name; foreign item → `layout.AP_ITEM` ("Archipelago Item"). `location.item.classification` is available here. |
| Patch data | `patcher/patch_data.py` | `pickups` = `{index: displayed name}` inside `patch_data.json` of the `.apmp3`. No model IDs, only names. |
| Patch tool | `patcher/layout.py` `layout_string_for_pickups` | Names → one letter per pickup (Randovania's letter table, "A" = AP item) + 5-char SHA-256 checksum → `--layout`. |
| MP3Randomizer | `MP3Permalink.decode_permalink` → `ItemName`; `Item.get_item` | `ItemName.APItem`: model CMDL `0x31EF1551AF0D30D8` (static Energy Cell model), pickup effect of Ship Grapple, no scan, text STRG `0xABCDABCDABCD000A` "Archipelago-Item". |
| PAK writing | `PickupPatches` → `patches.dependency_patches`; `PAK.gather_resources` / `FileModifier` | The model and its dependency tree (`MP3Dependencies.get_dependencies`) are added to the area dependency lists. A dependency that is in no source PAK is taken from `modified_resources` (that is how the synthetic STRG gets into the PAKs). |

The Randovania exporter (`randovania/games/prime3/exporter/patch_data_factory.py`) is not involved in AP builds;
the APWorld has its own copy of the layout code (SPEC 3a).

## 2. The Energy Cell model (evidence, PAL `Metroid1.pak`; NTSC-U identical IDs)

`CMDL 0x31EF1551AF0D30D8`: only in `Metroid1.pak`, stored compressed (`CMPD`, 1 block, flag `0xA0`,
12160 bytes compressed, 17696 decompressed), CMDL version 5, one material set with 4 materials.

| Mat | Passes (`PASS` subtype → TXTR) | Notes |
|---|---|---|
| 0 | `CLR ` `AA72058893E686E2` (256², metal disc with blue lights, red pad), `INCA` `D9BE8060B5FDFAE0` (256², glow mask: blue lights) | `CLR CLR` konst `000000FF` |
| 1 | `CLR ` `ACBF9F2195EBB5D9` (512², gray metal panels) | |
| 2 | `CLR ` `991307FFA4811E21` (128×256, metal frame with green/cyan lines), `INCA` `4709E9D302957E83` (64×128, green/cyan line glow) | |
| 3 | `CLR ` + `INCA` both `7F18322A10237B2F` (128², green-cyan hex core) | `OPAC 0x5B` (translucent core) |

All six TXTRs: format `0xA` (CMPR = GX DXT1 in 8×8 tiles of four 4×4 blocks), 12-byte header
(`format u32, width u16, height u16, mip count u32`), all mip levels are CMPR blocks up to the end of the file.
Each TXTR ID occurs exactly once in the decompressed CMDL (offsets 148, 180, 272, 364, 396; `7F18…` at 488 and 520);
the IDs are plain 64-bit values in the material `PASS` entries.

The color of the item is carried almost entirely by the textures (the only material color is the black `CLR` konst);
the visible signature is the hex core (`7F18…`) and the glow lines/lights.

## 3. Options considered

| Option | Cost | Risk | Verdict |
|---|---|---|---|
| (a) Copy the model with recolored textures | Small: CMPR recolor works on the two RGB565 endpoints of each 4×4 block, no re-compression; CMDL copy = replace 6 IDs. Reuses the existing synthetic-resource path. | New resources in PAKs (same path as the AP STRG, already live-tested). Shared textures stay untouched. | **Chosen** |
| (b) Three existing in-game models | Smallest | No three models share one shape and match vivid/desaturated/gray; players would mistake them for real MP3 items | Rejected |
| (c) New mesh (Meshy etc.) | High: CMDL writer for MP3 (GX display lists, material TEV setup) does not exist in the tooling | High | Rejected for now |
| Material color registers only | Small | Konst color is black and not multiplied into the texture color in these materials; would not change the look | Rejected |

## 4. Recolor method (implemented in `ApItemModels.cs`)

Per CMPR block (`c0 u16, c1 u16, 32 bits of 2-bit indices`):
1. Decode both endpoints from RGB565, transform in HLS, encode back to RGB565.
2. Keep the block mode: GX uses 4-color mode when `c0 > c1` and 3-color + transparent when `c0 <= c1`.
   If the new endpoints flip the order, swap them and remap the indices (4-color: 0↔1, 2↔3; 3-color: 0↔1).
   If a 4-color block gets `c0 == c1` (it would become 3-color + transparent), all its texels have the same color
   anyway: set every index to 0, so no texel hits the transparent index 3 and no endpoint is tinted.
3. All mip levels are processed (the whole data after the header is blocks).

Because interpolated colors are linear blends of the endpoints, gray endpoints give gray pixels; hue rotation of
the endpoints approximates hue rotation of the image (small blocks, small error).

| Tier | Hue | Saturation | Value | Look |
|---|---|---|---|---|
| Progression | +130° | ×1.4 | ×1.0 | violet-magenta core and lines, green pad, magenta lights (matches Archipelago's "progression = purple" convention, clearly different from a real green Energy Cell) |
| Useful | 0 | ×0.25 | ×0.95 | dull gray-teal core, faint color |
| Filler / trap | – | 0 (luma Y = .299R + .587G + .114B) | ×0.9 | fully gray |

Previews were rendered offline from the user's own ISO into the scratch folder (not in the repo: game assets).

## 5. Resources the patcher adds (synthetic IDs, pattern `0xABCDABCDABCD00xx`)

| Tier | CMDL | TXTR copies (in the order AA72…, D9BE…, ACBF…, 9913…, 4709…, 7F18…) |
|---|---|---|
| Progression | `…0010` | `…0011`–`…0016` |
| Useful | `…0020` | `…0021`–`…0026` |
| Filler | `…0030` | `…0031`–`…0036` |

The copies are stored CMPD-compressed (1 block, flag `0xA0`, LZO segments as the game's own resources), padded to
64 bytes. They are only built when a tier item occurs in the layout, so seeds without the option produce the same
PAKs as before. `MP3Dependencies` lists them so the dependency walk adds the textures to each area.

## 6. Encoding in the patch data

No new JSON key, no format version change: with the option on, a foreign pickup shows one of three new display
names, which the patch tool maps to unused layout letters that MP3Randomizer decodes in `--ap-mode`:

| Display name | Letter | `ItemName` |
|---|---|---|
| `Archipelago Item (Progression)` | `E` | `APItemProgression` |
| `Archipelago Item (Useful)` | `F` | `APItemUseful` |
| `Archipelago Item (Filler)` | `G` | `APItemFiller` |

All three keep the HUD text "Archipelago-Item", the pickup effect and jingle of `APItem`. With the option off the
`.apmp3` stays byte-identical (same names, same layout). An older patch tool rejects a file with the new names
("cannot be shown by the patcher") instead of building a wrong ISO.

Classification mapping (`output.py`): `progression` flag set → Progression (incl. progression+useful,
progression+trap, skip_balancing); else `useful` → Useful; else (filler, trap) → Filler. Item links and
other games are classified by the placed item's own classification.

Own MP3 items keep their real model (E14 unchanged): the player sees the actual upgrade.

## 7. Offline results (2026-12-04)

Test patch: `example_patch.json` placement with every foreign pickup cycled through the three tiers, Valhalla
pickups 11–16 = Progression, Filler, Useful, Progression, Useful, Filler, pickup 1 = plain `Archipelago Item`
(12 pickups per tier). Built with the patch tool and a locally built MP3Randomizer into the scratch folder
(`T61_visual_PAL.iso`, `T61_visual_NTSCU.iso`, Deflicker on, MP3Update on for NTSC-U).

| Check | PAL | NTSC-U |
|---|---|---|
| Source model and textures identical in both regions (SHA-1 of decompressed data) | yes | yes |
| MP3Randomizer without tier letters: new EXE vs. checked-in EXE, same layout, all 11 output files SHA-256-identical | yes | – |
| `check_ap_item_models.py` on the ISO's PAKs: model copies = source with replaced IDs, textures same header/size, CMPR modes and transparent texels kept, filler gray, every tier pickup's MREA lists model + 6 textures, which are in the same PAK | OK | OK |
| Tier pickups with a model found / in patch data (the rest are SpecialFunction locations without a model) | P 11/12, U 12/12, F 9/12 | same |
| `main.dol` = original + Deflicker + seed ID (byte-exact) | yes | yes |
| Tier models present in | Metroid1, 3, 4, 5 (+7 filler) | same |

Tests: APWorld + `test/general` (`AP_TEST_WORLDS=metroidprime3`, `-n 8`) 1050 passed, 126 skipped; the unchanged
`archipelago` branch gives 1041 passed, 126 skipped in the same environment (+9 = `test_item_colors.py`; the
1241 of the dev setup guide counted subtests differently). `apworld/tools` 253 passed, 12 skipped. MP3Randomizer
tests 42 passed. The ISOs were built before the last change (a block that no longer compresses is stored raw instead
of aborting); no block took that path in these builds, otherwise the build would have failed.

## 8. Risks

- Hue rotation and saturation boost also tint the slightly colored gray metal (pinkish metal in progression).
  Acceptable in previews; the in-game look under MP3's lighting/bloom is unverified.
- The pickup effect particle (PART `0x6BCBBA792CEA4332`, reused from Ship Grapple) is not recolored.
- Each area that holds tier pickups gets up to 7 extra resources per tier (~250 KB uncompressed textures per tier,
  less compressed). Areas with many foreign pickups of all tiers load three copies. Memory budget unverified.
- The pickup scan/HUD text does not name the tier.

## 9. Release steps (not done)

- The tools ZIP and the checked-in `randovania/data/gollop_mp3_patcher/MP3Randomizer.exe` still contain the old
  patcher. With the option on they fail with "Unsupported character: E". A release needs a new tools ZIP (and pin)
  built from this branch; until then the option is for test builds only.
- E38 needs user approval; the option stays off by default until the live look is accepted.

## Live check

Test ISOs (scratch folder `t61_models` next to the repository, not in it): `T61_visual_PAL.iso` and
`T61_visual_NTSCU.iso`. They start on the G.F.S. Valhalla (Docking Bay 5) with the standard starting items.

1. Start either ISO in PrimeHack (no client needed; the pickups give nothing locally in AP mode).
2. Docking Bay 5 (start room): pickup 11 = **Progression** (violet-magenta core, green pad, magenta lights).
3. Weapons Cache: pickup 12 = **Filler** (fully gray). Munitions Locker: pickup 13 = **Useful** (grayish, faint
   teal). MedLab Alpha etc. hold 14–16 (Progression, Useful, Filler).
4. Judge: are the three tiers easy to tell apart at a distance and under the room lighting? Is the translucent core
   still visible? Does the game stay stable when an area loads several tier models (Valhalla holds all three)?
5. Optional: compare with a real Energy Cell (own items keep the green original) and the plain AP item.
