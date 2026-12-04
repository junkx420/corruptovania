"""In-game message hook in ``main.dol`` (T63, SPEC E39, docs/AP_INGAME_MESSAGES_T63.md).

Installed only for seeds whose patch data sets ``ingame_messages``. The code bytes are assembled from
``tools/prime3_patcher/messages/hook.s`` in the Corruptovania repo (``build_hook.py``). They replace the ``bl`` that
follows the DeathLink call site in the player tick, live in an unused part of ``.init`` at the same addresses in both
regions, and show a text the client wrote as data through the game's own ``DisplayHudMemo``. The client never writes
code. Everything is checked before the first byte is written.

Standard library only, like the rest of the patch tool.
"""

from __future__ import annotations

import dataclasses
import struct
from collections.abc import Callable
from pathlib import Path

from . import seed_id as seed_id_lib

# Zero runs in .init (docs/AP_INGAME_MESSAGES_T62.md section 4, same addresses in both regions)
CODE_START, CODE_END = 0x80004B34, 0x80004D34
DATA_START, DATA_END = 0x80005568, 0x80005734
CODE_ADDRESS = CODE_START  # the code fills the whole run
MAILBOX_ADDRESS = 0x80005580
TEXT_ADDRESS = MAILBOX_ADDRESS + 0x40  # UTF-16BE, written by the client while the HUD does not hold it (gate G3)
TEXT_SIZE = 0x100
MAX_CHARS = TEXT_SIZE // 2 - 1  # UTF-16 units before the terminating NUL

# Mailbox ABI 1 (big-endian u32, offsets from MAILBOX_ADDRESS). 0x00-0x1F: hook, 0x20-0x3F: client.
MAILBOX_MAGIC = 0x4D33544D  # "M3TM"
MAILBOX_VERSION = 0x00010040  # ABI 1, 0x40 bytes
MAILBOX_SIZE = 0x40
OFF_MAGIC, OFF_VERSION, OFF_LAST_ID, OFF_RESULT = 0x00, 0x04, 0x08, 0x0C
OFF_GATE_FAIL, OFF_SHOWN_FRAME, OFF_SHOWN_COUNT = 0x10, 0x14, 0x18
OFF_REQUEST_ID, OFF_REQUEST_CHECK, OFF_ISSUE_FRAME, OFF_DURATION = 0x20, 0x24, 0x28, 0x2C
RESULT_NONE, RESULT_SHOWN, RESULT_EXPIRED = range(3)
LEASE_FRAMES = 300
MIN_DURATION, MAX_DURATION, DEFAULT_DURATION = 1.0, 10.0, 4.0

# gate_fail values (diagnostics only): G1 HUD, G2 memo window and pane, G3 memo timer, G4 active message or deferred
# hint memo, G5 cinematic (T55 H5), G6 state (H7), G7 skip (H8)
GATE_OPEN, GATE_HUD, GATE_PANE, GATE_MEMO, GATE_BUSY, GATE_CINEMATIC, GATE_STATE, GATE_SKIP = range(8)

MAILBOX = struct.pack(">II", MAILBOX_MAGIC, MAILBOX_VERSION).ljust(MAILBOX_SIZE, b"\0")

# CSamusHud fields read by the hook and the client (docs/AP_INGAME_MESSAGES_T63.md "Gates"). The memo timer is a
# region value (HookRegion.memo_timer_offset).
HUD_WINDOW, HUD_PANE, HUD_MEMO_TEXT, HUD_DEFERRED_HINT, HUD_ACTIVE_MESSAGE = 0x228, 0x22C, 0x460, 0x46C, 0x614
HUD_EXTENT = 0x620


class MessageHookError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class HookRegion:
    game_id: str
    call_site: int  # bl original_routine in the player tick, 16 bytes after the DeathLink call site
    original_routine: int
    display_hud_memo: int
    memo_timer_offset: int  # CSamusHud memo timer, f32. PAL is 4 bytes further than NTSC-U (T63 static check)
    state_manager: int
    samus_hud_pointer: int
    skip_pointer: int
    call_site_context: bytes  # three words before the call, the call, four words after it
    display_entry: bytes
    original_entry: bytes
    code: bytes

    def expected_words(self) -> list[tuple[str, int, bytes]]:
        """What an unmodified executable has at every place the hook changes or relies on."""
        return [
            ("unused .init area (code)", CODE_START, bytes(CODE_END - CODE_START)),
            ("unused .init area (data)", DATA_START, bytes(DATA_END - DATA_START)),
            ("player tick call", self.call_site - 12, self.call_site_context),
            ("called routine entry", self.original_routine, self.original_entry),
            ("DisplayHudMemo entry", self.display_hud_memo, self.display_entry),
        ]


    def hud_busy(self, read: Callable[[int, int], bytes]) -> bool:
        """Gates G2 to G5 of the hook, for the client. ``read(offset, size)`` reads from the CSamusHud."""
        window, pane = struct.unpack(">II", read(HUD_WINDOW, 8))
        timer, = struct.unpack(">I", read(self.memo_timer_offset, 4))
        text, = struct.unpack(">I", read(HUD_MEMO_TEXT, 4))
        hint, = struct.unpack(">I", read(HUD_DEFERRED_HINT, 4))
        return (not window or not pane or timer != 0 or text == TEXT_ADDRESS or hint != 0
                or read(HUD_ACTIVE_MESSAGE, 1)[0] != 0)


