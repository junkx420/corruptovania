"""T61 (SPEC E38): offline check of the recolored Archipelago item models in a patched game.

Usage (corruptovania venv; paths are private extracts, nothing is written next to them):

    python apworld/tools/check_ap_item_models.py PATCHED_FILES_DIR ORIGINAL_FILES_DIR [--patch PATCH.json]
        [--preview OUT.png]

PATCHED_FILES_DIR holds the patched ``Metroid*.pak`` (e.g. ``wit EXTRACT`` of the patched ISO), ORIGINAL_FILES_DIR the
same PAKs of the unmodified ISO. Checks, per tier resource found:

* each copied CMDL equals the source Energy Cell model except for the six texture IDs, which point to the tier's own
  copies, and those six TXTRs are in the same PAK;
* each copied TXTR has the source header and size, every CMPR block keeps its mode (4-color vs. 3-color+transparent)
  and its transparent texels; filler endpoints are gray;
* every pickup (``PCKP``) whose model is a tier model sits in an area whose dependency data lists the model and its
  textures; with ``--patch``, the tier of each pickup index matches the patch data (by model, counted per tier).

Exit code 0 when everything holds. ``--preview`` renders the tier textures read back from the patched PAKs (needs
Pillow) into a PNG; keep it outside the repository (derived from game data).
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

from savw_parser import Pak, decompress_mrea_block, parse_mrea

SOURCE_MODEL = 0x31EF1551AF0D30D8
SOURCE_TEXTURES = (0xAA72058893E686E2, 0xD9BE8060B5FDFAE0, 0xACBF9F2195EBB5D9, 0x991307FFA4811E21,
                   0x4709E9D302957E83, 0x7F18322A10237B2F)
TIERS = {"Progression": 1, "Useful": 2, "Filler": 3}
TIER_NAMES = {f"Archipelago Item ({name})": name for name in TIERS}
PICKUP_MODEL_PROPERTY = bytes.fromhex("C27FFA8F0008")


def model_id(tier: str) -> int:
    return 0xABCDABCDABCD0000 + TIERS[tier] * 16


def texture_id(tier: str, index: int) -> int:
    return model_id(tier) + 1 + index


def read_resource(pak: Pak, asset_id: int) -> bytes:
    """Resource data, CMPD containers decompressed."""
    res = pak.resources[asset_id]
    with open(pak.path, "rb") as f:
        f.seek(res.offset)
        raw = f.read(res.size)
    if not res.compressed:
        return raw
    if raw[:4] != b"CMPD":
        raise ValueError(f"{pak.name} 0x{asset_id:016X}: compressed flag without CMPD header")
    count = struct.unpack_from(">I", raw, 4)[0]
    pos = 8 + 8 * count
    out = bytearray()
    for i in range(count):
        word, size = struct.unpack_from(">II", raw, 8 + 8 * i)
        compressed = word & 0xFFFFFF
        payload = raw[pos:pos + compressed]
        pos += compressed
        out += decompress_mrea_block(payload, size) if compressed < size else payload
    return bytes(out)


def cmpr_blocks(txtr: bytes):
    for off in range(12, len(txtr), 8):
        c0, c1, idx = struct.unpack_from(">HHI", txtr, off)
        yield c0, c1, idx


def transparent_mask(c0: int, c1: int, idx: int) -> int:
    if c0 > c1:
        return 0
    return sum(1 << i for i in range(16) if (idx >> (30 - 2 * i)) & 3 == 3)


def rgb565(c: int) -> tuple[int, int, int]:
    r, g, b = (c >> 11) & 31, (c >> 5) & 63, c & 31
    return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)


class Checker:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            self.errors.append(message)


def find_source(original: Path) -> tuple[bytes, dict[int, bytes]]:
    pak = Pak(str(original / "Metroid1.pak"))
    return read_resource(pak, SOURCE_MODEL), {t: read_resource(pak, t) for t in SOURCE_TEXTURES}


def check_resources(c: Checker, paks: list[Pak], source_model: bytes, source_textures: dict[int, bytes]):
    found: dict[str, list[str]] = {tier: [] for tier in TIERS}
    textures_for_preview: dict[str, dict[int, bytes]] = {}
    for pak in paks:
        for tier in TIERS:
            mid = model_id(tier)
            if mid not in pak.resources:
                for i in range(6):
                    c.check(texture_id(tier, i) not in pak.resources, f"{pak.name}: {tier} texture without its model")
                continue
            found[tier].append(pak.name)
            c.check(pak.resources[mid].type == "CMDL", f"{pak.name}: {tier} model is not a CMDL")
            model = read_resource(pak, mid)
            expected = source_model
            for i, src in enumerate(SOURCE_TEXTURES):
                expected = expected.replace(struct.pack(">Q", src), struct.pack(">Q", texture_id(tier, i)))
            c.check(model == expected, f"{pak.name}: {tier} model is not the source model with replaced texture IDs")
            for i, src in enumerate(SOURCE_TEXTURES):
                tid = texture_id(tier, i)
                if tid not in pak.resources:
                    c.check(False, f"{pak.name}: {tier} texture {i} 0x{tid:016X} missing")
                    continue
                c.check(pak.resources[tid].type == "TXTR", f"{pak.name}: 0x{tid:016X} is not a TXTR")
                txtr = read_resource(pak, tid)
                original = source_textures[src]
                c.check(len(txtr) == len(original) and txtr[:12] == original[:12],
                        f"{pak.name}: {tier} texture {i} header/size differs from the source")
                c.check(txtr != original, f"{pak.name}: {tier} texture {i} was not recolored")
                for (a0, a1, ai), (b0, b1, bi) in zip(cmpr_blocks(original), cmpr_blocks(txtr)):
                    # A 4-color block may collapse to one color (equal endpoints, all indices 0).
                    collapsed = a0 > a1 and b0 == b1 and bi == 0
                    if ((a0 > a1) != (b0 > b1) and not collapsed) or \
                            transparent_mask(a0, a1, ai) != transparent_mask(b0, b1, bi):
                        c.check(False, f"{pak.name}: {tier} texture {i} changes a CMPR block mode")
                        break
                    if tier == "Filler":
                        for color in (b0, b1):
                            rgb = rgb565(color)
                            if max(rgb) - min(rgb) > 12:
                                c.check(False, f"{pak.name}: filler texture {i} has a colored endpoint {rgb}")
                                break
                textures_for_preview.setdefault(tier, {})[i] = txtr
    return found, textures_for_preview


def pickup_models(paks: list[Pak]):
    """(pak, mrea id, model id, dependency bytes) for every pickup with a tier model or the source model."""
    wanted = {model_id(t) for t in TIERS} | {SOURCE_MODEL}
    for pak in paks:
        for res in pak.resources.values():
            if res.type != "MREA":
                continue
            with open(pak.path, "rb") as f:
                f.seek(res.offset)
                data = f.read(res.size)
            if res.compressed:
                data = read_resource(pak, res.asset_id)
            mrea = parse_mrea(data, res.asset_id)
            script = {mrea.labels.get("SOBJ", -1) + i for i in range(len(mrea.script_layers))}
            other = b"".join(s for k, s in enumerate(mrea.sections) if k not in script)
            for _layer, obj in mrea.objects():
                if obj.type != "PCKP":
                    continue
                at = obj.properties.find(PICKUP_MODEL_PROPERTY)
                if at < 0:
                    continue
                model = struct.unpack_from(">Q", obj.properties, at + 6)[0]
                if model in wanted:
                    yield pak, res.asset_id, model, other


def check_pickups(c: Checker, paks: list[Pak]) -> Counter:
    tier_of_model = {model_id(t): t for t in TIERS}
    counts: Counter = Counter()
    for pak, mrea_id, model, deps in pickup_models(paks):
        tier = tier_of_model.get(model, "plain")
        counts[tier] += 1
        if tier == "plain":
            continue
        for asset in [model] + [texture_id(tier, i) for i in range(6)]:
            c.check(struct.pack(">Q", asset) in deps,
                    f"{pak.name} MREA 0x{mrea_id:016X}: {tier} pickup, dependency 0x{asset:016X} not listed")
            c.check(asset in pak.resources, f"{pak.name}: {tier} pickup, 0x{asset:016X} not in the PAK")
    return counts


def write_preview(textures: dict[str, dict[int, bytes]], path: Path) -> None:
    from PIL import Image

    def decode(txtr: bytes) -> Image.Image:
        _fmt, w, h, _mips = struct.unpack_from(">IHHI", txtr, 0)
        img = Image.new("RGBA", (w, h))
        px = img.load()
        off = 12
        for by in range(0, h, 8):
            for bx in range(0, w, 8):
                for sub in range(4):
                    c0, c1, idx = struct.unpack_from(">HHI", txtr, off)
                    off += 8
                    a, b = rgb565(c0), rgb565(c1)
                    if c0 > c1:
                        pal = [a, b, tuple((2 * x + y) // 3 for x, y in zip(a, b)),
                               tuple((x + 2 * y) // 3 for x, y in zip(a, b))]
                    else:
                        pal = [a, b, tuple((x + y) // 2 for x, y in zip(a, b)), (0, 0, 0)]
                    for i in range(16):
                        x, y = bx + (sub & 1) * 4 + i % 4, by + (sub >> 1) * 4 + i // 4
                        if x < w and y < h:
                            px[x, y] = pal[(idx >> (30 - 2 * i)) & 3] + (255,)
        return img.convert("RGB").resize((160, 160))

    rows = [tier for tier in TIERS if tier in textures]
    sheet = Image.new("RGB", (160 * 6, 160 * len(rows)))
    for y, tier in enumerate(rows):
        for i, txtr in sorted(textures[tier].items()):
            sheet.paste(decode(txtr), (i * 160, y * 160))
    sheet.save(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("patched", type=Path)
    parser.add_argument("original", type=Path)
    parser.add_argument("--patch", type=Path, help="AP patch data JSON used for the build (counts tiers)")
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args(argv)

    c = Checker()
    paks = [Pak(str(p)) for p in sorted(args.patched.glob("Metroid*.pak"))]
    source_model, source_textures = find_source(args.original)
    found, textures = check_resources(c, paks, source_model, source_textures)
    counts = check_pickups(c, paks)
    for tier, names in found.items():
        print(f"{tier:12} model in: {', '.join(names) or '-'}")
    print("pickups by model:", dict(counts))
    if args.patch:
        pickups = json.loads(args.patch.read_text(encoding="utf-8"))["pickups"]
        expected = Counter(TIER_NAMES[name] for name in pickups.values() if name in TIER_NAMES)
        print("tier pickups in patch data:", dict(expected))
        for tier, n in expected.items():
            # SpecialFunction locations have no model; every tier pickup with a model must be counted
            c.check(0 < counts[tier] <= n, f"{tier}: {counts[tier]} pickups found, {n} in patch data")
        # "plain" also counts own Energy Cells: they use the same source model (Item.cs, Fuse1-9)
    if args.preview:
        write_preview(textures, args.preview)
        print("preview:", args.preview)
    for error in c.errors:
        print("ERROR:", error)
    print("OK" if not c.errors else f"{len(c.errors)} error(s)")
    return 0 if not c.errors else 1


if __name__ == "__main__":
    sys.exit(main())
