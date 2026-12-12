"""skypatch.py: the sky's haze from above the atmosphere, patched from the game's own shader into the installed mod."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import install  # noqa: E402
import skypatch  # noqa: E402

SHADER = """// before
float4 Other() { return float4(0.0, 0.0, 0.0, 1.0); }
float4 RenderCameraVolumePS(GeometryOutput Input)
{
\tif (viewHeight >= Atmosphere.TopRadius)
\t{
\t\tif (!MoveToTopAtmosphere(WorldPos, WorldDir, Atmosphere.TopRadius))
\t\t{
\t\t\treturn float4(0.0, 0.0, 0.0, 1.0);
\t\t}
\t\tif (tMaxMax < LengthToAtmosphere)
\t\t{
\t\t\treturn float4(0.0, 0.0, 0.0, 1.0);
\t\t}
\t}
\treturn float4(ss.L, 1.0 - Transmittance);
}
float4 After() { return float4(0.0, 0.0, 0.0, 1.0); }
"""

# a slice of the game's defaultMat.hlsl: the real file's two anchors, each once, with the material assignment
# chain the interior call sits in. Derived from the structure at lines 222 and 697 of the installed shader.
INTERIOR_SHADER = """// before
MaterialLayer processLayers(VtxOut vtx, bool isFrontFacing) {
    return (MaterialLayer)0;
}

