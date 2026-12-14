"""DeathLink state machine (T57, SPEC E30-E36, docs/AP_DEATHLINK_T57.md).

Detects local deaths, applies received ones through the hook's mailbox (ABI 1, docs/AP_DEATHLINK_T56.md) and decides
what is never sent. The network side is in ``context``. ``step`` is called once per poll. Without a DeathLink seed nothing
is read or written here.
"""

from __future__ import annotations

import enum
import logging
import math
import random
import struct
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any
from collections.abc import Callable, Collection

from ..patcher import deathlink_hook as hook
from ..patcher import seed_id as seed_id_module
from .game import (FRONTEND_WORLD_ID, OFF_CPLAYER, OFF_PLAYER_STATE, OFF_STATE_MANAGER_PLAYER_HOLDER, OFF_WORLD_ID,
                   SLOT_POWER_BEAM, slot_address)
from .goal import PHAAZE_WORLD_ID
from .memory import GAME_ID_ADDRESS, MemoryAccess, in_ram

MAX_POLL_INTERVAL = 0.5  # the shortest measured death window is 2.54 s (T55, T56b)
MAX_GAP = 2.5  # without a poll for this long nothing can be concluded from the previous one
MAX_EVENT_AGE = 1.5  # a received death is applied at the next poll or not at all (0.5 s plus the poll itself)
MAX_FRAMES_PER_SECOND = 120
FRAME_SLACK = 5
TIME_BASE = 60_750_000  # ticks per emulated second, 32 bits in the mailbox (70.7 s)
MAX_SPEED = MAX_FRAMES_PER_SECOND / 60
TIME_SLACK = 1.0
CONSUME_FRAMES = 2  # rule 5: the hook may have read the ID just before it was withdrawn
SETTLE_FRAMES = 600  # 10 s: delayed effect of a request with result 2, or a death that never ended

NO_AREA = 0xFFFFFFFF
NO_WORLD = (0, 0xFFFFFFFFFFFFFFFF, FRONTEND_WORLD_ID)
CINEMATIC_BIT, CONTROL_BIT, SKIP_BIT, ALIVE_BIT = 0x20000000, 0x20, 0x20, 0x80
OFF_FRAME, OFF_STATE, OFF_LOAD_STAGE, OFF_TRANSITION = 0x29C, 0x2B4, 0x2B8, 0x354  # state manager
OFF_AREA, OFF_CONTROL, OFF_TIMER, OFF_PLAYER_STATE_POINTER = 0x04, 0x34EC, 0x3530, 0x35A0  # CPlayer
OFF_SKIP = 0x12C

# Numbers as in the hook's ``gate_fail`` (H1 to H11). C2 (client) counts as 2.
GATE_OPEN, GATE_PLAYER, GATE_ALIVE, GATE_CINEMATIC, GATE_CONTROL = 0, 2, 4, 5, 6
GATE_STATE, GATE_SKIP, GATE_PHAAZE = 7, 8, 9
GATE_REASONS = {
    1: "no player in the game (menu or loading)",
    2: "no player in the game (menu or loading)",
    3: "Samus is already dying",
    4: "Samus is already dying",
    5: "a cutscene is running",
    6: "you are not in control of Samus (ship cockpit or a control hint)",
    7: "the game is paused, loading or showing a text",
    8: "a cutscene is being skipped",
    9: "DeathLink does not work on Phaaze",
    11: "Hypermode is active",
}


class Origin(enum.Enum):
    LOCAL = "local"
    REMOTE = "remote"  # caused, or possibly caused, by a request
    UNKNOWN = "unknown"  # not seen from an armed life


class Problem(enum.Enum):
    """Why the running game is not (or no longer) verified. The value is the message for the player."""
    WAITING = "waiting for the game and the server connection"
    REVISION = "this disc revision is not supported"
    SEED = "the running game is not the ISO of this slot"
    NO_HOOK = ("the running game has no DeathLink change (an ISO or a savestate without DeathLink). Start the ISO "
               "built from this slot's .apmp3 without loading an older savestate")
    CHANGED = "the DeathLink change in the running game is damaged or was made by another program version"
    VERSION = "the DeathLink change in the running game has another version. Build the ISO again with this version"


