"""In-game messages in the client (T63, docs/AP_INGAME_MESSAGES_T63.md): queue, gates, mailbox handshake, savestates and
the network side, against the real message hook bytes of both regions in the interpreter. Offline only.

The HUD is a model of what the T63 static check found: DisplayHudMemo starts the memo timer and keeps a shallow
reference to the text, the timer counts down once per frame and the reference is reset to an empty string at 0.
"""

from __future__ import annotations

import logging
import random
import struct
import unittest

from CommonClient import process_server_cmd
from NetUtils import NetworkItem, NetworkSlot, SlotType

from ..client import messages
from ..client.messages import (AFTER_CHECK, ITEM_DURATION, MAX_QUEUE, MAX_SAME_KIND, WARNING_DURATION, InGameMessages,
                               Kind, Message, Problem, game_text)
from ..items import item_name_to_id
from ..patcher import deathlink_hook
from ..patcher import message_hook as hook
from .fake_memory import CPLAYER
from .hooked_game import STACK, DeathLinkCase, HookedGame

HUD, WINDOW, PANE, EMPTY = 0x80730000, 0x80731000, 0x80732000, 0x80733000
MISSILE = item_name_to_id["Missile Expansion"]


def f32(value: float) -> int:
    return struct.unpack(">I", struct.pack(">f", value))[0]


class MessageGame(HookedGame):
    """``HookedGame`` with the message hook (and the DeathLink hook only if ``deathlink``) and a HUD."""

    def __init__(self, game_id: bytes, deathlink: bool = False, messages_hook: bool = True) -> None:
        self.shown: list[tuple[str, float, int]] = []  # text, duration, frame
        super().__init__(game_id, with_hook=deathlink)
        self.message_region = hook.region_for_game_id(game_id.decode())
        self.memory.poke(self.message_region.call_site - 12, self.message_region.call_site_context)
        if messages_hook:
            self.install_messages()
        self.cpu.native[self.message_region.original_routine] = lambda cpu: None
        self.cpu.native[self.message_region.display_hud_memo] = self._display
        self.memo_ticks = True  # the HUD counts its memo timer down (not while paused)
        self.set_hud()

    def install_messages(self) -> None:
        for address, data in hook.patches(self.message_region):
            self.memory.poke(address, data)

    def set_hud(self) -> None:
        self.memory.poke(HUD, bytes(hook.HUD_EXTENT))
        self.u32(self.message_region.samus_hud_pointer, HUD)
        self.u32(HUD + hook.HUD_WINDOW, WINDOW)
        self.u32(HUD + hook.HUD_PANE, PANE)
        self.u32(HUD + hook.HUD_MEMO_TEXT, EMPTY)

    @property
    def memo_timer(self) -> float:
        return struct.unpack(">f", self.memory.peek(HUD + self.message_region.memo_timer_offset, 4))[0]

    @memo_timer.setter
    def memo_timer(self, value: float) -> None:
        self.u32(HUD + self.message_region.memo_timer_offset, f32(value) if value > 0 else 0)
        if value <= 0:
            self.u32(HUD + hook.HUD_MEMO_TEXT, EMPTY)

    def _display(self, cpu) -> None:
        data, _, length = (cpu.memory.read_u32(cpu.gpr[3] + offset) for offset in (0, 4, 8))
        text = b"".join(cpu.memory.read(data + 2 * i, 2) for i in range(length)).decode("utf-16-be")
        duration, = struct.unpack(">f", cpu.memory.read(cpu.gpr[4], 4))
        self.shown.append((text, duration, self.frame))
        self.u32(HUD + self.message_region.memo_timer_offset, cpu.memory.read_u32(cpu.gpr[4]))
        for offset in (0, 4, 8):
            self.u32(HUD + hook.HUD_MEMO_TEXT + offset, cpu.memory.read_u32(cpu.gpr[3] + offset))

    @property
    def hooked(self) -> bool:  # the player tick runs; each hook is looked at in ``_hook``
        return self.hook_runs

    def _hook(self, tick_return: int) -> None:
        dl = deathlink_hook.region_for_game_id(self.message_region.game_id)
        if self.memory.peek(dl.call_site, 4) == deathlink_hook.branch_link(dl.call_site, deathlink_hook.CODE_ADDRESS):
            super()._hook(tick_return)
        call = hook.branch_link(self.message_region.call_site, hook.CODE_ADDRESS)
        if self.memory.peek(self.message_region.call_site, 4) == call:
            cpu = self.cpu
            cpu.gpr = [0] * 32
            cpu.gpr[1], cpu.gpr[30], cpu.gpr[31] = STACK, CPLAYER, self.sm
            cpu.call(hook.CODE_ADDRESS, self.message_region.call_site + 4)
        if self.memo_ticks and self.memo_timer > 0:
            self.memo_timer = self.memo_timer - 1 / 60

    # the message hook's mailbox, not the DeathLink hook's
    def mailbox(self, offset: int) -> int:
        return self.get(hook.MAILBOX_ADDRESS + offset)

    def set_mailbox(self, offset: int, value: int) -> None:
        self.u32(hook.MAILBOX_ADDRESS + offset, value)

    @property
    def request_id(self) -> int:
        return self.mailbox(hook.OFF_REQUEST_ID)

    @property
    def outcome(self) -> tuple[int, int]:
        return self.mailbox(hook.OFF_LAST_ID), self.mailbox(hook.OFF_RESULT)

    def text_buffer(self) -> str:
        data = self.memory.peek(hook.TEXT_ADDRESS, hook.TEXT_SIZE)
        return data.decode("utf-16-be").split("\0", 1)[0]


