import os
import sqlite3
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


class TextTest(unittest.TestCase):
    def test_count_right_before_the_name(self):
        text = ["Slay 8 Dalaran Wizards and 6 Dalaran Watchers for Shadow Priest Allister in the Sepulcher."]
        self.assertEqual(quests.count_in_text("Dalaran Wizard", text), 8)
        self.assertEqual(quests.count_in_text("Dalaran Watcher", text), 6)
        self.assertIsNone(quests.count_in_text("Shadow Priest Allister", text))
        self.assertEqual(quests.count_in_text("Shadowhorn Stag", ["Kill 6 Shadowhorn Stag and 6 Ashenvale Bear and"]), 6)
        self.assertEqual(quests.count_in_text("Dark Iron Spy", ["Slay 10 Dark Iron Spies in Dun Morogh."]), 10)
        self.assertEqual(quests.count_in_text("Ice Claw Bear", ["Use the Taming Rod to tame an Ice Claw Bear."]), 1)
        self.assertEqual(quests.count_in_text("Hillsbrad Councilman", ["and 5 Hillsbrad Councilmen."]), 5)

    def test_count_of_a_longer_name_is_not_taken(self):
        text = ["Slay 20 Plaguehound Runts, 5 Plaguehounds and 5 Frenzied Plaguehounds."]
        names = ["Plaguehound", "Plaguehound Runt", "Frenzied Plaguehound"]
        self.assertEqual([quests.count_in_text(n, text, names) for n in names], [5, 20, 5])

    def test_what_the_text_says_about_a_target(self):
        kill = ["Kill Magistrate Burnside and 5 Hillsbrad Councilmen.  Destroy the Hillsbrad Proclamation."]
        self.assertEqual(quests.act_in_text("Magistrate Burnside", kill), "kill")
        self.assertEqual(quests.act_in_text("Hillsbrad Councilman", kill), "kill")
        self.assertEqual(quests.act_in_text("Lazy Peon", ["Use the Foreman's Blackjack on Lazy Peons when they sleep."]),
                         "useitem")
        self.assertEqual(quests.act_in_text("Morbent Fel", ["Use Morbent's Bane on Morbent Fel, kill Morbent Fel, then"]),
                         "kill")
        self.assertIsNone(quests.act_in_text("Isalien", ["Use the Brazier to summon forth the spirit of Isalien and slay her."]))
        self.assertEqual(quests.act_in_text("Katherine the Pure", ["Speak with Katherine the Pure."]), "talk")
        self.assertIsNone(quests.act_in_text("Fillion Flamebreeze", ["Keep searching.  Find Fillion Flamebreeze."]))


class FakeDB(object):
    names = {}
    xp = {}

    def __init__(self, quest, npcs, items=()):
        self.quests, self.npcs, self.objects = {1: quest}, npcs, {}
        self.items = dict(items)


def npc(name, friendly=None, level=5):
    return {"name": name, "minLevel": level, "maxLevel": level, "friendlyToFaction": friendly, "spawns": {14: [[10, 10]]}}


class ActTest(unittest.TestCase):
    """Acts without vmangos: icon, text, item of the quest giver, faction, overrides."""

    def act(self, name, friendly, icon, text, item=None, acts=(), qid=1):
        quest = {"name": "Q", "questLevel": 5, "startedBy": [[9]], "finishedBy": [[9]], "objectivesText": [text],
                 "objectives": [[[7, None, icon]]], "sourceItemId": item}
        db = FakeDB(quest, {7: npc(name, friendly), 9: npc("Giver", "H")}, {50: {"name": "Rod", "class": 12}})
        b = quests.FactionBuilder(db, None, FakeWorld(), {}, "H", (), acts).build()
        o = b.quests[1]["o"][0]
        return o.get("a", {"kill": "kill", "use": "use"}[o["t"]]), o.get("u"), b

    def test_neutral_creatures_are_killed(self):
        self.assertEqual(self.act("Dalaran Wizard", "AH", 0, "Slay 8 Dalaran Wizards.")[0], "kill")
        self.assertEqual(self.act("Plainstrider", "AH", 0, "Bring back beaks.")[0], "kill")

    def test_own_faction_to_fight(self):
        self.assertEqual(self.act("Calvin Montague", "H", 0, "Defeat Calvin Montague in Deathknell.")[0], "kill")

    def test_icons(self):
        self.assertEqual(self.act("Beaten Corpse", "H", 5, "Find Mankrik's wife.")[0], "talk")
        self.assertEqual(self.act("Aged Kodo", "AH", 17, "Bring five Tamed Kodos.", 50)[:2], ("useitem", 50))
        self.assertEqual(self.act("Grunt Kor'ja", "H", 17, "Find Grunt Kor'ja and heal her wounds.")[0], "talk")
        self.assertEqual(self.act("[DNT] Kill Credit", None, 3, "Look around.")[0], "explore")

    def test_text_against_icon_is_reported(self):
        act, _, b = self.act("Ridgeshade Lurker", None, 17, "Kill 6 Ridgeshade Lurkers.")
        self.assertEqual(act, "kill")
        self.assertEqual([(u[1], u[6]) for u in b.unsure], [(7, "Text und Symbol")])

    def test_override(self):
        acts = [{"quest": 1, "target": 7, "act": "useitem", "item": 50, "why": "read"}]
        act, item, b = self.act("Restless Soul", "AH", 0, "Free 15 Restless Souls.", 50, acts)
        self.assertEqual((act, item), ("useitem", 50))
        self.assertEqual(b.unsure, [])
        self.assertIn(50, b.items)

    def test_small_yields_never_become_zero(self):
        _, _, b = self.act("X", None, 0, "Slay X.")
        self.assertEqual(b._yields({"n1": 0.00021, "n2": 0.4804, "n3": None}), {"n1": 0.00021, "n2": 0.48})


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


class TemporaryGiverTest(unittest.TestCase):
    """A quest giver that only comes with a script or an event does not count beside one that is always there."""

    def starters(self, npcs):
        vm = sqlite3.connect(":memory:")
        vm.executescript("""
            create table creature_template (entry); create table gameobject_template (entry);
            create table creature (guid, id, id2, id3, id4, id5); create table gameobject (guid, id);
            create table game_event_creature (guid, event); create table game_event_gameobject (guid, event);
            insert into creature_template values (1855), (12126), (15731), (15766);
            insert into creature values (1, 1855, 0, 0, 0, 0), (2, 15731, 0, 0, 0, 0), (3, 15766, 0, 0, 0, 0);
            insert into game_event_creature values (2, 22), (3, -22);""")
        b = quests.FactionBuilder(FakeDB({"name": "Q"}, {}), vm, FakeWorld(), {}, "H", (), ())
        return b._without_temporary(npcs, [])[0]

    def test_scripted_giver_is_left_out(self):
        self.assertEqual(self.starters([1855, 12126]), [1855])

    def test_event_giver_is_left_out(self):
        self.assertEqual(self.starters([15731, 15766]), [15766])

    def test_unknown_giver_stays(self):
        self.assertEqual(self.starters([1855, 250000]), [1855, 250000])

    def test_nobody_is_left_out_without_a_permanent_one(self):
        self.assertEqual(self.starters([12126]), [12126])
        self.assertEqual(self.starters([12126, 250000]), [12126, 250000])


if __name__ == "__main__":
    unittest.main()