@dataclass(frozen=True)
class Event:
    source: str
    at: float  # local clock


@dataclass
class Request:
    """A request of this client. It exists from before the first write until its outcome is certain."""
    id: int
    event: Event
    seed: bytes
    frame: int
    line_set: bool = True  # request_id is expected in the mailbox
    fired: bool = False  # result 1 was seen
    reported: bool = False


@dataclass(frozen=True)
class Mailbox:
    last_id: int
    result: int
    gate_fail: int
    gate_time: int
    request_id: int


def read_mailbox(memory: MemoryAccess) -> Mailbox:
    """One read, so that ``last_id`` and ``result`` belong together (rule 3)."""
    words = struct.unpack(">16I", memory.read(hook.MAILBOX_ADDRESS, hook.MAILBOX_SIZE))
    return Mailbox(*(words[offset // 4] for offset in (hook.OFF_LAST_ID, hook.OFF_RESULT, hook.OFF_GATE_FAIL,
                                                       hook.OFF_GATE_TIME, hook.OFF_REQUEST_ID)))


@dataclass(frozen=True)
class Sample:
    time: float
    frame: int
    state: tuple[int, int, int]
    identity: tuple  # holder, CPlayer, GameState, PlayerState, world. Empty without a resolved player.
    world: int
    area: int
    alive: bool
    energy: float
    timer: float
    inventory: bool
    cinematic: bool | None
    control: bool
    skip: bool | None

    @property
    def has_player(self) -> bool:
        return bool(self.identity)

    @property
    def dying(self) -> bool:
        return self.has_player and (not self.alive or self.timer > 0)

    def advance(self, previous: Sample) -> int:
        return self.frame - previous.frame

    def follows(self, previous: Sample | None) -> bool:
        """Same player, same life: no load, savestate, reset or long gap in between (as far as it can be seen)."""
        if previous is None or not self.has_player or self.identity != previous.identity:
            return False
        elapsed = self.time - previous.time
        return 0 <= elapsed <= MAX_GAP and 0 <= self.advance(previous) <= elapsed * MAX_FRAMES_PER_SECOND + FRAME_SLACK

    @property
    def closed_gate(self) -> int:
        """First closed gate, client conditions C2 and C3 (T55). 0 = active play."""
        if not self.has_player or self.area == NO_AREA or self.world in NO_WORLD or not self.inventory:
            return GATE_PLAYER
        if not self.alive or self.timer != 0 or not math.isfinite(self.energy) or self.energy <= 0:
            return GATE_ALIVE
        if self.cinematic is not False:
            return GATE_CINEMATIC
        if not self.control:
            return GATE_CONTROL
        if self.state != (0, 6, 0):
            return GATE_STATE
        if self.skip is not False:
            return GATE_SKIP
        if self.world == PHAAZE_WORLD_ID:
            return GATE_PHAAZE
        return GATE_OPEN


