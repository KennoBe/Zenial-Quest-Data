"""Small, safe CBOR decoder (RFC 8949), standard library only.

Maps to dict, arrays to list, byte strings stay bytes, tags are skipped (the value is kept),
null and undefined become None. Every malformed or oversized input raises ValueError.
"""
import struct

MAX_DEPTH = 64

_BREAK = object()


class _Reader:
    __slots__ = ("data", "pos", "end")

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.end = len(data)

    def take(self, n):
        if n < 0 or n > self.end - self.pos:
            raise ValueError("cbor: truncated input")
        start = self.pos
        self.pos += n
        return self.data[start:self.pos]


def _length(r, info):
    if info < 24:
        return info
    if info == 24:
        return r.take(1)[0]
    if info == 25:
        return struct.unpack(">H", r.take(2))[0]
    if info == 26:
        return struct.unpack(">I", r.take(4))[0]
    if info == 27:
        return struct.unpack(">Q", r.take(8))[0]
    raise ValueError("cbor: bad additional information %d" % info)


def _half(raw):
    h = struct.unpack(">H", raw)[0]
    sign = -1.0 if h & 0x8000 else 1.0
    exp = (h >> 10) & 0x1F
    frac = h & 0x3FF
    if exp == 0:
        return sign * frac * 2.0 ** -24
    if exp == 31:
        return sign * float("inf") if frac == 0 else float("nan")
    return sign * (1 + frac / 1024.0) * 2.0 ** (exp - 15)


def _item(r, depth, allow_break=False):
    if depth > MAX_DEPTH:
        raise ValueError("cbor: nesting too deep")
    initial = r.take(1)[0]
    major = initial >> 5
    info = initial & 0x1F
    if major == 7:
        if info == 20:
            return False
        if info == 21:
            return True
        if info in (22, 23):
            return None
        if info == 24:
            r.take(1)  # simple value, ignored
            return None
        if info == 25:
            return _half(r.take(2))
        if info == 26:
            return struct.unpack(">f", r.take(4))[0]
        if info == 27:
            return struct.unpack(">d", r.take(8))[0]
        if info == 31:
            if allow_break:
                return _BREAK
            raise ValueError("cbor: unexpected break")
        if info < 20:
            return None
        raise ValueError("cbor: bad simple value")
    if info == 31:
        return _indefinite(r, major, depth)
    n = _length(r, info)
    if major == 0:
        return n
    if major == 1:
        return -1 - n
    if major in (2, 3):
        raw = bytes(r.take(n))
        if major == 3:
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("cbor: invalid utf-8 in text string")
        return raw
    if major == 4:
        if n > r.end - r.pos:  # every element needs at least one byte
            raise ValueError("cbor: array longer than the input")
        return [_item(r, depth + 1) for _ in range(n)]
    if major == 5:
        if n > (r.end - r.pos) // 2:
            raise ValueError("cbor: map longer than the input")
        out = {}
        for _ in range(n):
            key = _key(_item(r, depth + 1))
            out[key] = _item(r, depth + 1)
        return out
    # major 6: tag, value is kept
    return _item(r, depth + 1)


def _key(k):
    if isinstance(k, (list, dict)):
        raise ValueError("cbor: unsupported map key type")
    return k


def _indefinite(r, major, depth):
    if major in (2, 3):
        parts = []
        while True:
            if r.pos >= r.end:
                raise ValueError("cbor: truncated input")
            if r.data[r.pos] == 0xFF:
                r.pos += 1
                break
            part = _item(r, depth + 1)
            if major == 2 and not isinstance(part, bytes) or major == 3 and not isinstance(part, str):
                raise ValueError("cbor: bad chunk in indefinite string")
            parts.append(part)
        return (b"" if major == 2 else "").join(parts)
    if major == 4:
        out = []
        while True:
            v = _item(r, depth + 1, True)
            if v is _BREAK:
                return out
            out.append(v)
    if major == 5:
        out = {}
        while True:
            k = _item(r, depth + 1, True)
            if k is _BREAK:
                return out
            out[_key(k)] = _item(r, depth + 1)
    raise ValueError("cbor: indefinite length not allowed here")


def loads(data):
    """Decode exactly one CBOR item from `data`; trailing bytes are an error."""
    r = _Reader(bytes(data))
    value = _item(r, 0)
    if r.pos != r.end:
        raise ValueError("cbor: trailing bytes")
    return value
