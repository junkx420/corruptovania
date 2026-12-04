"""T66: the starting location option (data/starts.py, docs/AP_START_LOCATION_T66.md)."""

from __future__ import annotations

import os
import unittest

from BaseClasses import CollectionState, ItemClassification, LocationProgressType
from Fill import distribute_items_restrictive
from test.general import setup_multiworld

from .. import MP3World
from ..data import logic as logic_data
from ..data import starts as start_data
from ..items import BASE_ID
from ..locations import LOCATIONS, node_of
from ..opening import OPENING_TARGET
from ..options import StartingLocation
from ..output import build_patch_data
from ..patcher import patch_data
from ..regions import EVENT_SOURCES, GOAL_EVENT, START_NODE, START_NODES, event_sources, node_name, reachable_graph

NETWORK = "Teleporter Network: default"
EXTRA_STARTS = [key for key in start_data.STARTS if key != start_data.DEFAULT_START]
EXTENDED = os.environ.get("MP3_EXTENDED_FILL_TESTS") == "1"


def make(seed: int = 1, **options):
    multiworld = setup_multiworld(MP3World, seed=seed, options=options)
    return multiworld, multiworld.worlds[1]


class TestStartData(unittest.TestCase):
    def test_option_matches_data(self) -> None:
        self.assertEqual(list(StartingLocation.options)[:len(start_data.STARTS)], list(start_data.STARTS))
        self.assertEqual(StartingLocation.name_lookup[StartingLocation.default], start_data.DEFAULT_START)
        self.assertEqual(START_NODES[start_data.DEFAULT_START], START_NODE)
        self.assertEqual(start_data.STARTS[start_data.DEFAULT_START]["starting_location"],
                         patch_data.STANDARD_STARTING_LOCATION)

    def test_every_start_is_a_free_ship_landing_site(self) -> None:
        for key, node in START_NODES.items():
            with self.subTest(key=key):
                info = logic_data.REGIONS[node[0]]["areas"][node[1]]["nodes"][node[2]]
                self.assertEqual(info["type"], "teleporter_network")
                self.assertEqual(info["is_unlocked"], {"and": []})
                self.assertRegex(start_data.STARTS[key]["starting_location"], r"^custom [0-9a-f]+ [0-9a-f]+$")
                free = [src for src in event_sources(node) if src.event == NETWORK and src.requirement == {"and": []}
                        and src.node == node]
                self.assertEqual(len(free), 1)

    def test_default_sources_are_unchanged(self) -> None:
        """The default start uses the data's sources and labels as they are (independent of event_sources)."""
        expected = []
        for event, info in logic_data.EVENTS.items():
            sources = info["sources"]
            for k, src in enumerate(sources, 1):
                label = f"Event: {event}" if len(sources) == 1 else f"Event: {event} [{k}]"
                expected.append((label, event, tuple(src["node"]), src["requirement"]))
        self.assertEqual([tuple(src) for src in event_sources(START_NODE)], expected)
        self.assertEqual(EVENT_SOURCES, list(event_sources(START_NODE)))

    def test_other_start_moves_only_the_free_network_source(self) -> None:
        for key in EXTRA_STARTS:
            with self.subTest(key=key):
                sources = event_sources(START_NODES[key])
                self.assertEqual(len(sources), len(EVENT_SOURCES))
                self.assertEqual([s for s in sources if s.event != NETWORK],
                                 [s for s in EVENT_SOURCES if s.event != NETWORK])
                self.assertEqual(len({s.location_name for s in sources}), len(sources))
                # Valhalla's ship node now needs the Command Visor like every other landing site
                valhalla = [s for s in sources if s.event == NETWORK and s.node == START_NODE]
                self.assertEqual(len(valhalla), 1)
                self.assertNotEqual(valhalla[0].requirement, {"and": []})

    def test_every_location_reachable_from_every_start(self) -> None:
        for key, node in START_NODES.items():
            with self.subTest(key=key):
                graph = reachable_graph(None, node)
                self.assertEqual({node_of(loc) for loc in LOCATIONS} - graph.nodes, set())
                self.assertIn(GOAL_EVENT, graph.events)


