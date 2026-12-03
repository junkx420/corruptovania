"""DeathLink in the client (T57, docs/AP_DEATHLINK_T57.md): state machine and network side against the real hook bytes
of both regions, with fake memory and a simulated server. Offline only."""

from __future__ import annotations

import asyncio
import random
import struct
import unittest

from NetUtils import ClientStatus, NetworkItem

from ..client import deathlink
from ..client import inventory as inv
from ..client.memory import AddressError
from ..items import item_name_to_id
from ..options import death_link_enabled
from ..patcher import deathlink_hook as hook
from ..patcher.seed_id import make_seed_id
from .fake_memory import CPLAYER, HOLDER, PLAYER_STATE
from .hooked_game import (CAMERA, CAMERA_A, MORPH_BALL, PHAAZE, SKIP, TEST_SEED, VALHALLA, DeathLinkCase,
                          HookedGame)

ID, CHECK, FRAME = hook.OFF_REQUEST_ID, hook.OFF_REQUEST_CHECK, hook.OFF_ISSUE_FRAME


class Activation(DeathLinkCase):
    async def test_tag_only_after_verification(self) -> None:
        await self.connect()
        self.assertNotIn("DeathLink", self.ctx.tags)
        self.game.set_mode("title")
        await self.poll()  # verified in the menu, too: the hook is there as soon as the game runs
        self.assertIn("DeathLink", self.ctx.tags)
        updates = [msg for msg in self.sent if msg["cmd"] == "ConnectUpdate"]
        self.assertEqual([msg["tags"] for msg in updates], [{"AP", "DeathLink"}])
        for mode in ("play", "pause", "scan", "loading", "title"):
            self.game.set_mode(mode) if mode != "play" else self.game.set_play()
            await self.poll(2)
        self.assertEqual(len([msg for msg in self.sent if msg["cmd"] == "ConnectUpdate"]), 1)  # no flapping
        self.assert_untouched()

    async def test_tag_waits_for_the_goal_status(self) -> None:
        await self.connect(status=None)
        self.assertTrue(any(self.ctx._client_status_key in msg.get("keys", ()) for msg in self.sent))
        await self.poll(3)
        self.assertNotIn("DeathLink", self.ctx.tags)

    async def test_tag_is_cleared_with_the_connection(self) -> None:
        await self.start()
        self.disconnect()
        self.assertNotIn("DeathLink", self.ctx.tags)
        await self.poll(2)
        self.assertNotIn("DeathLink", self.ctx.tags)
        self.sent.clear()
        await self.ctx.send_connect()
        self.assertNotIn("DeathLink", self.sent[0]["tags"])
        await self.connect()
        await self.poll()
        self.assertIn("DeathLink", self.ctx.tags)

    async def refused(self, text: str) -> None:
        """The running game must not be verified: no tag, no write, nothing sent, one clear message."""
        await self.connect()
        await self.poll(3)
        await self.event()
        await self.poll(2)
        self.game.kill()
        await self.over()
        self.assertNotIn("DeathLink", self.ctx.tags)
        self.assertEqual(self.deaths, [])
        self.assert_untouched()
        self.assertFalse(self.ctx.deathlink.ready)
        if text:
            self.assertEqual(len(self.lines("DeathLink is off")), 1, self.log.lines)
            self.assertIn(text, self.lines("DeathLink is off")[0])
            self.assertIn(text, self.ctx.deathlink.status())

    async def test_iso_without_hook(self) -> None:
        for address, data in hook.patches(self.game.region):
            self.game.memory.poke(address, bytes(len(data)))
        self.game.memory.poke(self.game.region.call_site - 12, self.game.region.call_site_context)
        await self.refused("no DeathLink change")

    async def test_wrong_seed(self) -> None:
        self.game.memory.set_seed_id(make_seed_id("Other", 1))
        await self.refused("not the ISO of this slot")

    async def test_wrong_slot(self) -> None:
        self.game.memory.set_seed_id(make_seed_id(TEST_SEED, 2))
        await self.refused("not the ISO of this slot")

    async def test_vanilla_iso(self) -> None:
        self.game.memory.set_seed_id(None)
        await self.refused("not the ISO of this slot")

    async def test_executable_not_loaded(self) -> None:
        self.game.memory.poke(self.game.memory.dol_version.build_string_address, bytes(64))
        await self.refused("")

    async def test_revision(self) -> None:
        self.game.memory.poke(0x80000007, b"\x01")
        await self.refused("revision")

    async def test_changed_code(self) -> None:
        self.game.memory.poke(hook.CODE_ADDRESS + len(self.game.region.code) - 1, b"\x21")
        self.game.hook_runs = False
        await self.refused("damaged")

    async def test_changed_record(self) -> None:
        self.game.memory.poke(hook.RECORD_ADDRESS + 5, b"\x41")
        self.game.hook_runs = False
        await self.refused("damaged")

    async def test_magic(self) -> None:
        self.game.u32(hook.MAILBOX_ADDRESS, 0x4D33444D)
        await self.refused("another version")

    async def test_version(self) -> None:
        self.game.u32(hook.MAILBOX_ADDRESS + 4, 0x00020040)
        await self.refused("another version")

    async def test_other_call(self) -> None:
        self.game.u32(self.game.region.call_site, 0x4BEB5001)
        self.game.mode = "stopped"
        await self.connect()
        await self.poll(3)
        self.assertFalse(self.ctx.deathlink.ready)
        self.assert_untouched()

    async def test_hook_disappears_and_returns(self) -> None:
        with_hook = self.game.savestate()
        await self.start()
        old = HookedGame(self.game_id, with_hook=False).savestate()
        self.game.load_savestate(old)
        await self.poll(2)
        self.assertNotIn("DeathLink", self.ctx.tags)
        self.assertEqual(len(self.lines("DeathLink is off")), 1)
        await self.event()
        await self.poll(2)
        self.assert_untouched()
        self.assertEqual(self.lines("dropped"), [f"DeathLink from Finder dropped: {deathlink.Problem.NO_HOOK.value}."])
        self.game.load_savestate(with_hook)
        self.game.set_mailbox(ID, 77)  # a request from somewhere else, without a valid check word
        await self.poll()
        self.assertIn("DeathLink", self.ctx.tags)
        self.assertEqual(self.game.request_id, 0)
        self.assertFalse(self.ctx.deathlink.armed)
        await self.poll(2)
        self.assertTrue(self.ctx.deathlink.armed)
        await self.event()
        await self.poll(2)
        self.assertEqual(self.game.hits, 1)

    async def test_hook_disappears_with_open_request(self) -> None:
        await self.start()
        await self.event()
        await self.poll()
        self.assertNotEqual(self.game.request_id, 0)
        writes = len(self.game.memory.writes)
        old = HookedGame(self.game_id, with_hook=False).savestate()
        self.game.load_savestate(old)
        self.game.mode = "stopped"
        await self.poll(3)
        self.assertEqual(len(self.game.memory.writes), writes)
        self.assertEqual(len(self.lines("dropped")), 1)

    async def test_verified_again_before_the_write(self) -> None:
        """The hook disappears between the first check of the poll and the publication."""
        await self.start()
        await self.event()
        machine = self.ctx.deathlink
        refusal = machine._refusal

        def without_hook(*args):
            self.game.memory.poke(self.game.region.call_site - 12, self.game.region.call_site_context)
            return refusal(*args)

        machine._refusal = without_hook
        await self.poll()
        self.assert_untouched()
        self.assertEqual(len(self.lines("dropped")), 1)


class OptOut(DeathLinkCase):
    async def silent(self) -> None:
        await self.connect()
        self.game.memory.reads.clear()
        await self.poll(3)
        await self.event()
        await self.poll(2)
        self.game.kill()
        await self.over()
        self.game.continue_game()
        await self.poll(3)
        self.assertEqual(self.deaths, [])
        self.assertEqual([msg for msg in self.sent if msg["cmd"] == "ConnectUpdate"], [])
        self.assertNotIn("DeathLink", self.ctx.tags)
        self.assert_untouched()
        self.assertFalse([read for read in self.game.memory.reads if hook.FREE_START <= read[0] < hook.FREE_END])
        self.assertFalse(self.lines("DeathLink"))
        self.assertFalse(any("client_status" in str(msg) for msg in self.sent))

    async def test_old_seed_without_key(self) -> None:
        self.death_link = KeyError
        await self.silent()

    async def test_explicit_false(self) -> None:
        self.death_link = False
        await self.silent()

    async def test_malformed(self) -> None:
        for value in ("true", "1", 2, -1, None, [], {}, 1.0, 0):
            with self.subTest(value=value):
                self.assertFalse(death_link_enabled({"death_link": value}))
        self.assertFalse(death_link_enabled({}))
        for value in (True, 1):
            self.assertTrue(death_link_enabled({"death_link": value}))
        self.death_link = "true"
        await self.silent()

    async def test_machine_without_option_reads_nothing(self) -> None:
        machine = self.ctx.deathlink
        self.ctx.memory.connect()
        self.game.memory.reads.clear()
        self.assertFalse(machine.step(make_seed_id(TEST_SEED, 1), None))
        self.assertTrue(machine.refill_allowed())
        self.assertFalse(machine.dying or machine.holding)
        self.assertIsNone(machine.receive({"time": 1.0, "source": "X"}, (), None))
        self.assertEqual(self.game.memory.reads, [])

    async def test_option_withdrawn_for_the_same_slot(self) -> None:
        await self.start()
        await self.event()
        await self.poll()
        await self.connect(death_link=False)
        self.assert_quiet()

    async def test_switch_to_a_slot_without_death_link(self) -> None:
        await self.start()
        await self.event()
        await self.poll()
        self.assertNotEqual(self.game.request_id, 0)
        self.disconnect()
        await self.connect(slot=2, death_link=False)
        self.assert_quiet()
        self.game.kill()
        await self.poll(4)
        self.assertEqual(self.deaths, [])
        self.assertNotIn("DeathLink", self.ctx.tags)