def read_sample(memory: MemoryAccess, now: float) -> Sample:
    version = memory.version
    region = hook.region_for_game_id(memory.last_game_id.decode("ascii"))
    manager = version.cstate_manager_global

    def pointer(address: int, *offsets: int, size: int = 4) -> int | None:
        """The pointer at ``address``, then one per offset. ``None`` if one does not point to ``size`` readable
        bytes."""
        value = memory.read_u32(address)
        for index in range(len(offsets) + 1):
            last = index == len(offsets)
            if value % 4 or not in_ram(value, size if last else offsets[index] + 4):
                return None
            if not last:
                value = memory.read_u32(value + offsets[index])
        return value

    block = memory.read(manager + OFF_FRAME, OFF_TRANSITION + 4 - OFF_FRAME)
    frame, state, load_stage, transition = (
        struct.unpack_from(">I", block, offset - OFF_FRAME)[0]
        for offset in (OFF_FRAME, OFF_STATE, OFF_LOAD_STAGE, OFF_TRANSITION))
    camera = pointer(manager + 0x38, 0x34, 0x30, size=0x3C)
    skip = pointer(region.skip_pointer, size=OFF_SKIP + 1)
    holder = pointer(manager + OFF_STATE_MANAGER_PLAYER_HOLDER, size=OFF_CPLAYER + 4)
    player = pointer(holder + OFF_CPLAYER, size=OFF_PLAYER_STATE_POINTER + 4) if holder else None
    game_state = pointer(version.game_state_pointer, size=OFF_PLAYER_STATE + 4)
    world = memory.read_u64(game_state + OFF_WORLD_ID) if game_state else 0
    player_state = pointer(game_state + OFF_PLAYER_STATE, size=0x950) if game_state else None

    identity: tuple = ()
    area, alive, energy, timer, inventory, control = NO_AREA, False, 0.0, 0.0, False, False
    if (player and player_state and memory.read_u32(player) == version.cplayer_vtable
            and memory.read_u32(player + OFF_PLAYER_STATE_POINTER) == player_state):
        identity = (holder, player, game_state, player_state, world)
        area = memory.read_u32(player + OFF_AREA)
        alive = bool(memory.read(player_state, 1)[0] & ALIVE_BIT)
        energy, = struct.unpack(">f", memory.read(player_state + version.energy_offset, 4))
        timer, = struct.unpack(">f", memory.read(player + OFF_TIMER, 4))
        inventory = memory.read_u32(slot_address(player_state, SLOT_POWER_BEAM) + 4) > 0
        control = bool(memory.read(player + OFF_CONTROL, 1)[0] & CONTROL_BIT)
    return Sample(
        now, frame, (state, load_stage, transition), identity, world, area, alive, energy, timer, inventory,
        bool(memory.read_u32(camera + 0x38) & CINEMATIC_BIT) if camera else None, control,
        bool(memory.read(skip + OFF_SKIP, 1)[0] & SKIP_BIT) if skip else None)


class Announcer:
    """Client window lines about received events, at most ``limit`` per ``window`` seconds."""

    def __init__(self, log: logging.Logger, clock: Callable[[], float], limit: int = 4, window: float = 10.0) -> None:
        self.log, self.clock, self.limit, self.window = log, clock, limit, window
        self._times: deque[float] = deque()
        self._hidden = 0

    def __call__(self, text: str) -> None:
        now = self.clock()
        while self._times and now - self._times[0] > self.window:
            self._times.popleft()
        if len(self._times) >= self.limit:
            self._hidden += 1
            return
        if self._hidden:
            text += f" ({self._hidden} earlier messages not shown)"
            self._hidden = 0
        self._times.append(now)
        self.log.info(text)


