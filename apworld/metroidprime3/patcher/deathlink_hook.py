"""DeathLink hook in ``main.dol`` (T56, SPEC E33/E34, docs/AP_DEATHLINK_T56.md).

Installed only for seeds whose patch data sets ``death_link``. The code bytes are assembled from
``tools/prime3_patcher/deathlink/hook.s`` in the Corruptovania repo (``build_hook.py``). They replace one ``bl`` in the
player tick, live in an unused part of ``.init`` at the same addresses in both regions, and talk to the client through
a 64-byte mailbox. Everything is checked before the first byte is written.

Standard library only, like the rest of the patch tool.
"""

from __future__ import annotations

import dataclasses
import struct
from pathlib import Path

from . import seed_id as seed_id_lib

FREE_START, FREE_END = 0x80005934, 0x80005D34  # zero run in .init, docs/AP_DEATHLINK_T56.md "Free space"
CODE_ADDRESS = 0x80005940
RECORD_ADDRESS = 0x80005CA0  # directly before the mailbox, the code relies on it
MAILBOX_ADDRESS = 0x80005CE0

# Mailbox ABI 1 (big-endian u32, offsets from MAILBOX_ADDRESS). 0x00-0x1F: hook, 0x20-0x3F: client.
MAILBOX_MAGIC = 0x4D33444C  # "M3DL"
MAILBOX_VERSION = 0x00010040  # ABI 1, 0x40 bytes
MAILBOX_SIZE = 0x40
OFF_MAGIC, OFF_VERSION, OFF_LAST_ID, OFF_RESULT = 0x00, 0x04, 0x08, 0x0C
OFF_GATE_FRAMES, OFF_GATE_FRAME, OFF_GATE_FAIL, OFF_GATE_TIME = 0x10, 0x14, 0x18, 0x1C
OFF_REQUEST_ID, OFF_REQUEST_CHECK, OFF_ISSUE_FRAME = 0x20, 0x24, 0x28
RESULT_NONE, RESULT_FIRING, RESULT_ALIVE, RESULT_DEAD, RESULT_EXPIRED = range(5)
GATE_FRAMES = 30
LEASE_FRAMES = 60


def _parameters(record: tuple[int, ...], not_in_hypermode: bool) -> bytes:
    """0x38 bytes damage record, the hook's H11 switch, one unused word."""
    return struct.pack(">16I", *record, int(not_in_hypermode), 0)


# E34: flag 0x4000 in word 0, damage 5.0. All other bytes as in the T54 and T55 debugger calls.
REQUEST_FLAGGED = _parameters((
    0x00104003, 0x40A00000, 0x40A00000, 0x00000000, 0x00000000, 0xC23258B8, 0xFFFFFFFF, 0xFFFFFFFF,
    0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0x00000000, 0x90F3547A,
), not_in_hypermode=False)  # fmt: skip
# Replacement if the flag fails in T56b: no flag, damage 3000.0, and H11 (PS + 0x94C == 0).
REQUEST_FALLBACK = _parameters((
    0x00100003, 0x453B8000, 0x453B8000, 0x00000000, 0x00000000, 0xC23258B8, 0xFFFFFFFF, 0xFFFFFFFF,
    0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0x00000000, 0x90F3547A,
), not_in_hypermode=True)  # fmt: skip
REQUEST = REQUEST_FLAGGED

MAILBOX = struct.pack(">II", MAILBOX_MAGIC, MAILBOX_VERSION).ljust(MAILBOX_SIZE, b"\0")


