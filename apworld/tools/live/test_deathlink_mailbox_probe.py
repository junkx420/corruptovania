"""Offline tests for the DeathLink mailbox probe (T56b): what it writes, and when it refuses to write."""

from __future__ import annotations

import json
import random
import struct

import deathlink_mailbox_probe as mp
import deathlink_probe as probe
import pytest
from deathlink_mailbox_probe import ProbeError, Session, hook
from energy_probe import BUILDS

GAMES = sorted(BUILDS)
SEED = bytes(range(16))
HOLDER, PLAYER, GS, PS = 0x80A00000, 0x80B00000, 0x80C00000, 0x80C80000
CAMERA, SKIP = 0x80D00000, 0x80E00000
VALHALLA = 0xC133F919C108BDF9
CLIENT_LINE = range(hook.MAILBOX_ADDRESS + 0x20, hook.MAILBOX_ADDRESS + 0x2C)


class Game:
    """Sparse memory, a clock, and the hook's behaviour once per frame (docs/AP_DEATHLINK_T56.md)."""

    def __init__(self, game_id: bytes) -> None:
        self.game_id, self.build = game_id, BUILDS[game_id]
        self.region = hook.region_for_game_id(game_id.decode())
        self.manager = self.build.player_holder_pointer - 0x28
        self.data: dict[int, int] = {}
        self.writes: list[tuple[int, bytes]] = []
        self.time = 0.0
        self.pending_frames = 0.0
        self.paused = self.gates_open_for_hook = False
        self.hits: list[int] = []
        self.lethal = True
        self.on_frame = lambda: None
        self.poke(0x80000000, game_id + b"\0\0")
        text = self.build.build_string
        self.poke(self.build.build_address, text[:6] + SEED + text[22:])
        for addresses, words in ((probe.ANCHORS[game_id], probe.ANCHOR_WORDS),):
            for address, value in zip(addresses, words, strict=True):
                self.put(address, value)
        for offset in probe.FILTER_OFFSETS:
            self.poke(probe.FILTERS[game_id] + offset, probe.FILTER_BYTES["on"])
        for address, data in hook.patches(self.region):
            self.poke(address, data)
        for address, value in (
            (self.manager + 0x28, HOLDER), (HOLDER + 0x2184, PLAYER), (PLAYER, self.build.player_vtable),
            (PLAYER + 4, 4), (PLAYER + 0x35A0, PS), (self.build.game_state_pointer, GS), (GS + 8, VALHALLA >> 32),
            (GS + 12, VALHALLA & 0xFFFFFFFF), (GS + 0x24, PS), (probe.SKIP_POINTER[game_id], SKIP),
            (self.manager + 0x38, 0x80D10000), (0x80D10034, 0x80D20000), (0x80D20030, CAMERA), (CAMERA + 0x38, 1),
            (self.manager + 0x29C, 1000), (self.manager + 0x2B8, 6), (PLAYER + 0x34EC, 0x38000000),
            (PS, 0x86000000), (PS + 0x0C, 0x42C60000), (PS + 0x58, 1),
        ):
            self.put(address, value)
        self.gates_open_for_hook = True

    def poke(self, address: int, data: bytes) -> None:
        for offset, byte in enumerate(data):
            self.data[address + offset] = byte

    def put(self, address: int, value: int) -> None:
        self.poke(address, struct.pack(">I", value & 0xFFFFFFFF))

    def get(self, address: int) -> int:
        return struct.unpack(">I", self.read_bytes(address, 4))[0]

    def mail(self, offset: int) -> int:
        return self.get(hook.MAILBOX_ADDRESS + offset)

    def set_mail(self, offset: int, value: int) -> None:
        self.put(hook.MAILBOX_ADDRESS + offset, value)

    # dolphin_memory_engine interface
    def is_hooked(self) -> bool:
        return True

    def read_bytes(self, address: int, size: int) -> bytes:
        assert 0x80000000 <= address <= 0x81800000 - size, hex(address)
        return bytes(self.data.get(address + offset, 0) for offset in range(size))

    def write_bytes(self, address: int, data: bytes) -> None:
        self.writes.append((address, bytes(data)))
        self.poke(address, data)

    # time
    def clock(self) -> float:
        return self.time

    def sleep(self, seconds: float) -> None:
        self.time += seconds
        if self.paused:
            return
        self.pending_frames += seconds * 60
        while self.pending_frames >= 1:
            self.pending_frames -= 1
            self.frame()

    def frame(self) -> None:
        frame = self.get(self.manager + 0x29C)
        count = min(self.mail(hook.OFF_GATE_FRAMES) + 1, 30) if self.gates_open_for_hook else 0
        self.set_mail(hook.OFF_GATE_FRAMES, count)
        self.set_mail(hook.OFF_GATE_FAIL, 0 if self.gates_open_for_hook else 5)
        identifier = self.mail(hook.OFF_REQUEST_ID)
        if (identifier and self.mail(hook.OFF_REQUEST_CHECK) == identifier ^ hook.MAILBOX_MAGIC
                and identifier != self.mail(hook.OFF_LAST_ID)):
            if (frame - self.mail(hook.OFF_ISSUE_FRAME)) & 0xFFFFFFFF > hook.LEASE_FRAMES:
                self.set_mail(hook.OFF_LAST_ID, identifier)
                self.set_mail(hook.OFF_RESULT, hook.RESULT_EXPIRED)
            elif count >= 30:
                self.hits.append(identifier)
                self.set_mail(hook.OFF_LAST_ID, identifier)
                self.set_mail(hook.OFF_RESULT, hook.RESULT_DEAD if self.lethal else hook.RESULT_ALIVE)
                self.set_mail(hook.OFF_GATE_FRAMES, 0)
                if self.lethal:
                    self.put(PS, 0x06000000)
                    self.gates_open_for_hook = False
        self.put(self.manager + 0x29C, frame + 1)
        self.on_frame()


@pytest.fixture(params=GAMES, ids=lambda game: game.decode())
def game(request) -> Game:
    return Game(request.param)


def make(game: Game, log_dir=None) -> Session:
    return Session(game, game.game_id, SEED, "on", log_dir, game.clock, game.sleep, random.Random(3), lambda text: None)


def test_request_fires_once_and_writes_only_the_client_line(game, tmp_path):
    session = make(game, tmp_path)
    game.sleep(1)
    result = session.request("standing", 2)
    assert len(game.hits) == 1 and result["consumed"]["result"] == hook.RESULT_DEAD
    assert result["alive_clear_s"] is not None
    assert all(address in CLIENT_LINE and len(data) == 4 for address, data in game.writes)
    offsets = [address - hook.MAILBOX_ADDRESS for address, _ in game.writes]
    publish = [hook.OFF_ISSUE_FRAME, hook.OFF_REQUEST_CHECK, hook.OFF_REQUEST_ID]
    assert offsets == publish + [hook.OFF_REQUEST_ID, hook.OFF_REQUEST_CHECK, hook.OFF_ISSUE_FRAME]
    assert game.writes[3][1] == bytes(4)  # withdrawn with the ID first
    identifier = game.hits[0]
    assert struct.unpack(">I", game.writes[1][1])[0] == identifier ^ hook.MAILBOX_MAGIC
    assert json.loads((tmp_path / "requests.jsonl").read_text())["id"] == f"{identifier:#010x}"
    assert list(tmp_path.glob("follow-standing-*.csv"))


def test_ids_are_never_reused(game, tmp_path):
    (tmp_path / "used_ids.txt").write_text("00000001\n00000002\n")

    class Rng:
        values = iter((1, 2, 7, 8))

        def randrange(self, start, stop):
            assert (start, stop) == (1, 1 << 32)
            return next(self.values)

    session = make(game, tmp_path)
    session.rng = Rng()
    game.set_mail(hook.OFF_LAST_ID, 7)
    assert session.new_id() == 8
    game.lethal = False
    session.rng = random.Random(1)
    game.sleep(1)
    session.request("first", 1)
    assert f"{game.hits[0]:08x}" in (tmp_path / "used_ids.txt").read_text()
    assert game.hits[0] in make(game, tmp_path).used


BROKEN = {
    "disc": lambda g: g.poke(0x80000000, b"RM3J01"),
    "revision": lambda g: g.poke(0x80000007, b"\1"),
    "seed": lambda g: g.poke(g.build.build_address + 6, b"\xff"),
    "deflicker": lambda g: g.poke(probe.FILTERS[g.game_id], b"\1"),
    "code": lambda g: g.poke(hook.CODE_ADDRESS + 0x100, b"\x12"),
    "record": lambda g: g.poke(hook.RECORD_ADDRESS + 1, b"\x99"),
    "call": lambda g: g.put(g.region.call_site, 0x48000001),
    "magic": lambda g: g.set_mail(hook.OFF_MAGIC, 0),
    "version": lambda g: g.set_mail(hook.OFF_VERSION, 0x00020040),
    "free space": lambda g: g.poke(hook.FREE_END - 1, b"\1"),
    "reserved word": lambda g: g.set_mail(0x2C, 1),
}


