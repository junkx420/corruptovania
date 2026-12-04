"""Minimal DeathLink peer for live tests (T57b): joins a slot with the DeathLink tag, logs deaths, sends on demand.

Run it with the Python of an Archipelago checkout (it needs ``websockets``) against a local server:

    python deathlink_peer.py --name Finder --game ChecksFinder --log peer.log

Commands on stdin: ``d [cause]`` sends one DeathLink death, ``dd`` sends two 0.3 s apart, ``c <location id>`` checks
one location of the peer's slot (to deliver an item to another slot), ``q`` quits.
Every received DeathLink bounce is printed and logged with a timestamp. Own bounces are marked ``own``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from pathlib import Path

DEATH_LINK = "DeathLink"


def connect_packet(name: str, game: str, password: str = "") -> dict:
    return {
        "cmd": "Connect",
        "password": password,
        "game": game,
        "name": name,
        "uuid": uuid.uuid4().hex,
        "version": {"major": 0, "minor": 6, "build": 8, "class": "Version"},
        "items_handling": 0,
        "tags": [DEATH_LINK],
        "slot_data": False,
    }


def death_packet(name: str, cause: str, now: float) -> dict:
    return {"cmd": "Bounce", "tags": [DEATH_LINK], "data": {"time": now, "cause": cause, "source": name}}


def describe_bounced(packet: dict, name: str, sent_times: set[float]) -> str | None:
    """One log line for a DeathLink ``Bounced`` packet, or None for any other packet."""
    if packet.get("cmd") != "Bounced" or DEATH_LINK not in packet.get("tags", []):
        return None
    data = packet.get("data") or {}
    own = data.get("source") == name and data.get("time") in sent_times
    origin = "own" if own else "peer"
    return f"DEATH {origin} source={data.get('source')!r} time={data.get('time')} cause={data.get('cause')!r}"


class Peer:
    def __init__(self, name: str, log_path: Path | None) -> None:
        self.name = name
        self.log_path = log_path
        self.sent_times: set[float] = set()

    def log(self, message: str) -> None:
        line = f"{time.strftime('%H:%M:%S')}.{int(time.time() * 1000) % 1000:03d} {message}"
        print(line, flush=True)
        if self.log_path:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    async def send_death(self, socket, cause: str) -> None:
        now = time.time()
        self.sent_times.add(now)
        await socket.send(json.dumps([death_packet(self.name, cause, now)]))
        self.log(f"SENT death time={now} cause={cause!r}")

    async def receive(self, socket) -> None:
        async for message in socket:
            for packet in json.loads(message):
                if line := describe_bounced(packet, self.name, self.sent_times):
                    self.log(line)
                elif packet.get("cmd") in {"Connected", "ConnectionRefused"}:
                    self.log(f"{packet['cmd']} {packet.get('errors', '')}".rstrip())
                elif packet.get("cmd") == "PrintJSON" and packet.get("type") in {"TagsChanged", "Join", "Part"}:
                    self.log("SERVER " + "".join(part.get("text", "") for part in packet.get("data", [])))

    async def commands(self, socket) -> None:
        while True:
            raw = await asyncio.to_thread(sys.stdin.readline)
            line = raw.strip()
            if raw == "" or line == "q":  # end of input or quit
                return
            if line == "dd":
                await self.send_death(socket, f"{self.name} test double 1")
                await asyncio.sleep(0.3)
                await self.send_death(socket, f"{self.name} test double 2")
            elif line.startswith("c ") and line[2:].strip().isdigit():
                location = int(line[2:].strip())
                await socket.send(json.dumps([{"cmd": "LocationChecks", "locations": [location]}]))
                self.log(f"SENT location check {location}")
            elif line.startswith("w ") and line[2:].strip().isdigit():
                # delayed death: lets the operator return to the game and hold a menu button first
                seconds = int(line[2:].strip())
                self.log(f"death in {seconds} s")
                await asyncio.sleep(seconds)
                await self.send_death(socket, f"{self.name} delayed test death")
            elif line.startswith("d"):
                await self.send_death(socket, line[1:].strip() or f"{self.name} test death")
            elif line:
                self.log(f"unknown command {line!r} (d [cause], dd, w <seconds>, c <location id>, q)")


async def run(args: argparse.Namespace) -> None:
    import websockets

    peer = Peer(args.name, args.log)
    async with websockets.connect(args.server, max_size=None) as socket:
        room = json.loads(await socket.recv())
        peer.log(f"RoomInfo seed={room[0].get('seed_name')}")
        await socket.send(json.dumps([connect_packet(args.name, args.game, args.password)]))
        receiver = asyncio.create_task(peer.receive(socket))
        await peer.commands(socket)
        receiver.cancel()
    peer.log("closed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", default="ws://127.0.0.1:38281")
    parser.add_argument("--name", default="Finder")
    parser.add_argument("--game", default="ChecksFinder")
    parser.add_argument("--password", default="")
    parser.add_argument("--log", type=Path)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