class DeathLinkHookError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class HookRegion:
    game_id: str
    call_site: int  # bl original_routine in the player tick
    original_routine: int
    damage_wrapper: int
    state_manager: int
    player_vtable: int
    tick: int
    tick_return: int
    skip_pointer: int
    game_state_pointer: int
    call_site_context: bytes  # three words before the call, the call, four words after it
    wrapper_entry: bytes
    code: bytes

    def expected_words(self) -> list[tuple[str, int, bytes]]:
        """What an unmodified executable has at every place the hook changes or relies on."""
        return [
            ("unused .init area", FREE_START, bytes(FREE_END - FREE_START)),
            ("player tick call", self.call_site - 12, self.call_site_context),
            ("player tick entry", self.tick, bytes.fromhex("9421ff60 7c0802a6 900100a4 dbe10090")),
            ("environment damage entry", self.original_routine,
             bytes.fromhex("9421ff80 7c0802a6 90010084 dbe10070 f3e10078 39610070")),
            ("damage wrapper entry", self.damage_wrapper, self.wrapper_entry),
            ("player tick caller", self.tick_return - 4, bytes.fromhex("4e800421 807b0028")),
            ("CPlayer vtable", self.player_vtable + 0x14, struct.pack(">I", self.tick)),
        ]


_WRAPPER_ENTRY = "9421ffb0 7c0802a6 90010054 bf61003c 7cbd2b78 7c7b1b78 7c9c2378 7cdf3378 7cfe3b78 38800001 38600000"

