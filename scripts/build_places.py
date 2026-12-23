#!/usr/bin/env python3
"""
Builds the places snapshot of one country, several, or every country in
config/countries.json, from Wikipedia (English and the country's own languages) and
Wikidata, into out/<cc>/:

  places-<hash>.json        the places, with each page's lead text and its CC BY-SA
                            source
  place_images-<hash>.json  each place's photo (its page's, else Wikidata's): links
                            to Wikimedia's image servers, with author and licence
                            (no photo is copied)
  version.json              which files are current, when they were built and how
                            many places they hold

The file names carry a hash of their content, so a reader (and any cache) can keep a
file for good and only version.json changes. Nothing is uploaded here: the monthly
GitHub workflow publishes the result.

  python3 -I scripts/build_places.py bd
  python3 -I scripts/build_places.py bd np in
  # every country; one built in the last 20 days is skipped
  python3 -I scripts/build_places.py all --skip-days 20
  # a quick check
  python3 -I scripts/build_places.py bd --only "Hill stations" \
      --expect "Sajek Valley,Chimbuk hill"

A country's settings: countries/default.json, under countries/generated.json
(make_countries.py), under countries/<cc>.json. Its areas: the folder its own file names
under "areas" (areas/bd), else geoBoundaries (kept in out/_areas/).
"""

import argparse
import datetime
import hashlib
import json
import pathlib
import sys
import traceback

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import assemble
import wiki

from areas import Areas

HERE = pathlib.Path(__file__).resolve().parent.parent
COUNTRIES = HERE / "config/countries.json"
PLACE_TYPES = HERE / "config/place_types.json"
FILTERS = HERE / "config/filters.json"
FORMAT = 1
# how many coordinates to check a build prints (the furthest apart)
SHOW_DOUBTS = 20


def coordinate_checks(doubts: list[dict], places: list[dict]) -> list[dict]:
    """The places to check by hand, as version.json and meta keep them."""
    popularity = {p["id"]: p["popularity"] for p in places}
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "popularity": popularity[r["id"]],
            "latitude": r["lat"],
            "longitude": r["lon"],
            "wikidata_latitude": r["coord_wikidata"][0],
            "wikidata_longitude": r["coord_wikidata"][1],
            "km_apart": r["coord_doubt"],
        }
        for r in doubts
        if r["id"] in popularity and r.get("coord_wikidata")
    ]


def settings(code: str) -> dict:
    """
    default.json, then the generated line, then the country's own file; plus
    config/countries.json (its Wikipedia name, whether it has areas).
    """
    known = {c["code"]: c for c in json.loads(COUNTRIES.read_text())}
    if code not in known:
        raise SystemExit(f"{code}: not in config/countries.json")
    cfg = json.loads((HERE / "countries/default.json").read_text())
    cfg.update(
        json.loads((HERE / "countries/generated.json").read_text()).get(code, {})
    )
    own = HERE / "countries" / f"{code.lower()}.json"
    if own.exists():
        cfg.update(json.loads(own.read_text()))
    cfg.update(
        code=code,
        wiki_name=cfg.get("wiki_name") or known[code]["wiki"],
        has_areas=known[code].get("areas", True),
    )
    cfg.pop("about", None)
    return cfg


def load_types(cfg: dict, data: pathlib.Path | None) -> tuple[list[dict], list[str]]:
    """
    The place types (config/place_types.json, or the country's areas folder's own), plus
    the snapshot's extra categories, each placed before the one it names, then the
    types found through Wikidata (config/place_types.json's "wikidata", each with its
    "classes").
    """
    own = data / "place_types.json" if data else None
    pt = json.loads((own if own and own.exists() else PLACE_TYPES).read_text())
    types = [dict(t) for t in pt["wikipedia"]]
    for extra in cfg.get("extra_wikipedia", []):
        at = next(
            (i for i, t in enumerate(types) if t["wiki"] == extra.get("before")),
            len(types),
        )
        types.insert(at, {k: v for k, v in extra.items() if k != "before"})
    types += [dict(t) for t in json.loads(PLACE_TYPES.read_text()).get("wikidata", [])]
    return types, pt.get("not_a_sight", [])


