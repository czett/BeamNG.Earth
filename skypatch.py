"""The sky's distance haze from above the atmosphere (the 3D map from orbit; the user, 2026-11-07: "fix the rendering
so i can zoom out as far as the apple map screenshots").

BeamNG.drive's sky (shaders/common/sky/RenderSkyRayMarching.h.hlsl, RenderCameraVolumePS: the camera volume, the
aerial perspective objects are hazed with) returns float4(0, 0, 0, 1) for a camera above the top of the atmosphere
along every ray that has not reached the atmosphere yet. Its alpha is the fog amount (skyFog.h.hlsl: transmittance =
1 - alpha), so every object seen from space was multiplied by 0: black (sky-high-altitude-facts: "camera at/above the
shell top draws objects BLACK"). No air on the way is no haze: float4(0, 0, 0, 0). Seen in game 2026-11-07: from
245 mi up with the normal 100 km atmosphere, black before, the ground lit after.

The game reads its sky shaders from its own folder, not through mods (a patched copy in our mod changed nothing), so
the launcher patches the game's file in place: the original kept first (backup_dir, by its hash), only the exact two
lines changed, nothing done to code we do not know (a game update's own file is patched again at the next start, or
left alone if it changed). restore() puts the original back. A flag file in our mod tells horizon.lua that the
atmosphere needs no raising any more.
"""
import glob
import hashlib
import os
import shutil

SHADER = "shaders/common/sky/RenderSkyRayMarching.h.hlsl"
FLAG = "lua/ge/extensions/beamngEarth/skypatch_flag.lua"     # (the mod's horizon.lua: the shell stays as it is)
FLAG_TEXT = "-- written by the launcher's skypatch.py: the game's sky shader is patched\nreturn true\n"
FUNC = "float4 RenderCameraVolumePS(GeometryOutput Input)"
OLD = "return float4(0.0, 0.0, 0.0, 1.0);"
NEW = "return float4(0.0, 0.0, 0.0, 0.0); // BeamNG.Earth skypatch.py: no air on the way, no haze (alpha = fog)"
MARK = "BeamNG.Earth skypatch.py"
# the compute shader that includes it gets a marker line: the game's compiled-shader cache (temp/shaders/shaders.vk.db)
# is keyed by that file's own text, and with it unchanged the old build of the include was used (black again on a
# clean start, 2026-11-07)
MAIN = "shaders/common/sky/skyCameraVolume.hlsl"
MAIN_MARK = "// BeamNG.Earth skypatch.py: its include RenderSkyRayMarching.h.hlsl is patched (no haze from above the air)\n"
# copies an earlier version of this put in our mod (the game never read them): removed
OLD_MOD_FILES = (SHADER, "shaders/common/sky/skyCameraVolume.hlsl")

# The interior mapping (phase 3): a building's window panes show a room behind the glass instead of a flat facade.
# It edits the game's own defaultMat.hlsl in place, the same way the sky patch edits its shaders. Two marker pairs:
# one at file scope for the helper, one at the call site in mainP (both inserted immediately before their anchor so
# a byte-exact strip restores the game's file). The helper runs only for our four facade materials; every other
# material returns before its first texture read.
INTERIOR = "shaders/common/material/shadergen/defaultMat.hlsl"
INTERIOR_FLAG = "lua/ge/extensions/beamngEarth/interiorpatch_flag.lua"
INTERIOR_FLAG_TEXT = ("-- written by the launcher's skypatch.py: the game's material shader carries the "
                      "BeamNG.Earth interior mapping (interior_v1)\nreturn true\n")
INTERIOR_ANCHOR_HELPERS = "MaterialLayer processLayers(VtxOut vtx, bool isFrontFacing) {"
INTERIOR_ANCHOR_CALL = "    material.clearCoat2ndNormalWS = material.normalsWS;"
INTERIOR_BEGIN_HELPERS = "// BEGIN BeamNG.Earth interior_v1 helpers\n"
INTERIOR_END_HELPERS = "// END BeamNG.Earth interior_v1 helpers\n"
INTERIOR_BEGIN_CALL = "// BEGIN BeamNG.Earth interior_v1\n"
INTERIOR_END_CALL = "// END BeamNG.Earth interior_v1\n"

