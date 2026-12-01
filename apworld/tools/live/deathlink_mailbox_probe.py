"""Operate the DeathLink hook's mailbox in one disposable PrimeHack session (T56b, docs/AP_DEATHLINK_T56.md).

``status`` and ``watch`` only read. ``request``, ``case``, ``hold`` and ``withdraw`` write the client line of the mailbox
and nothing else. One command is at most one request. Before every write the probe checks disc ID, revision, seed, Deflicker, the
hook code, its record, the redirected call, magic and ABI version. If one of them differs it refuses to write, for
example after loading a savestate from a disc without the hook.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import struct
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import deathlink_probe as probe
from energy_probe import BUILDS, parse_seed_id

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "metroidprime3"))
from patcher import deathlink_hook as hook  # noqa: E402

PHAAZE = 0x4B07619AB6125B33
CLIENT_OFFSETS = (hook.OFF_REQUEST_ID, hook.OFF_REQUEST_CHECK, hook.OFF_ISSUE_FRAME)
MUTABLE = (hook.OFF_LAST_ID, 0x2C)  # mailbox bytes that change at run time
POLL = 0.5
RESULTS = {0: "none", 1: "firing", 2: "alive", 3: "dead", 4: "expired"}


class ProbeError(ValueError):
    pass


@dataclass(frozen=True)
class Mailbox:
    last_id: int
    result: int
    gate_frames: int
    gate_frame: int
    gate_fail: int
    gate_time: int
    request_id: int
    request_check: int
    issue_frame: int

    def describe(self) -> str:
        return (f"last_id={self.last_id:#010x} result={self.result} ({RESULTS.get(self.result, '?')}) "
                f"gate_frames={self.gate_frames} gate_fail={self.gate_fail} gate_frame={self.gate_frame} "
                f"request_id={self.request_id:#010x}")


MAILBOX_COLUMNS = tuple(Mailbox.__dataclass_fields__)


def verify_hook(memory, game_id: bytes) -> None:
    """Every byte of the hook area, the redirected call, magic and ABI version."""
    region = hook.region_for_game_id(game_id.decode("ascii"))
    expected = bytearray(hook.FREE_END - hook.FREE_START)
    changes = dict(hook.patches(region))
    call = changes.pop(region.call_site)
    for address, data in changes.items():
        offset = address - hook.FREE_START
        expected[offset : offset + len(data)] = data
    found = bytearray(memory.read_bytes(hook.FREE_START, len(expected)))
    mailbox = hook.MAILBOX_ADDRESS - hook.FREE_START
    if not any(found) or memory.read_bytes(region.call_site, 4) == region.call_site_context[12:16]:
        raise ProbeError("No DeathLink hook in memory (disc without hook, or a savestate from one)")
    if memory.read_bytes(region.call_site, 4) != call:
        raise ProbeError(f"The call at {region.call_site:#010x} is not the hook's")
    if struct.unpack_from(">II", found, mailbox) != (hook.MAILBOX_MAGIC, hook.MAILBOX_VERSION):
        raise ProbeError("Mailbox magic or ABI version does not match")
    for buffer in (expected, found):
        buffer[mailbox + MUTABLE[0] : mailbox + MUTABLE[1]] = bytes(MUTABLE[1] - MUTABLE[0])
    if found != expected:
        offset = next(i for i, (a, b) in enumerate(zip(found, expected)) if a != b)
        raise ProbeError(f"Hook bytes differ at {hook.FREE_START + offset:#010x}")


def read_mailbox(memory) -> Mailbox:
    raw = memory.read_bytes(hook.MAILBOX_ADDRESS, hook.MAILBOX_SIZE)
    return Mailbox(*struct.unpack_from(">9I", raw, hook.OFF_LAST_ID))


def closed_gates(sample: probe.Sample, gates: probe.Gates) -> list[str]:
    """Client conditions C2 and C3 (T55) that do not hold."""
    energy = sample.energy
    checks = {
        "player": sample.ps != 0 and sample.ps == sample.player_ps,
        "area": sample.area not in (None, 0xFFFFFFFF),
        "H4 alive": sample.alive == 1,
        "H4 timer": sample.timer == 0,
        "H4 energy": energy is not None and math.isfinite(energy) and energy > 0,
        "H5 cinematic": gates.cinematic == 0,
        "H6 control": gates.control_flags is not None and bool(gates.control_flags & 0x20),
        "H7 state": (gates.state, gates.load_stage, gates.transition) == (0, 6, 0),
        "H8 skip": gates.skip is not None and not gates.skip & 0x20,
        "H9 world": sample.world not in (0, 0xFFFFFFFFFFFFFFFF, probe.FRONTEND, PHAAZE),
    }
    return [name for name, holds in checks.items() if not holds]


class Session:
    def __init__(self, memory, game_id: bytes, seed: bytes, deflicker: str, log_dir: Path | None = None,
                 clock=time.perf_counter, sleep=time.sleep, rng=random.SystemRandom(), say=print) -> None:
        self.memory, self.game_id, self.seed, self.deflicker = memory, game_id, seed, deflicker
        self.log_dir, self.clock, self.sleep, self.rng, self.say = log_dir, clock, sleep, rng, say
        self.start = clock()
        self.used: set[int] = set()
        if log_dir and (journal := log_dir / "used_ids.txt").is_file():
            self.used = {int(line, 16) for line in journal.read_text().split()}

    # --- reading --------------------------------------------------------------------------------------------------

    def verify(self) -> None:
        try:
            probe.verify(self.memory, self.game_id, self.seed, self.deflicker)
        except ValueError as error:
            raise ProbeError(str(error)) from error
        verify_hook(self.memory, self.game_id)

    def snapshot(self) -> tuple[probe.Sample, probe.Gates, Mailbox]:
        return (probe.read_sample(self.memory, self.game_id), probe.read_gates(self.memory, self.game_id),
                read_mailbox(self.memory))

    def record(self, event: str, snapshot) -> dict:
        sample, gates, mailbox = snapshot
        entry = {"event": event, "t": round(self.clock() - self.start, 4), "utc_ns": time.time_ns(),
                 **dict(zip(probe.COLUMNS, sample.row())), **dict(zip(probe.GATE_COLUMNS, gates.row())),
                 **{name: getattr(mailbox, name) for name in MAILBOX_COLUMNS}}
        if self.log_dir:
            with (self.log_dir / "mailbox.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps(entry) + "\n")
        return entry

    def describe(self, snapshot) -> str:
        sample, gates, mailbox = snapshot
        return (f"frame={gates.frame} world={sample.world:016x} area={sample.area} player={sample.player:#010x} "
                f"energy={sample.energy} alive={sample.alive_byte} timer={sample.timer} morph={gates.morph} "
                f"phase={gates.phase} difficulty={gates.difficulty} state={gates.state}/{gates.load_stage}/"
                f"{gates.transition} cinematic={gates.cinematic} visor={gates.visor}\n  {mailbox.describe()}\n"
                f"  closed: {closed_gates(sample, gates) or 'none'}")

    # --- writing --------------------------------------------------------------------------------------------------

    def _write(self, offset: int, value: int) -> None:
        """The only function that writes to the game."""
        if offset not in CLIENT_OFFSETS:
            raise ProbeError(f"offset {offset:#x} is not in the client line")
        self.memory.write_bytes(hook.MAILBOX_ADDRESS + offset, struct.pack(">I", value & 0xFFFFFFFF))

    def new_id(self) -> int:
        while True:
            identifier = self.rng.randrange(1, 1 << 32)
            if identifier not in self.used and identifier != read_mailbox(self.memory).last_id:
                return identifier

    def publish(self, identifier: int, issue_frame: int, check: int | None = None) -> None:
        self.verify()
        if read_mailbox(self.memory).request_id != 0:
            raise ProbeError("A request is already in the mailbox, withdraw it first")
        self.used.add(identifier)
        if self.log_dir:
            with (self.log_dir / "used_ids.txt").open("a", encoding="ascii") as file:
                file.write(f"{identifier:08x}\n")
        self._write(hook.OFF_ISSUE_FRAME, issue_frame)
        self._write(hook.OFF_REQUEST_CHECK, identifier ^ hook.MAILBOX_MAGIC if check is None else check)
        self._write(hook.OFF_REQUEST_ID, identifier)

    def withdraw(self) -> None:
        """Rule 5. Safe at any time after :meth:`verify`."""
        verify_hook(self.memory, self.game_id)
        self._write(hook.OFF_REQUEST_ID, 0)
        self._write(hook.OFF_REQUEST_CHECK, 0)
        self._write(hook.OFF_ISSUE_FRAME, 0)

    # --- requests -------------------------------------------------------------------------------------------------

    def check_active_play(self) -> tuple[probe.Sample, probe.Gates, Mailbox]:
        """C2 to C4: two matching polls with a plausibly advancing frame counter."""
        self.verify()
        first, started = self.snapshot(), self.clock()
        self.sleep(0.25)
        second, elapsed = self.snapshot(), self.clock() - started
        for sample, gates, _ in (first, second):
            if closed := closed_gates(sample, gates):
                raise ProbeError(f"Not in active play: {', '.join(closed)}")
        if first[0].identity != second[0].identity:
            raise ProbeError("Player, world or area changed between the polls")
        advance = second[1].frame - first[1].frame
        if not 1 <= advance <= elapsed * 120 + 5:
            raise ProbeError(f"The frame counter advanced by {advance} in {elapsed:.2f} s")
        return second

    def follow(self, identifier: int, seconds: float, withdraw_after: float | None, name: str) -> dict:
        """Poll until ``seconds`` are over. Withdraws once if the ID is not consumed in time."""
        consumed, withdrawn, dead_at, gone_at = None, None, None, None
        fresh = read_mailbox(self.memory).last_id != identifier or name != "same-id"
        lowest = hook.GATE_FRAMES
        started = self.clock()
        file = None
        writer = None
        if self.log_dir:
            file = (self.log_dir / f"follow-{name}-{identifier:08x}-{int(time.time())}.csv").open(
                "w", newline="", encoding="utf-8")
            writer = csv.writer(file)
            writer.writerow(("elapsed_s", *probe.COLUMNS, *probe.GATE_COLUMNS, *MAILBOX_COLUMNS))
        energies = []
        try:
            while (elapsed := self.clock() - started) < seconds:
                sample, gates, mailbox = self.snapshot()
                if writer:
                    writer.writerow((f"{elapsed:.4f}", *sample.row(), *gates.row(),
                                     *(getattr(mailbox, column) for column in MAILBOX_COLUMNS)))
                taken = mailbox.last_id == identifier and mailbox.result != hook.RESULT_FIRING
                if fresh and consumed is None and taken:
                    consumed = {"after_s": round(elapsed, 4), "result": mailbox.result, "frame": mailbox.gate_frame,
                                "gate_fail": mailbox.gate_fail, "energy": sample.energy}
                if sample.energy is not None and (not energies or energies[-1][1] != sample.energy):
                    energies.append((round(elapsed, 3), sample.energy))
                lowest = min(lowest, mailbox.gate_frames)
                if dead_at is None and sample.alive == 0:
                    dead_at = round(elapsed, 4)
                if dead_at is not None and gone_at is None and sample.timer is None:
                    gone_at = round(elapsed, 4)
                if withdrawn is None and withdraw_after is not None and elapsed >= withdraw_after:
                    self.withdraw()
                    withdrawn = round(elapsed, 4)
                self.sleep(0.005)
        finally:
            if file:
                file.close()
            if withdrawn is None and read_mailbox(self.memory).request_id == identifier:
                self.withdraw()  # never leave a request behind, also after an error or Ctrl+C
                withdrawn = round(self.clock() - started, 4)
        return {"id": f"{identifier:#010x}", "consumed": consumed, "withdrawn_s": withdrawn, "alive_clear_s": dead_at,
                "player_gone_s": gone_at, "lowest_count": lowest, "energies": energies[:40]}

    def report(self, name: str, before, result: dict) -> dict:
        after = self.snapshot()
        self.record(name + " after", after)
        if self.log_dir:
            with (self.log_dir / "requests.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps({"name": name, "utc_ns": time.time_ns(), "issue_frame": before[1].frame,
                                       "before_mailbox": before[2].describe(), **result}) + "\n")
        self.say(f"[{name}] before: {self.describe(before)}")
        self.say(json.dumps(result))
        self.say(f"[{name}] after: {self.describe(after)}")
        return result

    def request(self, name: str, seconds: float, below: int | None = None, arm: float = 60) -> dict:
        """One regular request. With ``below`` it waits until the hook's count was restarted."""
        if below is not None:
            self.verify()
            end = self.clock() + arm
            while not 0 < read_mailbox(self.memory).gate_frames < below:
                if self.clock() > end:
                    raise ProbeError("The frame count was not restarted in time, nothing written")
                self.sleep(0.002)
            before = self.snapshot()
            if closed := closed_gates(*before[:2]):
                raise ProbeError(f"Not in active play: {', '.join(closed)}")
        else:
            before = self.check_active_play()
        identifier = self.new_id()
        self.record(name + " before", before)
        self.publish(identifier, before[1].frame)
        return self.report(name, before, self.follow(identifier, seconds, POLL if below is None else 2 * POLL, name))

    def case(self, kind: str, seconds: float) -> dict:
        """Mailbox cases that a client must never cause, or that must have no effect (checklist 15 to 17)."""
        self.verify()
        before = self.snapshot()
        frame, mailbox = before[1].frame, before[2]
        if kind == "closed":
            if not closed_gates(*before[:2]):
                raise ProbeError("All gates are open, this would be a regular request")
            identifier, issue_frame, check, withdraw_after = self.new_id(), frame, None, None
        else:
            before = self.check_active_play()
            frame, mailbox = before[1].frame, before[2]
            identifier, issue_frame, check, withdraw_after = self.new_id(), frame, None, POLL
            if kind == "same-id":
                if mailbox.last_id == 0:
                    raise ProbeError("No ID was consumed yet")
                identifier = mailbox.last_id
            elif kind == "expired":
                issue_frame = frame - hook.LEASE_FRAMES - 30
            elif kind == "future":
                issue_frame = frame + 10000
            elif kind == "half-written":
                check = identifier ^ hook.MAILBOX_MAGIC ^ 1
            elif kind == "withdrawn":
                # Publish while the hook still counts, withdraw before it reaches 30.
                end = self.clock() + 60
                while not 0 < read_mailbox(self.memory).gate_frames < 10:
                    if self.clock() > end:
                        raise ProbeError("The frame count was not restarted in time, nothing written")
                    self.sleep(0.002)
                before = self.snapshot()
                issue_frame, withdraw_after = before[1].frame, 0.1
            else:
                raise ProbeError(f"unknown case {kind}")
        self.record("case-" + kind + " before", before)
        self.publish(identifier, issue_frame, check)
        return self.report("case-" + kind, before, self.follow(identifier, seconds, withdraw_after, kind))

    def hold(self, seconds: float) -> dict:
        """Leave a request pending while the emulator is paused, so that a savestate can capture it. Then withdraw."""
        self.verify()
        before = self.snapshot()
        if closed := closed_gates(*before[:2]):
            raise ProbeError(f"Not in active play: {', '.join(closed)}")
        self.sleep(0.5)
        if self.snapshot()[1].frame != before[1].frame:
            raise ProbeError("Pause the emulator first")
        identifier = self.new_id()
        self.publish(identifier, before[1].frame)
        self.say(f"Request {identifier:#010x} is pending. Save the state now, do not resume.")
        end = self.clock() + seconds
        while self.clock() < end:
            mailbox = read_mailbox(self.memory)
            if mailbox.last_id == identifier or mailbox.request_id != identifier:
                raise ProbeError(f"The pending request changed: {mailbox.describe()}")
            self.sleep(0.02)
        self.withdraw()
        result = {"id": f"{identifier:#010x}", "held_s": seconds, "withdrawn": True,
                  "mailbox": read_mailbox(self.memory).describe()}
        self.record("hold", before)
        self.say(json.dumps(result))
        return result

    # --- observing ------------------------------------------------------------------------------------------------

    def watch(self, seconds: float, interval: float) -> dict:
        """Read only. Prints every change worth knowing and checks the whole hook area twice a second."""
        last = None
        hook_ok: bool | None = None
        next_check = 0.0
        statistics = {"samples": 0, "checks": 0, "hook_lost": 0, "fails": {}, "max_gate_frames": 0}
        started = self.clock()
        while (elapsed := self.clock() - started) < seconds:
            try:
                if elapsed >= next_check:
                    next_check = elapsed + POLL
                    try:
                        self.verify()
                        ok, reason = True, ""
                    except ProbeError as error:
                        ok, reason = False, str(error)
                    statistics["checks"] += 1
                    statistics["hook_lost"] += not ok
                    if ok is not hook_ok:
                        self.say(f"{elapsed:9.2f} hook {'verified' if ok else 'NOT VERIFIED: ' + reason}")
                        hook_ok = ok
                snapshot = self.snapshot()
            except RuntimeError as error:
                if hook_ok is not None:
                    self.say(f"{elapsed:9.2f} memory unavailable: {error}")
                    hook_ok, last = None, None
                self.sleep(0.5)
                try:
                    self.memory.hook()
                except RuntimeError:
                    pass
                continue
            sample, gates, mailbox = snapshot
            statistics["samples"] += 1
            statistics["max_gate_frames"] = max(statistics["max_gate_frames"], mailbox.gate_frames)
            statistics["fails"][mailbox.gate_fail] = statistics["fails"].get(mailbox.gate_fail, 0) + 1
            key = (mailbox.last_id, mailbox.result, mailbox.gate_fail, mailbox.gate_frames >= hook.GATE_FRAMES,
                   mailbox.request_id, sample.world, sample.area, sample.alive, gates.state, gates.load_stage,
                   gates.transition, gates.cinematic, gates.morph, gates.phase, sample.vtable != 0)
            back = last is not None and gates.frame < last[1].frame
            restart = last is not None and mailbox.gate_frames < last[2].gate_frames
            if last is None or key != last[3] or back or restart:
                note = (" FRAME BACK" if back else "") + (" COUNT RESTART" if restart else "")
                stalled = "" if last is None else f" d{gates.frame - last[1].frame:+d}"
                self.say(f"{elapsed:9.2f} f{gates.frame}{stalled} w{sample.world:016x}/{sample.area} "
                         f"hp={sample.energy} alive={sample.alive} t={sample.timer} morph={gates.morph} "
                         f"phase={gates.phase} st={gates.state}/{gates.load_stage}/{gates.transition} "
                         f"cin={gates.cinematic} | count={mailbox.gate_frames} fail={mailbox.gate_fail} "
                         f"last={mailbox.last_id:08x}/{mailbox.result} req={mailbox.request_id:08x}{note}")
                self.record("watch" + note, snapshot)
            last = (*snapshot, key)
            self.sleep(interval)
        self.say(json.dumps(statistics))
        return statistics


