"""Find the emulator process for ``dolphin-memory-engine`` on Windows (T59).

``dolphin-memory-engine`` (DME) looks for ``Dolphin.exe``, ``DolphinQt2.exe`` or ``DolphinWx.exe``. PrimeHack 1.0.9 is
shipped as ``PrimeHack.exe`` and is not found. DME reads the environment variable ``DME_DOLPHIN_PROCESS_NAME`` once,
at its first process search (the first ``hook()``); when it is set, DME looks for that name (or name + ``.exe``) instead
of its default list, case-sensitive. Checked in T59 with DME 1.3.1 from PyPI: set before the first ``hook()`` it works,
also after the import; set after the first ``hook()`` it is ignored until the client restarts.

So the client lists the running processes before its first hook, picks the emulator and sets the variable only for
PrimeHack (or a Dolphin file name in other letter case). Nothing here reads or writes emulator memory.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from collections.abc import Callable, Iterable, MutableMapping

DME_NAME_VARIABLE = "DME_DOLPHIN_PROCESS_NAME"
DME_DEFAULT_NAMES = ("Dolphin.exe", "DolphinQt2.exe", "DolphinWx.exe")  # DME's own list, exact case
PRIMEHACK_NAMES = ("PrimeHack.exe",)

ProcessLister = Callable[[], "list[str] | None"]


@dataclass(frozen=True)
class EmulatorChoice:
    """Result of ``choose_emulator``.

    ``name``: the executable DME will look for, ``None`` if no emulator runs. ``set_variable``: the client must set
    ``DME_DOLPHIN_PROCESS_NAME`` to ``name`` before the first hook. ``user_override``: the player set the variable
    already; the client leaves it alone."""

    name: str | None
    set_variable: bool = False
    user_override: bool = False


def _lower_set(names: Iterable[str]) -> set[str]:
    return {name.lower() for name in names}


def emulators_in(processes: Iterable[str]) -> list[str]:
    """Running emulator executables (Dolphin family and PrimeHack) in the spelling Windows reports, in list order,
    without duplicates."""
    known = _lower_set(DME_DEFAULT_NAMES) | _lower_set(PRIMEHACK_NAMES)
    found: list[str] = []
    for name in processes:
        if name.lower() in known and name not in found:
            found.append(name)
    return found


def dme_finds(name: str, variable: str | None) -> bool:
    """Whether DME would accept the executable ``name`` (same rule as DME's Windows ``findPID``)."""
    if variable:
        return name in (variable, variable + ".exe")
    return name in DME_DEFAULT_NAMES


def choose_emulator(processes: Iterable[str], variable: str | None) -> EmulatorChoice:
    """Pick the emulator DME should hook. Dolphin's own names come first, so a running ``Dolphin.exe`` behaves exactly
    as before T59. A value the player set in ``DME_DOLPHIN_PROCESS_NAME`` is always kept."""
    if variable:
        return EmulatorChoice(variable, user_override=True)
    found = emulators_in(processes)
    for name in found:
        if name in DME_DEFAULT_NAMES:
            return EmulatorChoice(name)
    dolphin_like = [name for name in found if name.lower() in _lower_set(DME_DEFAULT_NAMES)]
    primehack = [name for name in found if name.lower() in _lower_set(PRIMEHACK_NAMES)]
    for name in primehack + dolphin_like:  # e.g. "PrimeHack.exe" or "dolphin.exe": DME compares case-sensitively
        return EmulatorChoice(name, set_variable=True)
    return EmulatorChoice(None)


def apply_choice(choice: EmulatorChoice, environ: MutableMapping[str, str]) -> None:
    if choice.set_variable and choice.name:
        environ[DME_NAME_VARIABLE] = choice.name


def list_process_names() -> list[str] | None:
    """Executable names of all running processes (Toolhelp32, as DME does it). ``None`` off Windows or on any error,
    never an exception."""
    if sys.platform != "win32":
        return None
    try:
        return _toolhelp_process_names()
    except Exception:  # noqa: BLE001 - only a hint for the player, never fatal
        return None


def _toolhelp_process_names() -> list[str] | None:  # pragma: no cover - Windows API, exercised on Windows only
    import ctypes
    from ctypes import wintypes

    th32cs_snapprocess = 0x00000002
    invalid_handle = ctypes.c_void_p(-1).value

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    if not snapshot or snapshot == invalid_handle:
        return None
    try:
        entry = ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(ProcessEntry32W)
        names: list[str] = []
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            names.append(entry.szExeFile)
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return names
    finally:
        kernel32.CloseHandle(snapshot)