# HLSL, file scope. Every identifier here is one the real shader already uses: getMaterialLayerData, getMaterialTexIdx,
# getTexCoord, sampleMaterialTex, getTangentToWorldNormalMatrix, eyePosWorld, defaultSampler2D, the MATERIAL_TEXTURE_*
# and MATERIAL_LAYER_FLAG_* defines. Note the game has no MATERIAL_TEXTURE_DETAIL_IDX / ld.detailTexIdx: its detail
# stage is MATERIAL_TEXTURE_BASECOLOR_DETAIL_IDX with ld.baseColorDetailTexIdx and MATERIAL_LAYER_FLAG_detailMapUV1,
# which is what the room atlas goes through. There is no time-of-day uniform reachable from this shader either, so
# the night glow is a documented placeholder (see the TODO in the helper).
INTERIOR_HELPERS = (
    INTERIOR_BEGIN_HELPERS +
    "// BeamNG.Earth interior_v1: a window's panes show a room behind the glass. Only the four facades whose\n"
    "// Stage-0 detailScale.x carries the sentinel run this; everyone else returns before the first texture read.\n"
    "void bneInteriorApply(inout Material material, VtxOut vtx)\n"
    "{\n"
    "    const MaterialLayerUniforms ld = getMaterialLayerData(0);\n"
    "    const uint layerFlags = ld.flags;\n"
    "\n"
    "    // Wave-coherent sentinel, first line of the work: -10 residential, -20 commercial shopfront, -30\n"
    "    // office/lobby, all below -0.5. detailScale.y is the room depth / width ratio: 0.9 / 1.8 / 1.2.\n"
    "    [branch] if (ld.detailScale.x > -0.5) { return; }\n"
    "    const float subtype = ld.detailScale.x;\n"
    "    const float depth = ld.detailScale.y;\n"
    "    [branch] if (!isfinite(depth) || depth <= 1e-5) { return; }\n"
    "\n"
    "    // Pane mask: re-sample the Stage-0 opacity map with the game's own sampling pattern. Masonry and mullions\n"
    "    // (mask < 0.5) keep 100% of their existing shading; only glass sees the room. Default mask 1 without a map.\n"
    "    half mask = 1;\n"
    "    [branch] if (ld.usedTextures & BIT(MATERIAL_TEXTURE_OPACITY_IDX)) {\n"
    "        const uint texIdx = getMaterialTexIdx(0, MATERIAL_TEXTURE_OPACITY_IDX, ld.opacityTexIdx);\n"
    "        const float2 uv = getTexCoord(layerFlags, MATERIAL_LAYER_FLAG_opacityMapUV1, vtx.texCoords);\n"
    "        mask = (half)sampleMaterialTex(texIdx, defaultSampler2D, uv).x;\n"
    "    }\n"
    "    // mainP already wrote material.opacity = layer.opacity, which the stock opacity stage made 0 wherever\n"
    "    // the mask is 0. The mask is only a selector here: restore the opaque value so the masonry never carries\n"
    "    // a 0 coverage into a later pass (hit by any alpha-tested or blended permutation of this shader).\n"
    "    material.opacity = 1.0;\n"
    "    [branch] if (mask < 0.5) { return; }\n"
    "\n"
    "    // Camera-relative fragment position. The game emits posWs only in the permutations that need it (the\n"
    "    // G-buffer pass our facades draw in); without one there is no world position and no parallax, so the\n"
    "    // permutation degrades to the game's own shading. V_ws points from the fragment toward the viewer.\n"
    "    float3 wsPos0 = 0;\n"
    "    #if defined(MFT_NeedOutput_PosWs) || defined(MFT_MaterialBakeOutput)\n"
    "        wsPos0 = vtx.posWs - eyePosWorld;\n"
    "    #else\n"
    "        return;\n"
    "    #endif\n"
    "    const float wsLen2 = dot(wsPos0, wsPos0);\n"
    "    [branch] if (!all(isfinite(wsPos0)) || wsLen2 < 1e-10) { return; }\n"
    "    const float3 V_ws = -wsPos0 * rsqrt(wsLen2);\n"
    "\n"
    "    // Tangent frame: the same matrix mainP uses for the normal. The ray starts at the camera (relative to the\n"
    "    // fragment) and runs along V_t into the pane, so the parallax follows the camera by construction.\n"
    "    const float3x3 t2w = getTangentToWorldNormalMatrix(vtx.normalWsVis.xyz, vtx.tangentWsSign);\n"
    "    const float3x3 w2t = transpose(t2w);\n"
    "    const float3 vtRaw = mul(w2t, V_ws);\n"
    "    const float vtLen2 = dot(vtRaw, vtRaw);\n"
    "    [branch] if (!all(isfinite(vtRaw)) || vtLen2 < 1e-10) { return; }\n"
    "    const float3 V_t = vtRaw * rsqrt(vtLen2);\n"
    "\n"
    "    // UV0 is a pane tag, not a bay coordinate: every pane mesh uses one constant UV rect (WIN_UV in\n"
    "    // buildings.py). The old 2x4 / 5x4 bay split is gone: wall quads use 3, 4 or 5 bays (BAND_TALL, BAND_PANEL,\n"
    "    // BAND_SASH, BAND_BRICK), and a hardcoded split would put room seams across a single window. Invariant: the\n"
    "    // mask admits only pane pixels; pane UV0 is constant, so no bay-count split can straddle a cell. The 1024\n"
    "    // scale is the atlas' texel grid and turns the tag into an exact integer pane identity.\n"
    "    const uint2 cell = (uint2)floor(vtx.texCoords.xy * 1024.0);\n"
    "\n"
    "    // Deterministic room identity from pane-stable inputs only: the UV0 cell and the Phase 2B vertex byte.\n"
    "    // vcol.a holds (interior_subtype_3bit << 5) | bld_seed_5bit. Never hash a camera-relative position here: it\n"
    "    // changes across a pane and every frame, which would make a patchwork of rooms with temporal static.\n"
    "    uint va = (uint)(vtx.color.a * 255.0 + 0.5);\n"
    "    uint sub = (va >> 5) & 0x07u;      // packed interior subtype 0..7\n"
    "    uint seed = va & 0x1Fu;            // packed building seed 1..31\n"
    "    // sub's family bit picks the atlas row (0..3 residential / office, 4..7 commercial). The material sentinel\n"
    "    // is authoritative: -20 is the only commercial material, so it forces row 1; -10 / -30 force row 0 even if\n"
    "    // a stray vertex byte disagrees. sub, seed and the cell refine the column inside that row, so no tile can\n"
    "    // leave the 4 x 2 sheet.\n"
    "    const uint subRow = (sub & 4u) >> 2;\n"
    "    const uint row = (subtype == -20) ? 1u : ((subtype == -10 || subtype == -30) ? 0u : subRow);\n"
    "    uint h = (uint)cell.x * 73856093u ^ (uint)cell.y * 19349663u ^ seed * 83492791u ^ sub * 2246822519u;\n"
    "    h ^= h >> 13;\n"
    "    h *= 1274126177u;\n"
    "    h ^= h >> 16;\n"
    "    const float hash01 = (h & 1023) / 1023.0;    // curtain jitter / glass tint, stable per pane\n"
    "\n"
    "    // Room box in tangent space, Lengyel's slab test written out (no loops, no texture reads):\n"
    "    // [0,1] x [0,1] x [0,depth], the pane is the z = 0 face and the back wall is z = depth. The ray starts at\n"
    "    // the pane centre and runs along V_t, which varies with the interpolated view vector across the pane, so\n"
    "    // the exit wall and the atlas sample move with the viewer (the parallax) while the tile stays fixed. The\n"
    "    // entry face is the pane itself: tNear is 0 and far from the image, so it must not be used for the sample.\n"
    "    // Near-zero directions are clamped to 1e-5 with their sign before the reciprocal.\n"
    "    const float3 bmin = float3(0.0, 0.0, 0.0);\n"
    "    const float3 bmax = float3(1.0, 1.0, depth);\n"
    "    const float3 rayOrigin = float3(0.5, 0.5, 0.0);\n"
    "    const float3 invDir = 1.0 / float3(\n"
    "        abs(V_t.x) < 1e-5 ? (V_t.x < 0 ? -1e-5 : 1e-5) : V_t.x,\n"
    "        abs(V_t.y) < 1e-5 ? (V_t.y < 0 ? -1e-5 : 1e-5) : V_t.y,\n"
    "        abs(V_t.z) < 1e-5 ? (V_t.z < 0 ? -1e-5 : 1e-5) : V_t.z);\n"
    "    const float3 tA = (bmin - rayOrigin) * invDir;\n"
    "    const float3 tB = (bmax - rayOrigin) * invDir;\n"
    "    const float3 tNear3 = min(tA, tB);\n"
    "    const float3 tFar3 = max(tA, tB);\n"
    "    const float tNear = max(0.0, max(tNear3.x, max(tNear3.y, tNear3.z)));\n"
    "    const float tFar = min(tFar3.x, min(tFar3.y, tFar3.z));\n"
    "    [branch] if (!isfinite(tNear) || !isfinite(tFar) || tFar <= tNear) { return; }\n"
    "    const float3 hit = clamp(rayOrigin + V_t * tFar, bmin, bmax);   // the exit wall: the room image\n"
    "\n"
    "    // Which wall did the ray leave through? Back wall -> (x, y), x side -> (z/depth, y), y side ->\n"
    "    // (x, z/depth): the remaining in-plane pair keeps the image continuous around the room. wallUV varies\n"
    "    // per fragment even though pane UV0 and the tile do not.\n"
    "    const bool backWall = (tFar3.z <= tFar3.x) && (tFar3.z <= tFar3.y);\n"
    "    const float2 wallUV = backWall ? hit.xy\n"
    "                        : (tFar3.x <= tFar3.y ? float2(hit.z / depth, hit.y)\n"
    "                                              : float2(hit.x, hit.z / depth));\n"
    "\n"
    "    // Mid-depth divide: curtains / blinds sit near the pane in a residence, shopfront shelves, aisles and\n"
    "    // counters sit deeper (hash-jittered). The exit wall's z is below zMid for a grazing side-wall hit and\n"
    "    // ~depth for a back-wall hit, so both halves are reachable: the near half is the fore-plane, the far half\n"
    "    // is the room behind it. Comparing the entry hit (always z = 0) would have made fore always true.\n"
    "    const float zMid = (subtype == -20) ? lerp(0.38, 0.55, hash01) * depth : 0.14 * depth;\n"
    "    const bool fore = hit.z < zMid;\n"
    "\n"
    "    // Room atlas through the layer's detail stage (the game's basecolor detail map): the wall hit selects a\n"
    "    // texel inside one of 8 tiles, 4 columns x 2 rows. Pane UV0 is constant, so frac(uv * cellCount) would have\n"
    "    // sampled a single texel per pane; the analytic wall hit above is the room image. Without a detail map the\n"
    "    // room stays a neutral warm wall.\n"
    "    float3 roomColour = float3(0.82, 0.76, 0.66);\n"
    "    [branch] if (ld.usedTextures & BIT(MATERIAL_TEXTURE_BASECOLOR_DETAIL_IDX)) {\n"
    "        // 4 x 2 tiles: & 7u keeps 0..7 even if a stray sentinel/byte combination tried to leave the sheet\n"
    "        const uint tile = ((h & 3u) | (row << 2)) & 7u;\n"
    "        const float2 tileXY = float2(tile % 4, tile >> 2);\n"
    "        const float2 atlasUV = (tileXY + saturate(wallUV)) / float2(4, 2);\n"
    "        const uint texIdx = getMaterialTexIdx(0, MATERIAL_TEXTURE_BASECOLOR_DETAIL_IDX, ld.baseColorDetailTexIdx);\n"
    "        const float2 uv = getTexCoord(layerFlags, MATERIAL_LAYER_FLAG_detailMapUV1, atlasUV.xyxy);\n"
    "        roomColour = (float3)sampleMaterialTex(texIdx, defaultSampler2D, uv).rgb;\n"
    "    }\n"
    "    [branch] if (!all(isfinite(roomColour))) { return; }\n"
    "    #if defined(MFT_MaterialBakeOutput)\n"
    "        // Diagnostic bake: show the room colour directly, no glass. Cheap and never taken in the final render.\n"
    "        material.baseColor = (half3)roomColour;\n"
    "        return;\n"
    "    #endif\n"
    "    roomColour *= fore ? 1.0 : 0.72;\n"
    "    const float roomLuminance = dot(roomColour, float3(0.2126, 0.7152, 0.0722));\n"
    "\n"
    "    // Daytime dielectric glass over the transmitted room depth: head-on the room shows through, at grazing\n"
    "    // angles the pane turns reflective (Fresnel). F0 0.04..0.06 from the hash keeps neighbouring panes distinct.\n"
    "    const float F0 = 0.04 + 0.02 * hash01;\n"
    "    const float nLen2 = dot(vtx.normalWsVis.xyz, vtx.normalWsVis.xyz);\n"
    "    const float3 N_ws = (all(isfinite(vtx.normalWsVis.xyz)) && nLen2 > 1e-10) ? (vtx.normalWsVis.xyz * rsqrt(nLen2)) : V_ws;\n"
    "    const float omCos = 1.0 - saturate(dot(N_ws, V_ws));\n"
    "    const float omCos2 = omCos * omCos;\n"
    "    const float fresnel = F0 + (1.0 - F0) * (omCos2 * omCos2 * omCos);\n"
    "    const float3 glassTint = float3(0.72, 0.82, 0.86);\n"
    "    material.metallic = 0.0;\n"
    "    material.roughness = 0.06;\n"
    "    material.clearCoat = 0.35 + 0.65 * fresnel;\n"
    "    material.clearCoatRoughness = 0.04;\n"
    "    material.baseColor = (half3)lerp(roomColour, glassTint, fresnel);\n"
    "\n"
    "    // Dusk / night glow. TODO(phase3): wire the scene time-of-day when exposed. No time-of-day uniform reaches\n"
    "    // this shader, so nightAmount is a conservative constant gated on detailScale.y rather than a made-up\n"
    "    // global. The Reinhard soft knee rawGlow/(1+0.65*rawGlow) tends to 1/0.65, so the added emissive asymptotes\n"
    "    // at targetNits * 0.01 / 0.65 and cannot clip into a bloom blow-out.\n"
    "    const float nightAmount = saturate((depth - 0.9) * 0.5) * 0.5;\n"
    "    const float targetNits = (subtype == -20) ? 24.0 : (subtype == -30 ? 18.0 : 14.0);\n"
    "    const float rawGlow = roomLuminance * nightAmount;\n"
    "    material.emissive += roomColour * (rawGlow / (1.0 + 0.65 * rawGlow)) * targetNits * 0.01;\n"
    "}\n" +
    INTERIOR_END_HELPERS
)

