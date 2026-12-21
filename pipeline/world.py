"""Geography from the game tables: zone bounds, zone percent <-> world yards, flight points and paths.

QuestieDB stores positions as percent of a zone map, keyed by AreaTable id (for example 14 = Durotar).
UiMapAssignment gives the world rectangle of each zone map, so a point can be turned into yards and
distances between zones become comparable.
"""
import math
import re

from . import fetch


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


class World(object):
    def __init__(self, build):
        self.build = build
        self.area = {}          # area id -> {"n", "de", "map", "parent"}
        for r in fetch.read_csv(build, "AreaTable", "enUS"):
            self.area[_i(r["ID"])] = {"n": r["AreaName_lang"], "de": "", "map": _i(r["ContinentID"]),
                                      "parent": _i(r["ParentAreaID"])}
        for r in fetch.read_csv(build, "AreaTable", "deDE"):
            a = self.area.get(_i(r["ID"]))
            if a is not None and r["AreaName_lang"] and r["AreaName_lang"] != a["n"]:
                a["de"] = r["AreaName_lang"]
        self.instance_maps = set()
        for r in fetch.read_csv(build, "Map", "enUS"):
            if _i(r.get("InstanceType")) in (1, 2):
                self.instance_maps.add(_i(r["ID"]))
        # zone map rectangle: first assignment of an area on a continent (map 0 or 1), order index 0
        self.bounds = {}        # area id -> (min x, min y, max x, max y, continent, uiMapID)
        for r in fetch.read_csv(build, "UiMapAssignment", "enUS"):
            area, cont = _i(r["AreaID"]), _i(r["MapID"])
            if not area or r["OrderIndex"] != "0" or area in self.bounds or cont not in (0, 1):
                continue
            minx, miny, maxx, maxy = _f(r["Region_0"]), _f(r["Region_1"]), _f(r["Region_3"]), _f(r["Region_4"])
            if maxx - minx < 1 or maxy - miny < 1:
                continue
            self.bounds[area] = (minx, miny, maxx, maxy, cont, _i(r["UiMapID"]))

    # ------------------------------------------------------------------ coordinates
    def has_zone(self, area):
        return area in self.bounds

    def ui_map(self, area):
        b = self.bounds.get(area)
        return b[5] if b else 0

    def continent(self, area):
        b = self.bounds.get(area)
        return b[4] if b else self.area.get(area, {}).get("map", -1)

    def to_world(self, area, zx, zy):
        """Zone percent -> (x, y) world yards, or None."""
        b = self.bounds.get(area)
        if not b:
            return None
        minx, miny, maxx, maxy = b[:4]
        return (maxx - zy / 100.0 * (maxx - minx), maxy - zx / 100.0 * (maxy - miny))

    def to_zone(self, area, x, y):
        minx, miny, maxx, maxy = self.bounds[area][:4]
        return ((maxy - y) / (maxy - miny) * 100.0, (maxx - x) / (maxx - minx) * 100.0)

    def zone_at(self, cont, x, y, candidates=None):
        """The smallest zone rectangle on `cont` containing the point (cities win over the zone around them)."""
        best = None
        for area in (candidates if candidates is not None else self.bounds):
            b = self.bounds.get(area)
            if b and b[4] == cont and b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                size = (b[2] - b[0]) * (b[3] - b[1])
                if best is None or size < best[0]:
                    best = (size, area)
        return best[1] if best else 0

    def name(self, area):
        a = self.area.get(area)
        return (a["n"], a["de"]) if a else ("", "")

    # ------------------------------------------------------------------ flight
    def flight_nodes(self):
        """{node id: {"n", "de", "c": continent, "x", "y"}} for the Classic continents."""
        out = {}
        for r in fetch.read_csv(self.build, "TaxiNodes", "enUS"):
            cont = _i(r["ContinentID"])
            if cont not in (0, 1):
                continue
            out[_i(r["ID"])] = {"n": r["Name_lang"], "de": "", "c": cont, "x": _f(r["Pos_0"]), "y": _f(r["Pos_1"])}
        for r in fetch.read_csv(self.build, "TaxiNodes", "deDE"):
            n = out.get(_i(r["ID"]))
            if n is not None and r["Name_lang"] != n["n"]:
                n["de"] = r["Name_lang"]
        return out

    def flight_paths(self, nodes, speed=32.0):
        """[(from node, to node, seconds)] for direct paths between known nodes, length from the path points."""
        pts = {}
        for r in fetch.read_csv(self.build, "TaxiPathNode", "enUS"):
            pts.setdefault(_i(r["PathID"]), []).append((_i(r["NodeIndex"]), _f(r["Loc_0"]), _f(r["Loc_1"]),
                                                        _f(r["Loc_2"])))
        out = []
        for r in fetch.read_csv(self.build, "TaxiPath", "enUS"):
            a, b, pid = _i(r["FromTaxiNode"]), _i(r["ToTaxiNode"]), _i(r["ID"])
            if a not in nodes or b not in nodes or pid not in pts:
                continue
            p = sorted(pts[pid])
            length = sum(math.dist(p[i][1:], p[i + 1][1:]) for i in range(len(p) - 1))
            out.append((a, b, round(length / speed)))
        return sorted(out)

    def transport_stops(self, path_ids):
        """{path id: [(node index, continent, x, y)]}: the stops (nodes with a delay) of transport paths."""
        out = {}
        for r in fetch.read_csv(self.build, "TaxiPathNode", "enUS"):
            pid = _i(r["PathID"])
            if pid in path_ids and _i(r["Delay"]) > 0:
                out.setdefault(pid, []).append((_i(r["NodeIndex"]), _i(r["ContinentID"]), _f(r["Loc_0"]),
                                                _f(r["Loc_1"])))
        return {k: sorted(v) for k, v in out.items()}


DUNGEON_LINE = re.compile(r"^\s*\[(\d+)\]\s*=\s*\{\"([^\"]*)\",\s*(\{[^}]*\}|nil),\s*(\d+),\s*\{(.*)\}\},?")
ENTRANCE = re.compile(r"\{(\d+),\s*([0-9.]+),\s*([0-9.]+)\}")


def read_dungeons(path):
    """QuestieDB support/Forever/Zones/dungeons.lua, read line by line as text (never run).

    Returns {dungeon area id: {"n": name, "alt": [area ids], "zone": parent area, "at": [(area, x, y)]}}.
    """
    out = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            m = DUNGEON_LINE.match(line)
            if not m:
                continue
            alt = [int(x) for x in re.findall(r"\d+", m.group(3))] if m.group(3) != "nil" else []
            at = [(int(a), float(x), float(y)) for a, x, y in ENTRANCE.findall(m.group(5))]
            out[int(m.group(1))] = {"n": m.group(2), "alt": alt, "zone": int(m.group(4)), "at": at}
    return out