def wikidata_records(
    w: wiki.Wiki,
    code: str,
    cfg: dict,
    langs: list[str],
    wd_types: list[tuple[int, dict]],
    countries: list[str],
    records: list[dict],
) -> list[dict]:
    """
    The pages of the places Wikidata knows in the country (wiki.sights) that `records`
    do not hold yet, as records of the first type whose classes they are, marked `via`
    "wikidata": at most the country's "wikidata_max", the best known first, so that a
    big country's build ends in time.
    """
    type_of: dict[str, int] = {}
    for i, t in wd_types:
        for c in t["classes"]:
            type_of.setdefault(c, i)
    heritage = next((t["classes"][0] for _, t in wd_types if t.get("heritage")), None)
    have = {r["qid"] for r in records if r.get("qid")}
    found = [
        p
        for p in wiki.sights(
            w,
            countries,
            list(type_of),
            langs,
            cfg.get("wikidata_min_sites", 0),
            heritage,
        )
        if p["qid"] not in have
    ]
    most = cfg.get("wikidata_max")
    print(
        f"{code} Wikidata: {len(found)} places no category gave"
        + (f", taking the {most} best known" if most and len(found) > most else "")
    )
    found = found[:most] if most else found
    return page_records(w, langs, found, type_of, None, "wikidata")


def page_records(
    w: wiki.Wiki,
    langs: list[str],
    found: list[dict],
    type_of: dict[str, int],
    default: int | None,
    via: str,
) -> list[dict]:
    """
    The records of places found through Wikidata (as wiki.places gives them): each its
    page's details, the type of its first root (else `default`), and `via`.
    """
    out: list[dict] = []
    for lang in langs:
        mine = [p for p in found if p["lang"] == lang]
        if not mine:
            continue
        ids = wiki.page_ids(w, lang, [p["title"] for p in mine])
        details = wiki.page_details(w, lang, sorted(set(ids.values())))
        for p in mine:
            pid = ids.get(p["title"])
            kind = type_of[p["roots"][0]] if p["roots"] else default
            if pid in details and kind is not None:
                out.append({**details[pid], "type": kind, "via": via})
    return out


# what Wikidata calls a place one can go to (a building, a bridge, a cape, a pond),
# unlike an event, a company or a troupe
PLACES = {"Q618123": "geographical feature", "Q2221906": "geographic location"}
# areas and settlements: Wikidata calls them places too, but one without coordinates is
# a village or a district, not a spot in it
SETTLEMENTS = {
    "Q486972": "human settlement",
    "Q56061": "administrative territorial entity",
}
# areas too large to say where in them a place is
LARGE_AREAS = {
    "Q6256": "country",
    "Q3624078": "sovereign state",
    "Q10864048": "first-level administrative country subdivision",
}


def area_points(w: wiki.Wiki, qids: list[str]) -> dict[str, tuple[float, float]]:
    """The points of the areas (districts, towns) places are in, large ones left out."""
    if not qids:
        return {}
    info = wiki.wikidata(w, qids)
    roots = wiki.class_roots(
        w,
        sorted({c for i in info.values() for c in i.get("classes", [])}),
        list(LARGE_AREAS),
    )
    large = assemble.items_of(info, roots, LARGE_AREAS)
    return {q: i["coord"] for q, i in info.items() if i.get("coord") and q not in large}


