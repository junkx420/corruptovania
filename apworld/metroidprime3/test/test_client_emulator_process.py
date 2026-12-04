"""T59: the client finds PrimeHack started as ``PrimeHack.exe`` through ``DME_DOLPHIN_PROCESS_NAME``.

``FakeDme`` mimics dolphin-memory-engine 1.3.1 on Windows as checked in T59: the variable is read once, at the first
``hook()``; when set it replaces the default name list; names are compared case-sensitively."""

from __future__ import annotations

import os
import sys
import types
import unittest
import weakref

from ..client import emulator_process as ep
from ..client.memory import MEM1_START, PRIMEHACK_WORKAROUND, ConnectStatus, DolphinMemory

DEFAULTS = ("Dolphin.exe", "DolphinQt2.exe", "DolphinWx.exe")


class FakeDme:
    def __init__(self, environ: dict[str, str]) -> None:
        self.environ = environ
        self.processes: list[str] = []
        self.emulating: set[str] = set()  # executables that emulate a game
        self.game_id = b"RM3P01"
        self.hook_calls = 0
        self.name_read: list[str | None] = []  # the one-time read, as in DME's function-local static
        self.hooked_to: str | None = None

    def _accepts(self, name: str) -> bool:
        wanted = self.name_read[0]
        if wanted:
            return name in (wanted, wanted + ".exe")
        return name in DEFAULTS

    def hook(self) -> None:
        self.hook_calls += 1
        if not self.name_read:
            self.name_read.append(self.environ.get(ep.DME_NAME_VARIABLE))
        for name in self.processes:
            if self._accepts(name):
                self.hooked_to = name if name in self.emulating else None
                return
        self.hooked_to = None

    def un_hook(self) -> None:
        self.hooked_to = None

    def is_hooked(self) -> bool:
        return self.hooked_to is not None

    def read_bytes(self, address: int, size: int) -> bytes:
        assert self.hooked_to is not None
        data = bytearray(0x20)
        data[:6] = self.game_id
        offset = address - MEM1_START
        return bytes(data[offset:offset + size])

    def write_bytes(self, address: int, data: bytes) -> None:  # pragma: no cover - not used here
        raise AssertionError("no writes expected")


def make(processes: list[str] | None, environ: dict[str, str] | None = None, windows: bool = True
         ) -> tuple[DolphinMemory, FakeDme, dict[str, str], list[list[str] | None]]:
    env = {} if environ is None else environ
    dme = FakeDme(env)
    state: list[list[str] | None] = [processes]

    def lister() -> list[str] | None:
        return None if state[0] is None else list(state[0])

    memory = DolphinMemory(dme=dme, process_lister=lister, environ=env, windows=windows)
    if processes is not None:
        dme.processes = processes
    return memory, dme, env, state


def run(memory: DolphinMemory, dme: FakeDme, state: list, processes: list[str], emulating: set[str] | None = None):
    state[0] = processes
    dme.processes = processes
    dme.emulating = set(processes) if emulating is None else emulating
    return memory.connect()


