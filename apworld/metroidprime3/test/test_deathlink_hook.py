"""DeathLink hook: code, gates, mailbox and installation (T56, docs/AP_DEATHLINK_T56.md).

The code runs in a small interpreter against a hand-built game state. No game files are needed. The last tests also
check real executables if ``MP3_PAL_EXTRACTED`` / ``MP3_NTSC_EXTRACTED`` point to extracted discs.
"""

from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from .. import open_patch
from ..patcher import build, cli, deathlink_hook, deflicker_pal, patch_data, seed_id
from ..patcher.deathlink_hook import (
    CODE_ADDRESS,
    FREE_END,
    FREE_START,
    GATE_FRAMES,
    LEASE_FRAMES,
    MAILBOX,
    MAILBOX_ADDRESS,
    MAILBOX_MAGIC,
    RECORD_ADDRESS,
    REGIONS,
    REQUEST_FALLBACK,
    REQUEST_FLAGGED,
    RESULT_ALIVE,
    RESULT_DEAD,
    RESULT_EXPIRED,
    RESULT_FIRING,
    RESULT_NONE,
)
from .ppc_interpreter import MASK, NONVOLATILE_GPRS, VOLATILE_GPRS, BadAccess, Cpu, Memory, branch_target, written_gprs

EXAMPLE = Path(build.__file__).with_name("example_patch.json")

STACK = 0x80698000
CALLER_FRAME = STACK + 0xA0
PLAYER, PLAYER_STATE, OBJECTS, SKIP, GAME_STATE = 0x80B7E1A0, 0x80995B20, 0x80A00000, 0x80A10000, 0x80A48860
CAMERA_A, CAMERA_B, CAMERA = 0x80A20000, 0x80A21000, 0x80A22000
PLAYER_ID = 0x00010000
VALHALLA, PHAAZE = 0xC133F919C108BDF9, 0x4B07619AB6125B33
FRAME_TICKS = 60_750_000 // 60
FRAME_SIZE = 0x60
CR_AFTER_ORIGINAL = 0x24680246


