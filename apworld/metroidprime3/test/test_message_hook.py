"""In-game message hook: code, gates, mailbox and installation (T63, docs/AP_INGAME_MESSAGES_T63.md).

The checked-in bytes run in the interpreter of T56 against a hand-built game state; ``DisplayHudMemo`` and the replaced
routine are recorded instead of run. No game files are needed. The last tests also check real executables if
``MP3_PAL_EXTRACTED`` / ``MP3_NTSC_EXTRACTED`` point to extracted discs, and real game memory if ``MP3_T63_MEM1`` points
to a folder with MEM1 dumps (``RM3P01_*.bin`` / ``RM3E01_*.bin``, 24 MiB each, taken from savestates).
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from .. import open_patch
from ..patcher import build, cli, deathlink_hook, deflicker_pal, message_hook, patch_data, seed_id
from ..patcher.message_hook import (CODE_ADDRESS, CODE_END, CODE_START, DATA_END, DATA_START, LEASE_FRAMES, MAILBOX,
                                    MAILBOX_ADDRESS, MAILBOX_MAGIC, MAX_CHARS, REGIONS, RESULT_EXPIRED, RESULT_NONE,
                                    RESULT_SHOWN, TEXT_ADDRESS, TEXT_SIZE)
from .ppc_interpreter import MASK, NONVOLATILE_GPRS, VOLATILE_GPRS, BadAccess, Cpu, Memory, branch_target, written_gprs

EXAMPLE = Path(build.__file__).with_name("example_patch.json")

STACK = 0x80698000
FRAME_SIZE = 0x110
PLAYER, HUD, WINDOW, PANE, SKIP = 0x80B7E1A0, 0x80ECEC00, 0x80F16000, 0x80F16B60, 0x80A10000
CAMERA_A, CAMERA_B, CAMERA = 0x80A20000, 0x80A21000, 0x80A22000
SCALE_1_2 = 0x3F99999A
DEATHLINK_RANGE = (deathlink_hook.FREE_START, deathlink_hook.FREE_END)


def f32(value: float) -> int:
    return struct.unpack(">I", struct.pack(">f", value))[0]


def words(data: bytes) -> tuple[int, ...]:
    return struct.unpack(f">{len(data) // 4}I", data)


class Game:
    """A frame of free play at the call site. ``frame()`` runs the player tick's call once."""

    def __init__(self, region: message_hook.HookRegion, memory: Memory | None = None) -> None:
        self.region = region
        self.memory = memory = memory or Memory()
        memory.poke(CODE_ADDRESS, region.code)
        memory.poke(DATA_START, bytes(DATA_END - DATA_START))
        memory.poke(MAILBOX_ADDRESS, MAILBOX)
        memory.poke(STACK - 0x200, bytes(0x200))
        memory.poke(STACK + 4, bytes(4))  # the LR word of the caller's frame
        self.sm = sm = region.state_manager
        if not getattr(memory, "real", False):
            memory.poke(HUD, bytes(0x620))
            for address, value in (
                (region.samus_hud_pointer, HUD), (HUD + 0x228, WINDOW), (HUD + 0x22C, PANE),
                (HUD + 0x460, 0x8067B544), (HUD + 0x464, 0), (HUD + 0x468, 0),
                (sm + 0x38, CAMERA_A), (CAMERA_A + 0x34, CAMERA_B), (CAMERA_B + 0x30, CAMERA),
                (CAMERA + 0x38, 0xDFFFFFFF), (sm + 0x2B4, 0), (sm + 0x2B8, 6), (sm + 0x354, 0),
                (region.skip_pointer, SKIP), (SKIP + 0x12C, 0xDF000000), (sm + 0x29C, 1000),
            ):
                self.u32(address, value)
        self.cpu = Cpu(memory)
        self.cpu.native = {region.original_routine: self._original, region.display_hud_memo: self._display}
        self.original_calls: list[tuple] = []
        self.shown: list[SimpleNamespace] = []
        self.r30, self.r31 = PLAYER, sm
        self.memory.writes.clear()

    def u32(self, address: int, value: int) -> None:
        self.memory.poke_u32(address, value)

    @property
    def hud(self) -> int:
        return self.memory.read_u32(self.region.samus_hud_pointer)

    def mailbox(self, offset: int) -> int:
        return self.memory.read_u32(MAILBOX_ADDRESS + offset)

    @property
    def frame_counter(self) -> int:
        return self.memory.read_u32(self.sm + 0x29C)

    @frame_counter.setter
    def frame_counter(self, value: int) -> None:
        self.u32(self.sm + 0x29C, value & MASK)

    @property
    def outcome(self) -> tuple[int, int]:
        return self.mailbox(message_hook.OFF_LAST_ID), self.mailbox(message_hook.OFF_RESULT)

    @property
    def gate_fail(self) -> int:
        return self.mailbox(message_hook.OFF_GATE_FAIL)

    def text(self, text: str | bytes) -> None:
        data = text if isinstance(text, bytes) else text.encode("utf-16-be")
        self.memory.poke(TEXT_ADDRESS, data.ljust(TEXT_SIZE, b"\0")[:TEXT_SIZE])

    def request(self, identifier: int, text: str | bytes | None = "Received Missile from Finder",
                duration: float | int = 4.0, issue_frame: int | None = None) -> None:
        if text is not None:
            self.text(text)
        self.u32(MAILBOX_ADDRESS + message_hook.OFF_DURATION, f32(duration) if isinstance(duration, float) else duration)
        self.u32(MAILBOX_ADDRESS + message_hook.OFF_ISSUE_FRAME,
                 self.frame_counter if issue_frame is None else issue_frame)
        self.u32(MAILBOX_ADDRESS + message_hook.OFF_REQUEST_CHECK, identifier ^ MAILBOX_MAGIC)
        self.u32(MAILBOX_ADDRESS + message_hook.OFF_REQUEST_ID, identifier)

    def _clobber(self, cpu: Cpu) -> None:
        for register in VOLATILE_GPRS:
            cpu.gpr[register] = 0xDEAD0000 + register
        cpu.ctr = 0xDEADC7C7

    def _original(self, cpu: Cpu) -> None:
        assert cpu.gpr[1] % 16 == 0
        self.original_calls.append((*cpu.gpr[3:11], cpu.gpr[1], cpu.fpr[1]))
        self.u32(cpu.gpr[1] + 4, 0x11111111)  # a callee may use the LR word of the hook's frame
        self._clobber(cpu)

    def _display(self, cpu: Cpu) -> None:
        assert cpu.gpr[1] % 16 == 0
        frame = range(cpu.gpr[1] + 8, STACK)
        assert cpu.gpr[3] in frame and cpu.gpr[4] in frame
        data, rep, length = (cpu.memory.read_u32(cpu.gpr[3] + offset) for offset in (0, 4, 8))
        info = cpu.gpr[4]
        read = cpu.memory.read_u32
        self.shown.append(SimpleNamespace(
            data=data, rep=rep, length=length,
            text=b"".join(cpu.memory.read(data + 2 * i, 2) for i in range(length)).decode("utf-16-be"),
            terminated=cpu.memory.read(data + 2 * length, 2) == b"\0\0",
            time=read(info), type=read(info + 4), clear=read(info + 0x0C), reveal=read(info + 0x10),
            scale=read(info + 0x14), flag_e0=read(info + 0xE0),
            outcome=self.outcome, frame=self.frame_counter,
        ))
        # what the game does with a type 0 memo (T63 static check)
        hud = self.hud
        self.u32(hud + self.region.memo_timer_offset, read(info))
        for offset in (0, 4, 8):
            self.u32(hud + 0x460 + offset, read(cpu.gpr[3] + offset))
        self.u32(cpu.gpr[1] + 4, 0x22222222)
        self._clobber(cpu)

    def call(self) -> None:
        cpu = self.cpu
        before = [0x50000000 + register for register in range(32)]
        before[1], before[30], before[31] = STACK, self.r30, self.r31
        cpu.gpr = list(before)
        cpu.gpr[3], cpu.gpr[4] = self.r30, self.r31
        cpu.fpr[1] = 0x3C888889
        cpu.cr = 0x12345678
        count = len(self.original_calls)
        return_address = self.region.call_site + 4
        cpu.call(CODE_ADDRESS, return_address)
        assert len(self.original_calls) == count + 1  # exactly once, also when a text is shown
        original = self.original_calls[-1]
        assert original[:2] == (self.r30, self.r31) and original[2:8] == tuple(before[5:11])
        assert original[-1] == 0x3C888889  # f1 = dt unchanged
        for register in NONVOLATILE_GPRS:
            assert cpu.gpr[register] == before[register], f"r{register}"
        assert cpu.lr == return_address
        assert cpu.cr & 0x00FFFFFF == 0x12345678 & 0x00FFFFFF  # only CR0 and CR1 may change

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.call()
            self.frame_counter += 1
            hud = self.memory.read_u32(self.region.samus_hud_pointer)
            timer = hud + self.region.memo_timer_offset if hud and hud % 4 == 0 and not getattr(self.memory, "real", False) else None
            if timer is not None and timer in self.memory.bytes and self.memory.read_u32(timer):
                left = struct.unpack(">f", self.memory.read(timer, 4))[0] - 1 / 60
                self.u32(timer, 0 if left <= 0 else f32(left))
                if left <= 0:
                    self.u32(hud + 0x460, 0x8067B544)  # L"" (the game resets the reference)


