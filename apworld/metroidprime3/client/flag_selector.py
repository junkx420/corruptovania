"""GameState world-table selector for the active flag block, in shadow mode (T44, SPEC E26).

Static evidence (docs/AP_FLAG_BLOCK_T44.md): the current ``CGameState`` (``GS = [version.game_state_pointer]``)
holds a vector of 0x38-byte world records: count at ``GS + 0x18``, capacity at ``GS + 0x1C``, data at
``GS + 0x20``. Each record starts with the MLVL ID (``u64``); ``record + 0x14`` is the pointer to the record's
0x420-byte flag block, i.e. ``W`` of ``flag_block.py``. The current world's record is the one whose MLVL ID equals
``GS + 0x08`` (PAL ``0x800BBA48``, NTSC-U ``0x800BB654``). PAL and NTSC-U Rev 0 use the same layout.

Shadow mode only: the client keeps sending what the signature scan with OR merge finds (E8, E26). This module
resolves the rooted block, validates it with the finder's full signature and plausibility checks and reports how it
differs from the OR result. Every failure of the chain falls back silently (reason string, no exception) except a
lost connection, which the poll loop handles as before.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass
from collections.abc import Callable

from ..location_flags import FLAG_BLOCK_SIZE
from .checks import LocationTable
from .flag_block import OFF_FLAGS, FlagBlockFinder, FlagRead
from .memory import ConnectionLost, MemoryAccess, MemoryAccessError, in_ram

OFF_GS_WORLD_ID = 0x08
OFF_GS_WORLD_COUNT = 0x18
OFF_GS_WORLD_CAPACITY = 0x1C
OFF_GS_WORLD_TABLE = 0x20
WORLD_RECORD_SIZE = 0x38
OFF_RECORD_FLAG_BLOCK = 0x14
MAX_WORLD_RECORDS = 64  # T14 saw count = capacity = 19; anything far above is a torn or foreign read

# fallback reasons (stable strings: they end up in the log)
NO_GAME_STATE = "no GameState pointer"
WORLD_CHANGED = "GameState world differs from the polled world"
BAD_TABLE = "world table count/capacity/pointer implausible"
NOT_IN_TABLE = "world not in the GameState table"
NO_BLOCK_POINTER = "record has no flag block pointer"
BLOCK_INVALID = "rooted block fails the signature check"
BLOCK_IMPLAUSIBLE = "rooted block content implausible"
UNREADABLE = "pointer chain unreadable"


@dataclass(frozen=True)
class RootedRead:
    """Result of one selector resolution. ``address`` is ``None`` when the chain fell back (see ``reason``)."""

    address: int | None
    flags: bytes | None = None
    reason: str = ""
    record: int | None = None  # address of the matching world record


def resolve_rooted_block(memory: MemoryAccess, finder: FlagBlockFinder, game_state: int | None,
                         world_id: int) -> RootedRead:
    """Follow ``GS -> world table -> record(world_id) + 0x14 -> W`` and read the block's flags.

    ``ConnectionLost`` propagates; every other memory error becomes a fallback."""
    try:
        return _resolve(memory, finder, game_state, world_id)
    except ConnectionLost:
        raise
    except MemoryAccessError as exc:
        return RootedRead(None, reason=f"{UNREADABLE}: {exc}")


def _resolve(memory: MemoryAccess, finder: FlagBlockFinder, game_state: int | None, world_id: int) -> RootedRead:
    if game_state is None or game_state % 4 or not in_ram(game_state, OFF_GS_WORLD_TABLE + 4):
        return RootedRead(None, reason=NO_GAME_STATE)
    head = memory.read(game_state + OFF_GS_WORLD_ID, OFF_GS_WORLD_TABLE + 4 - OFF_GS_WORLD_ID)
    current = struct.unpack_from(">Q", head, 0)[0]
    count, capacity, table = struct.unpack_from(">III", head, OFF_GS_WORLD_COUNT - OFF_GS_WORLD_ID)
    if current != world_id:
        return RootedRead(None, reason=WORLD_CHANGED)
    if (not 0 < count <= capacity or capacity > MAX_WORLD_RECORDS or table % 4
            or not in_ram(table, count * WORLD_RECORD_SIZE)):
        return RootedRead(None, reason=BAD_TABLE)
    records = memory.read(table, count * WORLD_RECORD_SIZE)
    for i in range(count):
        offset = i * WORLD_RECORD_SIZE
        if struct.unpack_from(">Q", records, offset)[0] != world_id:
            continue
        record = table + offset
        block = struct.unpack_from(">I", records, offset + OFF_RECORD_FLAG_BLOCK)[0]
        if not in_ram(block):
            return RootedRead(None, reason=NO_BLOCK_POINTER, record=record)
        if not finder.validate(block, world_id):
            return RootedRead(None, reason=BLOCK_INVALID, record=record)
        flags = memory.read(block + OFF_FLAGS, FLAG_BLOCK_SIZE)
        # The block may be freed or reused between the header check and the flag read: check once more.
        if not finder.validate(block, world_id):
            return RootedRead(None, reason=BLOCK_INVALID, record=record)
        if not finder.plausible(flags, world_id):
            return RootedRead(None, reason=BLOCK_IMPLAUSIBLE, record=record)
        return RootedRead(block, flags, record=record)
    return RootedRead(None, reason=NOT_IN_TABLE)


@dataclass(frozen=True)
class ShadowResult:
    """Comparison of the rooted block against the OR result of one poll."""

    outcome: str  # "match", "differs", "fallback", "scan_missing", "rooted_not_in_scan"
    rooted: RootedRead
    only_or: tuple[int, ...] = ()  # pickup indices set in the OR result but not in the rooted block
    only_rooted: tuple[int, ...] = ()  # pickup indices set in the rooted block but not in the OR result
    byte_diff: tuple[int, ...] = ()  # all differing byte indices, relays without a location included

    @property
    def key(self) -> tuple:
        # Relay bytes change often during play: only whether they differ counts as a new outcome, not which.
        return (self.outcome, self.rooted.address, self.rooted.reason, self.only_or, self.only_rooted,
                bool(self.byte_diff))


class SelectorShadow:
    """Computes the rooted block next to the normal OR read and logs differences. Never changes the checks sent.

    Off by default (``enabled``). Logs and records each new outcome once, not every poll."""

    def __init__(self, memory: MemoryAccess, finder: FlagBlockFinder, table: LocationTable, logger: logging.Logger,
                 enabled: bool = False, record: Callable[[dict], None] | None = None) -> None:
        self.memory = memory
        self.finder = finder
        self.table = table
        self.logger = logger
        self.enabled = enabled
        self.record = record
        self.counts: dict[str, int] = {}
        self.last: ShadowResult | None = None
        self._last_key: tuple | None = None

    def reset(self) -> None:
        """Menu/loading/world change: log the next outcome again."""
        self._last_key = None

    def observe(self, world_id: int, game_state: int | None, flag_read: FlagRead | None) -> ShadowResult | None:
        if not self.enabled:
            return None
        try:
            return self._observe(world_id, game_state, flag_read)
        except ConnectionLost:
            raise
        except Exception:  # noqa: BLE001 - the shadow must never affect the poll
            self.logger.debug("[selector] shadow failed", exc_info=True)
            self.counts["error"] = self.counts.get("error", 0) + 1
            return None

    def _observe(self, world_id: int, game_state: int | None, flag_read: FlagRead | None) -> ShadowResult:
        rooted = resolve_rooted_block(self.memory, self.finder, game_state, world_id)
        result = self._compare(world_id, rooted, flag_read)
        self.counts[result.outcome] = self.counts.get(result.outcome, 0) + 1
        self.last = result
        if result.key != self._last_key:
            self._last_key = result.key
            self._report(world_id, game_state, flag_read, result)
        return result

    def _compare(self, world_id: int, rooted: RootedRead, flag_read: FlagRead | None) -> ShadowResult:
        if rooted.address is None or rooted.flags is None:
            return ShadowResult("fallback", rooted)
        if flag_read is None:
            return ShadowResult("scan_missing", rooted, only_rooted=tuple(sorted(
                self.table.collected(world_id, rooted.flags))))
        merged = flag_read.flags
        byte_diff = tuple(i for i in range(FLAG_BLOCK_SIZE) if merged[i] != rooted.flags[i])
        collected_or = self.table.collected(world_id, merged)
        collected_rooted = self.table.collected(world_id, rooted.flags)
        only_or = tuple(sorted(collected_or - collected_rooted))
        only_rooted = tuple(sorted(collected_rooted - collected_or))
        if rooted.address not in flag_read.blocks:
            outcome = "rooted_not_in_scan"
        elif only_or or only_rooted or byte_diff:
            outcome = "differs"
        else:
            outcome = "match"
        return ShadowResult(outcome, rooted, only_or, only_rooted, byte_diff)

    def _report(self, world_id: int, game_state: int | None, flag_read: FlagRead | None,
                result: ShadowResult) -> None:
        world = self.table.world_name(world_id)
        rooted = result.rooted
        where = f"0x{rooted.address:08X}" if rooted.address is not None else "-"
        blocks = ", ".join(f"0x{a:08X}" for a in flag_read.blocks) if flag_read else "none"
        text = f"[selector] {world}: {result.outcome}, rooted {where}, scan [{blocks}]"
        if rooted.reason:
            text += f", fallback: {rooted.reason}"
        if result.only_or or result.only_rooted:
            text += f", locations only in OR {list(result.only_or)}, only rooted {list(result.only_rooted)}"
        elif result.byte_diff:
            text += f", {len(result.byte_diff)} relay byte(s) differ"
        noteworthy = result.only_or or result.only_rooted or result.outcome in ("scan_missing", "rooted_not_in_scan")
        level = logging.WARNING if noteworthy else logging.INFO
        self.logger.log(level, text)
        if self.record is not None:
            self.record({
                "type": "selector_shadow",
                "world": world,
                "world_id": f"0x{world_id:016X}",
                "outcome": result.outcome,
                "game_state": f"0x{game_state:08X}" if game_state is not None else None,
                "record": f"0x{rooted.record:08X}" if rooted.record is not None else None,
                "rooted": f"0x{rooted.address:08X}" if rooted.address is not None else None,
                "reason": rooted.reason,
                "scan_blocks": [f"0x{a:08X}" for a in flag_read.blocks] if flag_read else [],
                "only_or": list(result.only_or),
                "only_rooted": list(result.only_rooted),
                "byte_diff": list(result.byte_diff),
            })

    def status_lines(self) -> list[str]:
        state = "on (shadow, nothing sent from it)" if self.enabled else "off"
        lines = [f"GameState selector: {state}"]
        if self.counts:
            lines.append("Polls by outcome since client start: " + ", ".join(f"{k} {v}" for k, v in sorted(self.counts.items())))
        if self.last is not None:
            rooted = self.last.rooted
            where = f"0x{rooted.address:08X}" if rooted.address is not None else rooted.reason
            lines.append(f"Last: {self.last.outcome}, rooted {where}")
        return lines