class Game:
    """A frame of free play at the call site. ``frame()`` runs the player tick's call once."""

    def __init__(self, region: deathlink_hook.HookRegion, request: bytes = REQUEST_FLAGGED) -> None:
        self.region = region
        self.memory = memory = Memory()
        memory.poke(CODE_ADDRESS, region.code)
        memory.poke(RECORD_ADDRESS, request)
        memory.poke(MAILBOX_ADDRESS, MAILBOX)
        sm = region.state_manager
        memory.poke(STACK - 0x100, bytes(0x100 + 0xB0))
        self.u32(STACK, CALLER_FRAME)
        self.u32(CALLER_FRAME + 4, region.tick_return)
        for address, value in (
            (sm + 0x28, OBJECTS), (OBJECTS + 0x2184, PLAYER), (PLAYER, region.player_vtable), (PLAYER + 8, PLAYER_ID),
            (PLAYER + 0x35A0, PLAYER_STATE), (PLAYER + 0x3530, 0), (PLAYER_STATE, 0x86000000),
            (PLAYER_STATE + 0x0C, 0x42C60000), (PLAYER_STATE + 0x94C, 0),
            (sm + 0x38, CAMERA_A), (CAMERA_A + 0x34, CAMERA_B), (CAMERA_B + 0x30, CAMERA), (CAMERA + 0x38, 0xDFFFFFFF),
            (PLAYER + 0x34EC, 0x20000000), (sm + 0x2B4, 0), (sm + 0x2B8, 6), (sm + 0x354, 0),
            (region.skip_pointer, SKIP), (SKIP + 0x12C, 0xDF000000), (region.game_state_pointer, GAME_STATE),
            (sm + 0x29C, 1000),
        ):
            self.u32(address, value)
        self.u32(GAME_STATE + 8, VALHALLA >> 32)
        self.u32(GAME_STATE + 12, VALHALLA & MASK)
        self.cpu = Cpu(memory)
        self.cpu.native = {region.original_routine: self._original, region.damage_wrapper: self._wrapper}
        self.original_calls: list[tuple[int, ...]] = []
        self.hits: list[SimpleNamespace] = []
        self.lethal = True
        self.r30, self.r31 = PLAYER, sm
        self.memory.writes.clear()

    def u32(self, address: int, value: int) -> None:
        self.memory.poke_u32(address, value)

    def mailbox(self, offset: int) -> int:
        return self.memory.read_u32(MAILBOX_ADDRESS + offset)

    def request(self, identifier: int, issue_frame: int | None = None) -> None:
        issue_frame = self.frame_counter if issue_frame is None else issue_frame
        self.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_ISSUE_FRAME, issue_frame)
        self.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_REQUEST_CHECK, identifier ^ MAILBOX_MAGIC)
        self.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_REQUEST_ID, identifier)

    def withdraw(self) -> None:
        self.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_REQUEST_ID, 0)

    @property
    def outcome(self) -> tuple[int, int]:
        return self.mailbox(deathlink_hook.OFF_LAST_ID), self.mailbox(deathlink_hook.OFF_RESULT)

    @property
    def gate_frames(self) -> int:
        return self.mailbox(deathlink_hook.OFF_GATE_FRAMES)

    @property
    def gate_fail(self) -> int:
        return self.mailbox(deathlink_hook.OFF_GATE_FAIL)

    @property
    def frame_counter(self) -> int:
        return self.memory.read_u32(self.region.state_manager + 0x29C)

    @frame_counter.setter
    def frame_counter(self, value: int) -> None:
        self.u32(self.region.state_manager + 0x29C, value)

    def _clobber(self, cpu: Cpu) -> None:
        for register in VOLATILE_GPRS:
            cpu.gpr[register] = 0xDEAD0000 + register
        cpu.ctr = 0xDEADC7C7
        cpu.cr = cpu.cr & 0x00FFF000 | CR_AFTER_ORIGINAL & 0xFF000FFF  # CR2-CR4 are nonvolatile

    def _original(self, cpu: Cpu) -> None:
        assert cpu.gpr[1] % 16 == 0
        self.original_calls.append((*cpu.gpr[3:11], cpu.gpr[1]))
        self.u32(cpu.gpr[1] + 4, 0x11111111)  # a callee may use the LR word of the hook's frame
        self._clobber(cpu)
        cpu.gpr[3] = 0x0A0B0C0D

    def _wrapper(self, cpu: Cpu) -> None:
        assert cpu.gpr[1] % 16 == 0
        assert cpu.memory.read_u32(cpu.gpr[1]) == STACK  # back chain
        frame = range(cpu.gpr[1] + 8, STACK)
        pointers = cpu.gpr[4:8]
        assert all(pointer in frame for pointer in pointers)
        self.hits.append(SimpleNamespace(
            state_manager=cpu.gpr[3],
            ids=[cpu.memory.read_u32(pointer) for pointer in pointers[:3]],
            id_pointers=pointers[:3],
            record=b"".join(cpu.memory.read(pointers[3] + offset, 4) for offset in range(0, 0x38, 4)),
            outcome=self.outcome,
            gate_frames=self.gate_frames,
            frame=self.frame_counter,
        ))
        self.u32(cpu.gpr[1] + 4, 0x22222222)
        self._clobber(cpu)
        if self.lethal:
            self.u32(PLAYER_STATE, 0x7F000000)  # only the alive bit counts

    def call(self) -> None:
        cpu = self.cpu
        before = [0x50000000 + register for register in range(32)]
        before[1], before[30], before[31] = STACK, self.r30, self.r31
        cpu.gpr = list(before)
        cpu.gpr[3], cpu.gpr[4] = PLAYER, self.region.state_manager
        cpu.cr = 0x12345678
        count = len(self.original_calls)
        return_address = self.region.call_site + 4
        cpu.call(CODE_ADDRESS, return_address)

        assert len(self.original_calls) == count + 1  # exactly once, also when the hook fires
        original = self.original_calls[-1]
        assert original[0] == PLAYER and original[1] == self.region.state_manager
        assert original[2:8] == tuple(before[5:11])
        for register in NONVOLATILE_GPRS:
            assert cpu.gpr[register] == before[register], f"r{register}"
        assert cpu.lr == return_address
        assert cpu.cr == CR_AFTER_ORIGINAL & 0xFF000FFF | 0x12345678 & 0x00FFF000  # as the original routine left it
        assert cpu.gpr[3] == 0x0A0B0C0D

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.call()
            self.frame_counter += 1
            self.cpu.time_base += FRAME_TICKS


@pytest.fixture(params=REGIONS, ids=lambda region: region.game_id)
def game(request) -> Game:
    return Game(request.param)


@pytest.fixture(params=REGIONS, ids=lambda region: region.game_id)
def region(request) -> deathlink_hook.HookRegion:
    return request.param


# --- Bytes ------------------------------------------------------------------------------------------------------------


def words(data: bytes) -> tuple[int, ...]:
    return struct.unpack(f">{len(data) // 4}I", data)


def test_layout(region):
    changes = deathlink_hook.patches(region)
    ranges = sorted((address, address + len(data)) for address, data in changes)
    assert all(end <= start for (_, end), (start, _) in zip(ranges, ranges[1:]))
    assert ranges[-1] == (region.call_site, region.call_site + 4)
    assert FREE_START <= ranges[0][0] and ranges[2][1] <= FREE_END
    assert len(region.code) % 4 == 0
    assert CODE_ADDRESS + len(region.code) <= RECORD_ADDRESS
    assert MAILBOX_ADDRESS == RECORD_ADDRESS + 0x40  # relied on by the code
    assert CODE_ADDRESS % 32 == RECORD_ADDRESS % 32 == MAILBOX_ADDRESS % 32 == 0  # no shared cache lines
    assert FREE_END - FREE_START == 0x400
    # PrimeHack 1.0.9 writes its own code to these addresses (docs/AP_DEATHLINK_T56.md).
    for start, length in ((0x80004290, 0x14), (0x80004380, 0x20), (0x80005880, 0x28)):
        assert all(end <= start or start + length <= begin for begin, end in ranges)


def test_call_site_branch(region):
    original = words(region.call_site_context)[3]
    assert branch_target(original, region.call_site) == region.original_routine
    assert original & 1
    (new,) = words(deathlink_hook.branch_link(region.call_site, CODE_ADDRESS))
    assert new >> 26 == 18 and new & 3 == 1
    assert branch_target(new, region.call_site) == CODE_ADDRESS
    assert new == {"RM3P01": 0x4BEB5365, "RM3E01": 0x4BEB5E59}[region.game_id]