class LocalDeath(DeathLinkCase):
    async def test_one_death_one_send(self) -> None:
        await self.start()
        for expected in (1, 2):
            self.game.kill()
            await self.over()
            self.assertEqual(len(self.deaths), expected)
            self.game.run(60)
            await self.revive()
        message = self.deaths[0]
        self.assertEqual(message["tags"], ["DeathLink"])
        self.assertEqual(message["data"]["source"], "Samus")
        self.assertIsInstance(message["data"]["time"], float)
        self.assertNotIn("slots", message)
        self.assertEqual(len(self.lines("DeathLink sent")), 2)
        self.assert_untouched()

    async def test_every_phase_of_the_shortest_window(self) -> None:
        await self.start()
        for phase in range(0, 30):
            self.game.death_frames = MORPH_BALL
            await self.poll(frames=30 + phase)
            before = len(self.deaths)
            self.game.kill()
            await self.over(7)
            self.assertEqual(len(self.deaths), before + 1, phase)
            await self.revive()

    async def test_poll_interval_is_limited(self) -> None:
        self.ctx.poll_interval = 5.0
        await self.start()
        for mode in ("play", "pause", "title"):
            self.game.set_mode(mode)
            self.game.run()
            self.assertLessEqual(await self.ctx.poll_once(), deathlink.MAX_POLL_INTERVAL)
        self.assertEqual(deathlink.MAX_POLL_INTERVAL, 0.5)

    async def test_energy_does_not_matter(self) -> None:
        await self.start()
        for energy in (580.0, 0.0, -501.0):
            before = len(self.deaths)
            self.game.energy = energy
            await self.poll(2)
            self.assertEqual(len(self.deaths), before)  # energy alone is no death (E32)
            self.game.kill()
            await self.over()
            self.assertEqual(len(self.deaths), before + 1)
            await self.revive()

    async def test_bit_before_timer(self) -> None:
        """T53: four samples with the alive bit clear and timer 0 in a corruption death."""
        await self.start()
        self.game.late_timer = 45
        self.game.kill()
        await self.poll()
        self.assertEqual(self.deaths, [])
        await self.over()
        self.assertEqual(len(self.deaths), 1)

    async def test_timer_before_bit(self) -> None:
        await self.start()
        self.game.mode = "stopped"
        self.game.timer = 0.1
        self.game.frame += 10
        await self.poll()
        self.assertEqual(self.deaths, [])
        self.assertIsNone(self.ctx.deathlink.dead)
        self.game.frame += 10
        self.game.kill()
        await self.poll()
        self.assertEqual(len(self.deaths), 1)

    async def test_death_in_cutscene_and_cockpit_of_the_same_life(self) -> None:
        for mode in ("cutscene", "cockpit"):
            with self.subTest(mode=mode):
                self.sent.clear()
                await self.start()
                self.game.set_mode(mode)
                await self.poll(3)
                self.game.kill()
                await self.poll(2)
                self.assertEqual(len(self.deaths), 1)
                await self.over()
                await self.revive()

    async def test_stays_armed_through_pause_and_scan(self) -> None:
        await self.start()
        for mode in ("pause", "scan"):
            self.game.set_mode(mode)
            await self.poll(20)
            self.game.set_mode("play")
            await self.poll()
            self.assertTrue(self.ctx.deathlink.armed)

    async def test_not_armed_yet(self) -> None:
        await self.connect()
        await self.poll()
        self.game.kill()
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_never_armed_without_open_gates(self) -> None:
        for mode in ("cutscene", "cockpit", "skip", "pause", "scan"):
            with self.subTest(mode=mode):
                self.game.set_play()
                self.ctx = self.make_context()
                self.game.set_mode(mode)
                await self.connect()
                await self.poll(6)
                self.assertFalse(self.ctx.deathlink.armed)

    async def test_client_start_during_the_death_sequence(self) -> None:
        self.game.kill()
        self.game.run(20)
        await self.connect()
        await self.over()
        self.assertEqual(self.deaths, [])
        await self.revive()
        self.game.kill()
        await self.poll()
        self.assertEqual(len(self.deaths), 1)

    async def test_player_vanishes(self) -> None:
        await self.start()
        self.game.set_mode("loading")
        await self.poll(3)
        self.game.set_play()
        self.game.kill()
        self.game.frame = 3
        await self.poll(2)
        self.assertEqual(self.deaths, [])

    async def test_other_player_state_or_world(self) -> None:
        await self.start()
        self.game.memory.set_world(VALHALLA)
        self.game.kill()
        await self.poll(2)
        self.assertEqual(self.deaths, [])

    async def test_dying_savestates(self) -> None:
        """Same pointers. T55: frame counter jumps forwards by 548 or more, or backwards."""
        await self.start()
        self.game.run(600)
        for jump in (548, 4594, -1, -500):
            with self.subTest(jump=jump):
                self.game.set_play()
                self.game.frame = 10_000
                await self.poll(4)
                self.assertTrue(self.ctx.deathlink.armed)
                self.game.frame += jump
                self.game.alive, self.game.timer = False, 0.283
                await self.poll(3, frames=5)
                self.assertEqual(self.deaths, [])
                self.game.set_mode("loading")
                await self.poll()

    async def test_dying_savestate_with_a_similar_frame_counter(self) -> None:
        await self.start()
        self.game.alive, self.game.timer = False, 2.0
        await self.poll(frames=20)
        self.assertEqual(self.deaths, [])

    async def test_gap_without_polls(self) -> None:
        await self.start()
        self.clock.t += 2.5
        self.game.run(150)
        self.game.kill()
        await self.poll()
        self.assertEqual(self.deaths, [])

    async def test_offline_death_is_not_sent_later(self) -> None:
        await self.start()
        self.disconnect()
        await self.poll()
        self.game.kill()
        await self.poll(2)
        await self.connect()
        await self.poll(2)
        await self.over()
        await self.revive()
        self.assertEqual(self.deaths, [])
        self.assertEqual(self.lines("You died"), ["You died. DeathLink not sent: no server connection."])
        self.game.kill()
        await self.poll()
        self.assertEqual(len(self.deaths), 1)

    async def test_failed_send_is_not_repeated(self) -> None:
        await self.start()
        self.ctx.fail_send = True
        self.game.kill()
        await self.poll()
        self.ctx.fail_send = False
        await self.over()
        self.assertEqual(self.deaths, [])
        self.assertEqual(len(self.lines("not sent")), 1)

    async def test_no_second_send_while_dead(self) -> None:
        """The bit returns for a moment without a load: no new life."""
        await self.start()
        self.game.kill()
        await self.poll(2)
        self.game.alive, self.game.timer = True, 0.0
        await self.poll(3)
        self.assertFalse(self.ctx.deathlink.armed)
        await self.event()
        await self.poll()
        self.assertIn("already dying", self.lines("dropped")[0])
        self.game.kill()
        await self.poll(3)
        self.assertEqual(len(self.deaths), 1)

    async def test_a_death_that_never_ends_does_not_block_for_good(self) -> None:
        await self.start()
        self.game.kill()
        await self.poll(2)
        self.game.alive, self.game.timer = True, 0.0
        await self.poll(23)
        self.assertFalse(self.ctx.deathlink.dying)
        self.assertEqual(len(self.deaths), 1)

    async def test_death_undone_by_a_savestate(self) -> None:
        await self.start()
        state = self.game.savestate()
        await self.poll(2)
        self.game.kill()
        await self.poll(2)
        self.game.load_savestate(state)
        await self.poll(4)
        self.assertTrue(self.ctx.deathlink.armed)
        self.assertEqual(len(self.deaths), 1)


