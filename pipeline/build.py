"""Entry point: python -m pipeline.build [--build X] [--offline] [--questiedb TAG]

Writes data/quest-horde.json, data/quest-alliance.json, data/manifest.json and data/report.md.
"""
import argparse
import hashlib
import json
import os
import sys

from . import fetch, questiedb, quests as questlib, world as worldlib

SCHEMA = 1
ROOT = fetch.ROOT
FILES = (("H", "quest-horde.json"), ("A", "quest-alliance.json"))

KEY_ORDER = {
    "quests": ("n", "de", "l", "rl", "ml", "xp", "xs", "r", "cl", "z", "k", "pg", "ps", "pa", "ex", "bc", "br",
               "nx", "ch", "ac", "as", "db", "s", "o", "e", "t"),
    "npcs": ("n", "de", "sub", "lv", "el", "f", "fl"),
    "objects": ("n", "de"),
    "items": ("n", "de"),
    "zones": ("n", "de", "m", "c"),
}


def ordered(rec, keys):
    out = {k: rec[k] for k in keys if k in rec}
    for k in rec:
        if k not in out:
            out[k] = rec[k]
    return out


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def render(head, sections, places):
    """One record per line, sorted by id, no timestamps."""
    parts = []
    for key, value in head:
        parts.append('"%s":%s' % (key, dumps(value)))
    for name, table in sections:
        order = KEY_ORDER.get(name, ())
        body = ",\n".join('"%s":%s' % (k, dumps(ordered(table[k], order))) for k in sorted(table, key=int))
        parts.append('"%s":{%s}' % (name, "\n" + body + "\n" if body else ""))
    parts.append('"places":[\n' + ",\n".join(dumps(p) for p in places) + "\n]")
    return "{" + ",\n".join(parts) + "}\n"


def load_overrides(name, kind=dict):
    path = os.path.join(ROOT, "overrides", name + ".json")
    if not os.path.exists(path):
        return kind()
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, kind):
        raise SystemExit("overrides/%s.json has the wrong form" % name)
    return data


def apply_overrides(builder, over):
    """overrides/quests.json: {"<id>": {field: value}} merged over a built quest; null removes a field.
    overrides/exclude.json: [quest ids] that are not in the game."""
    for qid in load_overrides("exclude", list):
        if builder.quests.pop(int(qid), None) is not None:
            builder.skipped[int(qid)] = "von Hand ausgeschlossen"
    for key, fields in over.items():
        q = builder.quests.get(int(key))
        if q is None or not isinstance(fields, dict):
            continue
        for f, v in fields.items():
            if v is None:
                q.pop(f, None)
            else:
                q[f] = v


def load_acts():
    """overrides/acts.json: [{"quest", "target" (creature or object id), "act", "item" (optional), "why"}], what the player does
    for an objective, read by hand where the sources say nothing or something wrong."""
    acts = load_overrides("acts", list)
    for e in acts:
        if not (isinstance(e.get("quest"), int) and isinstance(e.get("target"), int) and e.get("act") in questlib.ACTS
                and e.get("why")):
            raise SystemExit("overrides/acts.json: wrong entry %r" % (e,))
    return acts


def zone_table(world, builder):
    used = set(p["z"] for p in builder.places.items)
    for q in builder.quests.values():
        if (q.get("z") or 0) > 0:
            used.add(q["z"])
    out = {}
    for area in used:
        en, de = world.name(area)
        if not en:
            continue
        rec = {"n": en}
        if de:
            rec["de"] = de
        if world.has_zone(area):
            rec["m"] = world.ui_map(area)
            rec["c"] = world.continent(area)
        out[area] = rec
    return out


def zone_of_quest(builder, q):
    """The zone a quest belongs to in the report: its sort zone, else the zone of its first starter place."""
    z = q.get("z") or 0
    if z > 0:
        return z
    for s in q.get("s", ()):
        for idx in s[2]:
            return builder.places.items[idx]["z"]
    return 0