def test_branch_targets_in_the_code(region):
    code = words(region.code)
    end = CODE_ADDRESS + len(region.code)
    external = []
    for index, word in enumerate(code):
        address = CODE_ADDRESS + 4 * index
        target = branch_target(word, address)
        if target is None:
            continue
        assert word & 2 == 0  # relative
        if CODE_ADDRESS <= target < end:
            continue
        assert word >> 26 == 18 and word & 1  # only calls leave the code
        external.append(target)
    assert external == [region.original_routine, region.damage_wrapper]
    assert code[-1] == 0x4E800020  # nothing runs on into the record


def test_code_only_writes_volatile_registers(region):
    for index, word in enumerate(words(region.code)):
        for register in written_gprs(word):
            assert register in VOLATILE_GPRS or register == 1, f"{word:#010x} at +{4 * index:#x}"
        assert word >> 26 not in range(48, 64), "floating point"
        assert word >> 26 not in (4, 46, 47, 17, 3), "paired single, lmw/stmw, sc or trap"
    stack = [word for word in words(region.code) if written_gprs(word)[-1:] == [1]]
    assert stack == [0x94210000 | -FRAME_SIZE & 0xFFFF, 0x38210000 | FRAME_SIZE]  # one stwu r1, one addi r1


def test_regions_differ_only_in_addresses():
    pal, ntsc = (words(region.code) for region in REGIONS)
    assert len(pal) == len(ntsc)
    for left, right in zip(pal, ntsc):
        if left != right:
            assert left >> 26 == right >> 26 and left >> 26 in (15, 18, 24, 32)
            if left >> 26 != 18:
                assert left >> 16 == right >> 16


def test_mailbox_and_records():
    assert words(MAILBOX) == (0x4D33444C, 0x00010040, *[0] * 14)
    record = words(REQUEST_FLAGGED)
    assert record[0] == 0x00104003
    assert struct.unpack_from(">3f", REQUEST_FLAGGED, 4) == (5.0, 5.0, 0.0) and record[4] == 0
    assert REQUEST_FLAGGED[0x34] == 0x90 and record[14] == 0
    fallback = words(REQUEST_FALLBACK)
    assert fallback[0] == 0x00100003
    assert struct.unpack_from(">3f", REQUEST_FALLBACK, 4) == (3000.0, 3000.0, 0.0) and fallback[14] == 1
    assert record[4:14] == fallback[4:14]  # E34: everything else as in the debugger calls
    assert len(REQUEST_FLAGGED) == len(REQUEST_FALLBACK) == 0x40
    assert deathlink_hook.REQUEST == REQUEST_FLAGGED


# --- Firing -----------------------------------------------------------------------------------------------------------


def test_fires_once_after_30_gated_frames(game):
    game.request(7)
    game.frame(GATE_FRAMES - 1)
    assert not game.hits and game.outcome == (0, RESULT_NONE) and game.gate_frames == GATE_FRAMES - 1
    game.frame()
    assert len(game.hits) == 1
    hit = game.hits[0]
    assert hit.state_manager == game.region.state_manager
    assert hit.ids == [PLAYER_ID] * 3 and len(set(hit.id_pointers)) == 3
    assert hit.record == REQUEST_FLAGGED[:0x38]
    assert hit.outcome == (7, RESULT_FIRING) and hit.gate_frames == 0  # consumed before the call
    assert game.outcome == (7, RESULT_DEAD)
    game.frame(200)
    assert len(game.hits) == 1


def test_nonlethal_result(game):
    game.lethal = False
    game.frame(GATE_FRAMES)
    game.request(7)
    game.frame()
    assert game.outcome == (7, RESULT_ALIVE) and len(game.hits) == 1


def test_player_state_gone_after_the_call(game):
    original = game.cpu.native[game.region.damage_wrapper]

    def wrapper(cpu):
        original(cpu)
        game.u32(PLAYER + 0x35A0, 0)

    game.cpu.native[game.region.damage_wrapper] = wrapper
    game.frame(GATE_FRAMES)
    game.request(7)
    game.frame()
    assert game.outcome == (7, RESULT_DEAD)


def test_no_request_at_boot(game):
    game.frame(5 * GATE_FRAMES)
    assert not game.hits and game.outcome == (0, RESULT_NONE) and game.gate_frames == GATE_FRAMES


def test_same_id_never_fires_twice_and_the_next_needs_30_frames(game):
    game.lethal = False
    game.frame(GATE_FRAMES)
    game.request(7)
    game.frame()
    game.request(7)
    game.frame(2 * GATE_FRAMES)
    assert len(game.hits) == 1
    game.request(8)
    game.frame()
    assert len(game.hits) == 2 and game.outcome == (8, RESULT_ALIVE)
    game.request(9)  # directly after firing
    game.frame(GATE_FRAMES - 1)
    assert len(game.hits) == 2
    game.frame()
    assert len(game.hits) == 3 and game.hits[2].frame - game.hits[1].frame == GATE_FRAMES


def test_withdrawn_request_never_fires(game):
    game.request(7)
    game.frame(GATE_FRAMES - 1)
    game.withdraw()
    game.frame(3 * GATE_FRAMES)
    assert not game.hits and game.outcome == (0, RESULT_NONE)


def test_zero_is_no_request_even_with_a_matching_check_word(game):
    game.frame(GATE_FRAMES)
    game.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_REQUEST_CHECK, MAILBOX_MAGIC)
    game.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_LAST_ID, 5)
    game.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_ISSUE_FRAME, game.frame_counter)
    game.frame()
    assert not game.hits and game.outcome == (5, RESULT_NONE)


@pytest.mark.parametrize("identifier", [1, 0x7FFFFFFF, 0x80000000, MAILBOX_MAGIC, 0xFFFFFFFF], ids=hex)
def test_any_nonzero_id_is_a_request(game, identifier):
    game.frame(GATE_FRAMES)
    game.request(identifier)
    game.frame()
    assert len(game.hits) == 1 and game.outcome == (identifier, RESULT_DEAD)


@pytest.mark.parametrize("offset", [deathlink_hook.OFF_REQUEST_ID, deathlink_hook.OFF_REQUEST_CHECK])
def test_half_written_request_is_ignored(game, offset):
    game.frame(GATE_FRAMES)
    game.request(7)
    game.u32(MAILBOX_ADDRESS + offset, 0x12345)
    game.frame(LEASE_FRAMES + 10)
    assert not game.hits and game.outcome == (0, RESULT_NONE)


def test_every_prefix_of_the_publish_order_is_safe(game):
    game.lethal = False
    game.frame(GATE_FRAMES)
    game.request(7)
    game.frame(GATE_FRAMES + 1)
    game.withdraw()
    for offset, value in ((deathlink_hook.OFF_ISSUE_FRAME, game.frame_counter),
                          (deathlink_hook.OFF_REQUEST_CHECK, 8 ^ MAILBOX_MAGIC)):
        game.u32(MAILBOX_ADDRESS + offset, value)
        game.frame()
        assert len(game.hits) == 1
    game.u32(MAILBOX_ADDRESS + deathlink_hook.OFF_REQUEST_ID, 8)
    game.frame()
    assert len(game.hits) == 2 and game.outcome == (8, RESULT_ALIVE)


@pytest.mark.parametrize("age, result", [(0, RESULT_DEAD), (LEASE_FRAMES, RESULT_DEAD), (LEASE_FRAMES + 1, RESULT_EXPIRED),
                                         (-1, RESULT_EXPIRED), (100000, RESULT_EXPIRED)])
def test_lease(game, age, result):
    game.frame(GATE_FRAMES)
    game.request(7, (game.frame_counter - age) & MASK)
    game.frame()
    assert game.outcome == (7, result) and len(game.hits) == (result == RESULT_DEAD)
    if result == RESULT_EXPIRED:
        assert game.gate_frames == GATE_FRAMES
        game.request(7)  # an expired ID is used up
        game.frame(5)
        assert not game.hits


def test_request_waits_for_the_gates_until_the_lease_ends(game):
    game.frame(GATE_FRAMES)
    game.u32(CAMERA + 0x38, 0x20000000)
    game.request(7)
    game.frame(20)
    assert not game.hits and game.outcome == (0, RESULT_NONE)
    game.frame(LEASE_FRAMES)
    assert not game.hits and game.outcome == (7, RESULT_EXPIRED)


def test_request_expires_without_valid_objects(game):
    game.request(7)
    game.u32(game.region.state_manager + 0x28, 0)
    game.frame(LEASE_FRAMES + 2)
    assert not game.hits and game.outcome == (7, RESULT_EXPIRED)


# --- Gates ------------------------------------------------------------------------------------------------------------


def word(address, value):
    return lambda game: game.u32(address, value)


def sm(offset, value):
    return lambda game: game.u32(game.region.state_manager + offset, value)


def at(field, value):
    return lambda game: game.u32(getattr(game.region, field), value)


def attribute(name, value):
    return lambda game: setattr(game, name, value)


def phaaze(game):
    game.u32(GAME_STATE + 8, PHAAZE >> 32)
    game.u32(GAME_STATE + 12, PHAAZE & MASK)


def other_player(game):
    game.memory.poke(PLAYER + 0x10000, game.memory.read(PLAYER, 4))
    game.r30 = PLAYER + 0x10000


CLOSED_GATES = {
    "H1 state manager": (1, attribute("r31", 0x805C0000)),
    "H1 r30 is another object": (1, other_player),
    "H1 player slot empty": (1, word(OBJECTS + 0x2184, 0)),
    "H2 vtable": (2, word(PLAYER, 0x80590000)),
    "H3 death sequence caller": (3, word(CALLER_FRAME + 4, 0x80156A5C)),
    "H4 alive bit": (4, word(PLAYER_STATE, 0x7FFFFFFF)),
    "H4 first timer value": (4, word(PLAYER + 0x3530, 0x3C888889)),
    "H4 energy zero": (4, word(PLAYER_STATE + 0x0C, 0)),
    "H4 energy minus zero": (4, word(PLAYER_STATE + 0x0C, 0x80000000)),
    "H4 energy negative": (4, word(PLAYER_STATE + 0x0C, 0xC2B60000)),
    "H4 energy infinite": (4, word(PLAYER_STATE + 0x0C, 0x7F800000)),
    "H4 energy NaN": (4, word(PLAYER_STATE + 0x0C, 0x7FC00000)),
    "H5 cinematic camera": (5, word(CAMERA + 0x38, 0x20000000)),
    "H6 no control": (6, word(PLAYER + 0x34EC, 0xDFFFFFFF)),
    "H7 state 1": (7, sm(0x2B4, 1)),
    "H7 load stage 5": (7, sm(0x2B8, 5)),
    "H7 load stage 7": (7, sm(0x2B8, 7)),
    "H7 transition 1": (7, sm(0x354, 1)),
    "H7 transition 10": (7, sm(0x354, 10)),
    "H8 skipping": (8, word(SKIP + 0x12C, 0x20000000)),
    "H9 Phaaze": (9, phaaze),
}