class Incoming(DeathLinkCase):
    async def publish(self) -> int:
        """One event and the poll that writes the request. The hook has not run since."""
        await self.event()
        await self.poll()
        identifier = self.game.request_id
        self.assertNotEqual(identifier, 0, self.log.lines)
        return identifier

    async def test_applied_once_and_never_sent(self) -> None:
        await self.start()
        for hits in (1, 2):
            identifier = await self.publish()
            await self.poll()
            self.assertEqual(self.game.outcome, (identifier, hook.RESULT_DEAD))
            self.assertEqual(self.game.hits, hits)
            self.assert_quiet()
            await self.over()
            await self.revive()
            await self.poll(6)
            self.assertEqual(self.game.hits, hits)
        self.assertEqual(self.deaths, [])
        self.assertEqual(self.log.lines.count("DeathLink from Finder applied."), 2)
        self.assertEqual(self.log.lines.count("DeathLink received from Finder."), 2)
        self.assertEqual(self.lines("dropped"), [])

    async def test_order_of_the_writes(self) -> None:
        await self.start()
        identifier = await self.publish()
        frame = self.game.frame
        self.assertEqual(self.game.memory.mailbox_writes(),
                         [(FRAME, frame), (CHECK, identifier ^ hook.MAILBOX_MAGIC), (ID, identifier)])
        self.assertTrue(all(len(data) == 4 for _, data in self.game.memory.writes))
        self.game.memory.writes.clear()
        self.game.set_mode("pause")
        await self.poll()
        self.assertEqual(self.game.memory.mailbox_writes(), [(ID, 0), (CHECK, 0), (FRAME, 0)])

    async def test_ids(self) -> None:
        await self.start()

        class Rng(random.Random):
            values = [0, 111, 0, 111, 222, 111, 222, 333]  # 111 again: used, but no longer the last one

            def randrange(self, *args):
                return self.values.pop(0)

        self.ctx.deathlink.rng = Rng()
        ids = []
        for _ in range(3):
            ids.append(await self.publish())
            await self.over()
            await self.revive()
        self.assertEqual(ids, [111, 222, 333])

    async def test_id_is_never_the_last_one_of_the_game(self) -> None:
        self.game.set_mailbox(hook.OFF_LAST_ID, 555)
        await self.connect()
        await self.poll(2)
        self.assertTrue(self.ctx.deathlink.armed)  # taken as baseline at once

        class Rng(random.Random):
            values = [555, 556]

            def randrange(self, *args):
                return self.values.pop(0)

        self.ctx.deathlink.rng = Rng()
        self.assertEqual(await self.publish(), 556)

    async def test_closed_gates(self) -> None:
        game = self.game
        u32, poke = game.u32, game.memory.poke
        cases = {
            "pause": (lambda: game.set_mode("pause"), "paused"),
            "scan text": (lambda: game.set_mode("scan"), "paused, loading or showing a text"),
            "cutscene": (lambda: game.set_mode("cutscene"), "cutscene is running"),
            "cockpit": (lambda: game.set_mode("cockpit"), "not in control"),
            "skip": (lambda: poke(SKIP + 0x12C, b"\x20"), "being skipped"),
            "loading": (lambda: game.set_mode("loading"), "menu or loading"),
            "title": (lambda: game.set_mode("title"), "menu or loading"),
            "transition": (lambda: u32(game.sm + 0x354, 11), "paused, loading"),
            "load stage": (lambda: u32(game.sm + 0x2B8, 5), "paused, loading"),
            "area": (lambda: u32(CPLAYER + 4, 0xFFFFFFFF), "menu or loading"),
            "other player state": (lambda: u32(CPLAYER + 0x35A0, PLAYER_STATE + 4), "menu or loading"),
            "vtable": (lambda: u32(CPLAYER, 0x80001234), "menu or loading"),
            "world 0": (lambda: game.memory.set_world(0), "menu or loading"),
            "Phaaze": (lambda: game.memory.set_world(PHAAZE), "Phaaze"),
            "empty inventory": (lambda: poke(PLAYER_STATE + 0x58, bytes(4)), "menu or loading"),
            "energy 0": (lambda: setattr(game, "energy", 0.0), "dying"),
            "energy NaN": (lambda: setattr(game, "energy", float("nan")), "dying"),
            "energy infinite": (lambda: setattr(game, "energy", float("inf")), "dying"),
            "dead": (lambda: game.kill(), "dying"),
            "no camera": (lambda: u32(CAMERA_A + 0x34, 0), "cutscene"),
            "camera outside": (lambda: u32(CAMERA_A + 0x34, 0xA0000000), "cutscene"),
            "camera unaligned": (lambda: u32(CAMERA_A + 0x34, CAMERA + 2), "cutscene"),
            "no skip object": (lambda: u32(game.region.skip_pointer, 0), "skipped"),
            "holder at the end of memory": (lambda: u32(game.sm + 0x28, 0x817FFFF0), "menu or loading"),
            "player at the end of memory": (lambda: u32(HOLDER + 0x2184, 0x817FFF00), "menu or loading"),
        }
        for name, (close, reason) in cases.items():
            for when in ("both polls", "this poll"):
                with self.subTest(gate=name, when=when):
                    game.set_play()
                    game.frame = 5000
                    u32(HOLDER + 0x2184, CPLAYER)
                    await self.asyncTearDown()
                    self.ctx = self.make_context()
                    await self.start()
                    game.memory.writes.clear()
                    if when == "both polls":
                        close()
                        game.mode = game.mode if game.mode != "play" else "stopped"
                        await self.poll(2, frames=10)
                        await self.event()
                    else:
                        await self.event()
                        close()
                        game.mode = game.mode if game.mode != "play" else "stopped"
                    await self.poll(frames=10)
                    self.assert_untouched()
                    self.assertEqual(len(self.lines("dropped")), 1, self.log.lines)
                    self.assertIn(reason, self.lines("dropped")[0])
                    game.set_play()
                    await self.poll(6)  # nothing is made up for
                    self.assert_untouched()

    async def test_previous_poll_closed(self) -> None:
        await self.start()
        self.game.set_mode("cutscene")
        await self.poll(2)
        self.game.set_mode("play")
        await self.event()
        await self.poll()
        self.assert_untouched()
        self.assertIn("cutscene", self.lines("dropped")[0])

    async def test_frame_counter_stands_still(self) -> None:
        """Pause of the emulator: all gates look open, only the frame counter tells (C4)."""
        await self.start()
        self.game.mode = "stopped"
        await self.event()
        await self.poll()
        self.assert_untouched()
        self.assertIn("paused", self.lines("dropped")[0])

    async def test_frame_counter_runs_too_fast(self) -> None:
        await self.start()
        await self.event()
        self.game.frame += 500
        await self.poll()
        self.assert_untouched()

    async def test_state_changes_right_before_the_write(self) -> None:
        changes = {
            "death": lambda: self.game.kill(),
            "cutscene": lambda: self.game.set_mode("cutscene"),
            "savestate": lambda: setattr(self.game, "frame", 5),
            "other id": lambda: self.game.set_mailbox(hook.OFF_LAST_ID, 9),
            "other request": lambda: self.game.set_mailbox(ID, 9),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                self.game.set_play()
                self.game.install()
                await self.asyncTearDown()
                self.ctx = self.make_context()
                await self.start()
                self.game.memory.writes.clear()
                machine = self.ctx.deathlink
                refusal = machine._refusal

                def changed(*args, refusal=refusal, change=change):
                    change()
                    return refusal(*args)

                await self.event()
                machine._refusal = changed
                await self.poll()
                self.assert_untouched()
                self.assertEqual(len(self.lines("dropped")), 1)

    async def test_pending_request_is_withdrawn(self) -> None:
        """Finding 2 of T56b: where the hook does not run the request stays, only the client can remove it."""
        for mode in ("pause", "scan", "loading", "title", "stopped"):
            with self.subTest(mode=mode):
                self.game.set_play()
                self.game.frame = 1000
                await self.asyncTearDown()
                self.ctx = self.make_context()
                await self.start()
                await self.publish()
                if mode == "stopped":
                    self.game.mode = mode
                else:
                    self.game.set_mode(mode)
                await self.poll()
                self.assert_quiet()
                self.assertEqual(len(self.lines("dropped")), 1)
                await self.poll(4)
                self.game.set_play()
                await self.poll(6)
                self.assertEqual(self.game.hits, 0)
                self.assertEqual(self.lines("applied"), [])
                self.assertEqual(self.deaths, [])

    async def test_hook_count_restarted(self) -> None:
        """Open gates for the client, but the hook still counts: withdrawn at the next poll, never later."""
        await self.start()
        await self.event()
        await self.poll()
        self.game.set_mailbox(hook.OFF_GATE_FRAMES, 0)
        await self.poll(frames=20)
        self.assert_quiet()
        await self.poll(6)
        self.assertEqual(self.game.hits, 0)
        self.assertEqual(self.lines("dropped"), ["DeathLink from Finder dropped: the game did not take it in time."])
        await self.event()
        await self.poll(2)
        self.assertEqual(self.game.hits, 1)

    async def test_expired_by_the_hook(self) -> None:
        for mode, reason in (("cutscene", "cutscene is running"), ("cockpit", "not in control")):
            with self.subTest(mode=mode):
                self.game.set_play()
                await self.poll(3)
                await self.start()
                identifier = await self.publish()
                self.game.set_mode(mode)
                self.game.run(70)
                self.assertEqual(self.game.outcome, (identifier, hook.RESULT_EXPIRED))
                await self.poll(frames=0)
                self.assertEqual(len(self.lines("dropped")), 1)
                self.assertIn(reason, self.lines("dropped")[0])
                self.assert_quiet()
                self.game.set_play()
                await self.poll(5)
                self.assertEqual(self.game.hits, 0)

    async def test_half_written_request(self) -> None:
        for writes in (0, 1, 2):
            with self.subTest(writes=writes):
                self.game.set_play()
                await self.asyncTearDown()
                self.ctx = self.make_context()
                await self.start()
                await self.event()
                self.game.memory.fail_write = writes
                await self.poll()
                self.game.memory.fail_write = None
                self.assertEqual(self.game.request_id, 0)
                await self.poll(10)  # reconnected
                self.assertEqual(self.game.hits, 0)
                self.assert_quiet() if writes == 0 else self.assertEqual(self.game.request_id, 0)
                self.assertEqual(len(self.lines("outcome unknown")), 1)
                await self.event()
                await self.poll(2)
                self.assertEqual(self.game.hits, 1)
                await self.over()
                self.game.hits = 0
                self.assertEqual(self.deaths, [])

    async def test_interrupted_after_the_id_was_written(self) -> None:
        """The connection breaks before the client learns that its last write arrived."""
        await self.start()
        await self.event()

        def broken(address, data):
            self.game.memory.poke(address, data)
            if address == hook.MAILBOX_ADDRESS + ID:
                raise RuntimeError("gone")

        self.game.memory.before_write = broken
        await self.poll()
        self.game.memory.before_write = None
        self.assertNotEqual(self.game.request_id, 0)
        await self.over()
        self.assertEqual(self.game.hits, 1)
        self.assertEqual(self.deaths, [])
        self.assert_quiet()
        await self.revive()
        self.assertEqual(self.deaths, [])

    async def test_firing_is_not_final(self) -> None:
        await self.start()
        identifier = await self.publish()
        self.game.mode = "stopped"  # the emulator stands in the middle of the call (finding 4)
        self.game.set_mailbox(hook.OFF_LAST_ID, identifier)
        self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_FIRING)
        self.game.energy = 0.0
        await self.poll(4)
        self.assertEqual(self.lines("applied"), [])
        self.assertEqual(self.lines("dropped"), [])
        self.assertTrue(self.ctx.deathlink.holding)
        self.assert_quiet()
        self.game.kill()
        await self.poll()
        self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
        self.game.mode = "play"
        await self.over()
        self.assertEqual(self.lines("applied"), ["DeathLink from Finder applied."])
        self.assertEqual(self.deaths, [])
        await self.revive()

    async def test_firing_that_never_ends(self) -> None:
        await self.start()
        identifier = await self.publish()
        self.game.mode = "stopped"
        self.game.set_mailbox(hook.OFF_LAST_ID, identifier)
        self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_FIRING)
        for _ in range(25):
            self.game.frame += 30
            await self.poll()
        self.assertFalse(self.ctx.deathlink.holding)
        self.game.mode = "play"
        self.game.kill()
        await self.poll(2)
        self.assertEqual(self.deaths, [])

    async def test_no_effect_and_delayed_death(self) -> None:
        """Result 2: the alive bit was still set after the call. A death shortly afterwards is still the request's."""
        await self.start()
        self.game.lethal = False
        await self.publish()
        await self.poll()
        self.assertEqual(self.lines("no effect"), ["DeathLink from Finder had no effect in the game."])
        await self.poll(10)
        self.game.kill()
        await self.over()
        self.assertEqual(self.deaths, [])
        await self.revive()
        self.game.kill()
        await self.poll(2)
        self.assertEqual(len(self.deaths), 1)

    async def test_no_effect_and_much_later_death(self) -> None:
        await self.start()
        self.game.lethal = False
        await self.publish()
        await self.poll(25)
        self.game.kill()
        await self.poll(2)
        self.assertEqual(len(self.deaths), 1)

    async def test_fired_between_the_reads(self) -> None:
        """The sample still shows the living player, the mailbox read afterwards already has result 3."""
        await self.start()
        identifier = await self.publish()
        self.game.mode = "stopped"

        def fire(address, size):
            if (address, size) == (hook.MAILBOX_ADDRESS, hook.MAILBOX_SIZE):
                self.game.set_mailbox(hook.OFF_LAST_ID, identifier)
                self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
                self.game.kill()
                self.game.mode = "play"
                self.game.memory.before_read = None

        self.game.memory.before_read = fire
        await self.poll()
        self.assertEqual(self.lines("applied"), ["DeathLink from Finder applied."])
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_hypermode_death_with_late_timer(self) -> None:
        await self.start()
        self.game.u32(PLAYER_STATE + 0x94C, 5)
        self.game.late_timer = 40
        await self.publish()
        await self.over(10)
        self.assertEqual(self.game.hits, 1)
        self.assertEqual(self.lines("applied"), ["DeathLink from Finder applied."])
        self.assertEqual(self.deaths, [])

    async def test_taken_right_before_the_withdrawal(self) -> None:
        """Rule 5: the hook read the ID just before the client cleared it."""
        await self.start()
        identifier = await self.publish()
        self.game.mode = "stopped"

        def late(address, data):
            if address == hook.MAILBOX_ADDRESS + ID and not any(data):
                self.game.set_mailbox(hook.OFF_LAST_ID, identifier)
                self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
                self.game.kill()

        self.game.memory.before_write = late
        await self.poll()
        self.game.memory.before_write = None
        self.game.mode = "play"
        await self.over()
        self.assertEqual(self.lines("applied"), ["DeathLink from Finder applied."])
        self.assertEqual(self.deaths, [])

    async def test_withdrawn_request_stays_open_until_frames_passed(self) -> None:
        await self.start()
        identifier = await self.publish()
        self.game.mode = "stopped"
        await self.poll()
        await self.poll(5)
        self.assertTrue(self.ctx.deathlink.holding)
        self.game.set_mailbox(hook.OFF_LAST_ID, identifier)
        self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
        self.game.kill()
        self.game.mode = "play"
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_two_events_close_together(self) -> None:
        await self.start()
        await self.event()
        await self.event("Link")
        await self.poll()
        await self.event("Link")  # request open
        await self.poll()
        await self.event("Link")  # dying
        await self.over()
        await self.event("Link")  # Game Over
        await self.revive()
        await self.poll(4)
        self.assertEqual(self.game.hits, 1)
        self.assertEqual(self.deaths, [])
        self.assertEqual(len(self.lines("Finder applied.")), 1)
        self.assertEqual(self.lines("Link applied."), [])
        self.assertEqual(len(self.ctx.deathlink._seen), 5)

    async def test_event_and_native_death_at_the_same_time(self) -> None:
        for event_first in (False, True):
            with self.subTest(event_first=event_first):
                await self.start()
                self.sent.clear()
                self.game.memory.writes.clear()
                if event_first:
                    await self.event()
                self.game.run(5)
                self.game.kill()
                self.game.run(5)
                if not event_first:
                    await self.event()
                await self.poll(frames=20)
                self.assertEqual(len(self.deaths), 1)
                self.assert_untouched()
                self.assertIn("already dying", self.lines("dropped")[0])
                await self.over()
                await self.revive()

    async def test_native_death_while_a_request_is_open(self) -> None:
        """A death with an open request is never sent, whoever was faster."""
        await self.start()
        await self.publish()
        self.game.kill()
        await self.over()
        self.assertEqual(self.game.hits, 0)
        self.assertEqual(self.deaths, [])
        await self.revive()
        self.assert_quiet()

    async def test_death_while_the_withdrawal_settles(self) -> None:
        await self.start()
        await self.publish()
        self.game.mode = "stopped"
        await self.poll(2)
        self.game.mode = "play"
        self.game.kill()
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_duplicates(self) -> None:
        await self.start()
        first = await self.event()
        await self.poll(2)
        await self.over()
        await self.revive()
        await self.event("Link")
        await self.event("Finder", first)  # passes CommonClient, which compares with the last time only
        await self.poll(2)
        self.assertEqual(self.game.hits, 2)
        await self.over()
        await self.revive()
        self.ctx.last_death_link = 0.0
        await self.event("Finder", first)
        self.disconnect()
        await self.connect()
        self.ctx.last_death_link = 0.0
        await self.event("Finder", first)
        await self.poll(3)
        self.assertEqual(self.game.hits, 2)
        self.ctx.last_death_link = 0.0  # CommonClient drops an event with the time of the last one
        await self.event("Link", first)  # the same time from another player is another event
        await self.poll(2)
        self.assertEqual(self.game.hits, 3)

    async def test_own_death_link_comes_back(self) -> None:
        await self.start()
        for interleaved in (False, True):
            self.game.kill()
            await self.poll()
            own = self.deaths[-1]["data"]
            if interleaved:
                await self.event("Link", own["time"] + 5)
            await self.event(**own)
            await self.over()
            await self.revive()
            await self.event(**own)
            await self.poll(4)
        self.assertEqual(self.game.hits, 0)
        self.assertEqual(self.lines("received from Samus"), [])

    async def test_own_time_after_a_new_alias(self) -> None:
        await self.start()
        self.ctx.player_names[1] = "Old (Samus)"
        self.game.kill()
        await self.poll()
        own = self.deaths[-1]["data"]
        self.assertEqual(own["source"], "Old (Samus)")
        await self.over()
        await self.revive()
        self.ctx.player_names[1] = "New (Samus)"
        self.ctx.last_death_link = 0.0
        await self.event(**own)
        await self.poll(2)
        self.assertEqual(self.game.hits, 0)

    async def test_own_name_and_renamed_own_time(self) -> None:
        await self.start()
        self.game.kill()
        await self.poll()
        own = self.deaths[-1]["data"]
        await self.over()
        await self.revive()
        self.ctx.last_death_link = 0.0
        self.ctx.player_names[1] = "Sammy (Samus)"
        await self.event("Samus", own["time"])
        await self.event("Sammy (Samus)")
        self.ctx.auth = "Samus"
        await self.event("Samus")
        await self.poll(2)
        self.assertEqual(self.game.hits, 0)

    async def test_malformed_data(self) -> None:
        await self.start()
        for data in ({}, {"time": None}, {"time": "1", "source": "X"}, {"time": True, "source": "X"},
                     {"time": float("nan"), "source": "X"}, {"time": float("inf"), "source": "X"}, {"time": 5.0},
                     {"time": 5.0, "source": ""}, {"time": 5.0, "source": 3}, {"time": 10 ** 400, "source": "X"},
                     {"time": 5.0, "source": " \n"}, [], None, "x"):
            self.ctx.on_deathlink(data)
        await self.poll(2)
        self.assert_untouched()
        self.assertEqual(self.lines("received"), [])
        await self.event("Evil\nPlayer", cause="line one\nline two\x1b[31m" + "x" * 500)
        line, = self.lines("received")
        self.assertNotIn("\n", line)
        self.assertNotIn("\x1b", line)
        self.assertLess(len(line), 300)
        await self.event(cause=None)
        await self.event(cause=5)

    async def test_old_event(self) -> None:
        """The poll loop was stuck: the event is not applied late."""
        await self.start()
        await self.event()
        self.clock.t += 1.6
        self.game.run(60)
        await self.poll()
        self.assert_untouched()
        self.assertEqual(len(self.lines("dropped")), 1)

    async def test_flood(self) -> None:
        await self.start()
        self.game.set_mode("pause")
        for _ in range(200):
            await self.event()
            await self.poll()
        self.assertLessEqual(len(self.log.lines), 4 * 11 + 1)
        self.assertTrue(self.lines("earlier messages not shown"))
        self.assert_untouched()
        self.game.set_mode("play")
        self.assertLessEqual(len(self.ctx.deathlink._seen), 256)


