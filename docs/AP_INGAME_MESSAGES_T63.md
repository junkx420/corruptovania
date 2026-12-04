# In-game messages (T63, SPEC E39)

**Status: implemented and tested offline, not run in Dolphin or PrimeHack.** Mechanism A of
[T62](AP_INGAME_MESSAGES_T62.md): a mailbox in `.init` and a DOL hook that calls the game's own `DisplayHudMemo` with a
UTF-16BE text in RAM. Opt-in through the YAML option `ingame_messages` (default off). Mechanism B (patch-time "Sent"
STRGs) is not built: the client's "Sent X to P" covers it at run time and B would change every area pak.

E39 (4) asks for the T62 8.1 debugger check before a build. That check is live and has **not** run; the live checklist
below starts with it.

Regions: PAL `RM3P01` Rev 0 and NTSC-U `RM3E01` Rev 0. Addresses are PAL / NTSC-U.

## Files

| File | Content |
| --- | --- |
| `apworld/metroidprime3/patcher/message_hook.py` | addresses, ABI, checked-in hook bytes, install and check |
| `tools/prime3_patcher/messages/hook.s`, `build_hook.py` | source and assembler script (Keystone, development only; `--check` compares with the checked-in bytes) |
| `apworld/metroidprime3/client/messages.py` | queue, gates, mailbox writer |
| `apworld/metroidprime3/test/test_message_hook.py` | hook in the PowerPC interpreter, install, patch tool, real DOLs and MEM1 dumps |
| `apworld/metroidprime3/test/test_client_messages.py` | client against the real hook bytes in a fake game |

## Static check (both DOLs, read only)

All T62 addresses were checked again in the Ghidra projects of T62; corrections are noted at the top of the T62 doc.

| Item | PAL | NTSC-U |
| --- | --- | --- |
| `DisplayHudMemo(const wstring&, const SHudMemoInfo&)`, static wrapper | `0x801C72E0` | `0x801C6480` |
| `g_SamusHud` | `0x8067E70C` | `0x8067C0E4` |
| Memo timer (f32, never negative) | `hud+0x264` | `hud+0x260` |
| Memo window / text pane (pointers) | `hud+0x228` / `hud+0x22C` | same |
| Memo text (`rstl::wstring`, shallow copy) | `hud+0x460` | same |
| Deferred hint memo (pointer, cancelled by every call) | `hud+0x46C` | same |
| Active message shown (u8) | `hud+0x614` | same |

