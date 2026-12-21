"""Small parser for Lua table literals.

It reads data only. Nothing is ever executed or evaluated: the input is
tokenised and turned into plain Python values.

Mapping:
  nil -> None, true/false -> bool, numbers -> int or float, strings -> str
  table with only positional entries -> list (nil entries become None)
  table with keyed entries           -> dict (positional entries get keys 1..n)
"""
import re

__all__ = ["LuaParseError", "parse", "parse_table", "extract_long_string"]


class LuaParseError(ValueError):
    pass


_WS = re.compile(r"(?:\s+|--(?!\[=*\[)[^\n]*|--\[(=*)\[.*?\]\1\])*", re.S)
_NUM = re.compile(r"0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_LONG_OPEN = re.compile(r"\[(=*)\[")
_ESC = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
        "\\": "\\", "'": "'", '"': '"', "\n": "\n"}
_MAX_DEPTH = 64


class _Parser:
    def __init__(self, text):
        self.s = text
        self.i = 0

    def error(self, msg):
        line = self.s.count("\n", 0, self.i) + 1
        raise LuaParseError("%s (line %d)" % (msg, line))

    def skip(self):
        self.i = _WS.match(self.s, self.i).end()

    def peek(self):
        self.skip()
        return self.s[self.i:self.i + 1]

    def value(self, depth=0):
        if depth > _MAX_DEPTH:
            self.error("nesting too deep")
        c = self.peek()
        if c == "{":
            return self.table(depth)
        if c in ("'", '"'):
            return self.string(c)
        if c == "[":
            m = _LONG_OPEN.match(self.s, self.i)
            if m:
                return self.long_string(m)
            self.error("unexpected '['")
        if c == "-" or c.isdigit() or c == ".":
            return self.number()
        m = _IDENT.match(self.s, self.i)
        if m:
            word = m.group(0)
            self.i = m.end()
            if word == "nil":
                return None
            if word == "true":
                return True
            if word == "false":
                return False
            self.error("unexpected identifier %r" % word)
        self.error("unexpected character %r" % c)

    def number(self):
        neg = False
        if self.s[self.i] == "-":
            neg = True
            self.i += 1
            self.skip()
        m = _NUM.match(self.s, self.i)
        if not m:
            self.error("bad number")
        self.i = m.end()
        t = m.group(0)
        if t[:2] in ("0x", "0X"):
            v = int(t, 16)
        elif re.fullmatch(r"\d+", t):
            v = int(t)
        else:
            v = float(t)
        return -v if neg else v

    def string(self, quote):
        s = self.s
        i = self.i + 1
        out = []
        while True:
            j = i
            while j < len(s) and s[j] not in (quote, "\\", "\n"):
                j += 1
            out.append(s[i:j])
            if j >= len(s) or s[j] == "\n":
                self.i = j
                self.error("unterminated string")
            if s[j] == quote:
                self.i = j + 1
                return "".join(out)
            # backslash escape
            j += 1
            if j >= len(s):
                self.i = j
                self.error("unterminated string")
            e = s[j]
            if e in _ESC:
                out.append(_ESC[e])
                i = j + 1
            elif e.isdigit():
                k = j
                while k < len(s) and k < j + 3 and s[k].isdigit():
                    k += 1
                out.append(chr(int(s[j:k])))
                i = k
            elif e == "x":
                out.append(chr(int(s[j + 1:j + 3], 16)))
                i = j + 3
            elif e == "z":
                k = j + 1
                while k < len(s) and s[k].isspace():
                    k += 1
                i = k
            else:
                self.i = j
                self.error("bad escape \\%s" % e)

    def long_string(self, m):
        close = "]" + m.group(1) + "]"
        start = m.end()
        if self.s[start:start + 1] == "\n":
            start += 1
        end = self.s.find(close, start)
        if end < 0:
            self.error("unterminated long string")
        self.i = end + len(close)
        return self.s[start:end]

    def table(self, depth):
        self.i += 1  # {
        positional = []
        keyed = {}
        n = 0
        while True:
            c = self.peek()
            if c == "}":
                self.i += 1
                break
            if c == "":
                self.error("unterminated table")
            key = None
            have_key = False
            if c == "[" and not _LONG_OPEN.match(self.s, self.i):
                self.i += 1
                key = self.value(depth + 1)
                if self.peek() != "]":
                    self.error("expected ']'")
                self.i += 1
                if self.peek() != "=":
                    self.error("expected '='")
                self.i += 1
                have_key = True
            else:
                m = _IDENT.match(self.s, self.i)
                if m and m.group(0) not in ("nil", "true", "false"):
                    save = self.i
                    self.i = m.end()
                    if self.peek() == "=" and self.s[self.i:self.i + 2] != "==":
                        self.i += 1
                        key = m.group(0)
                        have_key = True
                    else:
                        self.i = save
            val = self.value(depth + 1)
            if have_key:
                keyed[key] = val
            else:
                n += 1
                positional.append(val)
            c = self.peek()
            if c in (",", ";"):
                self.i += 1
            elif c != "}":
                self.error("expected ',' or '}'")
        if not keyed:
            return positional
        for idx, v in enumerate(positional, 1):
            keyed[idx] = v
        return keyed


def parse(text):
    """Parse a bare Lua value (typically a table literal)."""
    p = _Parser(text)
    v = p.value()
    p.skip()
    if p.i != len(text):
        p.error("trailing data")
    return v


def parse_table(text):
    """Parse text of the form `return { ... }` (or just `{ ... }`)."""
    p = _Parser(text)
    p.skip()
    m = re.compile(r"return\b").match(text, p.i)
    if m:
        p.i = m.end()
    v = p.value()
    p.skip()
    if p.i != len(text):
        p.error("trailing data")
    return v


def extract_long_string(text, name):
    """Return the content of the long string assigned to `name` (e.g. `QuestieDB.itemData = [[...]]`)."""
    m = re.search(r"(?m)^\s*" + re.escape(name) + r"\s*=\s*\[(=*)\[", text)
    if not m:
        raise LuaParseError("no long string assignment for " + name)
    close = "]" + m.group(1) + "]"
    start = m.end()
    if text[start:start + 1] == "\n":
        start += 1
    end = text.find(close, start)
    if end < 0:
        raise LuaParseError("unterminated long string for " + name)
    return text[start:end]
