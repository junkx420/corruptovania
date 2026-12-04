# In-game messages for Archipelago (T62)

**Status: research draft, nothing implemented.** F10 wants in-game text for Archipelago events ("Received X from
Player", "Sent Y to Player", the T26 Leviathan seed warning). E16 forbids DOL hooks except the DeathLink one (E33), and
E33 explicitly keeps in-game texts outside its exception. This document collects what the game offers, compares
mechanisms and proposes a decision (E39 in `SPEC.md`, proposed, needs user approval). Nothing here ran in Dolphin or
PrimeHack.

Regions: PAL `RM3P01` Rev 0 and NTSC-U `RM3E01` Rev 0, as in all DeathLink documents. Addresses are given as
PAL / NTSC-U.

## 1. How pickups show their text today (patcher)

Vanilla and randomized pickups do not call a text function themselves. Each pickup location in an area's script layer
has a **HUD memo script object** (`MEMO`) that the pickup triggers through a script connection. The memo object holds a
STRG asset ID (8 bytes, MP3 uses 64-bit asset IDs) and shows the string of that asset on the HUD.

`tools/prime3_patcher/MP3Randomizer` changes texts only at patch time:

| What | Where | Effect |
| --- | --- | --- |
| Memo text | `PickupPatches.cs:99` | Property `0x9182250C` of the pickup's `MEMO` object gets the new item's STRG ID (`Item.memo`). |
| Memo type | `PickupPatches.cs:100-110` | With `should_modify_hud_type`, property `0x4AB3B95B` becomes 0. For `SpecialFunction` locations also `0x2B4E290C` = `0x35E07A31` and `0x1A26C1CC` = 3.0f. Property names are not in the code; per the Retro script templates these are most likely the message type, a sound/asset reference and the display time (unverified). |
| Strings | `STRGModificationData.cs` | Replacement STRG assets with fixed English texts, one per item ("Missile Expansion acquired!"). The AP item uses a synthetic STRG `0xABCDABCDABCD000A` with the text `Archipelago-Item` (`Item.AP_ITEM_TEXT`). |
| Encoding | `STRG.cs:81` | Strings are written as null-terminated **UTF-8**. |
| Dependencies | `PickupPatches.cs:51`, `MP3Dependencies.cs:1572` | The area's dependency list gets the STRG, so the resource is loaded with the area. |

Consequences:

- The text of a pickup is fixed when the ISO is built. The patcher knows the seed's placements, so it **can** already
  write "Sent Missile to Player 2" into per-location STRGs at patch time without any code change in the game (F10's
  "per-location texts"). This needs one STRG per AP location with a foreign item and the player names from slot data;
  no hook is involved.
- Received items and client warnings have no script object that could show them. Script objects only fire on game
  events in a loaded area. For text that the client decides at run time, the game must be made to show it.

## 2. Precedent: Randovania for Prime 1 and Prime 2

Randovania's Dolphin multiworld (Prime 1 and Echoes) shows "Received {item} from {player}." with a DOL patch
("remote execution"), read from source on 2026-12-04:

- `open-prime-rando` `src/open_prime_rando/dol_patching/all_prime_dol_patches.py`, `apply_remote_execution_patch()`:
  a hook at a per-frame CStateManager function (`update_hint_state` in its tables) checks a pending byte at
  `CStateManager+0x2`, returns if zero or while a cutscene runs, otherwise executes a body of at most 420 bytes that the
  client writes, and clears the byte.
- `call_display_hud_patch()`: the body builds a `wstring` on the stack from a fixed RAM buffer
  (`message_receiver_string_ref`) and calls `display_hud_memo` with an info block
  `{float time = 8.0; u8 clearMemoWindow = 1; u8 fadeOutOnly = 0; u8 hintMemo = 0; u8 fadeInText = 1; u32 unk = 9}`.
- `randovania/game_connection/connector/prime_remote_connector.py`: text is UTF-16BE, cut to `max_message_size - 6`
  (194 bytes), null-terminated, padded to 4. The client waits 4 s between messages and sends only while no operation
  is pending.
- **Corruption:** `open-prime-rando` `dol_patching/corruption/dol_versions.py` has `string_display = None` for every
  version and a `FIXME`. A commented-out block for NTSC "v3.436" (our NTSC-U Rev 0: its `game_state_pointer`
  `0x8067DC0C` and `cstate_manager_global` `0x805C4F70` are the values in `AP_MEMORY_MAP.md`) lists
  `display_hud_memo = 0x801C6480`, `message_receiver_string_ref = 0x805A4200`, `max_message_size = 200`. Randovania has
  no Corruption connector. These values are unverified leads; section 3 checks them.

Randovania lets the client write executable code. That is a larger trust and stability surface than this project's
fixed hook with a data-only mailbox (E35), and this proposal does not copy it.

## 3. Game functions (Ghidra)

*Pending: results of the static analysis of both DOLs.*

## 4. Free space

The DeathLink hook fills its zero run (`AP_DEATHLINK_T56.md`, "Free space"): code `0x80005940`–`0x80005C98`, data
up to `0x80005D20`. Only `0x80005D20`–`0x80005D34` (20 bytes) remain there. A message hook needs another place.

`.init` (text section 0, `0x80004000`–`0x800066C0`) has the same size in both DOLs and differs in 116 bytes (code
addresses inside TRK functions); all zero runs of at least 96 bytes are at the same addresses in both regions
(scratch script, 2026-12-04). `.init` holds the MetroTRK vector templates at base `0x80004134` + `n`. TRK copies
`0x100` bytes for the offsets `100 … 900, C00, D00, F00, 1300, 1400, 1700`, and only when TRK runs (BI2 debug flag
2–4, it is 0 on both discs). Ranges outside every copied offset are not touched by that copy either:

| Range | Size | Relation to TRK | Other users | Verdict |
| --- | --- | --- | --- | --- |
| `0x80004B34`–`0x80004D34` | 512 B | base + `0xA00`…`0xC00`, offsets `A00` and `B00` are not in the copy list | none known (PrimeHack 1.0.9 uses `0x80004290`, `0x80004380`, `0x80005880`) | **best candidate**, same address in both regions |
| `0x80005634`–`0x80005734` | 256 B | base + `0x1500`, not in the list | none known | second candidate |
| `0x80005D20`–`0x80005D34` | 20 B | tail of the DeathLink run | DeathLink | too small |
| tails of copied templates (e.g. `0x80004A68`–`0x80004B34`, `0x80005568`–`0x80005634`) | 100–200 B each | would be copied to low memory if TRK ran | none | usable, but less clean |

The T56 evidence for the DeathLink run (no references, not copied, `.init` unchanged in 20 savestates) was collected
for the whole section; references into `0x80004B34`–`0x80004D34` must still be checked the same way before use
(section 8).

## 5. Candidate mechanisms

*Pending section 3.*

## 6. Size estimate

*Pending.*

## 7. Risks

*Pending.*

## 8. Live verification plan for the user

*Pending.*
