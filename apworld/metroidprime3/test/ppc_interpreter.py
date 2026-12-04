"""Small PowerPC interpreter for the DeathLink and message hook tests (T56, T63).

Executes exactly the instructions the hook uses and raises on everything else. Memory is sparse: only bytes a test has
written exist, and reading any other byte raises :class:`BadAccess`, so a hook that follows an unchecked pointer fails.
"""

from __future__ import annotations

import struct
from collections.abc import Callable

MASK = 0xFFFFFFFF
VOLATILE_GPRS = (0, *range(3, 13))
NONVOLATILE_GPRS = (1, 2, *range(13, 32))


class BadAccess(Exception):
    pass


class Memory:
    def __init__(self) -> None:
        self.bytes: dict[int, int] = {}
        self.writes: list[tuple[int, bytes]] = []

    def copy(self) -> Memory:
        other = Memory()
        other.bytes = dict(self.bytes)
        return other

    def poke(self, address: int, data: bytes) -> None:
        for index, value in enumerate(data):
            self.bytes[address + index] = value

    def poke_u32(self, address: int, value: int) -> None:
        self.poke(address, struct.pack(">I", value & MASK))

    def read(self, address: int, length: int) -> bytes:
        if address % length:
            raise BadAccess(f"unaligned read at {address:#010x}")
        try:
            return bytes(self.bytes[address + index] for index in range(length))
        except KeyError:
            raise BadAccess(f"read of unmapped memory at {address:#010x}") from None

    def read_u32(self, address: int) -> int:
        return struct.unpack(">I", self.read(address, 4))[0]

    def write(self, address: int, data: bytes) -> None:
        self.read(address, len(data))  # must be mapped
        self.poke(address, data)
        self.writes.append((address, data))


def signed(value: int, bits: int = 32) -> int:
    return value - (1 << bits) if value & 1 << bits - 1 else value


def branch_target(word: int, address: int) -> int | None:
    """Target of ``b``/``bl``/``bc``, or ``None`` for any other instruction."""
    if word >> 26 == 18:
        return address + signed(word & 0x03FFFFFC, 26) & MASK
    if word >> 26 == 16:
        return address + signed(word & 0xFFFC, 16) & MASK
    return None


def written_gprs(word: int) -> list[int]:
    """GPRs an instruction of the supported set writes (for the static register check)."""
    op, d, a = word >> 26, word >> 21 & 31, word >> 16 & 31
    if op in (14, 15, 32, 34, 40):  # addi, addis, lwz, lbz, lhz
        return [d]
    if op in (33, 41):  # lwzu, lhzu
        return [d, a]
    if op in (37, 45):  # stwu, sthu
        return [a]
    if op in (24, 28, 29, 21):  # ori, andi., andis., rlwinm
        return [a]
    if op == 31:
        extended = word >> 1 & 0x3FF
        if extended in (19, 339, 371, 40):  # mfcr, mfspr, mftb, subf
            return [d]
        if extended in (444, 316):  # or, xor
            return [a]
        if extended == 266:  # add
            return [d]
    return []


