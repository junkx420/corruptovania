"""T65: offline check of the per-pickup texts in a patched game (docs/AP_PICKUP_TEXTS_T65.md).

Usage (corruptovania venv; the folder is a private extract, nothing is written):

    python apworld/tools/check_pickup_texts.py PATCHED_FILES_DIR PATCH_FILE

PATCHED_FILES_DIR holds the patched ``*.pak`` (``wit EXTRACT`` of the patched ISO), PATCH_FILE is the ``.apmp3`` (or
patch JSON) the ISO was built from. Checks for every pickup text of the patch data:

* the STRG ``0xABCDABCDABCD0100 + index`` is in the PAKs, version 3, without name table, with the languages
  ENGL JAPN GERM FREN SPAN ITAL (vanilla order) and one string each, and decodes (UTF-8) to the text the patch tool
  formats for that language;
* exactly one ``MEMO`` script object references it (property ``0x9182250C``), and the PAK of that area holds the STRG
  and lists it in the area's dependency data;
* no other synthetic text ID (``0x..0101``-``0x..0163``) is referenced or present.

Exit code 0 when everything holds.
"""

from __future__ import annotations

import argparse
import struct
import sys
from collections import defaultdict
from pathlib import Path

from check_ap_item_models import read_resource
from savw_parser import Pak, parse_mrea

# the patch tool package (stdlib only) without the World, which needs Archipelago
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "metroidprime3"))
from patcher import patch_data, pickup_texts  # noqa: E402

MEMO_STRG_PROPERTY = bytes.fromhex("9182250C0008")
TEXT_IDS = {pickup_texts.memo_id(index): index for index in range(1, 100)}


def parse_strg(data: bytes) -> tuple[list[str], dict[str, list[str]]]:
    magic, version, languages, strings, names, name_size = struct.unpack_from(">IIIIII", data, 0)
    if magic != 0x87654321 or version != 3 or names or name_size:
        raise ValueError(f"unexpected STRG header {data[:24].hex()}")
    pos = 24
    codes = [data[pos + 4 * i: pos + 4 * i + 4].decode("ascii") for i in range(languages)]
    pos += 4 * languages
    offsets = []
    for _ in codes:
        pos += 4
        offsets.append(struct.unpack_from(">" + "I" * strings, data, pos))
        pos += 4 * strings
    texts = {}
    for code, table in zip(codes, offsets):
        texts[code] = []
        for offset in table:
            (length,) = struct.unpack_from(">I", data, pos + offset)
            raw = data[pos + offset + 4: pos + offset + 4 + length]
            if not raw.endswith(b"\0"):
                raise ValueError(f"{code}: string not null-terminated")
            texts[code].append(raw[:-1].decode("utf-8"))
    return codes, texts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", type=Path)
    parser.add_argument("patch", type=Path)
    args = parser.parse_args(argv)
    data = patch_data.load(args.patch)
    expected = pickup_texts.randomizer_json(data.pickup_texts)["pickups"]
    paks = [Pak(str(path)) for path in sorted(args.files.glob("*.pak"))]
    errors: list[str] = []

    def check(ok: bool, message: str) -> None:
        if not ok:
            errors.append(message)

    strg_in: dict[int, list[Pak]] = defaultdict(list)
    for pak in paks:
        for asset_id, res in pak.resources.items():
            if asset_id in TEXT_IDS:
                check(res.type == "STRG", f"{pak.name}: 0x{asset_id:016X} is {res.type}, not STRG")
                strg_in[asset_id].append(pak)
    decoded = 0
    for asset_id, index in TEXT_IDS.items():
        if str(index) not in expected:
            check(asset_id not in strg_in, f"pickup {index}: text STRG present without a pickup text")
            continue
        if not strg_in[asset_id]:
            errors.append(f"pickup {index}: STRG 0x{asset_id:016X} missing")
            continue
        for pak in strg_in[asset_id]:
            codes, texts = parse_strg(read_resource(pak, asset_id))
            check(codes == list(pickup_texts.LANGUAGES), f"pickup {index} {pak.name}: languages {codes}")
            for code in codes:
                check(texts[code] == [expected[str(index)][code]],
                      f"pickup {index} {pak.name} {code}: {texts[code]!r} != {expected[str(index)][code]!r}")
        decoded += 1

    references: dict[int, list[tuple[Pak, int]]] = defaultdict(list)
    for pak in paks:
        for res in pak.resources.values():
            if res.type != "MREA":
                continue
            mrea = parse_mrea(read_resource(pak, res.asset_id), res.asset_id)
            script = {mrea.labels.get("SOBJ", -1) + i for i in range(len(mrea.script_layers))}
            other = b"".join(s for k, s in enumerate(mrea.sections) if k not in script)
            for _layer, obj in mrea.objects():
                if obj.type != "MEMO":
                    continue
                at = obj.properties.find(MEMO_STRG_PROPERTY)
                if at < 0:
                    continue
                (strg,) = struct.unpack_from(">Q", obj.properties, at + 6)
                if strg in TEXT_IDS:
                    references[strg].append((pak, res.asset_id))
                    check(strg in pak.resources, f"{pak.name} MREA 0x{res.asset_id:016X}: STRG 0x{strg:016X} "
                                                 "not in the area's PAK")
                    check(struct.pack(">Q", strg) in other,
                          f"{pak.name} MREA 0x{res.asset_id:016X}: STRG 0x{strg:016X} not in the dependencies")
    for asset_id, index in TEXT_IDS.items():
        count = len(references[asset_id])
        want = 1 if str(index) in expected else 0
        check(count == want, f"pickup {index}: {count} MEMO objects reference 0x{asset_id:016X}, expected {want}")

    for message in errors:
        print("FAIL", message)
    print(f"{len(expected)} pickup texts, {decoded} STRGs decoded, "
          f"{sum(len(v) for v in references.values())} MEMO references: {'OK' if not errors else 'FAILED'}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