INTERIOR_CALL = (
    INTERIOR_BEGIN_CALL +
    "    bneInteriorApply(material, vtx);\n" +
    INTERIOR_END_CALL
)


def patched(text):
    """The shader's text with the camera volume's two above-the-atmosphere returns fixed, or None when the function
    or those exact two lines are not there (another game version: left alone)."""
    i = text.find(FUNC)
    if i < 0:
        return None
    j = text.find("\n}", i)                 # (the function's closing brace at the line start)
    if j < 0:
        return None
    body = text[i:j]
    if body.count(OLD) != 2:
        return None
    return text[:i] + body.replace(OLD, NEW) + text[j:]


def unpatched(text):
    """The original text of a patched shader (the two lines back), or None when text is not ours."""
    return text.replace(NEW, OLD) if text.count(NEW) == 2 else None


def _write(path, text):
    tmp = path + ".bnge-tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _flag(mod_dir, on, flag=FLAG, text=FLAG_TEXT):
    """Our mod's flag file on / off (never in the way: a failure leaves it as it is). The sky and the interior
    patch each have their own flag, both listed in install.GENERATED so neither changes the mod's hash."""
    flag = os.path.join(mod_dir, *flag.split("/"))
    try:
        if on:
            try:
                with open(flag, encoding="utf-8") as fh:
                    if fh.read() == text:
                        return
            except OSError:
                pass
            os.makedirs(os.path.dirname(flag), exist_ok=True)
            with open(flag, "w", encoding="utf-8") as fh:
                fh.write(text)
        elif os.path.isfile(flag):
            os.remove(flag)
    except OSError:
        pass


