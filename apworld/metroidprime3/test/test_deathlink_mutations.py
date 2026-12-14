"""Mutation test of the DeathLink safety conditions (T57). Set ``MP3_MUTATION_TESTS=1``, takes some minutes.

Every entry breaks one condition in ``client/deathlink.py`` or ``client/context.py``. The scenarios of
``test_client_deathlink`` have to notice it. ``test_unchanged`` proves that they pass without a change.
"""

from __future__ import annotations

import io
import os
import sys
import types
import unittest
from pathlib import Path

import pytest

from ..client import context, deathlink
from . import test_client_deathlink as scenarios

pytestmark = pytest.mark.skipif(not os.environ.get("MP3_MUTATION_TESTS"), reason="Set MP3_MUTATION_TESTS=1")

D, C = deathlink, context
A, O, L, I, R, N, T, E = ("Activation", "OptOut", "LocalDeath", "Incoming", "Rollback", "Connection", "Items", "Ending")

# (module, scenario class that should notice it first, original, replacement)
MUTATIONS = [
    # opt-out and verification (C1, rule 11)
    (D, O, "        if not self.enabled:\n            return False\n        problem", "        problem"),
    (D, O, "        if not self.enabled or not isinstance(data, dict):", "        if not isinstance(data, dict):"),
    (C, O, "configure(death_link_enabled(self.slot_data),", "configure(True,"),
    (C, A, "wanted = self.deathlink.ready and self.death_link_refusal() is None",
     "wanted = self.deathlink.enabled and self.death_link_refusal() is None"),
    (C, A, "wanted = self.deathlink.ready and self.death_link_refusal() is None", "wanted = self.deathlink.ready"),
    (C, A, '        self.tags.discard("DeathLink")', '        pass'),
    (D, A, "        if header[7]:", "        if False:"),
    (D, A, "        if found != expected_seed:", "        if False:"),
    (D, A, "        except ValueError:\n            return Problem.WAITING", "        except ValueError:\n            found = expected_seed"),
    (D, A, "        if memory.read(region.call_site, 4) != call:", "        if False:"),
    (D, A, "        if (memory.read(hook.CODE_ADDRESS, len(region.code)) != region.code\n                or ", "        if ("),
    (D, A, "\n                or memory.read(hook.RECORD_ADDRESS, len(hook.REQUEST)) != hook.REQUEST", ""),
    (D, A, "hook.MAILBOX_MAGIC, hook.MAILBOX_VERSION):", "hook.MAILBOX_MAGIC, memory.read_u32(hook.MAILBOX_ADDRESS + 4)):"),
    (D, A, "hook.MAILBOX_MAGIC, hook.MAILBOX_VERSION):", "memory.read_u32(hook.MAILBOX_ADDRESS), hook.MAILBOX_VERSION):"),
    (D, A, "or seed is None or self._verify(seed) is not None):", "):"),
    (D, A, "        self._forget()\n        self.problem = problem", "        self.problem = problem"),
    (D, A, "            self._lost(problem)\n            return False", "            self._lost(problem)"),
    (C, E, "        if self._client_status_key not in self.stored_data:", "        if False:"),
    # detection (E32, T55)
    (D, L, "        if not self.armed:\n            self._die(Origin.UNKNOWN, sample)\n            return False\n", ""),
    (D, L, "        if sample.alive or not sample.timer > 0:", "        if sample.alive:"),
    (D, L, "        if sample.alive or not sample.timer > 0:", "        if not sample.timer > 0:"),
    (D, L, "        if advance < 1 or sample.timer * 60 > 2 * advance + 10:", "        if advance < 1:"),
    (D, L, "        self._die(Origin.LOCAL, sample)\n        return True", "        return True"),
    (D, L, "        if not linked:\n            self._disarm()\n", ""),
    (D, L, "self.identity != previous.identity:", "False:"),
    (D, L, "0 <= elapsed <= MAX_GAP and ", ""),
    (D, L, "and 0 <= self.advance(previous) <=", "and self.advance(previous) <="),
    (D, I, "<= elapsed * MAX_FRAMES_PER_SECOND + FRAME_SLACK", "< 1 << 40"),
    (D, L, "identity = (holder, player, game_state, player_state, world)", "identity = (holder, player)"),
    (D, L, "        if self._released or sample.frame", "        if True or sample.frame"),
    (D, L, "        if self._released or sample.frame - self._dead_frame >= SETTLE_FRAMES:", "        if self._released:"),
    (D, L, ("                self.armed = (linked and previous is not None and self.request is None\n"
           "                              and previous.closed_gate == GATE_OPEN and sample.closed_gate == GATE_OPEN\n"
           "                              and sample.advance(previous) >= CONSUME_FRAMES)"),
     "                self.armed = True"),
    (D, L, "and previous.closed_gate == GATE_OPEN and sample.closed_gate == GATE_OPEN", ""),
    (D, L, "MAX_POLL_INTERVAL = 0.5", "MAX_POLL_INTERVAL = 3.0"),
    (C, L, "        if self.deathlink.ready:  # the death sequence", "        if False:  # the death sequence"),
    (C, L, "        if refusal is not None:\n            logger.info", "        if False:\n            logger.info"),
    # gates (C2 to C4)
    *[(D, I, f"        if {condition}:\n            return {gate}", f"        if False:\n            return {gate}")
      for condition, gate in (("self.cinematic is not False", "GATE_CINEMATIC"), ("not self.control", "GATE_CONTROL"),
                              ("self.state != (0, 6, 0)", "GATE_STATE"), ("self.skip is not False", "GATE_SKIP"),
                              ("self.world == PHAAZE_WORLD_ID", "GATE_PHAAZE"))],
    (D, I, "self.area == NO_AREA or ", ""),
    (D, I, "self.world in NO_WORLD or ", ""),
    (D, I, " or not self.inventory:", ":"),
    (D, I, "not self.alive or self.timer != 0 or ", "self.timer != 0 or "),
    (D, I, "or not math.isfinite(self.energy) or self.energy <= 0:", "or self.energy <= 0:"),
    (D, I, "or not math.isfinite(self.energy) or self.energy <= 0:", "or not math.isfinite(self.energy):"),
    (D, I, "memory.read_u32(player) == version.cplayer_vtable\n            and ", ""),
    (D, I, "\n            and memory.read_u32(player + OFF_PLAYER_STATE_POINTER) == player_state", ""),
    (D, I, "value % 4 or not in_ram(value, size if last else offsets[index] + 4)", "not in_ram(value, 4)"),
    (D, I, "        if sample.closed_gate:\n            return GATE_REASONS[sample.closed_gate]\n        if previous", "        if previous"),
    (D, I, "        if previous.closed_gate:\n            return GATE_REASONS[previous.closed_gate]\n", ""),
    (D, I, "        if sample.advance(previous) < 1:", "        if False:"),
    (D, I, "        if self.clock() - event.at > MAX_EVENT_AGE:", "        if False:"),
    (D, I, "        if fresh.closed_gate:", "        if False:"),
    (D, I, "not fresh.follows(sample) or ", ""),
    (D, I, "or mailbox.request_id != 0 or ", "or "),
    (D, I, "mailbox.last_id != self._last_id\n                or seed", "False\n                or seed"),
    # mailbox rules
    (D, I, "        while identifier in (0, mailbox.last_id) or identifier in self._used_ids:", "        while identifier == 0:"),
    (D, I, "in (0, mailbox.last_id) or identifier", "in (0,) or identifier"),
    (D, I, "or identifier in self._used_ids:", ":"),
    (D, I, ("        self._write(hook.OFF_ISSUE_FRAME, fresh.frame)\n        self._write(hook.OFF_REQUEST_CHECK, identifier ^ hook.MAILBOX_MAGIC)\n"
           "        self._write(hook.OFF_REQUEST_ID, identifier)"),
     ("        self._write(hook.OFF_REQUEST_ID, identifier)\n        self._write(hook.OFF_REQUEST_CHECK, identifier ^ hook.MAILBOX_MAGIC)\n"
     "        self._write(hook.OFF_ISSUE_FRAME, fresh.frame)")),
    (D, I, "        self._write(hook.OFF_REQUEST_ID, 0)\n        self._write(hook.OFF_REQUEST_CHECK, 0)\n",
     "        self._write(hook.OFF_REQUEST_CHECK, 0)\n        self._write(hook.OFF_REQUEST_ID, 0)\n"),
    (D, I, "            request.line_set = not self._clear_line(request.seed)\n            request.frame = sample.frame\n",
     "            request.frame = sample.frame\n"),
    (D, I, "                request.line_set = not self._clear_line(request.seed)\n            self._taken", "                request.line_set = False\n            self._taken"),
    (D, I, "        elif not linked or sample.frame - request.frame >= CONSUME_FRAMES:", "        else:"),
    (D, N, "        if self._verify(seed) is not None:\n            return False\n        self._write", "        self._write"),
    (D, N, "        if mailbox.request_id:\n            self.log.info", "        if False:\n            self.log.info"),
    (D, I, "        self._last_id = read_mailbox(self.memory).last_id\n        self.armed = False", "        self._last_id = 0\n        self.armed = False"),
    # results and echo
    (D, I, "            self._die(Origin.REMOTE, sample)\n            self.request = None\n        elif mailbox.result == hook.RESULT_EXPIRED",
     "            self.request = None\n        elif mailbox.result == hook.RESULT_EXPIRED"),
    (D, I, "        if mailbox.result == hook.RESULT_DEAD:", "        if mailbox.result in (hook.RESULT_DEAD, hook.RESULT_FIRING):"),
    (D, I, "            self._quiet_until = sample.frame + SETTLE_FRAMES\n", ""),
    (D, I, "if open_before or self.request is not None or quiet:", "if quiet:"),
    (D, I, "if open_before or self.request is not None or quiet:", "if open_before or self.request is not None:"),
    (D, I, "        if key in self._seen:\n            return timestamp\n", ""),
    (D, I, "        if timestamp in self._own_times or source in own_names:\n            return timestamp\n", ""),
    (D, I, "timestamp in self._own_times or ", ""),
    (D, I, " or source in own_names:", ":"),
    (C, I, "        self.deathlink.sent(timestamp)\n", ""),
    (D, I, "        if not math.isfinite(timestamp) or not source.strip():", "        if not source.strip():"),
    (D, I, "or not isinstance(source, str):", "or False:"),
    (D, I, "        except OverflowError:", "        except KeyError:"),
    (D, I, "        if len(self._times) >= self.limit:", "        if False:"),
    (D, L, ("        if self.dead is not None:\n            return GATE_REASONS[GATE_ALIVE]\n        if self.request is not None:\n"
           "            return \"another DeathLink is still being applied\"\n"), ""),
    (D, I, "        event, self._event = self._event, None\n\n        # The sample", "        event = self._event\n\n        # The sample"),
    # rollback
    (D, R, "        elif self._unexpected(mailbox):", "        elif False:"),
    (D, R, "mailbox.request_id != expected_id or ", ""),
    (D, R, " or mailbox.last_id not in allowed", ""),
    (D, R, "            self._rollback(mailbox, expected_seed)\n            linked = False", "            self._rollback(mailbox, expected_seed)"),
    (D, R, "        if mailbox.request_id:\n            self._clear_line(seed)\n        self._last_id = read_mailbox(self.memory).last_id\n        if self.request",
     "        self._last_id = read_mailbox(self.memory).last_id\n        if self.request"),
    (D, R, "            self._report_drop(self.request, \"a savestate was loaded or the game was reset\")\n            self.request = None\n",
     "            self._report_drop(self.request, \"a savestate was loaded or the game was reset\")\n"),
    (D, R, "        if not self._time_passed(mailbox, sample.time):\n            linked = False\n", ""),
    (D, R, "        sample = self._sample = read_sample(self.memory, self.clock())\n        mailbox = read_mailbox(self.memory)\n",
     "        mailbox = read_mailbox(self.memory)\n        sample = self._sample = read_sample(self.memory, self.clock())\n"),
    # connection, end, restart
    (C, N, "        self.deathlink.server_lost()\n", ""),
    (D, N, "        self._withdraw_quietly(\"the server connection was lost\")\n", ""),
    (D, N, "        self._drop_event(\"the server connection was lost\")\n", ""),
    (C, N, "            self.deathlink.close(\"the client was closed\")", "            pass"),
    (C, N, "                    self.deathlink.close(\"the client had an error\")\n", ""),
    (D, N, "        self._withdraw_quietly(reason)\n", ""),
    (D, N, "        self._forget()\n        self.problem = Problem.WAITING\n\n    def poll_dropped", "    def poll_dropped"),
    (D, N, "        if identity != self._identity or not enabled:", "        if not enabled:"),
    (D, O, "        if identity != self._identity or not enabled:", "        if identity != self._identity:"),
    (C, N, ("            await self.poll_death_link()  # also in menus and while loading, and before any item is given (E31)\n"
           "            state = read_game_state(self.memory)\n"),
     "            state = read_game_state(self.memory)\n            await self.poll_death_link()\n"),
    # items (E31)
    (C, T, "        if self.deathlink.dying:\n            self.giver.reset()", "        if False:\n            self.giver.reset()"),
    (C, T, "            self.giver.reset()  # E31: the loaded save is compared from the start\n", ""),
    (C, T, "        if self.deathlink.holding:\n", "        if False:\n"),
    (C, T, "            return  # E31: keep the pending", "            self.giver.reset()\n            return  # E31: keep the pending"),
    (C, T, "\n                and self.deathlink.refill_allowed())", ")"),
    (D, T, "self.request is not None or self._event is not None)", "self.request is not None)"),
    (D, T, "self.request is not None or self._event is not None)", "self._event is not None)"),
    (D, T, "and sample.has_player and not sample.dying\n", "and sample.has_player\n"),
    (D, T, "\n                and mailbox.request_id == 0 and mailbox.last_id == self._last_id)", ")"),
    # ending
    (C, E, "self.goal_detected or self.finished_game\n                or ", ""),
    (C, E, "\n                or self.stored_data[self._client_status_key] == ClientStatus.CLIENT_GOAL", ""),
    (D, E, "        if refusal is not None:\n            return refusal\n        if self.clock", "        if self.clock"),
]  # fmt: skip


