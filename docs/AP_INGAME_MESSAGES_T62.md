# In-game messages for Archipelago (T62)

**Status: research done (static only), nothing implemented.** F10 wants in-game text for Archipelago events ("Received X from
Player", "Sent Y to Player", the T26 Leviathan seed warning). E16 forbids DOL hooks except the DeathLink one (E33), and
E33 explicitly keeps in-game texts outside its exception. This document collects what the game offers, compares
mechanisms and proposes a decision (E39 in `SPEC.md`, proposed, needs user approval). Nothing here ran in Dolphin or
PrimeHack.

Regions: PAL `RM3P01` Rev 0 and NTSC-U `RM3E01` Rev 0, as in all DeathLink documents. Addresses are given as
PAL / NTSC-U.

**T63 corrections** (static re-check of both DOLs, `AP_INGAME_MESSAGES_T63.md` "Static check"): the PAL memo timer is
`hud+0x264` (NTSC-U `hud+0x260`; PAL `hud+0x260` is a u8 flag); info `0x14` is the text scale and must be set (1.2 as
in the game's own memos); the text pane keeps two more shallow references to the buffer (`pane+0x68`, `pane+0x74`), so
the buffer must stay unchanged until the memo timer is 0, not only for the display time; the invalid asset ID is
verified as `FFFFFFFF FFFFFFFF` (static initializer); a type 0 memo reads only info `0x00`, `0x04`, `0x0C`, `0x10`,
`0x14` and `0xE0`. T63 implemented mechanism A at a separate site in the player tick (the `bl` 16 bytes after the
DeathLink site), not A1 or A2. The text below is left as T62 wrote it except for the timer offsets.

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

Static analysis with headless Ghidra 12.2 of both DOLs (read-only copies with identical SHA-256), 2026-12-04. The
DOL has no symbols; names follow Prime 1 and describe the decompiled behaviour. Full evidence, the first eight
instruction words of every function and the raw query outputs are outside the repo in `MP3 Archi\ghidra_t62\`
(`T62_findings.md`, projects `proj3\mp3_{ntsc,pal}`). PAL functions were mapped from NTSC-U by masked byte patterns,
checked on the known pairs `add_power_up` and `incr_pickup`.

**Verified** = seen in decompiled or disassembled code of both regions. **Likely** = strong inference. Nothing here was
run.

### 3.1 Functions and globals

| Name | PAL | NTSC-U | Conf. |
| --- | --- | --- | --- |
| `g_SamusHud` (CSamusHud*, SDA) | `0x8067E70C` (`r13-0x40B4`) | `0x8067C0E4` (`r13-0x40DC`) | verified: written only by the HUD constructor and destructor |
| `g_MainStringTable` (`STRG_Main`) | `0x8068022C` (`r13-0x2594`) | `0x8067DC04` (`r13-0x25BC`) | verified |
| **`DisplayHudMemo(const wstring&, const SHudMemoInfo&)`**, static wrapper | `0x801C72E0` | `0x801C6480` | verified. Returns if `g_SamusHud` is 0, else tail call to the member. NTSC-U matches the open-prime-rando lead. |
| `CSamusHud::DisplayHudMemo` (cancels a deferred hint memo at `hud+0x46C`, then the core) | `0x801C7E7C` | `0x801C6F40` | verified |
| Memo core (switch on memo type, sets the text pane) | `0x801C8930` | `0x801C79F4` | verified |
| Memo update, per frame (timer PAL `hud+0x264` / NTSC-U `hud+0x260`, deferred `hud+0x46C`, queue `hud+0x370`) | `0x801C94C0` | `0x801C84A4` | verified |
| `DeferHintMemo(strg id, index, info)` | `0x801C7304` | `0x801C64A4` | verified, only the hint system calls it |
| `HudIsActiveMessageShown()` (`hud+0x614`) | `0x801C73B4` | `0x801C6554` | verified |
| `SHudMemoInfo` constructor (`0xE8` bytes) | `0x800CF884` | `0x800CF3C0` | verified |
| `wstring` from `const wchar_t*` (heap copy, refcount 1) `(ws*, src, maxLen = -1, scratch*)` | `0x80401230` | `0x803FF580` | verified |
| `wstring` destructor | `0x80404010` | `0x80402360` | verified (byte-identical copies exist; chosen by caller) |
| `CStringTable::GetString(ws* out, table*, int index)` | `0x803CF418` | `0x803CDB38` | verified |
| `CStringTable::GetString(ws* out, table*, const char* name)` | `0x803CF624` | `0x803CDD44` | verified |
| UTF-8 → `wstring` | `0x803CDF88` | `0x803CC6A8` | verified |
| `CScriptHUDMemo::AcceptScriptMsg` / `MEMO` loader | `0x80220CF0` / `0x8022143C` | `0x8021FC60` / `0x80220398` | verified (PAL loader by pattern) |
| Message box start (modal) | `0x8027A224` | `0x80278F10` | code verified, modality likely |
| Unused 200-byte SDK debug string (open-prime-rando's `message_receiver_string_ref`) | `0x805A6800` | `0x805A4200` | verified: only reference is SDK DVD code |

### 3.2 Vanilla chain for "X acquired"

Pickup → script connection → `CScriptHUDMemo` receives `ACTN`/`ZERO` → `AcceptScriptMsg`:

```
if (memo.msgType (+0x128) == 1 || memo.mode (+0x12C) == 2)
    MessageBoxStart(time, mgr, &memo.strgId (+0x130))          // modal box
else if (STRG loaded (+0x144))
    GetString(&ws, memo.table (+0x140), memo.index (+0x148));
    DisplayHudMemo(&ws, &memo.info (+0x40));                   // HUD memo
```

The loader confirms the patcher's property IDs: `0x9182250C` STRG asset, `0x4AB3B95B` message type at `+0x128`
(0 = HUD memo, 1 = modal box; the patcher writes 0), `0x1A26C1CC` display time (default 3.0), `0x2B4E290C` memo type
(1 → 1, 3 → 2 with priority `0x14`, else 0), `0x42087650` priority (default 1). Twelve other callers per region
(hyper mode, freeze, battery, logbook and scan messages) use `GetString(…, g_MainStringTable, "Name")` and the same
`DisplayHudMemo`.

### 3.3 Strings

- `rstl::wstring`, 12 bytes: `+0 const u16* data`, `+4 Rep* rep` (NULL = not owned; otherwise `{cap, refcount,
  chars}`), `+8 length` in UTF-16 units without the NUL. `rstl::string` has the same layout with `char`.
- STRG: `+0` version, `+4` string count, `+8` name count, `+0x14` sorted name table, `+0x1C` string pointers. Version
  2 or higher stores **UTF-8**; `GetString` converts it to UTF-16. MP3 paks store UTF-8 (matches `STRG.cs`).
- Markup found in the game's STRG data: `&just=center;`, `&just=left;`, `&push;`/`&pop;`,
  `&main-color=#RRGGBBAA;`. The parser was not traced.

### 3.4 `SHudMemoInfo` (`0xE8` bytes)

| Offset | Meaning | Conf. |
| --- | --- | --- |
| `0x00` | display time in seconds; copied to the memo timer (PAL `hud+0x264`, NTSC-U `hud+0x260`) and counted down per frame | verified |
| `0x04` | type: 0 status memo (text pane), 1/2 "active message" widgets (priority-gated, 2 has a one-slot queue), 3/4 hint memo | values verified, names likely |
| `0x08` | priority | verified |
| `0x0C` | bool, 1 in simple callers (likely "clear window") | likely |
| `0x10` | bool passed to the text reveal (likely "fade-in text") | likely |
| `0x14` | text scale (1.2 in the game's memos; T63) | verified |
| `0x18`–`0xB4` | optional sub-struct, present flag at `0xB4` | verified |
| `0xB8` | `rstl::string`, empty in simple callers | verified |
| `0xC8` / `0xD0` | asset IDs of a CAUD sound and a TXTR icon; invalid ID in simple callers | verified |
| `0xD8`–`0xE0` | sound-related float and two ints | likely |
| `0xE4` | flags (bit 1 tested) | verified |

A typical non-modal memo (NTSC-U `0x801DA528`, `0x80162494`) uses type 0, priority 1–10, `0x0C` = 1, `0x10` = 1, no
sub-struct, empty string, invalid asset IDs. The invalid ID is a BSS constant (PAL `0x805D08B8`, NTSC-U `0x805CE298`),
presumably all `0xFF` at run time (not read). This layout differs from Prime 1/2, so Randovania's 8-byte info block
does not apply.

### 3.5 Answers

- **Text from any RAM buffer: yes (code-verified, untested live).** `DisplayHudMemo` takes a `wstring`, not a STRG ID.
  The text must be **UTF-16BE**, NUL-terminated; markup is allowed. Either build an owned copy with the `wstring`
  constructor (heap allocation, freed by the destructor after the call) or pass a non-owned `{buf, 0, len}`. The HUD
  keeps a shallow reference at `hud+0x460`, so a non-owned buffer must not change until the memo has ended.
- **Length:** no limit in the memo code. Line and character limits of the text pane were not traced.
- **Duration and queueing:** time = info `+0x00`. Type 0 has no queue: a new memo replaces the current text at once,
  including a vanilla "acquired" text. Every call also cancels a pending deferred hint memo (`hud+0x46C`).
- **Ownership:** `g_SamusHud` exists while the HUD exists. The wrapper returns if it is 0; the core does nothing if the
  memo text pane `hud+0x22C` is 0. Whether these are set during cutscenes, map or pause is not known.
- **Modal paths to avoid:** message type 1 (`MessageBoxStart`) and the pause/front-end popups (`STRG_PausePopup`,
  `STRG_GenericPopup`). A type 0 memo never enters them.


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
| `0x80005634`–`0x80005734` | 256 B | base + `0x1500`, not in the list | none known | data candidate; together with the template tail before it `0x80005568`–`0x80005734` = 460 B (section 6) |
| `0x80005D20`–`0x80005D34` | 20 B | tail of the DeathLink run | DeathLink | too small |
| tails of copied templates (e.g. `0x80004A68`–`0x80004B34`, `0x80005568`–`0x80005634`) | 100–200 B each | would be copied to low memory if TRK ran | none | usable for data (TRK does not run); a copy would only overwrite low-memory vectors that TRK owns anyway |

The T56 evidence for the DeathLink run (no references, not copied, `.init` unchanged in 20 savestates) was collected
for the whole section; references into `0x80004B34`–`0x80004D34` must still be checked the same way before use
(section 9).

The open-prime-rando buffer (PAL `0x805A6800` / NTSC-U `0x805A4200`, an SDK debug string in `.data`) is not used:
the SDK DVD code still references it.

## 5. Candidate mechanisms

### A. Message mailbox and a fixed hook that calls `DisplayHudMemo` (recommended)

The client writes UTF-16BE text into a fixed buffer and a request into a mailbox line, in the same style as the
DeathLink mailbox (E35, `AP_DEATHLINK_T56.md` "Mailbox ABI 1"). A small hook, run once per frame, checks the request
and its gates and calls the native function. The client writes **data only**, never code (unlike Randovania).

Hook body, per frame:

1. Mailbox: `request_id != last_id`, `request_check == request_id ^ magic`, request not older than its lease
   (e.g. 60 counted frames, as E35). Otherwise return.
2. Gates (see below). On failure write `result = gate failed` and keep the request until its lease ends.
3. Busy check: the memo timer (PAL `hud+0x264`, NTSC-U `hud+0x260`) must be 0, so the hook never cuts off a vanilla "acquired" text or a previous
   AP message. Also skip while `HudIsActiveMessageShown()` and while a deferred hint memo is pending (`hud+0x46C`),
   because the call would cancel it.
4. Build a non-owned `wstring {buf, 0, len}` and an `0xE8`-byte info on the stack (zeroed, then time, type 0,
   priority 1, `0x0C` = 1, `0x10` = 1, invalid asset IDs copied from the BSS constant), call `DisplayHudMemo`.
   No heap allocation in the hook. The buffer stays unchanged until the client sees `last_id` and waits the display
   time (the HUD holds a reference at `hud+0x460`).
5. Write `last_id` and `result = shown`.

Gates:

- Hook side, cheap: `g_SamusHud != 0`, `[g_SamusHud+0x22C] != 0`, cinematic bit clear (T55 H5), state manager state
  (T55 H7), skip bit clear (T55 H8). The death gate H4 is not needed for a message.
- Client side, as T57: H4–H9 read on two consecutive polls with an advancing frame counter before writing a request,
  at most one message per display time plus 1 s, and no request within 2 s after a location check (lets the vanilla
  memo show first).

Hook site, to be decided in the implementation task:

- (A1) the **same call site as DeathLink** (`bl` at PAL `0x801505DC` / NTSC-U `0x8014FAE8`, player tick), with a small
  dispatcher that runs the message part and then the DeathLink part or the original routine. One patched instruction,
  but the DeathLink code would change, which needs T56's checks again.
- (A2) a **separate site** in a per-frame HUD path, e.g. the `bl` to the memo update (PAL `0x801C94C0` / NTSC-U
  `0x801C84A4`; its caller is not yet identified). DeathLink stays byte-identical; the HUD is alive by construction.

A2 is preferred if its caller is unique and called once per frame; otherwise A1.

Covers: received items, sent items (a client-side "Sent Y to Player" after the location check), seed warnings (T26,
T38), DeathLink notices ("Killed by Player"), connection state. One mechanism for all run-time texts.

### B. Per-location texts at patch time (no hook)

The patcher already sets each pickup's `MEMO` STRG. With the AP placements known at generation time, it can write a
dedicated STRG per location with a foreign item: "Sent Missile Launcher to Player 2". This is a pak change only, so it
is inside E16 and needs no new decision beyond the format (F10 "per-location texts"). Limits: player names and item
names must fit the memo pane; texts are fixed in the ISO; nothing for received items or warnings. Cost: one STRG per
such location (a few hundred bytes each in the area paks) and slot data for names.

### C. Overwrite text of a loaded STRG in RAM (no hook)

The client finds a loaded STRG in RAM (for example the AP placeholder `0xABCDABCDABCD000A` of an area, or a
`STRG_Main` entry) and overwrites its UTF-8 text with run-time text of the same or smaller length. A vanilla trigger
then shows it. Problem: there is no trigger for received items or warnings; only a pickup or a game event shows a
memo. It also needs the resource address, which moves with every area load, and races with the game reading the
string. It adds nothing to B for sent items and cannot do received items. **Rejected**, listed for completeness.

### Comparison

| | A mailbox hook | B patch-time STRG | C RAM STRG overwrite |
| --- | --- | --- | --- |
| Received items | yes | no | no |
| Sent items | yes | yes, at pickup | fragile |
| Warnings (T26, T38) | yes | no | no |
| DOL change | yes, needs an E16 exception | no | no |
| Client complexity | mailbox, gates, UTF-16 | none | resource search |
| Risk | hook context, allocation-free, timing | pane length | races, wrong resource |

**Proposal:** A (A2 if possible) as an opt-in option like DeathLink, plus B independently of A. See E39.

## 6. Size estimate

| Part | Instructions | Bytes |
| --- | --- | --- |
| Prologue, epilogue, saved registers | 12 | 48 |
| Mailbox check, lease, result write | 18 | 72 |
| Gates (HUD, pane, H5, H7, H8, busy checks) | 30 | 120 |
| Zero `0xE8` info on the stack and fill fields (`memset` call or loop, 8 stores) | 18 | 72 |
| `wstring` on the stack, length scan of the buffer | 10 | 40 |
| Call `DisplayHudMemo`, dispatcher back to the original routine | 8 | 32 |
| **Code total** | **~96** | **~384** (margin to 512) |
| Mailbox, two cache lines | – | 64 |
| Text buffer, 127 UTF-16 characters + NUL | – | 256 |

Placement: code in `0x80004B34`–`0x80004D34` (512 B), mailbox and buffer in `0x80005568`–`0x80005734` (460 B: the
tail of TRK template `0x1400`, which TRK only copies when it runs, plus the unlisted `0x1500` block). Same addresses in
both regions. Stack frame: about 0x130 bytes (`0xE8` info + `wstring` + saved registers), a little more than the
DeathLink frame; T56 measured enough room at the player tick.

## 7. Risks

| Risk | Mitigation |
| --- | --- |
| HUD pane or HUD missing in cutscenes, map, pause, elevators (unknown) | hook checks `g_SamusHud` and `hud+0x22C`; live test list 8.2 |
| An AP message replaces a vanilla "acquired" text or cancels a pending hint memo | busy checks on the memo timer, `hud+0x614`, `hud+0x46C`; client delay after a check |
| Buffer changed while the HUD still references it | client waits for `last_id` plus display time before writing again; hook rejects a request while its own memo is up |
| Calling from the player tick or HUD update is a context the game never used for memos | live test; A2 is closer to the HUD's own code |
| Unknown info fields (`0x0C`, `0x10`, `0x14`, `0xD8`–`0xE0`) produce no sound, wrong colour or no fade | copy the values of a vanilla type 0 caller; live test |
| Markup in player or item names (`&` characters) | client escapes or strips `&` and non-BMP characters |
| Text longer than the pane | client wraps or truncates; live test of a 127-character text |
| Zero run in use by something not yet seen (PrimeHack, cheats, TRK) | check all references and the run's bytes at run time in savestates, as T56 did; the patch tool verifies zeros before writing |
| Two hooks in one DOL (DeathLink and messages) | separate ranges and, with A2, separate sites; patch tool checks both |
| E16 broadened | opt-in YAML option; disc without the option keeps the current DOL |

## 8. Live verification plan (for the user)

Nothing in this section has run. It assumes a test build with the hook, made by a later implementation task, and
PrimeHack 1.0.9 with the T57 test profiles.

### 8.1 Debugger check before any build (optional, both regions)

Like T54: pause in free play, set a breakpoint on the player tick, write a UTF-16BE text to the buffer address, build
`wstring` and info in a stack area with the memory view, set `r3`/`r4` and call `DisplayHudMemo` (PAL `0x801C72E0`,
NTSC-U `0x801C6480`). Expect the text in the HUD memo area for the set time. Read `g_SamusHud` (PAL `0x8067E70C`,
NTSC-U `0x8067C0E4`) and `[g_SamusHud+0x22C]` in the states of 8.2 first: this answers the open HUD question without a
build.

### 8.2 With a hook build

| # | State | Expect |
| --- | --- | --- |
| 1 | Free play, standing | Text shown once, for the set time, no sound glitch |
| 2 | Morph Ball, Scan Visor, X-Ray, Command Visor | Text shown or request held until a gate passes |
| 3 | Directly after a vanilla pickup | AP text waits until the "acquired" text has ended |
| 4 | Cutscene, elevator, door load, room load | Request held, shown after it, or expired with a result code |
| 5 | Pause menu, map, logbook, HOME menu | Not shown while open; shown or expired afterwards |
| 6 | Ship cockpit | Held (T55 H6 behaviour) |
| 7 | Hypermode, corruption | Shown or held, no change to the HUD state |
| 8 | Ten messages in a row | One after another, none cut off, no memory growth |
| 9 | Long text (127 characters), markup characters in a name | Wrapped or truncated, no crash |
| 10 | Savestate with a pending request | At most one extra display within the lease |
| 11 | Hint memo pending (scan hint) | Hint not lost |
| 12 | 30 minutes of play with messages | No crash; `.init` ranges unchanged |
| 13 | NTSC-U with MP3Update, PAL Deflicker on/off | Same results |

Pass criterion: 1, 3, 4, 5, 8, 12 and 13 on both regions. Any crash ends the test and goes back to analysis.

## 9. Open questions

1. Caller of the memo update (A2 hook site) and whether it runs once per frame.
2. HUD and pane state during cutscenes, map, pause (8.1).
3. Exact meaning of info `0x0C`, `0x10`, `0x14`, `0xD8`–`0xE0`; which sound plays.
4. Pane line and character limits; markup parser.
5. Run-time value of the invalid asset ID constant (PAL `0x805D08B8`, NTSC-U `0x805CE298`).
6. References into the proposed zero runs (same checks as T56 for its run).
