"""Patch file ``.apmp3`` (T05b): one per MP3 slot, written by ``MP3World.generate_output``.

Container choice (Archipelago 0.6.8, ``worlds/Files.py``): :class:`MP3Container` is an ``APPatch``
(= ``APPlayerContainer`` with ``procedure: "custom"``), like The Wind Waker's ``.aptww`` (an ``APPlayerContainer``).
``APProcedurePatch`` does not fit: it applies byte procedures to the base file in memory (``get_source_data`` reads
the whole source), while MP3 needs a 4.7 GB ISO and external tools (nodtool, MP3Randomizer, wit). The patch is applied
by our own patch tool (``patcher/``), started from the launcher (``open_patch.py``).

Content: Archipelago's ``archipelago.json`` (game, player, player_name, server, patch_file_ending, ...) plus
``patch_data.json`` = AP patch data v1 (docs/AP_PATCH_TOOL.md 2). File and member names come from
``patcher.patch_data`` so that the patch tool (stdlib only) reads exactly what is written here.
"""

from __future__ import annotations

import json
import logging
import os
import zipfile
from typing import TYPE_CHECKING, Any

from BaseClasses import Item, ItemClassification
from worlds.Files import APPatch

from .data import starts as start_data
from .items import BASE_ID, GAME_NAME
from .patcher import layout, patch_data
from .patcher.pickup_texts import PickupText

if TYPE_CHECKING:
    from BaseClasses import MultiWorld

logger = logging.getLogger("MetroidPrime3")


class MP3Container(APPatch):
    game = GAME_NAME
    patch_file_ending = patch_data.CONTAINER_FILE_ENDING

    def __init__(self, *args: Any, data: patch_data.PatchData | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.data = data

    def write_contents(self, opened_zipfile: zipfile.ZipFile) -> None:
        super().write_contents(opened_zipfile)
        if self.data is None:
            raise ValueError("MP3Container needs patch data to be written")
        opened_zipfile.writestr(patch_data.CONTAINER_MEMBER,
                                json.dumps(self.data.to_json(), indent=2, ensure_ascii=False) + "\n")

    def read_contents(self, opened_zipfile: zipfile.ZipFile) -> dict[str, Any]:
        manifest = super().read_contents(opened_zipfile)
        self.data = patch_data.from_json(json.loads(opened_zipfile.read(patch_data.CONTAINER_MEMBER)))
        return manifest


def ap_item_name(item: Item | None, colored: bool) -> str:
    """Display name of the placeholder for an item that is not shown for real (T61, SPEC E38).

    Without ``colored``: always ``Archipelago Item``. With it, by the placed item's classification: progression
    (also progression+useful and progression+trap) -> Progression, else useful -> Useful, else (filler, trap) -> Filler.
    """
    if not colored or item is None:
        return layout.AP_ITEM
    if item.classification & ItemClassification.progression:
        return layout.AP_ITEM_PROGRESSION
    if item.classification & ItemClassification.useful:
        return layout.AP_ITEM_USEFUL
    return layout.AP_ITEM_FILLER


def pickup_tier(item: Item) -> str:
    """Importance word key of :data:`.patcher.pickup_texts.TIERS` (same grouping as :func:`ap_item_name`)."""
    if item.classification & ItemClassification.progression:
        return "progression"
    if item.classification & ItemClassification.useful:
        return "useful"
    return "filler"


def pickup_texts(multiworld: MultiWorld, player: int, pickups: dict[int, str]) -> dict[int, PickupText]:
    """T65: text data for every pickup that shows an Archipelago item (option ``pickup_texts``; empty when off).

    Item name and receiving player (or item link group) as Archipelago names them; the patch tool formats, sanitizes
    and shortens them per language (``patcher/pickup_texts.py``).
    """
    mode = multiworld.worlds[player].options.pickup_texts
    if mode == mode.option_off:
        return {}
    texts: dict[int, PickupText] = {}
    for location in multiworld.get_locations(player):
        if location.address is None or location.item is None:
            continue
        index = location.address - BASE_ID
        if pickups.get(index) not in layout.AP_ITEMS:
            continue  # own item shown for real: keeps its own text (E14)
        item = location.item
        texts[index] = PickupText(
            item=item.name,
            player=multiworld.get_player_name(item.player),
            tier=pickup_tier(item) if mode == mode.option_with_importance else None,
        )
    return texts


def displayed_pickups(multiworld: MultiWorld, player: int) -> dict[int, str]:
    """Pickup index 1-99 -> displayed item name (SPEC E14, E38).

    Own item -> its name; item of another world (also item-link groups) -> ``Archipelago Item``, or with the option
    ``colored_archipelago_items`` one of the three classification variants (:func:`ap_item_name`). An own item the
    patcher cannot show (only possible via plando of a starting item such as Power Beam) also becomes such a
    placeholder with a warning; the client gives every item from the server anyway (E10).
    """
    colored = bool(multiworld.worlds[player].options.colored_archipelago_items)
    pickups: dict[int, str] = {}
    for location in multiworld.get_locations(player):
        if location.address is None:
            continue  # event location
        index = location.address - BASE_ID
        item = location.item
        name = ap_item_name(item, colored)
        if item is not None and item.player == player and item.game == GAME_NAME:
            if item.name in layout.DISPLAYABLE_ITEMS:
                name = item.name
            else:
                logger.warning("Metroid Prime 3 (player %d): own item %r at pickup %d cannot be shown, "
                               "showing %r", player, item.name, index, name)
        pickups[index] = name
    return pickups


def build_patch_data(multiworld: MultiWorld, player: int) -> patch_data.PatchData:
    """AP patch data v1 of one slot. Seed ID = ``patcher.seed_id.make_seed_id`` (via ``build_patch_data``)."""
    pickups = displayed_pickups(multiworld, player)
    return patch_data.build_patch_data(
        seed_name=multiworld.seed_name,
        slot=player,
        player_name=multiworld.player_name[player],
        pickups=pickups,
        # T31: the slot's starting items (E23); removed ones are not in the game at the start
        starting_items=patch_data.starting_items_string(multiworld.worlds[player].starting_item_names),
        death_link=bool(multiworld.worlds[player].options.death_link),  # T57: installs the hook (E33)
        texts=pickup_texts(multiworld, player, pickups),  # T65: only with the option, else no key
        # T66: the patcher's "custom <world> <area>" of the slot's start (default: STANDARD_STARTING_LOCATION)
        starting_location=start_data.STARTS[multiworld.worlds[player].start_key]["starting_location"],
        ingame_messages=bool(multiworld.worlds[player].options.ingame_messages),  # T63: message hook (E39)
    )


def write_patch_file(multiworld: MultiWorld, player: int, output_directory: str) -> str:
    """Write ``<out_file_name_base>.apmp3`` into the output directory; returns its path."""
    path = os.path.join(output_directory,
                        f"{multiworld.get_out_file_name_base(player)}{MP3Container.patch_file_ending}")
    container = MP3Container(path=path, player=player, player_name=multiworld.player_name[player],
                             data=build_patch_data(multiworld, player))
    container.write()
    return path
