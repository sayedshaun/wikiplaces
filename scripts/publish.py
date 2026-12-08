#!/usr/bin/env python3
"""
The release side of the monthly run, in two steps (see .github/workflows/monthly.yml).

Each month has its own release, `snapshot-YYYY-MM`, a pre-release while it is built. A
country's files are added to it as soon as that country is built, so a run that stops
loses nothing: the next run (the next day's, or one started by hand) builds only the
countries the month's release does not hold yet. The previous month's release stays the
latest, complete set until the new one is finished.

  stage   one country, right after its build: its database under the release's
          name, checked against the latest release's index.json (prev/). A new build
          with under 80% of the places that index gives the country is refused
          (exit 1, nothing staged): something broke.
            python3 -I scripts/publish.py stage bd \
                --built out --previous prev --release release

  finish  the month: index.json and the notes, from the databases the month's
          release holds (cur/). When it is complete, the countries it lacks (refused,
          or failing to the end) get the previous release's database (prev/).
            python3 -I scripts/publish.py finish --current cur --previous prev \
                --release release --countries "bd np" [--complete]

  reindex one country, right after its database replaced the one in a finished release
          (the latest): the release's index.json (cur/) with that country's entry
          made from the new database, so phones never get a file the index does not
          match for longer than the two uploads take. A release still being built
          needs none: no phone reads it until finish writes its whole index.
            python3 -I scripts/publish.py reindex bd --index cur/index.json \
                --release release --out idx/index.json

  retry   which countries the run was asked to build but did not (a Wikimedia
          outage, a refused build): retry.json in the release, which the next daily
          run builds again, each country up to MAX_TRIES times.
            python3 -I scripts/publish.py retry --current cur --requested "bd np" \
                --since 2027-01-01T03:00:00Z --previous-file old/retry.json \
                --out release/retry.json

  issue   the body of the "Coordinates to check" issue, from the month's
          coordinates-to-check.csv: the most popular places first.
            python3 -I scripts/publish.py issue --csv release/coordinates-to-check.csv \
                --tag snapshot-2027-01 --repo owner/name

A release holds one file per country, <cc>.sqlite.gz: its places and photos in one
SQLite database (see scripts/sqlite_db.py), whose meta table says when it was built,
its counts and its credits. index.json lists every country: when it was built, its
counts, and its database's name, size and sha256. coordinates-to-check.csv lists, for
every country, the places whose Wikipedia and Wikidata points disagree and that the
build could not settle: to fix by hand in fixes/<cc>.json.
"""

import argparse
import csv
import datetime
import gzip
import hashlib
import json
import pathlib
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sqlite_db

MIN_SHARE = 0.8
FORMAT = 3


def db_name(cc: str) -> str:
    """The release's database file of one country."""
    return f"{cc}.sqlite.gz"


def package(
    cc: str, places: list[dict], photos: dict, version: dict, release: pathlib.Path
) -> None:
    """One country's places and photos into `release` as <cc>.sqlite.gz."""
    release.mkdir(parents=True, exist_ok=True)
    meta = {k: v for k, v in version.items() if k not in ("files", "partial")}
    meta["format"] = FORMAT
    with tempfile.TemporaryDirectory() as tmp:
        db = pathlib.Path(tmp) / f"{cc}.sqlite"
        sqlite_db.write(db, places, photos, meta)
        sqlite_db.gzip_to(db, release / db_name(cc))


