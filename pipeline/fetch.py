"""Download and cache the open data sources.

Copied from Zenial-Gear-Data (pipeline/fetch.py, GPL-3.0) and trimmed to the tables quests need.

Everything fetched here is untrusted data. Files are only ever parsed as data
(CSV, a small Lua table literal parser, read-only SQLite) and never executed.
"""
import csv
import io
import json
import os
import pathlib
import re
import shutil
import sqlite3
import time
import urllib.error
import urllib.request
import zipfile

USER_AGENT = "zenial-quest-data/1.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".cache")

WAGO_PRODUCT = "wowf"
WAGO_BUILDS_URL = "https://wago.tools/api/builds"
WAGO_CSV_URL = "https://wago.tools/db2/{table}/csv?build={build}&locale={locale}"
VMANGOS_RELEASE_URL = "https://api.github.com/repos/vmangos/core/releases/tags/db_latest"

MAX_CSV_BYTES = 80 * 1024 * 1024
MAX_LUA_BYTES = 40 * 1024 * 1024
MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_SQLITE_BYTES = 900 * 1024 * 1024

# Tables read from wago.tools and the locales they are needed in.
WAGO_TABLES = {
    "AreaTable": ["enUS", "deDE"],
    "UiMap": ["enUS", "deDE"],
    "UiMapAssignment": ["enUS"],
    "Map": ["enUS", "deDE"],
    "TaxiNodes": ["enUS", "deDE"],
    "TaxiPath": ["enUS"],
    "TaxiPathNode": ["enUS"],
}


class FetchError(RuntimeError):
    pass


def _get(url, limit, accept=None):
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers)
    last = None
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                buf = io.BytesIO()
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    buf.write(chunk)
                    if buf.tell() > limit:
                        raise FetchError("download exceeds size limit: " + url)
                return buf.getvalue()
        except FetchError:
            raise
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise FetchError("download failed: %s (%s)" % (url, last))


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def latest_wago_build():
    data = json.loads(_get(WAGO_BUILDS_URL, 5 << 20).decode("utf-8"))
    builds = data.get(WAGO_PRODUCT) or []
    if not builds:
        raise FetchError("no wago build for product " + WAGO_PRODUCT)
    version = builds[0].get("version")
    # The value ends up in URLs, paths and the workflow, so nothing but a plain build number is accepted.
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){3}", version):
        raise FetchError("unexpected wago build number")
    return version


def wago_dir(build):
    return os.path.join(CACHE, "wago", build)


def wago_csv_path(build, table, locale):
    return os.path.join(wago_dir(build), "%s.%s.csv" % (table, locale))


def fetch_wago(build, offline=False):
    """Make sure all wago tables of `build` are cached. Polite: 1 s between requests."""
    first = True
    for table, locales in WAGO_TABLES.items():
        for locale in locales:
            path = wago_csv_path(build, table, locale)
            if os.path.exists(path):
                continue
            if offline:
                raise FetchError("offline and missing cache: " + path)
            if not first:
                time.sleep(1.0)
            first = False
            url = WAGO_CSV_URL.format(table=table, build=build, locale=locale)
            data = _get(url, MAX_CSV_BYTES)
            head = data[:200].lstrip().lower()
            if head.startswith(b"<") or head.startswith(b"{") or b"," not in data[:2000]:
                raise FetchError("unexpected (non-CSV) answer for %s" % url)
            _write(path, data)


def csv_header(build, table, locale="enUS"):
    with open(wago_csv_path(build, table, locale), "r", encoding="utf-8", newline="") as fh:
        return next(csv.reader(fh))


def read_csv(build, table, locale="enUS"):
    """Return a list of dict rows (all values are str)."""
    path = wago_csv_path(build, table, locale)
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def cached_builds():
    base = os.path.join(CACHE, "wago")
    if not os.path.isdir(base):
        return []
    return sorted(os.listdir(base))


def fetch_vmangos(offline=False):
    """Return (sqlite path, version label). Downloads the db-sqlite-*.zip release asset."""
    base = os.path.join(CACHE, "vmangos")
    if offline:
        if not os.path.isdir(base):
            raise FetchError("offline and no vmangos cache")
        tags = sorted(os.listdir(base), key=lambda s: os.path.getmtime(os.path.join(base, s)))
        for tag in reversed(tags):
            p = os.path.join(base, tag, "mangos.sqlite")
            if os.path.exists(p):
                return p, tag
        raise FetchError("offline and incomplete vmangos cache")
    rel = json.loads(_get(VMANGOS_RELEASE_URL, 5 << 20, "application/vnd.github+json").decode("utf-8"))
    asset = None
    for a in rel.get("assets", []):
        if a["name"].startswith("db-sqlite-") and a["name"].endswith(".zip"):
            asset = a
            break
    if asset is None:
        raise FetchError("vmangos db-sqlite asset not found")
    # asset name carries the commit, e.g. db-sqlite-a01f5fd.zip
    tag = asset["name"][len("db-sqlite-"):-len(".zip")]
    if not tag.isalnum():
        raise FetchError("unexpected vmangos asset name")
    out = os.path.join(base, tag, "mangos.sqlite")
    if not os.path.exists(out):
        if asset["size"] > MAX_ZIP_BYTES:
            raise FetchError("vmangos asset too large")
        data = _get(asset["browser_download_url"], MAX_ZIP_BYTES)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [i for i in zf.infolist()
                       if not i.is_dir() and i.filename.split("/")[-1] == "mangos.sqlite"]
            if len(members) != 1:
                raise FetchError("expected exactly one mangos.sqlite in the archive")
            info = members[0]
            if info.file_size > MAX_SQLITE_BYTES:
                raise FetchError("sqlite file too large")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".part"
            with zf.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            os.replace(tmp, out)
    return out, tag


def open_sqlite_readonly(path):
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn
