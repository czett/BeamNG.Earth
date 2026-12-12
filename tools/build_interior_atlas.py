"""build_interior_atlas.py: the flat, tile-aligned rooms the building shader shows through the facade's glass panes.

The atlas is a committed DDS (not a mod/texture_sources entry): the native encoder behind textures.json only has
BC4 / BC5 / BC7 / BC7_SRGB, and these rooms are BC1_UNORM_SRGB. server/imagery.py's write_dds / encode_dds is the
project's BC1 writer (DXT1 data, a DX10 header tagging DXGI_FORMAT_BC1_UNORM_SRGB = 72, the full mip chain), so it
is used here directly. 2048 x 1024 = 4 columns x 2 rows of 512 x 512 rooms:

  row 0  warm living room, bedroom with curtains, study with bookshelf, open-plan office
  row 1  supermarket aisles, bakery / cafe counter, pharmacy shelves, boutique / bank interior

A tile is a room seen from the street: a back wall, a floor and simple furniture masses in flat, perspective-free
UV-box space (the shader supplies the parallax; a photo would just smear at 512 px and in BC1). Flat colour plus a
few darker / lighter bands keeps each room readable at that size. No RNG: the same bytes on every run.

    python3 tools/build_interior_atlas.py [--out DIR] [--check]

--check rebuilds in memory, compares bytes to the committed DDS and does not write.
"""
import argparse
import os
import struct
import sys

import npyfirst  # noqa: F401
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
from imagery import DXGI_BC1_UNORM_SRGB, encode_dds, read_dds_info  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "mod", "beamng_earth", "levels", "beamng_earth", "art", "shapes", "beamngEarth")
NAME = "bne_interior_atlas.dds"
W, H = 2048, 1024
TILE = 512
COLS, ROWS = 4, 2
MIPS = 12                       # 2048x1024 down to 1x1 (2048 = 2**11)
VRAM_BYTES = 1398120            # mip payload: level 0 = 1 MiB, plus the mips = 1.33 MiB of VRAM
DX10_HEADER = 148               # the file is the payload plus this header
FRAME = (52, 40, 34)            # the dark edge that separates one window's room from the next


def _rect(a, x0, y0, x1, y1, col):
    a[y0:y1, x0:x1] = col


def _base(pal):
    """The shared shell: ceiling, back wall, wainscot / skirting bands, floor, two pilasters."""
    a = np.zeros((TILE, TILE, 3), np.uint8)
    _rect(a, 0, 0, TILE, TILE, pal['wall'])
    _rect(a, 0, 0, TILE, 52, pal['ceil'])
    _rect(a, 0, 322, TILE, 344, pal['trim'])
    _rect(a, 0, 344, TILE, TILE, pal['floor'])
    _rect(a, 0, 244, TILE, 252, pal['trim'])
    for x in (24, 476):
        _rect(a, x, 52, x + 12, 322, pal['pilaster'])
    return a


PALETTES = [
    dict(wall=(196, 168, 138), ceil=(158, 132, 106), floor=(120, 84, 58), trim=(150, 120, 92), pilaster=(176, 148, 120)),
    dict(wall=(186, 172, 160), ceil=(150, 138, 130), floor=(128, 102, 84), trim=(156, 132, 118), pilaster=(168, 154, 144)),
    dict(wall=(190, 170, 150), ceil=(152, 134, 116), floor=(110, 88, 70), trim=(148, 122, 98), pilaster=(170, 150, 130)),
    dict(wall=(200, 196, 184), ceil=(164, 160, 150), floor=(120, 116, 108), trim=(168, 164, 154), pilaster=(182, 178, 168)),
    dict(wall=(206, 202, 192), ceil=(172, 168, 158), floor=(154, 150, 142), trim=(184, 180, 170), pilaster=(192, 188, 178)),
    dict(wall=(214, 186, 150), ceil=(176, 150, 118), floor=(132, 100, 72), trim=(170, 138, 104), pilaster=(194, 166, 132)),
    dict(wall=(200, 210, 206), ceil=(166, 176, 172), floor=(140, 146, 142), trim=(176, 186, 182), pilaster=(186, 196, 192)),
    dict(wall=(210, 196, 176), ceil=(174, 160, 142), floor=(120, 104, 92), trim=(168, 150, 130), pilaster=(192, 178, 158)),
]


def _living(a):
    _rect(a, 70, 236, 300, 300, (108, 70, 72))       # sofa back
    _rect(a, 56, 288, 316, 344, (138, 92, 86))       # sofa seat
    _rect(a, 76, 262, 120, 288, (176, 126, 92))       # cushions
    _rect(a, 180, 262, 224, 288, (176, 126, 92))
    _rect(a, 336, 300, 456, 314, (120, 82, 58))      # coffee table
    for x in (352, 436):
        _rect(a, x, 314, x + 12, 348, (96, 64, 46))
    _rect(a, 360, 96, 452, 200, (206, 176, 138))     # picture on the back wall
    _rect(a, 370, 106, 442, 190, (134, 104, 96))
    _rect(a, 470, 60, 482, 300, (196, 166, 120))     # floor lamp


def _bedroom(a):
    _rect(a, 20, 52, 76, 330, (146, 100, 108))       # curtains
    _rect(a, 436, 52, 492, 330, (146, 100, 108))
    _rect(a, 96, 268, 416, 352, (124, 96, 112))      # bed base
    _rect(a, 112, 246, 400, 286, (206, 196, 186))    # sheet
    for x in (130, 232):
        _rect(a, x, 248, x + 70, 272, (232, 222, 212))  # pillows
    _rect(a, 96, 352, 416, 370, (104, 78, 82))       # shadow on the floor


