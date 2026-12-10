"""Far-tile imagery material names from a reusable pool (2026-10-16).

The game's per-frame cost grows with every Material it ever created, deleted ones included (in-game
2026-10-16: after 8 teleports the same drive ran 137 -> 130 fps until a restart; 4000 Materials made
and deleted cost 6-14 % fps, 4000 colorMap switches on 100 Materials ~0). A per-tile name
(bngEarthSat_<anchor>_<key>) made a new Material for every tile of every teleport. Pooled names
(bngEarthFar_<session>_<n>) are handed out again once no game can show the tile that had one, and the
mod keeps their Materials and points them at the new tile's texture (satmat.lua): the number of
Materials stops at the most tiles shown at once.

A name is taken when a tile is built (its shape file names it). It goes back to the pool when its tile lets go
of it (the tile's files are deleted, or reclaim() takes it from an idle tile while the pool runs short, least
recently used first) AND no game holds it: every far_tile with a pooled name carries a serial, the mod reports
[slot, serial] when the object (or the never-spawned instance) of that message is gone, and a slot is held by a
game lease until its latest send is reported gone (Connection.slot_holds aliases the current lease). TCP EOF
retains that lease; the reconnecting mod names its server-issued leaseId and lists its complete held snapshot
in hello. An older client without a resumable identity is retained conservatively until server shutdown.
No timing guess: a name is never reused while a game may still draw it.
A reclaimed tile sent again gets a new name and a copy of its shape with that name (Server.reslot).
The event loop releases names, checks them at send time and records holds; tile workers only take names.

Shape files are pooled the same way (in-game 2026-10-16: the frame cost grows ~0.3 ms per 1000 distinct shape
files the engine ever loaded, shadows and reflections most; loading a path again costs nothing, and a path no
object holds is read afresh): slot n's tile is sent as slot_<n>.cdae, a hard link to (or a copy of) the tile's
own file, replaced atomically when the slot goes to another tile. The mod frees a pooled path still held by a
spare or a doomed object before loading it again (farfield.lua freeSlot).
"""
import collections
import os
import re
import shutil
import threading
import staging

PREFIX = "bngEarthFar"
DIGITS = 5
LOW = 32            # reclaim when fewer free names than this ...
TARGET = 128        # ... until this many are free (or nothing idle is left)

DE_PREFIX = "bne_de_slot"
DE_DIGITS = 3
DE_CAPS = {"st": 48, "sh": 48, "hn": 48, "fp": 24}
DE_MAX_SLOTS = sum(DE_CAPS.values())  # 168 total pooled DE material slots


class MatSlots:
    def __init__(self, session, held=lambda n: False):
        self.prefix = f"{PREFIX}_{session}_"
        self.held = held        # n -> does some game still hold slot n (Server.slot_held)
        self.lock = threading.Lock()
        self.made = 0           # names ever handed out (= the mod's Materials for this session)
        self.free = []          # numbers free to hand out again (a stack: recently freed first)
        self.slot = {}          # ck -> number
        self.owner = {}         # number -> ck
        self.waiting = set()    # numbers no tile owns that a game still holds (free once it lets go)

    def name(self, n):
        return f"{self.prefix}{n:0{DIGITS}d}"

    @staticmethod
    def number(name):
        return int(name.rsplit("_", 1)[1])

    def name_in(self, data):
        """The pooled name a shape file's bytes carry (this pool's), or None."""
        m = re.search(re.escape(self.prefix.encode()) + rb"\d{%d}" % DIGITS, data)
        return m.group(0).decode() if m else None

    @staticmethod
    def file(name, ext=".cdae"):
        """The pooled shape file of a slot name: slot_<n><ext>."""
        return f"slot_{name.rsplit('_', 1)[1]}{ext}"

    def take(self, ck):
        """The tile's name: the one it holds, else a free one, else a new one."""
        with self.lock:
            n = self.slot.get(ck)
            if n is None:
                while self.free:
                    candidate = self.free.pop()
                    # A reconnect's hello can restore a game hold after this
                    # slot entered free. Recheck before handing its shape out.
                    if self.held(candidate):
                        self.waiting.add(candidate)
                    else:
                        n = candidate
                        break
                if n is None:
                    n = self.made
                    self.made += 1
                self.slot[ck] = n
                self.owner[n] = ck
            return self.name(n)

    def owns(self, ck, name):
        """Does the tile still hold this name?"""
        with self.lock:
            n = self.slot.get(ck)
            return n is not None and self.name(n) == name

    def release(self, ck):
        """The tile lets go of its name: free now, or once no game holds it (unheld)."""
        with self.lock:
            n = self.slot.pop(ck, None)
            if n is not None:
                del self.owner[n]
                if self.held(n):
                    self.waiting.add(n)
                else:
                    self.free.append(n)

    def unheld(self, n):
        """No game holds slot n any more (event loop): free if no tile owns it."""
        with self.lock:
            if n in self.waiting:
                self.waiting.discard(n)
                self.free.append(n)

    def short(self):
        return len(self.free) < LOW

    def reclaim(self, idle):
        """Free names of idle tiles (an iterable of ck, least recently used first) until TARGET are
        free. Returns how many were freed."""
        freed = 0
        for ck in idle:
            if len(self.free) >= TARGET:
                break
            with self.lock:
                n = self.slot.get(ck)
            if n is None or self.held(n):
                continue
            self.release(ck)
            freed += 1
        return freed

    def holders(self):
        """Every tile holding a name (a copy)."""
        with self.lock:
            return list(self.slot)

    def held_owners(self):
        """Tile owners whose pooled files a game still holds, including during a reconnect."""
        with self.lock:
            return {ck for n, ck in self.owner.items() if self.held(n)}

    def stats(self):
        with self.lock:
            return {"made": self.made, "owned": len(self.slot), "free": len(self.free), "waiting": len(self.waiting)}


