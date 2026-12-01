"""Capture DeathLink fields (T53) and active-play gate candidates (T55) from one disposable PrimeHack session."""

from __future__ import annotations

import argparse
import csv
import struct
import sys
import time
from dataclasses import dataclass

from energy_probe import BUILDS, parse_seed_id

FRONTEND = 0xF4A9F72C65FBAE26
ENERGY_OFFSET = 0x0C
TIMER_OFFSET = 0x3530
PLAYER_STATE_OFFSET = 0x35A0
ANCHOR_WORDS = (0x807D35A0, 0xD01D3530, 0xD3BF0004, 0x4BFFF6E9, 0x5400066E)
ANCHORS = {
    b"RM3P01": (0x8014CCD0, 0x8014CD94, 0x80276FA8, 0x80277110, 0x8027687C),
    b"RM3E01": (0x8014C204, 0x8014C2C8, 0x80275C90, 0x80275DF8, 0x80275564),
}
# T55: pointer to the object with the cutscene-skip bit, then player tick entry, call site and cinematic camera getter.
SKIP_POINTER = {b"RM3P01": 0x80680230, b"RM3E01": 0x8067DC08}
TICK_WORDS = (0x9421FF60, 0xFC20F890, 0x80630030)
TICK_ANCHORS = {b"RM3P01": (0x801504EC, 0x801505E0, 0x8004EFDC), b"RM3E01": (0x8014F9F8, 0x8014FAEC, 0x8004EEAC)}
FILTERS = {b"RM3P01": 0x805A860A, b"RM3E01": 0x805A600A}
FILTER_OFFSETS = (0, 0x78, 0xB4, 0xF0)
FILTER_BYTES = {"on": bytes.fromhex("00001516150000"), "off": bytes.fromhex("08080a0c0a0808")}


def word(memory, address: int) -> int:
    return struct.unpack(">I", memory.read_bytes(address, 4))[0]


def valid_pointer(address: int, size: int) -> bool:
    return address % 4 == 0 and (
        0x80000000 <= address <= 0x81800000 - size or 0x90000000 <= address <= 0x94000000 - size
    )


def verify(memory, game_id: bytes, seed: bytes, deflicker: str) -> None:
    if not memory.is_hooked():
        memory.hook()
    if not memory.is_hooked():
        raise ValueError("PrimeHack is unavailable")
    if memory.read_bytes(0x80000000, 6) != game_id or memory.read_bytes(0x80000007, 1) != b"\0":
        raise ValueError("Game ID or revision does not match")
    build = BUILDS[game_id]
    expected = build.build_string[:6] + seed + build.build_string[22:]
    if memory.read_bytes(build.build_address, len(expected)) != expected:
        raise ValueError("DOL build string or AP seed ID does not match")
    if tuple(word(memory, address) for address in ANCHORS[game_id]) != ANCHOR_WORDS:
        raise ValueError("Death-path instruction anchors do not match")
    if any(memory.read_bytes(FILTERS[game_id] + offset, 7) != FILTER_BYTES[deflicker]
           for offset in FILTER_OFFSETS):
        raise ValueError("Deflicker coefficients do not match")


@dataclass(frozen=True)
class Sample:
    holder: int
    player: int
    vtable: int
    gs: int
    world: int
    area: int | None
    ps: int
    player_ps: int
    alive_byte: int | None
    energy: float | None
    timer: float | None
    power_beam_capacity: int | None
    tanks: tuple[int, int] | None
    slot41: tuple[int, int] | None
    slot47: tuple[int, int] | None

    @property
    def alive(self) -> int | None:
        return None if self.alive_byte is None else int(bool(self.alive_byte & 0x80))

    @property
    def identity(self) -> tuple:
        return self.holder, self.player, self.vtable, self.gs, self.world, self.area, self.ps, self.player_ps

    def row(self) -> tuple:
        return (
            *(None if value is None else hex(value) for value in self.identity),
            None if self.alive_byte is None else hex(self.alive_byte), self.alive, self.energy, self.timer,
            self.power_beam_capacity, *(self.tanks or (None, None)), *(self.slot41 or (None, None)),
            *(self.slot47 or (None, None)),
        )


COLUMNS = (
    "holder", "player", "vtable", "gs", "world", "area", "ps", "player_ps", "alive_byte", "alive", "energy",
    "timer", "power_beam_capacity", "tanks_amount", "tanks_capacity", "slot41_amount", "slot41_capacity",
    "slot47_amount", "slot47_capacity",
)


