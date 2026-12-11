"""Pooled far-tile material names (matslots.py) and the server's use of them (reclaim_names, reslot)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import earthd  # noqa: E402
import farfield as ff  # noqa: E402
import matslots  # noqa: E402


class PoolTest(unittest.TestCase):
    def test_names_reused_after_release(self):
        p = matslots.MatSlots("ab12")
        a = p.take((1, "0_0_0"))
        self.assertEqual(a, "bngEarthFar_ab12_00000")
        self.assertEqual(p.take((1, "0_0_0")), a)            # the tile keeps its name
        b = p.take((1, "0_1_0"))
        self.assertNotEqual(a, b)
        p.release((1, "0_0_0"))
        self.assertFalse(p.owns((1, "0_0_0"), a))
        self.assertEqual(p.take((2, "0_0_0")), a)            # the freed name goes to the next tile
        self.assertEqual(p.stats(), {"made": 2, "owned": 2, "free": 0, "waiting": 0})

    def test_reclaim_until_target(self):
        p = matslots.MatSlots("ab12")
        cks = [(1, f"0_{i}_0") for i in range(matslots.TARGET + 10)]
        for ck in cks:
            p.take(ck)
        self.assertTrue(p.short())
        n = p.reclaim(iter(cks))
        self.assertEqual(n, matslots.TARGET)
        self.assertFalse(p.short())
        self.assertTrue(p.owns(cks[-1], p.name(len(cks) - 1)))     # beyond the target: kept

    def test_held_slot_waits_for_the_game(self):
        held = {0}
        p = matslots.MatSlots("ab12", held=lambda n: n in held)
        a = p.take((1, "0_0_0"))
        p.release((1, "0_0_0"))                 # the tile let go, a game still draws it
        self.assertNotEqual(p.take((1, "0_1_0")), a)
        held.clear()
        p.unheld(0)
        self.assertEqual(p.take((1, "0_2_0")), a)

    def test_reclaim_skips_held(self):
        held = {1}
        p = matslots.MatSlots("ab12", held=lambda n: n in held)
        cks = [(1, f"0_{i}_0") for i in range(3)]
        for ck in cks:
            p.take(ck)
        self.assertEqual(p.reclaim(cks), 2)
        self.assertTrue(p.owns(cks[1], p.name(1)))

    def test_take_skips_new_hold_and_uses_another_free_slot(self):
        held = set()
        p = matslots.MatSlots("ab12", held=lambda n: n in held)
        a, b = p.take("a"), p.take("b")
        p.release("a")
        p.release("b")
        held.add(p.number(b))              # a hello restored the top free slot's hold
        self.assertEqual(p.take("c"), a)
        self.assertEqual(p.stats(), {"made": 2, "owned": 1, "free": 0, "waiting": 1})
        held.clear()
        p.unheld(p.number(b))
        self.assertEqual(p.take("d"), b)

    def test_restamp_same_length(self):
        data = b"\x01\x16bngEarthFar_ab12_00003\x03rest"
        out = matslots.restamp(data, "bngEarthFar_ab12_00003", "bngEarthFar_ab12_00104")
        self.assertEqual(out, b"\x01\x16bngEarthFar_ab12_00104\x03rest")
        with self.assertRaises(ValueError):
            matslots.restamp(data, "bngEarthFar_ab12_00009", "bngEarthFar_ab12_00104")


class Conn:
    def __init__(self):
        self.slot_holds, self.de_slot_holds, self.sent, self.desired, self.inflight, self.active = {}, {}, {}, {}, {}, 1
        self.far = self                 # (Connection.far's query over these dicts: Server.names_in_use)

    def names_in_use(self, aid):
        return {(aid, k) for k in list(self.sent) + list(self.desired)} | set(self.inflight)

    def abort_stream(self, reason):
        pass


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = earthd.Server(self.tmp.name, self.tmp.name)

    def tearDown(self):
        self.s.tile_pool.shutdown(wait=True)
        self.s.hm_pool.shutdown(wait=True)
        self.tmp.cleanup()

    def add(self, key):
        ck = (1, key)
        name = self.s.matslots.take(ck)
        with open(os.path.join(self.s.out_dir, self.s.tile_name(*ck)), "wb") as fh:
            fh.write(b"head" + name.encode() + b"tail")
        self.s.tiles[ck] = earthd.TileInfo([0, 0, 0], 0.0, None, 0.0, None, 0, 0.0, name,
                                           self.s.texture_name(1, key))
        return ck, name

    def test_idle_tiles_reclaimed_lru_first_and_reslotted(self):
        cks = [self.add(f"0_{i}_0") for i in range(matslots.TARGET + 20)]
        busy = cks[0][0]
        self.s.names_in_use = lambda: {busy}            # a connection still shows the first tile
        self.s.reclaim_names()
        self.assertTrue(self.s.matslots.owns(busy, cks[0][1]))
        self.assertFalse(self.s.matslots.owns(*cks[1]))         # least recently used idle ones first
        self.assertTrue(self.s.matslots.owns(*cks[-1]))
        # sent again: a copy of the shape with a fresh name, under a new file name
        ck, old = cks[1]
        info = self.s.reslot(ck, self.s.tiles[ck])
        self.assertTrue(self.s.matslots.owns(ck, info.material))
        self.assertNotEqual(info.material, old)
        self.assertEqual(info.shape, f"slot_{info.material.rsplit('_', 1)[1]}.cdae")       # its pooled file
        with open(os.path.join(self.s.out_dir, info.shape), "rb") as fh:
            self.assertEqual(fh.read(), b"head" + info.material.encode() + b"tail")
        self.assertIs(self.s.tiles[ck], info)

    def test_reslot_own_name_back_rewrites_its_file(self):
        ck, name = self.add("0_0_0")
        slot = os.path.join(self.s.out_dir, matslots.MatSlots.file(name))
        with open(slot, "wb") as fh:            # another tile had the slot meanwhile
            fh.write(b"other")
        self.s.matslots.release(ck)
        info = self.s.reslot(ck, self.s.tiles[ck])          # the stack hands its own name back
        self.assertEqual(info.material, name)
        with open(slot, "rb") as fh:
            self.assertEqual(fh.read(), b"head" + name.encode() + b"tail")

    def test_renewal_is_shared_and_survives_a_cancelled_waiter(self):
        import asyncio
        import threading
        from types import SimpleNamespace

        ck, original = self.add("0_0_0")
        self.s.matslots.release(ck)
        self.s.matslots.take("another tile")
        info = self.s.tiles[ck]
        anchor, tile = SimpleNamespace(id=ck[0]), SimpleNamespace(key=ck[1])
        self.s.anchors[ck[0]] = anchor          # (a kept anchor: farowner O5 admits no writer for a pruned one)
        write = self.s._write_reslot
        entered, proceed = threading.Event(), threading.Event()
        writers = []

        def held_write(*args):
            writers.append(threading.get_ident())
            entered.set()
            if not proceed.wait(5):
                raise AssertionError("the loop did not release the worker")
            return write(*args)

        self.s._write_reslot = held_write

        async def run():
            first = self.s.renew_slot(ck, info, anchor, tile)
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                first.cancel()
                second = self.s.tile(anchor, tile)
                self.assertIn(ck, self.s.in_use())
                self.assertFalse(second.done())
            finally:
                proceed.set()
            renewed = await second
            self.assertNotEqual(writers, [threading.get_ident()])
            self.assertEqual(len(writers), 1)
            self.assertIs(self.s.tiles[ck], renewed)
            self.assertNotEqual(renewed.material, original)
            self.assertTrue(self.s.matslots.owns(ck, renewed.material))
            self.assertNotIn(ck, self.s.renewing)
            self.assertNotIn(ck, self.s.tile_inflight)

        asyncio.run(run())

    def test_reslot_again_restamps_the_files_own_name(self):
        """A tile renamed twice (a global far tile kept across rebases, its name reclaimed at each): the second rename
        restamps the name its own file carries, not the first rename's (that failed, and the tile was sent under a
        name another tile had: it drew that tile's texture, red Utah far tiles on Pikes Peak's ground, 2026-10-29)."""
        ck, built = self.add("0_0_0")
        others = []
        for rename in range(3):
            self.s.matslots.release(ck)
            others.append(self.s.matslots.take((2, f"x_{rename}")))    # its name goes to another tile
            info = self.s.reslot(ck, self.s.tiles[ck])
            self.assertTrue(self.s.matslots.owns(ck, info.material), rename)
            self.assertNotIn(info.material, others)
            with open(os.path.join(self.s.out_dir, info.shape), "rb") as fh:
                self.assertEqual(fh.read(), b"head" + info.material.encode() + b"tail")

    def test_reslot_without_a_name_keeps_none(self):
        """A shape with no pooled name in it cannot be renamed: the tile does not own the name it had (the streamer
        then builds it again instead of sending it under another tile's name)."""
        ck, name = self.add("0_0_0")
        with open(os.path.join(self.s.out_dir, self.s.tile_name(*ck)), "wb") as fh:
            fh.write(b"no name here")
        self.s.matslots.release(ck)
        self.s.matslots.take((2, "x"))
        info = self.s.reslot(ck, self.s.tiles[ck])
        self.assertFalse(self.s.matslots.owns(ck, info.material))

    def test_name_in(self):
        p = matslots.MatSlots("ab12")
        self.assertEqual(p.name_in(b"\x01\x16bngEarthFar_ab12_00042\x03"), "bngEarthFar_ab12_00042")
        self.assertIsNone(p.name_in(b"bngEarthFar_zz99_00042"))

    def test_place_is_a_link_or_copy(self):
        src = os.path.join(self.s.out_dir, "a.cdae")
        dst = os.path.join(self.s.out_dir, "slot_00001.cdae")
        with open(src, "wb") as fh:
            fh.write(b"one")
        matslots.place(src, dst)
        with open(src + "2", "wb") as fh:
            fh.write(b"two")
        matslots.place(src + "2", dst)          # replaced, not appended / partial
        with open(dst, "rb") as fh:
            self.assertEqual(fh.read(), b"two")
        self.assertFalse(os.path.exists(dst + ".tmp"))

    def test_unpublished_slot_survives_reclaim_and_returns_on_cancel(self):
        import gc
        import staging
        from pathlib import Path

        c = Conn()
        c.s = self.s
        self.s.connections.add(c)
        files = {"road": "first.cdae"}
        Path(self.s.out_dir, files["road"]).write_bytes(b"first")
        prepared = staging.prepare_shape_files(self.s, files)
        self.s.reclaim_names()
        next_name = self.s.matslots.take("other")
        self.assertNotEqual(next_name, self.s.matslots.name(0))
        self.assertEqual(c.slot_holds, {})
        del prepared
        gc.collect()
        self.assertEqual(self.s.matslots.take("after cancel"), self.s.matslots.name(0))

    def test_snapshot_arriving_after_shape_preparation_keeps_its_hold(self):
        import staging
        from pathlib import Path

        conn = Conn()
        conn.s = self.s
        self.s.connections.add(conn)
        files = {"road": "ready.cdae"}
        Path(self.s.out_dir, files["road"]).write_bytes(b"new")
        prepared = staging.prepare_shape_files(self.s, files)
        conn.slot_holds[0] = 91
        self.assertEqual(prepared.claim(conn, files), {})
        self.assertEqual(conn.slot_holds, {0: 91})
        self.assertIn(0, self.s.matslots.waiting)

    def test_prepared_shape_transfers_only_to_current_lease(self):
        import staging
        from pathlib import Path
        from types import SimpleNamespace

        old, current = Conn(), Conn()
        old.s = current.s = self.s
        old.lease = current.lease = SimpleNamespace(connection=current)
        files = {"road": "ready.cdae"}
        Path(self.s.out_dir, files["road"]).write_bytes(b"original")
        prepared = staging.prepare_shape_files(self.s, files)
        self.assertEqual(prepared.claim(old, files), {})
        path, serial = prepared.claim(current, files)["road"]
        slot = int(Path(path).stem.split("_")[1])
        self.assertEqual(current.slot_holds, {slot: serial})
        self.assertIn(slot, self.s.matslots.waiting)
        self.assertEqual(prepared.claim(current, files), {})

    def test_slots_wait_for_the_mods_report(self):
        ck, name = self.add("0_0_0")
        c = Conn()
        c.s = self.s
        self.s.connections.add(c)
        n = matslots.MatSlots.number(name)
        c.slot_holds[n] = 5                     # sent with serial 5
        self.s._evict_tile(ck)
        self.assertEqual(self.s.matslots.stats()["waiting"], 1)
        earthd.Connection.slots_gone(c, [[n, 4]])       # an older send's object: still held
        self.assertEqual(self.s.matslots.stats()["free"], 0)
        earthd.Connection.slots_gone(c, [[n, 5]])
        self.assertEqual(self.s.matslots.stats(), {"made": 1, "owned": 0, "free": 1, "waiting": 0})

    def test_reconnect_snapshot_protects_a_slot_already_in_free(self):
        """Post-hello guard only: this does not protect the disconnected interval."""
        c = Conn()
        c.s = self.s
        self.s.connections.add(c)
        name = self.s.matslots.take(("shape", 1))
        n = matslots.MatSlots.number(name)
        c.slot_holds[n] = 5
        self.s.matslots.release(("shape", 1))  # pool_shapes releases its owner, leaving the game hold
        self.assertEqual(self.s.matslots.stats()["waiting"], 1)
        self.s.connections.discard(c)        # Connection.run's disconnect cleanup
        self.s.slots_let_go([n])
        self.assertIn(n, self.s.matslots.free)
        reconnect = Conn()
        reconnect.s = self.s
        reconnect.slot_holds[n] = 5          # hello restores slotsHeld before allocating new shapes
        self.s.connections.add(reconnect)
        self.assertNotEqual(self.s.matslots.take(("shape", 2)), name)
        self.assertNotIn(n, self.s.matslots.free)
        self.assertIn(n, self.s.matslots.waiting)
        earthd.Connection.slots_gone(reconnect, [[n, 5]])
        self.assertNotIn(n, self.s.matslots.waiting)
        self.assertEqual(self.s.matslots.take(("shape", 3)), name)

    def test_road_shapes_pooled_and_held(self):
        c = Conn()
        c.s = self.s
        self.s.connections.add(c)
        with open(os.path.join(self.s.out_dir, "road_1_0_0.cdae"), "wb") as fh:
            fh.write(b"road")
        slots = self.s.pool_shapes(c, {"road": "road_1_0_0.cdae", "deck": "deck_1_0_0.cdae"})   # no deck file
        self.assertEqual(list(slots), ["road"])
        path, serial = slots["road"]
        n = int(path.rsplit("_", 1)[1].split(".")[0])
        with open(os.path.join(self.s.out_dir, f"slot_{n:05d}.cdae"), "rb") as fh:
            self.assertEqual(fh.read(), b"road")
        self.assertEqual(c.slot_holds, {n: serial})
        self.assertEqual(self.s.matslots.stats()["waiting"], 1)      # nobody owns it; the game holds it
        earthd.Connection.slots_gone(c, [[n, serial]])
        self.assertEqual(self.s.matslots.stats()["free"], 1)

    def test_eviction_and_prune_free_names(self):
        ck, name = self.add("0_0_0")
        self.s._evict_tile(ck)
        self.assertEqual(self.s.matslots.stats()["free"], 1)
        ck2, _ = self.add("0_1_0")
        self.s.anchors[1] = None
        self.s.prune(2)
        self.assertEqual(self.s.matslots.stats()["owned"], 0)



class PackedReslotTest(unittest.TestCase):
    """A compressed shape (cdae.PACKED) renamed by reslot: unpacked, its name restamped, packed again (the name lives
    in the zstd body: 'material name not renewed' for every tile before, the gate's drives 2026-11-04)."""

    def test_packed_shape_renamed(self):
        import numpy as np
        import cdae
        P = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 1]], float)
        old = "bngEarthFar_edc9_00007"
        data = cdae.encode(P, np.array([[0, 1, 2]]), uvs=np.zeros((3, 2)), material=old)
        self.assertTrue(cdae.is_packed(data))
        self.assertNotIn(old.encode(), data)
        flat = cdae.plain(data)
        new = old[:-5] + "00042"
        again = cdae.pack(matslots.restamp(flat, old, new))
        self.assertTrue(cdae.is_packed(again))
        self.assertIn(new.encode(), cdae.plain(again))
        self.assertNotIn(old.encode(), cdae.plain(again))


