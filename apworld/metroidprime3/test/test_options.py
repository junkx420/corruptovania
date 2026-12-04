"""T31 (E23): starting item and trick options - pool, slot_data, patch data, regions."""

from __future__ import annotations

import itertools
import unittest
from collections import Counter

from Fill import distribute_items_restrictive

from Options import OptionError
from test.general import gen_steps, setup_multiworld
from worlds.AutoWorld import call_all
from worlds.generic.Rules import locality_rules

from .. import MP3World
from ..data import tricks as trick_data
from ..items import FILLER_ITEM_NAME, pool_names, starting_names
from .. import PLACEMENT_NEUTRAL_OPTIONS
from ..options import (FIXED_STARTING_ITEMS, REMOVABLE_STARTING_ITEMS, InGameMessages, MP3DeathLink, TrickOverrides,
                       death_link_enabled, ingame_messages_enabled, resolve_tricks)
from ..output import build_patch_data
from ..patcher import patch_data
from ..regions import reachable_graph

ALL_KEPT_SUBSETS = [list(kept) for r in range(5) for kept in itertools.combinations(REMOVABLE_STARTING_ITEMS, r)]


def make(seed: int = 1, **options):
    multiworld = setup_multiworld(MP3World, seed=seed, options=options)
    return multiworld, multiworld.worlds[1]


class TestStartingItems(unittest.TestCase):
    def test_default_keeps_all_seven(self) -> None:
        multiworld, world = make()
        self.assertEqual(world.starting_item_names, starting_names())
        self.assertEqual(world.removed_starting_items, [])
        self.assertEqual(Counter(i.name for i in multiworld.itempool), Counter(pool_names()))
        self.assertEqual(world.fill_slot_data()["starting_items"], starting_names())
        self.assertEqual(build_patch_data(multiworld, 1).starting_items, patch_data.STANDARD_STARTING_ITEMS)

    def test_every_choice(self) -> None:
        for kept in ALL_KEPT_SUBSETS:
            with self.subTest(kept=kept):
                multiworld, world = make(starting_items=kept)
                removed = [n for n in REMOVABLE_STARTING_ITEMS if n not in kept]
                expected_start = [n for n in starting_names() if n in set(kept) | set(FIXED_STARTING_ITEMS)]
                self.assertEqual(world.starting_item_names, expected_start)
                self.assertEqual(world.removed_starting_items, removed)
                self.assertEqual(sorted(i.name for i in multiworld.precollected_items[1]), sorted(expected_start))
                chain = [loc.item.name for loc in multiworld.get_locations(1) if loc.address and loc.item]
                pool = Counter(i.name for i in multiworld.itempool) + Counter(chain)  # opening chain (T31)
                self.assertEqual(sum(pool.values()), 99)
                expected_pool = Counter(pool_names()) + Counter(removed)
                expected_pool[FILLER_ITEM_NAME] -= len(removed)
                self.assertEqual(pool, expected_pool)
                for name in removed:
                    self.assertTrue(world.create_item(name).advancement, name)
                slot_data = world.fill_slot_data()
                self.assertEqual(slot_data["starting_items"], expected_start)
                for name in removed:
                    resource = "Morph Ball Bomb" if name == "Morph Ball Bombs" else name
                    self.assertNotIn(resource, slot_data["starting_resources"])
                text = build_patch_data(multiworld, 1).starting_items
                self.assertEqual(sorted(patch_data.starting_item_names(text)),
                                 sorted(set(expected_start) - {"Combat Visor"}))

    def test_fixed_items_cannot_be_removed(self) -> None:
        with self.assertRaises(OptionError):
            multiworld = setup_multiworld(MP3World, seed=1, options={"starting_items": ["Power Beam"]}, steps=())
            multiworld.worlds[1].options.starting_items.verify(MP3World, "Tester1", None)