def read_sample(memory, game_id: bytes) -> Sample:
    build = BUILDS[game_id]
    holder = word(memory, build.player_holder_pointer)
    player = word(memory, holder + 0x2184) if valid_pointer(holder, 0x2188) else 0
    vtable = word(memory, player) if valid_pointer(player, PLAYER_STATE_OFFSET + 4) else 0
    gs = word(memory, build.game_state_pointer)
    world, ps = 0, 0
    if valid_pointer(gs, 0x28):
        raw_gs = memory.read_bytes(gs, 0x28)
        world = struct.unpack_from(">Q", raw_gs, 8)[0]
        ps = struct.unpack_from(">I", raw_gs, 0x24)[0]
    area, timer, player_ps = None, None, 0
    if vtable == build.player_vtable:
        area = word(memory, player + 4)
        timer = struct.unpack(">f", memory.read_bytes(player + TIMER_OFFSET, 4))[0]
        player_ps = word(memory, player + PLAYER_STATE_OFFSET)

    alive_byte, energy, capacity, tanks, slot41, slot47 = (None,) * 6
    if valid_pointer(ps, 0x290):
        raw_ps = memory.read_bytes(ps, 0x290)
        alive_byte = raw_ps[0]
        energy = struct.unpack_from(">f", raw_ps, ENERGY_OFFSET)[0]
        capacity = struct.unpack_from(">I", raw_ps, 0x58)[0]
        tanks = struct.unpack_from(">II", raw_ps, 0x144)
        slot41 = struct.unpack_from(">II", raw_ps, 0x240)
        slot47 = struct.unpack_from(">II", raw_ps, 0x288)
    return Sample(holder, player, vtable, gs, world, area, ps, player_ps, alive_byte, energy, timer, capacity,
                  tanks, slot41, slot47)


@dataclass(frozen=True)
class Gates:
    """Read-only active-play gate candidates (T55). A field is None where its object is not resolved."""

    frame: int
    state: int
    load_stage: int
    transition: int
    flags: int
    skip: int | None
    camera: int | None
    camera_flags: int | None
    camera_props: int | None
    actor_flags: int | None
    think_frame: int | None
    state_time: float | None
    movement: int | None
    morph: int | None
    settled: int | None
    player_bits: int | None
    morph_timer: float | None
    scripted: int | None
    visor: int | None
    phase: int | None
    suit: int | None
    item48: int | None
    difficulty: int | None
    area_state: int | None
    control_flags: int | None
    disabled_controls: int | None

    @property
    def cinematic(self) -> int | None:
        return None if self.camera_flags is None else int(bool(self.camera_flags & 0x20000000))

    def row(self) -> tuple:
        hexed = ("flags", "camera", "camera_flags", "camera_props", "actor_flags", "player_bits", "control_flags")
        values = ((name, getattr(self, name)) for name in self.__dataclass_fields__)
        return (*(hex(value) if name in hexed and value is not None else value for name, value in values),
                self.cinematic)


GATE_COLUMNS = (*Gates.__dataclass_fields__, "cinematic")


def verify_tick(memory, game_id: bytes) -> None:
    if tuple(word(memory, address) for address in TICK_ANCHORS[game_id]) != TICK_WORDS:
        raise ValueError("Player-tick instruction anchors do not match")


def read_gates(memory, game_id: bytes) -> Gates:
    build = BUILDS[game_id]
    manager = build.player_holder_pointer - 0x28

    def follow(address: int | None, *offsets: int) -> int | None:
        for offset in offsets:
            if address is None or not valid_pointer(address, offset + 4):
                return None
            address = word(memory, address + offset)
        return address

    def number(base: int | None, offset: int, layout: str):
        size = struct.calcsize(layout)
        if base is None or not valid_pointer(base, offset + size):
            return None
        return struct.unpack(layout, memory.read_bytes(base + offset, size))[0]

    raw = memory.read_bytes(manager + 0x29C, 0x390 - 0x29C)
    frame, state, load_stage, transition = (
        struct.unpack_from(">I", raw, offset - 0x29C)[0] for offset in (0x29C, 0x2B4, 0x2B8, 0x354))
    flags, = struct.unpack_from(">H", raw, 0x38C - 0x29C)
    skip = number(word(memory, SKIP_POINTER[game_id]), 0x12C, ">B")
    camera = follow(manager, 0x38, 0x34, 0x30)
    holder = word(memory, build.player_holder_pointer)
    player = follow(holder, 0x2184)
    if number(player, 0, ">I") != build.player_vtable:
        player = None
    gs = word(memory, build.game_state_pointer)
    ps = follow(gs, 0x24)
    area = number(player, 4, ">I")
    area_state = None
    if area is not None and area < 0x200:
        area_state = number(follow(holder, 0x2134, 0x38, area * 8 + 4), 0x98, ">I")
    controls = None if player is None else memory.read_bytes(player + 0x35C8, 0x44).count(b"\x00")
    return Gates(
        frame, state, load_stage, transition, flags, skip,
        camera or None, number(camera, 0x38, ">I"), number(camera, 0x1EC, ">I"),
        number(player, 0x38, ">I"), number(player, 0x28, ">I"), number(player, 0x36C, ">f"),
        number(player, 0x29C, ">I"), number(player, 0x358, ">I"), number(player, 0x3578, ">I"),
        number(player, 0x34EE, ">B"), number(player, 0x2A90, ">f"), number(follow(player, 0x2AC4), 0xC60, ">I"),
        number(ps, 0x30, ">I"), number(ps, 0x94C, ">I"), number(ps, 0x120, ">I"), number(ps, 0x294, ">I"),
        number(gs, 0x1A40, ">I"), area_state, number(player, 0x34EC, ">B"), controls)