class TestChooseEmulator(unittest.TestCase):
    def test_dolphin_needs_no_variable(self) -> None:
        self.assertEqual(ep.choose_emulator(["explorer.exe", "Dolphin.exe"], None), ep.EmulatorChoice("Dolphin.exe"))

    def test_primehack_sets_the_variable(self) -> None:
        self.assertEqual(ep.choose_emulator(["PrimeHack.exe"], None),
                         ep.EmulatorChoice("PrimeHack.exe", set_variable=True))

    def test_real_spelling_is_kept(self) -> None:
        self.assertEqual(ep.choose_emulator(["primehack.EXE"], None).name, "primehack.EXE")
        self.assertEqual(ep.choose_emulator(["dolphin.exe"], None),
                         ep.EmulatorChoice("dolphin.exe", set_variable=True))

    def test_dolphin_wins_over_primehack(self) -> None:
        self.assertEqual(ep.choose_emulator(["PrimeHack.exe", "DolphinQt2.exe"], None).name, "DolphinQt2.exe")

    def test_nothing_running(self) -> None:
        self.assertEqual(ep.choose_emulator(["explorer.exe", "PrimeHackLauncher.exe"], None), ep.EmulatorChoice(None))

    def test_user_variable_is_kept(self) -> None:
        self.assertEqual(ep.choose_emulator(["PrimeHack.exe"], "MyDolphin"),
                         ep.EmulatorChoice("MyDolphin", user_override=True))

    def test_dme_rule(self) -> None:
        self.assertTrue(ep.dme_finds("Dolphin.exe", None))
        self.assertFalse(ep.dme_finds("PrimeHack.exe", None))
        self.assertTrue(ep.dme_finds("PrimeHack.exe", "PrimeHack"))
        self.assertTrue(ep.dme_finds("PrimeHack.exe", "PrimeHack.exe"))
        self.assertFalse(ep.dme_finds("Dolphin.exe", "PrimeHack.exe"))  # the variable replaces the list
        self.assertFalse(ep.dme_finds("primehack.exe", "PrimeHack.exe"))

    def test_apply_only_when_needed(self) -> None:
        env: dict[str, str] = {}
        ep.apply_choice(ep.EmulatorChoice("Dolphin.exe"), env)
        self.assertEqual(env, {})
        ep.apply_choice(ep.EmulatorChoice("PrimeHack.exe", set_variable=True), env)
        self.assertEqual(env, {ep.DME_NAME_VARIABLE: "PrimeHack.exe"})

    def test_process_list_never_raises(self) -> None:
        names = ep.list_process_names()
        if sys.platform == "win32":
            self.assertIsInstance(names, list)
            self.assertIn(os.path.basename(sys.executable).lower(), [name.lower() for name in names])
        else:
            self.assertIsNone(names)


