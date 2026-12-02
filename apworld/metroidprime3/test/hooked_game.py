"""Fake game with the real DeathLink hook for the client tests (T57).

The checked-in bytes of both regions run in the interpreter of T56 on top of the fake client memory. The rest of the
game is a model of what T53 to T56b measured: which states run the hook, the frame counter, the death sequence, Continue and
savestates. The server is simulated. Nothing here says how the real game behaves.
"""

from __future__ import annotations

import asyncio
import logging
import os
import struct
import tempfile
import unittest
from unittest.mock import patch

from CommonClient import process_server_cmd

from ..client import context, game
from ..client.memory import MEM1_SIZE, MEM1_START
from ..items import BASE_ID
from ..location_flags import LOCATION_FLAGS
from ..patcher import deathlink_hook as hook
from ..patcher.seed_id import make_seed_id
from .fake_memory import CPLAYER, PLAYER_STATE, FakeMemory
from .ppc_interpreter import MASK, Cpu

TEST_SEED = "T57TestSeed"
NORION, VALHALLA, PHAAZE = 0x6FB8EF2A9523C343, 0xC133F919C108BDF9, 0x4B07619AB6125B33
SKIP, CAMERA_A, CAMERA_B, CAMERA = 0x80720000, 0x80721000, 0x80722000, 0x80723000
STACK, CALLER_FRAME = 0x80698000, 0x806980A0
FRAME_TICKS = 60_750_000 // 60
POLL_FRAMES = 30
STANDING, MORPH_BALL = 211, 151  # positive timer values of the death sequence (T55, T56b)


class HookMemory(FakeMemory):
    """``FakeMemory`` that also serves as the interpreter's memory."""

    def __init__(self, game_id: bytes) -> None:
        super().__init__(game_id)
        self.fail_write: int | None = None  # number of client writes that still succeed
        self.before_write = None
        self.before_read = None

    def _read(self, address: int, size: int) -> bytes:
        if self.before_read is not None:
            self.before_read(address, size)
        return super()._read(address, size)

    def _write(self, address: int, data: bytes) -> None:
        if self.before_write is not None:
            self.before_write(address, data)
        if self.fail_write is not None:
            if self.fail_write == 0:
                raise RuntimeError("write failed")
            self.fail_write -= 1
        super()._write(address, data)

    def mailbox_writes(self) -> list[tuple[int, int]]:
        return [(address - hook.MAILBOX_ADDRESS, struct.unpack(">I", data)[0]) for address, data in self.writes
                if hook.FREE_START <= address < hook.FREE_END]


class CpuMemory:
    """The interpreter's view: the same bytes, but not counted as client accesses."""

    def __init__(self, memory: HookMemory) -> None:
        self.mem1 = memory.mem1

    def read(self, address: int, length: int) -> bytes:
        offset = address - MEM1_START
        assert 0 <= offset <= MEM1_SIZE - length and address % length == 0, hex(address)
        return bytes(self.mem1[offset:offset + length])

    def read_u32(self, address: int) -> int:
        return struct.unpack(">I", self.read(address, 4))[0]

    def write(self, address: int, data: bytes) -> None:
        offset = address - MEM1_START
        assert 0 <= offset <= MEM1_SIZE - len(data), hex(address)
        self.mem1[offset:offset + len(data)] = data


