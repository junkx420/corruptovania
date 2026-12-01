# When may DeathLink kill the player? (T55)

**Result.** On PAL and NTSC-U Rev 0 the call site from [T54](AP_DEATHLINK_T54.md) does not run in pause-type screens, scan text, loading, the title menu or while a cutscene is being skipped. It **does run in cutscenes, in the ship cockpit and during the death sequence**, so these need explicit gates. The gates below separated them in every capture. The T54 request does **no damage in Hypermode**. One PAL call with record flag `0x4000` killed there. The T54 factor of 1.3 is the difficulty factor for player-owned damage.

**Open:** NTSC-U Hypermode, NTSC-U corruption death, flag `0x4000` on NTSC-U and outside Hypermode, the ending on both regions, the Command Visor, difficulties other than the tested one.

Terms: *measured* is a live capture or debugger log, *static* is read from the executables, *operator* is what the player confirmed in chat, *inferred* is a conclusion. No hook and no client code was built.

## Test setup

2026-12-01, 01:45 to 02:34, PrimeHack 1.0.9 with the debugger UI, one instance at a time, fresh profile copies.

| Session | Disc and seed | Options |
| --- | --- | --- |
| PAL Valhalla | `RM3P01` Rev 0, `feff34a59dd5bb86bdf6fc47ddde50db` | Deflicker off |
| NTSC-U Valhalla | `RM3E01` Rev 0, same seed ID | MP3Update and Disable Deflicker on |
| PAL Pirate Homeworld | `RM3P01` Rev 0, `1907c1b0c3de38481eb768f70eae8206` (T21) | Deflicker on, HyperTank 1/1 |

Both PAL profiles have CPU Clock Override 4.59x on, the NTSC-U profile has it off. All have PrimeHack's "unlock Hypermode" and "skippable cutscenes" on and invulnerability off. The skip observations therefore include that PrimeHack option.

- **Probe.** `deathlink_probe.py watch --gates` reads the fields below every 5 ms and writes nothing. It also checks three instruction words of the player tick. Tests: [test_deathlink_probe.py](../apworld/tools/live/test_deathlink_probe.py).
- **Debugger.** Logging breakpoints at the tick entry (PAL `0x801504EC`, NTSC-U `0x8014F9F8`) and at the `bl` of the call site (`0x801505DC` / `0x8014FAE8`) logged every execution with the frame counter, so "runs" and "does not run" are frame-exact.
- PrimeHack showed about 51 fps at the start of the PAL session. The evidence counts emulated frames and does not depend on this.
- The operator played and confirmed the screen. The assistant operated the debugger window that the operator had brought to the front.

## How the tick is reached (static)

All functions match one to one between the regions under an operand mask, with the same structure offsets. SDA offsets are shifted by `-0x28`.

| Step | PAL | NTSC-U | Early outs |
| --- | --- | --- | --- |
| Game loop | `0x800E06B0` | `0x800E01F0` | Its state decides whether the update is called at all. |
| State manager update | `0x8027482C` | `0x8027351C` | Returns at once if `SM+0x354` is nonzero. Increments the frame counter `SM+0x29C` at the end. |
| Actor loop | `0x80274320` | `0x80273010` | With death timer `P+0x3530 > 0` it calls only `0x80156A28` / `0x80155EC4`, which calls the tick directly. With `SM+0x2B4 == 1` it returns. |
| One actor | `0x802741A4` | `0x80272E94` | Frame already processed (`P+0x28`), or the "may think" method `0x80075478` / `0x80075230` declines. |
| Player tick | `0x801504EC` | `0x8014F9F8` | Returns before the call site while the cutscene-skip bit is set. |
| Damage, outer | `0x80275DE4` | `0x80274ACC` | Skips the player while a cinematic camera is active. Skips damage the player's vulnerability table does not accept. |
| Damage, inner | `0x80276DCC` | `0x80275AB4` | Returns for energy at or below zero (no second death) and for an active cinematic camera. |

## Candidate fields

`SM` is the state manager, PAL `0x805C7570`, NTSC-U `0x805C4F70` (`r31` at the site). `P` is the CPlayer (`r30`). `PS = [P+0x35A0]`.