class Rollback(DeathLinkCase):
    async def pending(self) -> tuple:
        """A savestate with a pending request, made in the moment after the publication."""
        await self.start()
        await self.event()
        await self.poll()
        self.assertNotEqual(self.game.request_id, 0)
        return self.game.savestate()

    async def test_pending_savestate_after_the_death(self) -> None:
        state = await self.pending()
        await self.over()
        await self.revive()
        for polls in (1, 30):
            with self.subTest(polls=polls):
                self.game.hits = 0
                self.game.load_savestate(state)
                for _ in range(polls):
                    await self.poll(frames=30 // polls)
                await self.over()
                self.assertEqual(self.game.hits, 1)  # E35: once, the hook cannot know
                self.assert_quiet()
                self.assertEqual(self.deaths, [])
                await self.revive()
        self.game.kill()
        await self.poll(2)
        self.assertEqual(len(self.deaths), 1)
        await self.over()
        await self.revive()
        await self.event()
        await self.poll(2)
        self.assertEqual(self.game.hits, 2)

    async def test_pending_savestate_with_fitting_frames(self) -> None:
        """The frame counter does not give it away: only the mailbox does."""
        state = await self.pending()
        self.game.mode = "stopped"
        await self.poll(1)
        self.game.mode = "play"
        await self.poll(2, frames=10)  # withdrawn, over
        self.assertEqual(self.game.hits, 0)
        self.assertTrue(self.ctx.deathlink.armed)
        frame = self.game.frame
        self.game.load_savestate(state)
        self.game.frame = frame + 10
        self.game.set_mailbox(FRAME, frame + 10)
        self.game.set_mailbox(hook.OFF_GATE_FRAME, frame + 9)
        await self.poll(frames=20)
        self.assertEqual(self.game.hits, 1)
        await self.over()
        self.assertEqual(self.deaths, [])
        self.assert_quiet()

    async def test_refire_right_before_the_client_clears_it(self) -> None:
        """Fitting frames, the player still lives in this poll, and the hook takes the restored request just before."""
        await self.start()
        self.game.mode = "stopped"
        self.game.set_mailbox(ID, 4711)
        self.game.set_mailbox(CHECK, 4711 ^ hook.MAILBOX_MAGIC)
        self.game.frame += 20

        def late(address, data):
            if address == hook.MAILBOX_ADDRESS + ID:
                self.game.set_mailbox(hook.OFF_LAST_ID, 4711)
                self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
                self.game.memory.before_write = None

        self.game.memory.before_write = late
        await self.poll()
        self.game.mode = "play"
        self.game.kill()
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_savestate_loaded_between_the_reads(self) -> None:
        """Whatever is read first must not be the mailbox: the sample could show the death of a restored request."""
        await self.start()
        seen = []

        def load(address, size):
            kind = {(hook.MAILBOX_ADDRESS, hook.MAILBOX_SIZE): "mailbox",
                    (self.game.sm + deathlink.OFF_FRAME, 0xBC): "sample"}.get((address, size))
            if kind and kind not in seen:
                seen.append(kind)
                if len(seen) == 2:
                    self.game.set_mailbox(hook.OFF_LAST_ID, 4711)
                    self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
                    self.game.alive, self.game.timer = False, 0.05
                    self.game.frame += 3

        self.game.memory.before_read = load
        await self.poll(frames=20)
        self.assertEqual(seen, ["sample", "mailbox"])
        self.game.memory.before_read = None
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_pending_savestate_in_a_paused_emulator(self) -> None:
        state = await self.pending()
        await self.over()
        await self.revive()
        hits = self.game.hits
        self.game.load_savestate(state)
        self.game.mode = "stopped"
        await self.poll()
        self.assert_quiet()
        self.game.mode = "play"
        await self.poll(6)
        self.assertEqual(self.game.hits, hits)
        self.assertTrue(self.ctx.deathlink.armed)

    async def test_pending_savestate_loaded_during_game_over(self) -> None:
        """T57b point 6 finding (T60): a savestate made with the probe's ``hold`` (foreign ID, paused emulator, client
        stopped), loaded while the Game Over of a local death is shown. The load replaces the whole game, so the Game
        Over cannot matter to the hook. Whether the request refires depends only on who runs first after the load:
        the hook (emulator running, first frame counted) or the client's poll (emulator paused at the load, or the
        count restarted by a time base gap). Both outcomes are safe: nothing is sent, the line ends clear, and the
        next own death is sent again."""
        await self.start()
        self.game.mode = "stopped"
        self.game.set_mailbox(CHECK, 4711 ^ hook.MAILBOX_MAGIC)
        self.game.set_mailbox(FRAME, self.game.frame)
        self.game.set_mailbox(ID, 4711)
        state = self.game.savestate()
        for offset in (ID, CHECK, FRAME):  # the probe withdraws before the client polls again
            self.game.set_mailbox(offset, 0)
        self.game.mode = "play"
        await self.poll(3)
        self.assertTrue(self.ctx.deathlink.armed)
        sent = 0
        for case in ("running", "paused", "time base gap"):
            with self.subTest(case=case):
                self.game.hits = 0
                self.game.kill()
                await self.over()
                sent += 1
                self.assertEqual(len(self.deaths), sent)  # the death before the load is a real one
                self.assertIsNotNone(self.ctx.deathlink.dead)
                self.game.load_savestate(state)
                if case == "running":
                    self.game.mode = "play"
                    await self.poll(frames=5)  # the hook takes the restored request at the first frame
                    self.assertEqual(self.game.hits, 1)
                    self.assertEqual(self.game.outcome, (4711, hook.RESULT_DEAD))
                    await self.over()
                elif case == "paused":
                    await self.poll(frames=0)  # Dolphin keeps its pause through a load: the client polls first
                    self.assert_quiet()
                    self.game.mode = "play"
                    await self.poll(6)
                    self.assertEqual(self.game.hits, 0)
                    self.assertEqual(self.game.outcome[0], 0)
                else:
                    self.game.mode = "play"
                    self.game.cpu.time_base += deathlink.TIME_BASE  # more than 0.25 s: H10 restarts the count
                    await self.poll(frames=10)  # the client polls before 30 new gated frames
                    self.assert_quiet()
                    await self.poll(6)
                    self.assertEqual(self.game.hits, 0)
                self.assert_quiet()
                self.assertEqual(len(self.deaths), sent)  # E35: the restored request is never sent
                if self.game.mode == "gameover":
                    await self.revive()
                self.assertTrue(self.ctx.deathlink.armed)

    async def test_pending_savestate_of_the_still_open_request(self) -> None:
        await self.start()
        before = self.game.savestate()
        await self.event()
        await self.poll()
        state = self.game.savestate()
        self.game.load_savestate(before)  # request_id disappears
        await self.poll()
        self.assertEqual(len(self.lines("dropped")), 1)
        self.game.load_savestate(state)
        await self.over()
        self.assertEqual(self.game.hits, 1)
        self.assertEqual(self.deaths, [])
        self.assert_quiet()

    async def test_request_of_another_timeline_while_one_is_open(self) -> None:
        state = await self.pending()
        await self.over()
        await self.revive()
        await self.event()
        await self.poll()
        self.game.load_savestate(state)
        await self.over()
        self.assertEqual(self.deaths, [])
        self.assert_quiet()
        self.assertEqual(self.game.hits, 2)

    async def test_savestate_before_the_request_restores_an_older_last_id(self) -> None:
        await self.start()
        state = self.game.savestate()
        await self.event()
        await self.poll(2)
        self.assertEqual(self.game.hits, 1)
        self.game.load_savestate(state)
        await self.poll()
        self.assertFalse(self.ctx.deathlink.armed)
        self.game.kill()  # not attributable yet
        await self.over()
        self.assertEqual(self.deaths, [])
        await self.revive()
        await self.event()
        await self.poll(2)
        self.assertEqual(self.game.hits, 2)

    async def test_open_request_survives_a_load_of_a_similar_state(self) -> None:
        """Rollback with an open request: withdrawn, dropped and the life starts over."""
        await self.start()
        early = self.game.savestate()
        self.game.run(600)
        self.clock.t += 2
        await self.poll(3)
        await self.event()
        await self.poll()
        identifier = self.game.request_id
        self.game.load_savestate(early)
        self.game.set_mailbox(ID, identifier)  # as if the state had been made with it
        self.game.set_mailbox(CHECK, 0)
        await self.poll()
        self.assert_quiet()
        self.assertEqual(len(self.lines("dropped")), 1)
        self.assertFalse(self.ctx.deathlink.armed)
        self.assertEqual(self.deaths, [])

    async def test_emulator_reset(self) -> None:
        await self.start()
        await self.event()
        await self.poll(2)
        self.game.reset()
        await self.poll(3)
        self.assertIn("DeathLink", self.ctx.tags)
        await self.revive()
        self.game.kill()
        await self.poll(2)
        self.assertEqual(len(self.deaths), 1)

    async def test_emulator_reset_with_open_request(self) -> None:
        await self.start()
        await self.event()
        await self.poll()
        self.game.reset()
        await self.poll(2)
        self.assertEqual(len(self.lines("dropped")), 1)
        self.game.set_play()
        await self.poll(4)
        self.assertEqual(self.game.hits, 0)
        self.assertFalse(self.ctx.deathlink.holding)

    async def test_living_savestate_without_mailbox_change(self) -> None:
        await self.start()
        state = self.game.savestate()
        self.game.run(60)
        await self.poll(4)
        self.game.load_savestate(state)
        await self.poll()
        self.assertFalse(self.ctx.deathlink.armed)
        await self.poll()
        self.assertTrue(self.ctx.deathlink.armed)
        self.assert_untouched()


    async def test_dying_savestate_of_a_remote_death_with_fitting_frames(self) -> None:
        """Frame counter, timer, ``last_id`` and ``request_id`` fit. Only the time base gives it away."""
        await self.start()
        self.game.run(60)
        self.clock.t += 1
        await self.poll(2)
        await self.event()
        await self.poll(2)
        self.assert_quiet()
        self.assertEqual(self.ctx.deathlink.dead.value, "remote")
        dying = self.game.savestate()
        await self.over()
        self.game.run(300)
        self.clock.t += 5
        await self.revive()
        self.game.frame = struct.unpack_from(">I", dying[0], self.game.sm + 0x29C - 0x80000000)[0] - 35
        await self.poll(1, frames=1)
        self.game.frame -= 1
        await self.poll(2, frames=2)
        self.assertTrue(self.ctx.deathlink.armed)
        self.game.load_savestate(dying)
        await self.poll(frames=1)
        self.assertEqual(self.deaths, [])
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_time_base_wraps(self) -> None:
        self.game.cpu.time_base = (1 << 32) - 20 * 1_012_500
        await self.start()
        self.assertLess(self.game.mailbox(hook.OFF_GATE_TIME), 1 << 30)
        self.assertTrue(self.ctx.deathlink.armed)

    async def test_long_pause_is_no_rollback(self) -> None:
        await self.start()
        for polls in (3, 40, 150):
            self.game.set_mode("pause")
            await self.poll(polls)
            self.game.set_mode("play")
            await self.poll()
            self.assertTrue(self.ctx.deathlink.armed)


class Connection(DeathLinkCase):
    async def open_request(self) -> int:
        await self.start()
        await self.event()
        await self.poll()
        self.assertNotEqual(self.game.request_id, 0)
        return self.game.request_id

    async def test_emulator_connection_lost_with_open_request(self) -> None:
        await self.open_request()
        self.game.memory.fail_reads = True
        self.game.mode = "stopped"
        await self.poll()
        self.assertNotIn("DeathLink", self.ctx.tags)
        self.assertEqual(len(self.lines("outcome unknown")), 1)
        self.game.memory.fail_reads = False
        await self.poll()
        self.assert_quiet()
        self.game.mode = "play"
        await self.poll(5)
        self.assertEqual(self.game.hits, 0)
        self.assertIn("DeathLink", self.ctx.tags)

    async def test_emulator_connection_lost_and_death_meanwhile(self) -> None:
        for how in ("request", "native"):
            with self.subTest(how=how):
                await self.open_request()
                self.sent.clear()
                self.game.memory.fail_reads = True
                await self.poll(frames=1 if how == "request" else 0)
                if how == "native":
                    self.game.kill()
                self.game.run(20)
                self.game.memory.fail_reads = False
                await self.over()
                await self.revive()
                self.assertEqual(self.deaths, [])
                self.assert_quiet()

    async def test_server_lost_with_open_request(self) -> None:
        await self.open_request()
        self.disconnect()
        self.assert_quiet()  # at once, not only at the next poll
        self.assertEqual(self.lines("dropped"), ["DeathLink from Finder dropped: the server connection was lost."])
        await self.poll(5)
        self.assertEqual(self.game.hits, 0)
        self.assertFalse(self.ctx.deathlink.holding)
        await self.connect()
        await self.poll(3)
        await self.event()
        await self.poll(2)
        self.assertEqual(self.game.hits, 1)

    async def test_server_lost_after_the_hook_took_it(self) -> None:
        await self.open_request()
        self.game.run(2)
        self.assertEqual(self.game.hits, 1)
        self.disconnect()
        await self.poll()
        await self.connect()
        await self.over()
        await self.revive()
        self.assertEqual(self.deaths, [])

    async def test_server_lost_after_the_hook_disappeared(self) -> None:
        await self.open_request()
        self.game.memory.writes.clear()
        self.game.load_savestate(HookedGame(self.game_id, with_hook=False).savestate())
        self.disconnect()
        self.assertEqual(self.game.memory.writes, [])

    async def test_server_lost_and_memory_unreachable(self) -> None:
        await self.open_request()
        self.game.memory.fail_write = 0
        self.disconnect()
        self.game.memory.fail_write = None
        self.game.mode = "stopped"
        await self.poll(2)
        self.assert_quiet()

    async def test_server_lost_with_waiting_event(self) -> None:
        await self.start()
        await self.event()
        self.disconnect()
        await self.connect()
        await self.poll(3)
        self.assert_untouched()
        self.assertEqual(len(self.lines("dropped")), 1)

    async def test_event_without_server(self) -> None:
        await self.start()
        self.ctx.online = False
        await self.event()
        await self.poll(2)
        self.assert_untouched()

    async def test_dropped_poll_withdraws_next_time(self) -> None:
        await self.open_request()
        self.game.mode = "stopped"
        step = self.ctx.deathlink.step

        def failing(*args):
            raise AddressError("test")

        self.ctx.deathlink.step = failing
        await self.poll()
        self.assertNotEqual(self.game.request_id, 0)
        self.ctx.deathlink.step = step
        await self.poll()
        self.assert_quiet()
        self.game.mode = "play"
        await self.poll(5)
        self.assertEqual(self.game.hits, 0)

    async def test_unreadable_game_state_does_not_stop_the_withdrawal(self) -> None:
        await self.open_request()
        self.game.mode = "stopped"
        self.game.u32(self.game.sm + 0x28, 0x817FFFF0)  # the other parts of the client drop this poll
        await self.poll()
        self.assert_quiet()

    async def run_loop(self, end) -> None:
        self.ctx.poll_interval = 0.1
        task = asyncio.create_task(self.ctx.dolphin_sync_loop())
        await asyncio.sleep(0)
        await end(task)
        try:
            await asyncio.wait_for(task, 5)
        except asyncio.CancelledError:
            pass

    async def test_client_end(self) -> None:
        await self.open_request()
        self.ctx.deathlink.step = lambda *args: False  # the loop itself must not be what withdraws it

        async def end(task):
            self.ctx.exit_event.set()

        await self.run_loop(end)
        self.assert_quiet()
        self.assertEqual(self.lines("dropped"), ["DeathLink from Finder dropped: the client was closed."])

    async def test_client_task_cancelled(self) -> None:
        await self.open_request()
        self.ctx.deathlink.step = lambda *args: False

        async def end(task):
            task.cancel()

        await self.run_loop(end)
        self.assert_quiet()

    async def test_unexpected_error(self) -> None:
        await self.open_request()

        def broken(*args):
            raise ValueError("unexpected")

        self.ctx.deathlink.step = broken

        async def end(task):
            await asyncio.sleep(0.05)
            self.assert_quiet()
            self.ctx.exit_event.set()

        await self.run_loop(end)

    async def test_client_restart_with_open_request(self) -> None:
        await self.open_request()
        for killed in (False, True):
            with self.subTest(killed=killed):
                self.game.mode = "play" if killed else "stopped"
                await self.asyncTearDown()
                self.ctx = self.make_context()  # the old client crashed
                await self.connect()
                await self.poll()
                self.assert_quiet()
                self.game.mode = "play"
                if killed:
                    self.game.kill()
                    await self.over()
                await self.poll(4)
                self.assertEqual(self.game.hits, 0)
                self.assertEqual(self.deaths, [])

    async def test_client_restart_while_the_hook_takes_it(self) -> None:
        await self.open_request()
        await self.asyncTearDown()
        self.ctx = self.make_context()
        await self.connect()
        await self.over()
        self.assertEqual(self.game.hits, 1)
        self.assertEqual(self.deaths, [])
        self.assert_quiet()
        await self.revive()

    async def test_hook_takes_it_right_before_the_restarted_client_clears_it(self) -> None:
        identifier = await self.open_request()
        await self.asyncTearDown()
        self.ctx = self.make_context()
        await self.connect()
        self.game.mode = "stopped"

        def late(address, data):
            if address == hook.MAILBOX_ADDRESS + ID and not any(data):
                self.game.set_mailbox(hook.OFF_LAST_ID, identifier)
                self.game.set_mailbox(hook.OFF_RESULT, hook.RESULT_DEAD)
                self.game.kill()

        self.game.memory.before_write = late
        await self.poll()
        self.game.memory.before_write = None
        self.game.mode = "play"
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_lease_without_client(self) -> None:
        """After a crash of the client nothing fires later than the lease of 60 counted frames."""
        await self.open_request()
        self.game.set_mode("pause")
        self.game.run(600)
        self.game.set_play()
        self.game.frame += 61
        self.game.run(120)
        self.assertEqual(self.game.hits, 0)
        self.assertEqual(self.game.outcome[1], hook.RESULT_EXPIRED)

    async def test_switch_to_another_slot(self) -> None:
        await self.open_request()
        with_request = self.game.savestate()
        self.disconnect()
        self.game.load_savestate(with_request)  # as if the withdrawal had failed
        self.ctx.deathlink.request.line_set = True
        await self.connect(slot=2)
        self.assert_quiet()
        await self.poll(3)
        self.assertFalse(self.ctx.deathlink.ready)  # ISO of the other slot

    async def test_lost_connection_message_only_once(self) -> None:
        await self.start()
        self.game.memory.running = False
        self.game.memory.hooked = False
        await self.poll(5)
        self.assertEqual(len(self.lines("DeathLink is not active")), 1)


class Items(DeathLinkCase):
    """E31: no refill while a death is pending or under way, afterwards exactly once."""

    TANK = item_name_to_id["Energy Tank"]

    async def receive(self, count: int = 1) -> None:
        from CommonClient import process_server_cmd
        self.items = getattr(self, "items", 0)
        items = [NetworkItem(self.TANK, 5, 0, 0) for _ in range(count)]
        await process_server_cmd(self.ctx, {"cmd": "ReceivedItems", "index": self.items, "items": items})
        self.items += count

    def refills(self) -> list[float]:
        address = PLAYER_STATE + 0x0C
        return [struct.unpack(">f", data)[0] for where, data in self.game.memory.writes if where == address]

    async def granted(self) -> bytes:
        """A tank was written in the last poll, the refill would follow in the next one."""
        save = self.game.memory.save()
        await self.start()
        await self.receive()
        await self.poll()
        self.assertEqual(self.game.memory.slot(inv.ENERGY_TANK), (1, 1))
        self.assertEqual(self.refills(), [])
        return save

    async def test_refill_without_death(self) -> None:
        await self.granted()
        await self.poll(4)
        self.assertEqual(self.refills(), [199])

    async def test_remote_death_between_grant_and_refill(self) -> None:
        save = await self.granted()
        await self.event()
        await self.poll()  # request written, the refill waits
        self.assertEqual(self.refills(), [])
        await self.over()
        self.assertEqual(self.refills(), [])
        await self.revive(save)
        await self.poll(4)
        self.assertEqual(self.refills(), [199])
        self.assertEqual(self.deaths, [])
        self.game.energy = 50.0
        await self.poll(4)
        self.assertEqual(self.refills(), [199])

    async def test_remote_death_with_the_tank_in_the_save(self) -> None:
        await self.granted()
        save = self.game.memory.save()
        await self.event()
        await self.poll()
        await self.over()
        await self.revive(save)
        await self.poll(4)
        self.assertEqual(self.refills(), [])  # inventory already at its target grants no refill

    async def test_dropped_event_keeps_the_refill(self) -> None:
        await self.granted()
        await self.event()
        await self.poll()
        self.game.set_mailbox(hook.OFF_GATE_FRAMES, 0)
        await self.poll(frames=20)  # withdrawn
        self.assertEqual(self.refills(), [])
        await self.poll(4)
        self.assertEqual(self.game.hits, 0)
        self.assertEqual(self.refills(), [199])

    async def test_event_dropped_at_once_does_not_delay_the_refill(self) -> None:
        await self.granted()
        self.game.mode = "stopped"
        await self.event()
        await self.poll()
        self.assertEqual(self.refills(), [199])
        self.assert_quiet()

    async def test_request_without_effect_keeps_the_refill(self) -> None:
        await self.granted()
        self.game.lethal = False
        await self.event()
        await self.poll(2)
        await self.poll(4)
        self.assertEqual(self.refills(), [199])

    async def test_tank_received_while_a_request_is_open(self) -> None:
        await self.start()
        save = self.game.memory.save()
        await self.event()
        await self.poll()
        await self.receive()
        await self.over()
        self.assertEqual(self.game.memory.slot(inv.ENERGY_TANK), (0, 0))
        await self.revive(save)
        await self.poll(4)
        self.assertEqual(self.refills(), [199])

    async def test_native_death_between_grant_and_refill(self) -> None:
        save = await self.granted()
        self.game.kill()
        self.game.late_timer = 100  # positive energy, timer 0: the old checks alone would refill here
        await self.poll()
        self.assertEqual(self.refills(), [])
        await self.over(14)
        self.assertEqual(self.refills(), [])
        await self.revive(save)
        await self.poll(4)
        self.assertEqual(self.refills(), [199])
        self.assertEqual(len(self.deaths), 1)

    async def test_continue_with_identical_pointers_does_not_use_the_old_readback(self) -> None:
        await self.granted()
        save = self.game.memory.save()
        self.game.kill()
        await self.poll()
        self.game.continue_game(save)  # no poll saw the loading screen
        await self.poll(5)
        self.assertEqual(self.refills(), [])

    async def test_death_between_the_step_and_the_refill(self) -> None:
        for change in ("bit", "timer"):
            with self.subTest(change=change):
                self.items = 0
                self.game.set_play()
                self.game.memory.set_slot(inv.ENERGY_TANK, 0, 0)
                await self.asyncTearDown()
                self.ctx = self.make_context()
                await self.granted()
                observe = self.ctx.observe_goal

                def late(state, change=change, observe=observe):
                    if change == "bit":
                        self.game.kill()
                    else:
                        self.game.timer = 0.1
                    return observe(state)

                self.ctx.observe_goal = late
                await self.poll()
                self.assertEqual(self.refills(), [])

    async def test_event_between_the_step_and_the_refill(self) -> None:
        await self.granted()
        poll_checks = self.ctx.poll_checks

        async def late(*args):
            await poll_checks(*args)
            await self.event()

        self.ctx.poll_checks = late
        await self.poll()
        self.ctx.poll_checks = poll_checks
        self.assertEqual(self.refills(), [])
        await self.poll()
        self.assertEqual(self.refills(), [])
        await self.poll()
        self.assertEqual(self.game.hits, 1)

    async def test_restored_request_right_before_the_refill(self) -> None:
        await self.granted()
        observe = self.ctx.observe_goal

        def late(state):
            self.game.set_mailbox(ID, 4711)
            self.game.set_mailbox(CHECK, 4711 ^ hook.MAILBOX_MAGIC)
            return observe(state)

        self.ctx.observe_goal = late
        await self.poll()
        self.ctx.observe_goal = observe
        self.assertEqual(self.refills(), [])

    async def test_no_items_while_dead(self) -> None:
        await self.start()
        self.game.kill()
        await self.poll()
        await self.receive()
        await self.over()
        self.assertEqual([data for where, data in self.game.memory.writes if where >= 0x80006000], [])

    async def test_without_hook_items_work_as_before(self) -> None:
        self.game.memory.poke(self.game.region.call_site - 12, self.game.region.call_site_context)
        await self.connect()
        await self.poll(3)
        await self.receive()
        await self.poll(3)
        self.assertEqual(self.refills(), [199])


class Ending(DeathLinkCase):
    async def test_phaaze(self) -> None:
        await self.start()
        self.game.memory.set_world(PHAAZE)
        await self.poll(4)
        self.assertFalse(self.ctx.deathlink.armed)
        await self.event()
        await self.poll(2)
        self.game.kill()
        await self.over()
        self.assertEqual(self.deaths, [])
        self.assert_untouched()
        self.assertIn("Phaaze", self.lines("dropped")[0])

    async def test_death_while_the_world_changes_to_phaaze(self) -> None:
        await self.start()
        self.game.kill()
        self.game.memory.set_world(PHAAZE)
        await self.poll(3)
        self.assertEqual(self.deaths, [])

    async def test_hook_refuses_phaaze_on_its_own(self) -> None:
        await self.start()
        await self.event()
        await self.poll()
        self.game.memory.set_world(PHAAZE)
        await self.poll(4)
        self.assertEqual(self.game.hits, 0)
        self.assert_quiet()

    async def after_goal(self) -> None:
        await self.poll(3)
        self.assertNotIn("DeathLink", self.ctx.tags)
        await self.event()
        await self.poll(2)
        self.assert_untouched()
        self.game.kill()
        await self.over()
        self.assertEqual(self.deaths, [])

    async def test_goal_detected_in_this_session(self) -> None:
        await self.start()
        self.game.memory.set_world(PHAAZE)
        self.game.memory.set_slot(41, 0, 1)
        await self.poll(3)
        self.assertTrue(self.ctx.goal_detected)
        self.assertIn({"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}, self.sent)
        self.game.set_play()  # back in an older save
        await self.after_goal()

    async def test_goal_known_to_the_server(self) -> None:
        await self.connect(status=int(ClientStatus.CLIENT_GOAL))
        await self.after_goal()

    async def test_goal_reported_by_the_server_later(self) -> None:
        await self.start()
        self.ctx.stored_data[self.ctx._client_status_key] = ClientStatus.CLIENT_GOAL
        await self.after_goal()

    async def test_goal_while_a_request_is_open(self) -> None:
        await self.start()
        await self.event()
        await self.poll()
        self.ctx.goal_detected = True
        self.game.mode = "stopped"
        await self.poll()
        self.assert_quiet()

    async def test_goal_between_the_event_and_the_poll(self) -> None:
        await self.start()
        await self.event()
        self.ctx.goal_detected = True
        await self.poll(2)
        self.assert_untouched()
        self.assertIn("goal", self.lines("dropped")[0])

    async def test_goal_detected_offline(self) -> None:
        await self.start()
        self.disconnect()
        self.ctx.goal_detected = True
        await self.connect()
        await self.after_goal()

    async def test_goal_of_another_slot_does_not_matter(self) -> None:
        await self.connect()
        self.ctx.stored_data["_read_client_status_0_2"] = ClientStatus.CLIENT_GOAL
        await self.poll(3)
        self.assertIn("DeathLink", self.ctx.tags)


class Random(DeathLinkCase):
    """Random sequences of everything above, checked against what must never happen."""

    async def test_random_sequences(self) -> None:
        for seed in range(6):
            with self.subTest(seed=seed):
                await self.asyncTearDown()
                self.game = HookedGame(self.game_id)
                self.sent.clear()
                self.ctx = self.make_context()
                await self.run_sequence(random.Random(seed), 140)

    async def run_sequence(self, rng: random.Random, length: int) -> None:
        game = self.game
        states = []
        sent = 0

        def check_write(address: int, data: bytes) -> None:
            if hook.FREE_START <= address < hook.FREE_END:
                self.assertTrue(game.hooked)
                self.assertIn(address - hook.MAILBOX_ADDRESS, (ID, CHECK, FRAME))

        game.memory.before_write = check_write
        await self.connect()
        for _ in range(length):
            action = rng.choices(
                ("poll", "event", "kill", "mode", "play", "save", "load", "server", "client", "emulator", "stop"),
                (30, 12, 5, 4, 6, 4, 3, 2, 1, 2, 1))[0]
            if action == "event":
                await self.event(rng.choice(("Finder", "Link")))
            elif action == "kill" and game.mode == "play":
                game.kill()
            elif action == "mode" and game.alive and game.mode != "gameover":
                game.set_mode(rng.choice(("pause", "scan", "cutscene", "cockpit", "skip", "loading")))
            elif action == "play" and (game.alive or game.mode == "gameover") and game.mode not in ("play", "stopped"):
                if game.mode in ("gameover", "loading"):
                    game.continue_game(frames=rng.randrange(40))
                else:
                    game.set_mode("play")
            elif action == "save" and game.mode != "stopped":
                states = states[-3:] + [game.savestate()]
            elif action == "load" and states:
                game.load_savestate(rng.choice(states))
            elif action == "server":
                if self.ctx.online:
                    self.disconnect()
                else:
                    await self.connect()
            elif action == "client":
                await self.asyncTearDown()
                self.ctx = self.make_context()
                await self.connect()
            elif action == "emulator":
                game.memory.fail_reads = True
                await self.poll(frames=rng.randrange(30))
                game.memory.fail_reads = False
            elif action == "stop" and game.mode == "play":
                game.mode = "stopped"
                await self.poll(rng.randrange(1, 4))
                game.mode = "play"
            hits = game.hits
            await self.poll(frames=rng.randrange(1, 31))
            if len(self.deaths) > sent:
                self.assertEqual(len(self.deaths), sent + 1)
                self.assertEqual(game.cause, "native")  # a received death is never sent
                self.assertTrue(self.ctx.online)
                sent += 1
            self.assertLessEqual(game.hits, hits + 1)
            if self.ctx.deathlink.request is None and self.ctx.deathlink.ready:
                self.assertEqual(game.request_id, 0)
        self.disconnect()
        await self.poll(3)
        self.assertEqual(game.request_id, 0)


SCENARIOS = (Activation, OptOut, LocalDeath, Incoming, Rollback, Connection, Items, Ending, Random)


def _region(base: type, game_id: bytes) -> type:
    return type(f"{base.__name__}{game_id.decode()}", (base,), {"game_id": game_id, "__module__": __name__})


# Every scenario runs on both regions: the PAL class above is the base of the NTSC-U class.
for _base in SCENARIOS:
    globals()[f"{_base.__name__}NtscU"] = _region(_base, b"RM3E01")
del _base

if __name__ == "__main__":
    unittest.main()
