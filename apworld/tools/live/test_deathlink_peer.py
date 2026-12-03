"""Offline tests for the packets of the T57b DeathLink peer."""

from __future__ import annotations

from deathlink_peer import DEATH_LINK, connect_packet, death_packet, describe_bounced


def test_connect_packet_has_tag_and_no_items() -> None:
    packet = connect_packet("Finder", "ChecksFinder")
    assert packet["cmd"] == "Connect"
    assert packet["tags"] == [DEATH_LINK]
    assert packet["items_handling"] == 0
    assert packet["version"]["class"] == "Version"


def test_death_packet_shape() -> None:
    assert death_packet("Finder", "cause", 12.5) == {
        "cmd": "Bounce",
        "tags": [DEATH_LINK],
        "data": {"time": 12.5, "cause": "cause", "source": "Finder"},
    }


def test_describe_bounced_marks_origin() -> None:
    own = {"cmd": "Bounced", "tags": [DEATH_LINK], "data": {"time": 1.0, "source": "Finder", "cause": "x"}}
    other = {"cmd": "Bounced", "tags": [DEATH_LINK], "data": {"time": 2.0, "source": "Samus", "cause": None}}
    assert describe_bounced(own, "Finder", {1.0}).startswith("DEATH own")
    assert describe_bounced(other, "Finder", {1.0}).startswith("DEATH peer source='Samus'")
    # Same name but an unknown time is someone else using our name: not ours.
    assert describe_bounced({**own, "data": {**own["data"], "time": 3.0}}, "Finder", {1.0}).startswith("DEATH peer")


def test_describe_bounced_ignores_other_packets() -> None:
    assert describe_bounced({"cmd": "Bounced", "tags": [], "data": {}}, "Finder", set()) is None
    assert describe_bounced({"cmd": "PrintJSON"}, "Finder", set()) is None