def zero_once(memory, sample: Sample, args: argparse.Namespace) -> Sample:
    if (sample.world in (0, 0xFFFFFFFFFFFFFFFF, FRONTEND) or sample.ps != sample.player_ps
            or not sample.power_beam_capacity or sample.alive != 1 or sample.timer != 0 or sample.tanks is None):
        raise ValueError("Expected a stable living CPlayer with matching player-state pointers")
    amount, capacity = sample.tanks
    if (not 0 <= amount <= capacity <= 14 or sample.energy is None or sample.energy != args.energy
            or not 0 < sample.energy <= 99 + 100 * amount or sample.world != args.world or sample.area != args.area
            or sample.slot47 is None or sample.slot47[0] != 0):
        raise ValueError("Energy, inventory, world, area or Hypermode differs from the isolated baseline")
    for _ in range(2):
        time.sleep(0.25)
        verify(memory, args.game_id, args.seed_id, args.deflicker)
        if read_sample(memory, args.game_id) != sample:
            raise ValueError("The baseline changed before the write")
    memory.write_bytes(sample.ps + ENERGY_OFFSET, bytes(4))
    result = read_sample(memory, args.game_id)
    if result.identity != sample.identity or result.energy != 0.0:
        raise ValueError("The single zero-energy write did not have a matching immediate read-back")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-id", choices=("RM3P01", "RM3E01"), required=True)
    parser.add_argument("--seed-id", type=parse_seed_id, required=True)
    parser.add_argument("--deflicker", choices=FILTER_BYTES, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("read", help="verify the running build and emit one sample")
    watch = sub.add_parser("watch", help="sample by wall clock and keep every sample")
    watch.add_argument("--interval", type=float, default=0.005)
    watch.add_argument("--seconds", type=float, default=300)
    watch.add_argument("--gates", action="store_true", help="also record the read-only T55 gate candidates")
    zero = sub.add_parser("zero-once", help="use with the emulator paused in a confirmed damage-free test save")
    zero.add_argument("--world", type=lambda value: int(value, 0), required=True)
    zero.add_argument("--area", type=lambda value: int(value, 0), required=True)
    zero.add_argument("--energy", type=float, required=True)
    args = parser.parse_args()
    args.game_id = args.game_id.encode("ascii")
    if args.command == "watch" and not (0 < args.interval <= args.seconds < float("inf")):
        parser.error("watch requires a positive finite interval and duration")

    import dolphin_memory_engine as memory

    start = time.perf_counter()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    gates = args.command == "watch" and args.gates
    writer.writerow(("elapsed_s", "utc_ns", "event", *COLUMNS, *(GATE_COLUMNS if gates else ())))

    def emit(event: str, sample: Sample) -> None:
        extra = read_gates(memory, args.game_id).row() if gates else ()
        writer.writerow((f"{time.perf_counter() - start:.6f}", time.time_ns(), event, *sample.row(), *extra))
        sys.stdout.flush()

    try:
        verify(memory, args.game_id, args.seed_id, args.deflicker)
        print(f"Verified {args.game_id.decode()} Rev 0, seed {args.seed_id.hex()}, Deflicker {args.deflicker}, "
              "and five death-path instructions.", file=sys.stderr, flush=True)
        if gates:
            verify_tick(memory, args.game_id)
        sample = read_sample(memory, args.game_id)
        emit("verified", sample)
        if args.command == "zero-once":
            emit("after_single_zero_write", zero_once(memory, sample, args))
        elif args.command == "watch":
            next_verify = start + 0.5
            while time.perf_counter() - start < args.seconds:
                time.sleep(args.interval)
                if time.perf_counter() >= next_verify:
                    verify(memory, args.game_id, args.seed_id, args.deflicker)
                    next_verify = time.perf_counter() + 0.5
                emit("poll", read_sample(memory, args.game_id))
    except (RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
