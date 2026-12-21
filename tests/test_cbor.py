import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import cbor  # noqa: E402
from tests.cbor_enc import dumps  # noqa: E402


class CborTest(unittest.TestCase):
    def test_integers(self):
        for v in (0, 1, 23, 24, 255, 256, 65535, 65536, 2 ** 32, 2 ** 40 + 5, -1, -24, -25, -1000):
            self.assertEqual(cbor.loads(dumps(v)), v)

    def test_strings_and_bytes(self):
        self.assertEqual(cbor.loads(dumps("Gr\u00fc\u00dfe")), "Gr\u00fc\u00dfe")
        self.assertEqual(cbor.loads(dumps(b"abc")), b"abc")
        self.assertIsInstance(cbor.loads(dumps(b"abc")), bytes)

    def test_containers_and_simple(self):
        v = {1: [1, None, True, False], 2: {3: "x"}}
        self.assertEqual(cbor.loads(dumps(v)), v)
        self.assertIsNone(cbor.loads(b"\xf7"))  # undefined

    def test_floats(self):
        self.assertEqual(cbor.loads(b"\xf9\x3c\x00"), 1.0)
        self.assertEqual(cbor.loads(b"\xf9\xc4\x00"), -4.0)
        self.assertEqual(cbor.loads(b"\xf9\x7c\x00"), math.inf)
        self.assertTrue(math.isnan(cbor.loads(b"\xf9\x7e\x00")))
        self.assertAlmostEqual(cbor.loads(b"\xfa\x3f\xc0\x00\x00"), 1.5)
        self.assertEqual(cbor.loads(dumps(12.345678901234)), 12.345678901234)

    def test_indefinite(self):
        self.assertEqual(cbor.loads(b"\x9f\x01\x02\xff"), [1, 2])
        self.assertEqual(cbor.loads(b"\xbf\x01\x02\x03\x04\xff"), {1: 2, 3: 4})
        self.assertEqual(cbor.loads(b"\x7f\x61a\x61b\xff"), "ab")
        self.assertEqual(cbor.loads(b"\x5f\x41a\x41b\xff"), b"ab")

    def test_tags_are_skipped(self):
        self.assertEqual(cbor.loads(b"\xc1\x1a\x51\x4b\x67\xb0"), 1363896240)
        self.assertEqual(cbor.loads(b"\xd9\xd9\xf7\x82\x01\x02"), [1, 2])

    def test_depth_limit(self):
        ok = b"\x81" * 60 + b"\x00"
        cbor.loads(ok)
        with self.assertRaises(ValueError):
            cbor.loads(b"\x81" * 100 + b"\x00")

    def test_malformed(self):
        for bad in (b"", b"\x18", b"\x62a", b"\x9b\xff\xff\xff\xff\xff\xff\xff\xff", b"\x5a\xff\xff\xff\xff",
                    b"\x82\x01", b"\xff", b"\x00\x00", b"\x1c", b"\x9f\x01", b"\xa1\x81\x01\x02",
                    b"\x62\xff\xfe", b"\xb9\xff\xff"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                cbor.loads(bad)

    def test_length_not_larger_than_input(self):
        with self.assertRaises(ValueError):
            cbor.loads(b"\x5a\x00\x10\x00\x00" + b"x" * 10)


if __name__ == "__main__":
    unittest.main()