@pytest.fixture(params=REGIONS, ids=lambda region: region.game_id)
def region(request) -> message_hook.HookRegion:
    return request.param


@pytest.fixture
def game(region) -> Game:
    return Game(region)


# --- Bytes ------------------------------------------------------------------------------------------------------------


def test_layout(region):
    changes = message_hook.patches(region)
    assert len(region.code) == CODE_END - CODE_START == 0x200 and CODE_ADDRESS == CODE_START
    assert DATA_START <= MAILBOX_ADDRESS and TEXT_ADDRESS == MAILBOX_ADDRESS + 0x40  # relied on by the code
    assert TEXT_ADDRESS + TEXT_SIZE <= DATA_END and TEXT_SIZE == 0x100 and MAX_CHARS == 127
    assert MAILBOX_ADDRESS % 32 == TEXT_ADDRESS % 32 == 0
    ranges = sorted((address, address + len(data)) for address, data in changes)
    assert all(end <= start for (_, end), (start, _) in zip(ranges, ranges[1:]))
    # Not in the DeathLink hook's run, not in PrimeHack 1.0.9's own .init patches (docs/AP_DEATHLINK_T56.md).
    for start, end in (DEATHLINK_RANGE, (0x80004290, 0x800042A4), (0x80004380, 0x800043A0), (0x80005880, 0x800058A8),
                       (deathlink_hook.region_for_game_id(region.game_id).call_site,
                        deathlink_hook.region_for_game_id(region.game_id).call_site + 4)):
        assert all(stop <= start or end <= begin for begin, stop in ranges)
    assert region.call_site == deathlink_hook.region_for_game_id(region.game_id).call_site + 16