A type 0 memo reads only info `0x00` (time), `0x04` (type), `0x0C` (1: the pane gets the caller's buffer), `0x10`
(reveal), `0x14` (text scale, 1.2 in the game's memos) and `0xE0`. It uses no floating point argument register. The
wrapper's `wstring` with `rep` = 0 is copied shallowly into `hud+0x460`, `pane+0x68` and `pane+0x74`; all three are
reset to `L""` when the memo timer reaches 0. So the text buffer must not change before the timer is 0.

## Hook site

The `bl` 16 bytes after the DeathLink call site in the player tick:

| | PAL | NTSC-U |
| --- | --- | --- |
| Call site | `0x801505EC` | `0x8014FAF8` |
| Original word → target | `48007FE5` → `0x801585D0` | `48007F75` → `0x80157A6C` |
| New word (`bl 0x80004B34`) | `4BEB4549` | `4BEB503D` |

It is in the same basic block as the DeathLink site, so it runs whenever DeathLink's runs (T55: once per frame in free
play). At entry `r30` = CPlayer, `r31` = state manager, `r3`/`r4`/`f1` = arguments of the original routine. The hook
calls the original routine first with them unchanged. After the call the tick reloads `f1`, `r3`, `r4` and reads no
CR, so the hook uses only volatile registers and CR0, and no floating point instruction.

DeathLink stays byte-identical. Its install check covers this call as the last word of its context, so the patch tool
installs DeathLink first and the message hook second; the other order is refused.

## Layout (same addresses in both regions)

| Range | DOL file offset | Content |
| --- | --- | --- |
| `0x80004B34`–`0x80004D34` | `0xC34`–`0xE34` | hook code, 128 instructions (512 bytes) |
| `0x80005580`–`0x800055C0` | `0x1680`–`0x16C0` | mailbox |
| `0x800055C0`–`0x800056C0` | `0x16C0`–`0x17C0` | text buffer, UTF-16BE, 127 characters + NUL |

Both ranges were zero and unreferenced in both DOLs (T62 section 4, T63 scan of branch targets, data words and
`lis`/offset pairs). They do not overlap the DeathLink run or PrimeHack 1.0.9's own `.init` patches. The patch tool
checks every original word before it writes (zero ranges, call context, first words of the original routine and of
`DisplayHudMemo`).

## Mailbox ABI 1

| Offset | Writer | Field |
| --- | --- | --- |
| `+0x00` | patch tool | magic `0x4D33544D` ("M3TM") |
| `+0x04` | patch tool | version `0x00010040` (ABI 1, 0x40 bytes) |
| `+0x08` | hook | `last_id`: last request ID taken |
| `+0x0C` | hook | result: 0 none, 1 shown, 2 expired |
| `+0x10` | hook | first closed gate at the last try (0 = all open) |
| `+0x14` | hook | frame counter when shown |
| `+0x20` | client | request ID (0 = no request); written last |
| `+0x24` | client | check word = request ID xor magic |
| `+0x28` | client | issue frame (state manager frame counter) |
| `+0x2C` | client | duration in seconds, f32 bits; 1.0–10.0, else 4.0 |

Per frame the hook takes a request if the ID is not 0, the check word matches, the ID differs from `last_id`, and at
most 300 frames passed since the issue frame (lease, E35). A request older than the lease gets result 2. Otherwise it
tests the gates in order and stores the first closed one; the request stays until its lease ends.

| Gate | Condition (open) |
| --- | --- |
| 1 | `g_SamusHud` is a word aligned MEM1 pointer |
| 2 | memo window and text pane are not 0 |
| 3 | memo timer is 0 (no memo up) |
| 4 | no active message (`hud+0x614`) and no deferred hint memo (`hud+0x46C`) |
| 5 | T55 H5: cinematic bit clear |
| 6 | T55 H7: state 0, load stage 6, no transition |
| 7 | T55 H8: no cutscene skip |

With all gates open the hook writes result 1, the frame and `last_id` (in this order), then makes the last text unit
NUL, measures the text, builds `wstring {buffer, 0, length}` and the info fields on its stack frame and calls
`DisplayHudMemo`. One ID is shown at most once; a savestate loaded within the lease can show it once more (as E35).

## Client

- Only with the slot data `ingame_messages` true and after the running game is verified: game ID, revision 0, seed ID
  of this slot, the hook's call, code and mailbox magic. Otherwise nothing is written and the status line says why.
- Texts: "Received X from P" for items of other players received while connected (not for the list sent at
  connect, not for own items), "Sent X to P" for this slot's items found for another player (PrintJSON `ItemSend`,
  not for item links this slot is in), and the T26 Leviathan and T38 Olympus warnings. Printable ASCII only, `&` → `+`,
  at most 127 characters.
- Queue: warnings first (8 s), items 4 s; at most 24 waiting; more than 6 of one kind fold into "Received N more
  items (see the client)".
- A request is written only if the T55 gates were open on two polls in a row with an advancing frame counter, the
  HUD's memo area is free (same checks as gates 2–4, and the HUD no longer holds the text buffer), the last message's
  time plus 1 s has passed and no location was checked in the last 1.5 s. The text is written before the request; the
  request ID last.
- Order of a poll: items, checks and DeathLink first, then one message step. A read error costs only the message step.
- A request not taken in 10 s (pause, menus, loading) is withdrawn and queued again. An expired request is retried
  up to three times. An unexpected mailbox (savestate, reset) makes the client start over without losing the message.