| Field | PAL | NTSC-U | Observed meaning |
| --- | --- | --- | --- |
| Frame counter `SM+0x29C` | `0x805C780C` | `0x805C520C` | Advances only when the update runs. Restarts at 0 with every load. |
| State `SM+0x2B4` | `0x805C7824` | `0x805C5224` | 0 in play, 1 while a scan text is open |
| Load stage `SM+0x2B8` | `0x805C7828` | `0x805C5228` | 0 to 5 while loading, 6 when done |
| Transition `SM+0x354` | `0x805C78C4` | `0x805C52C4` | 0 in play. 1 and 10 in pause-type screens, 3 during destination selection, 11 when entering or leaving the cockpit |
| Skip byte `[X]+0x12C`, bit `0x20` | X = `0x80680230` | X = `0x8067DC08` | Cutscene being skipped |
| Camera `C = [[[SM+0x38]+0x34]+0x30]`, `C+0x38` bit `0x20000000` | same | same | Cinematic camera active |
| `P+0x34EC` bit `0x20` (byte) | same | same | Set in play, cleared in the cockpit. Written by a control-hint script object (static). |
| Alive `PS+0` bit `0x80`, timer `P+0x3530` | same | same | As in T53 |
| Hypermode `PS+0x94C` | same | same | 0 normal, 5 in the observed Hypermode |
| Morph state `P+0x358` | same | same | 0 unmorphed, 1 ball, 2 and 3 transitions |

In all 19 savestates of free play that were decoded offline (both regions, four worlds) the control bit was set and the cinematic bit clear.

## State table

Result: does the call site run? `M` measured frame by frame, `S` static, `-` open.

| State | PAL | NTSC-U | Distinguishing values |
| --- | --- | --- | --- |
| Free play | **yes**, M: every frame | **yes**, M: every frame | gate fields at their play values |
| Pause-type screens | no, M: 3 visits, transition 1 | no, M: 2 visits, transition 1 and 10 | Frame counter stands still. The operator opened pause, map and inventory. The capture does not tie codes to screens, and NTSC-U shows only two visits. |
| Scan Visor | yes, M | yes, M | `PS+0x30 == 1` |
| Scan text open | no, M: 212 frames | no, M: 222 frames | state 1. The frame counter advances, the player does not tick. |
| Command Visor | - | - | Never active in the captures |
| Door and room change | yes, M: area `4 → 8` without a gap | yes, M: area `4 → 3 → 4` without a gap | Whether a door had to wait for data was not distinguished. |
| World load, flight, title to game, Continue | no, M | no, M | frame counter 0, load stage below 6, then 6 with frame 0 until the world starts |
| Title menu | no, M | no, M | no CPlayer. The frame counter advances here too. |
| Ship entry, departure, landing, spawn scene | **yes**, M (flight to Norion) | **yes**, M (flight to SkyTown) | cinematic bit 1 |
| Cutscene being skipped | no, M: the tick runs, the site does not | no, M: same | skip bit `0x20` |
| Cockpit, sitting | **yes**, M | **yes**, M | control bit clear. Everything else as in play. |
| Destination selection | no, M | no, M | transition 3 |
| Death sequence | **yes**, M: 210 frames | **yes**, M: 210 frames | alive bit clear, timer above 0, return address `0x80156A5C` / `0x80155EF8` instead of `0x802742F8` / `0x80272FE8` |
| Morph Ball | yes, M | yes, M | `P+0x358 == 1` |
| Hypermode | yes, M: 397 frames | - (no save) | `PS+0x94C == 5` |
| Living savestate, same pointer | yes, M | yes, M | frame counter jumps to the saved value |
| Dying savestate, same pointer | yes, M, as death | yes, M, as death | alive bit clear, timer starts at 0.283 (PAL) / 0.333 (NTSC-U), frame counter jumps (PAL 13200 to 13748, NTSC-U 5277 to 9871) |
| Phaaze, victory to credits | - (no save) | - (no save) | T17 only |
| Corruption death | T53. Dark Samus sequence also after the flagged call below. | - (no save) | The operator notes that the corruption death also needs a story flag. Not measured. |

During the death sequence, after its last frame and until Continue, the old frame counter stays readable while CPlayer is gone. After Continue the player had the same address as before on NTSC-U (`0x80AFF7E0`) and a new one on PAL.

**Short openings.** The combination of all gate values was also true for short moments outside play: the first one or two frames of a world before its spawn scene, one frame between cockpit and cutscene in both directions, and single samples while a world is torn down. With the control bit included, the longest of these was one frame advance. A gate must therefore hold for several consecutive frames.

## Debugger calls

Same method as T54 (frame below `r1`, wrapper called from the stopped site, registers read back). Before each call a script checked CPlayer, state manager, LR, caller frame, frame counter and all gate values. No call was made in pause, loading, a cutscene, the cockpit or the death sequence. Damage record as in T54, word 0 `0x00100003`, flag byte `0x90`, unless noted. Every call returned with the `r1` that was set, and `r13`–`r31`, `f14`–`f31` and CR2–CR4 were unchanged in the Registers view. For the second NTSC-U call the view before the call covers only registers 0 to 23.