class MessageCase(DeathLinkCase):
    death_link = False
    ingame_messages: object = True

    def setUp(self) -> None:
        super().setUp()
        self.game = MessageGame(self.game_id)

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.ctx.messages.clock = self.clock
        self.ctx.messages.rng = random.Random(63)

    async def connect(self, ctx=None, **kwargs):
        kwargs.setdefault("ingame_messages", self.ingame_messages)
        await super().connect(ctx, **kwargs)

    async def items(self, index: int, *items: tuple[int, int]) -> None:
        """ReceivedItems: (item, sending player) each."""
        await process_server_cmd(self.ctx, {"cmd": "ReceivedItems", "index": index, "items": [
            NetworkItem(item, 0x1000 + n, player, 0) for n, (item, player) in enumerate(items)]})

    async def ready(self) -> None:
        """Connected and verified, the mailbox state is known."""
        await self.connect()
        await self.poll(2)
        self.assertIsNone(self.ctx.messages.problem, self.ctx.messages.status())

    def assert_quiet(self) -> None:
        """No message request in the game."""
        self.assertEqual(self.game.request_id, 0)
        self.assertEqual(self.game.mailbox(hook.OFF_REQUEST_CHECK), 0)

    def texts(self) -> list[str]:
        return [text for text, _, _ in self.game.shown]

    def message_writes(self) -> list[tuple[int, bytes]]:
        return [(address, data) for address, data in self.game.memory.writes
                if hook.DATA_START <= address < hook.DATA_END]


