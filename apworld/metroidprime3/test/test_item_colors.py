"""T61 (SPEC E38): pickups of other worlds colored by the placed item's classification."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from BaseClasses import Item, ItemClassification
from Fill import distribute_items_restrictive
from test.general import setup_multiworld

from .. import PLACEMENT_NEUTRAL_OPTIONS, MP3World
from ..items import BASE_ID, GAME_NAME
from ..options import ColoredArchipelagoItems
from ..output import ap_item_name, build_patch_data, write_patch_file
from ..patcher import layout, patch_data
from .test_output import CHECKSFINDER, generate

C = ItemClassification
TIER_NAMES = (layout.AP_ITEM_PROGRESSION, layout.AP_ITEM_USEFUL, layout.AP_ITEM_FILLER)


def expected_tier(item: Item) -> str:
    if item.classification & C.progression:
        return layout.AP_ITEM_PROGRESSION
    if item.classification & C.useful:
        return layout.AP_ITEM_USEFUL
    return layout.AP_ITEM_FILLER


class TestApItemName(unittest.TestCase):
    def test_off_is_always_the_plain_placeholder(self) -> None:
        for classification in (C.progression, C.useful, C.filler, C.trap, C.progression | C.useful):
            self.assertEqual(ap_item_name(Item("x", classification, 1, 2), False), layout.AP_ITEM)
        self.assertEqual(ap_item_name(None, True), layout.AP_ITEM)

    def test_classification_to_tier(self) -> None:
        cases = {
            C.progression: layout.AP_ITEM_PROGRESSION,
            C.progression | C.useful: layout.AP_ITEM_PROGRESSION,
            C.progression_skip_balancing: layout.AP_ITEM_PROGRESSION,
            C.progression | C.trap: layout.AP_ITEM_PROGRESSION,
            C.useful: layout.AP_ITEM_USEFUL,
            C.useful | C.trap: layout.AP_ITEM_USEFUL,
            C.filler: layout.AP_ITEM_FILLER,
            C.trap: layout.AP_ITEM_FILLER,  # traps look like filler
        }
        for classification, name in cases.items():
            with self.subTest(classification=classification):
                self.assertEqual(ap_item_name(Item("x", classification, 1, 2), True), name)


class TestLayout(unittest.TestCase):
    def test_tier_names_are_displayable_and_use_unused_letters(self) -> None:
        self.assertEqual(layout.AP_TIER_LETTERS, {
            layout.AP_ITEM_PROGRESSION: "E", layout.AP_ITEM_USEFUL: "F", layout.AP_ITEM_FILLER: "G"})
        for name, letter in layout.AP_TIER_LETTERS.items():
            self.assertIn(name, layout.DISPLAYABLE_ITEMS)
            self.assertNotIn(letter, layout.LETTER_TO_ITEM_MAPPING)  # unused in Randovania's table
            self.assertIn(letter, layout.LAYOUT_LETTERS)

    def test_layout_with_tiers(self) -> None:
        pickups = {index: "Energy Tank" for index in range(1, 100)}
        pickups.update({1: layout.AP_ITEM_PROGRESSION, 2: layout.AP_ITEM_USEFUL, 3: layout.AP_ITEM_FILLER,
                        4: layout.AP_ITEM})
        result = layout.layout_string_for_pickups(pickups)
        self.assertEqual(result[:7], "00zEFGA")
        self.assertEqual(result[7:-5], "k" * 95)
        import hashlib
        self.assertEqual(result[-5:], hashlib.sha256(result[:-5].encode("ascii")).hexdigest()[:5])

    def test_layout_without_tiers_is_the_randovania_function(self) -> None:
        pickups = {index: layout.AP_ITEM if index % 3 else "Missile Expansion" for index in range(1, 100)}
        names = [layout.LOCATION_0_ITEM] + [pickups[index] for index in range(1, 100)]
        self.assertEqual(layout.layout_string_for_pickups(pickups), layout.layout_string_for_items(names))

    def test_patch_data_round_trip(self) -> None:
        pickups = {index: TIER_NAMES[index % 3] for index in range(1, 100)}
        data = patch_data.build_patch_data("seed", 1, "Samus", pickups)
        self.assertEqual(patch_data.from_json(data.to_json()), data)
        self.assertEqual(set(data.to_json()), {"format", "version", "seed_name", "slot", "player_name", "seed_id",
                                               "pickups", "starting_items", "starting_location"})


class TestOption(unittest.TestCase):
    def test_default_off_and_experimental(self) -> None:
        self.assertEqual(ColoredArchipelagoItems.default, 0)
        self.assertIn("EXPERIMENTAL", ColoredArchipelagoItems.__doc__)
        self.assertIn("experimental", ColoredArchipelagoItems.display_name)
        self.assertIn("colored_archipelago_items", PLACEMENT_NEUTRAL_OPTIONS)
        multiworld = setup_multiworld(MP3World, seed=1)
        self.assertFalse(multiworld.worlds[1].options.colored_archipelago_items)

    def test_option_does_not_change_the_seed_or_slot_data(self) -> None:
        results = []
        for colored in (False, True):
            multiworld = setup_multiworld(MP3World, seed=3, options={"colored_archipelago_items": colored})
            distribute_items_restrictive(multiworld)
            results.append((
                {loc.name: loc.item.name for loc in multiworld.get_locations(1) if loc.item},
                dict(multiworld.local_early_items[1]),
                multiworld.worlds[1].fill_slot_data(),
                build_patch_data(multiworld, 1),  # solo: only own items, so the patch data is the same too
            ))
        self.assertEqual(results[0], results[1])


class TestMultiworld(unittest.TestCase):
    def _patch(self, multiworld, colored: bool) -> tuple[patch_data.PatchData, bytes]:
        multiworld.worlds[1].options.colored_archipelago_items = ColoredArchipelagoItems(int(colored))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(write_patch_file(multiworld, 1, temp))
            with zipfile.ZipFile(path) as archive:
                member = archive.read(patch_data.CONTAINER_MEMBER)
            return patch_data.load(path), member

    def test_colored_pickups_follow_the_classification(self) -> None:
        multiworld = generate([MP3World, CHECKSFINDER, MP3World], seed=11)
        plain, plain_member = self._patch(multiworld, False)
        colored, colored_member = self._patch(multiworld, True)
        seen = set()
        for location in multiworld.get_locations(1):
            if location.address is None:
                continue
            index = location.address - BASE_ID
            item = location.item
            if item.player == 1 and item.game == GAME_NAME:
                self.assertEqual(colored.pickups[index], item.name)  # own items keep their real model (E14)
                self.assertEqual(plain.pickups[index], item.name)
            else:
                self.assertEqual(plain.pickups[index], layout.AP_ITEM)
                self.assertEqual(colored.pickups[index], expected_tier(item))
                seen.add(colored.pickups[index])
        self.assertIn(layout.AP_ITEM_PROGRESSION, seen)
        self.assertGreater(len(seen), 1, "seed 11 should place foreign items of more than one classification")
        # Option off: the patch data member has only the pre-T61 names, so the file is what older versions wrote.
        self.assertNotIn(b"(Progression)", plain_member)
        self.assertEqual(json.loads(plain_member)["pickups"], {str(i): plain.pickups[i] for i in sorted(plain.pickups)})
        self.assertEqual(plain.layout_string(), layout.layout_string_for_items(
            [layout.LOCATION_0_ITEM] + [plain.pickups[i] for i in range(1, 100)]))
        # Option on: only names change, the layout uses the tier letters.
        self.assertNotEqual(plain_member, colored_member)
        letters = colored.layout_string()[3:-5]
        self.assertTrue(set("EFG") & set(letters))
        self.assertNotIn("A", letters)


if __name__ == "__main__":
    unittest.main()
