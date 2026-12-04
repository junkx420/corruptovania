"""Per-pickup texts for Archipelago items (T65, docs/AP_PICKUP_TEXTS_T65.md).

A pickup that holds an item of another world normally shows the shared HUD text "Archipelago-Item" (SPEC E14). With the
YAML option ``pickup_texts`` the patch data lists, per such pickup, the item name, its receiving player and (optionally)
its importance. The patch tool turns that into one text per game language ("Map Bombs for Finder"), keeps only
characters the game's own texts use, shortens long names and hands the texts to MP3Randomizer (``--pickup-texts``),
which writes one STRG per pickup. Standard library only, like the rest of the patch tool.
"""

from __future__ import annotations

import dataclasses
import json
import struct
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

# Patch data (``pickup_texts`` key, T65) ---------------------------------------------------------------------------

TIERS = ("progression", "useful", "filler")  # traps are written as filler, as in the T61 colors (E38)
MAX_RAW_ITEM_CHARS = 200  # patch data limit; the shown text is shortened further (MAX_ITEM_CHARS)
MAX_RAW_PLAYER_CHARS = 64


class PickupTextError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class PickupText:
    item: str  # item name as the item's own game calls it
    player: str  # name of the receiving player (or item link group)
    tier: str | None = None  # one of TIERS, or None when the importance is not shown

    def to_json(self) -> dict[str, str]:
        data = {"item": self.item, "player": self.player}
        if self.tier is not None:
            data["tier"] = self.tier
        return data


def validate(index: int, text: PickupText) -> None:
    for field, limit in (("item", MAX_RAW_ITEM_CHARS), ("player", MAX_RAW_PLAYER_CHARS)):
        value = getattr(text, field)
        if not isinstance(value, str) or not value.strip():
            raise PickupTextError(f"pickup text {index}: {field} must be a non-empty string")
        if len(value) > limit:
            raise PickupTextError(f"pickup text {index}: {field} is longer than {limit} characters")
    if text.tier is not None and text.tier not in TIERS:
        raise PickupTextError(f"pickup text {index}: tier must be one of {list(TIERS)}, got {text.tier!r}")


def from_json(raw: Any) -> dict[int, PickupText]:
    if not isinstance(raw, dict):
        raise PickupTextError("pickup_texts must be an object {\"<index>\": {\"item\": ..., \"player\": ...}}")
    result: dict[int, PickupText] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdigit() or str(int(key)) != key \
                or not 1 <= int(key) <= 99:
            raise PickupTextError(f"pickup_texts key {key!r} is not an index 1-99")
        if not isinstance(value, dict) or not {"item", "player"} <= set(value) <= {"item", "player", "tier"}:
            raise PickupTextError(f"pickup text {key}: needs the keys item and player (and optionally tier)")
        text = PickupText(item=value["item"], player=value["player"], tier=value.get("tier"))
        validate(int(key), text)
        result[int(key)] = text
    return result


def to_json(texts: Mapping[int, PickupText]) -> dict[str, dict[str, str]]:
    return {str(index): texts[index].to_json() for index in sorted(texts)}


# Text per language ----------------------------------------------------------------------------------------------

# Languages of the game's STRGs in both regions (vanilla order, checked on PAL RM3P01 and NTSC-U RM3E01 Rev 0).
# JAPN gets the English text: neither disc offers Japanese in its menus, and the JAPN font may lack Latin-1 letters.
LANGUAGES = ("ENGL", "JAPN", "GERM", "FREN", "SPAN", "ITAL")
TEMPLATES = {
    "ENGL": ("{item} for {player}", {"progression": "progression", "useful": "useful", "filler": "filler"}),
    "GERM": ("{item} für {player}", {"progression": "Fortschritt", "useful": "nützlich", "filler": "Füller"}),
    "FREN": ("{item} pour {player}", {"progression": "progression", "useful": "utile", "filler": "remplissage"}),
    "SPAN": ("{item} para {player}", {"progression": "progresión", "useful": "útil", "filler": "relleno"}),
    "ITAL": ("{item} per {player}", {"progression": "progressione", "useful": "utile", "filler": "riempitivo"}),
}
TEMPLATES["JAPN"] = TEMPLATES["ENGL"]

# Shown length limits (characters). The longest vanilla pickup text has 32 characters ("Ship Missile Expansion
# acquired."); AP player names have at most 16.
MAX_ITEM_CHARS = 32
MAX_PLAYER_CHARS = 16
ELLIPSIS = "..."

