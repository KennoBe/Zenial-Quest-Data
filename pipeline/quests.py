"""Quests of one faction with starters, objectives, finishers and the places they happen at.

The planner in the addon works on these records. Places are clusters of spawn points: a creature that
spawns in three camps gives three places, and an objective that several creatures count for gets places
that combine them. Everything is given in zone percent (for the map) and world yards (for distances).
"""
import math

HORDE = 2 | 16 | 32 | 128 | 8589934592
ALLIANCE = 1 | 4 | 8 | 64 | 4294967296
FACTIONS = {"H": HORDE, "A": ALLIANCE}

LEVEL_SPREAD_SCALED = 10                        # a level range wider than this means a scaling creature
CREDIT_LEVEL_GAP = 15                           # kill target this many levels above the quest: a credit marker
SORT_SEASONAL = -22                             # quest sort "Seasonal" (holiday quests)
NPC_FLAG_FLIGHT = 8                             # flight master bit of the Classic npc flags
# Ships and zeppelins between the continents: taxi path of the transport (gameobject data0 in vmangos), kind (z zeppelin,
# s ship), factions that may use it, the zone of each stop by node index (the zone rectangles overlap at the coasts, so
# the zone is set here; the point comes from TaxiPathNode) and the round trip in seconds (vmangos transports.period):
# on average half of it is waiting, half the ride.
TRANSPORTS = (
    (302, "z", "H", {7: 14, 28: 85}, 360),           # Durotar (Orgrimmar) - Tirisfal (Undercity)
    (285, "z", "H", {4: 33, 20: 14}, 303),           # Grom'gol - Durotar (Orgrimmar)
    (301, "z", "H", {5: 33, 21: 85}, 333),           # Grom'gol - Tirisfal (Undercity)
    (241, "s", "HA", {11: 17, 29: 33}, 340),         # Ratchet - Booty Bay
    (292, "s", "A", {8: 11, 21: 15}, 311),           # Menethil - Theramore
    (295, "s", "A", {7: 11, 24: 148}, 283),          # Menethil - Auberdine
    (293, "s", "A", {5: 141, 17: 148}, 316),         # Rut'theran (Teldrassil) - Auberdine
)

TYPE_ELITE, TYPE_PVP, TYPE_RAID, TYPE_DUNGEON = 1, 41, 62, 81

CLUSTER_RADIUS = 110.0          # yards: spawns this close to a seed belong to its cluster
MAX_PLACES = 4                  # clusters kept per objective
MAX_NPC_PLACES = 3              # spawn points kept for a starter or finisher
NPC_PLACE_GAP = 60.0            # yards between kept points of one starter or finisher


def _list(v, n):
    v = list(v) if isinstance(v, (list, tuple)) else []
    return v + [None] * (n - len(v))


def _ids(v):
    return [int(x) for x in (v or ()) if isinstance(x, (int, float))]


