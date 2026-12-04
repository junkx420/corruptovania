# T44 GameState flag-block selector

T14 found that a word in the current GameState's world table points to the flag block that gained the
Docking Bay 5 flag on PAL ([T14](AP_FLAG_BLOCK_T14.md)). T44 derives that selector statically for PAL and
NTSC-U Rev 0 and adds it to the client in shadow mode. The client still sends what the signature scan with
OR merge finds (E8, E26). The live checks below decide whether the selector may replace the OR merge.

## Static evidence

Sources are read-only copies of the Rev 0 `main.dol` files in the T62 Ghidra projects, queried headless with
`-noanalysis -readOnly`. Query files and raw outputs are in `ghidra_t62\t44\` and `ghidra_t62\out\t44_*.txt`
outside the repository. **Verified** means seen in the disassembly or decompilation of both regions.

| Function | PAL | NTSC-U | Content | Conf. |
|---|---|---|---|---|
| GameState pointer | `0x80680234` | `0x8067DC0C` | `GS`, already used by `client/game.py` (T02) | verified (live PAL) |
| World record lookup | `0x800BB64C` | `0x800BB258` | Loads count from `GS + 0x18` and data from `GS + 0x20`, walks `0x38`-byte records (`mulli r0,r0,0x38`) and compares their first two words with the MLVL ID. Appends a new record if none matches. The 24 leading instructions are byte-identical except for branch targets | verified |
| Current world record | `0x800BBA48` | `0x800BB654` | `lookup(GS, GS + 0x08)`: the record of the current world | verified |
| Set current world | `0x800BBA7C` | `0x800BB688` | `lookup(GS, id)`, then store `id` to `GS + 0x08` | verified |
| Vector reserve | `0x800BC6D8` | `0x800BC2E4` | Called with `GS + 0x18` and `count + 1` before appending | verified |
| Record constructor | `0x802CA148` | `0x802C8AC0` | Fills the record. `+0x14` = new `0x420`-byte object, `+0x18` its reference count | verified |
| Flag block constructor | `0x8022A308` | `0x80229264` | Object `+0x00` = MLVL ID, `+0x14` byte 0, `+0x18` = `0x400`, then zeroes `0x400` bytes from `+0x1C` | verified |

`GS + 0x18`, `+0x1C` and `+0x20` form an `rstl::vector` (count, capacity, data). One record:

| Offset | Content |
|---|---|
| `+0x00` | MLVL ID (`u64`) |
| `+0x08` | `2` (`u32`) |
| `+0x0C`, `+0x10` | Counted pointer to a `0x28`-byte object |
| `+0x14`, `+0x18` | Counted pointer to the flag block. `[record + 0x14]` is `W` of `client/flag_block.py` |
| `+0x1C`, `+0x20` | Counted pointer to a `0x78`-byte object built from the MLVL ID |
| `+0x28`, `+0x2C` | Default value copied from static data |
| `+0x30`, `+0x34` | Counted pointer to a `0x3C`-byte object |

The flag block constructor matches the client's signature at `W` (MLVL ID, `0x400` at `W + 0x18`, flags from
`W + 0x1C`). The allocation is `0x1C + 0x400` bytes rounded up to `0x420`; `0xEAEAEAEA` at `W - 4` is the
allocator's guard. The descriptor at `W + 0x08` and the SAVW object at `W + 0x10` are filled in later, so a
record can exist before its block passes the client's signature check.

Selector, identical on both regions:

```
GS     = [game_state_pointer]           (PAL 0x80680234, NTSC-U 0x8067DC0C)
world  = u64 [GS + 0x08]
count  = [GS + 0x18], capacity = [GS + 0x1C], data = [GS + 0x20]
record = data + i * 0x38 with u64 [record] == world, i < count
W      = [record + 0x14]
```

The counted pointers make a copied record share its block. The secondary valid copies seen in T14 are separate
allocations, so they belong to other record instances, probably another GameState kept for saving or the save
slots. This explains why T14 also found references to copy `C` outside the current GameState. **Likely**, not
traced.

## Client: shadow mode

`client/flag_selector.py` resolves the chain above for the polled world and validates the block with the
finder's full signature and plausibility checks, before and after reading its flags. It is off by default.
Turn it on with `--flag-selector-shadow` or `/selector on`. `/selector` and `/blocks` show the counts per
outcome. It runs after the poll has reported its checks and never changes what the client sends.

| Outcome | Meaning |
|---|---|
| `match` | The rooted block is one of the scanned blocks and equals the OR result byte for byte |
| `differs` | The rooted block is scanned, but bytes differ. `only_or` lists locations only the OR result has, for example from a stale copy. `only_rooted` should stay empty. A difference in relay bytes without locations, like Valhalla byte 35 in T14, is logged at info level |
| `rooted_not_in_scan` | The chain points to a valid block the scan missed |
| `scan_missing` | The scan found no block, the chain did |
| `fallback` | The chain is unusable: no GameState, world changed under the read, implausible count/capacity/pointer, world not in the table, no block pointer, failed signature or content check, unreadable address |

Every outcome change is logged once (warning when locations differ or the scan and chain disagree) and written
to the learning log as a JSON line with `"type": "selector_shadow"` while learning mode is on. Which relay
bytes differ does not count as a change, only whether any do. A lost connection still goes to the poll loop;
every other memory error becomes a silent `fallback`, and any other exception in the shadow is counted as
`error` and logged at debug level. The fake-memory tests in
`test/test_client_flag_selector.py` cover block relocation, GameState and table relocation after a load, a
stale copy with an extra flag, world changes, cold boot with an empty or partly filled table, unreadable and
implausible pointers, NTSC-U, and that the checks sent are identical with the shadow on and off.

The read-only probe (`apworld/tools/live/flag_block_probe.py`) now adds `rooted`, `rooted_record`,
`rooted_reason` and `rooted_locations` to every `snapshot` and in-game `watch` sample, and `--references`
lists the world table on NTSC-U as well.

## Live checklist

Run with the user as operator, one emulator at a time, on a disposable profile with the user's settings. Start
the client with `--flag-selector-shadow`, keep the learning log, and record each step with a probe `snapshot`.

1. PAL PrimeHack, load a save in Norion. `/selector` shows `match`, and the rooted address is one of the
   `/blocks` entries. Travel to a second world and confirm `match` there.
2. Collect a pickup. The check is sent once and the shadow stays at `match`.
3. Save, collect another pickup, return to the menu and load that save. Expect a new `game_state` or
   `record` in the log, the second pickup clear in the rooted block, and no `only_or` entries.
4. Close the emulator, start it again (cold boot) and load the save. Early `fallback` outcomes are allowed;
   they must turn into `match` once in game.
5. Load a second save with different flags in the same world (another AP room with an unchecked location,
   or an older save) right after the first. Compare `only_or` with the known pickup state. This is the stale
   copy case that decides between OR and rooted selection.
6. Load a savestate, then die and continue. The rooted block stays valid or falls back, and never shows
   `only_rooted`.
7. Repeat steps 1, 2, 3 and 5 on NTSC-U (`RM3E01`).
8. Collect every `selector_shadow` record that is not `match` and attach it to T44 with the probe output.

The selector may become the source of checks only if steps 1–7 show no `only_rooted`, no `rooted_not_in_scan`,
no `scan_missing` while in game, and `only_or` entries exclusively from known stale copies.
