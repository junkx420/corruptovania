"""Options of the Metroid Prime 3 APWorld: Archipelago's standard options plus starting items and tricks (E23, T31),
DeathLink (E30-E36, T57), pickup colors (E38, T61), in-game messages (E39, T63), pickup texts (T65) and the starting
location (T66)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from collections.abc import Mapping

from Options import Choice, DeathLink, OptionDict, OptionError, OptionSet, PerGameCommonOptions, Toggle
from schema import And, Optional, Or, Schema

from .data import starts as start_data
from .data import tricks as trick_data

# Removable starting items (E23). Power Beam, Combat Visor and Scan Visor always stay: the client needs Power Beam > 0
# to recognise the game state, and scanning is mandatory.
REMOVABLE_STARTING_ITEMS: tuple[str, ...] = ("Charge Beam", "Space Jump Boots", "Morph Ball", "Morph Ball Bombs")
FIXED_STARTING_ITEMS: tuple[str, ...] = ("Power Beam", "Combat Visor", "Scan Visor")

# Trick level names offered by the YAML (Corruptovania levels 0-3; data/game.py TRICK_LEVEL_NAMES says "disabled"
# for 0). Levels above data/tricks.py USABLE_MAX_LEVEL are not offered (E23 "off ... advanced").
TRICK_LEVELS: dict[str, int] = {"off": 0, "beginner": 1, "intermediate": 2, "advanced": 3}
USABLE_TRICKS: dict[str, int] = dict(trick_data.USABLE_TRICKS)


def _level_names(max_level: int) -> list[str]:
    return [name for name, level in TRICK_LEVELS.items() if level <= max_level]


def _trick_value(max_level: int):
    """Allowed override values for one trick: a level name up to ``max_level``, the number 0..max_level, or ``false``
    (YAML 1.1 reads a bare ``off`` as false)."""
    names = _level_names(max_level)
    return Or(And(str, lambda v, names=names: v.lower() in names),
              And(int, lambda v, top=max_level: not isinstance(v, bool) and 0 <= v <= top),
              And(bool, lambda v: v is False))


def _trick_list() -> str:
    return "\n".join(f"    {name}: up to {_level_names(level)[-1]}" for name, level in USABLE_TRICKS.items())


class StartingItems(OptionSet):
    """Which of the removable starting items you keep. Every item you leave out is shuffled into the item pool instead
    (one Missile Expansion leaves the pool for it, so there are still 99 items).

    Removable: Charge Beam, Space Jump Boots, Morph Ball, Morph Ball Bombs.
    Power Beam, Combat Visor and Scan Visor are always kept.

    With any item removed the opening of the game is narrow: before the main fill, the world places a short random
    chain of your own progression items on your first checks until eight checks are open (always in logic, so it
    never blocks you). Archipelago's start_inventory still works on top of this.
    """
    display_name = "Kept Starting Items"
    valid_keys = REMOVABLE_STARTING_ITEMS
    default = frozenset(REMOVABLE_STARTING_ITEMS)


class TrickLevel(Choice):
    """EXPERIMENTAL. Global trick level the logic may expect from you. Only tricks the logic data rates as usable are
    affected, each capped at its highest offered level (Invisible Objects and Open Barriers from Behind stop at
    intermediate). The escape logic (getting out of a dead end again) never expects tricks.

    off: no tricks (default). beginner / intermediate / advanced: Corruptovania's trick levels 1-3.
    """
    display_name = "Trick Level (experimental)"
    option_off = 0
    option_beginner = 1
    option_intermediate = 2
    option_advanced = 3
    default = 0


class TrickOverrides(OptionDict):
    """EXPERIMENTAL. Per-trick levels that replace the global Trick Level for that trick. Value: off, beginner,
    intermediate or advanced (or 0-3), at most the trick's highest offered level. Offered tricks (example:
    {"Bomb Jump": "advanced", "Combat": "off"}):
    """
    display_name = "Trick Overrides (experimental)"
    valid_keys = tuple(USABLE_TRICKS)
    default = {}
    schema = Schema({Optional(name): _trick_value(level) for name, level in USABLE_TRICKS.items()})


TrickOverrides.__doc__ += "\n" + _trick_list() + "\n"


def trick_level_value(value: str | int) -> int:
    if isinstance(value, str):
        try:
            return TRICK_LEVELS[value.lower()]
        except KeyError:
            raise OptionError(f"unknown trick level {value!r}, expected one of {list(TRICK_LEVELS)}") from None
    return int(value)


def resolve_tricks(global_level: int, overrides: Mapping[str, str | int]) -> dict[str, int]:
    """The slot's trick levels {trick name: level} for ``regions.create_regions``; only tricks above 0 are listed.

    Global level per usable trick, capped at its highest offered level; an override replaces it (schema-checked).
    """
    result: dict[str, int] = {}
    for name, top in USABLE_TRICKS.items():
        level = trick_level_value(overrides[name]) if name in overrides else min(global_level, top)
        if not 0 <= level <= top:
            raise OptionError(f"trick {name!r}: level {level} is above the offered maximum {top}")
        if level:
            result[name] = level
    return result


class MP3DeathLink(DeathLink):
    """EXPERIMENTAL. When you die, everyone in the multiworld who enabled Death Link dies. Of course, the reverse is
    true too.

    The patch tool builds the needed change into your ISO. Patch tools without DeathLink support refuse the patch file.
    The client applies a death only while you are in control of Samus in normal play. In every other situation the
    death is dropped and not made up for later. The final planet Phaaze is excluded in both directions.
    """
    display_name = "Death Link (experimental)"


class ColoredArchipelagoItems(Toggle):
    """EXPERIMENTAL. Pickups that hold an item of another world show its importance by color: vivid violet for
    progression items, grayish with a little color for useful items, gray for filler and traps. Off: all of them look
    the same. Your own items always show their real model.

    Cosmetic only. Patch tools older than this option refuse the patch file.
    """
    display_name = "Colored Archipelago Items (experimental)"


class PickupTexts(Choice):
    """EXPERIMENTAL. What a pickup that holds an item of another world says when you collect it.

    off: the shared text "Archipelago-Item".
    item_and_player: the item and who gets it, for example "Map Bombs for Finder".
    with_importance: the same plus the item's importance, for example "Map Bombs for Finder (progression)". Traps
    are shown as filler.

    Your own items keep their normal texts. Texts are written into your ISO when it is built; long names are shortened
    and letters the game font lacks are replaced. Patch tools older than this option refuse the patch file.
    """
    display_name = "Pickup Texts (experimental)"
    option_off = 0
    option_item_and_player = 1
    option_with_importance = 2
    default = 0


class InGameMessages(Toggle):
    """EXPERIMENTAL. Shows short texts in the game's HUD: items you receive ("Received X from Player"), items you
    send to other players, and the client's warnings (Leviathan seeds, Olympus). The client also prints all of them in
    its window as before.

    The patch tool builds a small change into your ISO for this. Patch tools without this option refuse the patch
    file. A text appears only in normal play, after any other text on the HUD has ended; if that does not happen soon
    enough it is skipped.
    """
    display_name = "In-Game Messages (experimental)"


def death_link_enabled(slot_data: Mapping[str, Any]) -> bool:
    """``death_link`` of a slot. Seeds from before T57 have no such key. Everything except true and 1 means off."""
    value = slot_data.get("death_link", False)
    return isinstance(value, int) and value == 1


class StartingLocation(Choice):
    """EXPERIMENTAL. Where your game starts. The default is the usual start next to your ship in G.F.S. Valhalla,
    Docking Bay 5. Every other choice starts you next to your ship at another landing site, from which you can fly
    to any planet right away, as from the default start. Starting items and the rest of the logic stay the same; the
    logic simply begins there. random picks one of the choices at random.

    Only the default start is verified in a real game so far; the others are experimental until checked live
    (docs/AP_START_LOCATION_T66.md).
    """
    display_name = "Starting Location (experimental)"
    option_valhalla_docking_bay_5 = 0
    option_norion_docking_hub_alpha = 1
    option_bryyo_cliffside_airdock = 2
    option_bryyo_thorn_jungle_airdock = 3
    option_bryyo_fiery_airdock = 4
    option_elysia_main_docking_bay = 5
    option_pirate_homeworld_landing_site_alpha = 6
    option_pirate_homeworld_landing_site_bravo = 7
    default = 0


# The option offers exactly the starts of the generated data, the data's default first (T66).
if ([StartingLocation.name_lookup[k] for k in sorted(StartingLocation.name_lookup)] != list(start_data.STARTS)
        or StartingLocation.name_lookup[StartingLocation.default] != start_data.DEFAULT_START):
    raise RuntimeError("StartingLocation does not match data/starts.py")


def ingame_messages_enabled(slot_data: Mapping[str, Any]) -> bool:
    """``ingame_messages`` of a slot (T63). Seeds from before T63 have no such key. Only true and 1 mean on."""
    value = slot_data.get("ingame_messages", False)
    return isinstance(value, int) and value == 1


@dataclass
class MP3Options(PerGameCommonOptions):
    starting_items: StartingItems
    trick_level: TrickLevel
    trick_overrides: TrickOverrides
    death_link: MP3DeathLink
    colored_archipelago_items: ColoredArchipelagoItems
    pickup_texts: PickupTexts
    starting_location: StartingLocation
    ingame_messages: InGameMessages