def _interior_flag(mod_dir, on):
    """The interior flag file on / off (a no-op without a mod folder: restore() is called with one sometimes)."""
    if mod_dir:
        _flag(mod_dir, on, INTERIOR_FLAG, INTERIOR_FLAG_TEXT)


# The sky's own colour (skyLutSkyP.hlsl) took the camera as max(camPos.z, 50 m) straight over the origin: far from
# the origin on our curved world (the 3D map without moving the origin, the user 2026-11-07: "see if we can fix the
# grey rendering without haveing to rebase") the camera is km under z = 0, so the sky was drawn for 50 m over the
# origin, tilted against the ground and grey. Its place on the planet instead (the camera volume and the sky-view LUT
# already use the whole camera position), at least 50 m over the ground sphere: eyePosWorld (the same shader's fog
# uses it), camPos.xy did not move the horizon (seen in game 2026-11-07, 380 km from the origin).
SKY = "shaders/common/sky/skyLutSkyP.hlsl"
SKY_OLD = "const float3 worldPos = float3(0, 0, max(camPos.z, 50) * 1e-3) + float3(0, 0, Atmosphere.BottomRadius);"
SKY_NEW = ("float3 worldPos = eyePosWorld * 1e-3 + float3(0, 0, Atmosphere.BottomRadius); // " + MARK + ": the camera's own "
           "place on the planet\n    worldPos *= max(length(worldPos), Atmosphere.BottomRadius + 0.05) / "
           "max(length(worldPos), 1e-6);")