class DeMatSlotsTest(unittest.TestCase):
    def test_de_pool_partitions_and_fixed_length_placeholder_match(self):
        from de_street_enhancer import texture_atlas
        from PIL import Image
        self.assertEqual(matslots.DE_MAX_SLOTS, 168)
        self.assertEqual(matslots.DE_CAPS, {"st": 48, "sh": 48, "hn": 48, "fp": 24})
        with tempfile.TemporaryDirectory() as tmp:
            for prefix in ("st", "sh", "hn", "fp"):
                mat, _, _, _, _ = texture_atlas.pack_atlas(
                    [(f"{prefix}|item", prefix)],
                    lambda _p: Image.new("RGB", (texture_atlas.SLOT_W, texture_atlas.SLOT_H), (20, 40, 80)),
                    tmp,
                    "/temp/s1",
                    prefix,
                )
                self.assertEqual(len(mat), 20, prefix)

        held = set()
        pool = matslots.DeMatSlots("ab12", held=lambda n: n in held)
        st_names = [pool.take(f"bne_de_st_{i:010x}") for i in range(48)]
        sh_names = [pool.take(f"bne_de_sh_{i:010x}") for i in range(48)]
        hn_names = [pool.take(f"bne_de_hn_{i:010x}") for i in range(48)]
        fp_names = [pool.take(f"bne_de_fp_{i:010x}") for i in range(24)]
        self.assertEqual(len(set(st_names + sh_names + hn_names + fp_names)), 168)
        self.assertTrue(all(len(n) == 20 and n.startswith("bne_de_slot_ab12_") for n in st_names + sh_names + hn_names + fp_names))
        self.assertEqual(pool.stats()["made"], 168)

        # While all 24 fp slots are held by a client, a 25th fp material cannot overwrite any held slot.
        for n in fp_names:
            held.add(pool.number(n))
        self.assertIsNone(pool.take("bne_de_fp_ffffffffaa"))

        # Once slot 144 (oldest fp slot) is reported gone, LRU reclaims and reuses it without exceeding 168.
        oldest_fp = pool.number(fp_names[0])
        held.discard(oldest_fp)
        reused = pool.take("bne_de_fp_ffffffffaa")
        self.assertEqual(reused, fp_names[0])
        self.assertEqual(pool.stats()["made"], 168)

    def test_pool_de_tile_restamps_packed_cdae_and_holds_until_de_slots_gone(self):
        import numpy as np
        import cdae
        with tempfile.TemporaryDirectory() as tmp:
            s = earthd.Server(tmp, tmp)
            try:
                c = Conn()
                c.s = s
                c.de_slot_holds = {}
                s.connections.add(c)

                st_placeholder = "bne_de_st_0123456789"
                fp_placeholder = "bne_de_fp_abcdef0123"
                P = np.array([[0, 0, 0], [5, 0, 0], [0, 5, 1]], float)
                T = np.array([[0, 1, 2]])
                raw_cdae = cdae.encode(
                    P, np.vstack([T, T]), uvs=np.zeros((3, 2)),
                    material=[st_placeholder, fp_placeholder],
                    tri_materials=np.array([0, 1]),
                )
                src_name = "rg_g17_0_0_destreets.cdae"
                src_path = os.path.join(s.out_dir, src_name)
                with open(src_path, "wb") as fh:
                    fh.write(raw_cdae)

                files = {"destreets": src_name}
                slots = s.pool_shapes(c, files)
                msg = {
                    "type": "roads_tile",
                    "anchorId": 1,
                    "key": "g17_0_0",
                    "path": f"{s.vfs_dir}/rg_g17_0_0.json",
                    "n": 0,
                    "slots": slots,
                    "data": {
                        "v": 1,
                        "destreets": {"shape": f"{s.vfs_dir}/{src_name}", "pos": [0.0, 0.0, 0.0]},
                        "deFaces": {
                            st_placeholder: {"texture": f"{s.vfs_dir}/de_st_0123456789.dds", "emissive": False},
                            fp_placeholder: {"texture": f"{s.vfs_dir}/de_fp_abcdef0123.dds", "emissive": True, "nits": 48},
                        },
                    },
                }
                s.pool_de_tile(c, msg, files)

                de_faces = msg["data"]["deFaces"]
                self.assertNotIn(st_placeholder, de_faces)
                self.assertNotIn(fp_placeholder, de_faces)
                pooled_names = sorted(de_faces.keys())
                self.assertEqual(len(pooled_names), 2)
                self.assertTrue(all(n.startswith(f"bne_de_slot_{s.sid[-4:]}_") for n in pooled_names))

                # Pooled slot shape file decodes with the restamped material names, while cached source keeps placeholders.
                slot_file = os.path.join(s.out_dir, os.path.basename(msg["slots"]["destreets"][0]))
                with open(slot_file, "rb") as fh:
                    decoded_slot = cdae.decode(fh.read())
                decoded_mats = [m["name"] for m in decoded_slot["materials"]]
                for pn in pooled_names:
                    self.assertIn(pn, decoded_mats)
                with open(src_path, "rb") as fh:
                    decoded_src = cdae.decode(fh.read())
                src_mats = [m["name"] for m in decoded_src["materials"]]
                self.assertIn(st_placeholder, src_mats)
                self.assertIn(fp_placeholder, src_mats)

                # Slots remain held across reconnect snapshot and until de_slots_gone reports matching serials.
                st_slot = de_faces[[n for n in pooled_names if matslots.DeMatSlots.number(n) < 48][0]]
                fp_slot = de_faces[[n for n in pooled_names if matslots.DeMatSlots.number(n) >= 144][0]]
                self.assertTrue(s.de_slot_held(st_slot["slot"]))
                self.assertTrue(s.de_slot_held(fp_slot["slot"]))

                # Stale serial does not release slot
                earthd.Connection.de_slots_gone(c, [[st_slot["slot"], st_slot["slotSerial"] - 1]])
                self.assertTrue(s.de_slot_held(st_slot["slot"]))

                # Matching serial releases slot
                earthd.Connection.de_slots_gone(c, [[st_slot["slot"], st_slot["slotSerial"]]])
                self.assertFalse(s.de_slot_held(st_slot["slot"]))
                self.assertTrue(s.de_slot_held(fp_slot["slot"]))

                # Reconnect snapshot excludes fp_slot -> released cleanly
                c2 = Conn()
                c2.s = s
                c2.slot_holds = {}
                c2.de_slot_holds = {}
                s.connections.add(c2)
                token = s.attach_stream(c, {"streamLease": 1, "slotSession": s.sid, "slotsHeld": [], "deSlotsHeld": [[fp_slot["slot"], fp_slot["slotSerial"]]]})
                self.assertTrue(s.de_slot_held(fp_slot["slot"]))
                s.attach_stream(c2, {"streamLease": 1, "leaseId": token, "leaseSession": s.sid, "slotSession": s.sid, "slotsHeld": [], "deSlotsHeld": []})
                self.assertFalse(s.de_slot_held(fp_slot["slot"]))
            finally:
                s.tile_pool.shutdown(wait=True)
                s.hm_pool.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