class TestOpeningChain(unittest.TestCase):
    """opening.py: forward chain of own progression items for small starting inventories (T31)."""

    def chain(self, multiworld) -> list:
        return [loc for loc in multiworld.get_locations(1) if loc.address is not None and loc.item is not None]

    def test_default_has_no_chain(self) -> None:
        multiworld, _ = make()
        self.assertEqual(self.chain(multiworld), [])
        self.assertEqual(dict(multiworld.local_early_items[1]), {"Screw Attack": 1})  # T29 unchanged

    def test_chain_is_placed_forwards(self) -> None:
        for kept, seed in (([], 1), (["Space Jump Boots"], 2), (["Morph Ball", "Space Jump Boots"], 3),
                           (["Charge Beam", "Space Jump Boots", "Morph Ball Bombs"], 4)):
            with self.subTest(kept=kept, seed=seed):
                multiworld, world = make(seed, starting_items=kept)
                self.assertNotIn("Screw Attack", multiworld.local_early_items[1])
                chain = self.chain(multiworld)
                self.assertTrue(chain)
                self.assertEqual(sum(1 for i in multiworld.itempool if i.player == 1) + len(chain), 99)
                for location in chain:
                    self.assertTrue(location.locked)
                    self.assertEqual(location.item.player, 1)
                    self.assertTrue(location.item.advancement)
                # forward: sweeping from the start reaches every chain item, and then at least 8 open checks
                state = multiworld.state.copy()
                state.sweep_for_advancements()
                self.assertTrue(all(loc in state.locations_checked for loc in chain))
                open_checks = [loc for loc in multiworld.get_reachable_locations(state, 1)
                               if loc.address is not None and loc.item is None]
                self.assertGreaterEqual(len(open_checks), 8)

    def test_chain_respects_non_local_items(self) -> None:
        """Main.py applies the locality rules before pre_fill; the chain's can_fill sees them."""
        options = {"starting_items": [], "non_local_items": ["Grapple Swing", "Missile Launcher"]}
        multiworld = setup_multiworld(MP3World, steps=gen_steps[:-1], seed=1, options=options)
        locality_rules(multiworld)
        call_all(multiworld, "pre_fill")
        self.assertNotIn("Grapple Swing", {loc.item.name for loc in self.chain(multiworld)})
        self.assertNotIn("Missile Launcher", {loc.item.name for loc in self.chain(multiworld)})


class TestTricks(unittest.TestCase):
    def test_resolve(self) -> None:
        self.assertEqual(resolve_tricks(0, {}), {})
        advanced = resolve_tricks(3, {})
        self.assertEqual(advanced, trick_data.USABLE_TRICKS)
        self.assertEqual(advanced["Invisible Objects"], 2)
        self.assertEqual(resolve_tricks(1, {}), {name: 1 for name in trick_data.USABLE_TRICKS})
        mixed = resolve_tricks(2, {"Combat": "off", "Movement": "advanced", "Slope Jump": 1})
        self.assertNotIn("Combat", mixed)
        self.assertEqual(mixed["Movement"], 3)
        self.assertEqual(mixed["Slope Jump"], 1)
        self.assertEqual(mixed["Knowledge"], 2)

    def test_override_schema(self) -> None:
        TrickOverrides({"Bomb Jump": "Advanced", "Invisible Objects": "intermediate", "Combat": 0, "Movement": False})
        self.assertNotIn("Movement", resolve_tricks(3, {"Movement": False}))
        for bad in ({"Invisible Objects": "advanced"}, {"Open Barriers from Behind": 3}, {"Bomb Jump": "expert"},
                    {"Fall Respawn Skip": "beginner"}, {"Bomb Jump": True}, {"Bomb Jump": 4}):
            with self.subTest(bad=bad), self.assertRaises(Exception):
                TrickOverrides(bad)

    def test_world_uses_slot_tricks(self) -> None:
        multiworld, world = make(trick_level="advanced")
        self.assertEqual(world.tricks, trick_data.USABLE_TRICKS)
        self.assertEqual(world.fill_slot_data()["tricks"], trick_data.USABLE_TRICKS)
        regions = {r.name for r in multiworld.get_regions(1)}
        default_regions = {r.name for r in make()[0].get_regions(1)}
        self.assertGreaterEqual(regions, default_regions)
        graph = reachable_graph(trick_data.USABLE_TRICKS)
        self.assertEqual(len(regions) - 1, len(graph.nodes))  # + Menu
        self.assertEqual(make()[1].fill_slot_data()["tricks"], {})

    def test_tricks_open_more_with_few_items(self) -> None:
        def sphere0(multiworld) -> int:
            state = multiworld.state.copy()
            state.sweep_for_advancements()
            return len([loc for loc in multiworld.get_reachable_locations(state, 1) if loc.address is not None])
        self.assertGreater(sphere0(make(trick_level="advanced")[0]), sphere0(make()[0]))