| Region | Situation | Requested → applied | Factor | Energy | Outcome |
| --- | --- | --- | --- | --- | --- |
| NTSC-U | Morph Ball, Docking Bay 5 | 5 → 6.5 | 1.3 | 299 → 292.5 | nonlethal |
| NTSC-U | Morph Ball, next frame (7675, 7676) | 5 → 6.5 | 1.3 | 292.5 → 286 | nonlethal, operator: normal control, 286 shown |
| NTSC-U | Standing, Docking Bay 5 | 5 → 6.5 | 1.3 | 299 → 292.5 | nonlethal, operator: 293 shown |
| NTSC-U | Morph Ball, lethal | 300 → 390 | 1.3 | 299 → -91 | alive `86 → 06`, operator: animation, red Game Over, Continue, control |
| PAL | Morph Ball, Pirate Homeworld | 5 → 6.5 | 1.3 | 799 → 792.5 | nonlethal |
| PAL | Morph Ball, next frame (3099, 3100) | 5 → 6.5 | 1.3 | 792.5 → 786 | nonlethal, operator: 7 tanks and 86 |
| PAL | Standing, Pirate Homeworld | 5 → 6.5 | 1.3 | 799 → 792.5 | nonlethal, operator: normal |
| PAL | Morph Ball, lethal | 1000 → 1300 | 1.3 | 799 → -501 | alive `86 → 06`, operator: animation, red Game Over, Continue, control |
| PAL | **Hypermode**, standing | 5 → **none** | – | 699 → 699 | inner damage function not entered, clean return |
| PAL | **Hypermode**, next frame, word 0 **`0x00104003`** | 5 → 6.5 | 1.3 | 699 → **0** | alive `86 → 06`, operator: turned into Dark Samus, blue Game Over, Continue, control |
| NTSC-U | Hypermode | – | – | – | **open**, no save with HyperTank |

For the PAL Hypermode death the capture shows the restored player for only 32 frames before the operator loaded another state, so "control after Continue" rests on the operator there.

**Death window.** From the first positive timer sample to the last valid CPlayer: 3.5 s and 211 timer values for a standing death and for the Hypermode death, but **2.6 s and 151 values (last timer 2.5167) for a Morph Ball death on both regions**. In the emulator-stopped trials the alive bit was clear with timer 0 until the game resumed.

### Where 1.3 comes from

Static, and consistent with every measured call: `0x80276900` / `0x802755E8` scales the record when flag byte `+0x34` has bit `0x10`. With the player as owner it uses the difficulty at `GS+0x1A40`: 0 gives `[T]+0x38`, 1 gives 1.0, 2 gives `[T]+0x48`, with `T = [0x8067FD9C]` / `[0x8067D774]`. All decoded savestates read difficulty 0, `[T]+0x38 = 1.3` and `[T]+0x48 = 0.5`. **On difficulty 2 the same request would arrive at half strength.** Difficulties 1 and 2 were not run.

### Why Hypermode ignores the T54 record

Static: the player's vulnerability method `0x801567D8` / `0x80155C74` picks a table from `PS+0x94C`. In the decoded savestates the normal table accepts damage type `0x10` with factor 1. Both Hypermode tables carry effect type 3 for it, which `0x800654BC` / `0x80065344` rejects. The Cannon Ball (item 48) and some scripted states select a table with factor 0. Record word 0 bit `0x4000` bypasses the table, and the inner function then stores energy 0 and makes the death call regardless of the amount. The Hypermode rejection and the bypass are measured on PAL. Elsewhere both are static.

## Gate rule for the hook (T56)

Evaluate at the call site, after the original call, once per execution. Fire only when all conditions held for **30 consecutive frames** (each with the frame counter exactly one higher than before) and a request is pending.

| # | Condition | PAL / NTSC-U | Evidence |
| --- | --- | --- | --- |
| H1 | `r31` is the state manager and `r30 == [[SM+0x28]+0x2184]` | `0x805C7570` / `0x805C4F70` | M, every logged frame |
| H2 | `[r30]` is the CPlayer vtable | `0x80595238` / `0x80592C78` | M |
| H3 | Return address of the tick frame | `0x802742F8` / `0x80272FE8` | M: differs in the death sequence. Optional, H4 covers it. |
| H4 | `[P+0x35A0]` byte 0 bit `0x80` set, `P+0x3530 == 0`, energy `PS+0x0C > 0` | offsets | M: death and dying savestate |
| H5 | Cinematic bit clear | `[[[SM+0x38]+0x34]+0x30]+0x38` & `0x20000000` | M: all observed cutscenes |
| H6 | `P+0x34EC` & `0x20` set | offset | M: cockpit on both regions |
| H7 | `SM+0x2B4 == 0`, `SM+0x2B8 == 6`, `SM+0x354 == 0` | table above | M: the site never ran otherwise. Cheap second check. |
| H8 | Skip bit clear | `[0x80680230]` / `[0x8067DC08]`, `+0x12C` & `0x20` | M: site does not run. Second check. |
| H9 | World is not Phaaze, `[GS+8] != 0x4B07619AB6125B33` | – | Not measured (T50 rule). Required until the ending is tested. |
| H10 | 30 consecutive frames of H1–H9 | – | M: longest false opening was one frame advance. The margin is a choice. |

