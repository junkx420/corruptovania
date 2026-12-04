"""Regions of the Metroid Prime 3 APWorld: one AP region per logic node (data/logic.py).

Connections become entrances (several connections between the same two nodes are merged with OR), event sources
become event locations with a locked event item, pickup nodes hold the 99 AP locations. A location's access rule is
its ``escape_requirement`` from the data (E22: the way back from a dead end; ``{"and": []}`` = no rule).

Nodes and event sources that cannot be reached even with every item (and the slot's tricks) are left out, so that
every created region and location is reachable with all items (Archipelago's general reachability test). The logic
is monotonic once "before event X" counts as satisfied (E18), so leaving them out changes nothing.

Tricks (E23, T30): ``create_regions(world, tricks)`` takes the slot's trick levels {trick name: 0-5} (default: every
trick off, the behaviour before T30); the trick leaves of the requirement trees are evaluated with them. Offer only
data/tricks.py USABLE_TRICKS (data/README.md "Tricks").

Starting location (T66): ``create_regions(world, tricks, start)`` enters the graph at another ship landing site of
data/starts.py. The ship there activates the teleporter network for free (like the preset's start in the data);
the converter proved that nothing else in the data depends on the start (``convert_db.py --check-starts``).
"""

from __future__ import annotations

import functools
from collections import Counter
from typing import TYPE_CHECKING, Mapping, NamedTuple

from BaseClasses import ItemClassification, LocationProgressType, Region

from .data import game as game_data
from .data import logic as logic_data
from .data import starts as start_data
from .items import GAME_NAME, MP3Item, RECORDS, pool_names, starting_names
from .locations import LOCATIONS, MP3Location, location_name_to_id, node_of
from .rules import NEVER, Rule, RuleCompiler, StaticState, trick_levels

if TYPE_CHECKING:
    from . import MP3World

Node = tuple[str, str, str]

START_NODE: Node = tuple(game_data.START_LOCATION)
GOAL_EVENT: str = game_data.VICTORY_REQUIREMENT["name"]
START_NODES: dict[str, Node] = {key: tuple(info["node"]) for key, info in start_data.STARTS.items()}
if START_NODES[start_data.DEFAULT_START] != START_NODE:
    raise RuntimeError("data/starts.py and data/game.py disagree on the default start: regenerate the data")
STARTING_NODE_NOTE = "starting node"  # note of the free network source at the start (convert_db.convert_graph)


def node_name(node: Node) -> str:
    return " - ".join(node)


class EventSource(NamedTuple):
    location_name: str
    event: str
    node: Node
    requirement: dict


def _sources_for_start(info: dict, start: Node) -> list[dict]:
    """An event's sources with ``start`` as the starting node (same order as convert_db.network_sources_for_start)."""
    sources = info["sources"]
    if info["kind"] != "teleporter_network" or start == START_NODE:
        return sources
    result = [src for src in sources if src.get("note") != STARTING_NODE_NOTE]
    k = next((i for i, src in enumerate(result) if tuple(src["node"]) == start), None)
    if k is None:
        raise ValueError(f"{start} is not a node of the teleporter network")
    return result[:k] + [{"node": start, "requirement": {"and": []}, "note": STARTING_NODE_NOTE}] + result[k:]


@functools.lru_cache(maxsize=None)
def event_sources(start: Node = START_NODE) -> tuple[EventSource, ...]:
    """Every event source of the data, with ``start`` as the starting node (T66)."""
    result = []
    for event, info in logic_data.EVENTS.items():
        sources = _sources_for_start(info, start)
        for k, src in enumerate(sources, 1):
            label = f"Event: {event}" if len(sources) == 1 else f"Event: {event} [{k}]"
            result.append(EventSource(label, event, tuple(src["node"]), src["requirement"]))
    return tuple(result)


EVENT_SOURCES: list[EventSource] = list(event_sources())


def _merged_connections() -> dict[tuple[Node, Node], list[dict]]:
    merged: dict[tuple[Node, Node], list[dict]] = {}
    for conn in logic_data.CONNECTIONS:
        merged.setdefault((tuple(conn["from"]), tuple(conn["to"])), []).append(conn["requirement"])
    return merged


CONNECTIONS: dict[tuple[Node, Node], list[dict]] = _merged_connections()


def all_items_counts() -> Counter:
    """Item counts of the full pool plus the starting items."""
    return Counter(pool_names() + starting_names())