REGIONS = (
    HookRegion(
        game_id="RM3P01",
        call_site=0x801505DC,
        original_routine=0x80156BB8,
        damage_wrapper=0x80276758,
        state_manager=0x805C7570,
        player_vtable=0x80595238,
        tick=0x801504EC,
        tick_return=0x802742F8,
        skip_pointer=0x80680230,
        game_state_pointer=0x80680234,
        call_site_context=bytes.fromhex("fc20f890 7fc3f378 7fe4fb78 480065dd fc20f890 7fc3f378 7fe4fb78 48007fe5"),
        wrapper_entry=bytes.fromhex(_WRAPPER_ENTRY + " 80ad91ac"),
        code=bytes.fromhex("""
        9421ffa0 7c0802a6 90010064 4815126d 7c000026 90010008 9061000c 3d408000 614a5ce0 3cc0805c 60c67570 38a00001
        7c1f3040 40820170 7fc3f378 480002c9 80660028 480002c1 80032184 7c00f040 40820154 38a00002 3c608059 60635238
        801e0000 7c001840 4082013c 38a00003 80610000 48000291 80630000 48000289 80030004 3c608027 606342f8 7c001840
        40820114 38a00004 807e35a0 48000269 88030000 70000080 418200fc 801e3530 5400083d 408200f0 8003000c 2c000000
        408100e4 3c807f80 7c002000 408000d8 800afff8 2c000000 41820014 38a0000b 8003094c 2c000000 408200bc 38a00005
        80660038 48000211 80630034 48000209 80630030 48000201 80030038 74002000 40820094 38a00006 881e34ec 70000020
        41820084 38a00007 800602b4 2c000000 40820074 800602b8 2c000006 40820068 80060354 2c000000 4082005c 38a00008
        3c608068 80630230 480001ad 8803012c 70000020 40820040 38a00009 3c608068 80630234 48000191 80030008 3c804b07
        6084619a 7c002040 40820018 8003000c 3c80b612 60845b33 7c002040 41820008 38a00000 90aa0018 8126029c 39600000
        2c050000 40820048 816a0010 7d8c42e6 806a001c 918a001c 7d836050 806a0014 912a0014 38630001 7c034840 40820010
        3c6000e8 7c0c1840 41800008 39600000 280b001e 40800008 396b0001 916a0010 39000020 7c0a40ac 80ea0020 28070000
        418200d4 800a0024 806a0000 7c633a78 7c001840 408200c0 800a0008 7c003840 418200b4 800a0028 7c004850 2800003c
        41810098 280b001e 4180009c 38000000 900a0010 38000001 900a000c 90ea0008 7c00506c 801e0008 90010010 90010014
        90010018 396affbc 3981001c 3800000e 7c0903a6 840b0004 940c0004 4200fff8 7fe3fb78 38810010 38a10014 38c10018
        38e10020 48270b75 3d408000 614a5ce0 38a00003 807e35a0 48000061 40820014 88030000 70000080 41820008 38a00002
        90aa000c 48000010 38000004 900a000c 90ea0008 7c00506c 80010008 7c0ff120 8061000c 80010064 7c0803a6 38210060
        4e800020 7d8802a6 48000011 7d8803a6 4d820020 4bfffe90 70600003 4c820020 3c038000 3c80017f 6084c000 7c002040
        41800020 3c037000 3c8003ff 6084c000 7c002040 4180000c 4c421182 4e800020 7c000000 4e800020
        """),
    ),
    HookRegion(
        game_id="RM3E01",
        call_site=0x8014FAE8,
        original_routine=0x80156054,
        damage_wrapper=0x80275440,
        state_manager=0x805C4F70,
        player_vtable=0x80592C78,
        tick=0x8014F9F8,
        tick_return=0x80272FE8,
        skip_pointer=0x8067DC08,
        game_state_pointer=0x8067DC0C,
        call_site_context=bytes.fromhex("fc20f890 7fc3f378 7fe4fb78 4800656d fc20f890 7fc3f378 7fe4fb78 48007f75"),
        wrapper_entry=bytes.fromhex(_WRAPPER_ENTRY + " 80ad91a4"),
        code=bytes.fromhex("""
        9421ffa0 7c0802a6 90010064 48150709 7c000026 90010008 9061000c 3d408000 614a5ce0 3cc0805c 60c64f70 38a00001
        7c1f3040 40820170 7fc3f378 480002c9 80660028 480002c1 80032184 7c00f040 40820154 38a00002 3c608059 60632c78
        801e0000 7c001840 4082013c 38a00003 80610000 48000291 80630000 48000289 80030004 3c608027 60632fe8 7c001840
        40820114 38a00004 807e35a0 48000269 88030000 70000080 418200fc 801e3530 5400083d 408200f0 8003000c 2c000000
        408100e4 3c807f80 7c002000 408000d8 800afff8 2c000000 41820014 38a0000b 8003094c 2c000000 408200bc 38a00005
        80660038 48000211 80630034 48000209 80630030 48000201 80030038 74002000 40820094 38a00006 881e34ec 70000020
        41820084 38a00007 800602b4 2c000000 40820074 800602b8 2c000006 40820068 80060354 2c000000 4082005c 38a00008
        3c608068 8063dc08 480001ad 8803012c 70000020 40820040 38a00009 3c608068 8063dc0c 48000191 80030008 3c804b07
        6084619a 7c002040 40820018 8003000c 3c80b612 60845b33 7c002040 41820008 38a00000 90aa0018 8126029c 39600000
        2c050000 40820048 816a0010 7d8c42e6 806a001c 918a001c 7d836050 806a0014 912a0014 38630001 7c034840 40820010
        3c6000e8 7c0c1840 41800008 39600000 280b001e 40800008 396b0001 916a0010 39000020 7c0a40ac 80ea0020 28070000
        418200d4 800a0024 806a0000 7c633a78 7c001840 408200c0 800a0008 7c003840 418200b4 800a0028 7c004850 2800003c
        41810098 280b001e 4180009c 38000000 900a0010 38000001 900a000c 90ea0008 7c00506c 801e0008 90010010 90010014
        90010018 396affbc 3981001c 3800000e 7c0903a6 840b0004 940c0004 4200fff8 7fe3fb78 38810010 38a10014 38c10018
        38e10020 4826f85d 3d408000 614a5ce0 38a00003 807e35a0 48000061 40820014 88030000 70000080 41820008 38a00002
        90aa000c 48000010 38000004 900a000c 90ea0008 7c00506c 80010008 7c0ff120 8061000c 80010064 7c0803a6 38210060
        4e800020 7d8802a6 48000011 7d8803a6 4d820020 4bfffe90 70600003 4c820020 3c038000 3c80017f 6084c000 7c002040
        41800020 3c037000 3c8003ff 6084c000 7c002040 4180000c 4c421182 4e800020 7c000000 4e800020
        """),
    ),
)