- A message older than 120 s is dropped (counted as skipped). A read or write error, or any other error in the
  message step, costs only that step: the message stays queued and the rest of the poll is not touched.

## Offline verification

- Hook: the checked-in bytes match `hook.s` assembled with Keystone 0.9.2 (`build_hook.py --check`, both regions).
- `test_message_hook.py` (both regions): every branch target, register contract (non-volatile GPRs, LR, CR2–CR7,
  `r3`/`r4`/`f1` of the original call), stack alignment, each gate, bad pointers, lease, savestate, duration and text
  length limits, cache operations, both hooks together in one memory, install checks of every original word,
  patch data, `build`, the CLI and Open Patch. With `MP3_PAL_EXTRACTED` / `MP3_NTSC_EXTRACTED` the install runs on the
  real DOLs; with `MP3_T63_MEM1` the hook runs on five PAL MEM1 dumps of T57b savestates (free play, Valhalla).
- `test_client_messages.py`: the client against the real hook bytes in the interpreter (PAL and NTSC-U): delivery,
  spacing, warnings, gates (pause, scan, cutscene, skip, cockpit, busy HUD), expiry and retry, withdraw, savestates,
  no hook, changed hook, other seed, DeathLink not delayed.
- Test ISOs (outside the repository, `MP3 Archi\t63_messages\iso`), built with the patch tool from a generated seed
  (Samus with `death_link` and `ingame_messages`, plus ChecksFinder): PAL and NTSC-U have both hooks; a PAL build
  of the same patch data without `ingame_messages` differs from the PAL build with it only inside the message hook's
  patch ranges (415 bytes). Compared with the original DOLs, nothing else changed outside the two hooks except the
  seed ID and the randomizer's own changes (44 bytes, the same with and without the option).

## Live checklist (operator: the user; PrimeHack 1.0.9, T57 profile)

1. **8.1 debugger check (E39 (4)), PAL first.** In free play pause emulation, read `g_SamusHud` (`0x8067E70C`) and
   `[hud+0x22C]`, `[hud+0x264]`. With the T63 ISO and emulation still paused (the lease is 300 frames), write a
   request by hand in the memory view, mailbox `0x80005580`: text `00 48 00 69 00 00` ("Hi") at `0x800055C0`, `+0x2C`
   = `40800000`, `+0x28` = the word at `0x805C780C` (frame counter), `+0x24` = `4D33544C` (ID 1 xor magic), `+0x20` =
   `00000001`. Continue: expect "Hi" in the memo area for 4 s, `+0x08` = 1 and `+0x0C` = 1.
2. Start server and client with the T63 seed (`t63_messages\seed`), connect, check the status line "In-game
   messages: on".
3. Send an item from the ChecksFinder slot: "Received … from Finder" appears once, no sound glitch.
4. Collect a pickup holding the other player's item: the game's own text first, then "Sent … to Finder".
5. Repeat 3 in pause, map, scan visor, a door load and the ship cockpit: nothing while there, shown afterwards.
6. Send ten items quickly: one after another, none cut off, a summary line after six.
7. Load a savestate with a message on screen and one waiting: no crash, at most one repeat.
8. Repeat 1–3 on NTSC-U (`g_SamusHud` `0x8067C0E4`, timer `hud+0x260`, state manager `0x805C4F70`), with DeathLink
   enabled in the same seed; one DeathLink each way still works.

Any crash ends the test; send the log and, if possible, a savestate.

## Risks and open points

- The 8.1 check (E39 (4)) has not run. Whether the HUD accepts a memo from the player tick in every state is unproven.
- Once per frame of the player tick is measured (T55), not proven statically (virtual call).
- `HudClearMemo(1)` sets the memo timer to 1.0 and `hud+0x34` == 4 with an active message freezes it; both only delay
  the next message (gate 3), they cannot cut one off.
- No NTSC-U savestates exist; NTSC-U is covered by the interpreter and the real DOL only.
- The text pane's line and character limits are not traced; long names are truncated to 127 characters.