_ORIGINAL_ENTRY = bytes.fromhex("9421ffd0 7c0802a6 90010034 dbe10020 f3e10028 ffe00890 93e1001c 93c10018")
_DISPLAY_ENTRY = "7c661b78 7c852378 2c000000 4d820020 7c030378 7cc43378"

REGIONS = (
    HookRegion(
        game_id="RM3P01",
        call_site=0x801505EC,
        original_routine=0x801585D0,
        display_hud_memo=0x801C72E0,
        memo_timer_offset=0x264,
        state_manager=0x805C7570,
        samus_hud_pointer=0x8067E70C,
        skip_pointer=0x80680230,
        call_site_context=bytes.fromhex("fc20f890 7fc3f378 7fe4fb78 48007fe5 fc20f890 7fc3f378 7fe4fb78 480024c9"),
        display_entry=bytes.fromhex("800dbf4c " + _DISPLAY_ENTRY + " 48000b80"),
        original_entry=_ORIGINAL_ENTRY,
        code=bytes.fromhex("""
        9421fef0 7c0802a6 90010114 48153a91 3cc0805c 60c67570 7c1f3040 408201b8 3d408000 614a5580 39000020 7c0a40ac
        80ea0020 28070000 4182019c 800a0024 806a0000 7c633a78 7c001840 40820188 800a0008 7c003840 4182017c 8126029c
        800a0028 7c004850 2800012c 41810158 38a00001 3c608068 8063e70c 48000169 38a00002 80030228 2c000000 4182009c
        8003022c 2c000000 41820090 38a00003 80030264 2c000000 40820080 38a00004 88030614 8083046c 7c002379 4082006c
        38a00005 80660038 4800011d 80630034 48000115 80630030 4800010d 80030038 74002000 40820044 38a00006 800602b4
        80660354 7c001b79 40820030 800602b8 2c000006 40820024 38a00007 3c608068 80630230 480000d1 8803012c 70000020
        40820008 38a00000 90aa0010 2c050000 408200a0 38000001 900a000c 912a0014 90ea0008 7c00506c 38000000 b00a013e
        396a003e a40b0002 2c000000 4082fff8 398a0040 7c8c5850 5484f87e 91810008 9001000c 90810010 9001001c 900100f8
        806a002c 3c03c080 3c8001a0 7c002040 40810008 3c604080 90610018 38000001 90010024 90010028 3c003f99 6000999a
        9001002c 38610008 38810018 481c25f1 48000014 38000002 900a000c 90ea0008 7c00506c 80010114 7c0803a6 38210110
        4e800020 70600003 4082ff40 5464843e 38848000 2804017f 4d800020 4bffff2c
        """),
    ),
    HookRegion(
        game_id="RM3E01",
        call_site=0x8014FAF8,
        original_routine=0x80157A6C,
        display_hud_memo=0x801C6480,
        memo_timer_offset=0x260,
        state_manager=0x805C4F70,
        samus_hud_pointer=0x8067C0E4,
        skip_pointer=0x8067DC08,
        call_site_context=bytes.fromhex("fc20f890 7fc3f378 7fe4fb78 48007f75 fc20f890 7fc3f378 7fe4fb78 4800245d"),
        display_entry=bytes.fromhex("800dbf24 " + _DISPLAY_ENTRY + " 48000aa4"),
        original_entry=_ORIGINAL_ENTRY,
        code=bytes.fromhex("""
        9421fef0 7c0802a6 90010114 48152f2d 3cc0805c 60c64f70 7c1f3040 408201b8 3d408000 614a5580 39000020 7c0a40ac
        80ea0020 28070000 4182019c 800a0024 806a0000 7c633a78 7c001840 40820188 800a0008 7c003840 4182017c 8126029c
        800a0028 7c004850 2800012c 41810158 38a00001 3c608068 8063c0e4 48000169 38a00002 80030228 2c000000 4182009c
        8003022c 2c000000 41820090 38a00003 80030260 2c000000 40820080 38a00004 88030614 8083046c 7c002379 4082006c
        38a00005 80660038 4800011d 80630034 48000115 80630030 4800010d 80030038 74002000 40820044 38a00006 800602b4
        80660354 7c001b79 40820030 800602b8 2c000006 40820024 38a00007 3c608068 8063dc08 480000d1 8803012c 70000020
        40820008 38a00000 90aa0010 2c050000 408200a0 38000001 900a000c 912a0014 90ea0008 7c00506c 38000000 b00a013e
        396a003e a40b0002 2c000000 4082fff8 398a0040 7c8c5850 5484f87e 91810008 9001000c 90810010 9001001c 900100f8
        806a002c 3c03c080 3c8001a0 7c002040 40810008 3c604080 90610018 38000001 90010024 90010028 3c003f99 6000999a
        9001002c 38610008 38810018 481c1791 48000014 38000002 900a000c 90ea0008 7c00506c 80010114 7c0803a6 38210110
        4e800020 70600003 4082ff40 5464843e 38848000 2804017f 4d800020 4bffff2c
        """),
    ),
)