class Places(object):
    """Shared list of places; equal places are stored once."""

    def __init__(self, world, dungeons):
        self.w = world
        self.dungeons = dungeons
        self.items = []
        self._key = {}
        self.entrance = {}
        for area, d in dungeons.items():
            for a in [area] + d["alt"]:
                if d["at"]:
                    self.entrance[a] = (area, d["at"][0])

    def add(self, rec):
        key = (rec["z"], rec["x"], rec["y"], rec.get("d", 0), tuple(map(tuple, rec.get("s", ()))))
        idx = self._key.get(key)
        if idx is None:
            idx = len(self.items)
            self._key[key] = idx
            self.items.append(rec)
        return idx

    def points(self, spawns):
        """Spawn table {area: [[x, y], ...]} -> [(wx, wy, area, zx, zy, dungeon area)] and a flag for unknown areas."""
        out, unknown = [], False
        if isinstance(spawns, list):
            # a Lua table keyed 1..n arrives as a CBOR array: position i is zone i + 1
            spawns = {i + 1: v for i, v in enumerate(spawns) if v}
        for area, coords in (spawns or {}).items():
            try:
                area = int(area)
            except (TypeError, ValueError):
                continue
            if self.w.has_zone(area):
                for c in coords or ():
                    if not c or len(c) < 2 or c[0] is None or c[1] is None or c[0] < 0:
                        continue
                    p = self.w.to_world(area, float(c[0]), float(c[1]))
                    out.append((p[0], p[1], area, float(c[0]), float(c[1]), 0))
            elif area in self.entrance:
                dun, (zone, zx, zy) = self.entrance[area]
                if self.w.has_zone(zone):
                    p = self.w.to_world(zone, zx, zy)
                    out.append((p[0], p[1], zone, zx, zy, dun))
            else:
                unknown = True
        return out, unknown

    def _rec(self, area, zx, zy, wx, wy):
        return {"z": area, "m": self.w.ui_map(area), "c": self.w.continent(area), "x": round(zx, 2),
                "y": round(zy, 2), "wx": int(round(wx)), "wy": int(round(wy))}

    def single(self, spawns):
        """Up to three spread points of one NPC or object (starters, finishers)."""
        pts, _ = self.points(spawns)
        keep = []
        for p in pts:
            if len(keep) >= MAX_NPC_PLACES:
                break
            if all(math.hypot(p[0] - k[0], p[1] - k[1]) > NPC_PLACE_GAP for k in keep):
                keep.append(p)
        out = []
        for p in keep:
            rec = self._rec(p[2], p[3], p[4], p[0], p[1])
            if p[5]:
                rec["d"] = p[5]
            out.append(self.add(rec))
        return out

    def cluster(self, sources, level_of):
        """Places for an objective. sources: [(key, spawn table)]; level_of(key) -> (level, elite)."""
        pts, dungeon = [], {}
        for key, spawns in sources:
            got, _ = self.points(spawns)
            for p in got:
                if p[5]:
                    dungeon.setdefault(p[5], (p, set()))[1].add(key)
                else:
                    pts.append((p, key))
        # a fixed order, so the same data always gives the same clusters and the same rounded centres
        pts.sort(key=lambda q: (q[0][0], q[0][1], q[0][2], q[0][3], q[0][4], q[1]))
        out = []
        for dun, (p, keys) in sorted(dungeon.items()):
            rec = self._rec(p[2], p[3], p[4], p[0], p[1])
            rec["d"] = dun
            rec["s"] = [[k, 0] for k in sorted(keys)]
            self._stats(rec, [(k, 1) for k in keys], level_of)
            rec["el"] = 1
            out.append(self.add(rec))
        clusters, left = [], pts
        while left and len(clusters) < 12:
            sample = left if len(left) <= 60 else left[::max(1, len(left) // 60)]
            members = None
            for seed, _ in sample:
                m = [q for q in left if math.hypot(q[0][0] - seed[0], q[0][1] - seed[1]) <= CLUSTER_RADIUS]
                if members is None or len(m) > len(members):
                    members = m
            clusters.append(members)
            taken = set(id(q) for q in members)
            left = [q for q in left if id(q) not in taken]
        clusters.sort(key=len, reverse=True)
        for members in clusters[:MAX_PLACES]:
            cx = math.fsum(m[0][0] for m in members) / len(members)
            cy = math.fsum(m[0][1] for m in members) / len(members)
            first = members[0][0][2]
            area = self.w.zone_at(self.w.continent(first), cx, cy, set(m[0][2] for m in members)) or first
            zx, zy = self.w.to_zone(area, cx, cy)
            rec = self._rec(area, zx, zy, cx, cy)
            comp = {}
            for m in members:
                comp[m[1]] = comp.get(m[1], 0) + 1
            rec["s"] = [[k, n] for k, n in sorted(comp.items())]
            rec["n"] = len(members)
            rec["r"] = int(round(math.fsum(math.hypot(m[0][0] - cx, m[0][1] - cy) for m in members) / len(members)))
            self._stats(rec, sorted(comp.items()), level_of)
            out.append(self.add(rec))
        return out

    @staticmethod
    def _stats(rec, comp, level_of):
        total, count, elite = 0.0, 0, False
        for key, n in comp:
            lv, el = level_of(key)
            if lv:
                total += lv * n
                count += n
            elite = elite or el
        if count:
            rec["lv"] = round(total / count, 1)
        if elite:
            rec["el"] = 1


class FactionBuilder(object):
    def __init__(self, qdb, vm, world, dungeons, faction, events=()):
        self.q, self.vm, self.w = qdb, vm, world
        self.faction = faction
        self.mask = FACTIONS[faction]
        self.events = set(events)
        self.places = Places(world, dungeons)
        self.npcs, self.objects, self.items = {}, {}, {}
        self.quests = {}
        self.skipped = {}
        try:
            self.de = qdb.names["deDE"]
        except KeyError:
            self.de = {}

    # ------------------------------------------------------------------ lookups
    def _de(self, kind, ident):
        v = self.de.get(kind, {}).get(ident)
        if isinstance(v, dict):
            v = v.get("name")
        return v if isinstance(v, str) else ""

    def _vm_quest(self, qid):
        if self.vm is None:
            return None
        return self.vm.execute("select * from quest_template where entry=? order by patch desc limit 1",
                               (qid,)).fetchone()

    def _loot_rows(self, table, entry):
        rows = self.vm.execute("select item, ChanceOrQuestChance c, groupid g, mincountOrRef mn, maxcount mx, "
                               "patch_max pm from %s where entry=?" % table, (entry,)).fetchall()
        if not rows:
            return []
        top = max(r["pm"] for r in rows)
        return [r for r in rows if r["pm"] == top]

    def _loot_yield(self, table, entry, item, depth=0):
        if depth > 3 or self.vm is None:
            return 0.0
        rows = self._loot_rows(table, entry)
        total = 0.0
        for r in rows:
            chance = abs(r["c"])
            if r["mn"] < 0:
                inner = self._loot_yield("reference_loot_template", -r["mn"], item, depth + 1)
                total += (chance or 100.0) / 100.0 * inner * max(1, r["mx"])
            elif r["item"] == item:
                if chance == 0 and r["g"]:
                    grp = [x for x in rows if x["g"] == r["g"] and x["mn"] >= 0]
                    fixed = sum(abs(x["c"]) for x in grp)
                    zero = sum(1 for x in grp if x["c"] == 0)
                    chance = max(0.0, 100.0 - fixed) / max(1, zero)
                total += chance / 100.0 * (r["mn"] + max(r["mn"], r["mx"])) / 2.0
        return total

    def npc_yield(self, nid, item):
        if self.vm is None:
            return 0.0
        row = self.vm.execute("select loot_id from creature_template where entry=? order by patch desc limit 1",
                              (nid,)).fetchone()
        return self._loot_yield("creature_loot_template", row[0] if row and row[0] else nid, item)

    def object_yield(self, oid, item):
        if self.vm is None:
            return 0.0
        row = self.vm.execute("select type, data1 from gameobject_template where entry=? order by patch desc "
                              "limit 1", (oid,)).fetchone()
        if not row or row["type"] != 3:
            return 0.0
        return self._loot_yield("gameobject_loot_template", row["data1"], item)

    def level_of(self, key):
        if key[0] != "n":
            return 0, False
        rec = self.q.npcs.get(int(key[1:]))
        if not rec:
            return 0, False
        lo = rec.get("minLevel") or 0
        hi = rec.get("maxLevel") or lo
        elite = (rec.get("rank") or 0) in (1, 2, 3)
        if hi - lo > LEVEL_SPREAD_SCALED:
            return float(lo), elite      # a creature that scales with the player (e.g. 16-60): its own low end
        return (lo + hi) / 2.0, elite

    def friendly(self, nid):
        rec = self.q.npcs.get(nid) or {}
        return self.faction in (rec.get("friendlyToFaction") or "")

    # ------------------------------------------------------------------ references
    def ref_npc(self, nid):
        if nid in self.npcs:
            return True
        rec = self.q.npcs.get(nid)
        if not rec:
            return False
        out = {"n": rec.get("name") or ""}
        de = self._de("Npc", nid)
        if de and de != out["n"]:
            out["de"] = de
        lo, hi = rec.get("minLevel"), rec.get("maxLevel")
        if lo:
            out["lv"] = [lo, hi or lo]
        if rec.get("rank"):
            out["el"] = rec["rank"]
        if rec.get("friendlyToFaction"):
            out["f"] = rec["friendlyToFaction"]
        if rec.get("npcFlags"):
            out["fl"] = rec["npcFlags"]
        if rec.get("subName"):
            out["sub"] = rec["subName"]
        self.npcs[nid] = out
        return True

    def ref_object(self, oid):
        if oid in self.objects:
            return True
        rec = self.q.objects.get(oid)
        if not rec:
            return False
        out = {"n": rec.get("name") or ""}
        de = self._de("Object", oid)
        if de and de != out["n"]:
            out["de"] = de
        self.objects[oid] = out
        return True

    def ref_item(self, iid):
        if iid in self.items:
            return
        rec = self.q.items.get(iid) or {}
        out = {"n": rec.get("name") or ""}
        de = self._de("Item", iid)
        if de and de != out["n"]:
            out["de"] = de
        self.items[iid] = out

    # ------------------------------------------------------------------ build
    def build(self):
        for qid in sorted(self.q.quests):
            rec = self.q.quests[qid]
            reason = self._quest(qid, rec)
            if reason:
                self.skipped[qid] = reason
        return self

    def _available(self, rec):
        races = rec.get("requiredRaces") or 0
        return not races or bool(races & self.mask)

    def _quest(self, qid, rec):
        if not self._available(rec):
            return None                                  # other faction: not listed
        starters = _list(rec.get("startedBy"), 3)
        npc_start = [n for n in _ids(starters[0]) if self.ref_npc(n)]
        if starters[0] and not rec.get("requiredRaces"):
            # quest for both factions: only the starters friendly to this faction count
            npc_start = [n for n in npc_start if self.friendly(n)]
            if not npc_start and not starters[1] and not starters[2]:
                return None
        vm = self._vm_quest(qid)
        out = {"n": rec.get("name") or ""}
        de = self._de("Quest", qid) or (self._vm_de(qid) if vm is not None else "")
        if de and de != out["n"]:
            out["de"] = de
        out["l"] = rec.get("questLevel") if rec.get("questLevel") not in (None, -1) else rec.get("requiredLevel")
        out["rl"] = rec.get("requiredLevel") or 1
        if rec.get("requiredMaxLevel"):
            out["ml"] = rec["requiredMaxLevel"]
        xp = (getattr(self.q, "xp", None) or {}).get(qid)
        if xp and xp[1]:
            out["xp"], out["xs"] = int(xp[1]), "q"
        elif vm is not None and vm["RewXP"]:
            out["xp"], out["xs"] = int(vm["RewXP"]), "v"
        for key, field in (("r", "requiredRaces"), ("cl", "requiredClasses"), ("z", "zoneOrSort"),
                           ("pa", "parentQuest"), ("bc", "breadcrumbForQuestId"), ("nx", "nextQuestInChain"),
                           ("ac", "availableUntilCompleted"), ("as", "availableStartingWith"),
                           ("db", "disabledByQuest")):
            v = rec.get(field)
            if v:
                out[key] = v
        for key, field in (("pg", "preQuestGroup"), ("ps", "preQuestSingle"), ("ex", "exclusiveTo"),
                           ("ch", "childQuests"), ("br", "breadcrumbs")):
            v = _ids(rec.get(field))
            if v:
                out[key] = v
        kinds = self._kinds(qid, rec, vm)

        # starters
        st = []
        for nid in npc_start:
            st.append(["n", nid, self.places.single((self.q.npcs[nid] or {}).get("spawns"))])
        for oid in _ids(starters[1]):
            if self.ref_object(oid):
                st.append(["o", oid, self.places.single(self.q.objects[oid].get("spawns"))])
        for iid in _ids(starters[2]):
            self.ref_item(iid)
            srcs, yields = self._item_sources(iid)
            st.append(["i", iid, self.places.cluster(srcs, self.level_of), self._yields(yields)])
        if not st:
            return "kein Starter in den Daten"
        out["s"] = st

        # finishers
        fin = _list(rec.get("finishedBy"), 2)
        en = []
        for nid in _ids(fin[0]):
            if self.ref_npc(nid):
                en.append(["n", nid, self.places.single(self.q.npcs[nid].get("spawns"))])
        for oid in _ids(fin[1]):
            if self.ref_object(oid):
                en.append(["o", oid, self.places.single(self.q.objects[oid].get("spawns"))])
        if en:
            out["e"] = en

        out["o"] = self._objectives(qid, rec, vm)
        if any(p.get("d") for o in out["o"] for i in o.get("p", ()) for p in [self.places.items[i]]):
            kinds.add("dungeon")
        texts = rec.get("objectivesText")
        if texts:
            out["t"] = [t for t in texts if isinstance(t, str)]
        if kinds:
            out["k"] = sorted(kinds)
        self.quests[qid] = out
        return None

    def _vm_de(self, qid):
        row = self.vm.execute("select Title_loc3 from locales_quest where entry=?", (qid,)).fetchone()
        return row[0] if row and row[0] else ""

    def _kinds(self, qid, rec, vm):
        k = set()
        flags = rec.get("specialFlags") or 0
        if flags & 1:
            k.add("repeat")
        # specialFlags 2 is mangos' "exploration or event" (completed by a script or area trigger), not a holiday
        if qid in self.events or rec.get("zoneOrSort") == SORT_SEASONAL:
            k.add("event")
        if rec.get("requiredSkill"):
            k.add("skill")
        if rec.get("requiredMinRep") or rec.get("requiredMaxRep"):
            k.add("rep")
        if rec.get("requiredSpell") or rec.get("requiredSpecialization"):
            k.add("spell")
        if rec.get("requiredClasses"):
            k.add("class")
        if vm is not None:
            t = vm["Type"]
            if t == TYPE_ELITE:
                k.add("elite")
            elif t == TYPE_DUNGEON:
                k.add("dungeon")
            elif t == TYPE_RAID:
                k.add("raid")
            elif t == TYPE_PVP:
                k.add("pvp")
            if vm["LimitTime"]:
                k.add("timed")
        return k

    def _yields(self, yields):
        return {k: round(v, 3) for k, v in sorted(yields.items()) if v is not None}

    def _item_sources(self, iid, depth=0):
        rec = self.q.items.get(iid)
        if not rec or depth > 1:
            return [], {}
        srcs, yields = [], {}
        for nid in _ids(rec.get("npcDrops")):
            npc = self.q.npcs.get(nid)
            if not npc or not npc.get("spawns"):
                continue
            self.ref_npc(nid)
            if self.friendly(nid):
                # a friendly NPC hands the item over when spoken to (reports, letters): no fight, no creature level
                yields["v%d" % nid] = 1000.0
                srcs.append(("v%d" % nid, npc["spawns"]))
                continue
            y = self.npc_yield(nid, iid)
            yields["n%d" % nid] = y if y > 0 else None
            srcs.append(("n%d" % nid, npc["spawns"]))
        for oid in _ids(rec.get("objectDrops")):
            obj = self.q.objects.get(oid)
            if not obj or not obj.get("spawns"):
                continue
            self.ref_object(oid)
            y = self.object_yield(oid, iid)
            yields["o%d" % oid] = y if y > 0 else None
            srcs.append(("o%d" % oid, obj["spawns"]))
        for nid in _ids(rec.get("vendors")):
            npc = self.q.npcs.get(nid)
            if npc and npc.get("spawns") and self.faction in (npc.get("friendlyToFaction") or ""):
                self.ref_npc(nid)
                yields["v%d" % nid] = 1000.0
                srcs.append(("v%d" % nid, npc["spawns"]))
        if not srcs:
            for cid in _ids(rec.get("itemDrops")):         # comes out of a container item
                s2, y2 = self._item_sources(cid, depth + 1)
                srcs += s2
                for key, v in y2.items():
                    yields[key] = None if v is None else v * 0.5
        return srcs, yields

    def _objectives(self, qid, rec, vm):
        obj = _list(rec.get("objectives"), 6)
        quest_level = rec.get("questLevel") or 0

        def target_level(key):
            # A kill target far above the quest level is a hidden credit marker (e.g. "Credit", level 60, for a level
            # 11 quest): the game counts it for going somewhere or using something, nobody fights it.
            lv, elite = self.level_of(key)
            if quest_level > 0 and lv >= quest_level + CREDIT_LEVEL_GAP:
                return 0, False
            return lv, elite

        out = []
        counts = {}
        cast = False
        src_item = 0
        if vm is not None:
            src_item = vm["SrcItemId"]
            cast = any(vm["ReqSpellCast%d" % i] for i in range(1, 5))
            for i in range(1, 5):
                t, c = vm["ReqCreatureOrGOId%d" % i], vm["ReqCreatureOrGOCount%d" % i]
                if t:
                    counts[("n" if t > 0 else "o") + str(abs(t))] = c
                t, c = vm["ReqItemId%d" % i], vm["ReqItemCount%d" % i]
                if t:
                    counts["i%d" % t] = c
        # kill credit groups: several creatures count for one objective
        for entry in obj[4] or ():
            e = _list(entry, 4)
            ids = _ids(e[0])
            base = e[1]
            if not ids:
                continue
            for nid in ids:
                self.ref_npc(nid)
            srcs = [("n%d" % n, (self.q.npcs.get(n) or {}).get("spawns")) for n in ids]
            o = {"t": "use" if cast else "kill", "id": ["n", base or ids[0]],
                 "p": self.places.cluster(srcs, target_level)}
            if base:
                self.ref_npc(base)
            c = counts.get("n%d" % (base or 0))
            if c:
                o["c"] = c
            if isinstance(e[2], str):
                o["x"] = e[2]
            out.append(o)
        for entry in obj[0] or ():
            e = _list(entry, 2)
            if not isinstance(e[0], (int, float)):
                continue
            nid = int(e[0])
            if not self.ref_npc(nid):
                continue
            o = {"t": "use" if cast else "kill", "id": ["n", nid],
                 "p": self.places.cluster([("n%d" % nid, self.q.npcs[nid].get("spawns"))], target_level)}
            if counts.get("n%d" % nid):
                o["c"] = counts["n%d" % nid]
            if isinstance(e[1], str):
                o["x"] = e[1]
            out.append(o)
        for entry in obj[1] or ():
            e = _list(entry, 2)
            if not isinstance(e[0], (int, float)):
                continue
            oid = int(e[0])
            if not self.ref_object(oid):
                continue
            o = {"t": "object", "id": ["o", oid],
                 "p": self.places.cluster([("o%d" % oid, self.q.objects[oid].get("spawns"))], self.level_of)}
            if counts.get("o%d" % oid):
                o["c"] = counts["o%d" % oid]
            if isinstance(e[1], str):
                o["x"] = e[1]
            out.append(o)
        for entry in obj[2] or ():
            e = _list(entry, 2)
            if not isinstance(e[0], (int, float)):
                continue
            iid = int(e[0])
            if iid == src_item:
                continue
            self.ref_item(iid)
            srcs, yields = self._item_sources(iid)
            o = {"t": "item", "id": ["i", iid], "p": self.places.cluster(srcs, self.level_of)}
            if yields:
                o["y"] = self._yields(yields)
            if counts.get("i%d" % iid):
                o["c"] = counts["i%d" % iid]
            if isinstance(e[1], str):
                o["x"] = e[1]
            out.append(o)
        if obj[3]:
            rep = _list(obj[3], 2)
            out.append({"t": "rep", "id": ["f", rep[0]], "c": rep[1], "p": []})
        for entry in obj[5] or ():
            e = _list(entry, 3)
            if isinstance(e[0], (int, float)):
                o = {"t": "spell", "id": ["s", int(e[0])], "p": []}
                if isinstance(e[1], str):
                    o["x"] = e[1]
                out.append(o)
        trig = rec.get("triggerEnd")
        if isinstance(trig, (list, tuple)) and len(trig) >= 2 and trig[1]:
            o = {"t": "explore", "p": self.places.single(trig[1])}
            if isinstance(trig[0], str):
                o["x"] = trig[0]
            out.append(o)
        for entry in rec.get("extraObjectives") or ():
            e = _list(entry, 5)
            if isinstance(e[0], (dict, list)) and e[0]:
                o = {"t": "hint", "p": self.places.single(e[0])}
                if isinstance(e[2], str):
                    o["x"] = e[2]
                if isinstance(e[3], (int, float)):
                    o["i"] = int(e[3])
                out.append(o)
        return out

    # ------------------------------------------------------------------ travel
    def travel(self, nodes, paths):
        """Flight masters and inns of this faction, with their taxi node."""
        flights, inns = [], []
        for nid, rec in self.q.npcs.items():
            flags = rec.get("npcFlags") or 0
            if self.faction not in (rec.get("friendlyToFaction") or "") or not rec.get("spawns"):
                continue
            is_flight = flags & NPC_FLAG_FLIGHT
            is_inn = (rec.get("subName") or "") == "Innkeeper"
            if not is_flight and not is_inn:
                continue
            pts, _ = self.places.points(rec["spawns"])
            pts = [p for p in pts if not p[5]]
            if not pts:
                continue
            p = pts[0]
            self.ref_npc(nid)
            place = self.places.single({p[2]: [[p[3], p[4]]]})
            if is_inn:
                inns.append([nid, place[0]])
            if is_flight:
                cont = self.w.continent(p[2])
                best = None
                for node, n in nodes.items():
                    if n["c"] != cont:
                        continue
                    d = math.hypot(n["x"] - p[0], n["y"] - p[1])
                    if d < 200 and (best is None or d < best[0]):
                        best = (d, node)
                if best:
                    flights.append([best[1], nid, place[0]])
        transports = []
        stops = self.w.transport_stops(set(t[0] for t in TRANSPORTS))
        for pid, kind, factions, zones, seconds in TRANSPORTS:
            if self.faction not in factions:
                continue
            ends = []
            for node, cont, x, y in stops.get(pid, []):
                zone = zones.get(node)
                if zone and self.w.has_zone(zone):
                    zx, zy = self.w.to_zone(zone, x, y)
                    ends.append(self.places.add(self.places._rec(zone, round(zx, 2), round(zy, 2), x, y)))
            if len(ends) == 2:
                transports.append([pid, kind, seconds, ends[0], ends[1]])
        known = set(f[0] for f in flights)
        out_nodes = {}
        for f in flights:
            n = nodes[f[0]]
            rec = {"n": n["n"]}
            if n["de"]:
                rec["de"] = n["de"]
            out_nodes[f[0]] = rec
        return {"flight": sorted(flights), "nodes": out_nodes,
                "paths": [list(p) for p in paths if p[0] in known and p[1] in known],
                "inns": sorted(inns), "transports": transports}