@pytest.mark.parametrize("name", CLOSED_GATES)
def test_each_closed_gate_blocks(game, name):
    number, close = CLOSED_GATES[name]
    game.frame(GATE_FRAMES)
    saved = game.memory.copy().bytes
    close(game)
    game.request(7)
    game.frame(5)
    assert not game.hits and game.gate_fail == number and game.gate_frames == 0
    assert game.outcome == (0, RESULT_NONE)
    # Open again: 30 new frames, then it fires (within the lease).
    frame_counter = game.frame_counter
    for address in list(game.memory.bytes):
        if not MAILBOX_ADDRESS <= address < MAILBOX_ADDRESS + 0x40 and address in saved:
            game.memory.bytes[address] = saved[address]
    game.frame_counter = frame_counter
    game.r30, game.r31 = PLAYER, game.region.state_manager
    game.frame(GATE_FRAMES - 1)
    assert not game.hits and game.gate_fail == 0
    game.frame()
    assert len(game.hits) == 1


@pytest.mark.parametrize("name, change", {
    "energy 1": word(PLAYER_STATE + 0x0C, 0x3F800000),
    "energy 1499": word(PLAYER_STATE + 0x0C, 0x44BB6000),
    "smallest energy": word(PLAYER_STATE + 0x0C, 1),
    "timer minus zero": word(PLAYER + 0x3530, 0x80000000),
    "only the alive bit": word(PLAYER_STATE, 0x80FFFFFF),
    "only the control bit": word(PLAYER + 0x34EC, 0x20FFFFFF),
    "Phaaze upper word only": word(GAME_STATE + 8, PHAAZE >> 32),
    "Phaaze lower word only": word(GAME_STATE + 12, PHAAZE & MASK),
    "Hypermode with the flagged record": word(PLAYER_STATE + 0x94C, 5),
}.items())
def test_open_gates(game, name, change):
    change(game)
    game.request(7)
    game.frame(GATE_FRAMES)
    assert game.gate_fail == 0 and len(game.hits) == 1


@pytest.mark.parametrize("phase", [1, 2, 3, 4, 5])
def test_fallback_record_needs_h11(region, phase):
    game = Game(region, REQUEST_FALLBACK)
    game.u32(PLAYER_STATE + 0x94C, phase)
    game.request(7)
    game.frame(GATE_FRAMES)
    assert not game.hits and game.gate_fail == 11
    game.u32(PLAYER_STATE + 0x94C, 0)
    game.request(7)
    game.frame(GATE_FRAMES)
    assert len(game.hits) == 1 and game.hits[0].record == REQUEST_FALLBACK[:0x38]


POINTERS = {
    "object manager": (1, lambda game: game.region.state_manager + 0x28),
    "back chain": (3, lambda game: STACK),
    "player state": (4, lambda game: PLAYER + 0x35A0),
    "camera 1": (5, lambda game: game.region.state_manager + 0x38),
    "camera 2": (5, lambda game: CAMERA_A + 0x34),
    "camera 3": (5, lambda game: CAMERA_B + 0x30),
    "skip object": (8, lambda game: game.region.skip_pointer),
    "game state": (9, lambda game: game.region.game_state_pointer),
}
BAD_POINTERS = (0, 4, 0xFFFFFFFF, 0x7FFFFFFC, 0x80A00001, 0x80A00002, 0x817FC000, 0x81800000, 0x8FFFFFFC, 0x93FFC000,
                0xC0A00000, 0xCD000000)


@pytest.mark.parametrize("value", BAD_POINTERS, ids=hex)
@pytest.mark.parametrize("name", POINTERS)
def test_bad_pointers_are_not_followed(game, name, value):
    """The interpreter raises on any access to unmapped memory, so finishing the frame proves the check."""
    number, location = POINTERS[name]
    game.request(7)
    game.frame(GATE_FRAMES - 1)
    game.u32(location(game), value)
    game.frame()
    assert not game.hits and game.gate_fail == number and game.gate_frames == 0


@pytest.mark.parametrize("value", BAD_POINTERS, ids=hex)
@pytest.mark.parametrize("slot", [False, True], ids=["register", "register and slot"])
def test_bad_player_register_is_not_followed(game, value, slot):
    game.r30 = value
    if slot:
        game.u32(OBJECTS + 0x2184, value)
    game.frame()
    assert game.gate_fail == 1