class TestStartingLocationWorld(unittest.TestCase):
    def test_default_world_is_unchanged(self) -> None:
        explicit, world = make(seed=7, starting_location=start_data.DEFAULT_START)
        implicit, _ = make(seed=7)
        self.assertEqual(world.start_node, START_NODE)
        self.assertEqual(dict(explicit.local_early_items[1]), {"Screw Attack": 1})
        for multiworld in (explicit, implicit):
            distribute_items_restrictive(multiworld)
        self.assertEqual({loc.name: loc.item.name for loc in explicit.get_locations(1)},
                         {loc.name: loc.item.name for loc in implicit.get_locations(1)})
        self.assertEqual(build_patch_data(explicit, 1), build_patch_data(implicit, 1))
        self.assertEqual(build_patch_data(implicit, 1).starting_location, patch_data.STANDARD_STARTING_LOCATION)
        self.assertEqual(world.fill_slot_data()["start_location"], list(START_NODE))
        self.assertNotIn("starting_location", world.fill_slot_data()["options"])  # default slot_data unchanged

    def test_other_start(self) -> None:
        key = "norion_docking_hub_alpha"
        multiworld, world = make(seed=3, starting_location=key)
        node = START_NODES[key]
        self.assertEqual(world.start_node, node)
        start, = multiworld.get_region(world.origin_region_name, 1).exits
        self.assertEqual(start.connected_region.name, node_name(node))
        self.assertNotIn("Screw Attack", multiworld.local_early_items[1])
        # the opening chain gives the new start's narrow first sphere room for the fill
        chain = [loc for loc in multiworld.get_locations(1) if loc.address is not None and loc.item is not None]
        self.assertTrue(chain)
        state = multiworld.state.copy()
        state.sweep_for_advancements()
        open_checks = [loc for loc in multiworld.get_reachable_locations(state, 1)
                       if loc.address is not None and loc.item is None]
        self.assertGreaterEqual(len(open_checks), OPENING_TARGET)
        distribute_items_restrictive(multiworld)
        data = build_patch_data(multiworld, 1)
        self.assertEqual(data.starting_location, start_data.STARTS[key]["starting_location"])
        self.assertEqual(patch_data.from_json(data.to_json()), data)
        self.assertEqual(data.randomizer_patch_data()["starting_location"], start_data.STARTS[key]["starting_location"])
        slot_data = world.fill_slot_data()
        self.assertEqual(slot_data["start_location"], list(node))
        self.assertEqual(slot_data["options"]["starting_location"], key)


class TestStartingLocationGeneration(unittest.TestCase):
    """Every start fills completely, stays beatable and keeps every location reachable (accessibility full)."""

    def check(self, key: str, seeds: range, **options) -> None:
        for seed in seeds:
            with self.subTest(key=key, seed=seed, options=options):
                multiworld, _ = make(seed, starting_location=key, **options)
                distribute_items_restrictive(multiworld)
                self.assertFalse(multiworld.get_unfilled_locations())
                state = CollectionState(multiworld)
                state.sweep_for_advancements()
                self.assertTrue(multiworld.has_beaten_game(state, 1))
                self.assertEqual([loc.name for loc in multiworld.get_locations(1) if not loc.can_reach(state)], [])
                for location in multiworld.get_locations(1):
                    if location.address in (BASE_ID + 1, BASE_ID + 2):  # Olympus, after the goal (E24)
                        self.assertEqual(location.progress_type, LocationProgressType.EXCLUDED)
                        self.assertEqual(location.item.classification, ItemClassification.filler)

    def test_every_start(self) -> None:
        seeds = range(1, 201) if EXTENDED else range(1, 11)
        for key in EXTRA_STARTS:
            self.check(key, seeds)

    def test_every_start_with_small_starting_items(self) -> None:
        seeds = range(1, 51) if EXTENDED else range(1, 4)
        for key in EXTRA_STARTS:
            self.check(key, seeds, starting_items=[])
            self.check(key, seeds, starting_items=["Morph Ball"])

    def test_every_start_with_tricks(self) -> None:
        seeds = range(1, 21) if EXTENDED else range(1, 3)
        for key in EXTRA_STARTS:
            self.check(key, seeds, trick_level="advanced")

    def test_random_start(self) -> None:
        keys = set()
        for seed in range(1, 41):
            multiworld, world = make(seed, starting_location="random")
            keys.add(world.start_key)
        self.assertGreater(len(keys), 1)


if __name__ == "__main__":
    unittest.main()
