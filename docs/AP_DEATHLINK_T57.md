# DeathLink in world and client (T57)

**Status: T57a, offline built and offline checked. Nothing in this document has been confirmed live.** The live part is the [T57b checklist](#t57b-checklist). Inputs: E30 to E36, [T50](AP_DEATHLINK_T50.md), [T55 gate rules](AP_DEATHLINK_T55.md#gate-rule-for-the-client-t57), [T56 mailbox ABI 1](AP_DEATHLINK_T56.md#mailbox-abi-1).

The first two sections were written before the code.

## What Archipelago 0.6.8 does

Read from the 0.6.8 sources (`CommonClient.py`, `MultiServer.py`, `Options.py`), not from memory.

| Point | Finding | Consequence |
| --- | --- | --- |
| Tag | `update_death_link` changes `ctx.tags` and sends `ConnectUpdate`. `send_connect` sends the current tags. The tags are never cleared by CommonClient. | The client clears the tag in `reset_server_state`, otherwise a reconnect or another slot would announce it before anything is checked. |
| Tag changes are visible | The server prints every tag change to all players. | No switching with every menu, load or pause. The tag follows the verification, the gates are local. |
| Send | `send_death` sets `last_death_link = time.time()`, then sends `Bounce` with `time`, `source` and `cause`. `send_msgs` drops silently without an open socket. | Own send function with the same packet. It registers `time` as its own before the first `await`. |
| Routing | `Bounced` goes to every connection of the team with the tag, **including the sender**. | Own events have to be filtered. |
| Loopback filter | `Bounced` is dropped only if `time == last_death_link`. `on_deathlink` raises `last_death_link` to the larger value. | If another event arrives between send and loopback, the own event passes the filter. Duplicates with another event in between pass it, too. The client keeps its own lists. |
| Time stamp | The sender's wall clock, not validated. | Used as an identity only, never as an age. |
| Validation | None. `on_deathlink` runs inside the network loop, and an exception there closes the connection. | The override never raises and ignores malformed data. |
| `source` | The current alias of the sender (`player_names`). | The own name is refused in addition to the own time stamps. |
| Delivery | No replay after a reconnect, no acknowledgement. | Nothing is resent or queued on either side. |
| Goal | `_read_client_status_<team>_<slot>` stays at 30 after a goal. | The client asks for it, so a restart after the victory stays closed. |
| Option | `DeathLink` is a `Toggle`, default off. | Subclass with an experimental description. |

## State machine

One step per poll, in this order: verify, read the sample, read the mailbox, resolve the open request, look for a death, arm, apply a waiting event. The sample is read before the mailbox: if a refired request killed the player in the sample, the mailbox read afterwards must already show it.

| State | Meaning |
| --- | --- |
| *off* | Not a DeathLink seed, or the running game is not verified. No reads (other seed) or reads only (not verified), never a write. |
| *unarmed* | Verified. A death seen here is never sent, an event is dropped. |
| *armed* | Two consecutive samples with all gates open, same player, frame counter advanced by a plausible amount (C2 to C4). Stays armed through pause, scan text and cutscenes while the same life continues. |
| *request* | A request is in the mailbox, is being withdrawn, or is firing (`result` 1). Deaths are not sent, items are held. |
| *dead* | A death is known, with its origin (local, remote or unknown). Left only by T55's re-arm rule, then *unarmed*. |

| Event | Transition |
| --- | --- |
| **Local death** | Armed, same player, alive bit clear, timer above 0, plausible frame advance and timer, no request open before this poll: latch *dead (local)* first, then send once. Alive bit clear with timer 0: wait for the next poll. Everything else: *dead* without sending. |
| **Incoming** | Waits only for the next poll. Applied if armed, online and before the victory, all gates open on this and the previous poll, no request open. Otherwise dropped with the reason. A second one in between is dropped. |
| **Publish** | Verify again, read a fresh sample and mailbox, note the request, then `issue_frame`, check word, ID. The request counts as open from before the first write, also if a write fails. |
| **Next poll** | Not consumed: withdraw (ID first) and drop. It counts as open until the frame counter has advanced by 2 and `last_id` was read again. |
| **Result 1** | Not final, stay in *request*. |
| **Result 2** | No effect. Deaths in the next 600 frames of this life are not sent, in case the effect is delayed. |
| **Result 3** | *dead (remote)*, whatever the sample shows. Covers the Hypermode death and a late timer. |
| **Result 4** | Dropped, reason from `gate_fail`. |
| **Echo** | Only *armed* can send, and an open request or a known death excludes it. |
| **Own event** | Dropped by time stamp and by name. |
| **Rollback** | `last_id` or `request_id` differs from what this client last wrote or read: clear the client line, take the new `last_id` as baseline, *unarmed* or *dead (unknown)*. Never sent. |
| **Load, savestate, gap** | Other pointers or world, frame counter backwards or too far ahead, no poll for 2.5 s: *unarmed*, an open request is withdrawn. |
| **Server lost** | An open request is withdrawn at the next poll, waiting events are dropped. The state goes on, so a death seen offline is known and is not sent later. |
| **Emulator lost** | Everything is forgotten, *unarmed*. On return: verify, clear a leftover request, new baseline. |
| **Hook gone** | Message, tag removed, no writes, *off*. On return as above. |
| **Client restart** | Starts *unarmed*. A leftover request is cleared. A running death is no edge. A death within the two polls of arming is not sent. |
| **Client end, error** | The request is withdrawn while the memory is still reachable. After a crash only the lease of 60 counted frames (hook) and the restart rule remain. |
| **Ending** | Phaaze never arms and never opens the gates. After the victory (detected, sent, or known to the server) nothing is sent or received. |

**Changed while building.** Four rules were added or changed after the tables above were written, each because a test or the server run showed the need:

- **Time base.** `gate_time` in the mailbox (time base of the last gated frame) must not run backwards or faster than twice the clock. Without this, a savestate whose frame counter happens to fit, for example one saved during a remote death, is not recognised. Remaining gap: a state from less than about 1 s in the future, or almost exactly a multiple of 70.7 s back (32-bit wrap).
- **Timer.** At a local edge the timer may not be larger than `(2 × frames since the last living sample + 10) / 60`. A dying savestate with a fitting frame counter usually fails this.
- **Server lost.** The request is withdrawn at once in `reset_server_state`, not only at the next poll.
- **Event age.** An event may be at most 1.5 s old when its poll runs, not 1.0 s. The real server run dropped a correct event at 1.0 s, because the poll interval of 0.5 s plus the poll itself can exceed it. After a lost connection to the game, waiting events are dropped at once anyway.

## What was built

| File | Change |
| --- | --- |
| `options.py` | `MP3DeathLink`, a subclass of Archipelago's `DeathLink` (default off, described as experimental). `death_link_enabled(slot_data)`: only `true` or `1` means on. A missing key (seeds before T57), strings and other numbers mean off. |
| `__init__.py` | `slot_data["death_link"]` (bool). Universal Tracker rebuilds the option from it. The all-defaults shortcut of T29 (Screw Attack in the own world) ignores the option, so DeathLink never changes the item placement. |
| `output.py` | `death_link` in the patch data, written to the file only when true (T56). |
| `client/deathlink.py` | The state machine, the reads of the gate fields (C2, C3), the hook verification and all mailbox writes. |
| `client/context.py` | Option from `slot_data`, tag, own `on_deathlink`, own send function, goal status from the server, E31 hold, poll interval, withdrawal on server loss, error and client end. |
| `test/hooked_game.py`, `test/test_client_deathlink.py`, `test/test_deathlink_mutations.py` | Fake game with the real hook bytes, scenarios, mutation test. |
| `test/test_options.py`, `test/test_tracker.py` | Option, slot data, patch data, same placement with and without, Universal Tracker. |

The hook, the patch tool, `world_version` and the release files are unchanged. No hook bug was found.

### Order of the tag (point 2 of the task)

The tag is set only when all of these hold: the seed has DeathLink, the client is logged in, the server has answered the goal status and no goal is known, and the running game passed the check of disc ID, revision (`0x80000007 == 0`), seed ID of this slot, call (`bl` to the hook), code, request record, magic and ABI version. The check runs in every poll, also in the title menu and while loading, because the hook is part of the executable. The tag stays through pause, menus and loads. Reason: the server prints every tag change to all players, so a tag that followed the gates would flood the chat. Whether an event may be applied is decided locally in each poll.

The tag goes when the verification fails (other ISO, savestate without hook, emulator gone, reset until the executable is loaded) or the server connection ends. Without the hook the client writes nothing to the mailbox, sends nothing and refuses every event with the reason. After a successful check it clears a request left in the game, takes `last_id` as baseline and needs two polls to arm.

### Local death (point 3)

Edge of the alive bit with a positive timer on the same armed player (holder, CPlayer, GameState, PlayerState, world), frame counter between 1 and `120 × elapsed + 5` frames ahead, time base and timer plausible, at most 2.5 s since the previous poll. The dead state is latched before the packet is sent, so there is exactly one send per death, and none if the send fails. A death that the client could not see from an armed life is never sent later (client started during the death, emulator or server connection lost, gap between polls, rollback).

While the seed has DeathLink and the game is verified, the poll interval is at most 0.5 s, counted from the start of the previous poll (`/poll 5` cannot raise it). With the shortest window of 2.54 s this gives at least four chances. A test kills on every frame phase of a 151-frame Morph Ball death.

### Incoming (point 4)

C1 as above. C2: CPlayer with the regional vtable, `[GS+0x24] == [P+0x35A0]`, area not `0xFFFFFFFF`, world not 0, FrontEnd or Phaaze, inventory filled. C3: H4 to H9 (alive, timer 0, finite positive energy, cinematic bit clear, control bit set, state 0/6/0, skip bit clear, not Phaaze). Every pointer is checked for alignment and for the needed bytes in MEM1 or MEM2 before it is followed, as in the hook. C4: two consecutive polls with all of this, same player, frame counter advanced by at least 1 and by a plausible amount, armed. Before writing, the client verifies again, reads a fresh sample and the mailbox, and gives up if anything changed. C5: at the next poll a request that is not consumed is withdrawn, ID first. Nothing is queued. A second event while one is open, while dying or after the death is dropped.

Finding 2 of T56b (a request stays pending in pause, scan text, loading and title): the client withdraws at the next poll in every one of these states, at once when the server connection ends, and when the client ends or the Dolphin loop fails. After a crash only the lease of the hook and the restart rule remain: the next client clears the request before anything else. `result` 1 is never final.

### Echo and rollback (point 5)

Only an armed life can send. A death is never sent if a request was open at the previous poll or is open now, has `result` 1, ended with `result` 3, or ended with `result` 2 less than 600 frames ago (delayed effect). The Hypermode death, where the bit is cleared before the timer starts, is covered by `result` 3. Duplicates are dropped by `(source, time)` in a list of 256 entries per room and slot, kept through reconnects. Own events are dropped by the time stamp of every own send and by the own name and alias.

Rollback: an unexpected `last_id` or `request_id`, a frame counter that runs backwards or too far, a time base that runs backwards, other pointers. The client clears the line, takes the new baseline, does not send the resulting death and needs two polls before it arms again.

**Limit of Archipelago 0.6.8.** CommonClient drops an incoming event whose time stamp equals the receiver's last own or received time stamp, before MP3 code sees it. If two players die in the same clock tick (15.6 ms on Windows), the receiving side can lose one of the two. The server run showed this with two clients in one process. MP3 cannot change it.

### E31 (point 6)

The DeathLink step runs before any item is given in a poll. While an event waits or a request is open, item giving pauses and keeps its pending Energy Tank read-back. While a death is known or the sample shows one, item giving starts from scratch, so after Continue the loaded save is compared again and a regranted tank refills exactly once. Directly before a refill write the client reads the alive bit, the timer and the mailbox again. Without DeathLink, or with DeathLink but without a verified hook, item giving works as before.

### Ending (point 7)

Phaaze closes C2 and H9, so the client neither arms nor applies there, and the hook refuses on its own. After the victory nothing is sent or applied: the goal detected in this session, the goal sent, or the goal status of the slot on the server (also after a client restart). Before the server has answered, nothing is sent or applied either.

How safe is this without a measurement (T58)? The victory happens on Phaaze, which is closed in both directions, and T17 saw the world stay Phaaze through the end cutscene and the credits. Not measured: whether a frame after the credits shows another world with a valid player and open gates. Even then nothing happens if the goal is known by that time, from the end sequence in this session or from the server. Two gaps remain: a goal that was never detected or sent (client not running at the victory) together with a state after the credits that looks like normal play for two polls, and the way to Phaaze before the victory, which runs through cutscenes and the cockpit. Both are T58 items.

### Messages (point 8)

| Event | Line in the client |
| --- | --- |
| Received | `DeathLink received from <player>: <cause>` |
| Applied | `DeathLink from <player> applied.` |
| No effect | `DeathLink from <player> had no effect in the game.` |
| Dropped | `DeathLink from <player> dropped: <reason>.`, for example `the game is paused`, `a cutscene is running`, `you are not in control of Samus (ship cockpit or a control hint)`, `Samus is already dying`, `DeathLink does not work on Phaaze`, `no server connection`, `you have already reached your goal`, `the game did not take it in time` |
| Sent | `You died. DeathLink sent.` or `You died. DeathLink not sent: <reason>.` |
| Hook | `DeathLink is off: <reason>. Nothing is written and no death is sent or applied.` once per change. `DeathLink is active.` and `DeathLink is not active.` when the tag changes. |

Received and dropped lines are limited to four in ten seconds. The rest is counted and named with the next line. Player names and causes are cut to one line of 120 printable characters. `/dolphin` shows the state.

## Offline results

*Offline* means fake memory and a simulated or local server. Nothing here ran in an emulator.

| Check | Result |
| --- | --- |
| Client scenarios, [test_client_deathlink.py](../apworld/metroidprime3/test/test_client_deathlink.py) | 137 tests per region, PAL and NTSC-U, all passed. The real hook bytes of each region run in the T56 interpreter. The rest of the game is a model of T53 to T56b. |
| Random sequences | In the suite: 6 sequences of 140 steps per region. Once by hand: 600 sequences of 300 steps (300 per region), with 2309 hook calls and 728 sent deaths. No sent death was caused by the hook, never more than one call per poll, no request left at the end, no mailbox write without a verified hook. |
| Mutation test, [test_deathlink_mutations.py](../apworld/metroidprime3/test/test_deathlink_mutations.py) | 115 changes to the safety conditions (verification, gates, edges, mailbox rules, echo, rollback, connection, E31, ending), each noticed by the scenarios. 14 survived the first round: one was equivalent and was removed, the others led to new scenarios. Unchanged code passes. Opt-in with `MP3_MUTATION_TESTS=1`, about 80 s with 12 processes (`pytest -n 12`). |
| World | `test_options.py` (default, on, same placement with and without for three option sets, old slot data) and `test_tracker.py` (Universal Tracker with DeathLink) passed. |
| Whole suite | APWorld and `test/general` with `AP_TEST_WORLDS=metroidprime3`: 1237 passed, 126 skipped (game files not set, mutation test opt-in). |
| Real server | Local Archipelago 0.6.8 server from a test copy, bound to `127.0.0.1`. Seed with Samus (MP3) and Finder (ChecksFinder, peer with the tag), MP3 client with the fake game and the real hook bytes. With DeathLink, 16 of 16 checks on each region: slot data, no tag at login, tag after verification, peer death applied once, no echo, local death at the peer once, own loopback ignored (also with another event in between), open request withdrawn at once on server loss and never fired, automatic reconnect with tag, duplicate dropped, malformed data without losing the connection. Without DeathLink, 5 of 5 on each region: no tag, nothing written, nothing sent. |
| Seeds | Seeds 11 and 12345, MP3 plus ChecksFinder, generated with the previous commit and with this one in separate Archipelago copies. Without the option and with `death_link: false`: both `.apmp3` members byte-identical to the previous commit, placements and starting items identical, `slot_data` equal apart from the new key `death_link: false`. With `death_link: true`: same placements, patch data differs only by `"death_link": true`, manifest identical. The spoiler differs only by the option line and the *Paths* section, which also differs between two runs of the old code with the same seed. |

### Test list

| Area | Scenarios (each on PAL and NTSC-U) |
| --- | --- |
| Activation | tag only after verification, no flapping through menus and loads, waits for the goal status, cleared with the connection and absent from the next login packet, ISO without hook, wrong seed, wrong slot, unpatched ISO, executable not loaded, revision, changed code, changed record, magic, ABI version, other call, hook disappears (old savestate) and returns, hook disappears with an open request, hook disappears between the checks of one poll |
| Opt-out | old seed without key, explicit false, malformed values, state machine without option reads nothing, option withdrawn for the same slot, switch to a slot without DeathLink |
| Local death | one death one send, every frame phase of the shortest window, poll interval limit, energy irrelevant, bit before timer, timer before bit, death in cutscene and cockpit of the same life, armed through pause and scan, not armed yet, never armed without open gates, client start during the death, player vanishes, other player state or world, dying savestates (frame jump forwards and backwards), dying savestate with a fitting frame counter, gap without polls, offline death not sent later, failed send not repeated, no second send while dead (event refused as dying), a death that never ends, death undone by a savestate |
| Incoming | applied once and never sent, order of the writes, IDs (nonzero, unused, not the last one), 25 closed gates on this and on the previous poll, frame counter stands still or runs too fast, state changes right before the write, pending request withdrawn in pause, scan text, loading, title and a stopped emulator, hook count just restarted, expired by the hook, half-written request (0, 1, 2 writes), interrupted after the ID, `result` 1 not final, `result` 1 that never ends, `result` 2 with a delayed and with a much later death, fired between the two reads, Hypermode death with late timer, taken right before the withdrawal, withdrawal settles, two events close together, event and native death at the same time, native death with a request open, death while the withdrawal settles, duplicates, own event back (also interleaved), own event after a new alias, own name, malformed data, old event, flood |
| Rollback | pending savestate after the death (loaded at once and spread over polls), loaded during Game Over (T60: running, paused, count restarted), with fitting frames, in a paused emulator, of the still open request, of another timeline while one is open, refire right before the client clears it, savestate loaded between the two reads, older `last_id`, open request and a similar state, emulator reset with and without open request, living savestate, dying savestate of a remote death with fitting frames, time base wrap, long pause is no rollback |
| Connection | emulator lost with an open request, emulator lost and a death meanwhile (request and native), server lost with an open request, after the hook took it, after the hook disappeared, with unreachable memory, with a waiting event, event without server, dropped poll, unreadable game state, client end, cancelled task, unexpected error, client restart with an open request (alive and killed), restart while the hook takes it, hook takes it right before the restarted client clears it, lease without client, switch to another slot, message only once |
| Items (E31) | refill without death, remote death between grant and refill, tank already in the save, dropped event keeps the refill, event dropped at once does not delay it, request without effect keeps it, tank received while a request is open, native death between grant and refill, Continue with identical pointers, death between the step and the refill (bit, timer), event between the step and the refill, restored request right before the refill, no items while dead, without hook as before |
| Ending | Phaaze, death while the world changes to Phaaze, hook refuses Phaaze on its own, goal detected in this session, goal known to the server, goal reported later, goal while a request is open, goal between event and poll, goal detected offline, goal of another slot |

**Not checked offline:** everything about the real game (gate values, timing, frame time), `dolphin-memory-engine` under load, the Archipelago GUI, a WebHost or remote server, Linux and macOS.

## Install and example YAML (draft)

Goes into the Prime3AP guide with 0.5.0 (E40). Add: do not fast-forward while DeathLink is on.

> **DeathLink (experimental).** Everyone who generates or patches needs world version **0.5.0** or later (`metroidprime3.apworld`). Older versions do not know the option, and their patch tool refuses a DeathLink `.apmp3` with `unknown keys: ['death_link']`. After installing the new `.apworld`, open the `.apmp3` again so that the ISO is built with the DeathLink change. Savestates made with an ISO without it do not work: the client reports *DeathLink is off* and does nothing until you load a save or a savestate of the new ISO. Supported: PAL `RM3P01` and NTSC-U `RM3E01` Rev 0. A received death only kills you while you control Samus in normal play. In pause, menus, scan text, cutscenes, the ship cockpit, while loading and on Phaaze it is dropped and not made up for later. PrimeHack's *Invulnerability* does not protect you from it. Your own deaths are sent only while the client is connected to the server and to the game, never later.

```yaml
requires:
  version: 0.6.8
  game:
    'Metroid Prime 3: Corruption': 0.5.0   # DeathLink needs this world version or later

'Metroid Prime 3: Corruption':
  # EXPERIMENTAL. When you die, everyone with Death Link dies, and the other way round.
  # Applied only in normal play, dropped otherwise. Phaaze is excluded.
  death_link: false
```

## T57b checklist

One emulator at a time, copies of the T56b profiles, ISOs built by Open Patch from the `.apmp3` of a DeathLink seed (not the T56 test ISOs), local server at `127.0.0.1`, two slots: MP3 and a second slot with the DeathLink tag (for example ChecksFinder with a small test client). Clock Override off. One question at a time.

**Both regions (PAL with Deflicker, NTSC-U with MP3Update and Disable Deflicker)**

1. Client start: *DeathLink is active* only once the game runs, one tag change on the server.
2. Local death standing and in Morph Ball: one `Bounced` at the peer each, Game Over, Continue, the next death is sent again.
3. Peer death in normal play: applied, red Game Over, no echo at the peer, Continue, control.
4. Peer death in pause, map, scan text, cutscene, cockpit, loading and title menu: dropped with the right reason, nothing happens afterwards (finding 2).
5. Peer death and local death close together, and two peer deaths close together: one death, no echo.
6. Savestate with a pending request (paused emulator), loaded after the death and after Continue: no echo, the client clears the line.
7. Dying savestate and living savestate loaded: nothing sent.
8. Savestate of an ISO without DeathLink: message, no tag, no writes. Back to the right ISO: active again.
9. Server stopped and client closed, each with a request open: request withdrawn, no later death.
10. E31: tank received right before a peer death: no refill while dying, one refill after Continue.
11. PAL Hypermode: peer death shows the corruption sequence, no echo.
12. Opt-out seed: no tag, no reaction to peer deaths, own deaths not sent.

**Moved from T56b (E36)**

13. 30 minutes in one session with DeathLink active, then the hook bytes and the mailbox are still intact.
14. Frame time with the hook and the client polling every 0.5 s, compared with an ISO without the hook.
15. Mouse controls in use next to the hook.
16. Remaining patch combinations: PAL Deflicker off, NTSC-U without patches, Deflicker only, MP3Update only. Each boots and passes step 3.

**Still T58:** Phaaze to the credits, NTSC-U Hypermode and corruption, the Command Visor, difficulty 2 on a real save.

## T57b results (PAL, 2026-12-03)

PrimeHack 1.0.9 on PAL `RM3P01` with Deflicker, ISOs built with `open_patch.make_iso` from a seed with Samus (MP3) and Finder (ChecksFinder), local Archipelago 0.6.8 server at `127.0.0.1`, peer [deathlink_peer.py](../apworld/tools/live/deathlink_peer.py) with the DeathLink tag, a copy of the operator's emulator profile, packaged-style client from the development checkout. The operator played; every in-game observation below was confirmed by the operator. NTSC-U was not run. The operator closed the live session after point 10 (E37).

| # | Result | Evidence |
| --- | --- | --- |
| 1 | pass | No tag without a game. Tag set once when the executable was verified, removed once when the operator reopened the ISO, set again once. Loading a savestate and entering play changed nothing. |
| 2 | pass | Standing and Morph Ball deaths: each one `Bounced` at the peer, Game Over, Continue, the next death sent again. |
| 3 | pass | Peer death applied 0.6 s after receipt, red Game Over, Continue, control, no echo. |
| 4 | pass | Dropped with the right reason in pause, map, scan text (*paused, loading or showing a text*), cockpit (*not in control of Samus*), ship flight cutscene (*a cutscene is running*), title menu after a reset and loading a save (*no player in the game*). Nothing happened after leaving each state. A reset changed no tag. |
| 5 | pass | Two peer deaths 0.3 s apart: one applied, the second dropped (*another DeathLink is still being applied*). Local death 1.5 s before a peer death: one send, the peer death dropped (*Samus is already dying*). The opposite order was not hit live. |
| 6 | pass, one open finding | Savestate with a pending request made with the T56b mailbox probe `hold` (client stopped). Loaded from normal play with a 2 ms read-only watch: the request refired at once (E35), the client detected the rollback, sent nothing and cleared `request_id` within 0.1 s. **Finding:** loaded during a Game Over, the same savestate did not refire; the cause was not captured. No echo in either case. |
| 7 | pass | Dying savestate (saved 0.3 s after an applied death) loaded from play: Game Over, nothing sent. Living savestate: nothing sent. |
| 8 | partly | ISO without the hook: *DeathLink is off*, once, no tag, a peer death never reached the client. Not live: loading that ISO's savestate inside a hook session and back. |
| 9 | partly | A client request is open for about one frame in normal play, so server loss or client exit with an open request cannot be triggered by hand (covered by the offline server run). Server stopped and restarted in play: no send, automatic reconnect, tag set once. |
| 10 | pass | Energy Tank and peer death in the same instant: death applied, tank held. After Continue: tank written `0/0 -> 1/1`, one refill 99 -> 199, operator saw 199. |
| 11–16 | not run | Point 11 needs a save with Hypermode. 12 to 16 were not run (E37). |

**Setup finding (new T59).** `dolphin-memory-engine` 1.3.1 looks only for `Dolphin.exe`, `DolphinQt2.exe` and `DolphinWx.exe`. PrimeHack 1.0.9 as downloaded on this machine is `PrimeHack.exe`, so the client reported *Dolphin/PrimeHack not found* until a copy of the emulator folder with the executable renamed to `Dolphin.exe` was used. Players with that file name hit the same problem; the player guide does not mention it. **Resolved in T59:** the client now sets DME's `DME_DOLPHIN_PROCESS_NAME` for `PrimeHack.exe` before its first hook ([AP_CLIENT.md section 1.1](AP_CLIENT.md#11-finding-the-emulator-t59)); not yet checked live.

## T60: offline preparation (2026-12-03)

Nothing in this section ran in an emulator. It prepares the NTSC-U run and settles the point 6 finding as far as the logs allow.

### Point 6 finding: no refire after a load during Game Over

**Verdict: expected and safe, no defect in the hook or the client.** No code was changed.

- A savestate load replaces MEM1 and MEM2, including the mailbox, the frame counter, `gate_frames` and `gate_time`. What was on screen before the load (Game Over or play) cannot reach the hook. The client state (*dead* during Game Over, *armed* in play) does not change what the client writes: in both states a restored `request_id` is unexpected, so the client withdraws it at its next poll (`_unexpected`, `_rollback`).
- So whether the restored request refires depends only on who runs first after the load: the hook, on the first counted gated frame (about 17 ms), or the client's next poll (up to 0.5 s). E35 (2) says the request *may* fire once more; both outcomes are allowed.
- The PAL logs show the client won in case (a). The hold state had `last_id 0x8fe71b5c`. The peer death applied before the load used a newer ID, and after the load `last_id` read `0x8fe71b5c` again with `request_id 0`: the state was loaded, and the request `0xde9b24ff` was neither fired (`de9b24ff/1` or `/3`) nor expired (`/4`). The client cleared it. In case (b) the watch shows the opposite order: `count=30` after the load and `de9b24ff/1` in the same 0.34 s, before the client's clear.
- The hook therefore had no counted gated frame between the load and the client's poll in case (a). Two causes fit: the emulator was not running frames at the load (Dolphin keeps its pause through a load, for example after *Pause on Focus Loss* when the operator switched windows), or the first frames did not count (H10 restarts the count after more than 0.25 s of time base, and 30 new frames take as long as one poll). The logs cannot tell which; the watch was not running.
- Both paths are safe: nothing is sent (the death of a restored request is never a local death), the line ends clear, and the next own death is sent again.

Regression scenario: `Rollback.test_pending_savestate_loaded_during_game_over` in [test_client_deathlink.py](../apworld/metroidprime3/test/test_client_deathlink.py), on both regions, with a foreign ID as made by the probe's `hold`, loaded during the Game Over of a local death in three variants: emulator running (refires once), emulator paused at the load (client withdraws first, no refire), first frame not counted (client withdraws first, no refire). Each checks: no send, clear line, armed again, next death sent.

### T60 checklist (NTSC-U)

Same seed and folders as T57b (`t57b` next to the repositories, see its `RUNBOOK.md`). ISO `iso_ntsc_dl\Samus_dl.iso` exists (MP3Update and Disable Deflicker, with the hook). Until T59 lands, use the emulator copy `t57b\primehack\Dolphin.exe` (PrimeHack renamed). In PowerShell first:

```powershell
$AP = "C:\Users\Apexios\Documents\AI\Projekte\MP3 Archi\Archipelago"; $T = "C:\Users\Apexios\Documents\AI\Projekte\MP3 Archi\t57b"; $L = "C:\Users\Apexios\Documents\AI\Projekte\MP3 Archi\corruptovania\apworld\tools\live"
```

| # | Do | Expect |
| --- | --- | --- |
| a | Only if the ISO is missing: `$AP\host.yaml` `metroidprime3_options.iso_file` to the NTSC-U disc, `output_folder` to `$T\iso_ntsc_dl`, then `& "$AP\.venv\Scripts\python.exe" "$AP\Launcher.py" "$T\iso_ntsc_dl\Samus_dl.apmp3" -- --nogui` | `Samus_dl.iso` built, disc untouched |
| b | Server: `& "$AP\.venv\Scripts\python.exe" "$AP\MultiServer.py" --host 127.0.0.1 --port 38281 "$T\seed_dl\AP_80570807191215642165.zip"` | Room on `127.0.0.1:38281` |
| c | Peer: `& "$AP\.venv\Scripts\python.exe" "$L\deathlink_peer.py" --log "$T\logs\peer_ntsc.log"` | Connected as Finder with the tag |
| d | Client: `cd $AP; & ".venv\Scripts\python.exe" Launcher.py "Metroid Prime 3 Client" -- --name Samus archipelago://127.0.0.1:38281` | Logged in, tags `AP` only |
| e | Emulator: `& "$T\primehack\Dolphin.exe" -u "$T\profile_ntsc" -e "$T\iso_ntsc_dl\Samus_dl.iso"`. Once: CPU Clock Override off, *Pause on Focus Loss* off. | Game boots |
| 1 | Watch the client until the game runs | *DeathLink is active* once, one tag change on the server |
| 2 | Die standing, Continue, die in Morph Ball | One `Bounced` at the peer per death |
| 3 | In play, peer: `d` | Death, red Game Over, no echo at the peer, Continue, control |
| 4 | Peer `d` in pause, map, scan text, cockpit, a cutscene, title menu, loading | Dropped with the matching reason, nothing afterwards |
| 10 | In play, peer: `c 81023` then at once `d` | Death applied, no refill while dying; after Continue one tank and one refill |
| 6a | Client closed, emulator paused in play: `& "$AP\.venv\Scripts\python.exe" "$L\deathlink_mailbox_probe.py" --game-id RM3E01 --seed-id 68ef327bfdef91b57ac7697527a0d954 --deflicker on --log-dir "$T\logs" hold --seconds 120`, save slot 3 when told, wait for the end, resume, start the client again | Probe prints the ID and `withdrawn: true` |
| 6b | Second window: `& "$AP\.venv\Scripts\python.exe" "$L\deathlink_mailbox_probe.py" --game-id RM3E01 --seed-id 68ef327bfdef91b57ac7697527a0d954 --deflicker on --log-dir "$T\logs" watch --seconds 600` | Read-only lines |
| 6c | Peer `d`; during the Game Over load slot 3 **without pausing** | Refire (`last=<ID>/1`, then `/3`) or none; either way nothing sent, `req=00000000` within 0.5 s |
| 6d | Continue, pause the emulator, load slot 3, wait 2 s, resume | No refire, client *savestate or reset detected*, nothing sent |

Logs: `$T\logs` (peer, probe). Tile 24 (`81023`) gives Samus an Energy Tank; Tile 20 was used on PAL. Points 8, 11 to 16 stay in T60 but are not part of this run.

### Open decisions: recommendation

For the project lead; not decided here.

1. **Minimum world version 0.5.0.** Recommend yes: the current `world_version` is 0.4.2, DeathLink adds an option and a slot data key, so a minor step fits. The guide and the example YAML then name 0.5.0, raised together with the release.
2. **Keep the time base check.** Recommend keep. It caught savestates with a fitting frame counter offline, and its only cost is that a fast-forward above twice the speed disarms (nothing sent, events dropped). Add one guide line: no fast-forward while DeathLink is on. Revisit only if NTSC-U shows a disarm in normal play.
3. **1.5 s event age, 0.5 s poll interval.** Recommend keep for 0.5.0. PAL applied peer deaths 0.5 to 0.6 s after receipt and dropped none for age. Tune only after the frame time measurement (point 14) shows a cost.

## Decisions (formerly open)

Decided on 2026-12-04 as [E40](../SPEC.md): 0.5.0 is the minimum world version, the time base check stays with a guide line against fast-forward, and 1.5 s / 0.5 s stay. The original questions:

1. Minimum world version and release number for the guide and the YAML (placeholder 0.5.0).
2. Whether the time base check stays. It catches savestates that the frame counter misses. If an emulator runs faster than twice the normal speed for more than a moment, it disarms: no death is sent and events are dropped, nothing worse.
3. Whether 1.5 s for the event age and 0.5 s for the poll interval should be tuned after the frame time measurement of T57b.