def test_call_site_branch(region):
    original = words(region.call_site_context)[3]
    assert branch_target(original, region.call_site) == region.original_routine and original & 1
    (new,) = words(message_hook.branch_link(region.call_site, CODE_ADDRESS))
    assert branch_target(new, region.call_site) == CODE_ADDRESS and new & 3 == 1
    assert new == {"RM3P01": 0x4BEB4549, "RM3E01": 0x4BEB503D}[region.game_id]  # T63 static check
    # the DeathLink hook's check covers this call as its last word
    assert deathlink_hook.region_for_game_id(region.game_id).call_site_context[16:] == region.call_site_context[:16]


def test_branch_targets_in_the_code(region):
    external = []
    for index, word in enumerate(words(region.code)):
        address = CODE_ADDRESS + 4 * index
        target = branch_target(word, address)
        if target is None:
            continue
        assert word & 2 == 0
        if CODE_START <= target < CODE_END:
            continue
        assert word >> 26 == 18 and word & 1
        external.append(target)
    assert external == [region.original_routine, region.display_hud_memo]


def test_code_only_writes_volatile_registers(region):
    for index, word in enumerate(words(region.code)):
        for register in written_gprs(word):
            assert register in VOLATILE_GPRS or register == 1, f"{word:#010x} at +{4 * index:#x}"
        assert word >> 26 not in range(48, 64), "floating point"
        assert word >> 26 not in (4, 46, 47, 17, 3), "paired single, lmw/stmw, sc or trap"
    stack = [word for word in words(region.code) if written_gprs(word)[-1:] == [1]]
    assert stack == [0x94210000 | -FRAME_SIZE & 0xFFFF, 0x38210000 | FRAME_SIZE]


def test_regions_differ_only_in_addresses():
    pal, ntsc = (words(region.code) for region in REGIONS)
    differences = [(left, right) for left, right in zip(pal, ntsc) if left != right]
    for left, right in differences:
        assert left >> 26 == right >> 26 and left >> 26 in (15, 18, 24, 32)
    # the memo timer is the only field offset that differs (PAL +4)
    timer = [(left, right) for left, right in differences if left >> 26 == 32 and left & 0xFFFF == 0x264]
    assert timer == [(0x80030264, 0x80030260)]


def test_mailbox():
    assert words(MAILBOX) == (0x4D33544D, 0x00010040, *[0] * 14)
    assert message_hook.LEASE_FRAMES == 300


# --- Showing a text ---------------------------------------------------------------------------------------------------


def test_no_request(game):
    game.frame(5)
    assert not game.shown and game.outcome == (0, RESULT_NONE)
    assert game.memory.writes == [] or all(STACK - FRAME_SIZE <= address < STACK + 8
                                           for address, _ in game.memory.writes)


def test_shows_once(game):
    game.request(0x1234)
    game.frame()
    (shown,) = game.shown
    assert shown.text == "Received Missile from Finder" and shown.terminated
    assert (shown.data, shown.rep, shown.length) == (TEXT_ADDRESS, 0, 28)
    assert (shown.time, shown.type, shown.clear, shown.reveal, shown.scale, shown.flag_e0) == (
        f32(4.0), 0, 1, 1, SCALE_1_2, 0)
    assert shown.outcome == (0x1234, RESULT_SHOWN)  # consumed before the call
    assert game.mailbox(message_hook.OFF_SHOWN_FRAME) == 1000
    game.frame(400)
    assert len(game.shown) == 1  # the same ID never again


def test_writes_only_its_frame_its_line_and_the_last_text_unit(game):
    game.request(7)
    game.memory.writes.clear()
    game.frame()
    for address, data in game.memory.writes:
        in_frame = STACK - FRAME_SIZE <= address and address + len(data) <= STACK + 8
        in_line = MAILBOX_ADDRESS + 8 <= address and address + len(data) <= MAILBOX_ADDRESS + 0x20
        last_unit = address == TEXT_ADDRESS + TEXT_SIZE - 2
        native = address in (game.hud + game.region.memo_timer_offset, game.hud + 0x460, game.hud + 0x464,
                             game.hud + 0x468)
        assert in_frame or in_line or last_unit or native, hex(address)


def test_next_request_waits_for_the_memo(game):
    game.request(1, duration=2.0)
    game.frame()
    game.request(2, "Second")
    game.frame(60)
    assert len(game.shown) == 1 and game.gate_fail == message_hook.GATE_MEMO
    game.frame(70)
    assert [shown.text for shown in game.shown] == ["Received Missile from Finder", "Second"]
    assert game.shown[1].frame - game.shown[0].frame == 121  # 2 s at 60 frames, then the next frame


