"""Offline tests for the read-only T55 fields of the DeathLink probe."""

from __future__ import annotations

import struct

import pytest
from deathlink_probe import GATE_COLUMNS, SKIP_POINTER, TICK_ANCHORS, TICK_WORDS, read_gates, verify_tick
from energy_probe import BUILDS

GAMES = sorted(BUILDS)
HOLDER, PLAYER, GS, PS = 0x80A00000, 0x80B00000, 0x80C00000, 0x80C80000
CAMERA, SKIP, MODEL, WORLD, AREAS, AREA = 0x80D00000, 0x80E00000, 0x80E10000, 0x80E20000, 0x80E30000, 0x80E40000


class Memory:
    """Sparse big-endian memory without a write method."""

    def __init__(self) -> None:
        self.data: dict[int, int] = {}

    def put(self, address: int, value, layout: str = ">I") -> None:
        for offset, byte in enumerate(struct.pack(layout, value)):
            self.data[address + offset] = byte

    def read_bytes(self, address: int, size: int) -> bytes:
        assert 0x80000000 <= address <= 0x81800000 - size, hex(address)
        return bytes(self.data.get(address + offset, 0) for offset in range(size))


def play_memory(game: bytes) -> Memory:
    memory, build = Memory(), BUILDS[game]
    manager = build.player_holder_pointer - 0x28
    for address, value in (
        (build.player_holder_pointer, HOLDER), (HOLDER + 0x2184, PLAYER), (PLAYER, build.player_vtable),
        (build.game_state_pointer, GS), (GS + 0x24, PS), (GS + 0x1A40, 2), (SKIP_POINTER[game], SKIP),
        (manager + 0x38, 0x80D10000), (0x80D10034, 0x80D20000), (0x80D20030, CAMERA), (CAMERA + 0x38, 0x20000001),
        (CAMERA + 0x1EC, 0x40), (manager + 0x29C, 1234), (manager + 0x2B4, 1), (manager + 0x2B8, 6),
        (manager + 0x354, 5), (PLAYER + 4, 4), (PLAYER + 0x38, 0x80), (PLAYER + 0x28, 1233), (PLAYER + 0x29C, 3),
        (PLAYER + 0x358, 1), (PLAYER + 0x3578, 2), (PLAYER + 0x2AC4, MODEL), (MODEL + 0xC60, 5), (PS + 0x30, 1),
        (PS + 0x94C, 2), (PS + 0x120, 6), (PS + 0x294, 1), (HOLDER + 0x2134, WORLD), (WORLD + 0x38, AREAS),
        (AREAS + 4 * 8 + 4, AREA), (AREA + 0x98, 0x11),
    ):
        memory.put(address, value)
    memory.put(manager + 0x38C, 0x2040, ">H")
    memory.put(SKIP + 0x12C, 0x20, ">B")
    memory.put(PLAYER + 0x36C, 1.5, ">f")
    memory.put(PLAYER + 0x2A90, 0.25, ">f")
    memory.put(PLAYER + 0x34EE, 2, ">B")
    memory.put(PLAYER + 0x34EC, 0x38, ">B")
    for offset in range(0x44 - 3):
        memory.put(PLAYER + 0x35C8 + offset, 1, ">B")
    return memory


@pytest.mark.parametrize("game", GAMES)
def test_gates_of_a_resolved_player(game: bytes) -> None:
    gates = read_gates(play_memory(game), game)

    assert dict(zip(GATE_COLUMNS, gates.row(), strict=True)) == {
        "frame": 1234, "state": 1, "load_stage": 6, "transition": 5, "flags": "0x2040", "skip": 0x20,
        "camera": hex(CAMERA), "camera_flags": "0x20000001", "camera_props": "0x40", "actor_flags": "0x80",
        "think_frame": 1233, "state_time": 1.5, "movement": 3, "morph": 1, "settled": 2, "player_bits": "0x2",
        "morph_timer": 0.25, "scripted": 5, "visor": 1, "phase": 2, "suit": 6, "item48": 1, "difficulty": 2,
        "area_state": 0x11, "control_flags": "0x38", "disabled_controls": 3, "cinematic": 1,
    }


@pytest.mark.parametrize("game", GAMES)
def test_gates_without_any_objects(game: bytes) -> None:
    row = read_gates(Memory(), game).row()

    assert row[:5] == (0, 0, 0, 0, "0x0")
    assert set(row[5:]) == {None}


@pytest.mark.parametrize("game", GAMES)
def test_gates_ignore_an_unset_area_and_a_foreign_vtable(game: bytes) -> None:
    memory = play_memory(game)
    memory.put(PLAYER + 4, 0xFFFFFFFF)
    assert read_gates(memory, game).area_state is None

    memory.put(PLAYER, BUILDS[game].player_vtable + 4)
    gates = read_gates(memory, game)
    assert gates.think_frame is None
    assert gates.morph is None
    assert gates.scripted is None
    assert gates.visor == 1


@pytest.mark.parametrize("game", GAMES)
def test_tick_anchors(game: bytes) -> None:
    memory = Memory()
    with pytest.raises(ValueError, match="Player-tick"):
        verify_tick(memory, game)
    for address, value in zip(TICK_ANCHORS[game], TICK_WORDS, strict=True):
        memory.put(address, value)
    verify_tick(memory, game)
