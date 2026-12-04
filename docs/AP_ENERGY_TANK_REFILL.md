# Energy Tank refill in PrimeHack

## T27 PAL measurements (RM3P01)

On PAL Rev 0, current energy is a big-endian IEEE 754 binary32 (`>f`) at `CPlayerState + 0x0C`.
The stock AP client increased slot 20 from `0/0` to `1/1` while current energy stayed at `94.0`.
One four-byte write brought energy to `199.0` and displayed a full tank, matching the normal PAL pickup.
Subsequent damage remained until the player used the ship. T27 covered PAL Rev 0.

## Setup

- 2026-11-27, PrimeHack 1.0.9. The AP run began in a previously empty slot on the G.F.S. Valhalla. The player
  made a separate pre-delivery savestate while injured. The comparison used the G.F.S. Olympus on the unmodified
  PAL disc, after the AP server and client were stopped.
- Prime3AP world/client 0.4.0 and Archipelago 0.6.8. A local solo seed was generated with default MP3 options and
  generator seed `270027`. The AP seed name was `91933537214420383970`, slot 1 `T27Samus`, ISO seed ID
  `c1521cb9a420640bb05425493946793d` (verified from the ISO and matched by the live client).
- PAL ISO built with the regional patches disabled. The private server listened on `127.0.0.1:38287`.
  The first Energy Tank was a single server-console `/send T27Samus Energy Tank`, delivered through the regular
  `ReceivedItems` and inventory reconciliation path.
