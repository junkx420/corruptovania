"""In-game messages (T63, SPEC E39, docs/AP_INGAME_MESSAGES_T63.md).

Texts go into the HUD through the message hook's mailbox (ABI in ``patcher.message_hook``). The client writes data
only: a UTF-16BE text and a request. ``step`` is called once per poll, after everything else the poll does, so a
message never delays an item, a check or a DeathLink. Without the seed's option nothing is read or written here.
"""

from __future__ import annotations

import enum
import logging
import random
import struct
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Any
from collections.abc import Callable

from ..patcher import message_hook as hook
from ..patcher import seed_id as seed_id_module
from .deathlink import GATE_OPEN, Sample, read_sample
from .memory import GAME_ID_ADDRESS, MemoryAccess, in_ram

ITEM_DURATION = 4.0  # seconds on the HUD
WARNING_DURATION = 8.0
GAP = 1.0  # seconds between the end of one message and the next request
AFTER_CHECK = 1.5  # the pickup's own text comes first (T62 5A)
MAX_PENDING = 10.0  # a request the hook did not take in this time is withdrawn (pause, menus, loading)
MAX_ATTEMPTS = 3  # requests that expired (the HUD stayed busy) before a message is dropped
MAX_QUEUE = 24
MAX_SAME_KIND = 6  # more waiting messages of one kind are folded into one summary line
MAX_AGE = 120.0  # seconds; an older message is no news any more (game not running, paused for long)
RECENT_IDS = 64  # request IDs not reused


class Problem(enum.Enum):
    """Why nothing is written. The value is the message for the player."""
    WAITING = "waiting for the game and the server connection"
    REVISION = "this disc revision is not supported"
    SEED = "the running game is not the ISO of this slot"
    NO_HOOK = ("the running game has no in-game message change (an ISO or a savestate without it). Start the ISO "
               "built from this slot's .apmp3")
    CHANGED = "the in-game message change in the running game is damaged or was made by another program version"


class Kind(enum.Enum):
    WARNING = "warning"
    RECEIVED = "received"
    SENT = "sent"


SUMMARY = {Kind.RECEIVED: "Received {} more items (see the client)", Kind.SENT: "Sent {} more items (see the client)"}


@dataclass
class Message:
    text: str
    kind: Kind
    duration: float
    attempts: int = 0
    folded: int = 0  # summary line: number of messages it stands for
    created: float = 0.0


@dataclass
class Request:
    id: int
    message: Message
    published_at: float
    line_set: bool = True


@dataclass(frozen=True)
class Mailbox:
    last_id: int
    result: int
    gate_fail: int
    request_id: int


def read_mailbox(memory: MemoryAccess) -> Mailbox:
    """One read, so that ``last_id`` and ``result`` belong together."""
    words = struct.unpack(">16I", memory.read(hook.MAILBOX_ADDRESS, hook.MAILBOX_SIZE))
    return Mailbox(*(words[offset // 4] for offset in (hook.OFF_LAST_ID, hook.OFF_RESULT, hook.OFF_GATE_FAIL,
                                                       hook.OFF_REQUEST_ID)))


def game_text(text: str) -> str:
    """What the HUD can show: printable ASCII without ``&`` (markup), at most ``hook.MAX_CHARS`` characters."""
    text = " ".join(unicodedata.normalize("NFKD", text).split())
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = "".join(char if " " <= char <= "~" and char != "&" else ("+" if char == "&" else "?")
                   for char in text if char.isprintable() or char.isspace())
    text = " ".join(text.split())  # characters dropped above may leave double spaces
    if len(text) > hook.MAX_CHARS:
        text = text[:hook.MAX_CHARS - 3].rstrip() + "..."
    return text


def encode(text: str) -> bytes:
    data = text.encode("utf-16-be") + b"\0\0"
    if len(data) > hook.TEXT_SIZE:
        raise ValueError(f"text too long for the buffer: {text!r}")
    return data.ljust(hook.TEXT_SIZE, b"\0")