USE_SIGNATURE(sig)
Fragout mainP(VtxOutAttrib vtx_, svBarycentrics baryWeights, bool isFrontFacing : SV_IsFrontFace) {
    VtxOut vtx = toVtxOut(vtx_);
    const MaterialLayer layer = processLayers(vtx, isFrontFacing);
    Material material = (Material)0;
    material.baseColor = layer.baseColor;
    material.metallic = layer.metallic;
    material.roughness = layer.roughness;
    material.emissive = layer.emissive;
    material.clearCoat = layer.clearCoat;
    material.clearCoatRoughness = layer.clearCoatRoughness;
    material.normalsWS = mul(getTangentToWorldNormalMatrix(vtx.normalWsVis.xyz, vtx.tangentWsSign), layer.normal);
    material.normalsWS = normalize(material.normalsWS);
    material.clearCoat2ndNormalWS = material.normalsWS;
    Fragout outValue = processMaterial(material);
    return outValue;
}
"""


def _room_tile(cell_x, cell_y, va, sentinel):
    """Pure-python mirror of the HLSL room hash: pane-stable cell + packed Phase 2B byte, 32-bit avalanche."""
    sub = (va >> 5) & 0x07                       # packed interior subtype 0..7
    seed = va & 0x1F                             # packed building seed 1..31
    sub_row = (sub & 4) >> 2                     # family bit: 0..3 residential, 4..7 commercial
    row = 1 if sentinel == -20 else (0 if sentinel in (-10, -30) else sub_row)
    h = ((int(cell_x) * 73856093) ^ (int(cell_y) * 19349663) ^
         (seed * 83492791) ^ (sub * 2246822519)) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 1274126177) & 0xFFFFFFFF
    h ^= h >> 16
    return ((h & 3) | (row << 2)) & 7            # 4 columns x 2 rows, always 0..7


def _tree(d, interior=INTERIOR_SHADER):
    """The four subdirs and real shader files: sky, marker compute shader and a given defaultMat.hlsl."""
    game, mod, bak, user = (os.path.join(d, n) for n in ("game", "mod", "bak", "user"))
    src = os.path.join(game, *skypatch.SHADER.split("/"))
    os.makedirs(os.path.dirname(src))
    with open(src, "w") as fh:
        fh.write(SHADER)
    with open(os.path.join(game, *skypatch.MAIN.split("/")), "w") as fh:
        fh.write("x\n")
    p = os.path.join(game, *skypatch.INTERIOR.split("/"))
    os.makedirs(os.path.dirname(p))
    with open(p, "w") as fh:
        fh.write(interior)
    return game, mod, bak, user


class CacheTest(unittest.TestCase):
    def test_patch_sets_the_shader_cache_aside(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = (os.path.join(d, n) for n in ("game", "mod", "bak", "user"))
            src = os.path.join(game, *skypatch.SHADER.split("/"))
            os.makedirs(os.path.dirname(src))
            with open(src, "w") as fh:
                fh.write(SHADER)
            with open(os.path.join(game, *skypatch.MAIN.split("/")), "w") as fh:
                fh.write("x\n")
            db = os.path.join(user, "temp", "shaders", "shaders.vk.db")
            os.makedirs(os.path.dirname(db))
            with open(db, "w") as fh:
                fh.write("old")
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            self.assertFalse(os.path.exists(db))
            self.assertTrue(os.path.exists(db + ".bnge-old"))
            with open(db, "w") as fh:
                fh.write("new")
            self.assertEqual(skypatch.apply(game, mod, bak, user), "current")
            self.assertTrue(os.path.exists(db))            # (patched already: the cache is the patched one)


class SkyColourTest(unittest.TestCase):
    """skyLutSkyP.hlsl: the sky's colour from the camera's own place on the planet (curved world far from the
    origin), patched, upgraded on an already patched game, backed up and restored."""

    def test_sky_camera_line(self):
        sky_src = "float4 main(Conn In) : SV_Target\n{\n    " + skypatch.SKY_OLD + "\n    return 0;\n}\n"
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = (os.path.join(d, n) for n in ("game", "mod", "bak", "user"))
            src = os.path.join(game, *skypatch.SHADER.split("/"))
            os.makedirs(os.path.dirname(src))
            with open(src, "w") as fh:
                fh.write(skypatch.patched(SHADER))          # (the camera volume patched already: an upgrade)
            with open(os.path.join(game, *skypatch.MAIN.split("/")), "w") as fh:
                fh.write("x\n")
            sky = os.path.join(game, *skypatch.SKY.split("/"))
            with open(sky, "w") as fh:
                fh.write(sky_src)
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            with open(sky) as fh:
                text = fh.read()
            self.assertIn(skypatch.SKY_NEW, text)
            self.assertNotIn(skypatch.SKY_OLD, text)
            self.assertTrue(any(n.startswith("skyLutSkyP.") for n in os.listdir(bak)))
            self.assertEqual(skypatch.apply(game, mod, bak, user), "current")
            self.assertEqual(skypatch.restore(game, mod, user), "restored")
            with open(sky) as fh:
                self.assertEqual(fh.read(), sky_src)


class PatchTest(unittest.TestCase):
    def test_only_the_camera_volume_returns(self):
        out = skypatch.patched(SHADER)
        self.assertEqual(out.count(skypatch.MARK), 2)
        self.assertIn("float4 Other() { return float4(0.0, 0.0, 0.0, 1.0); }", out)
        self.assertIn("float4 After() { return float4(0.0, 0.0, 0.0, 1.0); }", out)
        self.assertIn("return float4(ss.L, 1.0 - Transmittance);", out)

    def test_unknown_code_left_alone(self):
        self.assertIsNone(skypatch.patched(SHADER.replace("RenderCameraVolumePS", "SomethingElse")))
        one = SHADER.replace("\t\t\treturn float4(0.0, 0.0, 0.0, 1.0);\n\t\t}\n\t\tif", "\t\t}\n\t\tif", 1)
        self.assertIsNone(skypatch.patched(one))

    def test_game_file_patched_in_place_backed_up_and_restored(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak = os.path.join(d, "game"), os.path.join(d, "mod"), os.path.join(d, "bak")
            src = os.path.join(game, *skypatch.SHADER.split("/"))
            os.makedirs(os.path.dirname(src))
            with open(src, "w") as fh:
                fh.write(SHADER)
            main = os.path.join(game, *skypatch.MAIN.split("/"))
            with open(main, "w") as fh:
                fh.write('#include "RenderSkyRayMarching.h.hlsl"\n')
            old_copy = os.path.join(mod, *skypatch.SHADER.split("/"))      # (an earlier version's mod copy)
            os.makedirs(os.path.dirname(old_copy))
            with open(old_copy, "w") as fh:
                fh.write("x")
            self.assertEqual(skypatch.apply(game, mod, bak), "patched")
            self.assertFalse(os.path.exists(old_copy))
            with open(src) as fh:
                self.assertEqual(fh.read().count(skypatch.MARK), 2)
            self.assertEqual(len(os.listdir(bak)), 1)
            with open(os.path.join(bak, os.listdir(bak)[0])) as fh:
                self.assertEqual(fh.read(), SHADER)
            self.assertTrue(os.path.isfile(os.path.join(mod, *skypatch.FLAG.split("/"))))
            with open(main) as fh:
                self.assertTrue(fh.read().startswith(skypatch.MAIN_MARK))
            self.assertEqual(skypatch.apply(game, mod, bak), "current")
            self.assertEqual(skypatch.restore(game, mod), "restored")
            with open(main) as fh:
                self.assertEqual(fh.read(), '#include "RenderSkyRayMarching.h.hlsl"\n')
            with open(src) as fh:
                self.assertEqual(fh.read(), SHADER)
            self.assertFalse(os.path.exists(os.path.join(mod, *skypatch.FLAG.split("/"))))
            self.assertEqual(skypatch.restore(game, mod), "original")

    def test_unknown_game_code_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak = os.path.join(d, "game"), os.path.join(d, "mod"), os.path.join(d, "bak")
            src = os.path.join(game, *skypatch.SHADER.split("/"))
            os.makedirs(os.path.dirname(src))
            with open(src, "w") as fh:
                fh.write("// a newer game: other code\n")
            self.assertEqual(skypatch.apply(game, mod, bak), "skipped")
            with open(src) as fh:
                self.assertEqual(fh.read(), "// a newer game: other code\n")
            self.assertEqual(skypatch.apply(None, mod, bak), "skipped")

    def test_generated_file_is_not_part_of_the_mods_hash(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.lua"), "w") as fh:
                fh.write("x")
            before = install.tree_hash(d)
            p = os.path.join(d, *skypatch.FLAG.split("/"))
            os.makedirs(os.path.dirname(p))
            with open(p, "w") as fh:
                fh.write("patched")
            self.assertEqual(install.tree_hash(d), before)
            self.assertIn(skypatch.FLAG, install.GENERATED)


class CacheRotationTest(unittest.TestCase):
    def test_all_cache_shapes_rotate_and_replace_the_previous_backup(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = _tree(d)[:4]
            shaders = os.path.join(user, "temp", "shaders")
            os.makedirs(os.path.join(shaders, "procedural"))
            names = ("shaders.vk.db", "pipelinecache.vk.db", "shaders.dx11.db", "pipelinecache.dx11.db",
                     "d3d11_shaders.db")
            for name in names:
                with open(os.path.join(shaders, name), "w") as fh:
                    fh.write("warm")
            with open(os.path.join(shaders, "procedural", "blob"), "w") as fh:
                fh.write("warm")
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            for name in names:
                self.assertFalse(os.path.exists(os.path.join(shaders, name)))
                with open(os.path.join(shaders, name + ".bnge-old")) as fh:
                    self.assertEqual(fh.read(), "warm")
            old_dir = os.path.join(shaders, "procedural.bnge-old")
            self.assertTrue(os.path.isdir(old_dir))
            with open(os.path.join(old_dir, "blob")) as fh:
                self.assertEqual(fh.read(), "warm")
            self.assertFalse(os.path.exists(os.path.join(shaders, "procedural")))

            # a second change rotates again: the previous .bnge-old is replaced, never nested
            for name in names:
                with open(os.path.join(shaders, name), "w") as fh:
                    fh.write("new")
            os.makedirs(os.path.join(shaders, "procedural"))
            with open(os.path.join(shaders, "procedural", "blob2"), "w") as fh:
                fh.write("new")
            main = os.path.join(game, *skypatch.MAIN.split("/"))
            with open(main, "w") as fh:                 # an upgrade dropped the marker again
                fh.write("x\n")
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            for name in names:
                with open(os.path.join(shaders, name + ".bnge-old")) as fh:
                    self.assertEqual(fh.read(), "new")
                self.assertFalse(os.path.exists(os.path.join(shaders, name + ".bnge-old.bnge-old")))
            with open(os.path.join(old_dir, "blob2")) as fh:
                self.assertEqual(fh.read(), "new")
            self.assertFalse(os.path.exists(os.path.join(old_dir, "blob")))
            # no nested backups anywhere under user_dir (the directory fallback used to move into its own backup)
            for root, dirs, files in os.walk(user):
                for name in dirs + files:
                    self.assertLessEqual(name.count("bnge-old"), 1, name)
                rel = os.path.relpath(root, user).replace(os.sep, "/")
                self.assertNotIn("procedural.bnge-old/procedural", rel)

    def test_directory_rotation_replaces_a_stale_file_backup(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = _tree(d)
            shaders = os.path.join(user, "temp", "shaders")
            os.makedirs(os.path.join(shaders, "procedural"))
            with open(os.path.join(shaders, "procedural", "blob"), "w") as fh:
                fh.write("new")
            with open(os.path.join(shaders, "procedural.bnge-old"), "w") as fh:   # a stale file in the dir's slot
                fh.write("stale")
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            old_dir = os.path.join(shaders, "procedural.bnge-old")
            self.assertTrue(os.path.isdir(old_dir))
            self.assertFalse(os.path.isdir(os.path.join(old_dir, "procedural")))
            with open(os.path.join(old_dir, "blob")) as fh:
                self.assertEqual(fh.read(), "new")

    def test_upgrade_rewrites_the_marker_and_rotates_the_cache(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = (os.path.join(d, n) for n in ("game", "mod", "bak", "user"))
            src = os.path.join(game, *skypatch.SHADER.split("/"))
            os.makedirs(os.path.dirname(src))
            with open(src, "w") as fh:
                fh.write(skypatch.patched(SHADER))       # the sky patch survived the game update
            main = os.path.join(game, *skypatch.MAIN.split("/"))
            with open(main, "w") as fh:
                fh.write("x\n")                          # but the game's own marker file was replaced
            db = os.path.join(user, "temp", "shaders", "shaders.vk.db")
            os.makedirs(os.path.dirname(db))
            with open(db, "w") as fh:
                fh.write("warm")
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            self.assertFalse(os.path.exists(db))
            with open(db + ".bnge-old") as fh:
                self.assertEqual(fh.read(), "warm")
            with open(main) as fh:
                self.assertTrue(fh.read().startswith(skypatch.MAIN_MARK))
            self.assertEqual(skypatch.apply(game, mod, bak, user), "current")


class MarkMainTest(unittest.TestCase):
    def test_three_way_status(self):
        with tempfile.TemporaryDirectory() as d:
            main = os.path.join(d, *skypatch.MAIN.split("/"))
            self.assertEqual(skypatch._mark_main(d, True), "failed")     # missing file, no exception
            os.makedirs(os.path.dirname(main))
            with open(main, "w") as fh:
                fh.write('#include "RenderSkyRayMarching.h.hlsl"\n')
            self.assertEqual(skypatch._mark_main(d, True), "patched")
            with open(main) as fh:
                first = fh.read()
            self.assertTrue(first.startswith(skypatch.MAIN_MARK))
            self.assertEqual(skypatch._mark_main(d, True), "done")
            with open(main) as fh:
                self.assertEqual(fh.read(), first)
            self.assertEqual(skypatch._mark_main(d, False), "patched")
            with open(main) as fh:
                self.assertEqual(fh.read(), '#include "RenderSkyRayMarching.h.hlsl"\n')
            self.assertEqual(skypatch._mark_main(d, False), "done")


class InteriorPatchTest(unittest.TestCase):
    def test_patch_inserts_both_blocks_once_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = _tree(d)
            interior = os.path.join(game, *skypatch.INTERIOR.split("/"))
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            with open(interior) as fh:
                once = fh.read()
            for begin, end in ((skypatch.INTERIOR_BEGIN_HELPERS, skypatch.INTERIOR_END_HELPERS),
                               (skypatch.INTERIOR_BEGIN_CALL, skypatch.INTERIOR_END_CALL)):
                self.assertEqual(once.count(begin), 1)
                self.assertEqual(once.count(end), 1)
                self.assertLess(once.index(begin), once.index(end))
            self.assertEqual(once.count(skypatch.INTERIOR_ANCHOR_HELPERS), 1)
            self.assertEqual(once.count(skypatch.INTERIOR_ANCHOR_CALL), 1)
            self.assertIn("void bneInteriorApply(inout Material material, VtxOut vtx)", once)
            self.assertIn("isfinite", once)
            self.assertNotIn("pow(", once)
            flag = os.path.join(mod, *skypatch.INTERIOR_FLAG.split("/"))
            with open(flag) as fh:
                self.assertEqual(fh.read(), skypatch.INTERIOR_FLAG_TEXT)
            self.assertTrue(any(n.startswith("defaultMat.") for n in os.listdir(bak)))
            self.assertEqual(skypatch.apply(game, mod, bak, user), "current")
            with open(interior) as fh:
                self.assertEqual(fh.read(), once)       # byte-identical on the second apply

    def test_restore_is_byte_identical_and_removes_the_flag(self):
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = _tree(d)
            interior = os.path.join(game, *skypatch.INTERIOR.split("/"))
            flag = os.path.join(mod, *skypatch.INTERIOR_FLAG.split("/"))
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")
            self.assertTrue(os.path.isfile(flag))
            self.assertEqual(skypatch.restore(game, mod, user), "restored")
            with open(interior, "rb") as fh:
                self.assertEqual(fh.read(), INTERIOR_SHADER.encode())
            self.assertFalse(os.path.exists(flag))

    def test_unknown_version_is_skipped_without_a_flag(self):
        unknown = INTERIOR_SHADER.replace("    material.clearCoat2ndNormalWS = material.normalsWS;",
                                          "    // a newer game: no clearCoat2ndNormalWS line\n")
        with tempfile.TemporaryDirectory() as d:
            game, mod, bak, user = _tree(d, unknown)
            self.assertEqual(skypatch.apply(game, mod, bak, user), "patched")   # the sky still patches
            self.assertEqual(skypatch._interior_file(game, bak, mod, True), "skipped")
            self.assertFalse(os.path.exists(os.path.join(mod, *skypatch.INTERIOR_FLAG.split("/"))))
            with open(os.path.join(game, *skypatch.INTERIOR.split("/"))) as fh:
                self.assertEqual(fh.read(), unknown)

    def test_interior_flag_is_not_part_of_the_mods_hash(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.lua"), "w") as fh:
                fh.write("x")
            before = install.tree_hash(d)
            p = os.path.join(d, *skypatch.INTERIOR_FLAG.split("/"))
            os.makedirs(os.path.dirname(p))
            with open(p, "w") as fh:
                fh.write("patched")
            self.assertEqual(install.tree_hash(d), before)
            self.assertIn(skypatch.INTERIOR_FLAG, install.GENERATED)


class InteriorHashTest(unittest.TestCase):
    def test_hash_is_pane_stable_and_has_no_camera_term(self):
        h = skypatch.INTERIOR_HELPERS
        seed = h[h.index("    uint va ="):h.index("    const float hash01")]
        # the room identity must not change across a pane or from frame to frame: no camera-relative term
        for term in ("wsPos0", "eyePosWorld", "length(", "V_t", "posWs"):
            self.assertNotIn(term, seed)
        # the same pane tag always selects the same tile, and a different packed byte selects another one
        self.assertEqual(_room_tile(53, 274, 0x41, -10), _room_tile(53, 274, 0x41, -10))
        self.assertNotEqual(_room_tile(53, 274, 0x41, -10), _room_tile(53, 274, 0x81, -10))

    def test_subtype_unpacking_selects_the_row_and_stays_in_the_sheet(self):
        for va in range(256):
            sub = (va >> 5) & 7
            # our four materials pack a subtype matching the sentinel; row 0/2 residential, 4/6 commercial
            sentinel = -20 if sub >= 4 else -10
            for cx in (0, 1, 53, 511):
                for cy in (0, 2, 274, 1023):
                    tile = _room_tile(cx, cy, va, sentinel)
                    self.assertTrue(0 <= tile <= 7, (va, cx, cy, tile))
                    self.assertEqual(tile >> 2, (sub & 4) >> 2, (va, cx, cy, tile))
        # the named cases: 0/2 residential family -> row 0, 4/6 commercial family -> row 1
        for sub in (0, 2, 4, 6):
            va = (sub << 5) | 7
            tile = _room_tile(53, 274, va, -20 if sub >= 4 else -10)
            self.assertEqual(tile >> 2, 1 if sub >= 4 else 0)
        # the material sentinel is authoritative even if a stray vertex byte disagrees
        self.assertEqual(_room_tile(53, 274, (4 << 5) | 7, -10) >> 2, 0)
        self.assertEqual(_room_tile(53, 274, (0 << 5) | 7, -20) >> 2, 1)

    def test_unpack_and_pane_tag_formula_present_in_the_shader(self):
        h = skypatch.INTERIOR_HELPERS
        self.assertIn("(va >> 5) & 0x07u", h)
        self.assertIn("va & 0x1Fu", h)
        self.assertIn("const uint2 cell = (uint2)floor(vtx.texCoords.xy * 1024.0);", h)
        code = "\n".join(line.split("//")[0] for line in h.splitlines())
        self.assertNotIn("cellCount", code)     # no hardcoded bay count in the code can straddle a pane
        self.assertIn("const float2 atlasUV = (tileXY + saturate(wallUV)) / float2(4, 2);", h)


if __name__ == "__main__":
    unittest.main()