def wikivoyage_records(
    w: wiki.Wiki,
    code: str,
    langs: list[str],
    wd_types: list[tuple[int, dict]],
    countries: list[str],
    records: list[dict],
) -> list[dict]:
    """
    The pages of the places English Wikivoyage's articles on the country list to see or
    to do that `records` do not hold yet, marked `via` "wikivoyage": of the first type
    whose classes they are, else, when Wikidata calls them a place (PLACES), the type
    marked "default". A listing that is itself a Wikivoyage destination (a town to go on
    to, "[[Hakuba]]") is none.
    """
    type_of: dict[str, int] = {}
    for i, t in wd_types:
        for c in t["classes"]:
            type_of.setdefault(c, i)
    default = next((i for i, t in wd_types if t.get("default")), None)
    articles = wiki.wikivoyage_articles(w, countries)
    listed = wiki.wikivoyage_listings(w, list(articles))
    destinations = set(articles.values())
    have = {r["qid"] for r in records if r.get("qid")}
    qids = {
        x["wikidata"]
        for x in listed
        if x["wikidata"] and not x["name"].startswith("[[")
    } - destinations
    found = []
    for p in wiki.item_places(
        w, sorted(qids - have), list(type_of) + list(PLACES), langs
    ):
        kinds = [r for r in p["roots"] if r in type_of]
        # of no kind of sight, it must at least be a place: not a festival, a company,
        # a troupe ("Lake Suwa Fireworks Festival", "Tokyo Stock Exchange")
        if kinds or set(p["roots"]) & set(PLACES):
            found.append({**p, "roots": kinds})
    print(
        f"{code} Wikivoyage: {len(listed)} listings in {len(articles)} articles, "
        f"{len(qids)} with a Wikidata item, {len(found)} of them new"
    )
    return page_records(w, langs, found, type_of, default, "wikivoyage")