@pytest.mark.parametrize("name", BROKEN)
@pytest.mark.parametrize("action", ["request", "expired", "closed", "hold", "withdraw"])
def test_refuses_to_write_if_anything_differs(game, name, action):
    session = make(game)
    game.sleep(1)
    BROKEN[name](game)
    with pytest.raises(ProbeError):
        if action == "request":
            session.request("x", 1)
        elif action == "hold":
            session.hold(1)
        elif action == "withdraw":
            session.verify()  # the command verifies before it withdraws
            session.withdraw()
        else:
            session.case(action, 1)
    assert not game.writes


def old_savestate(game: Game) -> None:
    game.poke(hook.FREE_START, bytes(hook.FREE_END - hook.FREE_START))
    game.poke(game.region.call_site, game.region.call_site_context[12:16])


def test_savestate_without_hook_is_recognised(game):
    old_savestate(game)
    with pytest.raises(ProbeError, match="No DeathLink hook"):
        make(game).verify()


def test_savestate_without_hook_loaded_while_a_request_is_open(game):
    session = make(game)
    game.sleep(1)
    game.gates_open_for_hook = False
    game.on_frame = lambda: old_savestate(game) if game.mail(hook.OFF_REQUEST_ID) else None
    with pytest.raises(ProbeError, match="No DeathLink hook"):
        session.request("x", 2)
    assert len(game.writes) == 3  # published before, nothing written afterwards


CLOSED = {
    "dead": lambda g: g.put(PS, 0x06000000),
    "timer": lambda g: g.put(PLAYER + 0x3530, 0x3C888889),
    "energy zero": lambda g: g.put(PS + 0x0C, 0),
    "energy nan": lambda g: g.put(PS + 0x0C, 0x7FC00000),
    "cinematic": lambda g: g.put(CAMERA + 0x38, 0x20000000),
    "cockpit": lambda g: g.put(PLAYER + 0x34EC, 0x18000000),
    "scan text": lambda g: g.put(g.manager + 0x2B4, 1),
    "loading": lambda g: g.put(g.manager + 0x2B8, 5),
    "pause": lambda g: g.put(g.manager + 0x354, 1),
    "skipping": lambda g: g.poke(SKIP + 0x12C, b"\x20"),
    "Phaaze": lambda g: (g.put(GS + 8, mp.PHAAZE >> 32), g.put(GS + 12, mp.PHAAZE & 0xFFFFFFFF)),
    "title": lambda g: g.put(HOLDER + 0x2184, 0),
    "area unset": lambda g: g.put(PLAYER + 4, 0xFFFFFFFF),
    "player state mismatch": lambda g: g.put(PLAYER + 0x35A0, PS + 0x1000),
    "stalled": lambda g: setattr(g, "paused", True),
}


@pytest.mark.parametrize("name", CLOSED)
def test_regular_request_needs_active_play(game, name):
    session = make(game)
    game.sleep(1)
    CLOSED[name](game)
    with pytest.raises(ProbeError):
        session.request("x", 1)
    assert not game.writes


def test_frame_counter_must_not_go_back_or_jump(game):
    for jump in (-500, 5000):
        session = make(game)
        game.sleep(1)
        done = []

        def once(jump=jump, done=done):
            if not done:
                done.append(1)
                game.put(game.manager + 0x29C, game.get(game.manager + 0x29C) + jump)

        game.on_frame = once
        with pytest.raises(ProbeError, match="frame counter"):
            session.request("x", 1)
    assert not game.writes


def test_untaken_request_is_withdrawn_after_one_poll(game):
    session = make(game)
    game.sleep(1)
    game.gates_open_for_hook = False  # the hook sees a closed gate the probe does not
    result = session.request("x", 2)
    assert not game.hits and result["consumed"] is None
    assert mp.POLL <= result["withdrawn_s"] < mp.POLL + 0.1
    assert game.mail(hook.OFF_REQUEST_ID) == 0


def test_request_is_withdrawn_after_an_error(game, monkeypatch):
    session = make(game)
    game.sleep(1)
    game.gates_open_for_hook = False
    original, calls = session.snapshot, []

    def snapshot():
        calls.append(1)
        if len(calls) > 10:
            raise KeyboardInterrupt
        return original()

    monkeypatch.setattr(session, "snapshot", snapshot)
    with pytest.raises(KeyboardInterrupt):
        session.request("x", 2)
    assert game.mail(hook.OFF_REQUEST_ID) == 0 and len(game.writes) == 6