def _sky_file(game_dir, backup_dir, on):
    """skyLutSkyP.hlsl's camera line patched (on) or back: 'done', 'skipped' (not the code we know) or 'failed'."""
    path = os.path.join(game_dir, *SKY.split("/")) if game_dir else None
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, TypeError, UnicodeDecodeError):
        return "skipped"
    if on:
        if SKY_NEW in text:
            return "done"
        if text.count(SKY_OLD) != 1:
            return "skipped"
        try:
            os.makedirs(backup_dir, exist_ok=True)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
            with open(os.path.join(backup_dir, f"skyLutSkyP.{digest}.hlsl"), "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            _write(path, text.replace(SKY_OLD, SKY_NEW))
        except OSError:
            return "failed"
        return "patched"
    if SKY_NEW not in text:
        return "done"
    try:
        _write(path, text.replace(SKY_NEW, SKY_OLD))
    except OSError:
        return "failed"
    return "patched"


def _strip_block(text, begin, end):
    """Remove an inclusive BEGIN..END span, or leave text as it is when the pair is not there (never raises)."""
    i = text.find(begin)
    if i < 0:
        return text
    j = text.find(end, i + len(begin))
    if j < 0:
        return text
    return text[:i] + text[j + len(end):]


def _interior_file(game_dir, backup_dir, mod_dir, on):
    """defaultMat.hlsl's interior helper and call inserted (on) or stripped (off): 'patched', 'done', 'skipped'
    (no game file or anchors from another game version: no flag) or 'failed' (a write error). Mirrors _sky_file:
    an unreadable or missing file is 'skipped', so an install without this shader keeps its own materials."""
    if not game_dir:
        return "skipped"
    path = os.path.join(game_dir, *INTERIOR.split("/"))
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, TypeError, UnicodeDecodeError):
        _interior_flag(mod_dir, False)
        return "skipped"
    has_helpers = INTERIOR_BEGIN_HELPERS in text
    has_call = INTERIOR_BEGIN_CALL in text
    if on:
        if has_helpers and has_call:
            _interior_flag(mod_dir, True)
            return "done"
        if has_helpers or has_call:
            # an interrupted earlier write: strip the half-applied span and insert both blocks cleanly
            text = _strip_block(_strip_block(text, INTERIOR_BEGIN_HELPERS, INTERIOR_END_HELPERS),
                                INTERIOR_BEGIN_CALL, INTERIOR_END_CALL)
        if text.count(INTERIOR_ANCHOR_HELPERS) != 1 or text.count(INTERIOR_ANCHOR_CALL) != 1:
            _interior_flag(mod_dir, False)
            return "skipped"
        try:
            os.makedirs(backup_dir, exist_ok=True)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
            with open(os.path.join(backup_dir, f"defaultMat.{digest}.hlsl"), "w", encoding="utf-8",
                      newline="") as fh:
                fh.write(text)
            new = text.replace(INTERIOR_ANCHOR_HELPERS, INTERIOR_HELPERS + INTERIOR_ANCHOR_HELPERS, 1)
            new = new.replace(INTERIOR_ANCHOR_CALL, INTERIOR_CALL + INTERIOR_ANCHOR_CALL, 1)
            _write(path, new)
        except OSError:
            _interior_flag(mod_dir, False)
            return "failed"
        _interior_flag(mod_dir, True)
        return "patched"
    if not has_helpers and not has_call:
        _interior_flag(mod_dir, False)
        return "done"
    new = _strip_block(_strip_block(text, INTERIOR_BEGIN_HELPERS, INTERIOR_END_HELPERS),
                       INTERIOR_BEGIN_CALL, INTERIOR_END_CALL)
    try:
        _write(path, new)
    except OSError:
        return "failed"
    _interior_flag(mod_dir, False)
    return "patched"