class DeathLink:
    def __init__(self, memory: MemoryAccess, log: logging.Logger, clock: Callable[[], float] = time.monotonic,
                 rng: random.Random | None = None) -> None:
        self.memory = memory
        self.log = log
        self.clock = clock
        self.rng = rng or random.SystemRandom()
        self.announce = Announcer(log, lambda: self.clock())
        self.enabled = False  # the seed's option
        self.problem: Problem | None = Problem.WAITING
        self._identity: Any = None
        self._seen: OrderedDict[tuple[str, float], None] = OrderedDict()
        self._own_times: deque[float] = deque(maxlen=64)
        self._used_ids: set[int] = set()
        self._event: Event | None = None
        self._forget()

    def _forget(self) -> None:
        """Nothing is known about the game (any more)."""
        self.request: Request | None = None
        self.armed = False
        self.dead: Origin | None = None
        self._released = False
        self._alive_frame = 0
        self._dead_frame: int | None = None
        self._quiet_until: int | None = None  # frame up to which a death may come from a request with result 2
        self._sample: Sample | None = None
        self._published: Sample | None = None  # the sample the request was based on
        self._last_id: int | None = None  # baseline, None = the mailbox was not read yet
        self._gate_time: tuple[int, float] | None = None  # value in the mailbox, local clock

    # ---- for the context --------------------------------------------------------------------------------------- #

    @property
    def ready(self) -> bool:
        """ROM, revision, seed ID, hook bytes, call, magic and version are verified (last poll)."""
        return self.enabled and self.problem is None

    @property
    def dying(self) -> bool:
        """A death is under way or its end was not seen yet. Nothing may be written to the inventory."""
        return self.ready and (self.dead is not None or (self._sample is not None and self._sample.dying))

    @property
    def holding(self) -> bool:
        """A received death is waiting or its outcome is open. Item giving waits without forgetting anything (E31)."""
        return self.ready and (self.request is not None or self._event is not None)

    def refill_allowed(self) -> bool:
        """Last check before an Energy Tank refill (E31), read fresh from the game."""
        if not self.ready:
            return True
        sample, mailbox = read_sample(self.memory, self.clock()), read_mailbox(self.memory)
        return (not self.dying and not self.holding and sample.has_player and not sample.dying
                and mailbox.request_id == 0 and mailbox.last_id == self._last_id)

    def status(self) -> str:
        if not self.enabled:
            return "DeathLink: off (this seed was generated without it)"
        if self.problem is not None:
            return f"DeathLink: off, {self.problem.value}."
        state = ("armed" if self.armed else f"after a death ({self.dead.value})" if self.dead
                 else "waiting for normal play")
        return f"DeathLink: on, {state}"

    def configure(self, enabled: bool, identity: Any) -> None:
        """New server connection. Another seed or slot starts from scratch."""
        if identity != self._identity or not enabled:
            self.close("the client connected to another slot")
            self._seen.clear()
            self._own_times.clear()
            self._identity = identity
        self.enabled = enabled

    def sent(self, timestamp: float) -> None:
        self._own_times.append(timestamp)

    def receive(self, data: Any, own_names: Collection[str], refusal: str | None) -> float | None:
        """A DeathLink from the server. Returns its time stamp if it was well formed."""
        if not self.enabled or not isinstance(data, dict):
            return None
        timestamp, source, cause = data.get("time"), data.get("source"), data.get("cause")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not isinstance(source, str):
            return None
        try:
            timestamp = float(timestamp)
        except OverflowError:
            return None
        if not math.isfinite(timestamp) or not source.strip():
            return None
        key = (source, timestamp)
        if key in self._seen:
            return timestamp
        self._seen[key] = None
        while len(self._seen) > 256:
            self._seen.popitem(last=False)
        if timestamp in self._own_times or source in own_names:
            return timestamp
        source = _one_line(source)
        cause = _one_line(cause) if isinstance(cause, str) else ""
        self.announce(f"DeathLink received from {source}" + (f": {cause}" if cause else "."))
        event = Event(source, self.clock())
        if refusal is None and self.problem is not None:
            refusal = self.problem.value
        if refusal is None and (self._event is not None or self.request is not None):
            refusal = "another DeathLink is still being applied"
        if refusal is not None:
            self._dropped(event, refusal)
        else:
            self._event = event
        return timestamp

    def connection_lost(self) -> None:
        """No access to the game. A leftover request is found and cleared when the game is back."""
        self._drop_event("the connection to the game was lost")
        if self.request is not None and not self.request.reported:
            self.announce(f"DeathLink from {self.request.event.source}: the connection to the game was lost, "
                          f"outcome unknown.")
        self._forget()
        self.problem = Problem.WAITING

    def poll_dropped(self) -> None:
        """A read failed in the middle of a poll. The request stays known and is withdrawn at the next poll."""
        self._sample = None
        self.armed = False
        self._drop_event("the game state could not be read")

    def server_lost(self) -> None:
        self._drop_event("the server connection was lost")
        self._withdraw_quietly("the server connection was lost")

    def close(self, reason: str) -> None:
        """Client end, error or another slot: leave no request behind as far as that is possible."""
        self._drop_event(reason)
        self._withdraw_quietly(reason)
        self._forget()
        self.problem = Problem.WAITING

    # ---- one poll ---------------------------------------------------------------------------------------------- #

    def step(self, expected_seed: bytes | None, refusal: str | None) -> bool:
        """One poll. ``expected_seed``: seed ID of the slot. ``refusal``: why received deaths cannot be applied at all
        (no server, after the victory), otherwise ``None``. Returns True if a local death was detected."""
        if not self.enabled:
            return False
        problem = self._verify(expected_seed)
        if problem is not None:
            self._lost(problem)
            return False
        if self.problem is not None:
            self.log.debug("DeathLink: game verified")
            self.problem = None
        event, self._event = self._event, None

        # The sample first: a death caused by a restored request is then always visible in the mailbox.
        previous = self._sample
        sample = self._sample = read_sample(self.memory, self.clock())
        mailbox = read_mailbox(self.memory)
        open_before = self.request is not None
        linked = sample.follows(previous)
        if not self._time_passed(mailbox, sample.time):
            linked = False
        if self._last_id is None:
            self._adopt(mailbox, expected_seed)
            linked = False
        elif self._unexpected(mailbox):
            self._rollback(mailbox, expected_seed)
            linked = False
        elif self.request is not None:
            self._resolve(self.request, sample, mailbox, linked)

        died = self._observe_life(sample, previous, linked, open_before)
        if event is not None:
            reason = self._refusal(event, sample, previous, linked, refusal)
            if reason is None:
                reason = self._publish(event, sample, expected_seed)
            if reason is not None:
                self._dropped(event, reason)
        return died

    # ---- verification ------------------------------------------------------------------------------------------ #

    def _verify(self, expected_seed: bytes | None) -> Problem | None:
        """Rule 11: everything that has to hold before a single byte is written."""
        memory = self.memory
        if expected_seed is None:
            return Problem.WAITING
        header = memory.read(GAME_ID_ADDRESS, 8)
        if header[:6] != memory.last_game_id:
            return Problem.WAITING
        if header[7]:
            return Problem.REVISION
        version = memory.version.dol
        raw = memory.read(version.build_string_address, len(version.build_string))
        try:
            found = seed_id_module.seed_id_from_build_string(raw, version)
        except ValueError:
            return Problem.WAITING  # executable not loaded (yet)
        if found != expected_seed:
            return Problem.SEED
        region = hook.region_for_game_id(memory.last_game_id.decode("ascii"))
        call = hook.branch_link(region.call_site, hook.CODE_ADDRESS)
        if memory.read(region.call_site, 4) != call:
            return Problem.NO_HOOK
        if (memory.read(hook.CODE_ADDRESS, len(region.code)) != region.code
                or memory.read(hook.RECORD_ADDRESS, len(hook.REQUEST)) != hook.REQUEST):
            return Problem.CHANGED
        if memory.read(hook.MAILBOX_ADDRESS, 8) != struct.pack(">II", hook.MAILBOX_MAGIC, hook.MAILBOX_VERSION):
            return Problem.VERSION
        return None

    def _lost(self, problem: Problem) -> None:
        if problem is not self.problem and problem is not Problem.WAITING:
            self.log.warning(f"DeathLink is off: {problem.value}. Nothing is written and no death is sent or applied.")
        self._drop_event(problem.value)
        if self.request is not None and not self.request.reported:
            self._dropped(self.request.event, problem.value)
        self._forget()
        self.problem = problem

    # ---- mailbox ----------------------------------------------------------------------------------------------- #

    def _write(self, offset: int, value: int) -> None:
        """The only function that writes to the game."""
        self.memory.write(hook.MAILBOX_ADDRESS + offset, struct.pack(">I", value))

    def _clear_line(self, seed: bytes | None) -> bool:
        """Rule 5: the ID first. Nothing is written if the game is not verified at this moment."""
        if self._verify(seed) is not None:
            return False
        self._write(hook.OFF_REQUEST_ID, 0)
        self._write(hook.OFF_REQUEST_CHECK, 0)
        self._write(hook.OFF_ISSUE_FRAME, 0)
        return True

    def _withdraw_quietly(self, reason: str) -> None:
        """Outside a poll. Never raises."""
        request = self.request
        if request is None or not request.line_set:
            return
        try:
            if self.memory.connected and self._clear_line(request.seed):
                request.line_set = False
                request.frame = read_sample(self.memory, self.clock()).frame
        except Exception as error:  # noqa: BLE001 - the lease and the next start remain
            self.log.debug(f"DeathLink: withdrawing failed: {error}")
        self._report_drop(request, reason)

    def _adopt(self, mailbox: Mailbox, seed: bytes | None) -> None:
        """First poll after start, reconnect or a missing hook (rules 7 and 8)."""
        if mailbox.request_id:
            self.log.info("DeathLink: cleared a request that was left in the game.")
            self._clear_line(seed)
        self._last_id = read_mailbox(self.memory).last_id
        self.armed = False

    def _unexpected(self, mailbox: Mailbox) -> bool:
        """Rule 9: something this client did not cause. The mailbox is part of every savestate."""
        request = self.request
        expected_id = request.id if request is not None and request.line_set else 0
        allowed = {self._last_id} if request is None else {self._last_id, request.id}
        return mailbox.request_id != expected_id or mailbox.last_id not in allowed

    def _time_passed(self, mailbox: Mailbox, now: float) -> bool:
        """The time base of the last gated frame must not run backwards or ahead of the clock. Recognises a savestate
        whose frame counter happens to fit, for example one made during a remote death."""
        before, self._gate_time = self._gate_time, (mailbox.gate_time, now)
        if before is None or before[0] == mailbox.gate_time:
            if before is not None:
                self._gate_time = before  # unchanged, keep the moment it was seen first
            return True
        if before[0] == 0:
            return True  # first gated frame since boot
        passed = ((mailbox.gate_time - before[0]) & 0xFFFFFFFF) / TIME_BASE
        return passed <= (now - before[1]) * MAX_SPEED + TIME_SLACK

    def _rollback(self, mailbox: Mailbox, seed: bytes | None) -> None:
        if mailbox.request_id:
            self._clear_line(seed)
        self._last_id = read_mailbox(self.memory).last_id
        if self.request is not None:
            self._report_drop(self.request, "a savestate was loaded or the game was reset")
            self.request = None
        self.log.debug("DeathLink: savestate or reset detected, starting over.")
        self._disarm()

    def _resolve(self, request: Request, sample: Sample, mailbox: Mailbox, linked: bool) -> None:
        """Outcome of the open request, or its withdrawal."""
        if mailbox.last_id == request.id:
            self._last_id = request.id
            if request.line_set:
                request.line_set = not self._clear_line(request.seed)
            self._taken(request, sample, mailbox, linked)
        elif request.line_set:
            # C5: not consumed by the next poll. It stays open until it is certain that the hook did not take it.
            request.line_set = not self._clear_line(request.seed)
            request.frame = sample.frame
            paused = sample.follows(self._published) and sample.advance(self._published) == 0
            self._report_drop(request, GATE_REASONS.get(sample.closed_gate) or (
                "the game is paused" if paused else "the game did not take it in time"))
        elif not linked or sample.frame - request.frame >= CONSUME_FRAMES:
            self.request = None

    def _taken(self, request: Request, sample: Sample, mailbox: Mailbox, linked: bool) -> None:
        source = request.event.source
        if mailbox.result == hook.RESULT_DEAD:
            self.log.info(f"DeathLink from {source} applied.")
            self._die(Origin.REMOTE, sample)
            self.request = None
        elif mailbox.result == hook.RESULT_EXPIRED:
            self._report_drop(request, GATE_REASONS.get(mailbox.gate_fail, "the game did not take it in time"))
            self.request = None
        elif mailbox.result == hook.RESULT_FIRING and not linked:
            self._die(Origin.REMOTE, sample)
            self.request = None
        elif mailbox.result == hook.RESULT_FIRING and (not request.fired
                                                       or sample.frame - request.frame < SETTLE_FRAMES):
            if not request.fired:  # not final, the wrapper has not returned
                request.fired = True
                request.frame = sample.frame
        else:
            self.log.info(f"DeathLink from {source} had no effect in the game.")
            self._quiet_until = sample.frame + SETTLE_FRAMES
            self.request = None

    def _refusal(self, event: Event, sample: Sample, previous: Sample | None, linked: bool,
                 refusal: str | None) -> str | None:
        """Why a received death is not applied. ``None`` = all conditions C1 to C5 hold."""
        if refusal is not None:
            return refusal
        if self.clock() - event.at > MAX_EVENT_AGE:
            return "it arrived while the game could not be checked"
        if self.dead is not None:
            return GATE_REASONS[GATE_ALIVE]
        if self.request is not None:
            return "another DeathLink is still being applied"
        if sample.closed_gate:
            return GATE_REASONS[sample.closed_gate]
        if previous is None or not linked:
            return "the game was just loaded"
        if previous.closed_gate:
            return GATE_REASONS[previous.closed_gate]
        if sample.advance(previous) < 1:
            return "the game is paused"
        if not self.armed:
            return "the game was just loaded"
        return None

    def _publish(self, event: Event, sample: Sample, seed: bytes | None) -> str | None:
        """Rules 1 and 2. Returns a reason if nothing was written."""
        fresh, mailbox = read_sample(self.memory, self.clock()), read_mailbox(self.memory)
        if fresh.closed_gate:
            return GATE_REASONS[fresh.closed_gate]
        if (not fresh.follows(sample) or mailbox.request_id != 0 or mailbox.last_id != self._last_id
                or seed is None or self._verify(seed) is not None):
            return "the game changed at that moment"
        identifier = 0
        while identifier in (0, mailbox.last_id) or identifier in self._used_ids:
            identifier = self.rng.randrange(1, 1 << 32)
        self._used_ids.add(identifier)
        # Open from here on, also if a write fails: a death now is never sent.
        self.request = Request(identifier, event, seed, fresh.frame)
        self._published = fresh
        self._write(hook.OFF_ISSUE_FRAME, fresh.frame)
        self._write(hook.OFF_REQUEST_CHECK, identifier ^ hook.MAILBOX_MAGIC)
        self._write(hook.OFF_REQUEST_ID, identifier)
        return None

    # ---- life and death ---------------------------------------------------------------------------------------- #

    def _disarm(self) -> None:
        self.armed = False
        self._quiet_until = None
        if self.dead is not None:
            self._released = True

    def _die(self, origin: Origin, sample: Sample) -> None:
        self.dead = origin
        self.armed = False
        self._released = not sample.has_player
        self._quiet_until = None
        self._dead_frame = None

    def _observe_life(self, sample: Sample, previous: Sample | None, linked: bool, open_before: bool) -> bool:
        """Death detection and re-arming (E32, T55). True = a local death of an armed life, reported exactly once."""
        if not linked:
            self._disarm()
        if self.dead is not None:
            self._observe_dead(sample)
        elif sample.dying:
            return self._observe_dying(sample, open_before)
        if self.dead is None and not sample.dying:
            if not self.armed:
                self.armed = (linked and previous is not None and self.request is None
                              and previous.closed_gate == GATE_OPEN and sample.closed_gate == GATE_OPEN
                              and sample.advance(previous) >= CONSUME_FRAMES)
            self._alive_frame = sample.frame
        return False

    def _observe_dying(self, sample: Sample, open_before: bool) -> bool:
        quiet = self._quiet_until is not None and sample.frame <= self._quiet_until
        if open_before or self.request is not None or quiet:
            self._die(Origin.REMOTE, sample)
            return False
        if not self.armed:
            self._die(Origin.UNKNOWN, sample)
            return False
        if sample.alive or not sample.timer > 0:
            return False  # the bit and the timer are not read at the same moment, wait for the next poll
        advance = sample.frame - self._alive_frame
        if advance < 1 or sample.timer * 60 > 2 * advance + 10:  # a dying savestate with a similar frame counter
            self._die(Origin.UNKNOWN, sample)
            return False
        self._die(Origin.LOCAL, sample)
        return True

    def _observe_dead(self, sample: Sample) -> None:
        """Re-arm rule of T55: the player was gone, or the game was restored, and is alive again."""
        if not sample.has_player:
            self._released = True
        if sample.dying or not sample.has_player:
            self._dead_frame = None
            return
        if self._dead_frame is None or sample.frame < self._dead_frame:
            self._dead_frame = sample.frame
        # The second case was never seen. It keeps a death that ended in an unknown way from blocking items for good.
        if self._released or sample.frame - self._dead_frame >= SETTLE_FRAMES:
            self.dead = None

    # ---- messages ---------------------------------------------------------------------------------------------- #

    def _dropped(self, event: Event, reason: str) -> None:
        self.announce(f"DeathLink from {event.source} dropped: {reason}.")

    def _report_drop(self, request: Request, reason: str) -> None:
        if not request.reported:
            request.reported = True
            self._dropped(request.event, reason)

    def _drop_event(self, reason: str) -> None:
        event, self._event = self._event, None
        if event is not None:
            self._dropped(event, reason)


def _one_line(text: str) -> str:
    return " ".join("".join(char if char.isprintable() else " " for char in text).split())[:120]