@pytest.mark.parametrize("pointer", [0x80003000, 0x817FBFFC, 0x90000000, 0x93FFBFFC], ids=hex)
def test_good_pointers_are_followed(game, pointer):
    game.u32(game.region.skip_pointer, pointer)
    with pytest.raises(BadAccess):
        game.frame()


# --- Frame count (H10) ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("step", [-400, -1, 0, 2, 3, 548])
def test_frame_gap_restarts_the_count(game, step):
    game.frame(GATE_FRAMES - 1)
    game.frame_counter = (game.frame_counter - 1 + step) & MASK
    game.request(7)
    game.frame()
    assert not game.hits and game.gate_frames == 1
    game.frame(GATE_FRAMES - 2)
    assert not game.hits
    game.frame()
    assert len(game.hits) == 1


@pytest.mark.parametrize("ticks, gap", [(0, False), (0xE80000 - 1, False), (0xE80000, True), (2**32 - 1, True)])
def test_pause_restarts_the_count(game, ticks, gap):
    """The frame counter stands still in pause-type screens, only the time base shows them."""
    game.frame(GATE_FRAMES)
    game.cpu.time_base += ticks - FRAME_TICKS  # since the last gated frame
    game.frame()
    assert game.gate_frames == (1 if gap else GATE_FRAMES)


def test_time_base_may_wrap(game):
    game.cpu.time_base = 2**32 - 5 * FRAME_TICKS
    game.frame(GATE_FRAMES)
    assert game.gate_frames == GATE_FRAMES


def test_frame_counter_may_wrap(game):
    game.frame_counter = 2**32 - 10
    for _ in range(GATE_FRAMES):
        game.call()
        game.frame_counter = game.frame_counter + 1 & MASK
        game.cpu.time_base += FRAME_TICKS
    assert game.gate_frames == GATE_FRAMES


def test_dead_player_gives_no_frames(game):
    game.frame(GATE_FRAMES)
    game.request(7)
    game.frame()
    game.request(8)
    game.frame(GATE_FRAMES)
    assert len(game.hits) == 1 and game.gate_fail == 4
    game.frame_counter = 0  # Continue: new world, the player may have the same address
    game.u32(PLAYER_STATE, 0x86000000)
    game.frame(GATE_FRAMES)
    assert len(game.hits) == 1 and game.outcome == (8, RESULT_EXPIRED)  # issued before the load


# --- Savestates and cache ---------------------------------------------------------------------------------------------


def test_savestate_without_request_does_not_fire(game):
    game.frame(GATE_FRAMES)
    saved, time_base = dict(game.memory.bytes), game.cpu.time_base
    game.request(7)
    game.frame()
    assert len(game.hits) == 1
    game.memory.bytes, game.cpu.time_base = dict(saved), time_base
    game.frame(2 * GATE_FRAMES)
    assert len(game.hits) == 1
    assert game.gate_frames == GATE_FRAMES  # documented: a load does not restart the count


def test_savestate_with_open_request_is_bounded_by_the_lease(game):
    """Documented limit: such a state fires once more after loading. The client can see the older ``last_id``."""
    game.frame(GATE_FRAMES)
    game.u32(CAMERA + 0x38, 0x20000000)
    game.request(7)
    game.frame(LEASE_FRAMES - 10)
    saved, time_base = dict(game.memory.bytes), game.cpu.time_base
    game.frame(20)
    assert game.outcome == (7, RESULT_EXPIRED)
    game.memory.bytes, game.cpu.time_base = dict(saved), time_base
    assert game.outcome == (0, RESULT_NONE)
    game.u32(CAMERA + 0x38, 0)
    game.frame(GATE_FRAMES)  # 30 gated frames end after the lease
    assert not game.hits and game.outcome == (7, RESULT_EXPIRED)


def test_cache_operations(game):
    game.frame()
    take, publish = ("dcbf", MAILBOX_ADDRESS + 0x20), ("dcbst", MAILBOX_ADDRESS)
    assert game.cpu.cache_ops == [take, publish]
    game.frame(GATE_FRAMES)
    game.request(7)
    game.cpu.cache_ops.clear()
    game.frame()
    assert game.cpu.cache_ops == [take, publish, publish]  # the first one before the wrapper call


def test_hook_writes_only_its_frame_and_its_mailbox_line(game):
    game.request(7)
    game.frame(GATE_FRAMES)
    assert len(game.hits) == 1
    for address, data in game.memory.writes:
        in_frame = STACK - FRAME_SIZE <= address and address + len(data) <= STACK + 8
        in_line = MAILBOX_ADDRESS + 8 <= address and address + len(data) <= MAILBOX_ADDRESS + 0x20
        assert in_frame or in_line, hex(address)


# --- Installation -----------------------------------------------------------------------------------------------------


def fake_dol(region: deathlink_hook.HookRegion) -> bytearray:
    """DOL with one small section around every place the hook checks, and the build string."""
    version = seed_id.version_for_game_id(region.game_id)
    parts = [(address, data) for _, address, data in region.expected_words()]
    parts.append((version.build_string_address, version.build_string))
    dol = bytearray(0x100)
    for index, (address, data) in enumerate(parts):
        padded = b"\xAA" * 16 + data + b"\xBB" * 16
        for table, value in ((0x00, len(dol)), (0x48, address - 16), (0x90, len(padded))):
            struct.pack_into(">I", dol, table + 4 * index, value)
        dol += padded
    return dol