def build_country(code: str, args, w: wiki.Wiki) -> dict | None:
    """
    Builds one country into out/<cc>/ and returns its version.json, or None when it has
    no places.
    """
    cfg = settings(code)
    cc = code.lower()
    fixes_file = HERE / "fixes" / f"{cc}.json"
    fixes = json.loads(fixes_file.read_text()) if fixes_file.exists() else {}
    data = HERE / cfg["areas"] if cfg.get("areas") else None
    types, not_a_sight = load_types(cfg, data)
    if args.only:
        types = [t for t in types if args.only.lower() in t["label"].lower()]
    areas = (
        Areas.bundled(data)
        if data
        else Areas.geoboundaries(
            cfg["iso3"], pathlib.Path(args.out) / "_areas", log=print
        )
    )
    depth = cfg.get("depth", {})
    filters = json.loads(FILTERS.read_text())
    whole_words = filters["not_a_sight"]
    # every class a sight is, whichever types this build reads (--only)
    sight_classes = [
        c
        for t in json.loads(PLACE_TYPES.read_text()).get("wikidata", [])
        for c in t["classes"]
    ]
    blocked_classes = list(filters.get("not_a_sight_classes", {}))
    never_classes = list(filters.get("never_a_sight_classes", {}))
    langs = ["en"] + (
        []
        if args.no_local
        else [lang for lang in cfg.get("local_wikis", []) if lang != "en"]
    )

    # the Wikipedias a place found through Wikidata or Wikivoyage may have its page on:
    # those above first, then any other people write (its page is then in that language)
    page_langs = langs + (
        []
        if args.no_local
        else [lang for lang in cfg.get("other_wikis", []) if lang not in langs]
    )

    # the types read from Wikipedia's categories, by their place in `types`
    en_cats = {
        i: "Category:" + t["wiki"].replace("{country}", cfg["wiki_name"])
        for i, t in enumerate(types)
        if t.get("wiki")
    }
    cats = {"en": {c: c for c in en_cats.values()}}
    for lang in langs[1:]:
        cats[lang] = wiki.local_categories(w, lang, list(en_cats.values()))
        print(
            f"{code} {lang}: {len(cats[lang])} of {len(en_cats)} categories have a "
            "page there"
        )

    # every page of every type, English first, then each local language: the order
    # decides which type and which language a place keeps
    records: list[dict] = []
    for lang in langs:
        found: list[tuple[int, int]] = []
        for i, en in en_cats.items():
            cat = cats[lang].get(en)
            if not cat:
                continue
            pages = wiki.category_pages(
                w, lang, cat, depth.get(types[i]["wiki"], depth.get("default", 1))
            )
            if pages:
                print(
                    f"{code} {lang}  {types[i]['label']:<22} {len(pages):>5} pages "
                    f" ({cat})"
                )
            found += [(i, pid) for pid, _ in pages]
        details = wiki.page_details(
            w, lang, sorted({pid for _, pid in found}), categories=True
        )
        records += [{**details[pid], "type": i} for i, pid in found if pid in details]

    # then what Wikidata knows of the country that no category gave: Japan's temples
    # and shrines, which its Wikipedia files under each prefecture
    countries = wiki.country_items(w, code)
    wd_types = [(i, t) for i, t in enumerate(types) if t.get("classes")]
    if wd_types and countries and not args.no_wikidata:
        records += wikidata_records(
            w, code, cfg, page_langs, wd_types, countries, records
        )
    # and the places Wikivoyage's travellers list to see and do
    if wd_types and countries and not args.no_wikivoyage:
        records += wikivoyage_records(w, code, page_langs, wd_types, countries, records)

    # Wikidata gives coordinates Wikipedia lacks, the English name of a page that exists
    # only in another language, and how many Wikipedias have a page on each place (to
    # rank them)
    wd = wiki.wikidata(w, [r["qid"] for r in records if r.get("qid")])
    # a page in another language whose item has an English page takes that page's id
    # (assemble.place_id), so the place keeps the id an English page gave it
    en_titles = sorted(
        {
            wd[r["qid"]]["enwiki"]
            for r in records
            if r["wiki"] != "en" and wd.get(r.get("qid"), {}).get("enwiki")
        }
    )
    en_ids = wiki.page_ids(w, "en", en_titles)
    for info in wd.values():
        if info.get("enwiki") in en_ids:
            info["en_pageid"] = en_ids[info["enwiki"]]
    # this country and the states it belongs to: Wikidata places Réunion's sights in
    # France
    ours = wiki.sovereigns(w, code)
    # what each place is (P31), against what a sight is and what no sight is
    roots_of = wiki.class_roots(
        w,
        sorted({c for info in wd.values() for c in info.get("classes", [])}),
        sight_classes + blocked_classes + never_classes + [*PLACES, *SETTLEMENTS],
    )
    sight_items = assemble.items_of(wd, roots_of, sight_classes)
    # roughly where the places without coordinates are, for an app that shows them; one
    # that puts every place on a map leaves them out ("approximate": false)
    rough: dict = {}
    if cfg.get("approximate"):
        place_items = sight_items | (
            assemble.items_of(wd, roots_of, PLACES)
            - assemble.items_of(wd, roots_of, SETTLEMENTS)
        )
        unlocated = {
            r["qid"]
            for r in records
            if r.get("qid") in wd and r["lat"] is None and not wd[r["qid"]].get("coord")
        }
        rough = assemble.rough_points(
            records,
            wd,
            area_points(w, sorted({a for q in unlocated for a in wd[q]["within"]})),
            areas.territory,
            areas.district_of,
            place_items,
        )
    no_sights = assemble.no_sight_items(
        wd, roots_of, sight_classes, blocked_classes, never_classes
    )
    kept = assemble.cap(
        assemble.select(
            records,
            code,
            not_a_sight,
            areas.territory,
            wd,
            fixes,
            whole_words,
            ours,
            no_sights,
            cfg.get("wikidata_min_sites", 0),
            sight_items,
            rough,
        ),
        types,
    )
    print(
        f"{code} kept {len(kept)} places from "
        f"{len({(r['wiki'], r['pageid']) for r in records})} pages"
    )
    # Wikipedia and Wikidata disagree and nothing ruled either out: fix by hand in
    # fixes/<cc>.json (or on Wikipedia or Wikidata). The furthest apart first, and only
    # a few: large areas (forests, plains) often differ by tens of km and are fine.
    doubts = sorted(
        (r for r in kept if r["coord_doubt"]), key=lambda r: -r["coord_doubt"]
    )
    if doubts:
        print(f"{code} coordinates to check: {len(doubts)}, the furthest apart:")
    for r in doubts[:SHOW_DOUBTS]:
        print(
            f"  {r['id']} {r['name']} ({r['lat']}, {r['lon']}), Wikidata's"
            f" {r['coord_doubt']} km away"
        )
    if not kept:
        return None

    # a place found by its page in another language may have an English page too: its
    # text is that page's (assemble.build), and its own page's only when that has none
    for r in kept:
        info = wd.get(r.get("qid")) or {}
        if r["wiki"] != "en" and info.get("en_pageid"):
            r["en_page"] = {"pageid": info["en_pageid"], "title": info["enwiki"]}
    english = {r["pageid"] for r in kept if r["wiki"] == "en"} | {
        r["en_page"]["pageid"] for r in kept if r.get("en_page")
    }
    summaries: dict = {
        ("en", pid): t for pid, t in wiki.extracts(w, "en", sorted(english)).items()
    }
    images: dict = {}
    for lang in page_langs:
        mine = [r for r in kept if r["wiki"] == lang]
        if not mine:
            continue
        if lang != "en":
            ids = [r["pageid"] for r in mine if not assemble.english_text(r, summaries)]
            summaries.update(
                {(lang, pid): t for pid, t in wiki.extracts(w, lang, ids).items()}
            )
        images.update(
            {
                (lang, f): v
                for f, v in wiki.image_info(
                    w, lang, [r["image"] for r in mine if r.get("image")]
                ).items()
            }
        )

    # A place whose page has no photo that can be used (none, or only a non-free one
    # kept on that Wikipedia) gets Wikidata's photo, else its photo of the place's
    # inside or at night: files on Wikimedia Commons, so any Wikipedia's API describes
    # them. (The lead photo of its page in another language was tried: it was mostly a
    # map, and sometimes of another place.)
    lacking = [
        r for r in kept if not assemble.usable(images.get((r["wiki"], r.get("image"))))
    ]
    for r in lacking:
        r["more_photos"] = assemble.photo_choices(r)
    need = [f for r in lacking for f in r["more_photos"]]
    images.update(
        {("commons", f): v for f, v in wiki.image_info(w, "en", need).items()}
    )

    def area_of(lon: float, lat: float) -> tuple[str, str]:
        d = areas.district_of(lon, lat)
        return d.slug, d.division

    not_a_photo = json.loads(FILTERS.read_text())["not_a_photo"]
    places, photos = assemble.build(
        kept, types, area_of, summaries, images, not_a_photo
    )

    out = pathlib.Path(args.out) / cc
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, body in (("places", places), ("place_images", photos)):
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        fname = f"{name}-{hashlib.sha256(text.encode()).hexdigest()[:12]}.json"
        (out / fname).write_text(text)
        files[name] = fname

    def count(key: str) -> dict:
        return {
            k: sum(1 for p in kept if p[key] == k)
            for k in sorted({p[key] for p in kept})
        }

    version = {
        "format": FORMAT,
        "country": code,
        "built": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "partial": bool(
            args.only or args.no_local or args.no_wikidata or args.no_wikivoyage
        ),
        "places": len(places),
        "photos": len(photos),
        "files": files,
        "by_language": count("wiki"),
        "coordinates_from": count("coord_source"),
        # every place whose two points disagree and nothing settled which is right,
        # the furthest apart first: for a hand fix (publish.py gathers them all into
        # the release's coordinates-to-check.csv)
        "coordinate_checks": coordinate_checks(doubts, places),
        # how many of the country's World Heritage Sites (and their parts) it holds
        "coverage": assemble.coverage(places, wiki.world_heritage(w, countries))
        if countries
        else None,
        "areas": cfg["areas"] if data else "geoBoundaries gbOpen",
        "credits": {
            "text": "Wikipedia, CC BY-SA 4.0: each place's text_source names its page",
            "facts": "Wikidata, CC0",
            "areas": (
                "geoBoundaries (www.geoboundaries.org), CC BY 4.0 and each dataset's "
                "own open licence"
            ),
            "photos": (
                "Wikimedia Commons, each photo under its own licence (photos: "
                "author, license)"
            ),
        },
    }
    (out / "version.json").write_text(
        json.dumps(version, ensure_ascii=False, indent=1) + "\n"
    )
    print(
        f"{code} wrote {out}: {len(places)} places, {len(photos)} photos; by "
        f"language {version['by_language']}, coordinates from "
        f"{version['coordinates_from']}"
    )
    cov = version["coverage"]
    if cov and cov["checked"]:
        print(
            f"{code} World Heritage places found: {cov['found']} of {cov['checked']}"
            + (f"; missing: {', '.join(cov['missing'][:30])}" if cov["missing"] else "")
        )
    names = {p["name"].lower(): p for p in places}
    for want in filter(None, (s.strip() for s in args.expect.split(","))):
        p = names.get(want.lower())
        where = (
            (
                f"  ({p['id']}, {p['category']}, {p['district']}, photo: "
                f"{'yes' if p['id'] in photos else 'no'})"
            )
            if p
            else ""
        )
        print(f"  {'found  ' if p else 'MISSING'} {want}{where}")
    return version


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "countries",
        nargs="+",
        help=(
            "two-letter codes (bd np), or 'all' for every country in "
            "config/countries.json"
        ),
    )
    ap.add_argument(
        "--out",
        default=str(HERE / "out"),
        help="where to write (default out/)",
    )
    ap.add_argument(
        "--only",
        help=(
            "read only the types whose label contains this (a quick check; never "
            "uploaded)"
        ),
    )
    ap.add_argument(
        "--no-local",
        action="store_true",
        help="English Wikipedia only (never uploaded)",
    )
    ap.add_argument(
        "--no-wikidata",
        action="store_true",
        help="Wikipedia's categories only, no places found through Wikidata (never "
        "uploaded)",
    )
    ap.add_argument(
        "--no-wikivoyage",
        action="store_true",
        help="no places found through Wikivoyage's listings (never uploaded)",
    )
    ap.add_argument(
        "--skip-days",
        type=float,
        default=0,
        help="skip a country whose build in --out is newer than this many days",
    )
    ap.add_argument(
        "--expect",
        default="",
        help=(
            "names that must be in the result, comma separated: listed found or missing"
        ),
    )
    args = ap.parse_args()
    wiki.user_agent()  # stops here, before any work, when no contact is set

    known = json.loads(COUNTRIES.read_text())
    if args.countries == ["all"]:
        codes = [c["code"] for c in known if c.get("areas", True)]
    else:
        codes = [c.upper() for c in args.countries]
    w = wiki.Wiki()
    done, empty, failed, skipped = [], [], [], []
    now = datetime.datetime.now(datetime.UTC)
    for code in codes:
        prev = pathlib.Path(args.out) / code.lower() / "version.json"
        if args.skip_days and prev.exists():
            built = datetime.datetime.strptime(
                json.loads(prev.read_text())["built"], "%Y-%m-%dT%H:%M:%SZ"
            ).replace(tzinfo=datetime.UTC)
            if (now - built).total_seconds() < args.skip_days * 86400:
                skipped.append(code)
                continue
        # each country has the whole budget for waiting on busy servers
        w.busy = w.limited = 0.0
        try:
            (done if build_country(code, args, w) else empty).append(code)
        except KeyboardInterrupt:
            raise
        except Exception:  # noqa: BLE001 (one country must never stop the rest)
            # one country's failure (geoBoundaries down, an odd page) never stops the
            # others; it is listed at the end
            traceback.print_exc()
            failed.append(code)
    print(
        f"\nbuilt {len(done)}, no places {len(empty)}, failed {len(failed)}, "
        f"skipped {len(skipped)}; {w.calls} Wikimedia requests"
    )
    if empty:
        print("  no places: " + " ".join(empty))
    if failed:
        print("  failed (run them again): " + " ".join(failed))
    return 1 if failed and not done else 0


if __name__ == "__main__":
    sys.exit(main())