def mutant(module: types.ModuleType, old: str | None, new: str) -> types.ModuleType:
    source = Path(module.__file__).read_text(encoding="utf-8")
    if old is not None:
        assert source.count(old) == 1, f"{source.count(old)} places match {old!r}"
        source = source.replace(old, new)
    result = types.ModuleType(module.__name__ + "_mutant")
    result.__package__, result.__file__ = module.__package__, module.__file__
    sys.modules[result.__name__] = result  # dataclasses look it up
    exec(compile(source, module.__file__, "exec"), result.__dict__)
    return result


def first_failure(classes) -> str | None:
    for case in classes:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(case)
        outcome = unittest.TextTestRunner(stream=io.StringIO(), failfast=True).run(suite)
        for test, _ in outcome.failures + outcome.errors:
            return str(test)
    return None


def run(monkeypatch, module, old: str | None, new: str, classes) -> str | None:
    changed = mutant(module, old, new)
    if module is context:
        monkeypatch.setattr(scenarios.DeathLinkCase, "context_module", changed)
    else:
        for name in ("DeathLink", "MAX_POLL_INTERVAL"):
            monkeypatch.setattr(context, name, getattr(changed, name))
    return first_failure(classes)


@pytest.mark.parametrize("module", (D, C), ids=("deathlink", "context"))
def test_unchanged(monkeypatch, module):
    assert run(monkeypatch, module, None, "", scenarios.SCENARIOS) is None


@pytest.mark.parametrize("module, expected, old, new", MUTATIONS, ids=range(len(MUTATIONS)))
def test_mutation_is_noticed(monkeypatch, module, expected, old, new):
    classes = sorted(scenarios.SCENARIOS, key=lambda case: case.__name__ != expected)
    assert run(monkeypatch, module, old, new, classes), f"nothing noticed: {old!r} -> {new!r}"