def test_install_changes_exactly_the_patches(region):
    dol = fake_dol(region)
    expected = bytearray(dol)
    for address, data in deathlink_hook.patches(region):
        offset = seed_id.dol_offset_for_address(dol, address, len(data))
        expected[offset : offset + len(data)] = data
    assert deathlink_hook.is_unhooked(dol, region.game_id) and not deathlink_hook.has_hook(dol, region.game_id)
    deathlink_hook.install_hook(dol, region.game_id)
    assert dol == expected
    assert deathlink_hook.has_hook(dol, region.game_id) and not deathlink_hook.is_unhooked(dol, region.game_id)


@pytest.mark.parametrize("index", range(7))
def test_install_rejects_unexpected_words(region, index):
    name, address, data = region.expected_words()[index]
    for position in (0, len(data) - 1):
        dol = fake_dol(region)
        dol[seed_id.dol_offset_for_address(dol, address + position)] ^= 1
        before = bytes(dol)
        with pytest.raises(deathlink_hook.DeathLinkHookError, match=name) as error:
            deathlink_hook.install_hook(dol, region.game_id)
        assert f"{address + position // 4 * 4:#010x}" in str(error.value) and region.game_id in str(error.value)
        assert dol == before


def test_install_rejects_the_other_region_truncation_and_a_second_hook(region):
    dol = fake_dol(region)
    other = next(other for other in REGIONS if other is not region)
    with pytest.raises(deathlink_hook.DeathLinkHookError):
        deathlink_hook.install_hook(dol, other.game_id)
    with pytest.raises(deathlink_hook.DeathLinkHookError, match="RM3J01"):
        deathlink_hook.install_hook(dol, "RM3J01")
    with pytest.raises(deathlink_hook.DeathLinkHookError, match="truncated"):
        deathlink_hook.install_hook(dol[:0x180], region.game_id)
    deathlink_hook.install_hook(dol, region.game_id)
    before = bytes(dol)
    with pytest.raises(deathlink_hook.DeathLinkHookError, match="unmodified"):
        deathlink_hook.install_hook(dol, region.game_id)
    assert dol == before


def test_other_hook_version_matches_neither_state(region):
    dol = fake_dol(region)
    deathlink_hook.install_hook(dol, region.game_id)
    dol[seed_id.dol_offset_for_address(dol, RECORD_ADDRESS + 2)] ^= 0x40
    assert not deathlink_hook.state_matches(dol, region.game_id, True)
    assert not deathlink_hook.state_matches(dol, region.game_id, False)


def test_game_without_hook_support_counts_as_unhooked():
    assert deathlink_hook.state_matches(b"", "RM3J01", False)
    assert not deathlink_hook.state_matches(b"", "RM3J01", True)


# --- Patch data -------------------------------------------------------------------------------------------------------


def patch_json(**changes) -> dict:
    return {**json.loads(EXAMPLE.read_text(encoding="utf-8")), **changes}


def test_patch_data_field():
    assert patch_data.from_json(patch_json()).death_link is False
    assert patch_data.from_json(patch_json(death_link=False)).death_link is False
    data = patch_data.from_json(patch_json(death_link=True))
    assert data.death_link is True
    assert data.to_json()["death_link"] is True
    assert patch_data.from_json(data.to_json()) == data


def test_patch_data_without_death_link_is_unchanged():
    data = patch_data.from_json(patch_json(death_link=False))
    assert "death_link" not in data.to_json()
    assert data.to_json() == patch_data.from_json(patch_json()).to_json()
    assert list(data.to_json()) == ["format", "version", "seed_name", "slot", "player_name", "seed_id", "pickups",
                                    "starting_items", "starting_location"]


@pytest.mark.parametrize("value", [1, 0, "true", None, [], {}])
def test_patch_data_rejects_other_types(value):
    with pytest.raises(patch_data.PatchDataError, match="death_link must be true or false"):
        patch_data.from_json(patch_json(death_link=value))


def test_tools_without_hook_support_reject_the_seed(monkeypatch):
    """Older patch tools know the same format version without the key."""
    monkeypatch.setattr(patch_data, "_OPTIONAL_KEYS", {"seed_id", "starting_items", "starting_location"})
    data = patch_data.build_patch_data("seed", 1, "Samus", dict.fromkeys(range(1, 100), "Missile Expansion"),
                                       death_link=True)
    with pytest.raises(patch_data.PatchDataError, match=r"unknown keys: \['death_link'\]"):
        patch_data.from_json(data.to_json())


def test_death_link_does_not_change_the_randomizer_input():
    on, off = (patch_data.from_json(patch_json(death_link=value)) for value in (True, False))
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

    for name in (*build.tools_lib.REQUIRED_FILES,):
        (state.tools / name).parent.mkdir(parents=True, exist_ok=True)
        (state.tools / name).touch()
    monkeypatch.setattr(build.platform, "system", lambda: "Windows")
    monkeypatch.setattr(build, "run_tool", run_tool)
    monkeypatch.setattr(build, "read_dol_from_iso", lambda iso, *_: iso.read_bytes()[6:])
    state.run = lambda **changes: build.patch_iso(
        patch_data.from_json(patch_json(**changes)), iso, out, tools_dir=state.tools, temp_dir=tmp_path,
        progress=state.steps.append, mp3_update=False)
    return state


