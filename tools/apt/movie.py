#!/usr/bin/env python3
"""Edit one of the game's menu movies (EA APT, the bytes of a .apt file and its .const file) in place.

Nothing is decompiled: the bytes of the movie stay where they are. A change either overwrites an operand of the same size or
appends a changed copy of a structure to the end of the file and repoints what referred to it. No third-party converter is needed.

  m = Movie(apt, const)
  m.items(frame)            the things frame number `frame` of the main movie does (Item: kind, at)
  m.code(at)                the instructions of the action stream at `at` (Op: at, op, operand offset, end)
  m.place_copy(item, ...)   a copy of a placed clip with another position, depth and strings, put behind it in its frame
  m.append_code(item, b)    instructions put before the end of an action
  m.save()                  the new .apt bytes

Facts about the format (little-endian; every pointer is a byte offset in the .apt file): the .const file names the main movie's
offset at 0x14 and its constants (type, value) from 0x20. Instructions are one byte, then for some an operand, aligned to 4 for
those that carry words. Pointers are turned into addresses once when the game loads the movie, so a copy must own every table of
pointers it carries.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

# operand bytes by opcode: words are aligned to 4 first
WORDS = {0x81: 1, 0x83: 2, 0x87: 1, 0x88: 2, 0x8B: 1, 0x8C: 1, 0x8E: 7, 0x94: 1, 0x96: 2, 0x99: 1, 0x9B: 6, 0x9D: 1, 0x9F: 1, 0xA1: 1, 0xA4: 1,
         0xA5: 1, 0xA6: 1, 0xA7: 1, 0xB8: 1}
BYTES = {0xA2: 1, 0xA3: 2, 0xAE: 1, 0xAF: 1, 0xB0: 1, 0xB1: 1, 0xB2: 1, 0xB3: 1, 0xB4: 4, 0xB5: 1, 0xB6: 2, 0xB7: 4, 0xB9: 1}
STRING = {0xA1, 0xA4, 0xA5, 0xA6, 0xA7, 0x8B, 0x8C}  # the one word is a string
TABLE = {0x88, 0x96}                                 # count, pointer to that many constant numbers
FUNCTION2, FUNCTION, CONSTANTS = 0x8E, 0x9B, 0x88
END, PUSH_STRING, SET_STRING, PUSH_THIS, PUSH_ONE, GET_URL2 = 0x00, 0xA1, 0xA6, 0x70, 0x5A, 0x9A
PUSH_CONSTANT, PUSH_BYTE, CALL_METHOD_POP, NEW_ADD, NEW_EQUALS = 0xA2, 0xB5, 0xB2, 0x47, 0x49
ACTION, LABEL, PLACE, REMOVE, BACKGROUND, INIT_ACTION = 1, 2, 3, 4, 5, 8
PLACE_WORDS = 16  # words of a place item, its type first
PLACE_DEPTH, PLACE_TX, PLACE_TY, PLACE_NAME, PLACE_CLIP_ACTIONS = 2, 8, 9, 13, 15


@dataclass
class Item:
    kind: int
    at: int
    slot: int   # where the pointer to it is
    frame: int  # where the frame (count, pointer to pointers) is


@dataclass
class Op:
    at: int
    op: int
    arg: int
    end: int


class Movie:
    def __init__(self, apt: bytes, const: bytes):
        self.b = bytearray(apt)
        self.movie, self.constant_count = struct.unpack_from("<II", const, 0x14)
        self.constants = []
        for i in range(self.constant_count):
            kind, v = struct.unpack_from("<II", const, 0x20 + 8 * i)
            self.constants.append(const[v:const.index(b"\0", v)].decode("latin-1") if kind == 1 else v)

    def u(self, at):
        return struct.unpack_from("<I", self.b, at)[0]

    def put(self, at, v):
        struct.pack_into("<I", self.b, at, v & 0xFFFFFFFF)

    def put_float(self, at, v):
        struct.pack_into("<f", self.b, at, v)

    def float(self, at):
        return struct.unpack_from("<f", self.b, at)[0]

    def string(self, at):
        return self.b[at:self.b.index(0, at)].decode("latin-1")

    def append(self, data: bytes) -> int:
        self.b += bytes(-len(self.b) % 4)
        at = len(self.b)
        self.b += data
        return at

    def append_string(self, s: str) -> int:
        return self.append(s.encode("latin-1") + b"\0")

    # -- the main movie ------------------------------------------------------------------------------------------------------
    def frames(self):
        """(where the frame is) for every frame of the main movie; then of every sprite."""
        yield from self._frames(self.movie)
        for c in self.characters():
            if c and self.u(c) == 5:
                yield from self._frames(c)

    def _frames(self, clip):
        n, at = self.u(clip + 8), self.u(clip + 12)
        return [at + 8 * i for i in range(n)]

    def characters(self):
        n, at = self.u(self.movie + 20), self.u(self.movie + 24)
        return [self.u(at + 4 * i) for i in range(n)]

    def items(self, frame_at):
        n, at = self.u(frame_at), self.u(frame_at + 4)
        return [Item(self.u(self.u(at + 4 * i)), self.u(at + 4 * i), at + 4 * i, frame_at) for i in range(n)]

    def all_items(self):
        for f in self.frames():
            yield from self.items(f)

    def placed(self, name):
        """The items that place a clip under this name."""
        return [i for i in self.all_items() if i.kind == PLACE and self.u(i.at + 4 * PLACE_NAME) and self.string(self.u(i.at + 4 * PLACE_NAME)) == name]

    def clip_code(self, item):
        """Where each clip action of a placed clip points to its code."""
        a = self.u(item.at + 4 * PLACE_CLIP_ACTIONS)
        if item.kind != PLACE or not a: return []
        n, at = self.u(a), self.u(a + 4)
        return [at + 12 * i + 8 for i in range(n)]

    def action_code(self, item):
        return item.at + (8 if item.kind == INIT_ACTION else 4)

    # -- code ----------------------------------------------------------------------------------------------------------------
    def code(self, at) -> list[Op]:
        out, inside = [], at
        furthest = at  # no END stops the stream before the last place a branch or a function body reaches
        while True:
            op = self.b[at]
            arg = at + 1
            if op in WORDS:
                arg += -arg % 4
                end = arg + 4 * WORDS[op]
                if op in (0x99, 0x9D, 0xB8): furthest = max(furthest, end + struct.unpack_from("<i", self.b, arg)[0])
                if op == FUNCTION2: furthest = max(furthest, end + self.u(arg + 16))
                if op == FUNCTION: furthest = max(furthest, end + self.u(arg + 12))
            elif op in BYTES: end = arg + BYTES[op]
            elif op < 0x80 or op in (GET_URL2, 0x9E): end = arg
            else: raise ValueError(f"unknown instruction {op:#x} at {at:#x}")
            out.append(Op(at, op, arg, end))
            at = end
            if op == END and at > furthest: return out

    def find(self, ops, *want) -> list[int]:
        """Indexes where these instructions follow each other; each is an opcode or (opcode, value of its operand byte)."""
        hits = []
        for i in range(len(ops) - len(want) + 1):
            for w, o in zip(want, ops[i:]):
                if o.op != (w[0] if isinstance(w, tuple) else w) or isinstance(w, tuple) and self.b[o.arg] != w[1]: break
            else: hits.append(i)
        return hits

    def replace(self, first: Op, last: Op, code: bytes):
        """Other instructions of the same size in place of these; only for instructions without aligned operands."""
        assert all(o not in WORDS for o in (first.op, last.op)) and last.end - first.at == len(code), (last.end - first.at, len(code))
        self.b[first.at:last.end] = code

    def strings(self, ops):
        return {o.at: self.string(self.u(o.arg)) for o in ops if o.op in STRING}

    def _copy_stream(self, start, tail=b""):
        ops = self.code(start)
        body = bytes(self.b[start:ops[-1].at])
        at = self.append(bytes(start % 4) + body) + start % 4  # operands stay aligned
        return at

    def append_code(self, item: Item, instructions):
        """Put instructions ((opcode, operand), an operand is a string, a byte or None) before the end of an action."""
        where = self.action_code(item)
        self.put(where, self._with_tail(self.u(where), instructions))

    def _with_tail(self, start, instructions):
        texts = [self.append_string(a) if isinstance(a, str) else a for _, a in instructions]
        at = self._copy_stream(start)
        for (op, arg), v in zip(instructions, texts):
            self.b.append(op)
            if isinstance(arg, str):
                self.b += bytes(-len(self.b) % 4) + struct.pack("<I", v)
            elif v is not None: self.b.append(v)
        self.b.append(END)
        return at

    def _own_copy(self, start, strings):
        """A copy of a stream that shares nothing with it, with other strings ({old: new})."""
        ops = self.code(start)
        if any(o.op in (FUNCTION, FUNCTION2, 0x83) for o in ops): raise ValueError("copies of code with functions are not supported")
        at = self._with_tail(start, [])
        done = set()
        for o in ops:
            here = o.arg - start + at
            if o.op in STRING:
                old = self.string(self.u(here))
                if old in strings:
                    self.put(here, self.append_string(strings[old])); done.add(old)
            elif o.op in TABLE:
                n, p = self.u(here), self.u(here + 4)
                self.put(here + 4, self.append(bytes(self.b[p:p + 4 * n])))
        return at, done

    def place_copy(self, item: Item, *, x=None, depth=None, strings=None, behind: Item | None = None) -> Item:
        """Put a copy of a placed clip behind `behind` (or itself) in its frame. Returns the new item (give it as the next `behind`)."""
        assert item.kind == PLACE
        strings = strings or {}
        at = self.append(bytes(self.b[item.at:item.at + 4 * PLACE_WORDS]))
        if x is not None: self.put_float(at + 4 * PLACE_TX, x)
        if depth is not None: self.put(at + 4 * PLACE_DEPTH, depth)
        acts = self.u(item.at + 4 * PLACE_CLIP_ACTIONS)
        done = set()
        if acts:
            n, table = self.u(acts), self.u(acts + 4)
            table2 = self.append(bytes(self.b[table:table + 12 * n]))
            self.put(at + 4 * PLACE_CLIP_ACTIONS, self.append(struct.pack("<II", n, table2)))
            for k in range(n):
                code, d = self._own_copy(self.u(table + 12 * k + 8), strings)
                self.put(table2 + 12 * k + 8, code); done |= d
        missing = set(strings) - done
        if missing: raise ValueError(f"strings not in the clip's code: {sorted(missing)}")
        after = behind or item
        pointers = [i.at for i in self.items(item.frame)]
        k = pointers.index(after.at) + 1
        pointers.insert(k, at)
        self.put(item.frame + 4, self.append(struct.pack(f"<{len(pointers)}I", *pointers)))
        self.put(item.frame, len(pointers))
        return Item(PLACE, at, self.u(item.frame + 4) + 4 * k, item.frame)

    def save(self) -> bytes:
        self.b += bytes(-len(self.b) % 4)
        return bytes(self.b)