@pytest.mark.parametrize("identifier", [1, 0x80000000, 0xFFFFFFFF, MAILBOX_MAGIC])
def test_any_nonzero_id(game, identifier):
    game.request(identifier)
    game.frame()
    assert len(game.shown) == 1 and game.outcome == (identifier, RESULT_SHOWN)


def test_zero_id_and_bad_check_word_are_ignored(game):
    game.request(0)
    game.u32(MAILBOX_ADDRESS + message_hook.OFF_REQUEST_CHECK, MAILBOX_MAGIC)
    game.frame()
    game.request(5)
    game.u32(MAILBOX_ADDRESS + message_hook.OFF_REQUEST_CHECK, 5)
    game.frame(3)
    assert not game.shown and game.outcome == (0, RESULT_NONE)


def test_every_prefix_of_the_publish_order_is_safe(game):
    """The client writes text, issue frame, duration, check, ID. Nothing shows before the ID."""
    order = [(TEXT_ADDRESS, None), (message_hook.OFF_ISSUE_FRAME, 1000), (message_hook.OFF_DURATION, f32(4.0)),
             (message_hook.OFF_REQUEST_CHECK, 9 ^ MAILBOX_MAGIC)]
    game.text("Prefix")
    for offset, value in order[1:]:
        game.u32(MAILBOX_ADDRESS + offset, value)
        game.frame()
        assert not game.shown
    game.u32(MAILBOX_ADDRESS + message_hook.OFF_REQUEST_ID, 9)
    game.frame()
    assert [shown.text for shown in game.shown] == ["Prefix"]


@pytest.mark.parametrize("age, result", [(0, RESULT_SHOWN), (LEASE_FRAMES, RESULT_SHOWN),
                                         (LEASE_FRAMES + 1, RESULT_EXPIRED), (-1, RESULT_EXPIRED),
                                         (-0x10000, RESULT_EXPIRED)])
def test_lease(game, age, result):
    game.request(3, issue_frame=game.frame_counter - age & MASK)
    game.frame()
    assert game.outcome == (3, result) and len(game.shown) == (result == RESULT_SHOWN)


def test_request_waits_for_closed_gates_until_the_lease_ends(game):
    game.u32(CAMERA + 0x38, 0x20000000)
    game.request(4)
    game.frame(LEASE_FRAMES + 1)
    assert game.outcome == (0, RESULT_NONE) and game.gate_fail == message_hook.GATE_CINEMATIC
    game.frame()
    assert game.outcome == (4, RESULT_EXPIRED) and not game.shown


def test_frame_counter_may_wrap(game):
    game.frame_counter = MASK - 2
    game.request(6)
    game.frame_counter = 2
    game.frame()
    assert game.outcome == (6, RESULT_SHOWN)


@pytest.mark.parametrize("duration, shown", [
    (4.0, 4.0), (1.0, 1.0), (10.0, 10.0), (8.0, 8.0), (0.5, 4.0), (10.5, 4.0), (0.0, 4.0), (-4.0, 4.0),
    (math.inf, 4.0), (math.nan, 4.0), (0, 4.0), (0x7FFFFFFF, 4.0), (0x3F800000 - 1, 4.0),
])
def test_duration(game, duration, shown):
    game.request(8, duration=duration)
    game.frame()
    assert game.shown[0].time == f32(shown)


@pytest.mark.parametrize("text, expected", [
    ("", ""), ("A", "A"), ("x" * MAX_CHARS, "x" * MAX_CHARS), ("y" * (MAX_CHARS + 1), "y" * MAX_CHARS),
    ("&just=center;Ünïcödé €", "&just=center;Ünïcödé €"),
])
def test_text_length(game, text, expected):
    game.request(9, text)
    game.frame()
    assert game.shown[0].text == expected and game.shown[0].length == len(expected) and game.shown[0].terminated