@pytest.mark.parametrize("changes", [{}, {"death_link": False}])
def test_build_without_death_link_only_writes_the_seed_id(fake_build, monkeypatch, changes):
    for name in ("install_hook", "install_hook_in_dol_file", "has_hook"):
        monkeypatch.setattr(deathlink_hook, name, lambda *args: pytest.fail("hook code used without DeathLink"))
    fake_build.run(**changes)
    expected = bytearray(fake_build.dol)
    seed_id.write_seed_id(expected, patch_data.from_json(patch_json()).seed_id)
    assert fake_build.out.read_bytes()[6:] == expected
    assert fake_build.steps[-1] == "[6/6] Building ISO..." and len(fake_build.steps) == 6


def test_build_with_death_link(fake_build):
    fake_build.run(death_link=True)
    expected = bytearray(fake_build.dol)
    seed_id.write_seed_id(expected, patch_data.from_json(patch_json()).seed_id)
    deathlink_hook.install_hook(expected, fake_build.region.game_id)
    assert fake_build.out.read_bytes()[6:] == expected
    assert fake_build.steps[-2:] == ["[6/7] Installing the DeathLink hook in main.dol...", "[7/7] Building ISO..."]


def test_build_with_unexpected_words_fails_without_output(fake_build):
    offset = seed_id.dol_offset_for_address(fake_build.dol, fake_build.region.call_site)
    fake_build.dol[offset] ^= 1
    with pytest.raises(build.PatchToolError, match="unexpected data in main.dol"):
        fake_build.run(death_link=True)
    assert not fake_build.out.exists()


def test_build_verifies_the_hook_in_the_output(fake_build, monkeypatch):
    monkeypatch.setattr(deathlink_hook, "install_hook_in_dol_file", lambda *args: None)
    with pytest.raises(build.PatchToolError, match="hook is missing"):
        fake_build.run(death_link=True)


def test_death_link_needs_a_supported_disc_before_extraction(tmp_path, monkeypatch):
    iso = tmp_path / "in.iso"
    iso.write_bytes(b"RM3J01")
    monkeypatch.setattr(build.tools_lib, "find_tools", lambda **_: pytest.fail("tools looked up"))
    with pytest.raises(build.PatchToolError, match="DeathLink is not supported for RM3J01"):
        build.patch_iso(patch_data.from_json(patch_json(death_link=True)), iso, tmp_path / "out.iso")


def test_cli_reports_the_hook(fake_build, tmp_path, capsys):
    path = tmp_path / "patch.json"
    for value in (True, False):
        path.write_text(json.dumps(patch_json(death_link=value)), encoding="utf-8")
        assert cli.main(["--patch", str(path), "--iso", str(fake_build.iso), "--out", str(fake_build.out), "--tools",
                         str(fake_build.tools), "--temp-dir", str(tmp_path), "--no-mp3-update"]) == 0
        assert ("DeathLink hook installed" in capsys.readouterr().out) is value


@pytest.mark.parametrize("built", [False, True])
@pytest.mark.parametrize("wanted", [False, True])
def test_open_patch_reuses_an_iso_only_with_the_same_hook_state(fake_build, built, wanted):
    fake_build.run(death_link=built)
    fake_build.out.with_suffix(".iso.mp3update").write_text(
        open_patch._update_stamp(fake_build.out, False), encoding="ascii", newline="\n")
    wanted_data = patch_data.from_json(patch_json(death_link=wanted))
    reused = open_patch.is_up_to_date(fake_build.out, wanted_data, fake_build.tools, fake_build.iso, False)
    assert reused is (built == wanted)


# --- Real executables (local only) ------------------------------------------------------------------------------------


def real_dol(region: deathlink_hook.HookRegion) -> bytes:
    variable = {"RM3P01": "MP3_PAL_EXTRACTED", "RM3E01": "MP3_NTSC_EXTRACTED"}[region.game_id]
    if not (root := os.environ.get(variable)):
        pytest.skip(f"{variable} not set (path to the extracted ISO)")
    return (Path(root) / "DATA" / "sys" / "main.dol").read_bytes()


@pytest.mark.parametrize("deflicker", [False, True])
def test_real_dol(region, tmp_path, deflicker):
    original = real_dol(region)
    path = tmp_path / "main.dol"
    path.write_bytes(original)
    if deflicker and region.game_id == "RM3P01":
        deflicker_pal.apply_deflicker(path)
    seed_id.write_seed_id_to_dol_file(path, bytes(range(16)))
    before = path.read_bytes()
    deathlink_hook.install_hook_in_dol_file(path, region.game_id)
    after = path.read_bytes()
    assert len(after) == len(before)
    expected = bytearray(before)
    for address, data in deathlink_hook.patches(region):
        offset = seed_id.dol_offset_for_address(before, address, len(data))
        expected[offset : offset + len(data)] = data
    assert after == expected
    assert seed_id.read_seed_id(after)[1] == bytes(range(16))
    assert deathlink_hook.has_hook(after, region.game_id)
