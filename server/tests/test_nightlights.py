"""The four window-sheet glass masks (tools/build_night_windows.py) and their install-time BC4 DDSs.

Each material samples a different sheet, so each gets a mask in that sheet's own UV layout. The emissive night maps
need the game's trim.zip; the masks do not (glass_mask() is pure), so these tests run offline. install.py's
modtextures.py encodes the lossless sources into the shipped DDSs.
"""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "server"))
import modtextures  # noqa: E402
import buildings  # noqa: E402
import tools.build_night_windows as night  # noqa: E402

SOURCES = ROOT / "mod" / "texture_sources" / "levels" / "beamng_earth" / "art" / "shapes" / "beamngEarth"
PREFIX = "levels/beamng_earth/art/shapes/beamngEarth/"
NAMES = ("bne_facade_glass_mask", "bne_shop_glass_mask", "bne_office_glass_mask", "bne_lobby_glass_mask")
KEYS = tuple(PREFIX + name + ".dds" for name in NAMES)
# Verified against glass_mask() itself: a known masonry / frame pixel and a known pane centre for each sheet.
POINTS = {
    "bne_facade_glass_mask": ((512, 290), (139, 131)),     # plaster spandrel; first tall window's centre
    "bne_shop_glass_mask": ((256, 128), (256, 640)),       # unsampled band 0; shopfront bay 0 centre in band 2
    "bne_office_glass_mask": ((256, 640), (100, 128)),     # unsampled band 2; curtain-wall bay 0 centre in band 0
    "bne_lobby_glass_mask": ((512, 200), (170, 700)),      # corporate sheet's upper half; bay 0 of LOBBY_BAND
}
FMT_BLOCK = {71: 8, 72: 8, 80: 8, 81: 8, 77: 16, 78: 16, 83: 16, 84: 16, 98: 16, 99: 16}
FMT_NAME = {"BC4": 80, "BC5": 83, "BC7": 98, "BC7_SRGB": 99}


def dds_levels(data):
    """[(w, h, bytes)] of a block-compressed DDS's mips (DX10 or DXT1/DXT5/ATI1/ATI2 header); asserts the size."""
    assert data[:4] == b"DDS ", "not a DDS"
    h, w = struct.unpack_from("<II", data, 12)
    mips = max(1, struct.unpack_from("<I", data, 28)[0])
    four = data[84:88]
    if four == b"DX10":
        block, off = FMT_BLOCK[struct.unpack_from("<I", data, 128)[0]], 148
    else:
        block, off = {b"DXT1": 8, b"ATI1": 8, b"BC4U": 8, b"DXT5": 16, b"ATI2": 16, b"BC5U": 16}[four], 128
    out = []
    for k in range(mips):
        lw, lh = max(1, w >> k), max(1, h >> k)
        n = ((lw + 3) // 4) * ((lh + 3) // 4) * block
        out.append((lw, lh, n))
        off += n
    assert off == len(data), (off, len(data))
    return out


def check_pow2_mips(test, data, what):
    levels = dds_levels(data)
    w, h = levels[0][:2]
    test.assertTrue(w & (w - 1) == 0 and h & (h - 1) == 0,
                    f"{what}: power-of-two sides (the engine refuses a compressed texture of any other size)")
    if len(levels) > 1 or max(levels[0][:2]) > 64:
        test.assertEqual(levels[-1][:2], (1, 1), f"{what}: the mips down to 1 x 1")


class NightMaskTest(unittest.TestCase):
    def test_band_constants_come_from_buildings(self):
        """The masks are derived from buildings.py's geometry, never a copied table (so they cannot drift)."""
        self.assertIs(night.bld, buildings)
        self.assertEqual(night.SHEET_BANDS["bne_facade_glass_mask"],
                         (buildings.BAND_TALL, buildings.BAND_PANEL, buildings.BAND_SASH, buildings.BAND_BRICK))
        self.assertEqual(night.SHEET_BANDS["bne_shop_glass_mask"], (None, None, buildings.BAND_SHOP, None))
        self.assertEqual(night.SHEET_BANDS["bne_office_glass_mask"],
                         (buildings.BAND_OFFICE, buildings.BAND_OFFICE2, None, None))
        self.assertIsNone(night.SHEET_BANDS["bne_lobby_glass_mask"])   # its continuous ribbon is LOBBY_BAND
        self.assertEqual(night.LOBBY_BAYS, 3)                          # buildings.py:115
        self.assertEqual(night.BAND_EPS, 1.5 / 1024)                   # buildings' band_v()
        self.assertEqual(buildings.BANDS, 4)

    def test_glass_mask_shape_and_coverage(self):
        for name in NAMES:
            with self.subTest(name):
                img = night.glass_mask(name)          # no trim.zip needed
                self.assertEqual(img.mode, "L")
                self.assertEqual(img.size, (1024, 1024))
                a = np.asarray(img)
                self.assertEqual(set(np.unique(a).tolist()), {0, 255})
                frac = float((a == 255).mean())
                self.assertTrue(0.08 <= frac <= 0.60, f"{name}: glass fraction {frac:.3f} out of band")
                masonry, pane = POINTS[name]
                self.assertEqual(int(a[masonry[1], masonry[0]]), 0, f"{name}: {masonry} is not glass")
                self.assertEqual(int(a[pane[1], pane[0]]), 255, f"{name}: {pane} is a pane")

    def test_glass_mask_is_deterministic(self):
        for name in NAMES:
            with self.subTest(name):
                self.assertEqual(night.glass_mask(name).tobytes(), night.glass_mask(name).tobytes())

    def test_committed_source_webp_exists(self):
        for name in NAMES:
            with self.subTest(name):
                path = SOURCES / (name + ".data.webp")
                self.assertTrue(path.is_file(), path)
                self.assertGreater(path.stat().st_size, 0)
                with Image.open(path) as im:
                    # Pillow's WebP decodes a lossless L image back as RGB (as with the other BC4 data sources)
                    self.assertEqual(im.size, (1024, 1024))

    def test_manifest_entry(self):
        entries = modtextures.manifest()
        for key, name in zip(KEYS, NAMES):
            with self.subTest(key):
                entry = entries[key]
                self.assertEqual(entry["format"], "BC4")
                self.assertEqual(entry["role"], "data")
                self.assertEqual(entry["source"], PREFIX + name + ".data.webp")
                self.assertTrue((ROOT / "mod" / "texture_sources" / entry["source"]).is_file())

    def test_bc4_dds_builds_with_full_mip_chain(self):
        entries = modtextures.manifest()
        todo = modtextures.plan(entries={key: entries[key] for key in KEYS})
        self.assertEqual(set(todo), set(KEYS))
        with tempfile.TemporaryDirectory() as d:
            modtextures.build(d, todo, threads=1)
            for key in KEYS:
                with self.subTest(key):
                    data = (Path(d) / key).read_bytes()
                    self.assertEqual(struct.unpack_from("<I", data, 128)[0], FMT_NAME["BC4"])
                    self.assertEqual(struct.unpack_from("<II", data, 12), (1024, 1024))
                    check_pow2_mips(self, data, key)
                    self.assertEqual(dds_levels(data)[0][:2], (1024, 1024))


if __name__ == "__main__":
    unittest.main()
