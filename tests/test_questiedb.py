import base64
import io
import os
import sys
import tempfile
import unittest
import zlib
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import questiedb  # noqa: E402
from pipeline.questiedb import QuestieDB, QuestieDBError  # noqa: E402
from tests.cbor_enc import dumps  # noqa: E402


def b64(v):
    return base64.b64encode(dumps(v)).decode()


def b64z(v):
    return base64.b64encode(zlib.compress(dumps(v), 9)).decode()


QUEST_META = """
local meta = {
  fieldCount = 6,
  keys = {
    -- name
    ['name'] = 1,
    ['startedBy'] = 2,
    ['requiredLevel'] = 3,
    ['questLevel'] = 4,
    ['objectivesText'] = 5,
    ['reputationReward'] = 6,
  },
  types = {
[1]='string', [2]='table', [3]='number', [4]='number', [5]='table', [6]='table'
  },
  structures = {
[2]='questgivers', [5]='stringarray', [6]='reputationpairs'
  },
}
"""
NPC_META = """
local meta = {
  fieldCount = 2,
  keys = {
    ['name'] = 1,
    ['spawns'] = 2,
  },
  types = {
[1]='string', [2]='table'
  },
  structures = {

  },
}
"""
SIMPLE_META = """
local meta = {
  fieldCount = 1,
  keys = {
    ['name'] = 1,
  },
  types = {
[1]='string'
  },
  structures = {
  },
}
"""
METAS = {"questMeta.lua": QUEST_META, "npcMeta.lua": NPC_META, "objectMeta.lua": SIMPLE_META,
         "itemMeta.lua": SIMPLE_META}


def make_toc(extra=None, contract="7", flavor="Forever"):
    kv = {
        "X-Contract-Version": contract,
        "X-Flavor": flavor,
        "X-BUILD-COMMIT": "a" * 40,
        "X-Quest-IDS": b64z([2, 788, 79007]),
        "X-Npc-IDS": b64z([3143]),
        "X-Object-IDS": b64z([]),
        "X-Item-IDS": b64z([6948]),
        # quest 2: scalar row as a map, byte-string keys and values, sparse startedBy map, mask bit for 2 and 5
        "X-Quest-2-S": b64({1: b"First", 3: 1, 4: 5, b"p": 2 + 16}),
        "X-Quest-2-2": b64({3: [16305]}),
        "X-Quest-2-5": b64([b"Do it"]),
        # quest 788: scalar row as a list (positions 1..4), no tables
        "X-Quest-788-S": b64([b"Cutting Teeth", None, 1, 2]),
        # quest 79007: only a table (reputation pairs)
        "X-Quest-79007-S": b64({b"p": 32}),
        "X-Quest-79007-6": b64([[76, 100], [530, 100]]),
        "X-Npc-3143-S": b64({1: b"Gornek", b"p": 2}),
        # spawns keep int keys even when they look like a list
        "X-Npc-3143-2": b64({1: [[10.5, 20.25]], 14: [[1.0, 2.0]]}),
        "X-Item-6948-S": b64({1: b"Hearthstone"}),
    }
    big = b64({b"x": b"y" * 300})
    kv["X-Quest-2-6"] = "~3~"
    kv["X-Quest-2-6-1"] = big[:100]
    kv["X-Quest-2-6-2"] = big[100:200]
    kv["X-Quest-2-6-3"] = big[200:]
    kv["X-Quest-2-S"] = b64({1: b"First", 3: 1, 4: 5, b"p": 2 + 16 + 32})
    kv["X-l10n-Version"] = "1"
    kv["X-l10n-deDE-Quest"] = b64z([{1: b"Erste", 3: b"Scharfe Z\xc3\xa4hne"}, {1: [b"Tu es"], 3: [b"A", b"B"]}])
    kv["X-l10n-deDE-Npc"] = b64z([[b"Gornek DE"]])
    kv["X-l10n-deDE-Item"] = b64z([[b"Ruhestein"]])
    kv["X-l10n-deDE-Object"] = b64z([[]])
    if extra:
        kv.update(extra)
    lines = ["## Interface: 16001", "## Title: test", ""]
    lines += ["## %s: %s" % (k, v) for k, v in kv.items()]
    lines += ["", "src\\config.lua"]
    return "\n".join(lines) + "\n"


