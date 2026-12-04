"""Build and boot a local PrimeHack 1.0.9 smoke test on Windows."""

from __future__ import annotations

import argparse
import ctypes
import logging
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EMULATOR_NAMES = {"dolphin.exe", "dolphinqt.exe", "dolphinqt2.exe", "dolphinwx.exe", "primehack.exe"}
STARTING_SLOTS = (
    ("Charge Beam", 11, 3),
    ("Morph Ball Bombs", 21, 10),
    ("Morph Ball", 25, 32),
    ("Space Jump Boots", 28, 15),
)
SHOTS_FIRED_SLOT = 63
OFF_CPLAYER_AREA = 0x04  # CEntity area index, verified for Docking Bay 5 on both Rev 0 discs.
DOCKING_BAY_5_LOCATION = 11
POLL_INTERVAL = 0.25


class SmokeFailure(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


class ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
        ("name", wintypes.WCHAR * 260),
    ]


def require_exclusive(kernel, own_pid: int | None = None) -> None:
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(ProcessEntry),
    )
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS, all Windows sessions
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    entry = ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    try:
        if not kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        while True:
            if entry.pid != own_pid and entry.name.lower() in EMULATOR_NAMES:
                raise SmokeFailure("EMULATOR_BUSY", f"{entry.name} PID {entry.pid} is already running")
            if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    raise ctypes.WinError(ctypes.get_last_error())
                break
    finally:
        kernel.CloseHandle(snapshot)


@contextmanager
def exclusive_slot():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    mutex = kernel.CreateMutexW(None, True, r"Global\CorruptovaniaPrimeHackBootSmoke")
    error = ctypes.get_last_error()
    if not mutex:
        raise ctypes.WinError(error)
    try:
        if error == 183:  # ERROR_ALREADY_EXISTS
            raise SmokeFailure("EMULATOR_BUSY", "another boot smoke test holds the PrimeHack slot")
        try:
            require_exclusive(kernel)
            yield kernel
        finally:
            kernel.ReleaseMutex(mutex)
    finally:
        kernel.CloseHandle(mutex)


def copy_runtime(executable: Path, target: Path) -> Path:
    """Copy the installed runtime without its portable user directory or graphics injectors."""
    source = executable.parent
    target.mkdir()
    for entry in ("Sys", "QtPlugins", "Languages"):
        shutil.copytree(source / entry, target / entry)
    for dependency in [source / "qt.conf", *source.glob("Qt*.dll")]:
        shutil.copy2(dependency, target)
    return Path(shutil.copy2(executable, target / "Dolphin.exe"))


def ir_point(x: int, y: int) -> bytes:
    return bytes((x & 0xFF, y & 0xFF, 8 | (x >> 8) << 4 | (y >> 8) << 6))


def write_movie(path: Path, game_id: str) -> None:
    """Write a boot DTM with one Wii Remote and a stationary Nunchuk."""
    samples = 36000
    header = bytearray(256)
    header[:13] = b"DTM\x1a" + game_id.encode("ascii") + bytes((1, 0x10, 0))
    struct.pack_into("<QQ", header, 13, 10800, samples)  # frame and input counts
    struct.pack_into("<Q", header, 129, 1704067200)  # fixed Wii RTC at power-on
    struct.pack_into("<Q", header, 237, 2**63)  # end playback by input count
    nunchuk = bytes((128, 128, 128, 128, 153, 3))
    camera = {
        y: ir_point(448, y) + ir_point(576, y) + b"\xff" * 6
        for y in (245, 285, 384)
    }
    with path.open("wb") as movie:
        movie.write(header)
        for sample in range(samples):
            y = 384
            if sample < 7000:
                # Title and the middle empty slot.
                confirm = sample >= 2000 and sample % 200 < 30
            elif sample < 8500:
                # Choose the third built-in Mii.
                y = 245
                confirm = 7400 <= sample < 7440
            elif sample < 9600:
                # Select the newly created slot.
                confirm = 8600 <= sample < 8640
            else:
                # Move to Play Game before confirming it and Normal difficulty.
                # The later A pulses also confirm that the Power Beam can fire after landing.
                if sample < 15000:
                    y = 285
                confirm = sample >= 10600 and sample % 200 < 30
            # State length, then feature bits (IR points, Nunchuk and optional A button).
            buttons = b"\x15\x01\x00" if confirm else b"\x14"
            state = buttons + camera[y] + nunchuk
            movie.write(bytes((len(state),)) + state)