def test_second_request_is_refused_while_one_is_open(game):
    session = make(game)
    game.set_mail(hook.OFF_REQUEST_ID, 5)
    with pytest.raises(ProbeError, match="already"):
        session.publish(6, 1000)
    assert not game.writes


@pytest.mark.parametrize("kind, result", [("expired", hook.RESULT_EXPIRED), ("future", hook.RESULT_EXPIRED),
                                          ("half-written", None)])
def test_cases_without_a_hit(game, kind, result):
    session = make(game)
    game.sleep(1)
    outcome = session.case(kind, 2)
    assert not game.hits and game.mail(hook.OFF_REQUEST_ID) == 0
    assert (outcome["consumed"] or {}).get("result") == result


def test_same_id_case(game):
    session = make(game)
    game.sleep(1)
    with pytest.raises(ProbeError, match="No ID"):
        session.case("same-id", 1)
    game.lethal = False
    session.request("x", 2)
    outcome = session.case("same-id", 2)
    assert len(game.hits) == 1 and outcome["consumed"] is None and outcome["lowest_count"] == 30


def test_withdrawn_and_below_wait_for_a_restarted_count(game):
    session = make(game)
    game.sleep(1)
    game.lethal = False
    restarted = []

    def restart():
        if game.time > 3 and not restarted:
            restarted.append(1)
            game.set_mail(hook.OFF_GATE_FRAMES, 0)

    game.on_frame = restart
    outcome = session.case("withdrawn", 2)
    assert restarted and not game.hits and outcome["consumed"] is None
    restarted.clear()
    result = session.request("count", 2, below=10)
    assert len(game.hits) == 1 and result["consumed"]["after_s"] > 0.2


def test_below_gives_up_without_writing(game):
    session = make(game)
    game.sleep(1)
    with pytest.raises(ProbeError, match="not restarted"):
        session.request("count", 2, below=10, arm=1)
    assert not game.writes


def test_closed_case(game):
    session = make(game)
    game.sleep(1)
    with pytest.raises(ProbeError, match="regular request"):
        session.case("closed", 1)
    game.put(CAMERA + 0x38, 0x20000000)
    game.gates_open_for_hook = False
    outcome = session.case("closed", 2)
    assert not game.hits and outcome["consumed"]["result"] == hook.RESULT_EXPIRED
    assert game.mail(hook.OFF_REQUEST_ID) == 0


def test_hold_needs_a_paused_emulator_and_withdraws(game):
    session = make(game)
    game.sleep(1)
    with pytest.raises(ProbeError, match="Pause the emulator"):
        session.hold(1)
    assert not game.writes
    game.paused = True
    assert session.hold(1)["withdrawn"]
    game.paused = False
    game.sleep(2)
    assert not game.hits and game.mail(hook.OFF_REQUEST_ID) == 0


def test_unknown_case_and_foreign_offset(game):
    session = make(game)
    game.sleep(1)
    with pytest.raises(ProbeError, match="unknown case"):
        session.case("other", 1)
    for offset in (0, 4, 8, 0x1C, 0x2C, 0x40, -4):
        with pytest.raises(ProbeError, match="client line"):
            session._write(offset, 1)
    assert not game.writes


def test_watch_only_reads_and_reports_a_lost_hook(game):
    lines = []
    session = make(game)
    session.say = lines.append
    game.on_frame = lambda: old_savestate(game) if game.time > 2 else None
    statistics = session.watch(4, 0.01)
    assert not game.writes
    assert statistics["hook_lost"] and statistics["checks"] > statistics["hook_lost"]
    assert any("NOT VERIFIED: No DeathLink hook" in line for line in lines)
    assert any("hook verified" in line for line in lines)


def test_watch_survives_a_stopped_emulation(game, monkeypatch):
    session = make(game)
    lines = []
    session.say = lines.append
    original = game.read_bytes

    def read(address, size):
        if 1 < game.time < 3:
            raise RuntimeError("not hooked")
        return original(address, size)

    monkeypatch.setattr(game, "read_bytes", read)
    monkeypatch.setattr(game, "hook", lambda: None, raising=False)
    monkeypatch.setattr(game, "frame", lambda: None)
    session.watch(5, 0.05)
    assert any("memory unavailable" in line for line in lines)
    assert sum("hook verified" in line for line in lines) == 2