class Delivery(MessageCase):
    async def test_received_item_is_shown_once(self) -> None:
        await self.ready()
        await self.items(0, (MISSILE, 2))  # the list after connecting: no in-game text
        await self.items(1, (MISSILE, 2), (MISSILE, 1))  # the second is this slot's own item
        await self.poll(4)
        self.assertEqual(self.texts(), ["Received Missile Expansion from Finder"])
        text, duration, _ = self.game.shown[0]
        self.assertEqual(duration, ITEM_DURATION)
        await self.poll(20)
        self.assertEqual(len(self.game.shown), 1)
        self.assertEqual(self.ctx.messages.shown, 1)
        self.assert_quiet()
        self.assertIn("1 shown", self.ctx.messages.status())

    async def test_sent_item(self) -> None:
        await self.ready()
        self.ctx.slot_info = {2: NetworkSlot("Finder", "Other Game", SlotType.player),
                              3: NetworkSlot("Link", "Other Game", SlotType.player)}
        await process_server_cmd(self.ctx, {"cmd": "PrintJSON", "type": "ItemSend", "receiving": 2,
                                            "item": NetworkItem(77, 0x1000, 1, 0), "data": [{"text": "x"}]})
        # not this slot's: someone else found it, or it stays in this slot
        await process_server_cmd(self.ctx, {"cmd": "PrintJSON", "type": "ItemSend", "receiving": 3,
                                            "item": NetworkItem(77, 0x1000, 2, 0), "data": [{"text": "x"}]})
        await process_server_cmd(self.ctx, {"cmd": "PrintJSON", "type": "ItemSend", "receiving": 1,
                                            "item": NetworkItem(MISSILE, 0x1000, 1, 0), "data": [{"text": "x"}]})
        self.assertEqual([message.text for message in self.ctx.messages.queue], [self.ctx.messages.queue[0].text])
        self.assertTrue(self.ctx.messages.queue[0].text.startswith("Sent "))
        self.assertTrue(self.ctx.messages.queue[0].text.endswith(" to Finder"))
        await self.poll(4)
        self.assertEqual(len(self.game.shown), 1)

    async def test_messages_are_spaced(self) -> None:
        await self.ready()
        await self.items(0, (MISSILE, 2))
        await self.items(1, (MISSILE, 2), (MISSILE, 2), (MISSILE, 3))
        await self.poll(40)
        self.assertEqual(len(self.game.shown), 3)
        frames = [frame for _, _, frame in self.game.shown]
        gaps = [later - earlier for earlier, later in zip(frames, frames[1:])]
        self.assertTrue(all(gap >= (ITEM_DURATION + messages.GAP) * 60 for gap in gaps), gaps)
        self.assertEqual(self.texts()[2], "Received Missile Expansion from Link")

    async def test_warning_comes_first_and_stays_longer(self) -> None:
        await self.ready()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        self.ctx.messages.add("Olympus: collect both pickups before you leave", Kind.WARNING)
        await self.poll(2)
        self.assertEqual(self.game.shown[0][:2], ("Olympus: collect both pickups before you leave", WARNING_DURATION))

    async def test_waits_after_a_location_check(self) -> None:
        await self.ready()
        self.ctx.messages.location_checked()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(2)  # 1.0 s
        self.assertEqual(self.game.shown, [])
        await self.poll(3)
        self.assertEqual(len(self.game.shown), 1)
        self.assertGreaterEqual(AFTER_CHECK, 1.0)

    async def test_text_in_ram_is_the_shown_text(self) -> None:
        await self.ready()
        self.ctx.messages.add("Received Ünïcödé & Co. from Finder", Kind.RECEIVED)
        await self.poll(2)
        self.assertEqual(self.texts(), ["Received Unicode + Co. from Finder"])
        self.assertEqual(self.game.text_buffer(), "Received Unicode + Co. from Finder")


class Gates(MessageCase):
    async def held(self, mode: str) -> None:
        await self.ready()
        self.game.set_mode(mode)
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(6)
        self.assertEqual(self.game.shown, [], mode)
        self.game.set_play()
        await self.poll(4)
        self.assertEqual(self.texts(), ["Received A from Finder"], mode)

    async def test_pause(self) -> None:
        await self.held("pause")

    async def test_scan(self) -> None:
        await self.held("scan")

    async def test_cutscene(self) -> None:
        await self.held("cutscene")

    async def test_skip(self) -> None:
        await self.held("skip")

    async def test_cockpit(self) -> None:
        await self.held("cockpit")

    async def test_busy_hud_gets_no_request(self) -> None:
        await self.ready()
        writes = len(self.message_writes())
        for offset, value in ((hook.HUD_DEFERRED_HINT, 0x80F00000), (hook.HUD_MEMO_TEXT, hook.TEXT_ADDRESS)):
            self.game.u32(HUD + offset, value)
            self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
            await self.poll(4)
            self.assertEqual(self.game.shown, [])
            self.assertEqual(len(self.message_writes()), writes)  # not even the text
            self.game.set_hud()
            await self.poll(3)
            self.assertEqual(len(self.game.shown), 1)
            self.game.shown.clear()
            await self.poll(12)
            writes = len(self.message_writes())

    async def test_own_memo_in_between_expires_and_retries(self) -> None:
        """The hook finds the HUD busy for the whole lease (a game memo that the client did not see)."""
        await self.ready()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        original = self.ctx.messages._hud_busy
        self.ctx.messages._hud_busy = lambda: False
        self.game.memo_ticks = False
        self.game.memo_timer = 2.0
        self.game.u32(HUD + hook.HUD_MEMO_TEXT, EMPTY)
        await self.poll(2)
        self.assertNotEqual(self.game.request_id, 0)
        first = self.game.request_id
        await self.poll(12)  # 300 frames: expired, the message is requested again with a new ID
        self.assertEqual(self.game.outcome, (first, hook.RESULT_EXPIRED))
        request = self.ctx.messages.request
        self.assertNotEqual(request.id, first)
        self.assertEqual(request.message.attempts, 1)
        self.assertEqual(self.game.shown, [])
        self.ctx.messages._hud_busy = original
        self.game.memo_ticks = True
        await self.poll(10)
        self.assertEqual(self.texts(), ["Received A from Finder"])

    async def test_request_is_withdrawn_when_the_game_is_stopped(self) -> None:
        await self.ready()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(1)
        request = self.ctx.messages.request
        self.assertIsNotNone(request)
        self.game.mode = "loading"  # the tick does not run, the request stays open
        await self.poll(int(messages.MAX_PENDING / 0.5) + 2)
        self.assert_quiet()
        self.assertIsNone(self.ctx.messages.request)
        self.assertEqual(self.ctx.messages.queue[0].text, "Received A from Finder")
        self.game.set_play()
        await self.poll(4)
        self.assertEqual(self.texts(), ["Received A from Finder"])