class HookedGame:
    def __init__(self, game_id: bytes, with_hook: bool = True) -> None:
        self.memory = memory = HookMemory(game_id)
        self.region = hook.region_for_game_id(game_id.decode())
        memory.set_seed_id(make_seed_id(TEST_SEED, 1))
        memory.poke(self.region.call_site - 12, self.region.call_site_context)
        if with_hook:
            self.install()
        self.cpu = Cpu(CpuMemory(memory))
        self.cpu.native = {self.region.original_routine: lambda cpu: None, self.region.damage_wrapper: self._wrapper}
        self.mode = "play"
        self.hits = 0
        self.cause: str | None = None  # of the last death
        self.lethal = True
        self.delayed_death: int | None = None
        self.death_frames = STANDING
        self.hook_runs = True
        self.late_timer = 0  # frames with the alive bit clear and timer 0 (T53: corruption)
        self.set_play()
        self.frame = 1000

    def install(self) -> None:
        for address, data in hook.patches(self.region):
            self.memory.poke(address, data)

    # --- fields --------------------------------------------------------------------------------------------------

    def u32(self, address: int, value: int) -> None:
        self.memory.poke_u32(address, value & MASK)

    def get(self, address: int) -> int:
        return struct.unpack(">I", self.memory.peek(address, 4))[0]

    @property
    def sm(self) -> int:
        return self.region.state_manager

    @property
    def frame(self) -> int:
        return self.get(self.sm + 0x29C)

    @frame.setter
    def frame(self, value: int) -> None:
        self.u32(self.sm + 0x29C, value)

    @property
    def alive(self) -> bool:
        return bool(self.memory.peek(PLAYER_STATE, 1)[0] & 0x80)

    @alive.setter
    def alive(self, value: bool) -> None:
        self.memory.poke(PLAYER_STATE, b"\x86" if value else b"\x06")

    @property
    def timer(self) -> float:
        return struct.unpack(">f", self.memory.peek(CPLAYER + 0x3530, 4))[0]

    @timer.setter
    def timer(self, value: float) -> None:
        self.memory.poke(CPLAYER + 0x3530, struct.pack(">f", value))

    @property
    def energy(self) -> float:
        return struct.unpack(">f", self.memory.peek(PLAYER_STATE + 0x0C, 4))[0]

    @energy.setter
    def energy(self, value: float) -> None:
        self.memory.poke(PLAYER_STATE + 0x0C, struct.pack(">f", value))

    def mailbox(self, offset: int) -> int:
        return self.get(hook.MAILBOX_ADDRESS + offset)

    def set_mailbox(self, offset: int, value: int) -> None:
        self.u32(hook.MAILBOX_ADDRESS + offset, value)

    @property
    def request_id(self) -> int:
        return self.mailbox(hook.OFF_REQUEST_ID)

    @property
    def outcome(self) -> tuple[int, int]:
        return self.mailbox(hook.OFF_LAST_ID), self.mailbox(hook.OFF_RESULT)

    # --- states --------------------------------------------------------------------------------------------------

    def set_gates(self) -> None:
        self.u32(self.sm + 0x38, CAMERA_A)
        self.u32(CAMERA_A + 0x34, CAMERA_B)
        self.u32(CAMERA_B + 0x30, CAMERA)
        self.u32(CAMERA + 0x38, 0)
        self.u32(self.region.skip_pointer, SKIP)
        self.memory.poke(SKIP + 0x12C, b"\0")
        self.memory.poke(CPLAYER + 0x34EC, b"\x20")
        for offset, value in ((0x2B4, 0), (0x2B8, 6), (0x354, 0)):
            self.u32(self.sm + offset, value)

    def set_play(self, world: int = NORION) -> None:
        self.mode = "play"
        self.memory.set_ingame(world, item_percentage=1)
        self.set_gates()
        self.u32(CPLAYER + 4, 4)
        self.u32(CPLAYER + 8, 0x00010000)
        self.u32(CPLAYER + 0x35A0, PLAYER_STATE)
        self.alive, self.timer, self.energy = True, 0.0, 94.0
        self.u32(PLAYER_STATE + 0x94C, 0)

    def set_mode(self, mode: str) -> None:
        """play, pause, scan, cutscene, cockpit, skip, loading, title"""
        self.set_gates()
        self.mode = mode
        if mode == "pause":
            self.u32(self.sm + 0x354, 1)
        elif mode == "scan":
            self.u32(self.sm + 0x2B4, 1)
        elif mode == "cutscene":
            self.u32(CAMERA + 0x38, 0x20000000)
        elif mode == "cockpit":
            self.memory.poke(CPLAYER + 0x34EC, b"\xDF")
        elif mode == "skip":
            self.u32(CAMERA + 0x38, 0x20000000)
            self.memory.poke(SKIP + 0x12C, b"\x20")
        elif mode == "loading":
            self.memory.set_menu()
            self.u32(self.sm + 0x2B8, 3)
            self.frame = 0
        elif mode == "title":
            self.memory.set_menu()
            self.memory.set_world(game.FRONTEND_WORLD_ID)

    def kill(self) -> None:
        """A native death: the alive bit is cleared, the sequence runs from the next frame on."""
        if self.alive:
            self.cause = "native"
        self.alive = False

    def continue_game(self, save: bytes | None = None, world: int = NORION, frames: int = 60) -> None:
        """Continue after Game Over: loading, then the save. The addresses can stay the same (T55, NTSC-U)."""
        if save is not None:
            self.memory.poke(game.slot_address(PLAYER_STATE, 0), save)
        self.set_play(world)
        self.frame = 0
        self.run(frames)

    def savestate(self) -> tuple:
        return bytes(self.memory.mem1), self.mode, self.cpu.time_base, self.cause, self.delayed_death

    def load_savestate(self, state: tuple) -> None:
        self.memory.mem1[:] = state[0]
        self.mode, self.cpu.time_base, self.cause, self.delayed_death = state[1:]

    def reset(self) -> None:
        """Emulator reset: the section is loaded from the disc again."""
        self.install()
        self.set_mode("title")
        self.frame = 5

    # --- time ----------------------------------------------------------------------------------------------------

    def _wrapper(self, cpu: Cpu) -> None:
        self.hits += 1
        if self.lethal:
            self.cause = "remote"
            self.energy = 0.0
            self.alive = False

    def _hook(self, tick_return: int) -> None:
        cpu = self.cpu
        self.u32(STACK, CALLER_FRAME)
        self.u32(CALLER_FRAME + 4, tick_return)
        cpu.gpr = [0] * 32
        cpu.gpr[1], cpu.gpr[30], cpu.gpr[31] = STACK, CPLAYER, self.sm
        return_address = self.region.call_site + 4
        cpu.call(hook.CODE_ADDRESS, return_address)

    @property
    def hooked(self) -> bool:
        call = hook.branch_link(self.region.call_site, hook.CODE_ADDRESS)
        return self.hook_runs and self.memory.peek(self.region.call_site, 4) == call

    def run(self, frames: int = POLL_FRAMES) -> None:
        for _ in range(frames):
            if self.mode == "stopped":  # the emulator itself is paused
                continue
            self.cpu.time_base += FRAME_TICKS
            if self.mode in ("pause", "loading"):
                continue
            if self.mode in ("play", "cutscene", "cockpit"):
                if self.delayed_death is not None:
                    self.delayed_death -= 1
                    if self.delayed_death <= 0:
                        self.delayed_death = None
                        self.kill()
                dying = not self.alive
                if dying and self.late_timer > 0:
                    self.late_timer -= 1
                elif dying:
                    self.timer += 1 / 60
                if self.hooked:
                    self._hook(self.region.tick_return + (0x1234 if dying else 0))
                if dying and self.timer > self.death_frames / 60 + 0.001:
                    self.memory.set_menu()
                    self.mode = "gameover"
                    continue
            if self.mode != "gameover":
                self.frame += 1


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class LogList(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class DeathLinkCase(unittest.IsolatedAsyncioTestCase):
    """One MP3 client with a simulated server and a hooked game."""

    game_id = b"RM3P01"
    context_module = context  # replaced by the mutation test
    death_link: object = True

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = LogList()
        logger = logging.getLogger("Client")
        previous = logger.level, logger.propagate
        logger.addHandler(self.log)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        self.addCleanup(lambda: (logger.removeHandler(self.log), logger.setLevel(previous[0]),
                                 setattr(logger, "propagate", previous[1])))
        self.clock = Clock()
        self.game = HookedGame(self.game_id)
        self.sent: list[dict] = []
        self.times = 1.0

    async def asyncSetUp(self) -> None:
        self.ctx = self.make_context()

    async def asyncTearDown(self) -> None:
        self.ctx.keep_alive_task.cancel()
        await asyncio.sleep(0)

    # --- client and server ----------------------------------------------------------------------------------------

    def make_context(self):
        case = self

        class Context(self.context_module.MP3Context):
            online = True
            fail_send = False

            @property
            def server_connected(self) -> bool:  # type: ignore[override]
                return self.online and self.slot is not None

            async def send_msgs(self, msgs) -> None:  # type: ignore[override]
                if self.fail_send:
                    raise ConnectionResetError("closed")
                case.sent.extend(msgs)

            async def update_death_link(self, death_link: bool) -> None:
                before = set(self.tags)
                await super().update_death_link(death_link)
                if before != self.tags:
                    await self.send_msgs([{"cmd": "ConnectUpdate", "tags": set(self.tags)}])

        ctx = Context(None, None, memory=self.game.memory, learning=False,
                      learning_log=os.path.join(self.tmp.name, "learning.jsonl"))
        ctx.deathlink.clock = self.clock
        ctx.giver.clock = self.clock
        ctx.finder.read_flags = lambda world: None  # location checks are not part of these tests, scans are slow
        return ctx

    async def connect(self, ctx=None, seed: str = TEST_SEED, slot: int = 1, status: int | None = 5, **slot_data):
        ctx = ctx or self.ctx
        ctx.online = True
        ctx.server_seed_name = seed
        ctx.auth = "Samus"
        data = {"slot_data_version": 1, "death_link": self.death_link, **slot_data}
        if data["death_link"] is KeyError:
            del data["death_link"]
        with patch("CommonClient.Utils.persistent_store"):
            await process_server_cmd(ctx, {
                "cmd": "Connected", "team": 0, "slot": slot, "slot_info": {},
                "players": [(0, 1, "Samus", "Samus"), (0, 2, "Finder", "Finder"), (0, 3, "Link", "Link")],
                "missing_locations": [BASE_ID + i for i in LOCATION_FLAGS], "checked_locations": [],
                "slot_data": data})
        await asyncio.sleep(0)
        if status is not None:
            await process_server_cmd(ctx, {"cmd": "Retrieved", "keys": {ctx._client_status_key: status}})

    def disconnect(self, ctx=None) -> None:
        ctx = ctx or self.ctx
        ctx.online = False
        ctx.reset_server_state()

    async def event(self, source: str = "Finder", time: float | None = None, **data) -> float:
        if time is None:
            self.times += 1
            time = self.times
        await process_server_cmd(self.ctx, {"cmd": "Bounced", "tags": ["DeathLink"],
                                            "data": {"time": time, "source": source, **data}})
        return time

    async def poll(self, times: int = 1, frames: int = POLL_FRAMES) -> None:
        for _ in range(times):
            self.game.run(frames)
            self.clock.t += max(frames / 60, 0.5) if frames else 0.5
            await self.ctx.poll_once()

    async def start(self) -> None:
        """Connected, verified and armed."""
        await self.connect()
        await self.poll(3)
        self.assertTrue(self.ctx.deathlink.ready)
        self.assertTrue(self.ctx.deathlink.armed)
        self.assertIn("DeathLink", self.ctx.tags)
        self.log.lines.clear()

    async def over(self, polls: int = 8) -> None:
        """Polls until the death sequence is over and the player is gone."""
        await self.poll(polls)
        self.assertEqual(self.game.mode, "gameover")

    async def revive(self, save: bytes | None = None) -> None:
        self.game.continue_game(save)
        await self.poll(3)
        self.assertTrue(self.ctx.deathlink.armed)

    # --- results --------------------------------------------------------------------------------------------------

    @property
    def deaths(self) -> list[dict]:
        return [msg for msg in self.sent if msg["cmd"] == "Bounce"]

    def lines(self, text: str) -> list[str]:
        return [line for line in self.log.lines if text in line]

    def assert_untouched(self) -> None:
        self.assertEqual(self.game.memory.mailbox_writes(), [])
        self.assertEqual(self.game.hits, 0)

    def assert_quiet(self) -> None:
        """No request in the game."""
        self.assertEqual(self.game.request_id, 0)
        self.assertEqual(self.game.mailbox(hook.OFF_REQUEST_CHECK), 0)