class InGameMessages:
    def __init__(self, memory: MemoryAccess, log: logging.Logger, clock: Callable[[], float] = time.monotonic,
                 rng: random.Random | None = None) -> None:
        self.memory = memory
        self.log = log
        self.clock = clock
        self.rng = rng or random.SystemRandom()
        self.enabled = False  # the seed's option
        self.problem: Problem | None = Problem.WAITING
        self.queue: deque[Message] = deque()
        self.shown = 0
        self.dropped = 0
        self._identity: Any = None
        self._used_ids: deque[int] = deque(maxlen=RECENT_IDS)
        self._forget()
        self._not_before = 0.0

    def _forget(self) -> None:
        """Nothing is known about the game (any more). The queue stays."""
        self.request: Request | None = None
        self._last_id: int | None = None
        self._sample: Sample | None = None

    # ---- for the context --------------------------------------------------------------------------------------- #

    def configure(self, enabled: bool, identity: Any) -> None:
        """New server connection. Another slot starts with an empty queue."""
        if identity != self._identity or not enabled:
            self.close()
            self.queue.clear()
            self._identity = identity
        self.enabled = enabled

    def status(self) -> str:
        if not self.enabled:
            return "In-game messages: off (this seed was generated without them)"
        if self.problem is not None:
            return f"In-game messages: off, {self.problem.value}."
        return f"In-game messages: on, {len(self.queue)} waiting, {self.shown} shown, {self.dropped} skipped"

    def add(self, text: str, kind: Kind) -> None:
        if not self.enabled:
            return
        text = game_text(text)
        if not text:
            return
        if kind is Kind.WARNING:
            self.queue.appendleft(Message(text, kind, WARNING_DURATION, created=self.clock()))
        else:
            waiting = [message for message in self.queue if message.kind is kind]
            if len(waiting) >= MAX_SAME_KIND:
                last = waiting[-1]
                if not last.folded:
                    last.folded = 1
                last.folded += 1
                last.text = SUMMARY[kind].format(last.folded)
            else:
                self.queue.append(Message(text, kind, ITEM_DURATION, created=self.clock()))
        while len(self.queue) > MAX_QUEUE:
            self.queue.pop()
            self.dropped += 1

    def location_checked(self) -> None:
        """The pickup shows its own text now: wait a little before the next request."""
        self._not_before = max(self._not_before, self.clock() + AFTER_CHECK)

    def connection_lost(self) -> None:
        """Dolphin gone or a read failed. An open request stays in the game until its lease ends; its message is queued
        again (it may then be shown twice, never lost)."""
        if self.request is not None:
            self._requeue(self.request.message, count=False)
        self._forget()
        self.problem = Problem.WAITING

    def close(self) -> None:
        """Client end, error or another slot: leave no request behind as far as that is possible. Never raises."""
        request = self.request
        if request is not None and request.line_set:
            try:
                if self.memory.connected and self.problem is None:
                    self._clear_line()
            except Exception as error:  # noqa: BLE001 - the lease and the next start remain
                self.log.debug(f"In-game messages: withdrawing failed: {error}")
        self._forget()
        self.problem = Problem.WAITING

    # ---- one poll ---------------------------------------------------------------------------------------------- #

    def step(self, expected_seed: bytes | None) -> None:
        if not self.enabled:
            return
        problem = self._verify(expected_seed)
        if problem is not None:
            if problem is not self.problem and problem is not Problem.WAITING:
                self.log.warning(f"In-game messages are off: {problem.value}. They are only shown in the client.")
            self._forget()
            self.problem = problem
            return
        if self.problem is not None:
            self.log.debug("In-game messages: game verified")
            self.problem = None

        previous = self._sample
        sample = self._sample = read_sample(self.memory, self.clock())
        mailbox = read_mailbox(self.memory)
        if self._last_id is None:
            if mailbox.request_id:
                self._clear_line()
            self._last_id = read_mailbox(self.memory).last_id
            return
        if self.request is not None:
            if not self._resolve(self.request, mailbox):
                return
            mailbox = read_mailbox(self.memory)
        elif mailbox.request_id != 0 or mailbox.last_id != self._last_id:
            self._rollback(mailbox)
            return
        self._drop_old()
        if self.queue and self._may_publish(sample, previous):
            self._publish(self.queue[0], sample, mailbox)

    def _drop_old(self) -> None:
        now = self.clock()
        kept = deque(message for message in self.queue if now - message.created <= MAX_AGE)
        self.dropped += len(self.queue) - len(kept)
        self.queue = kept

    # ---- verification ------------------------------------------------------------------------------------------ #

    def _verify(self, expected_seed: bytes | None) -> Problem | None:
        """Everything that has to hold before a single byte is written."""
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
        try:
            region = hook.region_for_game_id(memory.last_game_id.decode("ascii"))
        except hook.MessageHookError:
            return Problem.REVISION
        if memory.read(region.call_site, 4) != hook.branch_link(region.call_site, hook.CODE_ADDRESS):
            return Problem.NO_HOOK
        if (memory.read(hook.CODE_ADDRESS, len(region.code)) != region.code
                or memory.read(hook.MAILBOX_ADDRESS, 8) != hook.MAILBOX[:8]):
            return Problem.CHANGED
        return None

    # ---- mailbox ----------------------------------------------------------------------------------------------- #

    def _write(self, offset: int, value: int) -> None:
        self.memory.write(hook.MAILBOX_ADDRESS + offset, struct.pack(">I", value))

    def _clear_line(self) -> None:
        """The ID first, so that the hook never sees a request with a stale check word."""
        self._write(hook.OFF_REQUEST_ID, 0)
        self._write(hook.OFF_REQUEST_CHECK, 0)
        self._write(hook.OFF_ISSUE_FRAME, 0)

    def _rollback(self, mailbox: Mailbox) -> None:
        """Something this client did not cause: a savestate, a reset or another client. Start over."""
        if mailbox.request_id:
            self._clear_line()
        self._last_id = read_mailbox(self.memory).last_id
        if self.request is not None:
            self._requeue(self.request.message)
            self.request = None
        self.log.debug("In-game messages: savestate or reset detected, starting over.")

    def _resolve(self, request: Request, mailbox: Mailbox) -> bool:
        """Outcome of the open request. Returns True if it is closed now."""
        expected = request.id if request.line_set else 0
        if mailbox.last_id == request.id:
            self._last_id = request.id
            self.request = None
            if request.line_set:
                self._clear_line()
            message = request.message
            if mailbox.result == hook.RESULT_SHOWN:
                self.shown += 1
                self._not_before = max(self._not_before, self.clock() + message.duration + GAP)
                self.log.debug(f"In-game message shown: {message.text}")
            elif mailbox.result == hook.RESULT_EXPIRED:
                self._requeue(message)
            else:
                self.dropped += 1
            return True
        if mailbox.request_id != expected or mailbox.last_id != self._last_id:
            self._rollback(mailbox)
            return False
        if not request.line_set:
            # Withdrawn at the last poll and still not taken: the hook cannot take it any more.
            self.request = None
            self._requeue(request.message, count=False)
            return True
        if self.clock() - request.published_at > MAX_PENDING:
            self._clear_line()
            request.line_set = False
        return False

    def _requeue(self, message: Message, count: bool = True) -> None:
        if count:
            message.attempts += 1
        if message.attempts >= MAX_ATTEMPTS:
            self.dropped += 1
            self.log.debug(f"In-game message skipped, the HUD stayed busy: {message.text}")
            return
        self.queue.appendleft(message)

    def _may_publish(self, sample: Sample, previous: Sample | None) -> bool:
        """T55 gates on two consecutive polls with an advancing frame counter (T57), the rate limit, and a free
        memo area."""
        if self.clock() < self._not_before:
            return False
        if (previous is None or not sample.follows(previous) or sample.advance(previous) < 1
                or sample.closed_gate != GATE_OPEN or previous.closed_gate != GATE_OPEN):
            return False
        return not self._hud_busy()

    def _hud_busy(self) -> bool:
        """The same memo checks as the hook. Saves a request that would only expire."""
        region = hook.region_for_game_id(self.memory.last_game_id.decode("ascii"))
        hud = self.memory.read_u32(region.samus_hud_pointer)
        if hud % 4 or not in_ram(hud, hook.HUD_EXTENT):
            return True
        return region.hud_busy(lambda offset, size: self.memory.read(hud + offset, size))

    def _publish(self, message: Message, sample: Sample, mailbox: Mailbox) -> None:
        identifier = 0
        while identifier in (0, mailbox.last_id) or identifier in self._used_ids:
            identifier = self.rng.randrange(1, 1 << 32)
        self._used_ids.append(identifier)
        # Taken from the queue only when the line is set: a failed write leaves the message waiting.
        self.memory.write(hook.TEXT_ADDRESS, encode(message.text))
        self._write(hook.OFF_ISSUE_FRAME, sample.frame)
        self._write(hook.OFF_DURATION, struct.unpack(">I", struct.pack(">f", message.duration))[0])
        self._write(hook.OFF_REQUEST_CHECK, identifier ^ hook.MAILBOX_MAGIC)
        self._write(hook.OFF_REQUEST_ID, identifier)
        self.queue.popleft()
        self.request = Request(identifier, message, self.clock())