- Probe samples were read every 0.2 s and checked against the user's HUD. The recorded times below are local.
  See [T08 B1 and B4](AP_PLAYTEST_T08.md#findings), [PAL player state and inventory](AP_MEMORY_MAP.md#2-field-table-pointer-chains),
  [ship save behavior](AP_SLOT_LIMITS.md#5-t15-do-capacities-drop-through-game-events) and
  [client reconciliation](AP_CLIENT.md#4-item-giving-t07-spec-e9-e11).

## Address and maximum energy

Square brackets indicate a big-endian 32-bit pointer dereference. Re-resolve the chain for each sample.

| PAL chain / check | Value at the refill |
|---|---|
| `GS = [0x80680234]` | `0x80A214C0` |
| `PS = [GS + 0x24]` | `0x80995B20` |
| `PS + 0x0C`, current energy, `>f` | `0x80995B2C` |
| `PS + 0x144`, slot 20, `>II` amount/capacity | `0x80995C64`, `1/1` |
| `[0x805C7570 + 0x28]`, CPlayer holder | `0x80A16800` |
| `[holder + 0x2184]`, CPlayer with vtable `0x80595238` | `0x80B8A5C0` |

The PAL DOL routine at `0x80191F38` loads the **amount** at `PS + 0x144` (`lwz` at `0x80191F44`) and computes
`99.0 + 100.0 * amount`. The sampled slot 20 values `0/0` and `1/1` give maxima of 99 and 199. The normal energy
adjustment routine at `0x80191FA4` reads and stores the float at `PS + 0x0C` (`lfs` at `0x80191FC8`, `stfs` at
`0x80191FE4`) and clamps it using that maximum. The tank branch in the pickup code at `0x801921E0` adds 9,999
through the slot-18 energy path. This explains the game-side full refill on the normal pickup path. A direct slot 20 write
updates the inventory without executing this path. Slot 18's stored amount/capacity stayed `0/0` throughout the AP
test. The neighboring float at `PS + 0x08` stayed `99.0` through damage, healing and the manual refill, then read
`199.0` after the regular save was loaded.

## Live measurements

The HUD shows the current bar and the tank indicators. With one full tank it shows 99 plus the filled tank, while
the float records the total. Values in the slot columns are amount/capacity.

| Time | Action | HUD after action | Current energy before → after | Slot 20 before → after |
|---|---|---|---|---|
| 16:02:21 | Fresh AP game | 99, 0 tanks | `99.0` (`42c60000`) | `0/0` |
| 16:03:43 | Damage | 97, 0 tanks | `99.0 → 96.5` (`42c10000`) | `0/0 → 0/0` |
| 16:04:12 | Heal by saving at the ship | 99, 0 tanks | `96.5 → 99.0` | `0/0 → 0/0` |
| 16:05:30–34 | Two hits, followed by the pre-delivery savestate | 94, 0 tanks | `99.0 → 96.5 → 94.0` (`42bc0000`) | `0/0 → 0/0` |
| 16:06:56 | One tank received from the AP server (B1) | One tank added | `94.0 → 94.0` | `0/0 → 1/1` |
| 16:07:20 | One explicit refill, with successful read-back | Full with 1 tank | `94.0 → 199.0` (`43470000`) | `1/1 → 1/1` |
| 16:07:51–54 | Two more hits | 94, 1 tank | `199.0 → 196.5 → 194.0` (`43420000`) | `1/1 → 1/1` |
| 16:08:29 | Regular ship save with the delivered tank | Full with 1 tank | `194.0 → 199.0` | `1/1 → 1/1` |
| 16:10:28 | Load the regular ship save from the game selection menu | Full with 1 tank | `199.0` | `1/1` |
| 16:12:37 | Load the injured pre-delivery savestate | — | `199.0 → 94.0` | `1/1 → 0/0` |
| 16:12:38 | Client restores the already received tank (B4) | 94, 1 empty tank | `94.0 → 94.0` | `0/0 → 1/1` |

After the refill the damage remained for about 35 seconds, until the ship save healed the player. The client stayed
connected throughout and the probe issued a single write. The ship save independently demonstrated the same
`199.0` full-energy value reached by the probe, using the game's own healing.

During the regular load, the probe lost the active CPlayer. It then resolved `GS = 0x80A3BD20`, holder
`0x80998DC0` and CPlayer `0x80B89B20`. The resulting `PS` remained `0x80995B20`, so the same field offset read
the saved tank and full energy through a newly resolved chain. Persistence of injured energy in a regular save
remains unconfirmed because the ship itself heals.

The older savestate restored `GS = 0x80A214C0`, CPlayer `0x80B8A5C0`, zero tanks and the saved injury without an
invalid-player sample at the 0.2 s cadence. The client logged the same `Energy Tanks 0/0 -> 1/1` write as it did at
initial delivery. Only the original delivery produced a receipt, and it was the only tank the server sent. This
shows why the inventory write or read-back by itself is insufficient to authorize a health write. This older
state changed `GS` back to its pre-load value, while [T08 B6](AP_PLAYTEST_T08.md#findings) also observed
same-pointer savestate jumps.

### Normal Energy Tank pickup

The read-only probe saw the original PAL build string and the G.F.S. Olympus world ID `0x37A9E86F0A0CAF6F`.
At the Ventilation Shaft pickup, it resolved `GS = 0x80A214C0`, CPlayer `0x80B8D2A0` and `PS = 0x80995B20`.

| Time | Sample | HUD | Current energy (raw bytes) | Slot 20 | Slot 18 |
|---|---|---|---|---|---|
| 17:16:35 | Before picking up the first tank | 98, 0 tanks | `97.44999694824219` (`42c2e666`) | `0/0` | `0/1` |
| 17:17:07 | After picking up the tank | Full with 1 tank | `199.0` (`43470000`) | `1/1` | `0/1` |

Both the normal pickup and the AP test write reached the same float and full HUD. The neighboring float at
`PS + 0x08` remained `99.0` across the pickup.

## Repeat the measurement

With `dolphin-memory-engine` installed, run the [probe](../apworld/tools/live/energy_probe.py) with Python from the repo
root. Use `read` for one sample or `watch` for changes. For the one-time write, use a disposable AP test save and keep
the player safe and stationary. Supply the verified AP seed ID, the two observed slot readings and the exact current
energy read from memory. The probe checks the disc revision, DOL build, active player and initialized inventory,
requires the expected live values, and reads back immediately. It writes four bytes of current energy only.

```powershell
venv\Scripts\python.exe -I apworld\tools\live\energy_probe.py read
venv\Scripts\python.exe -I apworld\tools\live\energy_probe.py watch
venv\Scripts\python.exe -I apworld\tools\live\energy_probe.py refill --seed-id c1521cb9a420640bb05425493946793d --before 0 0 --after 1 1 --energy 94
```

## T48 client integration

T48 records the receipt-based behavior released in v0.4.1 under E25. E31 supersedes it for v0.4.2. [T51 behavior and coverage](#t51-refill-on-grant-or-restoration)

### Confirming deliveries

Archipelago 0.6.8 sends an index-zero snapshot on connection or `Sync` when the server has items. It otherwise uses
the position after the items already sent. CommonClient replaces its list at index zero, appends only at the current
length, and requests `Sync` for other indices. The MP3 client compares the resulting list with its known history
after CommonClient handles the packet. [CommonClient 0.6.8](https://github.com/ArchipelagoMW/Archipelago/blob/0.6.8/CommonClient.py)

- The history is keyed by seed name, team and slot and kept for the life of the client process. A receipt is identified
  by its position. Identical `NetworkItem` entries at separate positions can each count, including consecutive console sends.
- The first accepted history of each connection is its baseline. A reconnect snapshot must match the known prefix and
  absorbs any missed deliveries into that baseline. If the server has no items and omits its initial snapshot, the first
  later index-zero history is the baseline. A fresh process starts with no receipt history. T43 covers durable tracking,
  offline deliveries, and interruption around a health write.
- A resync on an established connection can confirm an appended suffix if every known position still matches. Replays
  add no positions. A shortened or conflicting snapshot drops any pending refill and retains the known positions. A
  matching full history re-establishes the baseline. CommonClient's list remains the source for E11 inventory targets.
- Starting inventory (`location = -2`), history absorbed as a baseline, and inventory restoration give no refill entitlement.

### From grant to refill

- The client considers eligible receipts while the connected seed matches and the inventory comparison has settled.
  At the next comparison the slot 20 write must extend the target beyond the tanks already owed, and raise both the
  amount and capacity. This also covers a new delivery received while earlier tanks need to be restored.
- The next poll must read back the exact amount and capacity written. Before writing current energy, the client
  checks the disc revision, rereads the seed ID, resolves CPlayer, CGameState, CPlayerState and the world, checks
  `PowerBeam.capacity`, and checks slot 20 again. Energy must be positive and finite and below the new maximum for
  a write. The refill uses `99 + 100 × confirmed slot 20 amount`. A batch of tanks confirmed in one grant yields one
  refill. The attempt is consumed even when energy is already full or the checks fail.
- Loading that changes the player or game-state pointers, changing worlds, the menu, invalid inventory, a wrong seed,
  losing Dolphin or the AP connection, and a failed tank read-back discard pending entitlement. An inventory retry
  uses the normal E11 backoff rules. Without a new receipt, a savestate reload cannot re-arm the refill. A savestate
  loaded during the single-poll grant/read-back window can go undetected if it preserves the pointers and expected
  tank values. Death and Hypermode transitions in that window have no dedicated detector.

### T48 PAL live test

On 2026-11-28, PrimeHack 1.0.9 and Archipelago 0.6.8 ran with a fresh PAL `RM3P01` Rev 0 profile and a fresh local
AP server. The patched ISO used the reduced Valhalla seed `02053695854357871005`, slot 1 `T42Samus`, seed ID
`feff34a59dd5bb86bdf6fc47ddde50db`, with regional patches disabled. The server delivered one tank through `/send`.

| Local time | Event | Slot 20 amount/capacity | Current energy |
|---|---|---|---|
| 20:47:00 | Injured before delivery, after making the savestate | `0/0` | `94.0` |
| 20:47:02 | Client granted the tank and logged one refill | `1/1` | `199.0` |
| 20:47:51 | Player took damage again | `1/1` | `194.0` |
| 20:48:24 | Reloaded the pre-delivery savestate and the client restored the tank | `1/1` | `94.0` |

`CPlayerState` remained `0x80995B20` and `CGameState` remained `0x80A48860` across the reload. The client log showed
two inventory writes and one energy write, with no second receipt. Fake-memory tests exercise duplicate packets,
resync, reconnect, several tanks in one grant, failed read-back and pre-write checks.

### T48 NTSC-U live test

The second run used PrimeHack 1.0.9, Archipelago 0.6.8 and `RM3E01` Rev 0 with MP3Update and Disable Deflicker
enabled. The fresh PrimeHack profile used the same seed and slot as PAL. The server loaded the history containing
the PAL test delivery. The first NTSC-U client ran with the energy write disabled until the probe and the ship save
confirmed the field and maximum. `CPlayerState` resolved to `0x809934C0`, so current energy was `0x809934CC`
(`PS + 0x0C`, big-endian float) and slot 20 was `0x80993604` (`PS + 0x144`).

| Local time | Event | Slot 20 amount/capacity | Current energy |
|---|---|---|---|
| 20:50:08 | Client restored the first tank from server history | `0/0 → 1/1` | `99.0 → 99.0` |
| 20:50:59 | New AP delivery with the client refill disabled | `1/1 → 2/2` | `94.0 → 94.0` |
| 20:51:00 | Explicit one-time probe write, confirmed by read-back and the HUD | `2/2` | `94.0 → 299.0` |
| 20:51:15 | Damage after the probe write | `2/2` | `294.0` |
| 20:51:33 | Normal ship save and in-game heal | `2/2` | `294.0 → 299.0` |
| 20:53:13 | After client restart with NTSC-U enabled, a new AP delivery refilled once | `2/2 → 3/3` | `294.0 → 399.0` |
| 20:53:31 | Reloaded the injured two-tank savestate and restored the third tank | `2/2 → 3/3` | `294.0 → 294.0` |

The ship independently confirmed the same `299.0` maximum at two tanks. The HUD showed two full tanks, one empty
tank and 94 on the bar after the reload. The automatic client write is enabled
for the verified Rev 0 DOL builds `RM3P01` and `RM3E01`. The live T48 runs used PAL without Deflicker and NTSC-U
with MP3Update and Disable Deflicker. The alternate patch settings were covered by the T42 boot tests. Live refill
coverage for those settings, several tanks in one delivery, and death or Hypermode during delivery remains open.

## T51 refill on grant or restoration

On verified PAL and NTSC-U Rev 0 builds, E11 restores missing Energy Tanks from the client's current AP targets.
The next poll must confirm the exact slot 20 amount and capacity written, and both must have increased. The
client rechecks the build, seed ID, active player, game state, world and exact slot value before writing current
energy. A positive energy value below the new maximum is filled to `99 + 100 × confirmed tank amount`. A grant of
several tanks in one write gives one refill. When the game already holds the tanks, repeated packets and later
polls preserve damage.

### Fake-memory coverage

The client tests use Archipelago 0.6.8 packet handling and count writes to `CPlayerState + 0x0C`. They cover delivery,
initial history including starting inventory, reconnect, restart, older saves and a savestate load with unchanged
pointers. Other cases cover a multiple-tank batch, the slot cap, duplicate packets, damage after a refill, a wrong
seed, player and revision changes, implausible energy and a failed exact read-back followed by an inventory retry.

The restart test exercises interruption before the slot write, after it and after the energy write. A restart with
the tank missing can grant it and refill. If the inventory write survives an interruption before the refill, the
next reconciliation finds the tank already present and keeps the current energy. Damage after a completed refill
also survives a restart. [T43 test matrix](AP_TANK_RECEIPT_PERSISTENCE_T43.md#test-matrix)

### Live setup

On 2026-11-29, the source client connected to local Archipelago 0.6.8 rooms for the reduced Valhalla seed
`02053695854357871005`, slot 1 `T42Samus`, seed ID `feff34a59dd5bb86bdf6fc47ddde50db`. The user loaded
the savestates and took damage in PrimeHack. The read-only probe sampled slot 20 and current energy at
`CPlayerState + 0x0C` every 0.2 seconds. The room log recorded each server delivery and the client log recorded
the inventory and refill writes.

### PAL Rev 0 (`RM3P01`)

The room started with no Energy Tank history. The server sent one tank after the injured savestate was loaded.

| Local time | Event | Slot 20 amount/capacity | Current energy |
|---|---|---|---|
| 03:04:38 | Injured savestate before delivery | `0/0` | `94.0` |
| 03:05:07 | AP delivered the tank and the client refilled | `0/0 → 1/1` | `94.0 → 199.0` |
| 03:05:36–37 | Reloaded the same savestate with the client connected | `1/1 → 0/0 → 1/1` | `199.0 → 94.0 → 199.0` |
| 03:05:51–58 | Took damage with the restored tank | `1/1` | `199.0 → 189.0` |
| 03:06:15 | Reloaded the old savestate with the client stopped | `1/1 → 0/0` | `189.0 → 94.0` |
| 03:06:30 | A fresh client process fetched the existing server history | `0/0 → 1/1` | `94.0 → 199.0` |

The holder, CPlayer, CGameState and CPlayerState addresses stayed the same across the reloads. The room log
recorded one tank delivery and the client logs recorded three inventory writes and three refills. Damage remained
at `189.0` while the tank was present until the next load.

### NTSC-U Rev 0 (`RM3E01`)

The room began with two tanks in server history to match the injured two-tank savestate. After the client
confirmed the seed and received that history, the room sent a third tank.

| Local time | Event | Slot 20 amount/capacity | Current energy |
|---|---|---|---|
| 03:08:15–32 | Loaded the injured savestate and connected with both tanks already present | `2/2` | `294.0` |
| 03:08:39 | AP delivered the third tank and the client refilled | `2/2 → 3/3` | `294.0 → 399.0` |
| 03:09:15–23 | Took damage with the third tank present | `3/3` | `399.0 → 389.0` |
| 03:09:52–53 | Reloaded the older two-tank savestate with the client connected | `3/3 → 2/2 → 3/3` | `389.0 → 294.0 → 399.0` |
| 03:10:05–10 | Took damage again with the restored tank | `3/3` | `399.0 → 391.5` |

The client log confirmed `2/2 → 3/3` on reload. The probe's first sample after loading caught `3/3` at `294.0`
between the tank and energy writes. The holder, CPlayer, CGameState and CPlayerState addresses stayed the same.
The room delivered the third tank once. Its first grant and restoration each produced one refill. Damage
persisted after both refills.

## T49 offline coverage

Fake-memory tests in `test_client_items.py` (`test_t49_*`) found no client defect. They cover:

- Several tank packets before one poll: one `0/0 → 4/4` write and one refill. A tank arriving inside the read-back
  window gives one refill per confirmed increase (`199`, then `299`).
- Death and Continue without DeathLink: a save without the tank is restored and refilled once. A save that already
  holds it keeps the damage. A death between the tank write and its read-back cancels that refill. The restoration
  after Continue refills once.
- Hypermode items batched with tanks give one refill. The client does not model Hypermode energy, so energy spent on
  Hypermode counts as damage and stays until the next tank increase.
- A pending or running DeathLink death holds or drops the refill (class `Items` in
  `test_client_deathlink.py`, T57).

Same-pointer savestate inside the one-poll read-back window:

- A state without the tank fails the exact read-back, so it gets no refill. E11 logs a read-back warning and
  restores the tank after the 5 s backoff. That restoration refills once.
- A state that already holds the written tank matches the read-back exactly, so its energy is refilled once. No
  further refill follows. The client cannot tell this state from the confirmed write. Neither the energy (damage
  changes it) nor other inventory slots (identical across timelines) separate them reliably. No additional state
  check is added. The exposure is one poll (0.5 s) and one refill to the correct maximum.

### T49 live checklist

Use a disposable AP save, the [probe](../apworld/tools/live/energy_probe.py) `watch` and the client log.

1. PAL with Deflicker enabled, NTSC-U without MP3Update: deliver one tank while injured. Expect one refill each.
2. Send two tanks in one `/send` burst. Expect one write and one refill to `99 + 100 × tanks`.
3. Die with a pending delivery, then Continue from a save without the tank. Expect one restoration refill.
4. Enter Hypermode, leave it injured, receive a tank. Expect one refill. Note any Hypermode energy oddity.
5. Load a same-pointer savestate right after a delivery. Record whether the log shows a read-back warning and
   whether more than one refill appears.
6. NTSC-U run with the published APWorld in Archipelago 0.6.8 (T47 packaging case): one delivery, one refill.