class Robustness(MessageCase):
    async def test_off_without_the_option(self) -> None:
        self.ingame_messages = False
        await self.connect()
        await self.items(0)
        await self.items(0, (MISSILE, 2))
        await self.items(1, (MISSILE, 2), (MISSILE, 2))
        await self.poll(6)
        self.assertEqual(self.message_writes(), [])
        self.assertFalse(any(hook.DATA_START <= address < hook.DATA_END or hook.CODE_START <= address < hook.CODE_END
                             for address, _ in self.game.memory.reads))
        self.assertIn("off (this seed", self.ctx.messages.status())

    async def test_iso_without_the_hook(self) -> None:
        self.game = MessageGame(self.game_id, messages_hook=False)
        self.ctx = self.make_context()
        await self.connect()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(4)
        self.assertEqual(self.message_writes(), [])
        self.assertIs(self.ctx.messages.problem, Problem.NO_HOOK)
        self.assertEqual(len(self.lines("In-game messages are off")), 1)

    async def test_changed_hook(self) -> None:
        self.game.memory.poke(hook.CODE_ADDRESS + 0x40, b"\0\0\0\0")
        await self.connect()
        await self.poll(3)
        self.assertIs(self.ctx.messages.problem, Problem.CHANGED)
        self.assertEqual(self.message_writes(), [])

    async def test_other_seed(self) -> None:
        await self.connect(seed="OtherSeed")
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(3)
        self.assertEqual(self.message_writes(), [])

    async def test_savestate_with_a_shown_message(self) -> None:
        """Loading a savestate from before the request: the client starts over, the message is not lost."""
        await self.ready()
        state = self.game.savestate()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(1)  # published, not taken yet
        self.assertIsNotNone(self.ctx.messages.request)
        self.game.load_savestate(state)
        await self.poll(2)
        await self.poll(16)
        self.assertEqual(self.texts(), ["Received A from Finder"])
        self.assertEqual(self.ctx.messages.shown, 1)

    async def test_savestate_from_after_a_request(self) -> None:
        """Mailbox ahead of the client (another session's request): cleared, never shown by this client twice."""
        await self.ready()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(1)
        state = self.game.savestate()
        await self.poll(16)
        self.assertEqual(len(self.game.shown), 1)
        self.game.load_savestate(state)  # the request is open again in the game
        await self.poll(16)
        self.assertLessEqual(len(self.game.shown), 2)  # E35: at most once more, within the lease
        self.assertEqual(self.ctx.messages.shown, 1)
        self.assert_quiet()

    async def test_stale_request_at_start_is_cleared(self) -> None:
        self.game.set_mailbox(hook.OFF_REQUEST_ID, 0x1234)
        self.game.set_mailbox(hook.OFF_REQUEST_CHECK, 0x1234 ^ hook.MAILBOX_MAGIC)
        self.game.set_mailbox(hook.OFF_ISSUE_FRAME, 0)
        self.game.mode = "loading"
        await self.connect()
        await self.poll(2)
        self.assert_quiet()

    async def test_close_withdraws(self) -> None:
        await self.ready()
        self.game.mode = "pause"
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        self.ctx.messages._may_publish = lambda sample, previous: True
        await self.poll(1)
        self.assertNotEqual(self.game.request_id, 0)
        self.ctx.messages.close()
        self.assert_quiet()

    async def test_messages_never_delay_deathlink(self) -> None:
        self.death_link = True
        self.game = MessageGame(self.game_id, deathlink=True)
        self.ctx = self.make_context()
        self.ctx.messages.clock = self.clock
        await self.start()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.event()
        await self.poll(3)
        self.assertEqual(self.game.cause, "remote")
        self.assertEqual(self.game.hits, 1)

    async def test_read_error_only_costs_the_message_step(self) -> None:
        await self.ready()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)

        def fail(address, size):
            if hook.DATA_START <= address < hook.DATA_END:
                raise RuntimeError("read failed")

        self.game.memory.before_read = fail
        await self.poll(2)
        self.game.memory.before_read = None
        await self.poll(4)
        self.assertEqual(self.texts(), ["Received A from Finder"])


    async def test_write_error_keeps_the_message(self) -> None:
        await self.ready()
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        self.game.memory.fail_write = 1  # the text is written, the next write fails
        await self.poll(1)
        self.game.memory.fail_write = None
        self.assertEqual(self.game.request_id, 0)
        await self.poll(6)
        self.assertEqual(self.texts(), ["Received A from Finder"])

    async def test_old_messages_are_dropped(self) -> None:
        await self.ready()
        self.game.mode = "pause"
        self.ctx.messages.add("Received A from Finder", Kind.RECEIVED)
        await self.poll(int(messages.MAX_AGE / 0.5) + 2)
        self.game.set_play()
        await self.poll(6)
        self.assertEqual(self.game.shown, [])
        self.assertEqual(self.ctx.messages.dropped, 1)