def region_for_game_id(game_id: str) -> HookRegion:
    for region in REGIONS:
        if region.game_id == game_id:
            return region
    supported = " and ".join(region.game_id for region in REGIONS)
    raise MessageHookError(f"In-game messages are not supported for {game_id} (supported: {supported} Rev 0)")


def branch_link(source: int, target: int) -> bytes:
    """``bl target`` at address ``source``."""
    distance = target - source
    if distance % 4 or not -0x2000000 <= distance < 0x2000000:
        raise MessageHookError(f"no bl from {source:#x} to {target:#x}")
    return struct.pack(">I", 0x48000001 | distance & 0x03FFFFFC)


def patches(region: HookRegion) -> list[tuple[int, bytes]]:
    """The three changes as ``(address, bytes)``. Nothing else in the DOL is touched; the text buffer stays zero."""
    return [
        (CODE_ADDRESS, region.code),
        (MAILBOX_ADDRESS, MAILBOX),
        (region.call_site, branch_link(region.call_site, CODE_ADDRESS)),
    ]


def _read(dol: bytes, address: int, length: int) -> bytes:
    try:
        offset = seed_id_lib.dol_offset_for_address(dol, address, length)
    except (ValueError, struct.error) as error:
        raise MessageHookError(f"In-game messages: address {address:#010x} is not in this main.dol") from error
    data = bytes(dol[offset : offset + length])
    if len(data) != length:
        raise MessageHookError(f"In-game messages: main.dol is truncated (address {address:#010x})")
    return data


def check_original(dol: bytes, region: HookRegion) -> None:
    """Raise unless every place the hook changes or relies on still holds the original bytes."""
    for name, address, expected in region.expected_words():
        found = _read(dol, address, len(expected))
        if found != expected:
            index = next(i for i in range(0, len(expected), 4) if found[i : i + 4] != expected[i : i + 4])
            raise MessageHookError(
                f"In-game messages: unexpected data in main.dol ({name}, {address + index:#010x}: "
                f"found {found[index : index + 4].hex()}, expected {expected[index : index + 4].hex()}). "
                f"In-game messages need an unmodified {region.game_id} Rev 0 ISO as input."
            )


def install_hook(dol: bytearray, game_id: str) -> None:
    """Install the hook in place. Nothing is written if any check fails. Install the DeathLink hook first: its own
    check covers this call site as an unchanged word."""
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
    """True if exactly this hook (code, mailbox, call) is in the DOL."""
    try:
        return all(_read(dol, address, len(data)) == data for address, data in patches(region_for_game_id(game_id)))
    except MessageHookError:
        return False


def is_unhooked(dol: bytes, game_id: str) -> bool:
    """True if the player tick makes its original call here (or the region has no hook at all)."""
    try:
        region = region_for_game_id(game_id)
        return _read(dol, region.call_site, 4) == region.call_site_context[12:16]
    except MessageHookError:
        return True


def state_matches(dol: bytes, game_id: str, ingame_messages: bool) -> bool:
    """True if the DOL has exactly the hook state that patch data with this ``ingame_messages`` value would produce."""
    return has_hook(dol, game_id) if ingame_messages else is_unhooked(dol, game_id)
