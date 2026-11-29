# DeathLink signals in PrimeHack (T53)

T53 tests the candidate signals from [T50](AP_DEATHLINK_T50.md) in PrimeHack 1.0.9. The operator controls the
game. Archipelago does not deliver items or DeathLink events during these trials. Captures, test profiles,
disc images and save backups are kept outside the repositories.

## Test builds and recovery

The regional profiles use independent Wii saves and emulator savestates copied from the matching T48
Valhalla runs. Each profile has a separate backup of both. The local AP seed is `02053695854357871005`,
slot 1 `T42Samus`, with embedded ID `feff34a59dd5bb86bdf6fc47ddde50db` on both discs.

| Disc | DOL build | Regional patches |
| --- | --- | --- |
| PAL `RM3P01` Rev 0 | `2007/08/24 16:52 Build v3.453 (mp3)` | Deflicker off. All four filter records contain `08 08 0A 0C 0A 08 08`. |
| NTSC-U `RM3E01` Rev 0 | `2007/07/27 13:13 Build v3.436 (MP3)` | MP3Update and Disable Deflicker on. All four filter records contain `00 00 15 16 15 00 00`. |

The disc headers and DOLs confirm the revisions, seed ID and filter bytes. Both text sections of each test DOL
match the original regional executable byte for byte. The NTSC-U build log records application of both patches,
and `InGameAudio.pak` and `NoARAM.pak` match the published MP3Update digests in the project's binary comparison.
This checks MP3Update independently of the DOL filter settings. [MP3Update comparison](AP_MP3UPDATE_PAL.md#file-sizes-and-sha-256)

The first PAL capture used the refill test configuration with CPU Clock Override off. The restarted profiles use
the operator's installed PrimeHack binary and copied input, graphics and gameplay settings, including Vulkan,
CPU Clock Override at `4.59×`, Fast Disc Speed, the global cheat setting enabled and PrimeHack Noclip off.
Storage paths were excluded from the import. An additional PAL profile has copied Bryyo and Pirate Homeworld
saves from the separate T21 seed (`1907c1b0c3de38481eb768f70eae8206`, Deflicker on). The NTSC-U backups cover
Valhalla. [T48 and T51 setup](AP_ENERGY_TANK_REFILL.md#t48-ntsc-u-live-test) ·
[T21 save checkpoints](AP_EVENT_TRAPS_T21.md#test-setup)

## Measurement

The [standalone probe](../apworld/tools/live/deathlink_probe.py) checks the running disc ID, revision, seeded
build string, four filter records and five death-path instruction words before sampling. It records `GS`,
the holder, CPlayer, vtable, area, world, `PS = [GS + 0x24]`, `[CPlayer + 0x35A0]`, raw `PS[0]`, the `0x80`
mask, big-endian energy at `PS + 0x0C`, and the float at `CPlayer + 0x3530`. The trace also includes Power Beam
capacity and slots 20, 41 and 47. A missing or invalid CPlayer leaves the timer field empty. Treat isolated
inconsistent pointer readings during updates as unresolved.

`watch` records every wall-clock sample with a nominal 5 ms sleep. Because it has no emulator frame ID or
frame-boundary callback, repeated values can be from the same frame and reads may straddle an update.
Consecutive-frame coverage needs a frame identifier or a verified single-step trace. For 0.5-second polling,
measure the continuous interval from positive timer confirmation on the same CPlayer through the last valid
sample. Compare it with 0.5 seconds and account for any pauses, gaps or identity changes.

For the baseline capture, run the following with `dolphin_memory_engine` installed and a single PrimeHack
instance using the disposable profile. Direct stdout to a file outside the repository.

```text
python apworld/tools/live/deathlink_probe.py --game-id RM3P01 --seed-id feff34a59dd5bb86bdf6fc47ddde50db --deflicker off watch
```

Use `RM3E01` and `--deflicker on` for the NTSC-U disc. The zero-energy action is a separate `zero-once`
command requiring the verified baseline world, area and exact energy. The operator pauses the emulator and
confirms the recovery save and absence of damage before using it.

## PAL Rev 0 (`RM3P01`)

### Frontend and loading

The first live session verified the expected build, seed, Deflicker state and instruction words. Across 32,039
wall-clock samples, the gaps were 5.53 ms median, 5.82 ms at the 99th percentile and 7.31 ms maximum. Times below
are relative to the start of that capture.

| Seconds | Condition | Holder / CPlayer | GS / PS | Raw alive / energy / timer |
| --- | --- | --- | --- | --- |
| 0.017 | FrontEnd `0xF4A9F72C65FBAE26` | `0x80A16540` / absent | `0x80998DC0` / `0x80995B20` | `0x86` / `99.0` / unavailable |
| 44.897 | Load, roots temporarily unavailable | absent / absent | absent / absent | unavailable |
| 44.913 | Valhalla world `0xC133F919C108BDF9` appeared | absent / absent | `0x80A48860` / `0x80995B20` | `0x86` / `99.0` / unavailable |
| 55.334 | CPlayer appeared, area `0xFFFFFFFF`, Power Beam capacity `0` | `0x8099E2E0` / `0x80B7E1A0` | `0x80A48860` / `0x80995B20` | `0x86` / `99.0` / `0.0` |
| 64.333 | Power Beam capacity `1`, area still `0xFFFFFFFF` | same | same | `0x86` / `99.0` / `0.0` |
| 74.321 | Area `0x2` | same | same | `0x86` / `99.0` / `0.0` |

Once valid, the player vtable was `0x80595238` and the player-owned PS matched the global PS. The mask was set
even in FrontEnd, and the CPlayer and initialized inventory preceded area initialization. These observations
support requiring a positive gameplay signal before arming DeathLink.

### Ordinary damage and Continue

The first session registered six nonlethal damage steps from `99.0` to `84.0`. Raw `PS[0]` stayed `0x86` and
the timer stayed `0.0`. After the restart, ordinary damage in Repair Bay (Valhalla area `0x4`) killed the player.
CPlayer used vtable `0x80595238` throughout the death interval. `GS` was `0x80A234E0`, both PS paths gave `0x80995B20`, and
the holder and CPlayer initially were `0x80A4DBE0` and `0x80B89540`. The operator saw a death animation followed
by the Game Over sequence and then selected Continue.

| Seconds in restarted capture | Event | Energy | Raw alive / bit | Timer |
| --- | --- | --- | --- | --- |
| 21.757125 | Penultimate damage step | `3.0` | `0x86` / `1` | `0.0` |
| 21.773349 | First sample at one energy | `1.0` | `0x86` / `1` | `0.0` |
| 21.790003 | First lethal sample | `0.0` | `0x06` / `0` | `0.016666668` |
| 25.321872 | Last valid CPlayer sample | `0.0` | `0x06` / `0` | `3.5166640` |
| 25.327451 | Holder and CPlayer absent, old GS/PS still readable | `0.0` | `0x06` / `0` | unavailable |
| 40.441387 | Roots cleared during Continue | unavailable | unavailable | unavailable |
| 40.463623 | New GS `0x8099EE20` with PS restored, CPlayer still absent | `99.0` | `0x86` / `1` | unavailable |
| 46.218432 | Restored living player in area `0x2`, holder `0x80A5CEE0`, CPlayer `0x80A903C0` | `99.0` | `0x86` / `1` | `0.0` |

The candidate signal stayed readable for approximately **3.53 seconds** with matching player-state pointers.
All 211 distinct positive timer values from `0.016666668` to `3.5166640` appeared in order with increments of
about `1/60` second. The 648 wall-clock samples in that window had gaps of 5.54 ms median, 5.83 ms at the
99th percentile and 6.06 ms maximum. A fixed 0.5-second poll would sample the valid dead state in every phase
of the interval, including when confirmation takes two polls. An implementation needs to observe the signal
before the old player's pointers disappear; the global PS can retain the dead byte afterward. The first lethal
sample already had a positive timer, so this trace does not order the bit store and first timer store within a
game update.

### Isolated zero-energy write

After Continue, the operator saved the living player in Docking Bay 5 (Valhalla area `0x2`) in a separate
emulator slot and paused PrimeHack. The savestate was backed up and its copy matched by hash. The probe verified the running
build and a stable baseline at `99.0` energy with both PS paths at `0x80995B20`, CPlayer `0x80A903C0`,
alive byte `0x86` and timer `0.0`. One write to `0x80995B2C` returned `0.0` energy on immediate read-back
with the same pointers, alive byte and timer.

After resuming, the operator's screenshot showed the visor, `00` energy and the `Energy Low` warning.
The operator reported that locomotion and camera movement were stuck, while arm-cannon motion and firing
still worked. There was no death animation or Game Over. All 10,122 samples at zero energy retained `0x86`,
timer `0.0` and matching player-state pointers. The write-to-reload interval was 55.09 seconds including the
initial emulator pause. Reloading the dedicated savestate restored `99.0`, with the same CPlayer, PS, alive
byte and timer. Under these conditions a single zero-energy write produced a distinct, impaired living state.

### Hypermode corruption

The alternate PAL session verified the T21 seed ID, Deflicker on and the same five death-path instructions.
On Pirate Homeworld, entering Hypermode spent one tank (`799.0 → 699.0`) and slot 47 went to `1/1` at
100.095 seconds. It returned to `0/1` at 125.258 seconds without a death. During this interval, CPlayer
`0x80B89060` stayed valid, the alive bit was set and the timer stayed `0.0`.

The operator then reached Corrupted Pool in Bryyo Fire (world `0x9BA9292D588D6EB8`, area `0x9`) and triggered
terminal corruption. The operator saw the corruption animation, the transformation into Dark Samus and the
blue Game Over screen, then chose Continue. The holder was `0x80A13D80`, CPlayer `0x80EC2560` with vtable `0x80595238`,
`GS = 0x80A234E0`, and both PS paths gave `0x80995B20` during the death.

| Seconds | Event | Energy | Raw alive / bit | Timer | Slot 47 |
| --- | --- | --- | --- | --- | --- |
| 268.290126 | Final Hypermode activation spends a tank | `580.0` | `0x86` / `1` | `0.0` | `0/1` |
| 268.305586 | Slot 47 active | `580.0` | `0x86` / `1` | `0.0` | `1/1` |
| 283.313232 | Last living sample | `580.0` | `0x86` / `1` | `0.0` | `1/1` |
| 283.318911 | First cleared alive bit | `580.0` | `0x06` / `0` | `0.0` | `1/1` |
| 283.340660 | First positive timer | `580.0` | `0x06` / `0` | `0.016666668` | `1/1` |
| 286.859640 | Last valid CPlayer sample | `580.0` | `0x06` / `0` | `3.5166640` | `1/1` |
| 286.865198 | Holder and CPlayer absent, old GS/PS still readable | `580.0` | `0x06` / `0` | unavailable | `1/1` |
| 318.775969 | Roots cleared during Continue | unavailable | unavailable | unavailable | unavailable |
| 318.797224 | GS `0x8099EE20`, PS restored before CPlayer | `799.0` | `0x86` / `1` | unavailable | `0/0` |
| 320.173580 | New CPlayer `0x80B322C0`, holder `0x80A5CEE0`, area still `0xFFFFFFFF` | `799.0` | `0x86` / `1` | `0.0` | `0/0` |
| 323.947508 | Area `0x2` in Bryyo Fire, matching PS pointers | `799.0` | `0x86` / `1` | `0.0` | `0/0` |

Four samples had a cleared alive bit and timer `0.0` before the first positive timer sample, 21.75 ms after
the observed edge. The confirmation window from the first positive timer through the last valid CPlayer held
for **3.52 seconds**, enough for one or two fixed 0.5-second polls at any phase of this run. The 655 samples
from the cleared edge until CPlayer vanished had gaps of 5.53 ms median, 5.85 ms at the 99th percentile and
6.13 ms maximum. The timer had all 211 positive values at about `1/60`-second increments. Energy stayed at
`580.0` from before the alive edge through Game Over. A poll that sees the cleared bit at timer zero can retain
the edge for a subsequent confirmation poll on the same player. The positive energy value would still pass
E31's energy check during that death, so the death state also needs to gate refill eligibility.

T08 independently observed the red bar, Game Over and inventory restoration in Bryyo Fire. T15 recorded a
byte-identical inventory restore after death. Those trials did not sample the alive bit or timer.
[T08 checkpoints](AP_PLAYTEST_T08.md#checkpoints) ·
[T15 inventory](AP_SLOT_LIMITS.md#5-t15-do-capacities-drop-through-game-events)

## NTSC-U Rev 0 (`RM3E01`)

### Frontend, ordinary damage and Continue

The probe verified Rev 0, the running seed, Deflicker on and the five instruction words in the NTSC-U session.
In FrontEnd at 4.269 seconds, `GS = 0x80996760` and `PS = 0x809934C0` remained readable. Raw `PS[0]` was
`0x86` and energy `99.0`, with no CPlayer, no timer and Power Beam capacity `0`. The Valhalla load at 25.367
seconds restored inventory (slot 20 `2/2`) and `299.0` energy while CPlayer was still absent. CPlayer appeared
at 28.764 seconds with area `0xFFFFFFFF`. Area `0x2` appeared at 33.135 seconds.

The ordinary damage trial used Repair Bay (Valhalla area `0x4`). During the death interval, the holder was `0x80A315C0`,
CPlayer `0x80B87AA0` with vtable `0x80592C78`, `GS = 0x80A4B400`, and both PS paths gave `0x809934C0`.
Slot 20 stayed `2/2` across the death and Continue. The operator reported the same visible sequence as in PAL.

| Seconds | Event | Energy | Raw alive / bit | Timer |
| --- | --- | --- | --- | --- |
| 55.319051 | Penultimate damage step | `4.0` | `0x86` / `1` | `0.0` |
| 55.330176 | First sample at two energy | `2.0` | `0x86` / `1` | `0.0` |
| 55.346796 | First lethal sample | `0.0` | `0x06` / `0` | `0.016666668` |
| 58.855839 | Last valid CPlayer sample | `0.0` | `0x06` / `0` | `3.5166640` |
| 58.861365 | Holder and CPlayer absent, old GS/PS still readable | `0.0` | `0x06` / `0` | unavailable |
| 74.540929 | Roots cleared during Continue | unavailable | unavailable | unavailable |
| 74.557131 | GS/PS restored at the same addresses, CPlayer still absent | `299.0` | `0x86` / `1` | unavailable |
| 80.314705 | Restored living player in area `0x2`, holder `0x80A37440`, CPlayer `0x80AFF7E0` | `299.0` | `0x86` / `1` | `0.0` |

The confirmation window was approximately **3.51 seconds**, enough for a fixed 0.5-second poll at any phase
and for a second confirmation poll in that run. All 211 distinct positive timer values appeared with steps of
about `1/60` second, from `0.016666668` through `3.5166640`. The 646 samples in the valid window had gaps of
5.54 ms median, 5.78 ms at the 99th percentile and 6.35 ms maximum. The first dead sample already contained
the first positive timer value. The game-state addresses can be reused after Continue,
so the CPlayer identity and living state also matter when arming again.

### Isolated zero-energy write

After Continue, the operator saved and paused in Docking Bay 5 (Valhalla area `0x2`). The backup of the
separate savestate matched by hash. The verified baseline had `299.0` energy, CPlayer `0x80AFF7E0`, both PS paths at `0x809934C0`,
alive byte `0x86` and timer `0.0`. The single write to `0x809934CC` read back `0.0` with the same living
state. The operator reported the same screen behavior as on PAL. There was no death animation or Game Over.
All 22,310 samples at zero energy retained `0x86`, timer `0.0` and the same matching PS pointers. The
write-to-reload interval was 120.27 seconds including the initial emulator pause. Loading the dedicated
savestate restored `299.0` with the same CPlayer, PS, alive byte and timer.

### Hypermode corruption

The available NTSC-U save set covers Valhalla. A verified save that can trigger corruption on this patched
build is still needed. The timer, alive bit, confirmation window and Continue for that death remain open.

## Evidence required before implementation

- Capture NTSC-U terminal corruption on the shipping patch combination and measure its confirmation window and
  Continue reset. Compare living and dying same-pointer savestate restores and inactive states with the sampled
  edges. Verify a positive active-play gate for pause, cutscenes and transitions. T17 observed a valid PAL
  CPlayer throughout credits, with the ending marker appearing about one minute after victory. [T17](AP_PLAYTEST_T08.md#goal-detection-t17)
- Energy alone failed to produce the native sequence on both builds. The smallest follow-up is a repeatable
  natural lethal hit in Repair Bay with positive pre-hit energy. In PrimeHack's debugger, trace the regional
  health store, death call, alive-bit store and player timer store listed in T50. Record the actual target entity,
  caller and arguments, then resume and match the visible animation, Game Over and Continue. For an incoming
  application proof, use an identical disposable baseline and test one game-thread native damage request with
  that verified target and arguments. Compare both traces before introducing an AP event or proposing a persistent
  hook. Restore the baseline between runs. [T50 native path](AP_DEATHLINK_T50.md#pal-and-ntsc-u-evidence)
- Repeat ordinary death on PAL with Deflicker on and corruption on PAL with Deflicker off for a complete
  patch-variant comparison. Verify application, active and ending gates, and Phaaze lockout per build. Follow
  with the two-slot protocol, opt-out, duplicate, overlap, echo and E31 refill-ordering tests.
  [T50 live matrix](AP_DEATHLINK_T50.md#live-verification-plan)