The hook needs no separate check for pause, loading or the title menu, because the site does not run there. Any gap in the frame counter resets the count, which also covers savestate loads, pauses and loads.

**Hook re-arm.** One request id fires at most once, whether or not it killed. Firing resets the frame count to zero, so the next id needs 30 new gated frames. A dead player cannot provide them because of H4, and a load or Continue restarts the count. Never use the CPlayer address for this.

## Gate rule for the client (T57)

| # | Condition before a request is written | Evidence |
| --- | --- | --- |
| C1 | Supported build, matching seed, DeathLink enabled for the seed | T50, E33 |
| C2 | CPlayer resolved with the regional vtable, `[GS+0x24] == [P+0x35A0]`, area not `0xFFFFFFFF` | M: area is unset during loads while CPlayer and energy already look valid |
| C3 | H4–H9 read from memory, on two consecutive polls | M |
| C4 | **The frame counter advanced between the two polls** by a plausible amount and did not go backwards | M: it stands still in pause, loading, transitions and after the death. It advances in the title menu and in scan text, which C2 and H7 cover. |
| C5 | A request not taken within the next poll is withdrawn and dropped, never queued | T50 rule, not measured |

**Local death.** Alive bit cleared and timer above 0 on the same armed life. Poll at least every 0.5 s: the shortest measured window is 2.6 s (Morph Ball). Do not use the energy value: it was -91, -501, 0 and, in T53, positive during deaths.

**Savestates.** Loading a dying state with the same pointers looks like a death. In both regions the frame counter jumped by 548 or more between samples 5 ms apart. Reject an edge whose frame advance does not fit the elapsed time, or where the counter goes backwards. *Limit:* a dying state saved only moments after the living one cannot be separated this way. The same holds for a savestate taken while a request is pending, because the mailbox is part of the savestate.

**Client re-arm.** After a death, require all of: CPlayer seen absent or frame counter lower than before, alive bit set, timer 0, then C2–C4 on two polls. After an observed rollback without death, re-baseline without sending.

## Recommended request for T56

- **Record word 0 `0x00104003` (type `0x10`, flag `0x4000`), damage 5.0 at `+0x04` and `+0x08`, 0 at `+0x10`, all other bytes as in T54, the player's ID in all three slots.** This is exactly what killed at 699 energy in Hypermode. It depends on neither energy nor difficulty (static).
- Do **not** combine the flag with a large value. With the flag the inner function passes the *remaining* energy on to the hit-feedback code. A value above the current energy makes that number negative, which was not tested. T56 must run this at low energy, below 6.5, or use a smaller value.
- **If the flag fails in T56:** word 0 `0x00100003` with at least 3000 (1499 maximum energy, times 2 for difficulty 2), and treat Hypermode as "do not apply". The measured factor outside Hypermode is 1.3 for 5, 300 and 1000.
- T56 live checks still needed for the flag: NTSC-U, standing and Morph Ball on both regions, low energy, difficulty 2.

## Decisions proposed

The user accepted all five on 2026-12-01. Decisions 1 to 4 are recorded as E34, the open items of decision 5 as T58.

1. Use the flagged record above and make its T56 checks a release condition.
2. Accept that a remote death in active Hypermode shows the corruption sequence with the blue Game Over. The alternative is to drop requests while `PS+0x94C != 0`.
3. Fix 30 frames for the hook and two polls for the client, and block Phaaze until the ending is tested.
4. Keep the control-bit gate (H6) strict. A control hint in normal play may also clear it and delay a request. This was not seen, but only a few rooms were visited.
5. Track the open items as a follow-up once saves exist: NTSC-U Hypermode and corruption, the ending on both regions, the Command Visor, other difficulties, and elevators or boss introductions.

## Test integrity

Every start used the command line with `-u` on a T55 copy. Command line and process count were checked each time and never exceeded one. There was no GDB stub, no prompt and no firewall change. Timestamps and SHA-256 of all 22 files in the operator's Config folder and both Wii saves were identical before, during and after. The in-game saves of the three copies were unchanged, and the T53 and T54 profiles were not modified. The PAL Pirate Homeworld copy was restarted once because its missing log folder kept the debugger log from being written, so its first Hypermode capture has probe data only. No item was written to memory. The only memory writes were the request frames below the stack pointer. Captures, savestates and tools stay outside the repository.
