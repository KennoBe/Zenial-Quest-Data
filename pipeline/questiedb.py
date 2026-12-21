"""Download, cache and read the merged Forever data set of QuestieDB.

The release ZIP is untrusted data. Only a fixed set of files is taken from it
(TOC, schema files, XP tables, zone tables); nothing is ever executed. The Lua
schema files and XP tables are read with regular expressions only.

TOC layout (see QuestieDB docs/storage-format.md, contract version 7):
  ## X-<Type>-IDS:           base64(zlib(CBOR id array))
  ## X-<Type>-<id>-S:        base64(CBOR scalar row), map or list, key "p" = table presence mask
  ## X-<Type>-<id>-<field>:  base64(CBOR table)
  ## X-l10n-<locale>-<Type>: base64(zlib(CBOR columns))
  a value "~N~" means the parts <key>-1 ... <key>-N, concatenated
"""
import argparse
import base64
import binascii
import io
import json
import os
import re
import shutil
import sys
import time
import zipfile
import zlib
import hashlib

if __package__ in (None, ""):  # allow "python pipeline/questiedb.py"
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from pipeline import cbor, fetch
else:
    from . import cbor, fetch

RELEASES_URL = "https://api.github.com/repos/Questie/QuestieDB/releases?per_page=30"
# Contract 7 is the preview build, 6 is the stable v1.1.15 release; both use the same storage layout.
SUPPORTED_CONTRACTS = ("6", "7")
FLAVOR = "Forever"
CACHE_DIR = os.path.join(fetch.CACHE, "questiedb")

MAX_ZIP_BYTES = 60 * 1024 * 1024
MAX_TOC_BYTES = 120 * 1024 * 1024
MAX_LUA_BYTES = 20 * 1024 * 1024
MAX_INFLATED_BYTES = 200 * 1024 * 1024

TOC_NAME = "QuestieDB_Forever.toc"
TYPES = {"quests": "Quest", "npcs": "Npc", "objects": "Object", "items": "Item"}
META_FILES = {"Quest": "questMeta.lua", "Npc": "npcMeta.lua", "Object": "objectMeta.lua", "Item": "itemMeta.lua"}

_MEMBER_RULES = [
    (re.compile(r"^QuestieDB/QuestieDB_Forever\.toc$"), MAX_TOC_BYTES),
    (re.compile(r"^QuestieDB/src/meta/[A-Za-z]+Meta\.lua$"), MAX_LUA_BYTES),
    (re.compile(r"^QuestieDB/support/Forever/QuestXP/[A-Za-z0-9_.-]+\.lua$"), MAX_LUA_BYTES),
    (re.compile(r"^QuestieDB/support/Forever/Zones/[A-Za-z0-9_.-]+\.lua$"), MAX_LUA_BYTES),
]
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")


class QuestieDBError(fetch.FetchError):
    pass


# --------------------------------------------------------------------------- fetch

def _member_limit(name):
    """Size limit for an archive member we want, or None when it must be ignored."""
    if "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    if any(part in ("", ".", "..") for part in name.split("/")):
        return None
    for rx, limit in _MEMBER_RULES:
        if rx.match(name):
            return limit
    return None