def describe(path: pathlib.Path) -> dict:
    """A released database's entry in index.json, from its meta table and its bytes."""
    data = path.read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        db = pathlib.Path(tmp) / "db.sqlite"
        db.write_bytes(gzip.decompress(data))
        con = sqlite3.connect(db)
        try:
            meta = dict(con.execute("SELECT key, value FROM meta"))
        finally:
            con.close()
    return {
        "country": meta["country"],
        "built": meta["built"],
        "places": int(meta["places"]),
        "photos": int(meta["photos"]),
        "file": path.name,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


# the columns of coordinates-to-check.csv
CHECK_COLUMNS = [
    "country",
    "id",
    "name",
    "popularity",
    "km_apart",
    "latitude",
    "longitude",
    "wikidata_latitude",
    "wikidata_longitude",
]
CHECKS_FILE = "coordinates-to-check.csv"
# how many places the issue lists
ISSUE_ROWS = 100
# how many runs in a row may fail to build a country before the daily run stops trying
MAX_TRIES = 3


def retry(
    current: pathlib.Path,
    requested: list[str],
    since: str,
    previous: dict[str, int],
    max_tries: int = MAX_TRIES,
) -> dict[str, int]:
    """
    The countries to build again and how many runs have failed each: those this run
    was asked to build whose database in the release (current/) is missing or older
    than the run (`since`), on top of the earlier list's countries this run did not
    try. A country is dropped once built, or after max_tries failed runs.
    """
    out = {cc: n for cc, n in previous.items() if cc not in requested}
    for cc in requested:
        f = current / db_name(cc)
        if f.exists() and describe(f)["built"] >= since:
            continue
        if previous.get(cc, 0) + 1 <= max_tries:
            out[cc] = previous.get(cc, 0) + 1
    return dict(sorted(out.items()))


def coordinate_checks(path: pathlib.Path) -> list[dict]:
    """A released database's places to check by hand (none in older builds)."""
    with tempfile.TemporaryDirectory() as tmp:
        db = pathlib.Path(tmp) / "db.sqlite"
        db.write_bytes(gzip.decompress(path.read_bytes()))
        con = sqlite3.connect(db)
        try:
            row = con.execute(
                "SELECT value FROM meta WHERE key = 'coordinate_checks'"
            ).fetchone()
            country = con.execute(
                "SELECT value FROM meta WHERE key = 'country'"
            ).fetchone()
        finally:
            con.close()
    if not row:
        return []
    return [{"country": country[0], **c} for c in json.loads(row[0])]


def write_checks(rows: list[dict], path: pathlib.Path) -> None:
    """coordinates-to-check.csv: the most popular first, then the furthest apart."""
    rows = sorted(
        rows, key=lambda r: (-r["popularity"], -r["km_apart"], r["country"], r["id"])
    )
    with path.open("w", newline="") as f:
        out = csv.DictWriter(f, CHECK_COLUMNS, extrasaction="ignore")
        out.writeheader()
        out.writerows(rows)


def issue_body(
    csv_path: pathlib.Path, tag: str, repo: str, top: int = ISSUE_ROWS
) -> str:
    """The "Coordinates to check" issue: how to fix, then the first rows of the CSV."""
    with csv_path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    url = f"https://github.com/{repo}/releases/download/{tag}/{CHECKS_FILE}"
    lines = [
        (
            f"**{len(rows)} places** in `{tag}` whose Wikipedia and Wikidata "
            "coordinates lie more than 25 km apart, where the build could not tell "
            f"which is right. All of them: [{CHECKS_FILE}]({url}). This issue is "
            "rewritten by every monthly build."
        ),
        "",
        (
            "To fix one: find where the place really is (its article, "
            "OpenStreetMap), then add it to `fixes/<cc>.json` under `coordinates` as "
            "`[longitude, latitude]`, with a note; or correct Wikipedia or Wikidata, "
            "and the next month picks it up."
        ),
        "",
    ]
    if rows:
        lines += [
            f"The {min(top, len(rows))} most popular, then the furthest apart:",
            "",
            "| Country | Place | Popularity | Apart | Wikipedia | Wikidata |",
            "|---|---|---|---|---|---|",
        ]
        for r in rows[:top]:
            wiki, _, page = r["id"].partition("-")
            lang = "bn" if wiki == "bnwp" else "en" if wiki == "wp" else None
            name = r["name"].replace("|", "\\|")
            link = (
                f"[{name}](https://{lang}.wikipedia.org/?curid={page})"
                if lang
                else name
            )
            lines.append(
                f"| {r['country']} | {link} `{r['id']}` | {r['popularity']} | "
                f"{r['km_apart']} km | {r['latitude']}, {r['longitude']} | "
                f"{r['wikidata_latitude']}, {r['wikidata_longitude']} |"
            )
    return "\n".join(lines) + "\n"


def released_places(prev: pathlib.Path, cc: str) -> int | None:
    """The country's places in the latest release's index.json (prev/), if it has it."""
    index = prev / "index.json"
    if not index.exists():
        return None
    entry = json.loads(index.read_text()).get("countries", {}).get(cc)
    return entry["places"] if entry else None


def stage(
    cc: str,
    built: pathlib.Path,
    prev: pathlib.Path,
    release: pathlib.Path,
    force: bool = False,
) -> str:
    """
    One country's new build into `release` under the release's names: 'new', 'first',
    'refused', 'partial' or 'none' (no places).
    """
    d = built / cc
    if not (d / "version.json").exists():
        print(f"{cc}: no build (no places, or it failed)")
        return "none"
    new = json.loads((d / "version.json").read_text())
    if new.get("partial"):
        print(f"{cc}: a partial build (--only or --no-local): not published")
        return "partial"
    old = released_places(prev, cc)
    if old and new["places"] < old * MIN_SHARE and not force:
        print(
            f"{cc}: refused: {new['places']} places, under {MIN_SHARE:.0%} of the "
            f"latest release's {old}"
        )
        return "refused"
    package(
        cc,
        json.loads((d / new["files"]["places"]).read_text()),
        json.loads((d / new["files"]["place_images"]).read_text()),
        new,
        release,
    )
    print(
        f"{cc}: {old} → {new['places']} places"
        if old
        else f"{cc}: first release, {new['places']} places"
    )
    return "new" if old else "first"


def reindex(
    cc: str, index_file: pathlib.Path, release: pathlib.Path, out: pathlib.Path
) -> dict:
    """
    The finished release's index with `cc`'s entry made from its new database in
    `release`, written to `out`. The other countries' entries are kept as they are.
    """
    index = json.loads(index_file.read_text())
    entry = describe(release / db_name(cc))
    index.setdefault("countries", {})[cc] = {
        k: v for k, v in entry.items() if k != "country"
    }
    index["countries"] = dict(sorted(index["countries"].items()))
    index["updated"] = datetime.datetime.now(datetime.UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n")
    return index


def finish(
    current: pathlib.Path,
    prev: pathlib.Path,
    release: pathlib.Path,
    countries: list[str],
    complete: bool,
) -> dict[str, str]:
    """
    Writes index.json and notes.md for the month's release into `release`; when
    `complete`, also the previous release's database of every wanted country the
    month lacks. Returns each country's state: 'built' (this month), 'carried'
    (previous database, now copied), 'missing' (none yet; when complete, none at all).
    """
    release.mkdir(parents=True, exist_ok=True)
    versions: dict[str, dict] = {}
    state: dict[str, str] = {}
    checks: list[dict] = []
    for f in sorted(current.glob("??.sqlite.gz")) if current.exists() else []:
        versions[f.name[:2]], state[f.name[:2]] = describe(f), "built"
        checks += coordinate_checks(f)
    for cc in countries:
        if cc in state:
            continue
        if complete and (prev / db_name(cc)).exists():
            shutil.copy(prev / db_name(cc), release / db_name(cc))
            versions[cc] = describe(release / db_name(cc))
            checks += coordinate_checks(release / db_name(cc))
            state[cc] = "carried"
        else:
            state[cc] = "missing"
    write_checks(checks, release / CHECKS_FILE)

    index = {
        "format": FORMAT,
        "updated": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "complete": complete,
        "countries": {
            cc: {k: v for k, v in v.items() if k != "country"}
            for cc, v in sorted(versions.items())
        },
    }
    (release / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1) + "\n"
    )

    label = {"built": "built this month", "carried": "previous month's files"}
    rows = [
        (
            f"| {v['country']} | {v['places']} | {v['photos']} | {v['built']} | "
            f"{label[state[cc]]} |"
        )
        for cc, v in sorted(versions.items())
    ]
    missing = sorted(cc for cc, s in state.items() if s == "missing")
    if complete:
        head = (
            "Places from Wikipedia and Wikidata, one SQLite database per country: "
            "`<cc>.sqlite.gz` (places, photos and a search index); `index.json` "
            "lists them with their size and sha256."
        )
    else:
        head = (
            f"**Being built.** {len(versions)} of {len(countries)} countries so far; "
            "the run carries on until all are done. "
            "Until then the previous release is the latest complete one."
        )
    lines = [
        head,
        "",
        "| Country | Places | Photos | Built | |",
        "|---|---|---|---|---|",
        *rows,
        "",
    ]
    if missing:
        lines += [
            f"{'No data' if complete else 'Not built yet'}: {' '.join(missing)}",
            "",
        ]
    lines.append(
        "Text: Wikipedia, CC BY-SA 4.0 (each place's `text_source_title` and "
        "`text_source_url`). Facts: Wikidata, "
        "CC0. Areas: geoBoundaries, CC BY 4.0. "
        "Photos are links to Wikimedia Commons, each under its own licence. The data "
        "files are under CC BY-SA 4.0: see DATA_LICENSE.md."
    )
    (release / "notes.md").write_text("\n".join(lines) + "\n")
    return state


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="step", required=True)
    s = sub.add_parser("stage", help="one country's new build")
    s.add_argument("country")
    s.add_argument("--built", default="out")
    s.add_argument("--previous", default="prev")
    s.add_argument("--release", default="release")
    s.add_argument("--force", action="store_true")
    f = sub.add_parser(
        "finish", help="index.json and notes; carry the rest when complete"
    )
    f.add_argument("--current", default="cur")
    f.add_argument("--previous", default="prev")
    f.add_argument("--release", default="release")
    f.add_argument(
        "--countries", required=True, help="every wanted country, space separated"
    )
    f.add_argument("--complete", action="store_true")
    x = sub.add_parser("reindex", help="a finished release's index, one country new")
    x.add_argument("country")
    x.add_argument("--index", required=True, help="the release's index.json")
    x.add_argument("--release", default="release")
    x.add_argument("--out", required=True)
    r = sub.add_parser("retry", help="the countries the next daily run builds again")
    r.add_argument("--current", default="cur")
    r.add_argument("--requested", required=True, help="this run's countries")
    r.add_argument("--since", required=True, help="when this run began (UTC, ISO)")
    r.add_argument("--previous-file", default="", help="the release's retry.json")
    r.add_argument("--out", default="release/retry.json")
    i = sub.add_parser("issue", help="the Coordinates to check issue, from the CSV")
    i.add_argument("--csv", default=f"release/{CHECKS_FILE}")
    i.add_argument("--tag", required=True)
    i.add_argument("--repo", required=True, help="owner/name")
    args = ap.parse_args()

    if args.step == "retry":
        old = pathlib.Path(args.previous_file) if args.previous_file else None
        todo = retry(
            pathlib.Path(args.current),
            args.requested.lower().split(),
            args.since,
            json.loads(old.read_text()) if old and old.exists() else {},
        )
        out = pathlib.Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(todo, indent=1) + "\n")
        print(f"to build again: {todo or 'none'}")
        return 0
    if args.step == "reindex":
        cc = args.country.lower()
        reindex(
            cc,
            pathlib.Path(args.index),
            pathlib.Path(args.release),
            pathlib.Path(args.out),
        )
        print(f"{cc}: index.json updated")
        return 0
    if args.step == "issue":
        sys.stdout.write(issue_body(pathlib.Path(args.csv), args.tag, args.repo))
        return 0

    if args.step == "stage":
        result = stage(
            args.country.lower(),
            pathlib.Path(args.built),
            pathlib.Path(args.previous),
            pathlib.Path(args.release),
            args.force,
        )
        return 1 if result == "refused" else 0
    state = finish(
        pathlib.Path(args.current),
        pathlib.Path(args.previous),
        pathlib.Path(args.release),
        args.countries.lower().split(),
        args.complete,
    )
    counts = {
        s: sum(1 for x in state.values() if x == s) for s in sorted(set(state.values()))
    }
    print(f"{'complete' if args.complete else 'in progress'}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