def test_unterminated_buffer(game):
    game.request(10, b"\x00\x41" * (TEXT_SIZE // 2))
    game.frame()
    assert game.shown[0].length == MAX_CHARS and game.shown[0].terminated


def word(address, value):
    return lambda game: game.u32(address, value)


def hud(offset, value, size=4):
    def change(game):
        if size == 1:
            game.memory.poke(game.hud + offset, bytes([value]))
        else:
            game.u32(game.hud + offset, value)
    return change


def sm(offset, value):
    return lambda game: game.u32(game.sm + offset, value)


def attribute(name, value):
    return lambda game: game.u32(getattr(game.region, name), value)


def timer(value):
    return lambda game: game.u32(game.hud + game.region.memo_timer_offset, value)


CLOSED_GATES = {
    "no HUD": (1, attribute("samus_hud_pointer", 0)),
    "no memo window": (2, hud(0x228, 0)),
    "no text pane": (2, hud(0x22C, 0)),
    "memo up": (3, timer(f32(1.5))),
    "memo timer tiny": (3, timer(1)),
    "memo timer -0.0": (3, timer(0x80000000)),
    "active message": (4, hud(0x614, 1, size=1)),
    "deferred hint": (4, hud(0x46C, 0x80F00000)),
    "cinematic": (5, word(CAMERA + 0x38, 0x20000000)),
    "state": (6, sm(0x2B4, 1)),
    "load stage": (6, sm(0x2B8, 5)),
    "transition": (6, sm(0x354, 1)),
    "skip": (7, word(SKIP + 0x12C, 0x20000000)),
}


@pytest.mark.parametrize("name", CLOSED_GATES)
def test_each_closed_gate_blocks(game, name):
    number, close = CLOSED_GATES[name]
    close(game)
    game.request(11)
    game.frame()  # one frame: the harness counts a closed memo timer down
    assert not game.shown and game.gate_fail == number and game.outcome == (0, RESULT_NONE)


OPEN_GATES = {
    "HUD holds the text buffer": hud(0x460, TEXT_ADDRESS),  # the client's check, not the hook's
    "other bits of the cinematic word": word(CAMERA + 0x38, 0xDFFFFFFF),
    "other bits of the skip byte": word(SKIP + 0x12C, 0xDF000000),
    "hint and active message timers": lambda game: [hud(offset, f32(2.0))(game) for offset in (0x26C, 0x27C)],
}


@pytest.mark.parametrize("name", OPEN_GATES)
def test_open_gates(game, name):
    OPEN_GATES[name](game)
    game.request(12)
    game.frame()
    assert len(game.shown) == 1 and game.gate_fail == 0


BAD_POINTERS = {
    "HUD": lambda game: game.region.samus_hud_pointer,
    "camera 1": lambda game: game.sm + 0x38,
    "camera 2": lambda game: CAMERA_A + 0x34,
    "camera 3": lambda game: CAMERA_B + 0x30,
    "skip": lambda game: game.region.skip_pointer,
}


@pytest.mark.parametrize("value", [0, 0x80B7E1A2, 0x7FFFFFFC, 0x817F0000, 0x90000000, 0xFFFFFFFC])
@pytest.mark.parametrize("name", BAD_POINTERS)
def test_bad_pointers_are_not_followed(game, name, value):
    game.u32(BAD_POINTERS[name](game), value)
    game.request(13)
    game.frame()  # raises BadAccess if a bad pointer is followed
    assert not game.shown and game.gate_fail in (1, 5, 7)


@pytest.mark.parametrize("pointer", [0x80000000, 0x817EF9C0])
def test_good_pointers_are_followed(game, pointer):
    game.memory.poke(pointer, bytes(0x620))
    for offset, value in ((0x228, WINDOW), (0x22C, PANE)):
        game.u32(pointer + offset, value)
    game.u32(game.region.samus_hud_pointer, pointer)
    game.request(14)
    game.frame()
    assert len(game.shown) == 1


def test_other_state_manager_register_does_nothing(game):
    game.r31 = game.sm + 4
    game.memory.poke(game.sm + 4, bytes(0x400))
    game.request(15)
    game.frame(3)
    assert not game.shown and game.outcome == (0, RESULT_NONE) and game.gate_fail == 0


def test_savestate_with_open_request_is_bounded_by_the_lease(game):
    game.request(16)
    saved = game.memory.copy()
    game.frame()
    assert len(game.shown) == 1
    game.memory.bytes = dict(saved.bytes)  # load: the request is pending again
    game.frame()
    assert len(game.shown) == 2  # E35: at most once more within the lease
    game.memory.bytes = dict(saved.bytes)
    game.frame_counter += LEASE_FRAMES + 1
    game.frame()
    assert len(game.shown) == 2 and game.outcome == (16, RESULT_EXPIRED)


def test_cache_operations(game):
    game.request(17)
    game.frame()
    assert game.cpu.cache_ops[0] == ("dcbf", MAILBOX_ADDRESS + 0x20)
    assert ("dcbst", MAILBOX_ADDRESS) in game.cpu.cache_ops


def test_coexists_with_the_deathlink_hook(region):
    """Both hooks in one memory, called in the order of the player tick."""
    from .test_deathlink_hook import Game as DeathLinkGame

    death = DeathLinkGame(deathlink_hook.region_for_game_id(region.game_id))
    game = Game(region, death.memory)
    game.cpu.native[region.original_routine] = game._original
    game.request(18)
    for _ in range(31):
        death.call()
        game.call()
        death.frame_counter += 1
        death.cpu.time_base += 60_750_000 // 60
    assert len(game.shown) == 1
    death.request(0x77)
    for _ in range(31):
        death.call()
        game.call()
        death.frame_counter += 1
        death.cpu.time_base += 60_750_000 // 60
    assert len(death.hits) == 1 and len(game.shown) == 1


# --- Installation -----------------------------------------------------------------------------------------------------


def fake_dol(region: message_hook.HookRegion, with_deathlink: bool = True) -> bytearray:
    """DOL with one section per contiguous range of everything the hooks check, and the build string."""
    version = seed_id.version_for_game_id(region.game_id)
    pieces: dict[int, int] = {}
    parts = [(address, data) for _, address, data in region.expected_words()]
    if with_deathlink:
        parts += [(address, data) for _, address, data in
                  deathlink_hook.region_for_game_id(region.game_id).expected_words()]
    parts.append((version.build_string_address, version.build_string))
    for address, data in parts:
        for index, value in enumerate(data):
            assert pieces.setdefault(address + index, value) == value
    sections: list[tuple[int, bytearray]] = []
    for address in sorted(pieces):
        if sections and sections[-1][0] + len(sections[-1][1]) == address:
            sections[-1][1].append(pieces[address])
        else:
            sections.append((address, bytearray([pieces[address]])))
    dol = bytearray(0x100)
    assert len(sections) <= 18
    for index, (address, data) in enumerate(sections):
        padded = b"\xAA" * 16 + data + b"\xBB" * 16
        for table, value in ((0x00, len(dol)), (0x48, address - 16), (0x90, len(padded))):
            struct.pack_into(">I", dol, table + 4 * index, value)
        dol += padded
    return dol


def expected_after(dol: bytes, *changes: list[tuple[int, bytes]]) -> bytearray:
    expected = bytearray(dol)
    for patch_list in changes:
        for address, data in patch_list:
            offset = seed_id.dol_offset_for_address(dol, address, len(data))
            expected[offset: offset + len(data)] = data
    return expected


def test_install_changes_exactly_the_patches(region):
    dol = fake_dol(region)
    expected = expected_after(dol, message_hook.patches(region))
    assert message_hook.is_unhooked(dol, region.game_id) and not message_hook.has_hook(dol, region.game_id)
    message_hook.install_hook(dol, region.game_id)
    assert dol == expected
    assert message_hook.has_hook(dol, region.game_id) and not message_hook.is_unhooked(dol, region.game_id)
    assert deathlink_hook.is_unhooked(dol, region.game_id)


def test_install_after_the_deathlink_hook(region):
    dol = fake_dol(region)
    death = deathlink_hook.region_for_game_id(region.game_id)
    expected = expected_after(dol, deathlink_hook.patches(death), message_hook.patches(region))
    deathlink_hook.install_hook(dol, region.game_id)
    message_hook.install_hook(dol, region.game_id)
    assert dol == expected
    assert deathlink_hook.has_hook(dol, region.game_id) and message_hook.has_hook(dol, region.game_id)
    # the other order is refused by the DeathLink check, before anything is written
    dol = fake_dol(region)
    message_hook.install_hook(dol, region.game_id)
    before = bytes(dol)
    with pytest.raises(deathlink_hook.DeathLinkHookError, match="player tick call"):
        deathlink_hook.install_hook(dol, region.game_id)
    assert dol == before


@pytest.mark.parametrize("index", range(5))
def test_install_rejects_unexpected_words(region, index):
    name, address, data = region.expected_words()[index]
    for position in (0, len(data) - 1):
        dol = fake_dol(region)
        dol[seed_id.dol_offset_for_address(dol, address + position)] ^= 1
        before = bytes(dol)
        with pytest.raises(message_hook.MessageHookError, match=re.escape(name)) as error:
            message_hook.install_hook(dol, region.game_id)
        assert f"{address + position // 4 * 4:#010x}" in str(error.value) and region.game_id in str(error.value)
        assert dol == before


def test_install_rejects_the_other_region_truncation_and_a_second_hook(region):
    dol = fake_dol(region)
    other = next(other for other in REGIONS if other is not region)
    with pytest.raises(message_hook.MessageHookError):
        message_hook.install_hook(dol, other.game_id)
    with pytest.raises(message_hook.MessageHookError, match="RM3J01"):
        message_hook.install_hook(dol, "RM3J01")
    with pytest.raises(message_hook.MessageHookError, match="truncated"):
        message_hook.install_hook(dol[:0x180], region.game_id)
    message_hook.install_hook(dol, region.game_id)
    before = bytes(dol)
    with pytest.raises(message_hook.MessageHookError, match="unmodified"):
        message_hook.install_hook(dol, region.game_id)
    assert dol == before


def test_other_hook_version_matches_neither_state(region):
    dol = fake_dol(region)
    message_hook.install_hook(dol, region.game_id)
    dol[seed_id.dol_offset_for_address(dol, CODE_ADDRESS + 0x40)] ^= 0x40
    assert not message_hook.state_matches(dol, region.game_id, True)
    assert not message_hook.state_matches(dol, region.game_id, False)


def test_game_without_hook_support_counts_as_unhooked():
    assert message_hook.state_matches(b"", "RM3J01", False)
    assert not message_hook.state_matches(b"", "RM3J01", True)


# --- Patch data -------------------------------------------------------------------------------------------------------


def patch_json(**changes) -> dict:
    return {**json.loads(EXAMPLE.read_text(encoding="utf-8")), **changes}


def test_patch_data_field():
    assert patch_data.from_json(patch_json()).ingame_messages is False
    data = patch_data.from_json(patch_json(ingame_messages=True))
    assert data.ingame_messages is True and data.to_json()["ingame_messages"] is True
    assert patch_data.from_json(data.to_json()) == data


def test_patch_data_without_the_option_is_unchanged():
    data = patch_data.from_json(patch_json(ingame_messages=False))
    assert data.to_json() == patch_data.from_json(patch_json()).to_json()
    assert list(data.to_json()) == ["format", "version", "seed_name", "slot", "player_name", "seed_id", "pickups",
                                    "starting_items", "starting_location"]
    both = patch_data.from_json(patch_json(death_link=True, ingame_messages=True)).to_json()
    assert list(both)[-2:] == ["death_link", "ingame_messages"]


@pytest.mark.parametrize("value", [1, 0, "true", None, [], {}])
def test_patch_data_rejects_other_types(value):
    with pytest.raises(patch_data.PatchDataError, match="ingame_messages must be true or false"):
        patch_data.from_json(patch_json(ingame_messages=value))


def test_tools_without_hook_support_reject_the_seed(monkeypatch):
    monkeypatch.setattr(patch_data, "_OPTIONAL_KEYS", {"seed_id", "starting_items", "starting_location", "death_link"})
    data = patch_data.build_patch_data("seed", 1, "Samus", dict.fromkeys(range(1, 100), "Missile Expansion"),
                                       ingame_messages=True)
    with pytest.raises(patch_data.PatchDataError, match=r"unknown keys: \['ingame_messages'\]"):
        patch_data.from_json(data.to_json())


def test_option_does_not_change_the_randomizer_input():
    on, off = (patch_data.from_json(patch_json(ingame_messages=value)) for value in (True, False))
    assert on.randomizer_patch_data() == off.randomizer_patch_data() and on.seed_id == off.seed_id


# --- Build and Open Patch ---------------------------------------------------------------------------------------------


@pytest.fixture
def fake_build(region, tmp_path, monkeypatch):
    iso, out = tmp_path / "in.iso", tmp_path / "out.iso"
    iso.write_bytes(region.game_id.encode())
    state = SimpleNamespace(iso=iso, out=out, region=region, dol=fake_dol(region), steps=[], tools=tmp_path / "tools")

    def run_tool(command):
        program = Path(command[0]).name
        if program == "nodtool.exe":
            data = Path(command[-1]) / "DATA"
            (data / "files" / "Video" / "FrontEnd").mkdir(parents=True)
            (data / "sys").mkdir()
            for name in build.RANDOMIZE_ELEMENTS:
                (data / "files" / name).write_bytes(b"")
            (data / "sys" / "main.dol").write_bytes(state.dol)
        elif program == "wit.exe":
            Path(command[-1]).write_bytes(
                region.game_id.encode() + (Path(command[-2]) / "sys" / "main.dol").read_bytes())
        return ""

    for name in build.tools_lib.REQUIRED_FILES:
        (state.tools / name).parent.mkdir(parents=True, exist_ok=True)
        (state.tools / name).touch()
    monkeypatch.setattr(build.platform, "system", lambda: "Windows")
    monkeypatch.setattr(build, "run_tool", run_tool)
    monkeypatch.setattr(build, "read_dol_from_iso", lambda iso, *_: iso.read_bytes()[6:])
    state.run = lambda **changes: build.patch_iso(
        patch_data.from_json(patch_json(**changes)), iso, out, tools_dir=state.tools, temp_dir=tmp_path,
        progress=state.steps.append, mp3_update=False)
    return state


def with_seed_id(dol: bytes) -> bytearray:
    expected = bytearray(dol)
    seed_id.write_seed_id(expected, patch_data.from_json(patch_json()).seed_id)
    return expected


@pytest.mark.parametrize("changes", [{}, {"ingame_messages": False}])
def test_build_without_the_option_only_writes_the_seed_id(fake_build, monkeypatch, changes):
    for name in ("install_hook", "install_hook_in_dol_file", "has_hook"):
        monkeypatch.setattr(message_hook, name, lambda *args: pytest.fail("hook code used without the option"))
    fake_build.run(**changes)
    assert fake_build.out.read_bytes()[6:] == with_seed_id(fake_build.dol)
    assert fake_build.steps[-1] == "[6/6] Building ISO..."


def test_build_with_the_option(fake_build):
    fake_build.run(ingame_messages=True)
    expected = with_seed_id(fake_build.dol)
    message_hook.install_hook(expected, fake_build.region.game_id)
    assert fake_build.out.read_bytes()[6:] == expected
    assert fake_build.steps[-2:] == ["[6/7] Installing the in-game message hook in main.dol...",
                                     "[7/7] Building ISO..."]


def test_build_with_both_hooks(fake_build):
    fake_build.run(ingame_messages=True, death_link=True)
    expected = with_seed_id(fake_build.dol)
    deathlink_hook.install_hook(expected, fake_build.region.game_id)
    message_hook.install_hook(expected, fake_build.region.game_id)
    assert fake_build.out.read_bytes()[6:] == expected
    assert fake_build.steps[-3:] == ["[6/8] Installing the DeathLink hook in main.dol...",
                                     "[7/8] Installing the in-game message hook in main.dol...",
                                     "[8/8] Building ISO..."]


def test_build_with_unexpected_words_fails_without_output(fake_build):
    fake_build.dol[seed_id.dol_offset_for_address(fake_build.dol, fake_build.region.call_site)] ^= 1
    with pytest.raises(build.PatchToolError, match="unexpected data in main.dol"):
        fake_build.run(ingame_messages=True)
    assert not fake_build.out.exists()


def test_build_verifies_the_hook_in_the_output(fake_build, monkeypatch):
    monkeypatch.setattr(message_hook, "install_hook_in_dol_file", lambda *args: None)
    with pytest.raises(build.PatchToolError, match="in-game message hook is missing"):
        fake_build.run(ingame_messages=True)


def test_option_needs_a_supported_disc_before_extraction(tmp_path, monkeypatch):
    iso = tmp_path / "in.iso"
    iso.write_bytes(b"RM3J01")
    monkeypatch.setattr(build.tools_lib, "find_tools", lambda **_: pytest.fail("tools looked up"))
    with pytest.raises(build.PatchToolError, match="In-game messages are not supported for RM3J01"):
        build.patch_iso(patch_data.from_json(patch_json(ingame_messages=True)), iso, tmp_path / "out.iso")


def test_cli_reports_the_hook(fake_build, tmp_path, capsys):
    path = tmp_path / "patch.json"
    for value in (True, False):
        path.write_text(json.dumps(patch_json(ingame_messages=value)), encoding="utf-8")
        assert cli.main(["--patch", str(path), "--iso", str(fake_build.iso), "--out", str(fake_build.out), "--tools",
                         str(fake_build.tools), "--temp-dir", str(tmp_path), "--no-mp3-update"]) == 0
        assert ("in-game message hook installed" in capsys.readouterr().out) is value


@pytest.mark.parametrize("built", [False, True])
@pytest.mark.parametrize("wanted", [False, True])
def test_open_patch_reuses_an_iso_only_with_the_same_hook_state(fake_build, built, wanted):
    fake_build.run(ingame_messages=built, death_link=True)
    fake_build.out.with_suffix(".iso.mp3update").write_text(
        open_patch._update_stamp(fake_build.out, False), encoding="ascii", newline="\n")
    wanted_data = patch_data.from_json(patch_json(ingame_messages=wanted, death_link=True))
    reused = open_patch.is_up_to_date(fake_build.out, wanted_data, fake_build.tools, fake_build.iso, False)
    assert reused is (built == wanted)


# --- Real executables and real game memory (local only) ---------------------------------------------------------------


def real_dol(region: message_hook.HookRegion) -> bytes:
    variable = {"RM3P01": "MP3_PAL_EXTRACTED", "RM3E01": "MP3_NTSC_EXTRACTED"}[region.game_id]
    if not (root := os.environ.get(variable)):
        pytest.skip(f"{variable} not set (path to the extracted ISO)")
    return (Path(root) / "DATA" / "sys" / "main.dol").read_bytes()


@pytest.mark.parametrize("deathlink", [False, True])
@pytest.mark.parametrize("deflicker", [False, True])
def test_real_dol(region, tmp_path, deflicker, deathlink):
    original = real_dol(region)
    path = tmp_path / "main.dol"
    path.write_bytes(original)
    if deflicker and region.game_id == "RM3P01":
        deflicker_pal.apply_deflicker(path)
    seed_id.write_seed_id_to_dol_file(path, bytes(range(16)))
    if deathlink:
        deathlink_hook.install_hook_in_dol_file(path, region.game_id)
    before = path.read_bytes()
    message_hook.install_hook_in_dol_file(path, region.game_id)
    after = path.read_bytes()
    assert after == expected_after(before, message_hook.patches(region))
    assert message_hook.has_hook(after, region.game_id) and seed_id.read_seed_id(after)[1] == bytes(range(16))
    assert deathlink_hook.has_hook(after, region.game_id) is deathlink


class Mem1(Memory):
    """MEM1 of a savestate as the interpreter's memory. Anything outside MEM1 is unmapped."""

    real = True

    def __init__(self, data: bytes) -> None:
        super().__init__()
        assert len(data) == 0x01800000
        self.mem1 = bytearray(data)

    def copy(self) -> Mem1:
        return Mem1(bytes(self.mem1))

    def poke(self, address: int, data: bytes) -> None:
        offset = address - 0x80000000
        if not 0 <= offset <= len(self.mem1) - len(data):
            raise BadAccess(f"outside MEM1: {address:#010x}")
        self.mem1[offset: offset + len(data)] = data

    def read(self, address: int, length: int) -> bytes:
        if address % length:
            raise BadAccess(f"unaligned read at {address:#010x}")
        offset = address - 0x80000000
        if not 0 <= offset <= len(self.mem1) - length:
            raise BadAccess(f"read outside MEM1 at {address:#010x}")
        return bytes(self.mem1[offset: offset + length])


def mem1_dumps() -> list[Path]:
    folder = os.environ.get("MP3_T63_MEM1")
    return sorted(Path(folder).glob("RM3*_*.bin")) if folder else []


@pytest.mark.skipif(not mem1_dumps(), reason="MP3_T63_MEM1 not set (folder with MEM1 dumps of savestates)")
@pytest.mark.parametrize("dump", mem1_dumps(), ids=lambda path: path.stem)
def test_real_game_memory(dump):
    """The real bytes against MEM1 of free play: every pointer the gates follow is valid, and a request is shown with
    the state's own HUD, unless a memo is up there."""
    data = dump.read_bytes()
    region = message_hook.region_for_game_id(data[:6].decode("ascii"))
    memory = Mem1(data)
    original_init = bytes(memory.mem1[CODE_START - 0x80000000: DATA_END - 0x80000000])
    assert original_init[: CODE_END - CODE_START] == bytes(CODE_END - CODE_START)
    assert original_init[DATA_START - CODE_START:] == bytes(DATA_END - DATA_START)
    game = Game(region, memory)
    hud = game.hud
    timer_bits = memory.read_u32(hud + region.memo_timer_offset)
    game.request(0xC0FFEE)
    game.call()
    if timer_bits:
        assert game.gate_fail == message_hook.GATE_MEMO and not game.shown
        return
    assert game.gate_fail == 0, f"gate {game.gate_fail}"
    (shown,) = game.shown
    assert shown.text == "Received Missile from Finder" and shown.outcome == (0xC0FFEE, RESULT_SHOWN)
