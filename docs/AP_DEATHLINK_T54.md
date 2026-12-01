# Native DeathLink damage in PrimeHack (T54)

**Result.** An ordinary death and one debugger-raised hit reached the same native death sequence, Game Over and Continue on PAL and NTSC-U Rev 0. A standalone native request, built without an existing hit, worked once nonlethally and once lethally through Game Over and Continue on each build. A memory-writing client cannot make that call, so a product needs a small DOL hook.

## Test setup

The PAL hits were measured on 2026-11-29, NTSC-U and the PAL standalone calls on 2026-12-01. The operator used independently copied PAL and NTSC-U Valhalla profiles and Wii saves from [T53](AP_DEATHLINK_T53.md). PrimeHack 1.0.9 ran with the debugger enabled and one test profile at a time. Each run used seed `02053695854357871005`, slot 1 `T42Samus`, and embedded ID `feff34a59dd5bb86bdf6fc47ddde50db`. The comparison starts from a saved living player in Repair Bay, world `0xC133F919C108BDF9`, area `0x4`. Continue uses the in-game save in Docking Bay 5, area `0x2`.

| Build | Disc revision | Regional configuration |
| --- | --- | --- |
| PAL | `RM3P01` Rev 0 | T53 PAL disc, Deflicker off |
| NTSC-U | `RM3E01` Rev 0 | T53 shipping configuration, MP3Update and Disable Deflicker on |

The [T53 read-only probe](../apworld/tools/live/deathlink_probe.py) verifies the running disc ID, revision, seeded build string, four video-filter records and five instruction words. After this check, its wall-clock samples track energy at `PS + 0x0C`, the alive mask in `PS[0]` and the timer at `CPlayer + 0x3530`. During gameplay the probe compares `PS = [GS + 0x24]` with `[CPlayer + 0x35A0]`. Memory samples do not resolve all changes in one emulated frame. The debugger uses instruction breakpoints with Memory Interface & Memory Map logging to establish their order and sample PowerPC arguments. The energy-only experiment from T53 was omitted.

| Instruction | PAL | NTSC-U | Data to record |
| --- | --- | --- | --- |
| Inner damage entry | `0x80276DCC` | `0x80275AB4` | LR, r3–r10, f1, pre-hit energy; match r6 to the current CPlayer in area 4. |
| Health store | `0x80276FA8` | `0x80275C90` | `r31 == PS + 8`, old float at `r31 + 4`, computed f29, effective damage f28 and player r30. |
| Death branch and destination | `0x80277110 → 0x802767F8` | `0x80275DF8 → 0x802754E0` | r3, words addressed by r4 and r5, f1 and destination LR. |
| Alive-byte store and next instruction | `0x80276880 / 0x80276884` | `0x80275568 / 0x8027556C` | Resolved player r31, PS r3, old byte in memory, new byte r0, energy and timer. |
| First timer store and next instruction | `0x8014CD94 / 0x8014CD98` | `0x8014C2C8 / 0x8014C2CC` | Player r29, old and stored timer, f0 and alive byte. |