def report(world, results):
    lines = ["# Abdeckung", "",
             "Je Gebiet: Quests der Fraktion, davon mit Starter- und Abgabeort, mit Orten für alle Ziele, "
             "mit EP, mit Stückzahl für alle Ziele.", ""]
    for faction, builder in results:
        lines += ["## %s" % ("Horde" if faction == "H" else "Allianz"), "",
                  "| Gebiet | Quests | Orte vollständig | Ziele mit Ort | EP | Stückzahlen | neu (ab 79007) |",
                  "|---|---|---|---|---|---|---|"]
        rows = {}
        for qid, q in builder.quests.items():
            z = zone_of_quest(builder, q)
            r = rows.setdefault(z, [0, 0, 0, 0, 0, 0])
            r[0] += 1
            places_ok = any(s[2] for s in q.get("s", ())) and any(e[2] for e in q.get("e", ()))
            objs = [o for o in q.get("o", ()) if o["t"] not in ("rep", "spell", "hint")]
            r[1] += places_ok
            r[2] += all(o["p"] for o in objs)
            r[3] += "xp" in q
            r[4] += all(o.get("c") for o in objs if o["t"] in ("kill", "use", "object", "item"))
            r[5] += qid >= 79007
        total = [0] * 6
        for z in sorted(rows, key=lambda z: (-rows[z][0], z)):
            r = rows[z]
            total = [a + b for a, b in zip(total, r)]
            name = world.name(z)[1] or world.name(z)[0] or ("Gruppe %d" % z if z < 0 else "ohne Gebiet")
            lines.append("| %s | %d | %d | %d | %d | %d | %d |" % ((name,) + tuple(r)))
        lines.append("| **Summe** | %d | %d | %d | %d | %d | %d |" % tuple(total))
        lines.append("")
        reasons = {}
        for why in builder.skipped.values():
            reasons[why] = reasons.get(why, 0) + 1
        if reasons:
            lines.append("Nicht aufgenommen: " + ", ".join("%s (%d)" % (k, v) for k, v in sorted(reasons.items())))
            lines.append("")
        lines += ["### Handlung unklar", "",
                  "Ziele, bei denen sich die Belege widersprechen oder ein Gegenstand ohne Beleg dabei ist. Geprüfte kommen nach "
                  "`overrides/acts.json`.", "",
                  "| Quest | Ziel | Symbolart | Text | gewählt | Grund |", "|---|---|---|---|---|---|"]
        for qid, ident, name, icon, text, act, why in sorted(set(builder.unsure)):
            lines.append("| %d %s | %d %s | %d | %s | %s | %s |" % (
                qid, builder.quests[qid]["n"] if qid in builder.quests else "", ident, name, icon, text, act, why))
        lines.append("")
    return "\n".join(lines)


def build(build_id=None, offline=False, qdb_tag=None, out_dir=None):
    out_dir = out_dir or os.path.join(ROOT, "data")
    if offline:
        builds = fetch.cached_builds()
        if not builds:
            raise SystemExit("offline and no cached wago build")
        build_id = build_id or builds[-1]
    else:
        build_id = build_id or fetch.latest_wago_build()
    fetch.fetch_wago(build_id, offline)
    q_folder, q_info = questiedb.fetch_release(offline, qdb_tag)
    vm_path, vm_tag = fetch.fetch_vmangos(offline)
    qdb = questiedb.QuestieDB(q_folder)
    vm = fetch.open_sqlite_readonly(vm_path)
    world = worldlib.World(build_id)
    dungeons = worldlib.read_dungeons(os.path.join(q_folder, "support", "Forever", "Zones", "dungeons.lua"))
    events = [r[0] for r in vm.execute("select quest from game_event_quest")]
    nodes = world.flight_nodes()
    paths = world.flight_paths(nodes)
    over = load_overrides("quests")
    acts = load_acts()

    os.makedirs(out_dir, exist_ok=True)
    results, files = [], {}
    for faction, name in FILES:
        b = questlib.FactionBuilder(qdb, vm, world, dungeons, faction, events, acts).build()
        apply_overrides(b, over)
        travel = b.travel(nodes, paths)
        head = [("schema", SCHEMA), ("game", build_id), ("faction", faction), ("travel", travel)]
        sections = [("zones", zone_table(world, b)), ("quests", b.quests), ("npcs", b.npcs),
                    ("objects", b.objects), ("items", b.items)]
        data = render(head, sections, b.places.items).encode("utf-8")
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(data)
        sha = hashlib.sha256(data).hexdigest()
        files[faction] = {"file": name, "sha256": sha, "bytes": len(data), "counts": {
            "quests": len(b.quests), "npcs": len(b.npcs), "objects": len(b.objects), "items": len(b.items),
            "places": len(b.places.items), "withXp": sum(1 for q in b.quests.values() if "xp" in q),
            "new": sum(1 for q in b.quests if q >= 79007), "withGerman": sum(1 for q in b.quests.values() if q.get("de")),
            "flightPoints": len(travel["flight"]), "inns": len(travel["inns"])}}
        results.append((faction, b))
        print(name, json.dumps(files[faction]["counts"]))

    combined = hashlib.sha256("".join(files[f]["sha256"] for f, _ in FILES).encode("ascii")).hexdigest()
    manifest = {
        "schema": SCHEMA,
        "revision": combined[:16],
        "game": build_id,
        "files": {("horde" if f == "H" else "alliance"): files[f] for f, _ in FILES},
        "sources": [
            {"name": "wago.tools (game tables, product wowf)", "url": "https://wago.tools/db2",
             "license": "game data, see README", "version": build_id},
            {"name": "Questie/QuestieDB (Forever release)", "url": "https://github.com/Questie/QuestieDB",
             "license": "GPL-3.0 terms, see README", "version": "%s (%s)" % (q_info["tag"], q_info.get("build_commit", "")[:12])},
            {"name": "vmangos/core (db_latest, db-sqlite)", "url": "https://github.com/vmangos/core/releases/tag/db_latest",
             "license": "GPL-2.0-or-later", "version": vm_tag},
        ],
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(report(world, results))
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the quest data of both factions")
    ap.add_argument("--build", help="wago build version, e.g. 1.60.1.71542 (default: latest)")
    ap.add_argument("--offline", action="store_true", help="use cached sources only")
    ap.add_argument("--questiedb", help="QuestieDB release tag (default: newest stable release)")
    args = ap.parse_args(argv)
    build(args.build, args.offline, args.questiedb)
    return 0


if __name__ == "__main__":
    sys.exit(main())
