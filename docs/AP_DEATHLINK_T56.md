# DeathLink hook for PAL and NTSC-U Rev 0 (T56)

**Status: done for an experimental beta (E36).** T56a built the hook and checked it offline. T56b ran it in PrimeHack 1.0.9 on PAL and NTSC-U Rev 0: all 18 regular requests killed, see [T56b results](#t56b-results). **Difficulty 2 was only simulated.** E36 accepts that for a beta and moves the real check to T58. The checklist points not run move to T57. The sections before the results describe T56a, where "offline" means that nothing had run in an emulator.

The design in the first three sections was fixed before the code was written. Afterwards only the addresses of record and mailbox moved by 32 bytes, to make room for the code. Inputs: [T54](AP_DEATHLINK_T54.md), [T55](AP_DEATHLINK_T55.md), E33 and E34.

## Where the hook belongs

`main.dol` is changed in one place today, the Python patch tool in `apworld/metroidprime3/patcher/`. The C# `MP3Randomizer` only reads and writes paks and never opens the DOL.

| Order in `build.patch_iso` | Change to `main.dol` | Region |
| --- | --- | --- |
| 1 | `deflicker_pal.apply_deflicker`, 4 × 7 bytes of data | PAL, optional |
| 1 | `hpatchz` with `MP3Update/main.hdiff`, 4 × 7 bytes of data | NTSC-U, optional |
| – | MP3Update proper changes ten paks, not the DOL | NTSC-U, optional |
| 2 | `seed_id.write_seed_id_to_dol_file`, 16 bytes of data | all |
| 3 **new** | `deathlink_hook.install_hook_in_dol_file` | PAL, NTSC-U, only with `death_link` |

The hook therefore lives next to these modules as [deathlink_hook.py](../apworld/metroidprime3/patcher/deathlink_hook.py). The operator approved this place and a small change to `open_patch.py` on 2026-12-01. The readable source and the assembler script are in [tools/prime3_patcher/deathlink](../tools/prime3_patcher/deathlink/).

## Free space

Code, request record and mailbox use the **same addresses in both regions**, inside `.init` (DOL text section 0), in a 1024-byte run of zeros at `0x80005934`–`0x80005D34`. Zero bytes alone prove nothing. Two of the three larger zero runs in this section are in use by PrimeHack.

| Range | Content |
| --- | --- |
| `0x80005940`–`0x80005C98` | Code, 856 bytes (limit 864) |
| `0x80005CA0`–`0x80005CE0` | Request record (`0x38` bytes), H11 switch, one unused word |
| `0x80005CE0`–`0x80005D00` | Mailbox line written by the hook |
| `0x80005D00`–`0x80005D20` | Mailbox line written by the client |
| the rest of the run | Left zero |

Code, record and the two mailbox lines share no 32-byte cache line.

**What the run is.** `.init` holds the vector table of the MetroTRK debugger. Its base is `0x80004134` (the text `Metrowerks Target Resident Kernel`), and the template of exception vector `n` is at base + `n`. The run is base + `0x1800` to base + `0x1C00`. These exceptions do not exist on this CPU, and the linker left the space empty.

| Question | Evidence | Result |
| --- | --- | --- |
| Direct references | All `bl`/`b`/`bc` targets, all data words, all code words, and every `lis` with a following `addi`/`ori`/load/store in both DOLs | Nothing points into the run. The only `.init` references are `memcpy`, `memset`, the startup code, TRK functions, the copy tables, and the two in the next row. |
| `lis rX, 0x8000` users | All displacements from `0x3F00` to `0x7FFF` in both DOLs | `0x4000`, `0x4134`, `0x661C`, `0x66A0`, `0x6E70`, `0x6EA0`. `0x4000` is the section start in the RSO loader and a branch of `OSInit` that needs an arena symbol in MEM2, which this game does not have. |
| TRK copies the table | `TRK_copy_vectors` (PAL `0x804BBD44`, NTSC-U `0x804BA038`) copies `0x100` bytes per entry of the offset list at `0x805A2F38` / `0x805A0928` | The list is `100 200 300 400 500 600 700 800 900 C00 D00 F00 1300 1400 1700`. The last copy ends at base + `0x1800`, exactly where the run starts. TRK also starts only with BI2 debug flag 2 to 4. It is 0 on both discs. |
| RSO modules | All exports of `selfile.sel` on both discs | `.init` exports only `memcpy` and `memset`. |
| Startup copy | `_rom_copy_info` | Source and destination of `.init` are equal, so nothing is copied. |
| BSS, stack, arena | DOL header, startup code | BSS `0x805C2E00`–`0x80686A04` (PAL), `0x805C0800`–`0x806843A4` (NTSC-U). Stack and arena start above. The run is below all of them, and inside a section that the loader fills on every boot. |
| MP3Update | [T35](AP_MP3UPDATE_PAL.md) | Changes paks only. |
| Disable Deflicker | T35 and the builds below | Four data ranges above `0x805A0000`. |
| Seed ID | [seed_id.py](../apworld/metroidprime3/patcher/seed_id.py) | 16 data bytes above `0x80580000`. |
| PrimeHack 1.0.9 | All code addresses in `PrimeHack/Mods/*.cpp` and `*.h` for the standalone discs, same addresses in 1.0.7, 1.0.8 and master | **PrimeHack uses `.init` zero runs itself:** `0x80004290`–`0x800042A4` (bloom), `0x80004380`–`0x800043A0` (noclip), `0x80005880`–`0x800058A8` (control state). The last one is in the zero run that T09 listed as 1228 free bytes. The hook starts 152 bytes behind it (control state ends at `0x800058A8`). No PrimeHack patch touches the hook site, the tick method or the wrapper. Its scratch zone `0x80687000` / `0x80684800` is at the low end of the stack. |
| Dolphin | Gecko handler `0x80001800`–`0x80003000`, game INI files of Dolphin and PrimeHack | No overlap. |
| At run time | `.init` in the 20 savestates decoded in T55 (17 PAL, 3 NTSC-U, four worlds) | Every byte of `.init` still equals the disc, including the whole run. The PrimeHack addresses above are unpatched there, too, so these states do not show its patches at work. |

**Not provable offline (T56b):** that nothing writes to the run during long play, in HOME menu or after a soft reset, and that a cheat the player adds does not use it.

Stack use is 96 bytes for the hook plus what the wrapper needs. The T54 and T55 debugger calls already placed a 128-byte frame at the same spot. At the call site `r1` was `0x80698000` (PAL) with the stack bottom at `0x80686A20`.

## Mailbox ABI 1

Big-endian, 64 bytes at `0x80005CE0`, 32-byte aligned. Each half is one cache line with one writer.

| Offset | Writer | Field | Meaning |
| --- | --- | --- | --- |
| `+0x00` | DOL | magic | `0x4D33444C` (`M3DL`) |
| `+0x04` | DOL | version | `0x00010040`: ABI 1, size `0x40` |
| `+0x08` | hook | `last_id` | Last request the hook has consumed, 0 after boot |
| `+0x0C` | hook | `result` | Outcome of `last_id` |
| `+0x10` | hook | `gate_frames` | Consecutive gated frames, 0 to 30 |
| `+0x14` | hook | `gate_frame` | Frame counter at the last gated execution |
| `+0x18` | hook | `gate_fail` | 0, or the number of the first failed gate at the last execution (1 to 9, 11). Diagnostics only. |
| `+0x1C` | hook | `gate_time` | Time base at the last gated execution |
| `+0x20` | client | `request_id` | 0 = no request |
| `+0x24` | client | `request_check` | `request_id ^ 0x4D33444C` |
| `+0x28` | client | `issue_frame` | `SM+0x29C` when the client decided |
| `+0x2C` | – | reserved | 0 |

| `result` | Meaning |
| --- | --- |
| 0 | nothing consumed since boot |
| 1 | firing: the wrapper was entered and has not returned |
| 2 | fired, the alive bit was still set afterwards (the request had no lethal effect) |
| 3 | fired, the alive bit was clear afterwards |
| 4 | expired: consumed without a call |

**Rules.**

1. **Publish.** With `request_id == 0`: write `issue_frame`, then `request_check`, then `request_id`, each as one aligned 4-byte write. The hook ignores a request whose check word does not match, so a torn update cannot fire.
2. **IDs.** Nonzero, never used twice in a client process, not equal to the current `last_id`. Choose the first one at random.
3. **Consume.** The hook writes `result` before `last_id`, and both before the wrapper call. An ID equal to `last_id` is ignored. One ID therefore fires at most once, even if the call kills or the client never clears the field. Read both words in one 8-byte read.
4. **Lease.** A request older than 60 counted frames, or with an `issue_frame` ahead of the frame counter, is consumed as *expired*. A client that crashed cannot leave a request that fires later.
5. **Withdraw (C5).** If the ID is not consumed by the next poll, write `request_id = 0` first, then the other two words. The hook may have read the ID just before, so read `last_id` again after the frame counter advanced by at least 2 or on the next poll. If it equals the ID, the request counts as taken.
6. **Refire.** Firing sets `gate_frames` to 0. The next ID needs 30 new gated frames.
7. **Boot.** The DOL contains `request_id = 0` and `request_check = 0`, so the hook sees no request before the client writes one. A client that connects writes `request_id = 0` if it finds another value and takes `last_id` as its baseline.
8. **Restart.** A reboot reloads the section from the disc: `last_id` and `result` go back to 0. The client must check magic, version and seed ID again before it writes. It must not resend an ID from before the restart.
9. **Savestates.** The mailbox is part of a savestate, and so are the frame counter and the time base. Loading one restores `gate_frames` together with them, so **a load does not restart the 30 frames** (correction to T55, which assumed it does). This is harmless without a pending request, because the restored game really was in that gated state.
   - A state saved *while a request was pending* (normally one frame, at most one poll) can fire that request again after loading, for up to 60 frames. The hook cannot detect this. The client can: a `last_id` or `request_id` it did not expect means rollback. It then withdraws, takes the new values as baseline, and must not send the resulting death as a local death.
   - A state saved earlier restores an older `last_id`. Rule 2 keeps old IDs from being reused.
10. **Pause.** The frame counter stands still in pause-type screens, so the frame gap alone would not notice them (second correction to T55). The hook also restarts the count when more than 0.25 s of time base passed since the last gated frame.
11. **Anything else** (magic or version different, hook absent): the client must not write.

**Cache.** The client line is taken with `dcbf` before it is read, and the hook line is pushed out with `dcbst` before the wrapper call and at the end. Both only matter if the emulator models the data cache. The code is loaded with the section and never changes, so no instruction cache operation is needed.

## The stub

Source: [hook.s](../tools/prime3_patcher/deathlink/hook.s), 214 instructions, identical in both regions except for addresses. The `bl` at PAL `0x801505DC` / NTSC-U `0x8014FAE8` becomes `bl 0x80005940` (PAL `4BEB5365`, NTSC-U `4BEB5E59`).

1. Open a 96-byte frame, call the original routine with its arguments untouched, save its CR and r3.
2. Test H1 to H9, in the order 1, 2, 3, 4, 11, 5, 6, 7, 8, 9. Every pointer must be word aligned and have `0x4000` bytes left in MEM1 or MEM2 before it is followed. Energy and timer are compared as integers, so no floating point register is used. H3 is included although T55 calls it optional. H11 is only active with the fallback record.
3. H10: count the frame if it is exactly one after the last gated one and less than 0.25 s of time base passed. The time base has 32 bits here, so a pause that ends within 0.25 s of a multiple of 70.7 s is not noticed.
4. Read the mailbox. Expired: consume. Otherwise fire with 30 counted frames, or leave the request for the next frame.
5. Fire: store the result and the ID, build the three IDs (`[P+8]`) and the record in the own frame, call the wrapper, store alive or dead.
6. Restore r3, CR, LR and r1 and return to `0x801505E0` / `0x8014FAEC`.

The stub writes r0, r3 to r12, CTR, LR and CR0, all volatile, and r1. r13 to r31, f14 to f31 and CR2 to CR4 are never written by it.

| Region value | PAL | NTSC-U |
| --- | --- | --- |
| Original routine | `0x80156BB8` | `0x80156054` |
| Damage wrapper | `0x80276758` | `0x80275440` |
| State manager `SM` | `0x805C7570` | `0x805C4F70` |
| CPlayer vtable | `0x80595238` | `0x80592C78` |
| Return address of the tick (H3) | `0x802742F8` | `0x80272FE8` |
| Skip object pointer (H8) | `0x80680230` | `0x8067DC08` |
| GameState pointer (H9) | `0x80680234` | `0x8067DC0C` |
| DOL offset of the call site | `0x14BEFC` | `0x14B408` |
| DOL offset of the code, record, mailbox | `0x1A40`, `0x1DA0`, `0x1DE0` | same |

**Request record.** `REQUEST` in `deathlink_hook.py` selects one of two constants. `REQUEST_FLAGGED` (E34, active) has word 0 `0x00104003` and damage 5.0, and its other bytes are those of the PAL call that killed in Hypermode. `REQUEST_FALLBACK` has word 0 `0x00100003`, damage 3000.0 and turns H11 on. Changing the constant needs no reassembly.

## Patcher and patch data

- **Field.** `"death_link": true` in `patch_data.json`, a JSON boolean. Missing or `false` means no hook. Any other type is an error. `to_json` writes the key only when it is true, so files of seeds without DeathLink are unchanged. `output.py` does not set it yet, the player option belongs to T57.
- **Checks before writing.** The whole zero run, the call with three words before and four after it, the entries of the tick, the original routine and the wrapper, the caller of the tick, and the vtable entry of the tick. If one word differs, the build stops with the address, the found and the expected word, and no ISO is written. An unsupported disc stops before extraction.
- **After building** the hook is read back from the ISO.
- **Open Patch** used to keep an existing ISO if its seed ID and patch setting matched. The same seed generated again with the other DeathLink setting has the same seed ID. It now also compares the hook in the DOL with the field.
- **Old files** without the key stay valid. **Older patch tools** reject a DeathLink file. The v0.4.2 code stops with `unknown keys: ['death_link'] (comments must start with '_')`. It cannot build the seed without the hook. The message cannot be improved in released versions, so T57 should name the required world version in the player guide.
- **Tools ZIP.** The hook is Python code and bytes inside the `.apworld`. No file of the tools ZIP takes part, so **the pin (`TOOLS_RELEASE_TAG` v0.4.0) does not need to change for DeathLink** and the ZIP stays valid. Proposal: keep the pin until a helper program changes. Then follow the existing order (build ZIP, new hash and tag in `tools.py`, build again, publish). For DeathLink itself, raise `world_version` with the T57 release and raise the minimum world version in the example YAML once it offers the option. T56a changed no version and no pin, and published nothing.

## Build steps

The patch tool needs no assembler. To change the code, edit `hook.s` and run, in a throwaway venv with `pip install keystone-engine`:

```powershell
python tools\prime3_patcher\deathlink\build_hook.py
python tools\prime3_patcher\deathlink\build_hook.py --check
```

The first call prints the bytes for `deathlink_hook.py`, the second one compares them with the file. Keystone 0.9.2 encoded a wrong distance for the call to the wrapper. The branch target test found it, and the script now encodes calls out of the code itself.

A test ISO without the player option: take `patch_data.json` from an `.apmp3`, add `"death_link": true`, and run the patch tool with `--patch <file>.json`.

## Offline verification

| Check | Result |
| --- | --- |
| Interpreter tests | [test_deathlink_hook.py](../apworld/metroidprime3/test/test_deathlink_hook.py) runs the checked-in bytes of both regions in a [small interpreter](../apworld/metroidprime3/test/ppc_interpreter.py) that raises on unmapped memory. 462 cases with the real executables, 458 without: bytes and branch targets, every gate open and closed, bad pointers, frame and time gaps, duplicate, withdrawn, half-written and expired requests, registers, savestates, patch data, build, Open Patch. |
| Mutation check | One changed instruction at a time, 214 variants. The tests caught 212. The other two change nothing the tests can reach: an ignored `bdnz` bit, and the pointer check of the hook's own back chain. |
| Second disassembler | Capstone shows all 214 instructions as in the source, all branch targets match. |
| Real game states | The bytes ran in Unicorn against MEM1 of 20 savestates, with both calls replaced. In 19 states of free play (PAL Valhalla, Pirate Homeworld Research, Bryyo Reptilicus and Bryyo Fire, NTSC-U Valhalla, with Hypermode and Morph Ball on PAL) all gates passed, and the hook called on the 30th frame with the player's ID and the E34 record. In the cockpit state it stopped at H6. |
| ISO builds | Seed `02053695854357871005` slot 1, default options (PAL Deflicker, NTSC-U MP3Update and Deflicker), each with and without hook, in `out/t56`. Both ISOs **without** the hook are identical to the ISOs T42 built before this change (SHA-256 `7d9bd456…` PAL, `f64e956b…` NTSC-U). With the hook, only `sys/main.dol` and the disc's signature data (`tmd.bin`) differ. |
| DOL comparison | With the hook the DOL differs from the one without in exactly four ranges: code, record, mailbox and the call. Length and header are equal. Checked for PAL and NTSC-U with Deflicker on and off. MP3Update does not touch the DOL, so these are all combinations. |
| HEAD comparison | The patch tool of the previous commit and this one give the same DOL without DeathLink on both regions (`9f0b99b5…` PAL, `efbefb2c…` NTSC-U). |

The ISOs differ only where expected, and the originals were not written. Nothing here shows how the game behaves with the hook.

## T56b live checklist

Release condition (E34). One emulator at a time, copies of the T53 profiles, hook ISOs from `out/t56`. Write requests only with a probe that follows the mailbox rules.

**Start and free space**
1. Both regions boot and reach play. Magic and version readable, `request_id`, `last_id`, `result` 0, nothing fires for several minutes.
2. The hook bytes and the mailbox stay intact after world changes, Game Over, HOME menu, reset from the HOME menu, emulator reset and 30 minutes of play. After a reset the mailbox is back at its DOL values.
3. `gate_frames` reaches 30 in play, `gate_fail` shows the expected number in the states of the T55 table, the count restarts after pause (time base) and after a room or world load that interrupts the tick. Loading a savestate restores the count instead (rule 9).
4. PrimeHack with bloom, noclip and mouse controls on: hook and PrimeHack patches coexist. Check PrimeHack's *Invulnerability* separately, it patches the vulnerability method the request passes through.
5. All patch combinations boot: PAL Deflicker on and off, NTSC-U none, Deflicker only, MP3Update only, both.

**Request (E34)**
6. Flag `0x4000` on NTSC-U: standing, outside Hypermode. 7. NTSC-U in Morph Ball. 8. PAL standing. 9. PAL in Morph Ball. 10. PAL in active Hypermode (corruption sequence with the blue Game Over is accepted).
11. Energy below 6.5 on both regions, standing and in Morph Ball. The remaining energy passed to the hit feedback is negative there, which was never tested.
12. Difficulty 2 on both regions.
13. Each time: `result` 3, red Game Over (or the Hypermode case), Continue, control, then a second request with a new ID.
14. If the flag fails anywhere: set `REQUEST = REQUEST_FALLBACK`, rebuild, repeat 6 to 13, and expect `gate_fail` 11 in Hypermode.

**Mailbox**
15. Same ID twice, next ID within 30 frames, withdrawal before firing, expired request, half-written request.
16. No effect in pause, scan text, cutscene, cockpit, death sequence, loading and title menu. After each of these the request has expired or was withdrawn.
17. Savestate in play without a request, savestate with a pending request, dying savestate.
18. Frame time with the hook in normal play (it adds a few hundred instructions per frame).

Not part of T56b: Phaaze, NTSC-U Hypermode and corruption, the Command Visor (T58), and the client (T57).

## T56b results

2026-12-01, 21:26 to 22:34, PrimeHack 1.0.9, one instance at a time, hook ISOs from T56a with their recorded SHA-256. Terms: *measured* comes from the probe, *operator* is what the player confirmed in chat, *simulated* means that a value was set by hand.

**Setup.** Copies of the T53 profiles without their savestates, started from in-game saves. Every savestate used for a hook test was made with the hook ISO. Regular profiles: PAL Valhalla (Deflicker on), NTSC-U Valhalla (MP3Update and Disable Deflicker on), PAL Pirate Homeworld for Hypermode (a T21 save on the same PAL hook ISO). The last NTSC-U and the last PAL session had the debugger interface on. The first PAL session started with CPU Clock Override 4.59x, all later ones had it off at the operator's request. The operator plays with a gamepad.

**Probe.** [deathlink_mailbox_probe.py](../apworld/tools/live/deathlink_mailbox_probe.py) writes only the three client words of the mailbox, and only after it verified disc, revision, seed, Deflicker, all hook bytes, the call, magic and version. It logged every 5 ms and compared the whole hook area twice a second. It never found a changed hook byte while a hook disc ran.

### Requests

All 18 regular requests were consumed with `result` 3. In every one the energy fell to 0 and the alive bit was clear at the first sample that showed the consumed ID. The operator confirmed Game Over, Continue and normal control for each.

| Case | Region | Energy before | ID | Frame issued / fired | Player gone after | Game Over (operator) |
| --- | --- | --- | --- | --- | --- | --- |
| Standing | NTSC-U | 299 | `acb92b0e` | 1412 / 1413 | 3.56 s | red |
| Morph Ball | NTSC-U | 299 | `28035a90` | 2222 / 2222 | 2.86 s | red |
| Standing | PAL | 99 | `20ad2c34` | 1412 / 1412 | 3.65 s | red |
| Morph Ball | PAL | 99 | `9899410d` | 1662 / 1663 | 2.64 s | red |
| Hypermode, `PS+0x94C` = 5 | PAL | 699 | `5d7a884e` | 3303 / 3304 | 3.56 s | Dark Samus, blue |
| Standing, after the Hypermode death | PAL | 799 | `d3906017` | 1447 / 1447 | 3.70 s | red |
| Low energy, standing | PAL | 4.0 | `061a45ba` | 4646 / 4646 | 3.55 s | red |
| Low energy, Morph Ball | PAL | 4.0 | `271e5058` | 5392 / 5392 | 2.58 s | red |
| Low energy, standing | NTSC-U | 3.5 | `d05c91da` | 3668 / 3668 | 3.55 s | red |
| Low energy, Morph Ball | NTSC-U | 3.5 | `e2d8b4e7` | 4179 / 4179 | 2.57 s | red |
| Difficulty 2 **simulated**, standing | NTSC-U | 299 | `1cb50141` | 11829 / 11829 | 3.54 s | red |
| Difficulty 2 **simulated**, Morph Ball | NTSC-U | 299 | `c31abbb0` | 15325 / 15325 | 2.57 s | red |
| Difficulty 2 **simulated**, standing | PAL | 99 | `00a3a408` | 6152 / 6152 | 3.54 s | red |
| Difficulty 2 **simulated**, Morph Ball | PAL | 99 | `bb73f700` | 6738 / 6738 | 2.57 s | red |
| Count after a pause | PAL | 99 | `18eba232` | 5927 / 5955 | 4.01 s from the write | red |
| Count after a pause | NTSC-U | 299 | `82d5a02c` | 1925 / 1954 | not followed | red |
| Death for checklist 16 | PAL | 99 | `66631592` | 4781 / 4781 | not followed | red |
| PrimeHack *Invulnerability* on | NTSC-U | 299 | `2d46b64e` | 1830 / 1830 | 3.61 s | red |

- **Death window.** 211 timer values and about 3.5 s standing and in Hypermode, 150 or 151 values and 2.54 to 2.81 s in Morph Ball, as in T55.
- **Low energy.** The operator lowered it in normal play and reported nothing unusual in the hit feedback. The negative remaining energy that T55 warned about had no visible effect.
- **Difficulty 2.** "Hyper" is not unlocked in the test saves (operator). With Samus standing in play, the word at `GS+0x1A40` was set from 0 to 2 in PrimeHack's memory view and read back as 2 before the request. The Morph Ball cases loaded a savestate made in that state. After Continue the value was 0 again. Nothing else of a real difficulty 2 game was active.
- **Invulnerability.** The request killed although the vulnerability method was patched (`480000AC`). The option does not protect from DeathLink. Only run on NTSC-U.
- **H10.** On both regions the pause left the frame counter unchanged and the count went back to 1. The request fired on exactly the 30th counted frame (5926 to 5955, 1925 to 1954).
- **Second request.** A further request with a new ID followed a Continue in the same run after the standing death and after the low-energy Morph Ball death on both regions, after the Hypermode death, and after the simulated Morph Ball death on NTSC-U. After the two low-energy standing deaths and the simulated standing deaths, the next request followed a savestate load instead.

### Checklist by region

| # | Point | PAL | NTSC-U |
| --- | --- | --- | --- |
| 1 | Boot, magic and version readable, all zero, nothing fires by itself | passed | passed |
| 2 | Hook intact after world change | passed (Valhalla to Norion) | passed (Valhalla to Norion) |
| 2 | Hook intact after Game Over and Continue | passed | passed |
| 2 | Emulator reset restores the DOL values | passed (`f4043abe`/4 back to 0/0) | passed (`c740873a`/4 back to 0/0) |
| 2 | Wii HOME menu, reset from it | not checkable: not reachable in PrimeHack or Dolphin (operator) | not checkable |
| 2 | 30 minutes of play in one session | not checked: longest session about 16 minutes | not checked: longest session about 20 minutes |
| 3 | `gate_frames` reaches 30 in play, count restarts after pause and scan text, restarts after loads | passed | passed |
| 3 | `gate_fail` in the T55 states | passed for 5 (cutscene), 6 (cockpit) and 3 (death sequence). 1, 2, 4, 7, 8, 9 and 11 never appeared. | passed for the same three |
| 4 | Bloom, noclip and control-state patches next to the hook | passed, all three code changes present at the same time | passed |
| 4 | Mouse controls in use | not checked (gamepad) | not checked (gamepad) |
| 4 | *Invulnerability* next to the hook | passed (bytes only) | passed (bytes) and request `result` 3 |
| 5 | All patch combinations boot | Deflicker on: passed. Off: not checked | MP3Update and Deflicker: passed. The other three: not checked |
| 6, 8 | Standing | passed | passed |
| 7, 9 | Morph Ball | passed | passed |
| 10 | Active Hypermode | passed | not part of T56b (T58) |
| 11 | Energy below 6.5, standing and Morph Ball | passed | passed |
| 12 | Difficulty 2, standing and Morph Ball | simulated, passed | simulated, passed |
| 13 | `result` 3, Game Over, Continue, control, second request | passed, with the restriction above | passed, with the restriction above |
| 14 | Fallback record | not needed, flag did not fail | not needed |
| 15 | Same ID (fired and expired), expired, future, half-written, withdrawn | passed | passed (same ID only with a fired one) |
| 15 | Next ID within 30 frames | passed through the pause case. Directly after firing it cannot be observed, the player is dead. | passed, same restriction |
| 16 | Pause, scan text, cutscene, cockpit, death sequence, loading, title menu | passed, 7 of 7 without effect | passed, 7 of 7 without effect |
| 17 | Savestate in play without a request | passed | passed |
| 17 | Savestate with a pending request | passed: fired once at once, as E35 expects | passed: same |
| 17 | Dying savestate | passed: kept dying, no second request | passed: same |
| – | Old savestate without hook | passed: refused twice, nothing written | not run (allowed once) |
| 18 | Frame time | not checked | not checked |

Points 5 (rest), 18, the 30 minutes and the Invulnerability request on PAL were dropped when the operator asked to limit the session to what E34 needs.

### E34 release conditions

| Condition | Answer |
| --- | --- |
| Flag `0x4000` on NTSC-U | **met**, measured and confirmed, 8 of 8 requests |
| Standing on both regions | **met** |
| Morph Ball on both regions | **met** |
| Energy below 6.5 on both regions | **met**, standing at 4.0 and 3.5, in Morph Ball at 4.0 and 3.5 |
| Difficulty 2 | **not met with a real save.** Simulated on both regions, standing and in Morph Ball, 4 of 4 requests killed. Accepted for an experimental beta in E36. This is not a measurement on a real save. The real check is part of T58. |

### Findings for T57

1. **A savestate with a pending request fires at once.** The count is restored as 30, so there is no delay. Afterwards the old ID stays in `request_id`. It did not fire again after Continue, but the client has to clear it (rule 9).
2. **A request issued in pause, scan text, loading or the title menu stays pending** because the hook does not run there. It is not consumed as expired until the game goes on. The client must withdraw it, the lease alone does not.
3. In states where the hook runs but a gate is closed, the request was consumed as expired after 1.0 to 1.3 s, 61 or 62 frames as sampled.
4. During the call the probe could see `result` 1 with the energy already lowered (92.5 of 99) or at 0 with the alive bit still set. Wait for `result` 2 or 3 before judging.
5. PrimeHack's *Invulnerability* does not block a received death.
6. The frame counter and the player pointer can be valid for one frame before a spawn scene, as in T55. The hook counted 1 there and never got further.

### Deviations and limits

- **No fresh savestate** before the PAL request `18eba232`. The operator reported slot 6 as saved, the file was from before. All other requests had one.
- **Answers that the measurement did not support** were not used: pause and door in the first PAL step, the first Continue report (4 s after the death), the first scan-text attempt, the first report of the dying savestate on PAL and of the pending savestate on NTSC-U. Each was repeated and then seen in the log. The trigger of one return to the title on NTSC-U (21:38) was not named by the operator.
- **Operator's view** was asked with fixed answers that named the expected result first. Bloom was changed according to the operator. The log shows the patch, not the value.
- **Dialogs and follow-up commands were often sent together,** so an answer such as "not yet" would not have stopped the command. State checks guarded every request, and no request went out against an answer. The last switch to PAL was started this way without a yes and was stopped by the operator before anything ran. From then on each question was asked alone.
- One save position per profile. Phaaze, NTSC-U Hypermode and corruption and the Command Visor are T58.

### Test integrity

Every start used the command line with `-u` on a T56b copy. The process list showed exactly one instance each time. There was no GDB stub, no prompt and no firewall change. The assistant operated only the debugger window that the operator had brought to the front, for the two difficulty values. Timestamps and SHA-256 of the 22 Config files and both Wii saves of the operator's own profile were identical before, during and after. Size and timestamp of all files of T53 to T56 were unchanged, and the three test saves kept their hashes. Captures, savestates, profiles and ISOs stay outside the repository.

## Open points

- A real difficulty 2 save (T58, E36).
- The checklist points marked *not checked* in the [T56b results](#t56b-results), now part of the live checks of T57 (E36).
- T57 has to implement rules 1 to 11, in particular the rollback handling of rule 9.
- H3 and H6 can delay a request in situations T55 did not visit. `gate_fail` shows which gate it is.
- `RM3J01` has no hook. A DeathLink seed stops with an error there.
