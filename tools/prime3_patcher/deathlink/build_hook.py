"""Assemble hook.s for both regions (T56). Development only, the patch tool ships the finished bytes.

Needs the assembler Keystone (``pip install keystone-engine``, tested with 0.9.2) in a throwaway venv. Neither the
patch tool nor the tests nor CI use it.

    python build_hook.py            print the bytes as they belong into patcher/deathlink_hook.py
    python build_hook.py --check    compare them with the checked-in bytes
"""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "apworld" / "metroidprime3"))

from patcher import deathlink_hook  # noqa: E402


def symbols(region: deathlink_hook.HookRegion) -> dict[str, int]:
    return {
        "ORIGINAL": region.original_routine,
        "WRAPPER": region.damage_wrapper,
        "STATE_MANAGER": region.state_manager,
        "PLAYER_VTABLE": region.player_vtable,
        "TICK_RETURN": region.tick_return,
        "SKIP_POINTER": region.skip_pointer,
        "GAME_STATE_POINTER": region.game_state_pointer,
        "MAILBOX": deathlink_hook.MAILBOX_ADDRESS,
    }


def preprocess(source: str, values: dict[str, int]) -> str:
    """Comments out, symbols and register names to numbers (Keystone takes neither for PowerPC)."""
    lines = []
    for line in source.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        line = re.sub(r"\b([A-Z_]+)@h\b", lambda m: hex(values[m[1]] >> 16), line)
        line = re.sub(r"\b([A-Z_]+)@ha\b", lambda m: hex(values[m[1]] + 0x8000 >> 16), line)
        line = re.sub(r"\b([A-Z_]+)@l\(", lambda m: f"{(values[m[1]] + 0x8000 & 0xFFFF) - 0x8000}(", line)
        line = re.sub(r"\b([A-Z_]+)@l\b", lambda m: hex(values[m[1]] & 0xFFFF), line)
        if call := re.fullmatch(r"bl\s+([A-Z_]+)", line):
            # Keystone 0.9.2 encodes a wrong distance for some absolute targets.
            address = deathlink_hook.CODE_ADDRESS + 4 * sum(not done.endswith(":") for done in lines)
            line = f".long 0x{deathlink_hook.branch_link(address, values[call[1]]).hex()}"
        line = re.sub(r"\br(\d+)\b", r"\1", line)
        lines.append(line)
    return "\n".join(lines) + "\n"


def assemble(region: deathlink_hook.HookRegion) -> bytes:
    import keystone

    assembler = keystone.Ks(keystone.KS_ARCH_PPC, keystone.KS_MODE_PPC32 | keystone.KS_MODE_BIG_ENDIAN)
    source = (HERE / "hook.s").read_text(encoding="utf-8")
    code, _ = assembler.asm(preprocess(source, symbols(region)), deathlink_hook.CODE_ADDRESS)
    return bytes(code)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    ok = True
    for region in deathlink_hook.REGIONS:
        code = assemble(region)
        print(f"{region.game_id}: {len(code)} bytes")
        if args.check:
            ok = ok and code == region.code
            print("  matches the checked-in bytes" if code == region.code else "  DIFFERS from the checked-in bytes")
        else:
            print(textwrap.indent("\n".join(textwrap.wrap(code.hex(" ", 4), 107)), " " * 8))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