class Cpu:
    def __init__(self, memory: Memory) -> None:
        self.memory = memory
        self.gpr = [0] * 32
        self.fpr = [0] * 32  # raw single precision bits, only moved, never computed
        self.lr = self.ctr = self.cr = 0
        self.time_base = 0
        self.native: dict[int, Callable[[Cpu], None]] = {}
        self.cache_ops: list[tuple[str, int]] = []

    def call(self, address: int, return_address: int, limit: int = 5000) -> None:
        self.lr = return_address
        pc = address
        for _ in range(limit):
            if pc == return_address:
                return
            if pc in self.native:
                self.native[pc](self)
                pc = self.lr
                continue
            pc = self.step(pc)
        raise AssertionError("hook did not return")

    # --- condition register -------------------------------------------------------------------------------------

    def _bit(self, index: int) -> int:
        return self.cr >> 31 - index & 1

    def _set_field(self, field: int, less: bool, greater: bool, equal: bool) -> None:
        shift = 28 - 4 * field
        self.cr = self.cr & ~(0xF << shift) & MASK | (less << 3 | greater << 2 | equal << 1) << shift

    def _record(self, value: int) -> None:
        value = signed(value)
        self._set_field(0, value < 0, value > 0, value == 0)

    def _condition(self, bo: int, bi: int) -> bool:
        taken = True
        if not bo & 4:
            self.ctr = self.ctr - 1 & MASK
            taken = (self.ctr == 0) == bool(bo & 2)
        if not bo & 16:
            taken = taken and self._bit(bi) == (bo >> 3 & 1)
        return taken

    # --- execution ----------------------------------------------------------------------------------------------

    def step(self, pc: int) -> int:
        word = self.memory.read_u32(pc)
        gpr = self.gpr
        op, d, a, b = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
        immediate, displacement = word & 0xFFFF, signed(word & 0xFFFF, 16)
        base = gpr[a] if a else 0
        address = base + displacement & MASK
        following = pc + 4
        if op == 14:  # addi
            gpr[d] = address
        elif op == 15:  # addis
            gpr[d] = base + (displacement << 16) & MASK
        elif op == 24:  # ori
            gpr[a] = gpr[d] | immediate
        elif op in (28, 29):  # andi. andis.
            gpr[a] = gpr[d] & (immediate << 16 if op == 29 else immediate)
            self._record(gpr[a])
        elif op == 21:  # rlwinm
            shift, begin, end = b, word >> 6 & 31, word >> 1 & 31
            assert begin <= end, "wrapped rlwinm mask"
            mask = (MASK >> begin) & (MASK << 31 - end)
            gpr[a] = (gpr[d] << shift | gpr[d] >> 32 - shift) & mask & MASK
            if word & 1:
                self._record(gpr[a])
        elif op == 10:  # cmplwi
            self._set_field(d >> 2, gpr[a] < immediate, gpr[a] > immediate, gpr[a] == immediate)
        elif op == 11:  # cmpwi
            value = signed(gpr[a])
            self._set_field(d >> 2, value < displacement, value > displacement, value == displacement)
        elif op == 32:  # lwz
            gpr[d] = self.memory.read_u32(address)
        elif op == 33:  # lwzu
            assert a and a != d
            gpr[d] = self.memory.read_u32(address)
            gpr[a] = address
        elif op == 34:  # lbz
            gpr[d] = self.memory.read(address, 1)[0]
        elif op in (36, 37):  # stw stwu
            self.memory.write(address, struct.pack(">I", gpr[d]))
            if op == 37:
                assert a
                gpr[a] = address
        elif op in (40, 41):  # lhz lhzu
            gpr[d] = struct.unpack(">H", self.memory.read(address, 2))[0]
            if op == 41:
                assert a and a != d
                gpr[a] = address
        elif op in (44, 45):  # sth sthu
            self.memory.write(address, struct.pack(">H", gpr[d] & 0xFFFF))
            if op == 45:
                assert a
                gpr[a] = address
        elif op == 38:  # stb
            self.memory.write(address, bytes([gpr[d] & 0xFF]))
        elif op == 48:  # lfs
            self.fpr[d] = self.memory.read_u32(address)
        elif op == 52:  # stfs
            self.memory.write(address, struct.pack(">I", self.fpr[d]))
        elif op == 16:  # bc
            assert not word & 3
            if self._condition(d, a):
                following = branch_target(word, pc)
        elif op == 18:  # b bl
            assert not word & 2
            following = branch_target(word, pc)
            if word & 1:
                self.lr = pc + 4
        elif op == 19 and word >> 1 & 0x3FF == 16:  # bclr
            assert not word & 1
            if self._condition(d, a):
                following = self.lr
        elif op == 19 and word >> 1 & 0x3FF == 193:  # crxor
            self.cr = self.cr & ~(1 << 31 - d) & MASK | (self._bit(a) ^ self._bit(b)) << 31 - d
        elif op == 31:
            self._extended(word, d, a, b)
        else:
            raise NotImplementedError(f"{word:#010x} at {pc:#010x}")
        return following

    def _extended(self, word: int, d: int, a: int, b: int) -> None:
        gpr = self.gpr
        extended = word >> 1 & 0x3FF
        special = word >> 16 & 31 | word >> 6 & 0x3E0
        if word & 1 and extended != 444:
            raise NotImplementedError(f"record form {word:#010x}")
        if extended == 0:  # cmpw
            left, right = signed(gpr[a]), signed(gpr[b])
            self._set_field(d >> 2, left < right, left > right, left == right)
        elif extended == 32:  # cmplw
            self._set_field(d >> 2, gpr[a] < gpr[b], gpr[a] > gpr[b], gpr[a] == gpr[b])
        elif extended == 40:  # subf
            gpr[d] = gpr[b] - gpr[a] & MASK
        elif extended == 266:  # add
            gpr[d] = gpr[a] + gpr[b] & MASK
        elif extended == 444:  # or, or.
            gpr[a] = gpr[d] | gpr[b]
            if word & 1:
                self._record(gpr[a])
        elif extended == 316:  # xor
            gpr[a] = gpr[d] ^ gpr[b]
        elif extended == 19:  # mfcr
            gpr[d] = self.cr
        elif extended == 144:  # mtcrf
            assert word >> 12 & 0xFF == 0xFF
            self.cr = gpr[d]
        elif extended == 339 and special == 8:  # mflr
            gpr[d] = self.lr
        elif extended == 467 and special == 8:  # mtlr
            self.lr = gpr[d]
        elif extended == 467 and special == 9:  # mtctr
            self.ctr = gpr[d]
        elif extended == 371 and special == 268:  # mftb
            gpr[d] = self.time_base & MASK
        elif extended in (54, 86):  # dcbst dcbf
            self.cache_ops.append(("dcbst" if extended == 54 else "dcbf", (gpr[a] if a else 0) + gpr[b] & MASK))
        else:
            raise NotImplementedError(f"{word:#010x}")