class Graph(NamedTuple):
    nodes: frozenset[Node]  # nodes reachable with all items
    sources: tuple[EventSource, ...]  # event sources reachable with all items
    events: frozenset[str]


def _tricks_key(tricks: Mapping[str, int] | None) -> tuple[tuple[str, int], ...]:
    return tuple(sorted((name, level) for name, level in trick_levels(tricks).items() if level > 0))


def reachable_graph(tricks: Mapping[str, int] | None = None, start: Node = START_NODE) -> Graph:
    """Least fixpoint of nodes and events from ``start`` with every item and the given trick levels (default: no
    tricks)."""
    return _reachable_graph(_tricks_key(tricks), start)


@functools.lru_cache(maxsize=None)
def _reachable_graph(tricks: tuple[tuple[str, int], ...], start: Node) -> Graph:
    compiler = RuleCompiler(player=0, tricks=dict(tricks))
    conn_rules = {key: compiler._or([compiler.compile(r) for r in reqs]) for key, reqs in CONNECTIONS.items()}
    all_sources = event_sources(start)
    source_rules = [(k, src, compiler.compile(src.requirement)) for k, src in enumerate(all_sources)]
    state = StaticState(all_items_counts())
    nodes: set[Node] = {start}
    sources: set[int] = set()
    changed = True
    while changed:
        changed = False
        for (a, b), rule in conn_rules.items():
            if a in nodes and b not in nodes and rule(state):
                nodes.add(b)
                changed = True
        for k, src, rule in source_rules:
            if k not in sources and src.node in nodes and rule(state):
                sources.add(k)
                if src.event not in state.events:
                    state.events.add(src.event)
                changed = True
    ordered = tuple(src for k, src in enumerate(all_sources) if k in sources)
    return Graph(frozenset(nodes), ordered, frozenset(state.events))


def all_nodes() -> list[Node]:
    return [(r, a, n) for r, region in logic_data.REGIONS.items() for a, area in region["areas"].items()
            for n in area["nodes"]]


def create_regions(world: "MP3World", tricks: Mapping[str, int] | None = None, start: Node = START_NODE) -> None:
    """Regions, entrances, locations and event locations of one slot; ``tricks`` = its trick levels (E23),
    ``start`` = its starting node (T66, one of START_NODES)."""
    if start not in START_NODES.values():
        raise ValueError(f"{start} is not an offered starting location (data/starts.py)")
    multiworld, player = world.multiworld, world.player
    graph = reachable_graph(tricks, start)
    compiler = RuleCompiler(player, tricks)

    menu = Region(world.origin_region_name, player, multiworld)
    multiworld.regions.append(menu)

    regions: dict[Node, Region] = {}
    for node in all_nodes():
        if node in graph.nodes:
            region = Region(node_name(node), player, multiworld)
            regions[node] = region
            multiworld.regions.append(region)

    menu.connect(regions[start], "Start")

    for (a, b), reqs in CONNECTIONS.items():
        if a not in regions or b not in regions:
            continue
        rule: Rule = compiler._or([compiler.compile(r) for r in reqs])
        if rule is NEVER:
            continue
        regions[a].connect(regions[b], f"{node_name(a)} -> {node_name(b)}", rule)

    for loc in LOCATIONS:
        region = regions[node_of(loc)]
        location = MP3Location(player, loc["name"], location_name_to_id[loc["name"]], region)
        location.access_rule = compiler.compile(loc["escape_requirement"])
        if loc.get("missable") == "after_goal":
            location.progress_type = LocationProgressType.EXCLUDED
        region.locations.append(location)

    for src in graph.sources:
        region = regions[src.node]
        location = MP3Location(player, src.location_name, None, region)
        location.access_rule = compiler.compile(src.requirement)
        location.place_locked_item(MP3Item(src.event, ItemClassification.progression, None, player))
        region.locations.append(location)


def starting_resources(names: list[str] | None = None) -> dict[str, int]:
    """Resource amounts from the starting items ``names`` (default: all of data/items.py STARTING_ITEMS, E11)."""
    totals: Counter = Counter()
    for name in starting_names() if names is None else names:
        for stage_resource, qty in RECORDS[name]["stages"][0]:
            totals[stage_resource] += qty
    return dict(totals)


__all__ = ["create_regions", "reachable_graph", "node_name", "START_NODE", "START_NODES", "GOAL_EVENT", "GAME_NAME",
           "starting_resources", "EVENT_SOURCES", "event_sources"]
