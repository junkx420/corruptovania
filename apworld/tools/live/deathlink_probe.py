"""Capture T53 DeathLink fields from one disposable PrimeHack session."""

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
    writer.writerow(("elapsed_s", "utc_ns", "event", *COLUMNS))

    def emit(event: str, sample: Sample) -> None:
        writer.writerow((f"{time.perf_counter() - start:.6f}", time.time_ns(), event, *sample.row()))
        sys.stdout.flush()

    try:
        verify(memory, args.game_id, args.seed_id, args.deflicker)
        print(f"Verified {args.game_id.decode()} Rev 0, seed {args.seed_id.hex()}, Deflicker {args.deflicker}, "
              "and five death-path instructions.", file=sys.stderr, flush=True)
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