def write_profile(profile: Path) -> None:
    config = profile / "Config"
    config.mkdir(parents=True)
    (config / "Dolphin.ini").write_text(
        "[Core]\nEnablePrimeHack = False\nInitialPrimeHackRun = True\n"
        "OverclockEnable = False\nEmulationSpeed = 1.5\n"
        "[Analytics]\nPermissionAsked = True\nEnabled = False\n"
        "[Interface]\nPauseOnFocusLost = False\n",
        encoding="ascii",
    )


class LiveSmoke:
    def __init__(self, logger: logging.Logger, timeout: float):
        self.logger = logger
        self.timeout = timeout
        self.step = "setup"

    def wait(self, step, process, kernel, probe):
        self.step = step
        start = time.monotonic()
        last_detail = None
        while True:
            self.check_process(process, kernel)
            result, detail = probe()
            self.check_process(process, kernel)
            elapsed = time.monotonic() - start
            if result:
                self.logger.info("%s OK (%.1fs) %s", step, elapsed, detail)
                return result
            if detail != last_detail:
                self.logger.info("%s waiting: %s", step, detail)
                last_detail = detail
            if elapsed >= self.timeout:
                raise SmokeFailure("TIMEOUT", f"after {elapsed:.1f}s ({detail})")
            time.sleep(min(POLL_INTERVAL, self.timeout - elapsed))

    @staticmethod
    def check_process(process, kernel):
        if (code := process.poll()) is not None:
            raise SmokeFailure(
                "PROCESS_EXITED", f"PrimeHack PID {process.pid} exited with code 0x{code & 0xFFFFFFFF:08X}"
            )
        # The Python Dolphin Memory Engine API selects by emulator name.
        require_exclusive(kernel, process.pid)

    def play(self, process, kernel, memory, game_id, patch):
        from worlds.metroidprime3.client.flag_block import FlagBlockFinder
        from worlds.metroidprime3.client.game import (
            FRONTEND_WORLD_ID,
            OFF_CPLAYER,
            OFF_STATE_MANAGER_PLAYER_HOLDER,
            OFF_WORLD_ID,
            read_game_state,
            slot_address,
        )
        from worlds.metroidprime3.client.memory import ConnectStatus, MemoryAccessError
        from worlds.metroidprime3.client.seed_check import SeedCheck, SeedStatus
        from worlds.metroidprime3.location_flags import LOCATION_DETAILS

        seed_check = SeedCheck()
        _, world_hex, room_hex = patch.starting_location.split()
        world_id = int(world_hex, 16)
        area_index = LOCATION_DETAILS[DOCKING_BAY_5_LOCATION]["area_index"]
        starting_digits = patch.starting_items.split()[1]

        def boot():
            result = memory.connect()
            if result.game_id and result.game_id != game_id.encode("ascii"):
                raise SmokeFailure("WRONG_GAME_ID", f"expected {game_id}, read {result.game_id!r}")
            return result.status is ConnectStatus.CONNECTED, result.status.value

        def seed():
            result = seed_check.update(memory, (patch.seed_name, patch.slot))
            if result.status in (SeedStatus.MISMATCH, SeedStatus.VANILLA):
                found = result.found.hex() if result.found else "vanilla build string"
                raise SmokeFailure("WRONG_SEED_ID", f"expected {patch.seed_id.hex()}, found {found}")
            return result.ok, patch.seed_id.hex() if result.ok else result.status.value

        def new_game():
            state = memory.read_pointer(memory.version.game_state_pointer)
            current = memory.read_u64(state + OFF_WORLD_ID) if state is not None else None
            if current in (None, 0xFFFFFFFFFFFFFFFF, FRONTEND_WORLD_ID):
                return False, "waiting for the new game to leave FrontEnd and load the starting world"
            if current != world_id:
                raise SmokeFailure("WRONG_WORLD", f"expected {world_hex}, read {current:016x}")
            return True, f"world {world_hex}, configured start room {room_hex}"

        def flags():
            result = finder.read_flags(world_id)
            if result is None:
                return False, f"no readable flag block for world {world_hex}"
            blocks = ", ".join(f"0x{address:08X}" for address in result.blocks)
            return True, f"{len(result.flags)} bytes, block(s) {blocks}"

        def player():
            state = read_game_state(memory)
            if not state.ingame:
                return False, state.reason
            if state.world_id != world_id:
                raise SmokeFailure("WRONG_WORLD", f"expected {world_hex}, read {state.world_id:016x}")
            if not state.inventory_valid:
                return False, "CPlayer is valid with PowerBeam.capacity=0"
            shots = memory.read_u32(slot_address(state.player_state, SHOTS_FIRED_SLOT))
            if not shots:
                return False, f"PowerBeam.capacity={state.power_beam_capacity}; waiting for a post-intro shot"
            version = memory.version
            holder = memory.read_pointer(version.cstate_manager_global + OFF_STATE_MANAGER_PLAYER_HOLDER)
            cplayer = memory.read_pointer(holder + OFF_CPLAYER) if holder is not None else None
            if cplayer is None or memory.read_u32(cplayer) != version.cplayer_vtable:
                return False, "CPlayer changed while checking the starting room"
            area = memory.read_u32(cplayer + OFF_CPLAYER_AREA)
            if area != area_index:
                raise SmokeFailure("WRONG_ROOM", f"expected area {area_index} ({room_hex}), read area {area}")
            inventory = []
            for name, digit, slot in STARTING_SLOTS:
                expected = int(starting_digits[digit], 16)
                capacity = memory.read_u32(slot_address(state.player_state, slot) + 4)
                if capacity != expected:
                    raise SmokeFailure("WRONG_STARTING_ITEMS", f"{name} capacity {capacity}, expected {expected}")
                inventory.append(f"{name}={capacity}")
            if not seed()[0] or not flags()[0]:
                return False, "waiting for the verified seed and starting-world flag block"
            return True, (
                f"CPlayer valid, area={area}, PowerBeam.capacity={state.power_beam_capacity}, shots={shots}, "
                + ", ".join(inventory)
            )

        finder = FlagBlockFinder(memory)
        try:
            self.wait("boot", process, kernel, boot)
            self.wait("seed", process, kernel, seed)
            self.wait("new game", process, kernel, new_game)
            self.wait("flag block", process, kernel, flags)
            self.wait("post-intro player", process, kernel, player)
        except MemoryAccessError as error:
            self.check_process(process, kernel)
            raise SmokeFailure("MEMORY_READ_FAILED", str(error)) from error
        finally:
            memory.disconnect()

    def run(self, args, run_dir: Path) -> None:
        sys.path.insert(0, str(args.archipelago))
        from worlds.metroidprime3.client.memory import DolphinMemory
        from worlds.metroidprime3.patcher import build, patch_data

        class ReadOnlyMemory(DolphinMemory):
            def _write(self, address: int, data: bytes) -> None:
                raise RuntimeError("The boot smoke test only reads game RAM")

        memory = ReadOnlyMemory()
        self.step = "patch ISO"
        patch = patch_data.load(args.patch)
        if patch.starting_location.split()[1:] != patch_data.STANDARD_STARTING_LOCATION.split()[1:]:
            raise SmokeFailure("UNSUPPORTED_START", "the T42 input recording covers only G.F.S. Valhalla, Docking Bay 5; "
                               "check other starts with the T66 live checklist (docs/AP_START_LOCATION_T66.md)")
        game = build.read_game_id(args.iso)
        if game not in build.SUPPORTED_GAME_IDS:
            raise SmokeFailure("WRONG_GAME_ID", f"expected RM3P01 or RM3E01, read {game!r}")
        output = run_dir / "patched.iso"
        tools_dir = args.tools or build.default_tools_dir()
        result = build.patch_iso(
            patch, args.iso, output, tools_dir=tools_dir, temp_dir=run_dir,
            progress=self.logger.info, mp3_update=args.regional_patches == "on" and game == "RM3E01",
            disable_deflicker=args.regional_patches == "on",
        )
        self.logger.info(
            "patch ISO OK (%s, regional patches %s, seed %s)", game, args.regional_patches, result.seed_id.hex()
        )
        self.step = "prepare launch"
        executable = copy_runtime(args.primehack, run_dir / "PrimeHack")
        profile = run_dir / "User"
        write_profile(profile)
        movie = run_dir / "boot.dtm"
        write_movie(movie, game)
        with (run_dir / "primehack.log").open("wb") as emulator_log:
            self.step = "launch"
            with exclusive_slot() as kernel:
                process = subprocess.Popen(
                    [str(executable), "-b", "-u", str(profile), "-e", str(output), "-m", str(movie)],
                    cwd=run_dir, stdin=subprocess.DEVNULL, stdout=emulator_log, stderr=subprocess.STDOUT,
                )
                try:
                    self.logger.info("launch PID %s, emulator log %s", process.pid, emulator_log.name)
                    self.play(process, kernel, memory, game, patch)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=10)
                        self.logger.info("Stopped test PID %s", process.pid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archipelago", type=Path, required=True, help="AP checkout with the development APWorld linked in"
    )
    parser.add_argument("--primehack", type=Path, required=True, help="PrimeHack 1.0.9 Dolphin.exe")
    parser.add_argument("--patch", type=Path, required=True, help=".apmp3 or AP patch data JSON")
    parser.add_argument("--iso", type=Path, required=True, help="unmodified standalone Wii ISO (PAL or NTSC-U)")
    parser.add_argument("--run-root", type=Path, required=True, help="output directory outside the checkout")
    parser.add_argument("--regional-patches", choices=("on", "off"), default="on",
                        help="apply PAL Deflicker or NTSC-U MP3Update and Deflicker (default: on)")
    parser.add_argument("--tools", type=Path, help="local toolchain directory (default: existing cache or checkout)")
    parser.add_argument(
        "--step-timeout", type=float, default=120.0, help="maximum seconds per live check (default: 120)"
    )
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("This smoke test requires Windows")
    if not math.isfinite(args.step_timeout) or args.step_timeout <= 0:
        parser.error("--step-timeout must be finite and positive")
    for name in ("archipelago", "primehack", "iso", "patch", "run_root", "tools"):
        if (path := getattr(args, name)) is not None:
            setattr(args, name, path.resolve())
    if any(args.run_root.is_relative_to(path) for path in (REPO, args.archipelago, args.primehack.parent)):
        parser.error("--run-root must be outside the checkouts and PrimeHack installation")
    args.run_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="mp3-boot-", dir=args.run_root))
    tempfile.tempdir = str(run_dir)
    log_path = run_dir / "smoke.log"
    # Keep diagnostics independent of logging configuration loaded by Archipelago worlds.
    logger = logging.Logger("boot_smoke", level=logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S")
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(log_path, encoding="utf-8")):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    smoke = LiveSmoke(logger, args.step_timeout)
    try:
        smoke.run(args, run_dir)
    except SmokeFailure as error:
        logger.error("FAIL [%s] %s: %s | log %s", smoke.step, error.code, error, log_path)
        return 1
    except KeyboardInterrupt:
        logger.error("FAIL [%s] INTERRUPTED | log %s", smoke.step, log_path)
        return 1
    except Exception as error:
        logger.error("FAIL [%s] %s: %s | log %s", smoke.step, type(error).__name__, error, log_path)
        return 1
    logger.info("OK | log %s", log_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