class TestDolphinMemoryProcessName(unittest.TestCase):
    def test_primehack_is_hooked(self) -> None:
        memory, dme, env, state = make([])
        result = run(memory, dme, state, ["explorer.exe", "PrimeHack.exe"])
        self.assertIs(result.status, ConnectStatus.CONNECTED)
        self.assertEqual(env, {ep.DME_NAME_VARIABLE: "PrimeHack.exe"})
        self.assertEqual(dme.hooked_to, "PrimeHack.exe")
        self.assertIn("PrimeHack.exe", result.message)
        self.assertTrue(result.message.startswith("Connected to Dolphin"))  # the context relies on this prefix

    def test_no_hook_before_an_emulator_runs(self) -> None:
        memory, dme, env, state = make([])
        result = run(memory, dme, state, ["explorer.exe"])
        self.assertIs(result.status, ConnectStatus.NO_DOLPHIN)
        self.assertEqual(result.message, "Dolphin/PrimeHack not found. Please start the emulator.")
        self.assertEqual(dme.hook_calls, 0)  # DME's one-time name read has not happened yet
        self.assertIs(run(memory, dme, state, ["PrimeHack.exe"]).status, ConnectStatus.CONNECTED)
        self.assertEqual(dme.name_read, ["PrimeHack.exe"])

    def test_dolphin_unchanged(self) -> None:
        memory, dme, env, state = make([])
        result = run(memory, dme, state, ["Dolphin.exe"])
        self.assertIs(result.status, ConnectStatus.CONNECTED)
        self.assertEqual(env, {})
        self.assertEqual(result.message, "Connected to Dolphin, game RM3P01 detected.")

    def test_primehack_without_game(self) -> None:
        memory, dme, env, state = make([])
        result = run(memory, dme, state, ["PrimeHack.exe"], emulating=set())
        self.assertIs(result.status, ConnectStatus.NO_GAME)
        self.assertIn("PrimeHack.exe", result.message)
        self.assertIn("same rights", result.message)  # hook refused for an elevated emulator looks the same
        self.assertIs(run(memory, dme, state, ["PrimeHack.exe"]).status, ConnectStatus.CONNECTED)

    def test_both_emulators_running(self) -> None:
        memory, dme, env, state = make([])
        result = run(memory, dme, state, ["PrimeHack.exe", "Dolphin.exe"])
        self.assertIs(result.status, ConnectStatus.CONNECTED)
        self.assertEqual(dme.hooked_to, "Dolphin.exe")
        self.assertEqual(env, {})
        memory.disconnect()
        result = run(memory, dme, state, ["PrimeHack.exe", "Dolphin.exe"], emulating={"PrimeHack.exe"})
        self.assertIs(result.status, ConnectStatus.NO_GAME)  # DME takes Dolphin.exe, which emulates nothing

    def test_name_is_fixed_per_dme_not_per_instance(self) -> None:
        memory, dme, env, state = make([])
        self.assertIs(run(memory, dme, state, ["Dolphin.exe"]).status, ConnectStatus.CONNECTED)
        memory.disconnect()
        second =DolphinMemory(dme=dme, process_lister=lambda: list(state[0]), environ=env, windows=True)
        state[0] = dme.processes = ["PrimeHack.exe"]
        dme.emulating = {"PrimeHack.exe"}
        result = second.connect()
        self.assertIs(result.status, ConnectStatus.NO_DOLPHIN)
        self.assertEqual(env, {})  # no variable that DME would ignore anyway
        self.assertIn("looks for Dolphin.exe", result.message)
        self.assertIn("start it again", result.message)

    def test_dme_module_is_a_weak_key(self) -> None:
        module = types.ModuleType("fake_dme")
        weakref.ref(module)  # the real DME is a module; it must be usable as a weak key

    def test_emulator_switched_after_the_name_was_fixed(self) -> None:
        memory, dme, env, state = make([])
        self.assertIs(run(memory, dme, state, ["Dolphin.exe"]).status, ConnectStatus.CONNECTED)
        memory.disconnect()
        result = run(memory, dme, state, ["PrimeHack.exe"])
        self.assertIs(result.status, ConnectStatus.NO_DOLPHIN)
        self.assertIn("PrimeHack.exe is running", result.message)
        self.assertIn("start it again", result.message)

    def test_user_variable_wins(self) -> None:
        memory, dme, env, state = make([], environ={ep.DME_NAME_VARIABLE: "PrimeHack"})
        result = run(memory, dme, state, ["PrimeHack.exe"])
        self.assertIs(result.status, ConnectStatus.CONNECTED)
        self.assertEqual(env, {ep.DME_NAME_VARIABLE: "PrimeHack"})

    def test_process_list_unavailable(self) -> None:
        memory, dme, env, state = make(None)
        dme.processes = ["PrimeHack.exe"]
        dme.emulating = {"PrimeHack.exe"}
        result = memory.connect()
        self.assertIs(result.status, ConnectStatus.NO_DOLPHIN)
        self.assertEqual(dme.hook_calls, 1)  # hooks as before T59
        self.assertIn(PRIMEHACK_WORKAROUND, result.message)
        dme.processes = ["Dolphin.exe"]
        dme.emulating = {"Dolphin.exe"}
        self.assertIs(memory.connect().status, ConnectStatus.CONNECTED)

    def test_lister_error_is_not_fatal(self) -> None:
        env: dict[str, str] = {}
        dme = FakeDme(env)
        calls = {"n": 0}

        def broken() -> list[str] | None:
            calls["n"] += 1
            if calls["n"] > 1:
                raise OSError("snapshot failed")
            return ["PrimeHack.exe"]

        memory = DolphinMemory(dme=dme, process_lister=broken, environ=env, windows=True)
        dme.processes = ["PrimeHack.exe"]
        result = memory.connect()  # PrimeHack runs but emulates nothing; the note lookup fails
        self.assertIs(result.status, ConnectStatus.NO_DOLPHIN)
        self.assertEqual(result.note, "")

    def test_not_windows(self) -> None:
        def never() -> list[str] | None:
            raise AssertionError("no process list off Windows")

        env: dict[str, str] = {}
        dme = FakeDme(env)
        memory = DolphinMemory(dme=dme, process_lister=never, environ=env, windows=False)
        result = memory.connect()
        self.assertIs(result.status, ConnectStatus.NO_DOLPHIN)
        self.assertEqual(result.note, "")
        self.assertEqual(dme.hook_calls, 1)
        self.assertEqual(env, {})
        dme.processes = ["Dolphin.exe"]
        dme.emulating = {"Dolphin.exe"}
        self.assertIs(memory.connect().status, ConnectStatus.CONNECTED)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
