# Zenial Quest Data

Quest data for the game "WoW Forever" (Classic-style, client 1.60.1, wago product `wowf`), built every day from open sources. The addon ZENIAL Quest computes a levelling path from it: which quest to accept where, what to do where, where to turn it in, in which order.

Files in `data/`:

- `quest-horde.json`, `quest-alliance.json` - the quests one faction can get, with starters, objectives, finishers, the places they happen at, the NPCs, objects and items they name, the zones, flight points and inns
- `manifest.json` - revision, hashes, sizes, counts and source versions
- `report.md` - coverage per zone (places, XP, objective counts)

The files contain no timestamps, so an unchanged day creates no commit. The ZENIAL Companion loads them over HTTPS and hands them to the addon.

This project is not affiliated with or endorsed by Blizzard Entertainment. World of Warcraft is a trademark of Blizzard Entertainment, Inc. It is not affiliated with the Questie project either.

## Sources

| Source | Used for | License |
|---|---|---|
| [Questie/QuestieDB](https://github.com/Questie/QuestieDB) Forever release (`QuestieDB-<version>-Forever.zip`, newest stable release) | the merged Forever data set: quests with prerequisites, starters, finishers, objectives; NPC and object spawns and levels; item drops and vendors; German names; quest XP (`support/Forever/QuestXP`); dungeon entrances | the Questie team allows copies under GPL-3.0 terms, see its [LICENSE.md](https://github.com/Questie/QuestieDB/blob/master/LICENSE.md) |
| [vmangos/core](https://github.com/vmangos/core/releases/tag/db_latest) release `db_latest`, asset `db-sqlite-*.zip` | objective counts, loot chances, quest type (group, dungeon), time limits, event quests, XP of Classic quests QuestieDB has no XP for | GPL-2.0-or-later |
| [wago.tools](https://wago.tools/db2) game tables (build of product `wowf`) | zone map rectangles (`UiMapAssignment`), zone and map names (en/de), flight points and flight paths | game data, fetched politely and cached per build |

This repository is licensed under GPL-3.0 (see `LICENSE`).

Downloaded files are treated as untrusted data: they are cached in `.cache/` and never executed. The QuestieDB release is a TOC file whose metadata lines carry base64 CBOR rows; they are read by a small own CBOR decoder. Lua support files are read line by line as text. SQLite is opened read-only, only the expected files are taken out of ZIPs, downloads have size limits, and the QuestieDB ZIP is checked against the SHA-256 in its `release.json`.

## Data format

Each data file is UTF-8 JSON with LF line endings, one record per line, records sorted by id.

```
{"schema":1, "game":"<wago build>", "faction":"H"|"A",
 "travel":{"flight":[[node, npc, place], ...], "nodes":{"<node>":{"n","de"}}, "paths":[[from, to, seconds], ...], "inns":[[npc, place], ...], "transports":[[taxi path, "z" zeppelin | "s" ship, round trip seconds, place, place], ...]},
 "zones":{"<area id>":{...}}, "quests":{...}, "npcs":{...}, "objects":{...}, "items":{...},
 "places":[{...}, ...]}
```

Places are referenced by their index in `places`.

### places

| Key | Meaning |
|---|---|
| `z` | zone (AreaTable id) |
| `m` | UiMap id of that zone, for map APIs |
| `c` | continent (0 Eastern Kingdoms, 1 Kalimdor) |
| `x`, `y` | position in percent of the zone map |
| `wx`, `wy` | world position in yards, for distances |
| `d` | dungeon (AreaTable id) when the objective is inside a dungeon; `x`/`y` are then its entrance |
| `s` | the sources spawning here: `[["n123", count], ...]` (`n` creature, `o` object, `v` friendly NPC: vendor, or hands the item over when spoken to) |
| `n` | number of spawn points in the cluster |
| `r` | mean distance of the spawn points from the centre, yards |
| `lv` | mean level of the creatures here |
| `el` | 1 if an elite creature is among them |

A starter or finisher has up to three places (spread spawn points of the same NPC). When a quest has several, those that only come with a script or during an event (no permanent spawn in vmangos) are left out as long as another one is always there. An objective has up to four places: clusters of the spawn points of all its sources (110 yards around the densest point, largest first).

### quests

| Key | Meaning |
|---|---|
| `n`, `de` | name (English; German when known) |
| `l`, `rl`, `ml` | quest level, required level, highest level the quest is still offered at |
| `xp`, `xs` | XP at full value and its source: `q` QuestieDB, `v` vmangos; missing when unknown |
| `r`, `cl` | race and class bit masks (Forever race bits: Skyborne Alliance 2^32, Skyborne Horde 2^33) |
| `z` | zone (>0, AreaTable id) or quest sort (<0) |
| `k` | kinds (`event` = holiday quest from the game event tables or quest sort Seasonal): `class`, `dungeon`, `elite`, `event`, `pvp`, `raid`, `rep`, `repeat`, `skill`, `spell`, `timed` |
| `pg` / `ps` | prerequisites: all of / one of |
| `pa`, `ch` | parent quest / child quests |
| `ex` | quests that exclude this one |
| `bc`, `br` | this quest is a breadcrumb for / the breadcrumbs leading here |
| `nx` | next quest in the chain |
| `ac`, `as`, `db` | available until completed / available starting with / disabled by (QuestieDB fields) |
| `s` | starters: `["n", npc, [places]]`, `["o", object, [places]]`, `["i", item, [places], {source: yield}]` |
| `o` | objectives, see below |
| `e` | finishers: `["n", npc, [places]]`, `["o", object, [places]]` |
| `t` | objective text lines (English) |

Objectives: `{"t": type, "id": [kind, id], "c": count, "p": [places], "y": {source: yield}, "x": text}`.
Types: `kill`, `use` (use a quest item on the creature), `object`, `item`, `explore`, `rep`, `spell`, `hint` (extra map marks QuestieDB gives for objectives it has no spawns for; `i` is the objective index).
`c` is missing when no source has the count; the addon reads the real count from the game once the quest is in the log. A yield is the expected number of items per kill or per opened object, from vmangos loot tables; `null` when the chance is unknown. Friendly NPCs (`v`) have a yield of 1000.

What the player does and how sure a chance is (only where it says more than the type):

- `a`: `kill`, `collect`, `useitem`, `use`, `talk` or `explore`; `u`: the item to use for it. Decided per objective from an entry of `overrides/acts.json`, the English objective text, QuestieDB's icon, the spell the quest asks for, and a usable item for somebody of the own faction, in this order. Where the sources disagree or say nothing, the objective is listed in `report.md`.
- `m`: 1 when the creature only counts (a hidden credit marker): its name says nothing.
- `ye`: 1 when the yields are a guess (the item comes out of a container).
- `ch`: `{source: chance}` where the chance of at least one item is not the yield, because several come at once.

### npcs, objects, items, zones

- npc: `n`, `de`, `sub` title, `lv` [min, max], `el` rank, `f` friendly to (`A`, `H`, `AH`), `fl` npc flags
- object, item: `n`, `de`
- zone: `n`, `de`, `m` UiMap id, `c` continent

## Corrections by hand

- `overrides/quests.json`: `{"<quest id>": {field: value}}` merged over the built quest; `null` removes a field.
- `overrides/exclude.json`: `[quest ids]` that are not in the game.
- `overrides/acts.json`: `[{"quest", "target", "act", "item", "why"}]`, what the player does for an objective where no source has it right; `target` is the creature or object id.

## Run it locally

Python 3.9 or newer, standard library only.

```
python -m unittest discover -s tests -t .
python -m pipeline.build            # newest wago build, newest stable QuestieDB release, vmangos db_latest
python -m pipeline.build --offline  # cached sources only
python -m pipeline.validate
```

## Automation

`.github/workflows/update.yml` runs the tests, the build and the validation every day and commits `data/` when something changed.

## Known limits

- Positions are spawn points, not paths: walking distances are straight lines.
- Objective counts and drop chances come from vmangos and are missing for quests and items new in Forever.
- XP is the full value; the game lowers it for quests far below the character's level.