CASES = ("same-id", "expired", "future", "half-written", "withdrawn", "closed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--game-id", choices=sorted(game.decode() for game in BUILDS), required=True)
    parser.add_argument("--seed-id", type=parse_seed_id, required=True)
    parser.add_argument("--deflicker", choices=probe.FILTER_BYTES, required=True)
    parser.add_argument("--log-dir", type=Path, help="existing folder outside the repository")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="verify and show one sample, read only")
    watch = sub.add_parser("watch", help="show changes, read only")
    watch.add_argument("--seconds", type=float, default=300)
    watch.add_argument("--interval", type=float, default=0.005)
    request = sub.add_parser("request", help="publish exactly one request")
    request.add_argument("--name", required=True)
    request.add_argument("--seconds", type=float, default=8, help="how long to record afterwards")
    request.add_argument("--below", type=int, help="wait until the frame count was restarted and is below this value")
    case = sub.add_parser("case", help="one mailbox test case")
    case.add_argument("kind", choices=CASES)
    case.add_argument("--seconds", type=float, default=3)
    hold = sub.add_parser("hold", help="keep one request pending in a paused emulator, then withdraw it")
    hold.add_argument("--seconds", type=float, default=45)
    sub.add_parser("withdraw", help="clear the client line")
    args = parser.parse_args()
    if args.log_dir is not None and not args.log_dir.is_dir():
        parser.error("--log-dir must be an existing folder")

    import dolphin_memory_engine as memory

    session = Session(memory, args.game_id.encode("ascii"), args.seed_id, args.deflicker, args.log_dir,
                      say=lambda text: print(text, flush=True))
    try:
        if args.command == "watch":
            memory.hook()
            session.watch(args.seconds, args.interval)
            return
        session.verify()
        print(f"Verified {args.game_id} Rev 0, seed {args.seed_id.hex()}, Deflicker {args.deflicker}, hook code, "
              "record, call, magic and ABI version.", flush=True)
        if args.command == "status":
            snapshot = session.snapshot()
            session.record("status", snapshot)
            print(session.describe(snapshot))
        elif args.command == "request":
            session.request(args.name, args.seconds, args.below)
        elif args.command == "case":
            session.case(args.kind, args.seconds)
        elif args.command == "hold":
            session.hold(args.seconds)
        else:
            session.withdraw()
            print(read_mailbox(memory).describe())
    except (RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