class TestDeathLink(unittest.TestCase):
    """T57: Archipelago's DeathLink option, off by default, without influence on the seed."""

    def test_default_off_and_described_as_experimental(self) -> None:
        self.assertEqual(MP3DeathLink.default, 0)
        self.assertIn("EXPERIMENTAL", MP3DeathLink.__doc__)
        self.assertIn("experimental", MP3DeathLink.display_name)
        multiworld, world = make()
        self.assertFalse(world.options.death_link)
        self.assertIs(world.fill_slot_data()["death_link"], False)
        data = build_patch_data(multiworld, 1)
        self.assertFalse(data.death_link)
        self.assertNotIn("death_link", data.to_json())

    def test_enabled(self) -> None:
        multiworld, world = make(death_link=True)
        self.assertIs(world.fill_slot_data()["death_link"], True)
        data = build_patch_data(multiworld, 1)
        self.assertIs(data.to_json()["death_link"], True)
        self.assertEqual(patch_data.from_json(data.to_json()), data)

    def test_same_seed_with_and_without(self) -> None:
        for seed, options in ((1, {}), (7, {"starting_items": ["Morph Ball"]}), (9, {"trick_level": "advanced"})):
            with self.subTest(seed=seed, options=options):
                results = []
                for death_link in (False, True):
                    multiworld = setup_multiworld(MP3World, seed=seed, options={**options, "death_link": death_link})
                    distribute_items_restrictive(multiworld)
                    results.append((
                        {loc.name: loc.item.name for loc in multiworld.get_locations(1) if loc.item},
                        dict(multiworld.local_early_items[1]),
                        build_patch_data(multiworld, 1).pickups,
                    ))
                self.assertEqual(results[0], results[1])

    def test_slot_data_of_older_seeds(self) -> None:
        self.assertFalse(death_link_enabled({"slot_data_version": 1}))


class TestInGameMessages(unittest.TestCase):
    """T63 (E39): opt-in, placement neutral, a patch data key only when on."""

    def test_default_off(self) -> None:
        self.assertEqual(InGameMessages.default, 0)
        self.assertIn("EXPERIMENTAL", InGameMessages.__doc__)
        self.assertIn("experimental", InGameMessages.display_name)
        self.assertIn("ingame_messages", PLACEMENT_NEUTRAL_OPTIONS)
        multiworld, world = make()
        self.assertIs(world.fill_slot_data()["ingame_messages"], False)
        data = build_patch_data(multiworld, 1)
        self.assertFalse(data.ingame_messages)
        self.assertNotIn("ingame_messages", data.to_json())

    def test_enabled(self) -> None:
        multiworld, world = make(ingame_messages=True)
        self.assertIs(world.fill_slot_data()["ingame_messages"], True)
        data = build_patch_data(multiworld, 1)
        self.assertIs(data.to_json()["ingame_messages"], True)
        self.assertEqual(patch_data.from_json(data.to_json()), data)
        self.assertFalse(data.death_link)

    def test_together_with_death_link(self) -> None:
        multiworld, _ = make(ingame_messages=True, death_link=True)
        raw = build_patch_data(multiworld, 1).to_json()
        self.assertIs(raw["ingame_messages"], True)
        self.assertIs(raw["death_link"], True)

    def test_same_seed_with_and_without(self) -> None:
        for seed, options in ((1, {}), (7, {"starting_items": ["Morph Ball"]})):
            with self.subTest(seed=seed, options=options):
                results = []
                for value in (False, True):
                    multiworld = setup_multiworld(MP3World, seed=seed, options={**options, "ingame_messages": value})
                    distribute_items_restrictive(multiworld)
                    data = build_patch_data(multiworld, 1)
                    results.append((
                        {loc.name: loc.item.name for loc in multiworld.get_locations(1) if loc.item},
                        dict(multiworld.local_early_items[1]),
                        data.pickups,
                        {key: value for key, value in data.to_json().items() if key != "ingame_messages"},
                    ))
                self.assertEqual(results[0], results[1])

    def test_slot_data_values(self) -> None:
        self.assertFalse(ingame_messages_enabled({"slot_data_version": 1}))
        for value in (False, 0, None, "true", 2, 1.0):
            self.assertFalse(ingame_messages_enabled({"ingame_messages": value}), value)
        for value in (True, 1):
            self.assertTrue(ingame_messages_enabled({"ingame_messages": value}), value)

    def test_patch_data_rejects_other_types(self) -> None:
        raw = build_patch_data(make()[0], 1).to_json()
        for value in ("true", 1, None):
            with self.subTest(value=value), self.assertRaises(patch_data.PatchDataError):
                patch_data.from_json({**raw, "ingame_messages": value})
        self.assertFalse(patch_data.from_json({**raw, "ingame_messages": False}).ingame_messages)


if __name__ == "__main__":
    unittest.main()
