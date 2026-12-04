"""tools/apt/movie.py on a movie made here: one frame with an action and one placed clip."""
import struct
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent.parent / "tools" / "apt")]
from movie import ACTION, END, GET_URL2, PLACE, PUSH_ONE, PUSH_STRING, SET_STRING, Movie  # noqa: E402


def build():
    b = bytearray(64)
    def add(data):
        b.extend(bytes(-len(b) % 4)); at = len(b); b.extend(data); return at
    text, ids = add(b"B\0"), add(struct.pack("<2I", 0, 1))
    # constant table of 2, branch over one instruction, end
    action = add(b"\x88\0\0\0" + struct.pack("<II", 2, ids) + b"\x9d\0\0\0" + struct.pack("<i", 1) + bytes([PUSH_ONE, END]))
    clip = add(b"\x96\0\0\0" + struct.pack("<II", 1, ids) + bytes([SET_STRING, 0, 0, 0]) + struct.pack("<I", text) + bytes([END]))
    name = add(b"r_1\0")
    table = add(struct.pack("<3I", 1, 0, clip)); acts = add(struct.pack("<2I", 1, table))
    item_a = add(struct.pack("<2I", ACTION, action))
    item_p = add(struct.pack("<3I", PLACE, 6, 7) + struct.pack("<I6f", 3, 1, 0, 0, 1, 10, 20)[:28] + struct.pack("<2IfIiI", 0xFFFFFFFF, 0, 0.0, name, -1, acts))
    assert len(b) - item_p == 64
    pointers = add(struct.pack("<2I", item_a, item_p)); frames = add(struct.pack("<2I", 2, pointers)); chars = add(struct.pack("<I", 0))
    movie = add(struct.pack("<8I", 9, 0x09876543, 1, frames, 0, 1, chars, 0))
    const = bytes(0x14) + struct.pack("<3I", movie, 2, 0) + struct.pack("<4I", 1, 0x30, 4, 99) + b"hello\0"
    return bytes(b), const, action


class AptMovie(unittest.TestCase):
    def setUp(self):
        apt, const, self.action = build()
        self.apt, self.m = apt, Movie(apt, const)

    def test_reads(self):
        self.assertEqual(self.m.constants, ["hello", 99])
        kinds = [i.kind for i in self.m.all_items()]
        self.assertEqual(kinds, [ACTION, PLACE])
        (p,) = self.m.placed("r_1")
        self.assertEqual(list(self.m.strings(self.m.code(self.m.u(self.m.clip_code(p)[0]))).values()), ["B"])

    def test_appended_code_keeps_everything_before_it(self):
        item = next(self.m.all_items())
        before = [(o.op, o.end - o.at) for o in self.m.code(self.action)]
        self.m.append_code(item, [(PUSH_STRING, "x?y=1"), (PUSH_ONE, None), (GET_URL2, None)])
        ops = self.m.code(self.m.u(item.at + 4))
        self.assertEqual([(o.op, o.end - o.at) for o in ops[:len(before) - 1]], before[:-1])
        self.assertEqual([o.op for o in ops[len(before) - 1:]], [PUSH_STRING, PUSH_ONE, GET_URL2, END])
        self.assertEqual(self.m.string(self.m.u(ops[-4].arg)), "x?y=1")
        self.assertEqual(self.m.save()[:item.at + 4], self.apt[:item.at + 4])  # only the pointer to the code changed

    def test_place_copy_shares_no_table(self):
        (p,) = self.m.placed("r_1")
        new = self.m.place_copy(p, x=99.0, depth=8, strings={"B": "Circle"})
        (frame,) = self.m._frames(self.m.movie)
        self.assertEqual([i.at for i in self.m.items(frame)][1:], [p.at, new.at])
        a, b = (self.m.code(self.m.u(self.m.clip_code(i)[0])) for i in (p, new))
        self.assertEqual([o.op for o in a], [o.op for o in b])
        self.assertNotEqual(self.m.u(a[0].arg + 4), self.m.u(b[0].arg + 4))
        self.assertEqual(list(self.m.strings(b).values()), ["Circle"])
        self.assertEqual(self.m.float(new.at + 32), 99.0)
        self.assertEqual(self.m.float(p.at + 32), 10.0)
        with self.assertRaises(ValueError): self.m.place_copy(p, strings={"nothing": "x"})


if __name__ == "__main__":
    unittest.main()