Use the log action for each code breakpoint. For the last two timer breakpoints, filter to the initial store (old timer zero) and the first positive read-back (timer greater than zero and less than `0.02`). The log includes r3–r12 and LR. Add named variables to conditions for FPRs and dereferenced arguments. For example, at the death entry use `target = read_u32(r4), source = read_u32(r5), hp_before = f1, 1`. [T50 regional DOL analysis](AP_DEATHLINK_T50.md#pal-and-ntsc-u-evidence)

In the first NTSC-U death the debugger logged no breakpoint, although the list was saved in the profile. It logged them after the operator was asked to press Load in the Breakpoints tab, so that death has probe data only. In the later PAL session the list was visibly empty until Load was pressed. The GDB stub was tried once and dropped: the operator reported about 7 fps, against 59.94 fps without it, and it listens on all interfaces. No measurement uses it. The operator played and confirmed the screen. On NTSC-U the assistant operated the debugger window.

Instruction and register values come from the debugger log or the Registers view, memory values from the probe capture, screen observations from the operator. *(not in the logs)* marks draft statements that the saved T54 captures do not support.

## PAL Rev 0

### Ordinary damage

The running PAL build passed all identity and instruction checks. The saved Repair Bay baseline had 84.0 energy, raw alive byte `0x86` and timer zero. During the hit, `CPlayer = 0x80B7E1A0`, its vtable was `0x80595238`, `GS = 0x80A48860` and both player-state routes resolved to `PS = 0x80995B20`.

- The caller at `0x802760F8` entered `0x80276DCC` with `LR = 0x802760FC`. The final request supplied `f1 = 1.0` and r3–r10 of `805C7570 80697CE8 80697CDC 80B7E1A0 80697C2C 80697C28 80697CF8 00000000` in register order. r3 was the regional state manager and r6 was the live player.
- The store at `0x80276FA8` targeted `0x80995B2C` with `r31 = PS + 8`. The old energy was `1.0`, f28 was `1.0` and f29 was `0.0`. The wall-clock sample before the death saw `2.0`. The debugger resolved the intervening `1.0` state.
- The branch at `0x80277110` reached `0x802767F8` with `LR = 0x80277114`, `r3 = 0x805C7570`, `r4 = 0x80697B3C` pointing to `0x00010000`, `r5 = 0x80697B38` pointing to `0x0001030D` and `f1 = 1.0` (pre-hit energy). The death routine resolved the same CPlayer in r31 and stored `0x06` over `0x86` at `0x80995B20`. After the byte store, energy was zero and the timer was still zero.
- The player update then stored `0.01666666753590107` at `CPlayer + 0x3530` with the alive bit clear. The last valid timer sample was `3.5166640281677246`, 3.54 wall-clock seconds after the first positive sample. The probe recorded 211 distinct positive timer values before CPlayer disappeared.
- The operator confirmed on 2026-12-01 that this death showed the red Game Over screen and that Continue worked. The probe observed a living CPlayer `0x80A87E40` in Docking Bay 5 with energy `99.0`, byte `0x86` and timer zero.

### One-shot debugger change to a native hit

A direct slot load restored the saved 84.0-energy state with the same CPlayer, PS, alive byte and timer. A conditional instruction breakpoint stopped at `0x80276DCC` before the first ordinary 1.0-damage request executed. It matched the current CPlayer, Repair Bay, energy 84.0 and the expected f1 value. The draft reports that the Registers view read back PS0 of f1 as `0x4055400000000000` (85.0) after one edit and PS1 as `0x3FF0000000000000` *(not in the logs)*. The logged f28 of 85.0 at the health store supports the effective value. The next log entry is 93.6 s after the stop.

The same caller and target reached `0x80276FA8`. The debugger observed `f28 = 85.0`, old energy `84.0` and `f29 = -1.0`. The subsequent death call used the same r3, r4 and r5 addresses, target word `0x00010000`, source word `0x00010344` and `f1 = 84.0`. The native alive store changed `0x86 → 0x06` with the timer still zero. The update stored the same first positive timer value as the ordinary hit. The last valid timer sample was `3.5166640281677246`, 3.67 wall-clock seconds after the first positive sample in this run. The energy stayed at `-1.0` during the death, in contrast to `0.0` after the ordinary last hit.

The draft reports a Wii Remote interruption prompt after CPlayer disappeared and reconnecting Wii Remote 1 *(not in the logs)*. The operator confirmed Game Over and Continue on 2026-12-01. The capture that covers Continue starts 4.1 hours after the first one ended, with the dead state still in memory, and there are no samples in between. The probe then read a living `0x80E03E80` in Docking Bay 5, with 99.0 energy, alive byte `0x86` and timer zero. This trial applies one lethal argument to an existing Repair Bay damage invocation. The environment provided the original call and its stack arguments.

## NTSC-U Rev 0

The draft's sample of 294.0 energy in Docking Bay 5 has no capture *(not in the logs)* and is withdrawn. Everything below is from the 2026-12-01 session. The probe verified `RM3E01` Rev 0, the seed, Deflicker on and the five instruction words.

**Baseline.** A new savestate in Repair Bay (area `0x4`) has 299.0 energy, slot 20 `2/2`, `CPlayer = 0x80AFF7E0` with vtable `0x80592C78`, `GS = 0x80A4B400`, both player-state routes at `0x809934C0`, alive byte `0x86` and timer zero. Its copy matched byte for byte, also before the lethal standalone trial. Every NTSC-U trial after the first death starts from a load of this state. The in-game save in the test profile had the same hash before and after the session.

### Ordinary damage

| Event | Death with probe only | Death with instruction trace |
| --- | --- | --- |
| Last living / first dead energy | `1.0` / `0.0` | `1.0` / `0.0` |
| First dead sample | byte `0x06`, timer `0.0` | byte `0x06`, timer `0.016666668` |
| First positive to last valid timer sample | 3.54 s, 211 distinct values to `3.5166640` | 3.54 s, 211 distinct values to `3.5166640` |
| Player after Continue | `0x80EAD7E0`, area `0x2`, 299.0, byte `0x86`, timer zero | `0x80AFF7E0`, area `0x2`, 299.0, byte `0x86`, timer zero |

The operator confirmed the red Game Over screen, Continue and Docking Bay 5 for both. In the traced death, 289 hits of 1.0 arrived with `LR = 0x80274DE4` and one hit of 10.0 came through a different caller with `LR = 0x80276364`. The last hit:

- `0x80275AB4` was entered with `f1 = 1.0`, `LR = 0x80274DE4` and r3–r10 `805C4F70 806956A8 8069569C 80AFF7E0 806955EC 806955E8 806956B8 00000000`.
- `0x80275C90` stored f29 `0.0` with old energy `1.0`, f28 `1.0` and `r31 = PS + 8`.
- `0x80275DF8` reached `0x802754E0` with `LR = 0x80275DFC`, target word `0x00010000`, source word `0x0001036C` and `f1 = 1.0`.
- `0x80275568` stored `0x06` over `0x86` with the timer at zero. `0x8014C2C8` then stored `0.01666666753590107` with the alive bit clear.

### One-shot debugger change to a native hit

From the same savestate, a break at `0x80275AB4` stopped the first ordinary hit before it executed: energy 299.0, `f1 = 1.0`, `LR = 0x80274DE4`, r6 the current CPlayer. One register was edited. PS0 of f1 went from `0x3FF0000000000000` to `0x4072C00000000000` (300.0) and was read back. PS1 stayed `0x3FF0000000000000`. The break was switched off before resuming, 104.3 s after the stop.

The health store then had f28 `300.0`, old energy `299.0` and f29 `-1.0`. The death call had target `0x00010000`, source `0x0001036C` and f1 `299.0`. The alive store changed `0x86 → 0x06` with the timer at zero. The first timer store was `0.01666666753590107`. The probe measured 3.59 s from the first positive to the last valid timer sample, with 211 distinct values to `3.5166640`. Energy stayed at `-1.0`. The operator confirmed Game Over and Continue. The probe read a living `0x80AFF7E0` in Docking Bay 5 with 299.0 energy, byte `0x86` and timer zero.

### Comparison with PAL

| | PAL ordinary | PAL raised hit | NTSC-U ordinary | NTSC-U raised hit |
| --- | --- | --- | --- | --- |
| Damage (f28) | 1.0 | 85.0 | 1.0 | 300.0 |
| Energy before → after | 1.0 → 0.0 | 84.0 → -1.0 | 1.0 → 0.0 | 299.0 → -1.0 |
| Target / source word | `00010000` / `0001030D` | `00010000` / `00010344` | `00010000` / `0001036C` | `00010000` / `0001036C` |
| Alive byte, timer at that store | `86 → 06`, 0 | `86 → 06`, 0 | `86 → 06`, 0 | `86 → 06`, 0 |
| First timer store | 0.0166667 | 0.0166667 | 0.0166667 | 0.0166667 |
| Timer window, distinct values | 3.54 s, 211 | 3.67 s, 211 | 3.54 s, 211 | 3.59 s, 211 |
| Game Over and Continue (operator) | yes | yes | yes | yes |

The order of the stores is identical on both builds. **Pointer reuse:** in the traced NTSC-U death and the raised-hit trial, the living player after Continue had the same CPlayer address as the dead one (`0x80AFF7E0`), while GS changed from `0x80A4B400` to `0x80A39460`. A CPlayer pointer comparison alone does not separate a new life from the old one.

## Standalone request

### How the caller prepares the arguments

The outer function at PAL `0x80275DE4` / NTSC-U `0x80274ACC` calls the inner damage entry from `0x802760F8` / `0x80274DE0`, with the records in its own frame.

| Inner argument | Content |
| --- | --- |
| r3, r6 | State manager. Target actor, resolved by the outer function from a unique ID |
| r4, r5 | Two vectors at `sp + 0xD8` and `sp + 0xCC`. Taken from the source actor's transform when it resolves to an actor (position and direction are inferred names) |
| r7, r8 | Copies of two unique-ID words at `sp + 0x1C` and `sp + 0x18` (source and owner, inferred) |
| r9 | Copy of the damage record at `sp + 0xE8` |
| f1, r10 | Damage computed from the record. Constant 0 at this call |

With the NTSC-U caller frame at `sp = 0x806955D0`, the logged r4, r5, r7, r8 and r9 equal these five offsets exactly. The PAL values fit the same layout. At the NTSC-U stop both ID words were `0x0001036C`, and the record began `00100003 3F800000 3F800000 00000000 40800000` (damage 1.0 at `+0x04` and `+0x08`, 4.0 at `+0x10`) with flag byte `0x90` at `+0x34`.

A wrapper at PAL `0x80276758` / NTSC-U `0x80275440` calls the outer function. It takes r3 = state manager, r4–r6 = pointers to three unique-ID words and r7 = damage record, and it builds everything else itself. It has 23 direct call sites per region. All functions named in this section match one to one between the regional executables under an operand mask.

### Verified call site in active play

- **Natural use, live.** At the NTSC-U stop the stack held the return addresses `0x802754CC` (in the wrapper) and `0x80262E58`, so the Repair Bay hit itself goes through the wrapper.
- **Player tick, static.** The CPlayer virtual method PAL `0x801504EC` / NTSC-U `0x8014F9F8` calls an environment-damage routine at `0x801505DC` / `0x8014FAE8`. That routine calls the wrapper at `0x80156CB4` / `0x80156150` with the player's own ID in all three slots. The instruction after the first call, `0x801505E0` / `0x8014FAEC`, is followed by reloads of f1, r3 and r4 from f31, r30 and r31. Volatile registers carry nothing across it and LR is saved in the frame.
- **Player tick, live.** A break at NTSC-U `0x8014FAEC` with `r30 = CPlayer` and `r31 = 0x805C4F70` stopped in free play with no damage active. LR was `0x8014FAEC`, r12 was `0x8014F9F8`, and the frame returns to `0x80272FE8`.

The environment-damage branch itself was not executed in the test. The method also has an early return before this site that depends on a game-state query. Both are static observations.

### NTSC-U trial 1: nonlethal

From the baseline, emulation stopped at `0x8014FAEC` (`r1 = 0x806959C0`). With the emulator stopped, a frame was written below r1 at `0x80695940`: back chain, the player's ID word `0x00010000` three times, and the natural damage record with damage 5.0 and zero at `+0x10`. The Registers view set r1 to that frame, r3 to the state manager, r4–r7 to the records and PC to `0x80275440`. LR already held `0x8014FAEC`. Every edit was read back.

The log shows one inner entry: `f1 = 6.5`, `LR = 0x80274DE4`, r6 the player, energy `299.0 → 292.5`. Execution came back to `0x8014FAEC` with `r1 = 0x80695940`. r13–r31, f14–f31 and CR2–CR4 were unchanged in the Registers view. After restoring r1 and switching the break off, the game continued. The operator confirmed normal movement, aiming, firing and display.

**Scaling.** 5.0 became 6.5 and 300.0 became 390.0, a factor of 1.3. The outer function copies the record through PAL `0x80276900` / NTSC-U `0x802755E8`, which can scale it when bit `0x10` of the flag byte is set. The source of the factor was not traced, so a request needs damage well above the current energy.

### NTSC-U trial 2: lethal

Same savestate, stack address and edits, with damage 300.0 and the same 299.0 baseline.

- Inner entry `f1 = 390.0`, `LR = 0x80274DE4`. Health store f28 `390.0`, old energy `299.0`, f29 `-91.0`.
- Death branch `0x80275DF8 → 0x802754E0` with target and source word `0x00010000` (the player) and f1 `299.0`.
- Alive byte `0x86 → 0x06` with the timer at zero, then return to `0x8014FAEC` with the expected r1 and unchanged nonvolatile registers.
- After r1 was restored, the first timer store was `0.01666666753590107`. The probe measured 3.56 s to the last valid timer sample, with 211 distinct values to `3.5166640`. The 18.7 s between the cleared bit and the first timer sample is the debugger stop.
- The operator confirmed the red Game Over screen, Continue, and a controllable player in Docking Bay 5. The probe read `0x80EAD7E0`, 299.0 energy, byte `0x86` and timer zero.

### PAL trials

Run on 2026-12-01 with a fresh copy of the PAL test profile and the saved 84.0-energy Repair Bay state, whose file hash matched before and after. The probe verified `RM3P01` Rev 0, the seed, Deflicker off and the five instruction words. The words at the call site, the wrapper, the method entry, the environment-damage call and the vtable slot `0x8059524C` (`0x801504EC`) matched the static mapping in memory.

A break at `0x801505E0` stopped in free play with no damage active. Both stops had `r30 = CPlayer = 0x80B7E1A0`, `r31 = 0x805C7570`, `LR = 0x801505E0`, `r12 = 0x801504EC`, `r1 = 0x80698000`, back chain `0x806980A0` and return address `0x802742F8`, the only PAL match for NTSC-U `0x80272FE8`. No value deviated from the static mapping. The frame was built as on NTSC-U at `0x80697F80`, with PC at `0x80276758`. The damage record is the one captured on NTSC-U, with the same two changes. Every edit was read back.

| | PAL nonlethal | PAL lethal | NTSC-U nonlethal | NTSC-U lethal |
| --- | --- | --- | --- | --- |
| Requested → applied damage | 5.0 → 6.5 | 300.0 → 390.0 | 5.0 → 6.5 | 300.0 → 390.0 |
| Factor | 1.3 | 1.3 | 1.3 | 1.3 |
| Energy | 84.0 → 77.5 | 84.0 → -306.0 | 299.0 → 292.5 | 299.0 → -91.0 |
| Inner entry LR | `0x802760FC` | `0x802760FC` | `0x80274DE4` | `0x80274DE4` |
| Death call target / source | none | `00010000` / `00010000` | none | `00010000` / `00010000` |
| Alive byte, timer at that store | stays `86` | `86 → 06`, 0 | stays `86` | `86 → 06`, 0 |
| First timer store | none | 0.0166667 | none | 0.0166667 |
| Timer window, distinct values | none | 3.64 s, 211 | none | 3.56 s, 211 |
| Return r1 as set, nonvolatile registers unchanged | yes | yes | yes | yes |
| Operator | normal movement, aiming, firing | Game Over, Continue, control | normal movement, aiming, firing | Game Over, Continue, control |

Each trial logged exactly one inner entry. In the lethal PAL trial the death branch went `0x80277110 → 0x802767F8`, and the 15.9 s between the cleared bit and the first timer sample is the debugger stop. After Continue the probe read `0x80E03E80` in area `0x2` with 99.0 energy, byte `0x86` and timer zero. r13–r31, f14–f31 and CR2–CR4 were compared in the Registers view. The factor 1.3 is the same on both builds, and its source was not traced.

### Answer

**A standalone trigger is possible. A product needs a hook.** The game accepts a request built from scratch at a verified point of active play, without an existing hit, and runs its normal death sequence. The debugger can do this with stack writes and register edits. A client that only writes memory cannot execute the call. Limits of this evidence:

- One nonlethal and one lethal call per build, each build from one savestate and position.
- Repeated calls, Morph Ball, Hypermode, transitions and an active-play gate are untested. The player's own ID was used as source. Other sources are untested.

### Mechanisms for a follow-up task (nothing is implemented)

E16 excludes a hook for the MVP, so a decision is needed first. Both options replace the `bl` at PAL `0x801505DC` / NTSC-U `0x8014FAE8` with a branch to a stub that calls the original routine and then checks a one-shot mailbox word written by the client.

| | A. Stub calls the wrapper (recommended) | B. Stub calls the death routine `0x802767F8` / `0x802754E0` |
| --- | --- | --- |
| Request | Damage record and three IDs on the stub's own stack frame | State manager, player ID, source ID and current energy |
| Evidence | Two trials per build | Static call sites in the Hypermode logic. T53 saw PAL corruption end in Game Over at positive energy. No standalone trial |
| Effort (estimate) | 2–3 worker days: about 30 instructions per region, code and mailbox space, patcher, client mailbox, tests, live check per region | About 2 worker days plus a live proof per region |
| Risk | Medium. Damage scaling, free code and data space, overlap with MP3Update and Disable Deflicker, gate and echo logic | Medium to high. Bypasses the damage routines and their early returns, source ID choice unproven, otherwise as A |

## Decisions proposed

1. Accept the wrapper call from the player tick (mechanism A) as the incoming mechanism for E30/E32, and decide on an exception to E16 limited to DeathLink.
2. Choose the requested damage with the measured factor of 1.3 in mind, or trace its source before a prototype.
3. Re-arm on more than the CPlayer pointer, because Continue can reuse it.
4. Let T55 test the early returns of the player tick and of the damage functions as candidate active-play gates.

## Test integrity

At 00:33 local time in the NTSC-U session, the assistant's screen-control tool started a second PrimeHack process with the operator's own profile while the test process was stopped at the raised hit. It was identified by its command line and terminated within about a minute. Game saves in that profile kept their earlier timestamps, but startup rewrote 11 files there. Five settings files, including the Wii Remote settings, match the copy in the test profiles. The GameCube pad settings, the interface settings and two Wii system files differ from that older copy, and two others were not compared. No copy from directly before the event exists, so a content change there is unverified. The stopped test process kept the same state and log across the event.

The earlier GDB stub attempt listened on all interfaces until its one connection was made. The Windows firewall log, read by the project lead, shows two inbound rules for `dolphin.exe` added at 00:22:50 and set to Allow at 00:22:53. That the stub attempt triggered them is inferred, not verified, and the log does not show whether the operator or a tool accepted the prompt. The assistant did not change any firewall rule.

For the PAL standalone session PrimeHack was started from the command line with the test profile, the operator brought its windows to the front, and the process count stayed at one. There was no GDB stub and no listening socket. Timestamps and SHA-256 of all 22 files in the operator's Config folder and of both Wii saves were identical before and after the session.

T54 does not cover NTSC-U corruption, pause, loading, cutscenes or the ending (T55). Client integration still needs request acceptance and deduplication, echo suppression, local-death overlap and E31 ordering. [T50 live verification plan](AP_DEATHLINK_T50.md#live-verification-plan)
