"""T44: GameState world-table selector in shadow mode, with fake memory."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import unittest

from ..client import flag_selector
from ..client.checks import LocationTable
from ..client.flag_block import FlagBlockFinder, FlagRead
from ..client.flag_selector import SelectorShadow, resolve_rooted_block
from ..client.memory import ConnectionLost, ConnectStatus
from ..items import BASE_ID
from .fake_memory import (GAME_STATE, GAME_STATE_AFTER_LOAD, WORLD_TABLE, WORLD_TABLE_AFTER_LOAD, FakeMemory)
from .test_client import NORION, VALHALLA, location_checks, make_context

NORION_BYTE, NORION_LOCATION = 8, 4  # Norion Docking Hub Alpha
VALHALLA_BYTE, VALHALLA_LOCATION = 1, 11  # Docking Bay 5 (T14)

MAIN = 0x80A4A720  # T14 PAL addresses: rooted Valhalla block and its two copies
COPY_B = 0x8117DC60
COPY_C = 0x8119CEC0
NORION_MAIN = 0x809ED1C0


def connected(game_id: bytes = b"RM3P01") -> FakeMemory:
    memory = FakeMemory(game_id)
    assert memory.connect().status is ConnectStatus.CONNECTED
    return memory


class TestResolve(unittest.TestCase):
    def setUp(self) -> None:
        self.memory = connected()
        self.finder = FlagBlockFinder(self.memory)
        self.memory.place_block(MAIN, VALHALLA)
        self.memory.place_block(NORION_MAIN, NORION)
        self.memory.set_ingame(VALHALLA)
        self.memory.set_world_table([(NORION, NORION_MAIN), (VALHALLA, MAIN)])

    def resolve(self, world_id: int = VALHALLA, game_state: int | None = GAME_STATE):
        return resolve_rooted_block(self.memory, self.finder, game_state, world_id)

    def test_resolves_current_world(self) -> None:
        self.memory.set_flag(MAIN, VALHALLA_BYTE)
        rooted = self.resolve()
        self.assertEqual(rooted.address, MAIN)
        self.assertEqual(rooted.record, WORLD_TABLE + 0x38)
        self.assertEqual(rooted.flags[VALHALLA_BYTE], 1)
        self.assertEqual(rooted.reason, "")

    def test_ntsc_u_same_layout(self) -> None:
        memory = connected(b"RM3E01")
        memory.place_block(MAIN, VALHALLA)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(VALHALLA, MAIN)])
        rooted = resolve_rooted_block(memory, FlagBlockFinder(memory), GAME_STATE, VALHALLA)
        self.assertEqual(rooted.address, MAIN)

    def test_cold_boot_fallbacks(self) -> None:
        cases = {
            "empty table": ([], flag_selector.BAD_TABLE),
            "world not created yet": ([(NORION, NORION_MAIN)], flag_selector.NOT_IN_TABLE),
            "record without block": ([(VALHALLA, 0)], flag_selector.NO_BLOCK_POINTER),
            "block not initialised": ([(VALHALLA, 0x80B00000)], flag_selector.BLOCK_INVALID),
        }
        for name, (records, reason) in cases.items():
            with self.subTest(name):
                self.memory.set_world_table(records)
                rooted = self.resolve()
                self.assertIsNone(rooted.address)
                self.assertEqual(rooted.reason, reason)

    def test_unreadable_pointers_fall_back_silently(self) -> None:
        cases = {
            "no game state": (lambda: None, None, flag_selector.NO_GAME_STATE),
            "game state outside RAM": (lambda: None, 0x7FFFFFF0, flag_selector.NO_GAME_STATE),
            "table outside RAM": (lambda: self.memory.poke_u32(GAME_STATE + 0x20, 0xDEAD0000), GAME_STATE,
                                  flag_selector.BAD_TABLE),
            "table unaligned": (lambda: self.memory.poke_u32(GAME_STATE + 0x20, WORLD_TABLE + 2), GAME_STATE,
                                flag_selector.BAD_TABLE),
            "count above capacity": (lambda: self.memory.poke_u32(GAME_STATE + 0x18, 3), GAME_STATE,
                                     flag_selector.BAD_TABLE),
            "huge capacity": (lambda: self.memory.set_world_table([(VALHALLA, MAIN)], capacity=100000), GAME_STATE,
                              flag_selector.BAD_TABLE),
            "table runs past MEM1": (lambda: self.memory.poke_u32(GAME_STATE + 0x20, 0x817FFFF0), GAME_STATE,
                                     flag_selector.BAD_TABLE),
            "block pointer garbage": (lambda: self.memory.set_world_table([(VALHALLA, 0x12345678)]), GAME_STATE,
                                      flag_selector.NO_BLOCK_POINTER),
            "block pointer unaligned": (lambda: self.memory.set_world_table([(VALHALLA, MAIN + 2)]), GAME_STATE,
                                        flag_selector.BLOCK_INVALID),
            "world changed under us": (lambda: self.memory.set_world(NORION), GAME_STATE,
                                       flag_selector.WORLD_CHANGED),
        }
        for name, (setup, game_state, reason) in cases.items():
            with self.subTest(name):
                self.setUp()
                setup()
                rooted = self.resolve(game_state=game_state)
                self.assertIsNone(rooted.address)
                self.assertEqual(rooted.reason, reason)

    def test_implausible_rooted_block(self) -> None:
        self.memory.set_flag(MAIN, 1000)
        rooted = self.resolve()
        self.assertIsNone(rooted.address)
        self.assertEqual(rooted.reason, flag_selector.BLOCK_IMPLAUSIBLE)

    def test_connection_loss_propagates(self) -> None:
        self.memory.fail_reads = True
        with self.assertRaises(ConnectionLost):
            self.resolve()


class TestShadowCompare(unittest.TestCase):
    """Outcomes that the poll loop cannot easily produce with a full-MEM1 scan."""

    def setUp(self) -> None:
        self.memory = connected()
        self.finder = FlagBlockFinder(self.memory)
        self.memory.place_block(MAIN, VALHALLA)
        self.memory.set_ingame(VALHALLA)
        self.memory.set_world_table([(VALHALLA, MAIN)])
        self.records: list[dict] = []
        self.shadow = SelectorShadow(self.memory, self.finder, LocationTable(BASE_ID), logging.getLogger("t44"),
                                     enabled=True, record=self.records.append)

    def test_disabled_does_nothing(self) -> None:
        self.shadow.enabled = False
        self.memory.reads.clear()
        self.assertIsNone(self.shadow.observe(VALHALLA, GAME_STATE, None))
        self.assertEqual(self.memory.reads, [])
        self.assertEqual(self.records, [])

    def test_scan_missing(self) -> None:
        self.memory.set_flag(MAIN, VALHALLA_BYTE)
        result = self.shadow.observe(VALHALLA, GAME_STATE, None)
        self.assertEqual(result.outcome, "scan_missing")
        self.assertEqual(result.only_rooted, (VALHALLA_LOCATION,))

    def test_rooted_not_in_scan(self) -> None:
        scan = FlagRead(VALHALLA, bytes(0x400), (COPY_B,))
        result = self.shadow.observe(VALHALLA, GAME_STATE, scan)
        self.assertEqual(result.outcome, "rooted_not_in_scan")

    def test_relay_byte_only_difference(self) -> None:
        flags = bytearray(0x400)
        flags[35] = 1  # T14: Valhalla memory relay without a location
        result = self.shadow.observe(VALHALLA, GAME_STATE, FlagRead(VALHALLA, bytes(flags), (MAIN, COPY_B)))
        self.assertEqual(result.outcome, "differs")
        self.assertEqual((result.only_or, result.only_rooted, result.byte_diff), ((), (), (35,)))

    def test_unexpected_error_is_contained(self) -> None:
        def broken(*_args):
            raise KeyError("unexpected")
        self.finder.validate = broken  # type: ignore[method-assign]
        self.assertIsNone(self.shadow.observe(VALHALLA, GAME_STATE, None))
        self.assertEqual(self.shadow.counts, {"error": 1})

    def test_first_matching_record_wins(self) -> None:
        self.memory.place_block(COPY_B, VALHALLA)
        self.memory.set_world_table([(VALHALLA, MAIN), (VALHALLA, COPY_B)])
        result = self.shadow.observe(VALHALLA, GAME_STATE, FlagRead(VALHALLA, bytes(0x400), (MAIN, COPY_B)))
        self.assertEqual(result.rooted.address, MAIN)

    def test_changing_relay_bytes_logged_once(self) -> None:
        for byte in (35, 36, 37):
            flags = bytearray(0x400)
            flags[byte] = 1
            self.shadow.observe(VALHALLA, GAME_STATE, FlagRead(VALHALLA, bytes(flags), (MAIN,)))
        self.assertEqual(len(self.records), 1)
        self.assertEqual(self.shadow.counts, {"differs": 3})

    def test_logs_each_outcome_once(self) -> None:
        scan = FlagRead(VALHALLA, bytes(0x400), (MAIN,))
        for _ in range(5):
            self.shadow.observe(VALHALLA, GAME_STATE, scan)
        self.assertEqual(len(self.records), 1)
        self.assertEqual(self.shadow.counts, {"match": 5})
        self.shadow.reset()
        self.shadow.observe(VALHALLA, GAME_STATE, scan)
        self.assertEqual(len(self.records), 2)
        self.assertEqual(self.records[0]["rooted"], f"0x{MAIN:08X}")
        self.assertEqual(self.records[0]["record"], f"0x{WORLD_TABLE:08X}")


class TestShadowInClient(unittest.IsolatedAsyncioTestCase):
    """Shadow on in the real poll loop: what is sent must be the same as with the shadow off."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        logging.getLogger("Client").setLevel(logging.CRITICAL)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def context(self, memory: FakeMemory, shadow: bool = True, name: str = "log"):
        ctx = make_context(memory, os.path.join(self.tmp.name, f"{name}.jsonl"))
        ctx.selector_shadow.enabled = shadow
        return ctx

    def shadow_records(self, ctx) -> list[dict]:
        if not os.path.exists(ctx.learning.log_path):
            return []
        with open(ctx.learning.log_path, encoding="utf-8") as f:
            return [r for r in map(json.loads, f) if r.get("type") == "selector_shadow"]

    async def poll(self, ctx, times: int = 1) -> None:
        for _ in range(times):
            await ctx.poll_once()

    async def test_off_by_default(self) -> None:
        memory = FakeMemory()
        memory.place_block(MAIN, VALHALLA)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(VALHALLA, MAIN)])
        ctx = make_context(memory, os.path.join(self.tmp.name, "default.jsonl"))
        self.assertFalse(ctx.selector_shadow.enabled)
        await self.poll(ctx, 3)
        self.assertFalse(any(WORLD_TABLE <= a < WORLD_TABLE + 0x1000 for a, _ in memory.reads))
        self.assertEqual(self.shadow_records(ctx), [])

    async def test_no_learning_writes_no_records(self) -> None:
        memory = FakeMemory()
        memory.place_block(MAIN, VALHALLA)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(VALHALLA, MAIN)])
        ctx = self.context(memory)
        ctx.learning.enabled = False
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")
        self.assertFalse(os.path.exists(ctx.learning.log_path))

    async def test_stale_copy_logged_but_checks_unchanged(self) -> None:
        """A valid copy of another save holds a flag the rooted block lacks: OR still sends it (E26 unchanged), the
        shadow reports the location as "only in OR"."""
        sent = {}
        for shadow in (False, True):
            memory = FakeMemory()
            memory.place_block(MAIN, VALHALLA)
            memory.place_block(COPY_C, VALHALLA)
            memory.set_flag(COPY_C, VALHALLA_BYTE)  # stale copy
            memory.set_ingame(VALHALLA, item_percentage=1)
            memory.set_world_table([(VALHALLA, MAIN)])
            ctx = self.context(memory, shadow, name=f"stale{shadow}")
            await self.poll(ctx, 4)
            sent[shadow] = location_checks(ctx)
            if shadow:
                self.assertEqual(ctx.selector_shadow.last.outcome, "differs")
                self.assertEqual(ctx.selector_shadow.last.only_or, (VALHALLA_LOCATION,))
                records = self.shadow_records(ctx)
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]["only_or"], [VALHALLA_LOCATION])
                self.assertEqual(records[0]["scan_blocks"], [f"0x{MAIN:08X}", f"0x{COPY_C:08X}"])
            self.assertEqual(memory.writes, [])
        self.assertEqual(sent[False], [BASE_ID + VALHALLA_LOCATION])
        self.assertEqual(sent[True], sent[False])

    async def test_pickup_in_rooted_block_matches(self) -> None:
        memory = FakeMemory()
        memory.place_block(MAIN, VALHALLA)
        memory.place_block(COPY_B, VALHALLA)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(VALHALLA, MAIN)])
        ctx = self.context(memory)
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")
        memory.set_flag(MAIN, VALHALLA_BYTE)  # T14: the pickup appears in the rooted block first
        memory.set_item_percentage(1)
        await self.poll(ctx, 3)
        self.assertEqual(location_checks(ctx), [BASE_ID + VALHALLA_LOCATION])
        # copy B still lags behind, but the OR equals the rooted block, which is what the shadow compares
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")
        self.assertEqual(ctx.selector_shadow.last.rooted.address, MAIN)

    async def test_block_relocation(self) -> None:
        memory = FakeMemory()
        memory.place_block(MAIN, VALHALLA)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(VALHALLA, MAIN)])
        ctx = self.context(memory)
        await self.poll(ctx, 2)
        moved = memory.move_block(MAIN, 0x80B20000, VALHALLA)
        memory.set_world_table([(VALHALLA, moved)])
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")
        self.assertEqual(ctx.selector_shadow.last.rooted.address, moved)

    async def test_game_state_relocation_after_load(self) -> None:
        memory = FakeMemory()
        memory.place_block(MAIN, VALHALLA)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(VALHALLA, MAIN)])
        ctx = self.context(memory)
        await self.poll(ctx, 2)
        save = memory.save()
        memory.set_menu()
        await self.poll(ctx)
        memory.free_block(MAIN)
        new_block = memory.place_block(0x80B40000, VALHALLA)
        memory.load(save, VALHALLA)  # GameState moves to GAME_STATE_AFTER_LOAD
        memory.set_world_table([(VALHALLA, new_block)], game_state=GAME_STATE_AFTER_LOAD,
                               table=WORLD_TABLE_AFTER_LOAD)
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")
        self.assertEqual(ctx.selector_shadow.last.rooted.record, WORLD_TABLE_AFTER_LOAD)
        self.assertEqual(ctx.selector_shadow.last.rooted.address, new_block)

    async def test_world_change(self) -> None:
        memory = FakeMemory()
        memory.place_block(MAIN, VALHALLA)
        memory.place_block(NORION_MAIN, NORION)
        memory.place_block(0x8119B540, NORION)  # second Norion copy (T14 Q)
        memory.set_ingame(VALHALLA)
        memory.set_world_table([(NORION, NORION_MAIN), (VALHALLA, MAIN)])
        ctx = self.context(memory)
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.rooted.address, MAIN)
        memory.set_world(NORION)
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")
        self.assertEqual(ctx.selector_shadow.last.rooted.address, NORION_MAIN)
        worlds = [r["world_id"] for r in self.shadow_records(ctx)]
        self.assertEqual(worlds, [f"0x{VALHALLA:016X}", f"0x{NORION:016X}"])

    async def test_cold_boot_falls_back_and_still_sends(self) -> None:
        memory = FakeMemory()
        block = memory.place_block(NORION_MAIN, NORION)
        memory.set_ingame(NORION, item_percentage=1)  # world table not set up yet: count 0, pointer 0
        ctx = self.context(memory)
        await self.poll(ctx, 2)
        self.assertEqual(ctx.selector_shadow.last.outcome, "fallback")
        memory.set_flag(block, NORION_BYTE)
        memory.set_item_percentage(2)
        await self.poll(ctx, 3)
        self.assertEqual(location_checks(ctx), [BASE_ID + NORION_LOCATION])
        self.assertEqual(ctx.selector_shadow.last.rooted.reason, flag_selector.BAD_TABLE)
        memory.set_world_table([(NORION, block)])  # table filled in later
        await self.poll(ctx)
        self.assertEqual(ctx.selector_shadow.last.outcome, "match")

    async def test_unreadable_table_does_not_drop_the_poll(self) -> None:
        memory = FakeMemory()
        block = memory.place_block(NORION_MAIN, NORION)
        memory.set_ingame(NORION, item_percentage=1)
        memory.set_world_table([(NORION, block)])
        memory.poke_u32(GAME_STATE + 0x20, 0x7F000000)  # pointer outside MEM1/MEM2
        ctx = self.context(memory)
        memory.set_flag(block, NORION_BYTE)
        await self.poll(ctx, 3)
        self.assertEqual(location_checks(ctx), [BASE_ID + NORION_LOCATION])
        self.assertTrue(ctx._was_ingame)
        self.assertEqual(ctx.selector_shadow.last.outcome, "fallback")


if __name__ == "__main__":
    unittest.main()
