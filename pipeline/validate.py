"""Check data/ before it is committed: python -m pipeline.validate [--no-git]

- manifest matches the files (sha256, bytes, revision)
- every data file is valid JSON with the expected sections; every place, NPC, object and item a quest
  refers to exists
- no quest count of a faction falls by more than MAX_DROP_PERCENT against the last commit
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

from . import fetch, quests as questlib

ROOT = fetch.ROOT
DATA = os.path.join(ROOT, "data")
SCHEMA = 1
MAX_DROP_PERCENT = 5
SECTIONS = ("travel", "zones", "quests", "npcs", "objects", "items", "places")


class Report(object):
    def __init__(self):
        self.errors = []

    def error(self, msg):
        self.errors.append(msg)


def _check_file(rep, name, data):
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        rep.error("%s: not valid JSON (%s)" % (name, exc))
        return None
    if doc.get("schema") != SCHEMA:
        rep.error("%s: schema %r" % (name, doc.get("schema")))
    for sec in SECTIONS:
        if sec not in doc:
            rep.error("%s: section %s missing" % (name, sec))
            return None
    nplaces = len(doc["places"])

    def places_ok(where, idxs):
        for i in idxs:
            if not isinstance(i, int) or not 0 <= i < nplaces:
                rep.error("%s: %s refers to place %r" % (name, where, i))
                return

    def ref_ok(where, kind, ident):
        table = {"n": "npcs", "o": "objects", "i": "items"}.get(kind)
        if table and str(ident) not in doc[table]:
            rep.error("%s: %s refers to missing %s %s" % (name, where, table, ident))

    for qid, q in doc["quests"].items():
        where = "quest " + qid
        if not q.get("n"):
            rep.error("%s: %s has no name" % (name, where))
        for s in q.get("s", ()):
            ref_ok(where, s[0], s[1])
            places_ok(where, s[2])
        for e in q.get("e", ()):
            ref_ok(where, e[0], e[1])
            places_ok(where, e[2])
        for o in q.get("o", ()):
            places_ok(where, o.get("p", ()))
            if "id" in o:
                ref_ok(where, o["id"][0], o["id"][1])
            if "a" in o and o["a"] not in questlib.ACTS:
                rep.error("%s: %s has the unknown act %r" % (name, where, o["a"]))
            if (o.get("a") == "useitem") != ("u" in o):
                rep.error("%s: %s: act useitem and the item to use do not come together" % (name, where))
            if "u" in o:
                ref_ok(where, "i", o["u"])
            if any(v == 0 for v in (o.get("y") or {}).values()):
                rep.error("%s: %s has a drop chance of 0 (missing is unknown, a small one keeps its digits)" % (name, where))
    for f in doc["travel"].get("flight", ()):
        ref_ok("flight point", "n", f[1])
        places_ok("flight point", [f[2]])
    for inn in doc["travel"].get("inns", ()):
        ref_ok("inn", "n", inn[0])
        places_ok("inn", [inn[1]])
    return doc


def _committed(path):
    try:
        out = subprocess.run(["git", "show", "HEAD:data/" + path], cwd=ROOT, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    try:
        return json.loads(out.stdout.decode("utf-8"))
    except ValueError:
        return None


def validate(use_git=True):
    rep = Report()
    mpath = os.path.join(DATA, "manifest.json")
    if not os.path.exists(mpath):
        rep.error("data/manifest.json missing")
        return rep
    with open(mpath, "r", encoding="utf-8") as fh:
        text = fh.read()
    for word in ("time", "date", "generated"):
        if '"%s' % word in text.lower():
            rep.error("manifest carries a timestamp-like key (%s)" % word)
    manifest = json.loads(text)
    shas = []
    for key, info in sorted(manifest.get("files", {}).items(), key=lambda kv: kv[0] != "horde"):
        path = os.path.join(DATA, info["file"])
        if not os.path.exists(path):
            rep.error("data/%s missing" % info["file"])
            continue
        with open(path, "rb") as fh:
            data = fh.read()
        sha = hashlib.sha256(data).hexdigest()
        shas.append(info["sha256"])
        if sha != info["sha256"] or len(data) != info["bytes"]:
            rep.error("%s: sha256 or size differs from the manifest" % info["file"])
        doc = _check_file(rep, info["file"], data)
        if doc is not None and len(doc["quests"]) != info["counts"]["quests"]:
            rep.error("%s: quest count differs from the manifest" % info["file"])
        if use_git and doc is not None:
            old = _committed("manifest.json")
            if old and key in old.get("files", {}):
                before = old["files"][key]["counts"]["quests"]
                now = info["counts"]["quests"]
                if before and (before - now) * 100.0 / before > MAX_DROP_PERCENT:
                    rep.error("%s: quests fell from %d to %d" % (info["file"], before, now))
    order = [manifest["files"][k]["sha256"] for k in ("horde", "alliance") if k in manifest.get("files", {})]
    combined = hashlib.sha256("".join(order).encode("ascii")).hexdigest()
    if manifest.get("revision") != combined[:16]:
        rep.error("manifest revision does not match the files")
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description="Validate data/")
    ap.add_argument("--no-git", action="store_true", help="skip the comparison with the last commit")
    args = ap.parse_args(argv)
    rep = validate(not args.no_git)
    for e in rep.errors:
        print("ERROR:", e)
    print("ok" if not rep.errors else "%d error(s)" % len(rep.errors))
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
