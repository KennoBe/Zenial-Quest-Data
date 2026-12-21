import unittest

from pipeline import luatable as L


class LuaTableTest(unittest.TestCase):
    def test_scalars_and_nil(self):
        self.assertEqual(L.parse("{1,nil,true,false,-2.5,0x10}"), [1, None, True, False, -2.5, 16])

    def test_strings_and_escapes(self):
        self.assertEqual(L.parse(r"""{'Recruit\'s Shirt',"say \"hi\"\n",'\65\x42'}"""),
                         ["Recruit's Shirt", 'say "hi"\n', "AB"])

    def test_nested_and_keys(self):
        v = L.parse("{[25]={'a',{1,2}},[26]={'b'},name='x',[ 'k' ]=nil}")
        self.assertEqual(v[25], ["a", [1, 2]])
        self.assertEqual(v["name"], "x")
        self.assertIsNone(v["k"])

    def test_positional_with_trailing_nils(self):
        self.assertEqual(L.parse("{nil,nil,{16305},nil}"), [None, None, [16305], None])

    def test_comments_and_long_string(self):
        text = "-- header\nQuestieDB.itemData = [[return {\n[1] = {'a'}, -- c\n}]]\n"
        body = L.extract_long_string(text, "QuestieDB.itemData")
        self.assertEqual(L.parse_table(body), {1: ["a"]})

    def test_not_executed(self):
        for bad in ("{os.exit()}", "{x}", "{1,2", "{'a"):
            with self.assertRaises(L.LuaParseError):
                L.parse(bad)

    def test_depth_limit(self):
        with self.assertRaises(L.LuaParseError):
            L.parse("{" * 200 + "}" * 200)


if __name__ == "__main__":
    unittest.main()