def restamp(data, old, new):
    """A shape file's bytes with its material name `old` replaced by `new` (the same length: the
    .cdae string table keeps its layout). Raises ValueError if the name is not in it."""
    old_b, new_b = old.encode(), new.encode()
    if len(old_b) != len(new_b):
        raise ValueError("names differ in length")
    if old_b not in data:
        raise ValueError(f"{old} not in the shape")
    return data.replace(old_b, new_b)


def place(src, dst):
    """dst becomes a file with src's content, atomically (a hard link; a copy where links fail): a game loading
    dst sees either the old file or the new one, never a partial one."""
    tmp = staging.tmp_for(dst)
    try:
        os.remove(tmp)
    except FileNotFoundError:
        pass
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copyfile(src, tmp)
    staging.replace(tmp, dst)


class DeMatSlots:
    """Bounded pool of DE street/shop/housenumber/footprint Material names (<= 168: 48 st + 48 sh + 48 hn + 24 fp).

    Placeholder material names inside cached destreets.cdae/deshops.cdae (`bne_de_<kind>_<10hex>`, 20 chars)
    are restamped at send time via `restamp()` to `bne_de_slot_<sess>_<NNN>` (20 chars) and held until the
    client reports `deSlotsGone` (or `slotsGone`) / disconnects cleanly.
    """

    def __init__(self, session, held=lambda n: False, caps=None):
        sess = (str(session)[-4:]).rjust(4, "0")
        self.prefix = f"{DE_PREFIX}_{sess}_"
        self.held = held
        self.caps = dict(caps or DE_CAPS)
        self.lock = threading.Lock()
        self.ranges = {}
        self.next_n = {}
        self.free = {}
        offset = 0
        for kind, cap in self.caps.items():
            self.ranges[kind] = (offset, offset + cap)
            self.next_n[kind] = offset
            self.free[kind] = []
            offset += cap
        self.cap = offset
        self.made = 0
        self.high = 0
        self.slot = collections.OrderedDict()  # key -> slot number (LRU ordered)
        self.owner = {}                        # slot number -> (kind, key)
        self.waiting = set()                   # unowned slot numbers still held by a game

    def name(self, n):
        return f"{self.prefix}{n:0{DE_DIGITS}d}"

    @staticmethod
    def number(name):
        return int(name.rsplit("_", 1)[1])

    def kind_for_slot(self, n):
        for kind, (lo, hi) in self.ranges.items():
            if lo <= n < hi:
                return kind
        return None

    @staticmethod
    def kind_of(name):
        """Infer DE slot kind ('st'|'sh'|'hn'|'fp') from a placeholder name like `bne_de_st_...`."""
        if isinstance(name, str) and name.startswith("bne_de_"):
            parts = name.split("_", 3)
            if len(parts) >= 4 and parts[2] in DE_CAPS:
                return parts[2]
        return "st"

    def take(self, key, kind=None):
        """Return a pooled `bne_de_slot_<sess>_<NNN>` name for `key`, reusing unheld LRU slots at cap, or None."""
        kind = kind or self.kind_of(key)
        if kind not in self.ranges:
            kind = "st"
        lo, hi = self.ranges[kind]
        with self.lock:
            n = self.slot.get(key)
            if n is not None:
                self.slot.move_to_end(key)
                return self.name(n)
            free_list = self.free[kind]
            while free_list:
                candidate = free_list.pop()
                if self.held(candidate):
                    self.waiting.add(candidate)
                else:
                    n = candidate
                    break
            if n is None and self.next_n[kind] < hi:
                n = self.next_n[kind]
                self.next_n[kind] += 1
                self.made += 1
                if n + 1 > self.high:
                    self.high = n + 1
            if n is None:
                # Reclaim the least recently used idle slot in this kind's partition not held by any game.
                for old_key, m in list(self.slot.items()):
                    if lo <= m < hi and not self.held(m):
                        del self.slot[old_key]
                        self.owner.pop(m, None)
                        n = m
                        break
            if n is None:
                return None
            self.slot[key] = n
            self.owner[n] = (kind, key)
            return self.name(n)

    def owns(self, key, name):
        with self.lock:
            n = self.slot.get(key)
            return n is not None and self.name(n) == name

    def release(self, key):
        with self.lock:
            n = self.slot.pop(key, None)
            if n is not None:
                info = self.owner.pop(n, None)
                kind = info[0] if info else self.kind_for_slot(n)
                if self.held(n):
                    self.waiting.add(n)
                elif kind is not None:
                    self.free[kind].append(n)

    def unheld(self, n):
        with self.lock:
            if n in self.waiting:
                self.waiting.discard(n)
                kind = self.kind_for_slot(n)
                if kind is not None:
                    self.free[kind].append(n)

    def stats(self):
        with self.lock:
            return {
                "made": self.made,
                "owned": len(self.slot),
                "free": sum(len(v) for v in self.free.values()),
                "waiting": len(self.waiting),
                "cap": self.cap,
            }
