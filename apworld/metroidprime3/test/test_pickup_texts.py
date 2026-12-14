"""T65: per-pickup texts for Archipelago items (docs/AP_PICKUP_TEXTS_T65.md)."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from BaseClasses import Item, ItemClassification
from Fill import distribute_items_restrictive
from test.general import setup_multiworld

from .. import PLACEMENT_NEUTRAL_OPTIONS, MP3World
from ..items import BASE_ID, GAME_NAME
from ..options import PickupTexts
from ..output import build_patch_data, pickup_tier, write_patch_file
from ..patcher import build, cli, layout, patch_data, pickup_texts
from ..patcher.pickup_texts import PickupText
from .test_output import CHECKSFINDER, generate

C = ItemClassification
ALL_AP = {index: layout.AP_ITEM for index in range(1, 100)}


class TestFormatting(unittest.TestCase):
    def test_text_per_language(self) -> None:
        text = PickupText("Map Bombs", "Finder")
        self.assertEqual(pickup_texts.format_text(text, "ENGL"), "Map Bombs for Finder")
        self.assertEqual(pickup_texts.format_text(text, "JAPN"), "Map Bombs for Finder")
        self.assertEqual(pickup_texts.format_text(text, "GERM"), "Map Bombs für Finder")
        self.assertEqual(pickup_texts.format_text(text, "FREN"), "Map Bombs pour Finder")
        self.assertEqual(pickup_texts.format_text(text, "SPAN"), "Map Bombs para Finder")
        self.assertEqual(pickup_texts.format_text(text, "ITAL"), "Map Bombs per Finder")

    def test_importance(self) -> None:
        for tier, english, german in (("progression", "progression", "Fortschritt"), ("useful", "useful", "nützlich"),
                                      ("filler", "filler", "Füller")):
            text = PickupText("Hookshot", "Link", tier)
            self.assertEqual(pickup_texts.format_text(text, "ENGL"), f"Hookshot for Link ({english})")
            self.assertEqual(pickup_texts.format_text(text, "GERM"), f"Hookshot für Link ({german})")

    def test_every_template_uses_only_safe_characters(self) -> None:
        self.assertEqual(set(pickup_texts.TEMPLATES), set(pickup_texts.LANGUAGES))
        for language in pickup_texts.LANGUAGES:
            for tier in (None, *pickup_texts.TIERS):
                result = pickup_texts.format_text(PickupText("A", "B", tier), language)
                self.assertTrue(set(result) <= pickup_texts.SAFE_CHARACTERS, (language, tier, result))

    def test_sanitize(self) -> None:
        cases = {
            "Plain Name": "Plain Name",
            "Gauß Énergie": "Gauß Énergie",  # letters of the game's own texts stay
            "Mëtroid": "Metroid",  # ë is not in both regions' texts: accent dropped
            "Pokémon & Co.": "Pokémon and Co.",
            "Key [Boss] #3 <x> {y}": "Key (Boss) No.3 (x) (y)",
            "a+b|c\\d~e`f": "a-b/c/d-e'f",
            "“quoted” – dash…": '"quoted" - dash...',
            "名前": "??",
            "  many \n\t spaces  ": "many spaces",
            "emoji 😀": "emoji ?",
            "R&D": "R and D",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(pickup_texts.sanitize(raw), expected)
                self.assertTrue(set(pickup_texts.sanitize(raw)) <= pickup_texts.SAFE_CHARACTERS)

    def test_long_names_are_shortened(self) -> None:
        item = "Progressive Super Extra Long Upgrade Level Two Hundred"
        player = "ABCDEFGHIJKLMNOPQRSTUV"
        result = pickup_texts.format_text(PickupText(item, player, "useful"), "ENGL")
        shown_item, shown_player = result.removesuffix(" (useful)").split(" for ")
        self.assertLessEqual(len(shown_item), pickup_texts.MAX_ITEM_CHARS)  # trailing space before "..." dropped
        self.assertEqual(shown_item, "Progressive Super Extra Long...")
        self.assertTrue(shown_item.endswith("..."))
        self.assertEqual(shown_player, "ABCDEFGHIJKLM...")
        self.assertEqual(pickup_texts.format_text(PickupText("x" * 32, "y" * 16), "ENGL"), "x" * 32 + " for " + "y" * 16)

    def test_names_that_sanitize_to_nothing(self) -> None:
        self.assertEqual(pickup_texts.format_text(PickupText("́", "\u200b"), "ENGL"), "? for ?")

    def test_randomizer_json_and_ids(self) -> None:
        texts = {12: PickupText("Map Bombs", "Finder"), 3: PickupText("Hookshot", "Link", "progression")}
        data = pickup_texts.randomizer_json(texts)
        self.assertEqual(data["format"], "metroidprime3-pickup-texts")
        self.assertEqual(data["version"], 1)
        self.assertEqual(list(data["pickups"]), ["3", "12"])
        self.assertEqual(list(data["pickups"]["12"]), list(pickup_texts.LANGUAGES))
        self.assertEqual(data["pickups"]["3"]["ENGL"], "Hookshot for Link (progression)")
        self.assertEqual(pickup_texts.memo_id(1), 0xABCDABCDABCD0101)
        self.assertEqual(pickup_texts.memo_id(99), 0xABCDABCDABCD0163)
        for bad in (0, 100):
            with self.assertRaises(ValueError):
                pickup_texts.memo_id(bad)
        with tempfile.TemporaryDirectory() as temp:
            path = pickup_texts.write_randomizer_file(texts, Path(temp) / "t.json")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), data)
            self.assertIn("für", path.read_text(encoding="utf-8"))  # UTF-8, not \\u escapes


class TestPatchData(unittest.TestCase):
    def test_round_trip_and_key_only_when_set(self) -> None:
        pickups = ALL_AP | {5: "Energy Tank"}
        texts = {1: PickupText("Map Bombs", "Finder"), 99: PickupText("Hookshot", "Link", "filler")}
        data = patch_data.build_patch_data("seed", 1, "Samus", pickups, texts=texts)
        raw = data.to_json()
        self.assertEqual(raw["pickup_texts"], {"1": {"item": "Map Bombs", "player": "Finder"},
                                               "99": {"item": "Hookshot", "player": "Link", "tier": "filler"}})
        self.assertEqual(patch_data.from_json(raw), data)
        plain = patch_data.build_patch_data("seed", 1, "Samus", pickups)
        self.assertNotIn("pickup_texts", plain.to_json())
        self.assertEqual(patch_data.from_json(plain.to_json()).pickup_texts, {})

    def test_rejects_texts_for_own_items_and_bad_entries(self) -> None:
        pickups = ALL_AP | {5: "Energy Tank"}
        base = patch_data.build_patch_data("seed", 1, "Samus", pickups).to_json()
        bad_values = {
            "own item": {"5": {"item": "x", "player": "y"}},
            "index 0": {"0": {"item": "x", "player": "y"}},
            "index 100": {"100": {"item": "x", "player": "y"}},
            "leading zero": {"07": {"item": "x", "player": "y"}},
            "missing player": {"7": {"item": "x"}},
            "extra key": {"7": {"item": "x", "player": "y", "color": "red"}},
            "empty item": {"7": {"item": " ", "player": "y"}},
            "item not str": {"7": {"item": 3, "player": "y"}},
            "bad tier": {"7": {"item": "x", "player": "y", "tier": "trap"}},
            "too long": {"7": {"item": "x" * 201, "player": "y"}},
            "not an object": ["x"],
        }
        for name, value in bad_values.items():
            with self.subTest(name), self.assertRaises(patch_data.PatchDataError):
                patch_data.from_json(dict(base, pickup_texts=value))

    def test_tier_placeholders_accept_texts(self) -> None:
        pickups = ALL_AP | {1: layout.AP_ITEM_PROGRESSION, 2: layout.AP_ITEM_USEFUL, 3: layout.AP_ITEM_FILLER}
        texts = {i: PickupText("x", "y") for i in (1, 2, 3, 4)}
        self.assertEqual(len(patch_data.build_patch_data("seed", 1, "Samus", pickups, texts=texts).pickup_texts), 4)


def fake_pak(path: Path, resources: list[tuple[str, int]]) -> Path:
    """Minimal Wii PAK: header, table of contents with STRG/RSHD/DATA, RSHD entries without data."""
    rshd = struct.pack(">I", len(resources)) + b"".join(
        struct.pack(">I4sQII", 0, kind.encode("ascii"), asset_id, 0, 0) for kind, asset_id in resources)
    strg = struct.pack(">I", 0)
    toc = struct.pack(">I", 3) + struct.pack(">4sI", b"STRG", len(strg)) + struct.pack(">4sI", b"RSHD", len(rshd)) \
        + struct.pack(">4sI", b"DATA", 0)
    path.write_bytes(bytes(0x40) + toc.ljust(0x40, b"\0") + strg + rshd)
    return path


class TestBuild(unittest.TestCase):
    def test_command_line(self) -> None:
        toolchain = build.Toolchain(Path("r.exe"), Path("n"), Path("w"), Path("d"))
        data = patch_data.build_patch_data("seed", 1, "Samus", ALL_AP)
        plain = build.randomizer_command(toolchain, data, Path("in"), Path("out"))
        self.assertNotIn("--pickup-texts", plain)
        with_texts = build.randomizer_command(toolchain, data, Path("in"), Path("out"), Path("t.json"))
        self.assertEqual(with_texts[: len(plain)], plain)
        self.assertEqual(with_texts[len(plain):], ["--pickup-texts", "t.json"])

    def test_pak_check_finds_missing_texts(self) -> None:
        texts = {1: PickupText("a", "b"), 2: PickupText("c", "d"), 50: PickupText("e", "f")}
        data = patch_data.build_patch_data("seed", 1, "Samus", ALL_AP, texts=texts)
        with tempfile.TemporaryDirectory() as temp:
            files = Path(temp)
            fake_pak(files / "Metroid1.pak", [("STRG", pickup_texts.memo_id(1)), ("CMDL", 5)])
            fake_pak(files / "Metroid4.pak", [("STRG", pickup_texts.memo_id(2)), ("TXTR", pickup_texts.memo_id(50))])
            self.assertEqual(pickup_texts.missing_resources(sorted(files.glob("*.pak")), texts), [50])
            with self.assertRaisesRegex(build.PatchToolError, r"missing for pickups 50\)\. .*too old"):
                build.check_pickup_texts(files, data)
            fake_pak(files / "Metroid5.pak", [("STRG", pickup_texts.memo_id(50))])
            build.check_pickup_texts(files, data)  # all present
            (files / "Broken.pak").write_bytes(b"x")
            with self.assertRaises(build.PatchToolError):
                build.check_pickup_texts(files, data)

    def test_dry_run_prints_the_texts(self) -> None:
        texts = {7: PickupText("Map Bombs", "Finder", "useful")}
        data = patch_data.build_patch_data("seed", 1, "Samus", ALL_AP, texts=texts)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "p.json"
            patch_data.dump(data, path)
            with mock.patch("builtins.print") as printed:
                self.assertEqual(cli.main(["--patch", str(path), "--dry-run"]), 0)
        output = "\n".join(str(call.args[0]) for call in printed.call_args_list if call.args)
        self.assertIn("Map Bombs für Finder (nützlich)", output)


class TestOption(unittest.TestCase):
    def test_default_off_and_experimental(self) -> None:
        self.assertEqual(PickupTexts.default, PickupTexts.option_off)
        self.assertIn("EXPERIMENTAL", PickupTexts.__doc__)
        self.assertIn("experimental", PickupTexts.display_name)
        self.assertIn("pickup_texts", PLACEMENT_NEUTRAL_OPTIONS)

    def test_tier_of_classification(self) -> None:
        cases = {C.progression: "progression", C.progression | C.trap: "progression", C.useful: "useful",
                 C.useful | C.trap: "useful", C.filler: "filler", C.trap: "filler"}
        for classification, tier in cases.items():
            self.assertEqual(pickup_tier(Item("x", classification, 1, 2)), tier)

    def test_option_does_not_change_the_seed(self) -> None:
        results = []
        for mode in ("off", "with_importance"):
            multiworld = setup_multiworld(MP3World, seed=3, options={"pickup_texts": mode})
            distribute_items_restrictive(multiworld)
            results.append((
                {loc.name: loc.item.name for loc in multiworld.get_locations(1) if loc.item},
                dict(multiworld.local_early_items[1]),
                multiworld.worlds[1].fill_slot_data(),
                build_patch_data(multiworld, 1),  # solo: no foreign items, so no texts either
            ))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[1][3].pickup_texts, {})


class TestMultiworld(unittest.TestCase):
    def _member(self, multiworld, mode: int) -> tuple[patch_data.PatchData, bytes]:
        multiworld.worlds[1].options.pickup_texts = PickupTexts(mode)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(write_patch_file(multiworld, 1, temp))
            with zipfile.ZipFile(path) as archive:
                member = archive.read(patch_data.CONTAINER_MEMBER)
            return patch_data.load(path), member

    def test_texts_for_foreign_items_only(self) -> None:
        multiworld = generate([MP3World, CHECKSFINDER, MP3World], seed=11)
        off, off_member = self._member(multiworld, PickupTexts.option_off)
        named, _ = self._member(multiworld, PickupTexts.option_item_and_player)
        tiered, _ = self._member(multiworld, PickupTexts.option_with_importance)

        self.assertNotIn(b"pickup_texts", off_member)  # option off: the file older versions wrote
        self.assertEqual(off.pickup_texts, {})
        self.assertEqual(named.pickups, off.pickups)  # texts never change what a pickup shows
        foreign = 0
        for location in multiworld.get_locations(1):
            if location.address is None:
                continue
            index = location.address - BASE_ID
            item = location.item
            if item.player == 1 and item.game == GAME_NAME:
                self.assertNotIn(index, named.pickup_texts)  # own items keep their texts (E14)
                continue
            foreign += 1
            expected = PickupText(item.name, multiworld.get_player_name(item.player))
            self.assertEqual(named.pickup_texts[index], expected)
            self.assertEqual(tiered.pickup_texts[index], PickupText(expected.item, expected.player, pickup_tier(item)))
        self.assertGreater(foreign, 0)
        self.assertEqual(len(named.pickup_texts), foreign)
        self.assertIn(multiworld.get_player_name(2), {text.player for text in named.pickup_texts.values()})


if __name__ == "__main__":
    unittest.main()