def extract_zip(data, folder):
    """Extract the wanted members of the ZIP `data` into `folder`. Returns the list of relative paths."""
    written = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise QuestieDBError("not a ZIP file: %s" % exc)
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            limit = _member_limit(info.filename)
            if limit is None:
                continue
            if info.file_size > limit:
                raise QuestieDBError("archive member too large: " + info.filename)
            rel = info.filename[len("QuestieDB/"):]
            out = os.path.join(folder, *rel.split("/"))
            if os.path.commonpath([os.path.abspath(out), os.path.abspath(folder)]) != os.path.abspath(folder):
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".part"
            size = 0
            with zf.open(info) as src, open(tmp, "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        dst.close()
                        os.remove(tmp)
                        raise QuestieDBError("archive member too large: " + info.filename)
                    dst.write(chunk)
            os.replace(tmp, out)
            written.append(rel)
    needed = [TOC_NAME] + ["src/meta/" + f for f in META_FILES.values()]
    missing = [n for n in needed if n not in written]
    if missing:
        raise QuestieDBError("archive lacks expected files: " + ", ".join(missing))
    return written


def _complete(folder):
    return os.path.exists(os.path.join(folder, "info.json")) and os.path.exists(os.path.join(folder, TOC_NAME))


def _read_info(folder):
    with open(os.path.join(folder, "info.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _find_artifact(release_json, name):
    if isinstance(release_json, dict):
        for value in release_json.values():
            if isinstance(value, dict):
                for art in value.get("artifacts") or []:
                    if isinstance(art, dict) and art.get("file") == name:
                        return art
    return None


def fetch_release(offline=False, tag=None):
    """Return (folder, info). `info` = {tag, zip, sha256, build_commit, contract, ...}."""
    if tag is not None and not _TAG_RE.match(tag):
        raise QuestieDBError("unexpected tag: %r" % (tag,))
    os.makedirs(CACHE_DIR, exist_ok=True)
    if offline:
        if tag:
            cands = [os.path.join(CACHE_DIR, tag)]
        else:
            cands = [os.path.join(CACHE_DIR, d) for d in os.listdir(CACHE_DIR)]
            cands.sort(key=lambda p: os.path.getmtime(p) if os.path.isdir(p) else 0, reverse=True)
        for folder in cands:
            if os.path.isdir(folder) and _complete(folder):
                return folder, _read_info(folder)
        raise QuestieDBError("offline and no complete questiedb cache")

    releases = json.loads(_get(RELEASES_URL, 5 << 20, "application/vnd.github+json").decode("utf-8"))
    rel = None
    for r in releases:
        if r.get("draft"):
            continue
        if tag is not None:
            if r.get("tag_name") == tag:
                rel = r
                break
        elif not r.get("prerelease"):
            rel = r
            break
    if rel is None:
        raise QuestieDBError("no matching QuestieDB release" + (" for tag " + tag if tag else ""))
    tag = rel["tag_name"]
    if not _TAG_RE.match(tag):
        raise QuestieDBError("unexpected release tag: %r" % (tag,))
    folder = os.path.join(CACHE_DIR, tag)
    if _complete(folder):
        return folder, _read_info(folder)

    assets = {a.get("name"): a for a in rel.get("assets", [])}
    zips = [n for n in assets if isinstance(n, str) and n.endswith("-Forever.zip")]
    if len(zips) != 1:
        raise QuestieDBError("expected exactly one Forever zip, found %d" % len(zips))
    zip_name = zips[0]
    asset = assets[zip_name]
    if asset.get("size", 0) > MAX_ZIP_BYTES:
        raise QuestieDBError("zip asset too large")

    artifact = None
    if "release.json" in assets:
        meta = json.loads(_get(assets["release.json"]["browser_download_url"], 5 << 20).decode("utf-8"))
        artifact = _find_artifact(meta, zip_name)
    data = _get(asset["browser_download_url"], MAX_ZIP_BYTES)
    sha = hashlib.sha256(data).hexdigest()
    checked = None
    if artifact is not None:
        if artifact.get("sha256") and artifact["sha256"].lower() != sha:
            raise QuestieDBError("sha256 mismatch for " + zip_name)
        if artifact.get("bytes") is not None and artifact["bytes"] != len(data):
            raise QuestieDBError("size mismatch for " + zip_name)
        checked = "sha256" if artifact.get("sha256") else "size"
    else:
        if asset.get("size") is not None and asset["size"] != len(data):
            raise QuestieDBError("size mismatch for " + zip_name)
        checked = "size only (no artifact record in release.json)"

    tmp_folder = folder + ".part"
    if os.path.isdir(tmp_folder):
        shutil.rmtree(tmp_folder)
    os.makedirs(tmp_folder)
    extract_zip(data, tmp_folder)
    head = read_header(os.path.join(tmp_folder, TOC_NAME))
    info = {"tag": tag, "zip": zip_name, "sha256": sha, "build_commit": head.get("X-BUILD-COMMIT"),
            "contract": head.get("X-Contract-Version"), "verified": checked,
            "prerelease": bool(rel.get("prerelease"))}
    with open(os.path.join(tmp_folder, "info.json"), "w", encoding="utf-8") as fh:
        json.dump(info, fh, indent=1)
    if os.path.isdir(folder):
        shutil.rmtree(folder)
    os.replace(tmp_folder, folder)
    return folder, info


def _get(url, limit, accept=None):
    return fetch._get(url, limit, accept)


# --------------------------------------------------------------------------- toc

def read_header(toc_path):
    """Read the leading '## X-...' lines of the TOC up to the first source line."""
    head = {}
    with open(toc_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("## X-"):
                k, _, v = line[3:].rstrip("\r\n").partition(": ")
                head[k] = v
            elif line.strip() and not line.startswith("#"):
                break
    return head


def parse_toc(text):
    kv = {}
    for line in text.splitlines():
        if line.startswith("## X-"):
            k, _, v = line[3:].partition(": ")
            kv[k] = v.strip()
    return kv


_CHUNK = re.compile(r"^~(\d+)~$")


def _plain(v):
    """CBOR bytes -> str recursively (also map keys)."""
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {_plain(k): _plain(x) for k, x in v.items()}
    return v


def _listify(v, depth):
    """Maps with the integer keys 1..n (a sparse Lua list) become lists with None gaps; only to `depth` levels."""
    if depth <= 0:
        return v
    if isinstance(v, list):
        return [_listify(x, depth - 1) for x in v]
    if isinstance(v, dict):
        if v and all(isinstance(k, int) and not isinstance(k, bool) for k in v):
            hi = max(v)
            if min(v) >= 1 and hi <= 4 * len(v) + 8:
                out = [None] * hi
                for k, x in v.items():
                    out[k - 1] = _listify(x, depth - 1)
                return out
        return {k: _listify(x, depth - 1) for k, x in v.items()}
    return v


# How many nesting levels of a table field are Lua lists (so a sparse map there is a list).
_LIST_DEPTH = {"questgivers": 2, "objectives": 4, "extraobjectives": 2, "idarray": 1, "stringarray": 1,
               "pair": 1, "pairs": 2, "reputationpairs": 2}


def parse_schema(text, entity):
    """Read keys/types/structures of a *Meta.lua file by regex. Returns dict(names, types, structures, count)."""
    m = re.search(r"keys\s*=\s*\{(.*?)\n\s*\},", text, re.S)
    if not m:
        raise QuestieDBError("no keys table in %s schema" % entity)
    names = {}
    for name, idx in re.findall(r"\[\s*'([A-Za-z0-9_]+)'\s*\]\s*=\s*(\d+)", m.group(1)):
        names[int(idx)] = name

    def block(label):
        mm = re.search(label + r"\s*=\s*\{(.*?)\n\s*\},", text, re.S)
        return mm.group(1) if mm else ""

    types = {int(i): t for i, t in re.findall(r"\[(\d+)\]\s*=\s*'(\w+)'", block("types"))}
    structures = {int(i): t for i, t in re.findall(r"\[(\d+)\]\s*=\s*'(\w+)'", block("structures"))}
    cm = re.search(r"fieldCount\s*=\s*(\d+)", text)
    count = int(cm.group(1)) if cm else max(names)
    if not names or max(names) > count:
        raise QuestieDBError("inconsistent %s schema" % entity)
    return {"names": names, "types": types, "structures": structures, "count": count}


_XP_CLASSIC = re.compile(r"^\s*\[(\d+)\]\s*=\s*\{\s*(-?\d+)\s*,\s*(-?\d+)\s*\}", re.M)
_XP_TRACE = re.compile(r"^\s*QuestXP\.db\[(\d+)\]\s*=\s*\{\s*(-?\d+)\s*,\s*(-?\d+)\s*\}", re.M)


def parse_xp(files):
    """files: {name: text}. Files with 'trace' in the name win over all others."""
    xp = {}
    ordered = sorted(files, key=lambda n: ("trace" in n.lower(), n))
    for name in ordered:
        text = files[name]
        for qid, lvl, exp in _XP_CLASSIC.findall(text):
            xp[int(qid)] = (int(lvl), int(exp))
        for qid, lvl, exp in _XP_TRACE.findall(text):
            xp[int(qid)] = (int(lvl), int(exp))
    return xp


class _Names(dict):
    """names[locale][type] -> {id: name or dict}; locales load on first use."""

    def __init__(self, db):
        dict.__init__(self)
        self._db = db

    def __missing__(self, locale):
        if locale not in self._db.locales():
            raise KeyError(locale)
        value = self._db._load_locale(locale)
        self[locale] = value
        return value


class QuestieDB:
    def __init__(self, folder):
        self.folder = folder
        toc = os.path.join(folder, TOC_NAME)
        if not os.path.exists(toc):
            raise QuestieDBError("missing " + toc)
        with open(toc, "r", encoding="utf-8") as fh:
            self._kv = parse_toc(fh.read())
        contract = self._kv.get("X-Contract-Version")
        if contract not in SUPPORTED_CONTRACTS:
            raise QuestieDBError("unsupported QuestieDB contract version %r (supported: %s)" % (contract, ", ".join(SUPPORTED_CONTRACTS)))
        if self._kv.get("X-Flavor") != FLAVOR:
            raise QuestieDBError("unexpected flavor %r (expected %s)" % (self._kv.get("X-Flavor"), FLAVOR))
        self.build_commit = self._kv.get("X-BUILD-COMMIT")
        self.contract = int(contract)
        self.schema = {}
        for typ, fname in META_FILES.items():
            path = os.path.join(folder, "src", "meta", fname)
            if not os.path.exists(path):
                raise QuestieDBError("missing schema file " + path)
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                self.schema[typ] = parse_schema(fh.read(), typ)
        self._cache = {}
        self.names = _Names(self)

    # -- low level
    def _value(self, key):
        v = self._kv.get(key)
        if v is None:
            return None
        m = _CHUNK.match(v)
        if m:
            n = int(m.group(1))
            if n < 1 or n > 100000:
                raise QuestieDBError("bad chunk count for " + key)
            parts = []
            for i in range(1, n + 1):
                p = self._kv.get("%s-%d" % (key, i))
                if p is None:
                    raise QuestieDBError("missing chunk %d of %s" % (i, key))
                parts.append(p)
            v = "".join(parts)
        return v

    def _cbor(self, key, compressed=False):
        v = self._value(key)
        if v is None:
            return None
        try:
            raw = base64.b64decode(v, validate=True)
            if compressed:
                d = zlib.decompressobj()
                raw = d.decompress(raw, MAX_INFLATED_BYTES)
                if d.unconsumed_tail:
                    raise QuestieDBError("decompressed value too large: " + key)
            return cbor.loads(raw)
        except (binascii.Error, zlib.error, ValueError) as exc:
            raise QuestieDBError("cannot decode %s: %s" % (key, exc))

    def ids(self, typ):
        key = "ids:" + typ
        if key not in self._cache:
            ids = self._cbor("X-%s-IDS" % typ, True)
            if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
                raise QuestieDBError("bad id list for " + typ)
            self._cache[key] = ids
        return self._cache[key]

    # -- entities
    def _row(self, typ, eid):
        sch = self.schema[typ]
        prefix = "X-%s-%d" % (typ, eid)
        row = {}
        mask = 0
        scalar = self._cbor(prefix + "-S")
        if scalar is not None:
            items = scalar.items() if isinstance(scalar, dict) else enumerate(scalar, 1)
            for k, val in items:
                if isinstance(k, bytes):
                    k = k.decode("utf-8", "replace")
                if k == "p":
                    mask = int(val)
                    continue
                if not isinstance(k, int) or k not in sch["names"] or val is None:
                    continue
                if isinstance(val, bytes):
                    val = val.decode("utf-8", "replace")
                row[sch["names"][k]] = val
        if mask:
            for idx in range(1, sch["count"] + 1):
                if not (mask >> (idx - 1)) & 1 or idx not in sch["names"]:
                    continue
                val = self._cbor("%s-%d" % (prefix, idx))
                if val is None:
                    continue
                val = _plain(val)
                depth = _LIST_DEPTH.get(sch["structures"].get(idx), 0)
                row[sch["names"][idx]] = _listify(val, depth)
        return row

    def _entities(self, typ):
        key = "ent:" + typ
        if key not in self._cache:
            self._cache[key] = {eid: self._row(typ, eid) for eid in self.ids(typ)}
        return self._cache[key]

    @property
    def quests(self):
        return self._entities("Quest")

    @property
    def npcs(self):
        return self._entities("Npc")

    @property
    def objects(self):
        return self._entities("Object")

    @property
    def items(self):
        return self._entities("Item")

    # -- xp
    @property
    def xp(self):
        if "xp" not in self._cache:
            base = os.path.join(self.folder, "support", "Forever", "QuestXP")
            files = {}
            if os.path.isdir(base):
                for name in os.listdir(base):
                    if name.endswith(".lua"):
                        with open(os.path.join(base, name), "r", encoding="utf-8", errors="replace") as fh:
                            files[name] = fh.read()
            self._cache["xp"] = parse_xp(files)
        return self._cache["xp"]

    # -- l10n
    def locales(self):
        if "locales" not in self._cache:
            found = set()
            for k in self._kv:
                m = re.match(r"^X-l10n-([A-Za-z]{4})-(Quest|Npc|Item|Object)$", k)
                if m:
                    found.add(m.group(1))
            self._cache["locales"] = sorted(found)
        return self._cache["locales"]

    def _load_locale(self, locale):
        out = {}
        for typ in TYPES.values():
            cols = self._cbor("X-l10n-%s-%s" % (locale, typ), True)
            ids = self.ids(typ)
            res = {}
            if cols is None:
                out[typ] = res
                continue
            if isinstance(cols, dict):
                cols = _listify(cols, 1)
            if not isinstance(cols, list):
                raise QuestieDBError("bad l10n block %s %s" % (locale, typ))
            names = _column(cols, 0)
            texts = _column(cols, 1) if typ == "Quest" else {}
            for pos, name in names.items():
                if not 1 <= pos <= len(ids):
                    continue
                name = _plain(name)
                if typ == "Quest":
                    entry = {"name": name}
                    if pos in texts and texts[pos] is not None:
                        t = _plain(texts[pos])
                        entry["objectivesText"] = _listify(t, 1) if isinstance(t, dict) else t
                    res[ids[pos - 1]] = entry
                else:
                    res[ids[pos - 1]] = name
            if typ == "Quest":
                for pos, t in texts.items():
                    if 1 <= pos <= len(ids) and ids[pos - 1] not in res and t is not None:
                        t = _plain(t)
                        res[ids[pos - 1]] = {"objectivesText": _listify(t, 1) if isinstance(t, dict) else t}
            out[typ] = res
        return out


def _column(cols, i):
    """Return {position: value} of localization column i (a map or a list with None gaps)."""
    if i >= len(cols) or cols[i] is None:
        return {}
    c = cols[i]
    if isinstance(c, dict):
        return {k: v for k, v in c.items() if isinstance(k, int) and v is not None}
    return {p: v for p, v in enumerate(c, 1) if v is not None}


# --------------------------------------------------------------------------- cli

def main(argv=None):
    ap = argparse.ArgumentParser(description="Download and summarise the QuestieDB Forever data set.")
    ap.add_argument("--offline", action="store_true", help="use the newest complete cache")
    ap.add_argument("--tag", help="release tag, e.g. v1.1.15 (default: newest stable release)")
    args = ap.parse_args(argv)
    folder, info = fetch_release(offline=args.offline, tag=args.tag)
    t0 = time.time()
    db = QuestieDB(folder)
    t_toc = time.time() - t0
    quests, npcs, objects, items = db.quests, db.npcs, db.objects, db.items
    xp = db.xp
    names = db.names["deDE"] if "deDE" in db.locales() else {}
    t_all = time.time() - t0
    print("tag %s  zip %s  sha256 %s" % (info["tag"], info["zip"], info["sha256"]))
    print("verified: %s  build commit %s  contract %s" % (info.get("verified"), info.get("build_commit"), info.get("contract")))
    print("quests %d  npcs %d  objects %d  items %d" % (len(quests), len(npcs), len(objects), len(items)))
    print("quests >= 79007: %d" % sum(1 for q in quests if q >= 79007))
    print("quests with xp: %d  (xp entries %d)" % (sum(1 for q in quests if q in xp), len(xp)))
    print("locales: %s" % ", ".join(db.locales()))
    print("read toc %.1f s, full decode %.1f s" % (t_toc, t_all))
    for qid in (788, 837, 79007):
        print("--- quest %d" % qid)
        print("  fields:", json.dumps(quests.get(qid), ensure_ascii=False, default=str))
        print("  xp:", xp.get(qid))
        print("  deDE:", json.dumps(names.get("Quest", {}).get(qid), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
