import os
import tempfile
import unittest

from pipeline import quests, world


class FakeWorld(object):
    """One zone (14) of 1000 x 1000 yards on continent 1."""

    def has_zone(self, area):
        return area == 14

    def ui_map(self, area):
        return 1411

    def continent(self, area):
        return 1

    def to_world(self, area, zx, zy):
        return (1000.0 - zy * 10.0, 1000.0 - zx * 10.0)

    def to_zone(self, area, x, y):
        return ((1000.0 - y) / 10.0, (1000.0 - x) / 10.0)

    def zone_at(self, cont, x, y, candidates=None):
        return 14


class PlacesTest(unittest.TestCase):
    def setUp(self):
        dungeons = {2437: {"n": "Ragefire Chasm", "alt": [], "zone": 14, "at": [(14, 50.0, 50.0)]}}
        self.p = quests.Places(FakeWorld(), dungeons)

    def test_points_from_map_and_from_array(self):
        a, _ = self.p.points({14: [[10, 20]]})
        self.assertEqual(len(a), 1)
        # a spawn table keyed 1..n arrives as a list: position 13 is zone 14
        b, _ = self.p.points([None] * 13 + [[[10, 20]]])
        self.assertEqual(a, b)

    def test_unknown_zone_is_flagged(self):
        pts, unknown = self.p.points({999: [[1, 1]]})
        self.assertEqual(pts, [])
        self.assertTrue(unknown)

    def test_dungeon_spawns_become_the_entrance(self):
        pts, _ = self.p.points({2437: [[-1, -1]]})
        self.assertEqual(pts[0][2:], (14, 50.0, 50.0, 2437))

    def test_single_keeps_spread_points_only(self):
        idx = self.p.single({14: [[10, 10], [10.5, 10], [40, 40], [80, 80], [90, 90]]})
        self.assertEqual(len(idx), 3)                   # 10/10.5 are 5 yards apart: one kept; at most three

    def test_cluster_splits_camps_and_counts_sources(self):
        spawns = {14: [[10, 10], [11, 10], [10, 11], [60, 60], [61, 60]]}
        idx = self.p.cluster([("n1", spawns)], lambda key: (5, False))
        recs = [self.p.items[i] for i in idx]
        self.assertEqual([r["n"] for r in recs], [3, 2])
        self.assertEqual(recs[0]["s"], [["n1", 3]])
        self.assertEqual(recs[0]["lv"], 5)

    def test_equal_places_are_stored_once(self):
        a = self.p.single({14: [[10, 10]]})
        b = self.p.single({14: [[10, 10]]})
        self.assertEqual(a, b)
        self.assertEqual(len(self.p.items), 1)


class FactionTest(unittest.TestCase):
    def test_masks(self):
        orc = 2
        skyborne_horde = 8589934592
        self.assertTrue(quests.HORDE & orc and quests.HORDE & skyborne_horde)
        self.assertFalse(quests.ALLIANCE & orc or quests.ALLIANCE & skyborne_horde)


class DungeonFileTest(unittest.TestCase):
    def test_read_dungeons(self):
        text = ('local dungeons = {\n'
                '    [2437] = {"Ragefire Chasm",nil,1637,{{1637, 52.6, 49}}},\n'
                '    [491] = {"Razorfen Kraul",{1717},17,{{17, 42.9, 90.2}}}, -- quests are 1717\n'
                '}\n')
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dungeons.lua")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            got = world.read_dungeons(path)
        self.assertEqual(got[2437], {"n": "Ragefire Chasm", "alt": [], "zone": 1637, "at": [(1637, 52.6, 49.0)]})
        self.assertEqual(got[491]["alt"], [1717])


if __name__ == "__main__":
    unittest.main()