# Both graphics APIs keep a shader database, DX11 spills a few d3d11_* siblings, and the procedural cache is a
# directory. Each is rotated to *.bnge-old (the previous such copy replaced), never deleted outright.
CACHE_FILES = (
    "temp/shaders/shaders.vk.db",
    "temp/shaders/pipelinecache.vk.db",
    "temp/shaders/shaders.dx11.db",
    "temp/shaders/pipelinecache.dx11.db",
    "temp/shaders/d3d11*",
    "temp/shaders/procedural",
)


def refresh_cache(user_dir):
    """The game's compiled shaders set aside (renamed *.bnge-old, the previous such copy replaced), so it builds them
    again from the patched files: its cache kept the old sky (black from above the air until it was moved, 2026-11-07)
    and the old materials. Vulkan and DX11 each have a database, d3d11_* may be several files, and the procedural
    cache is a directory. The game's next start takes longer once."""
    if not user_dir:
        return
    for rel in CACHE_FILES:
        pattern = os.path.join(user_dir, *rel.split("/"))
        # a glob must not pick up the *.bnge-old we wrote on an earlier rotation, or it would nest them
        paths = sorted(p for p in glob.glob(pattern) if not p.endswith(".bnge-old")) \
            if any(c in rel for c in "*?[") else [pattern]
        for p in paths:
            old = p + ".bnge-old"
            if os.path.isdir(p):
                try:
                    # remove the previous backup for real: with ignore_errors a leftover .bnge-old would make
                    # shutil.move drop this directory INSIDE it (procedural.bnge-old/procedural)
                    if os.path.isdir(old) and not os.path.islink(old):
                        shutil.rmtree(old)
                    elif os.path.lexists(old):
                        os.remove(old)
                    if not os.path.lexists(old):        # never move into an existing target: that nests
                        try:
                            os.replace(p, old)
                        except OSError:
                            shutil.move(p, old)
                except OSError:
                    pass                                # a stale backup we cannot remove: skip, do not nest
            elif os.path.isfile(p):
                try:
                    os.replace(p, old)
                except OSError:
                    pass