def write_tree(folder, toc, xp=None):
    os.makedirs(os.path.join(folder, "src", "meta"))
    with open(os.path.join(folder, questiedb.TOC_NAME), "w", encoding="utf-8") as fh:
        fh.write(toc)
    for name, text in METAS.items():
        with open(os.path.join(folder, "src", "meta", name), "w", encoding="utf-8") as fh:
            fh.write(text)
    if xp:
        d = os.path.join(folder, "support", "Forever", "QuestXP")
        os.makedirs(d)
        for name, text in xp.items():
            with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                fh.write(text)


XP_CLASSIC = "QuestXP.db = {\n  [2] = {30, 2450}, -- c\n  [788] = {2, 170}, -- c\n  [837] = {10, 630},\n}\n"
XP_TRACES = "QuestXP.db[788] = {2, 175}\nQuestXP.db[79007] = {22, 1750}\n"


class QuestieDBTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = os.path.join(self.tmp.name, "db")

    def db(self, **kw):
        write_tree(self.folder, make_toc(**kw), {"xpDB-classic.lua": XP_CLASSIC, "xpDB-traces.lua": XP_TRACES})
        return QuestieDB(self.folder)

    def test_ids_and_scalar_map(self):
        db = self.db()
        self.assertEqual(sorted(db.quests), [2, 788, 79007])
        q = db.quests[2]
        self.assertEqual(q["name"], "First")
        self.assertEqual(q["requiredLevel"], 1)
        self.assertEqual(q["questLevel"], 5)
        self.assertNotIn("p", q)

    def test_scalar_list(self):
        q = self.db().quests[788]
        self.assertEqual(q, {"name": "Cutting Teeth", "requiredLevel": 1, "questLevel": 2})

    def test_presence_mask_only_reads_marked_tables(self):
        q = self.db().quests[79007]
        self.assertEqual(q, {"reputationReward": [[76, 100], [530, 100]]})
        self.assertNotIn("startedBy", q)

    def test_sparse_map_becomes_list(self):
        self.assertEqual(self.db().quests[2]["startedBy"], [None, None, [16305]])

    def test_chunked_value(self):
        self.assertEqual(self.db().quests[2]["reputationReward"], {"x": "y" * 300})

    def test_text_tables(self):
        self.assertEqual(self.db().quests[2]["objectivesText"], ["Do it"])

    def test_coordinate_map_keeps_int_keys(self):
        n = self.db().npcs[3143]
        self.assertEqual(n["name"], "Gornek")
        self.assertEqual(n["spawns"], {1: [[10.5, 20.25]], 14: [[1.0, 2.0]]})

    def test_items_and_empty_objects(self):
        db = self.db()
        self.assertEqual(db.items, {6948: {"name": "Hearthstone"}})
        self.assertEqual(db.objects, {})

    def test_xp_traces_win(self):
        xp = self.db().xp
        self.assertEqual(xp[2], (30, 2450))
        self.assertEqual(xp[788], (2, 175))
        self.assertEqual(xp[79007], (22, 1750))
        self.assertEqual(xp[837], (10, 630))

    def test_xp_missing_files(self):
        write_tree(self.folder, make_toc())
        self.assertEqual(QuestieDB(self.folder).xp, {})

    def test_names(self):
        db = self.db()
        self.assertEqual(db.locales(), ["deDE"])
        n = db.names["deDE"]
        self.assertEqual(n["Quest"][2], {"name": "Erste", "objectivesText": ["Tu es"]})
        self.assertEqual(n["Quest"][79007], {"name": "Scharfe Z\u00e4hne", "objectivesText": ["A", "B"]})
        self.assertNotIn(788, n["Quest"])
        self.assertEqual(n["Npc"][3143], "Gornek DE")
        self.assertEqual(n["Item"][6948], "Ruhestein")
        with self.assertRaises(KeyError):
            db.names["xxXX"]

    def test_wrong_contract_version(self):
        write_tree(self.folder, make_toc(contract="5"))
        with self.assertRaises(QuestieDBError) as ctx:
            QuestieDB(self.folder)
        self.assertIn("contract", str(ctx.exception))

    def test_wrong_flavor(self):
        write_tree(self.folder, make_toc(flavor="Vanilla"))
        with self.assertRaises(QuestieDBError):
            QuestieDB(self.folder)

    def test_missing_chunk(self):
        write_tree(self.folder, make_toc({"X-Quest-2-6": "~4~"}))
        with self.assertRaises(QuestieDBError):
            QuestieDB(self.folder).quests

    def test_corrupt_id_list(self):
        write_tree(self.folder, make_toc({"X-Quest-IDS": "!!!!"}))
        with self.assertRaises(QuestieDBError):
            QuestieDB(self.folder).quests

    def test_schema_parser(self):
        s = questiedb.parse_schema(QUEST_META, "Quest")
        self.assertEqual(s["names"][2], "startedBy")
        self.assertEqual(s["types"][5], "table")
        self.assertEqual(s["structures"][2], "questgivers")
        self.assertEqual(s["count"], 6)


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = os.path.join(self.tmp.name, "out")
        os.makedirs(self.out)

    def good(self):
        files = {"QuestieDB/QuestieDB_Forever.toc": make_toc()}
        for name, text in METAS.items():
            files["QuestieDB/src/meta/" + name] = text
        return files

    def test_extracts_only_expected_files(self):
        files = self.good()
        files["QuestieDB/support/Forever/QuestXP/xpDB-classic.lua"] = XP_CLASSIC
        files["QuestieDB/support/Forever/Zones/dungeons.lua"] = "return {}"
        files["QuestieDB/src/read/baked.lua"] = "evil()"
        files["QuestieDB/support/Forever/DropTables/x.lua"] = "x"
        written = questiedb.extract_zip(make_zip(files), self.out)
        self.assertIn("QuestieDB_Forever.toc", written)
        self.assertIn("support/Forever/QuestXP/xpDB-classic.lua", written)
        self.assertIn("support/Forever/Zones/dungeons.lua", written)
        self.assertFalse(os.path.exists(os.path.join(self.out, "src", "read")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "support", "Forever", "DropTables")))

    def test_missing_expected_file(self):
        files = self.good()
        del files["QuestieDB/src/meta/npcMeta.lua"]
        with self.assertRaises(QuestieDBError):
            questiedb.extract_zip(make_zip(files), self.out)
        with self.assertRaises(QuestieDBError):
            questiedb.extract_zip(make_zip({"QuestieDB/readme.txt": "x"}), self.out)

    def test_zip_slip_is_ignored(self):
        files = self.good()
        files["QuestieDB/src/meta/../../../evil.lua"] = "x"
        files["../evil.lua"] = "x"
        files["QuestieDB/support/Forever/Zones/../../../../evil2.lua"] = "x"
        files["/abs/evil.lua"] = "x"
        files["QuestieDB/src/meta/..\\evilMeta.lua"] = "x"
        written = questiedb.extract_zip(make_zip(files), self.out)
        self.assertFalse(any("evil" in w for w in written))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "evil.lua")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "evil2.lua")))

    def test_not_a_zip(self):
        with self.assertRaises(QuestieDBError):
            questiedb.extract_zip(b"not a zip", self.out)

    def test_find_artifact(self):
        meta = {"releases": [], "questiedb": {"artifacts": [{"file": "a.zip", "sha256": "x"}, {"file": "b.zip"}]}}
        self.assertEqual(questiedb._find_artifact(meta, "b.zip"), {"file": "b.zip"})
        self.assertIsNone(questiedb._find_artifact(meta, "c.zip"))


if __name__ == "__main__":
    unittest.main()