# Characters the game's own European texts use in both regions (census of every STRG, docs/AP_PICKUP_TEXTS_T65.md
# 2.4), so the font has glyphs for them. ASCII 0x20-0x7E without the ones no vanilla text uses ("&" also starts the
# text markup, e.g. "&just=center;").
_UNUSED_ASCII = set("#$&*+<=>@[\\]^`{|}~")
SAFE_CHARACTERS = frozenset(
    {chr(code) for code in range(0x20, 0x7F) if chr(code) not in _UNUSED_ASCII}
    | set("¡ª´º¿ÁÄÇÈÉÍÓÖÚÜßàáâäçèéêìíîïñòóôöùúûüœ’")
)
REPLACEMENTS = {"&": " and ", "+": "-", "[": "(", "{": "(", "<": "(", "]": ")", "}": ")", ">": ")", "|": "/",
                "\\": "/", "~": "-", "#": "No.", "`": "'", "‘": "'", "“": '"', "”": '"', "…": "...", "–": "-",
                "—": "-"}
FALLBACK = "?"


def sanitize(text: str) -> str:
    """Only characters the game font is known to have: replacements, then accents dropped, else ``?``.

    Whitespace (also line breaks and tabs) becomes single spaces.
    """
    out: list[str] = []
    for char in " ".join(text.split()):
        if char in SAFE_CHARACTERS:
            out.append(char)
        elif char in REPLACEMENTS:
            out.append(REPLACEMENTS[char])
        else:
            base = "".join(c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c))
            out.append(base if base and all(c in SAFE_CHARACTERS for c in base) else FALLBACK)
    return " ".join("".join(out).split())


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - len(ELLIPSIS)].rstrip() + ELLIPSIS


def format_text(text: PickupText, language: str) -> str:
    template, tier_words = TEMPLATES[language]
    item = shorten(sanitize(text.item), MAX_ITEM_CHARS) or FALLBACK
    player = shorten(sanitize(text.player), MAX_PLAYER_CHARS) or FALLBACK
    result = template.format(item=item, player=player)
    if text.tier is not None:
        result += f" ({tier_words[text.tier]})"
    return result


# MP3Randomizer input (ApPickupTexts.cs) ---------------------------------------------------------------------------

RANDOMIZER_FORMAT = "metroidprime3-pickup-texts"
RANDOMIZER_VERSION = 1
MEMO_ID_BASE = 0xABCDABCDABCD0100  # ApPickupTexts.ID_BASE: STRG of pickup i = base + i


def memo_id(index: int) -> int:
    if not 1 <= index <= 99:
        raise ValueError("pickup index must be 1-99")
    return MEMO_ID_BASE + index


def randomizer_json(texts: Mapping[int, PickupText]) -> dict[str, Any]:
    return {
        "format": RANDOMIZER_FORMAT,
        "version": RANDOMIZER_VERSION,
        "pickups": {str(index): {language: format_text(texts[index], language) for language in LANGUAGES}
                    for index in sorted(texts)},
    }


def write_randomizer_file(texts: Mapping[int, PickupText], path: Path) -> Path:
    Path(path).write_text(json.dumps(randomizer_json(texts), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return Path(path)


# Verification of the patched PAKs ---------------------------------------------------------------------------------

def pak_resources(path: Path) -> dict[int, str]:
    """Asset ID -> type of every resource in a Wii PAK (``RSHD`` section; layout as ``PakHeader.cs``)."""
    with Path(path).open("rb") as file:
        head = file.read(0x80)
        if len(head) < 0x80:
            raise PickupTextError(f"{path}: too short for a PAK")
        (count,) = struct.unpack_from(">I", head, 0x40)
        position = 0x80
        sections: dict[bytes, tuple[int, int]] = {}
        for i in range(count):
            fourcc, size = struct.unpack_from(">4sI", head, 0x44 + 8 * i)
            sections[fourcc] = (position, size)
            position += size
        if b"RSHD" not in sections:
            raise PickupTextError(f"{path}: no RSHD section, not a Wii PAK")
        start, size = sections[b"RSHD"]
        file.seek(start)
        rshd = file.read(size)
    (entries,) = struct.unpack_from(">I", rshd, 0)
    result: dict[int, str] = {}
    for i in range(entries):
        _, kind, asset_id, _, _ = struct.unpack_from(">I4sQII", rshd, 4 + 24 * i)
        result.setdefault(asset_id, kind.decode("ascii", errors="replace"))
    return result


def missing_resources(paks: Iterable[Path], indices: Iterable[int]) -> list[int]:
    """Pickup indices whose STRG is in none of the given PAKs (empty = MP3Randomizer wrote every text)."""
    found: dict[int, str] = {}
    for pak in paks:
        found.update(pak_resources(pak))
    return [index for index in sorted(indices) if found.get(memo_id(index)) != "STRG"]