def apply(game_dir, mod_dir, backup_dir, user_dir=None):
    """Patch the game's shaders in place (their originals kept in backup_dir) and set our mod's flags: 'patched'
    (something changed), 'current' (patched already), 'skipped' (no game folder or file, or code we do not know:
    the flags removed) or 'failed' (the game's folder not writable: the flags removed). A game update replaces the
    compute shader and drops its marker even though the sky include is still patched: re-writing that marker is a
    change and must rotate the caches too, or the game rebuilds nothing and draws black again."""
    for rel in OLD_MOD_FILES:
        p = os.path.join(mod_dir, *rel.split("/"))
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass

    def flags_off():
        _flag(mod_dir, False)
        _interior_flag(mod_dir, False)

    refreshed = False

    def fresh_cache():
        # one rotation is enough per apply(), whichever patch changed a shader that feeds the compiled cache
        nonlocal refreshed
        if not refreshed:
            refresh_cache(user_dir)
            refreshed = True

    src = os.path.join(game_dir, *SHADER.split("/")) if game_dir else None
    try:
        with open(src, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, TypeError, UnicodeDecodeError):
        flags_off()
        return "skipped"

    if unpatched(text) is not None:
        # already patched: an upgrade may still have dropped the marker or added a new sky / material shader
        marker = _mark_main(game_dir, True)
        if marker == "failed":
            flags_off()
            return "failed"
        if marker == "patched":
            fresh_cache()
        sky = _sky_file(game_dir, backup_dir, True)
        if sky == "failed":
            flags_off()
            return "failed"
        if sky == "patched":
            fresh_cache()
        interior = _interior_file(game_dir, backup_dir, mod_dir, True)
        if interior == "failed":
            flags_off()
            return "failed"
        if interior == "patched":
            fresh_cache()
        _flag(mod_dir, True)
        return "patched" if "patched" in (marker, sky, interior) else "current"

    new = patched(text)
    if new is None:
        flags_off()
        return "skipped"
    try:
        os.makedirs(backup_dir, exist_ok=True)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        with open(os.path.join(backup_dir, f"RenderSkyRayMarching.{digest}.hlsl"), "w", encoding="utf-8",
                  newline="") as fh:
            fh.write(text)
        _write(src, new)
    except OSError:
        flags_off()
        return "failed"
    marker = _mark_main(game_dir, True)
    if marker == "failed":
        flags_off()
        return "failed"
    if marker == "patched":
        fresh_cache()
    sky = _sky_file(game_dir, backup_dir, True)
    if sky == "failed":
        flags_off()
        return "failed"
    if sky == "patched":
        fresh_cache()
    interior = _interior_file(game_dir, backup_dir, mod_dir, True)
    if interior == "failed":
        flags_off()
        return "failed"
    if interior == "patched":
        fresh_cache()
    _flag(mod_dir, True)
    return "patched"