class NtscU(Delivery):
    game_id = b"RM3E01"


class Queue(unittest.TestCase):
    def setUp(self) -> None:
        self.messages = InGameMessages(memory=None, log=logging.getLogger("test"))  # type: ignore[arg-type]
        self.messages.enabled = True

    def test_game_text(self) -> None:
        self.assertEqual(game_text("  Grapple\tLasso  &  Co. ✓ "), "Grapple Lasso + Co. ?")
        self.assertEqual(game_text("Énergie"), "Energie")
        long = game_text("x" * 300)
        self.assertEqual(len(long), hook.MAX_CHARS)
        self.assertTrue(long.endswith("..."))
        self.assertEqual(len(messages.encode(long)), hook.TEXT_SIZE)
        with self.assertRaises(ValueError):
            messages.encode("x" * 128)

    def test_folding(self) -> None:
        for n in range(MAX_SAME_KIND + 4):
            self.messages.add(f"Received {n} from Finder", Kind.RECEIVED)
        self.messages.add("Sent X to Link", Kind.SENT)
        texts = [message.text for message in self.messages.queue]
        self.assertEqual(len(texts), MAX_SAME_KIND + 1)
        self.assertEqual(texts[MAX_SAME_KIND - 1], "Received 5 more items (see the client)")
        self.assertEqual(texts[-1], "Sent X to Link")

    def test_queue_limit(self) -> None:
        for n in range(MAX_QUEUE + 5):
            self.messages.add(f"Warning {n}", Kind.WARNING)
        self.assertEqual(len(self.messages.queue), MAX_QUEUE)
        self.assertEqual(self.messages.dropped, 5)
        self.assertEqual(self.messages.queue[0].text, f"Warning {MAX_QUEUE + 4}")

    def test_disabled_adds_nothing(self) -> None:
        self.messages.enabled = False
        self.messages.add("Received A from Finder", Kind.RECEIVED)
        self.assertEqual(len(self.messages.queue), 0)

    def test_attempts(self) -> None:
        message = Message("A", Kind.RECEIVED, ITEM_DURATION)
        for _ in range(messages.MAX_ATTEMPTS):
            self.messages._requeue(message)
        self.assertEqual(len(self.messages.queue), messages.MAX_ATTEMPTS - 1)
        self.assertEqual(self.messages.dropped, 1)

    def test_configure_other_slot_clears_the_queue(self) -> None:
        self.messages.configure(True, ("seed", 1))
        self.messages.add("Received A from Finder", Kind.RECEIVED)
        self.messages.configure(True, ("seed", 1))
        self.assertEqual(len(self.messages.queue), 1)
        self.messages.configure(True, ("seed", 2))
        self.assertEqual(len(self.messages.queue), 0)