def _study(a):
    _rect(a, 40, 80, 200, 320, (96, 68, 52))         # bookshelf
    for yy, col in ((100, (156, 92, 70)), (150, (120, 140, 96)),
                    (200, (180, 150, 90)), (250, (96, 120, 130))):
        _rect(a, 52, yy, 188, yy + 36, col)
        for x in range(56, 184, 18):
            _rect(a, x, yy + 4, x + 3, yy + 32, (60, 44, 36))  # book spines
    _rect(a, 250, 292, 452, 308, (128, 94, 66))      # desk
    for x in (268, 424):
        _rect(a, x, 308, x + 12, 356, (104, 74, 52))
    _rect(a, 300, 248, 368, 292, (170, 172, 166))    # monitor


def _office(a):
    _rect(a, 30, 120, 210, 244, (176, 172, 160))     # partitions
    _rect(a, 250, 120, 430, 244, (176, 172, 160))
    for x in (60, 280):
        _rect(a, x, 288, x + 140, 304, (140, 118, 92))   # desk top
        for dx in (16, 112):
            _rect(a, x + dx, 304, x + dx + 12, 348, (104, 88, 72))
        _rect(a, x + 40, 252, x + 100, 288, (110, 116, 122))  # chair / screen


def _supermarket(a):
    for i, x in enumerate((30, 160, 290, 420)):
        _rect(a, x, 120, x + 64, 330, (112, 122, 132))    # shelving
        for yy in (140, 180, 220, 260, 300):
            col = ((196, 120, 96), (214, 180, 104), (110, 150, 112), (176, 156, 200), (206, 198, 176))[i]
            _rect(a, x + 6, yy, x + 58, yy + 22, col)     # product bands


def _bakery(a):
    _rect(a, 40, 268, 472, 348, (124, 88, 60))       # counter
    _rect(a, 56, 280, 456, 300, (214, 182, 132))     # counter top
    _rect(a, 80, 150, 432, 250, (196, 168, 126))     # display cases
    for x in (96, 196, 296, 396):
        _rect(a, x, 160, x + 72, 240, (232, 206, 158))
    for x in (120, 330):
        _rect(a, x, 348, x + 28, 400, (104, 74, 52))  # stools


def _pharmacy(a):
    for x in (28, 148, 268, 388):
        _rect(a, x, 110, x + 76, 330, (118, 138, 134))
        for yy in (126, 168, 210, 252, 294):
            _rect(a, x + 8, yy, x + 68, yy + 24, (232, 236, 228))
            _rect(a, x + 8, yy + 20, x + 68, yy + 24, (86, 150, 132))  # green band


def _boutique(a):
    _rect(a, 60, 120, 452, 134, (168, 148, 126))     # cornice
    for x in (60, 180, 300, 420):
        _rect(a, x, 250, x + 56, 330, (142, 120, 100))    # display plinth
        _rect(a, x + 8, 230, x + 48, 250, (208, 190, 160))
    _rect(a, 30, 336, 482, 366, (128, 110, 96))      # service counter
    _rect(a, 200, 70, 312, 210, (196, 176, 150))     # signage panel


DRAW = (_living, _bedroom, _study, _office, _supermarket, _bakery, _pharmacy, _boutique)


def atlas_image():
    """The 2048 x 1024 uint8 [H, W, 3] atlas, row 0 residential / office, row 1 commercial."""
    a = np.zeros((H, W, 3), np.uint8)
    for r in range(ROWS):
        for c in range(COLS):
            i = r * COLS + c
            tile = _base(PALETTES[i])
            DRAW[i](tile)
            _rect(tile, 0, 0, TILE, 6, FRAME)
            _rect(tile, 0, TILE - 6, TILE, TILE, FRAME)
            _rect(tile, 0, 0, 6, TILE, FRAME)
            _rect(tile, TILE - 6, 0, TILE, TILE, FRAME)
            a[r * TILE:(r + 1) * TILE, c * TILE:(c + 1) * TILE] = tile
    return a


def main():
    ap = argparse.ArgumentParser(description="Build the committed BC1_SRGB interior-room atlas.")
    ap.add_argument("--out", default=OUT, help="directory to write " + NAME + " into")
    ap.add_argument("--check", action="store_true", help="compare bytes to the committed DDS; do not write")
    a = ap.parse_args()
    data = encode_dds(atlas_image(), srgb=True)
    w, h, mips, fourcc, sizes = read_dds_info(data)
    assert (w, h) == (W, H) and mips == MIPS and fourcc == b"DX10", (w, h, mips, fourcc)
    assert struct.unpack_from("<I", data, 128)[0] == DXGI_BC1_UNORM_SRGB, "not BC1_UNORM_SRGB"
    assert sum(sizes) == VRAM_BYTES and len(data) == VRAM_BYTES + DX10_HEADER, (sum(sizes), len(data))
    path = os.path.join(a.out, NAME)
    if a.check:
        if not os.path.isfile(path):
            print("check failed: " + path + " does not exist")
            return 1
        with open(path, "rb") as f:
            got = f.read()
        if got != data:
            print("check failed: " + path + " differs from atlas_image(); rebuild with --out DIR")
            return 1
        print(path, f"{w}x{h}", len(data), "bytes", f"{VRAM_BYTES / 1048576:.2f} MiB VRAM",
              "BC1_SRGB", mips, "mips -- check OK")
        return 0
    os.makedirs(a.out, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    print(path, f"{w}x{h}", len(data), "bytes", f"{VRAM_BYTES / 1048576:.2f} MiB VRAM", "BC1_SRGB", mips, "mips")
    return 0


if __name__ == "__main__":
    sys.exit(main())