def _mark_main(game_dir, on):
    """The marker line on (first line) / off in the game's compute shader: 'patched' (the text actually changed),
    'done' (already in the wanted state) or 'failed' (missing file, or a read/write error)."""
    path = os.path.join(game_dir, *MAIN.split("/"))
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
        has = text.startswith(MAIN_MARK)
        if on and not has:
            _write(path, MAIN_MARK + text)
        elif not on and has:
            _write(path, text[len(MAIN_MARK):])
        else:
            return "done"
    except (OSError, TypeError, UnicodeDecodeError):
        return "failed"
    return "patched"


def restore(game_dir, mod_dir=None, user_dir=None):
    """The game's original shaders back (the two lines undone, the interior blocks stripped) and our flags removed:
    'restored', 'original' (not patched) or 'failed'."""
    if mod_dir:
        _flag(mod_dir, False)
        _interior_flag(mod_dir, False)
    marker = sky = interior = "done"
    if game_dir:
        marker = _mark_main(game_dir, False)
        sky = _sky_file(game_dir, None, False)
        interior = _interior_file(game_dir, None, mod_dir, False)
    src = os.path.join(game_dir, *SHADER.split("/")) if game_dir else None
    try:
        with open(src, encoding="utf-8", newline="") as fh:
            text = fh.read()
        old = unpatched(text)
        if old is None:
            if "failed" in (marker, sky, interior):
                return "failed"
            if "patched" in (marker, sky, interior):
                refresh_cache(user_dir)
                return "restored"
            return "original"
        _write(src, old)
    except (OSError, TypeError, UnicodeDecodeError):
        return "failed"
    if "failed" in (marker, sky, interior):
        return "failed"
    refresh_cache(user_dir)
    return "restored"