def region_for_game_id(game_id: str) -> HookRegion:
    for region in REGIONS:
        if region.game_id == game_id:
            return region
    supported = " and ".join(region.game_id for region in REGIONS)
    raise DeathLinkHookError(f"DeathLink is not supported for {game_id} (supported: {supported} Rev 0)")


def branch_link(source: int, target: int) -> bytes:
    """``bl target`` at address ``source``."""
    distance = target - source
    if distance % 4 or not -0x2000000 <= distance < 0x2000000:
        raise DeathLinkHookError(f"no bl from {source:#x} to {target:#x}")
    return struct.pack(">I", 0x48000001 | distance & 0x03FFFFFC)


def patches(region: HookRegion) -> list[tuple[int, bytes]]:
    """The four changes as ``(address, bytes)``. Nothing else in the DOL is touched."""
    return [
        (CODE_ADDRESS, region.code),
        (RECORD_ADDRESS, REQUEST),
        (MAILBOX_ADDRESS, MAILBOX),
        (region.call_site, branch_link(region.call_site, CODE_ADDRESS)),
    ]


def _read(dol: bytes, address: int, length: int) -> bytes:
    try:
        offset = seed_id_lib.dol_offset_for_address(dol, address, length)
    except (ValueError, struct.error) as error:
        raise DeathLinkHookError(f"DeathLink: address {address:#010x} is not in this main.dol") from error
    data = bytes(dol[offset : offset + length])
    if len(data) != length:
        raise DeathLinkHookError(f"DeathLink: main.dol is truncated (address {address:#010x})")
    return data


def check_original(dol: bytes, region: HookRegion) -> None:
    """Raise unless every place the hook changes or relies on still holds the original bytes."""
    for name, address, expected in region.expected_words():
        found = _read(dol, address, len(expected))
        if found != expected:
            index = next(i for i in range(0, len(expected), 4) if found[i : i + 4] != expected[i : i + 4])
            raise DeathLinkHookError(
                f"DeathLink: unexpected data in main.dol ({name}, {address + index:#010x}: "
                f"found {found[index : index + 4].hex()}, expected {expected[index : index + 4].hex()}). "
                f"DeathLink needs an unmodified {region.game_id} Rev 0 ISO as input."
            )


def install_hook(dol: bytearray, game_id: str) -> None:
    """Install the hook in place. Nothing is written if any check fails."""
    region = region_for_game_id(game_id)
    check_original(dol, region)
    for address, data in patches(region):
        offset = seed_id_lib.dol_offset_for_address(dol, address, len(data))
        dol[offset : offset + len(data)] = data


def install_hook_in_dol_file(path: Path, game_id: str) -> None:
    path = Path(path)
    dol = bytearray(path.read_bytes())
    install_hook(dol, game_id)
    path.write_bytes(dol)


def has_hook(dol: bytes, game_id: str) -> bool:
    """True if exactly this hook (code, record, mailbox, call) is in the DOL."""
    try:
        return all(_read(dol, address, len(data)) == data for address, data in patches(region_for_game_id(game_id)))
    except DeathLinkHookError:
        return False


def is_unhooked(dol: bytes, game_id: str) -> bool:
    """True if the player tick makes its original call (or the region has no hook at all)."""
    try:
        region = region_for_game_id(game_id)
        return _read(dol, region.call_site, 4) == region.call_site_context[12:16]
    except DeathLinkHookError:
        return True


def state_matches(dol: bytes, game_id: str, death_link: bool) -> bool:
    """True if the DOL has exactly the hook state that patch data with this ``death_link`` value would produce."""
    return has_hook(dol, game_id) if death_link else is_unhooked(dol, game_id)
