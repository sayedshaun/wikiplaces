"""
Turns what was fetched from Wikipedia and Wikidata into the snapshot's files. Pure: no
network, so the tests can run it.

Each place carries its lead text (`summary`) and where it came from (`text_source`):
whoever shows the text must show that credit with its CC BY-SA licence.
"""

import html
import re
from collections import Counter
from collections.abc import Collection, Sequence

from geo import Territory, haversine_km

TEXT_LICENSE = {
    "name": "CC BY-SA 4.0",
    "url": "https://creativecommons.org/licenses/by-sa/4.0/",
}

# how far from the country's land a place may lie (the outlines are simplified)
NEAR_KM = 10.0
# how far off the land a page tagged with this country is kept whatever Wikidata says
# (islands the simplified outlines leave out, disputed borders)
FAR_KM = 100.0
# how far apart Wikipedia's and Wikidata's points may be before one of them is wrong
DISAGREE_KM = 25.0
# how near Wikidata's point a misread Wikipedia point must land, read the right way
MISREAD_KM = 5.0


def place_id(r: dict, info: dict | None = None) -> str:
    """
    English pages are "wp-<page id>", stable while the page lives. A page in another
    language whose Wikidata item has an English page takes that page's id too
    (`info["en_pageid"]`), so a place keeps one id whichever page found it: the app's
    saved places, trips and visits name it by it. Other pages get their language's
    prefix ("bnwp-<page id>").
    """
    if r["wiki"] == "en":
        return f"wp-{r['pageid']}"
    if info and info.get("en_pageid"):
        return f"wp-{info['en_pageid']}"
    return f"{r['wiki']}wp-{r['pageid']}"


def belongs(
    code: str | None,
    lon: float,
    lat: float,
    country: str,
    territory: Territory | None,
    countries: Sequence[str] = (),
    ours: Sequence[str] = (),
) -> bool:
    """
    A point on the land (or near it) belongs. Off the land, a page whose coordinates
    Wikipedia tags with this country belongs too (the outlines leave out islands and
    overseas parts: Réunion, Svalbard). Further than FAR_KM off, Wikidata must not
    place it in other countries only (a street in Ankara named after a Bangladeshi,
    wrongly tagged BD); `ours` is this country and the states it belongs to (["RE",
    "FR"]), as Wikidata places a territory's sights in its sovereign state. A
    neighbour's tag needs the point on the land itself.
    """
    if territory is None:
        return True
    if code and code.lower() != country.lower():
        return territory.contains(lon, lat)
    if territory.within(lon, lat, NEAR_KM):
        return True
    if not code:
        return False
    if territory.within(lon, lat, FAR_KM):
        return True
    accepted = {c.upper() for c in ours} | {country.upper()}
    return not countries or bool(accepted & {c.upper() for c in countries})


def point(lat, lon) -> tuple[float, float] | None:
    """A usable point, or None: missing, out of range, or 0, 0 (a blank filled in)."""
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return (lat, lon)


def as_minutes(x: float) -> float | None:
    """23.43 read as 23°43′ (23.7167); None when it cannot be minutes (23.75)."""
    whole = int(abs(x))
    minutes = round((abs(x) - whole) * 100, 6)
    if minutes >= 60 or round(minutes) != minutes:
        return None
    return (whole + minutes / 60) * (-1 if x < 0 else 1)


def misread(wp: tuple[float, float], wd: tuple[float, float]) -> bool:
    """
    Wikipedia's point is a guess or a typo that Wikidata's corrects: whole degrees (24,
    90), or minutes typed as decimals (23.43, 90.24 for 23°43′, 90°24′) that, read as
    minutes, land near Wikidata's point. A point that is only imprecise is not.
    """
    if all(x == int(x) for x in wp):
        return True
    lat, lon = as_minutes(wp[0]), as_minutes(wp[1])
    return (
        lat is not None
        and lon is not None
        and haversine_km(lat, lon, *wd) <= MISREAD_KM
    )


def rounded(p: tuple[float, float]) -> bool:
    """
    A point given only to about a kilometre: two decimals at most (42.27, 2.96: where
    Catalan Wikipedia puts 107 sights of Figueres) or whole minutes of arc.
    """
    return all(abs(x - round(x, 2)) < 1e-9 for x in p) or all(
        abs(x * 60 - round(x * 60)) < 0.005 for x in p
    )


def choose_point(
    wp: tuple[float, float] | None,
    wd: tuple[float, float] | None,
    territory: Territory | None,
) -> tuple[tuple[float, float] | None, str, float | None]:
    """
    Wikipedia's point, else Wikidata's. When both exist and lie more than DISAGREE_KM
    apart, one of them is wrong (a dropped minus sign or digit, minutes typed as
    decimals): the one on the land is kept; when neither is, the one nearer the land;
    when both are, Wikidata's if Wikipedia's is misread, else Wikipedia's. Closer
    together, Wikidata's is taken when only Wikipedia's is rounded. Returns the point,
    its source and, when the doubt is left, how far apart they are.
    """
    if not wp:
        return wd, "wikidata", None
    if not wd:
        return wp, "wikipedia", None
    apart = haversine_km(*wp, *wd)
    if apart <= DISAGREE_KM:
        # not off the land, for a sight by the sea or a border
        on_land = (
            territory is None
            or territory.within(wd[1], wd[0], NEAR_KM)
            or not territory.within(wp[1], wp[0], NEAR_KM)
        )
        if rounded(wp) and not rounded(wd) and on_land:
            return wd, "wikidata", None
        return wp, "wikipedia", None
    if territory is not None:
        a = territory.within(wp[1], wp[0], NEAR_KM)
        b = territory.within(wd[1], wd[0], NEAR_KM)
        if a != b:
            return (wp, "wikipedia", None) if a else (wd, "wikidata", None)
        if not a:
            nearer = territory.distance_km(wd[1], wd[0]) < territory.distance_km(
                wp[1], wp[0]
            )
            return (wd, "wikidata", None) if nearer else (wp, "wikipedia", None)
    if misread(wp, wd):
        return wd, "wikidata", None
    return wp, "wikipedia", round(apart)


# a category says where its pages are when at least this many of them have coordinates
# and this share of those lie in one district (Tourist attractions in Dinajpur District)
CATEGORY_LOCATED = 3
CATEGORY_SHARE = 0.85


def category_districts(
    records: list[dict], points: dict, district_of
) -> dict[tuple[str, str], object]:
    """
    The district each category's pages lie in, by (language, category), learnt from its
    pages that have coordinates; a category spread over several districts has none.
    `points` gives the located pages' (lat, lon) by (language, page id), `district_of`
    a point's district.
    """
    seen: dict[tuple[str, str], Counter] = {}
    done: set = set()
    for r in records:
        key = (r["wiki"], r["pageid"])
        if key in done or key not in points:
            continue
        done.add(key)
        lat, lon = points[key]
        d = district_of(lon, lat)
        for c in r.get("page_categories", ()):
            seen.setdefault((r["wiki"], c), Counter())[d] += 1
    out = {}
    for c, n in seen.items():
        d, most = n.most_common(1)[0]
        total = sum(n.values())
        if most >= CATEGORY_LOCATED and most >= CATEGORY_SHARE * total:
            out[c] = d
    return out


def rough_points(
    records: list[dict],
    wd: dict,
    areas: dict[str, tuple[float, float]],
    territory: Territory,
    district_of,
    places: Collection[str],
) -> dict[tuple[str, int], tuple[float, float]]:
    """
    Roughly where the pages without coordinates are, by (language, page id): the point
    of the smaller area Wikidata puts it in (`areas`, by item), else the centre of the
    district its categories point to (category_districts), the one most of them name.
    Only for pages that are a place: their item is in `places`, or nothing says what
    they are.
    """
    points: dict = {}
    for r in records:
        info = wd.get(r.get("qid"), {})
        p = point(r.get("lat"), r.get("lon")) or (
            point(*info["coord"]) if info.get("coord") else None
        )
        if p and territory.contains(p[1], p[0]):
            points[(r["wiki"], r["pageid"])] = p
        elif p:
            points[(r["wiki"], r["pageid"])] = None
    located = {k: p for k, p in points.items() if p}
    districts = category_districts(records, located, district_of)
    out: dict = {}
    for r in records:
        key = (r["wiki"], r["pageid"])
        q = r.get("qid")
        info = wd.get(q, {})
        what = info.get("classes") or info.get("kind")
        if key in points or (what and q not in places):
            continue
        near = next(
            (
                areas[a]
                for a in info.get("within", ())
                if a in areas and territory.contains(areas[a][1], areas[a][0])
            ),
            None,
        )
        if near:
            out[key] = near
            continue
        votes = Counter(
            districts[(r["wiki"], c)]
            for c in r.get("page_categories", ())
            if (r["wiki"], c) in districts
        ).most_common(2)
        if votes and (len(votes) == 1 or votes[0][1] > votes[1][1]):
            out[key] = (votes[0][0].lat, votes[0][0].lon)
    return out


# where a description stops saying what a place is and starts saying where: "eco park |
# of Banshkhali Upazila", "sculpture | in front of the Academy"
WHERE = re.compile(r",|\b(?:in|of|at|near|on|from|by|located|situated)\b")


def select(
    records: list[dict],
    country: str,
    not_a_sight: list[str],
    territory: Territory | None,
    wd: dict,
    fixes: dict,
    whole_words: Sequence[str] = (),
    ours: Sequence[str] = (),
    no_sights: Collection[str] = (),
    min_sites: int = 0,
    sights: Collection[str] = (),
    rough: dict | None = None,
) -> list[dict]:
    """
    The pages that become places, in the order given (English pages first, then the
    local language's, each in the order of the types). A page found under several types
    keeps the first. A local page is named by its Wikidata item's English name, else by
    its own title. Coordinates come from the fixes file, else Wikipedia or Wikidata (see
    choose_point), else `rough` (see rough_points: "approximate"). A description is no
    sight when it
    holds one of `not_a_sight` anywhere ("universit") or one of `whole_words` as a
    word, unless Wikidata gives it a heritage designation; for an item of a sight's
    class (`sights`) only the words before it says where count (an eco park "of
    Banshkhali Upazila" is no upazila); a page whose Wikidata item
    is in `no_sights` (see no_sight_items) is none
    either. A page found through Wikidata only (`via` "wikidata") needs pages in
    `min_sites` Wikipedias; one a Wikivoyage listing gave (`via` "wikivoyage") does not,
    travellers know it.
    """
    words = [w.lower() for w in not_a_sight if w.strip()]
    whole = (
        re.compile(
            r"\b(?:"
            + "|".join(re.escape(w.lower()) for w in whole_words if w.strip())
            + r")\b"
        )
        if any(w.strip() for w in whole_words)
        else None
    )
    hide = set(fixes.get("hide", []))
    rename = fixes.get("rename", {})
    moved = fixes.get("coordinates", {})
    kept: list[dict] = []
    ids: set[str] = set()
    qids: set[str] = set()
    for r in records:
        q = r.get("qid")
        info = wd.get(q, {}) if q else {}
        rid = place_id(r, info)
        # fixes written for the page's own id ("bnwp-…") still apply
        own = place_id(r)
        if rid in ids or (q and q in qids) or {rid, own, q} & hide:
            continue
        if q and q in no_sights:
            continue
        if r.get("via") == "wikidata" and info.get("sites", 0) < min_sites:
            continue
        english = r["wiki"] == "en"
        name = r["title"] if english else info.get("label") or r["title"]
        # a local page's own description is in its own language: only an English one is
        # shown
        desc = r.get("description") if english else info.get("description")
        if not name or name.startswith(("List of", "Category:")):
            continue
        # a heritage place is a site whatever its description says (the ruins of a
        # "bombing", a historic "academy")
        if (
            desc
            and not info.get("heritage")
            and not_a_place(desc.lower(), words, whole, q in sights)
        ):
            continue
        wd_point = point(*info["coord"]) if info.get("coord") else None
        chosen, source, apart = choose_point(
            point(r.get("lat"), r.get("lon")), wd_point, territory
        )
        fixed = moved.get(rid) or moved.get(own) or (moved.get(q) if q else None)
        if fixed:
            chosen, source, apart = (fixed[1], fixed[0]), "fixed", None
        if not chosen and (rough or {}).get((r["wiki"], r["pageid"])):
            chosen, source = rough[(r["wiki"], r["pageid"])], "approximate"
        if not chosen:
            continue
        lat, lon = chosen
        # the tag is about the page, so it counts whichever point is kept
        code = r.get("coord_country")
        if source not in ("fixed", "approximate") and not belongs(
            code, lon, lat, country, territory, info.get("countries") or (), ours
        ):
            continue
        ids.add(rid)
        if q:
            qids.add(q)
        kept.append(
            {
                **r,
                "id": rid,
                "name": rename.get(rid)
                or rename.get(own)
                or (rename.get(q) if q else None)
                or name,
                "desc_en": desc,
                "lat": lat,
                "lon": lon,
                "coord_source": source,
                # km between Wikipedia's and Wikidata's points when neither could be
                # ruled out: for the build log, to fix by hand
                "coord_doubt": apart,
                "coord_wikidata": wd_point if apart else None,
                "sites": info.get("sites", 0),
                # Wikidata's photos, for a page whose own photo is missing or not free
                "wd_image": commons_name(info.get("image")),
                "wd_views": [commons_name(v) for v in info.get("views", [])],
            }
        )
    return kept


def not_a_place(
    desc: str, words: Sequence[str], whole: re.Pattern | None, sight: bool
) -> bool:
    """
    Whether a description (lower case) holds a word that no sight has: anywhere, or, for
    a `sight`, starting before the description turns to where it is.
    """
    where = WHERE.search(desc) if sight else None
    end = where.start() if where and where.start() else len(desc)
    if any(0 <= desc.find(w) < end for w in words):
        return True
    found = whole.search(desc) if whole else None
    return bool(found and found.start() < end)


def items_of(wd: dict, roots_of: dict[str, set], wanted: Collection[str]) -> set[str]:
    """The Wikidata items one of whose classes is, or is a subclass of, one `wanted`."""
    return {
        q
        for q, info in wd.items()
        if any(roots_of.get(c, set()) & set(wanted) for c in info.get("classes", ()))
    }


def no_sight_items(
    wd: dict,
    roots_of: dict[str, set],
    sights: Collection[str],
    blocked: Collection[str],
    never: Collection[str] = (),
) -> set[str]:
    """
    The Wikidata items that are no sight: one of their classes (P31) is, or is a
    subclass of, one of `blocked` (`roots_of` gives each class's roots: a wholesale
    market is a marketplace) and none of a sight's (`sights`), or one of `never` even
    when it is also a sight's or has a heritage designation (a business park is a
    park, Japan an island country). Otherwise a place with a heritage designation
    stays whatever it is (an old bank).
    """
    out: set[str] = set()
    for q, info in wd.items():
        roots = set().union(*(roots_of.get(c, set()) for c in info.get("classes", ())))
        if roots & set(never) or (
            not info.get("heritage")
            and roots & set(blocked)
            and not roots & set(sights)
        ):
            out.add(q)
    return out


def coverage(places: list[dict], checklist: dict[str, str]) -> dict:
    """
    How many of the checklist's places (Wikidata item: name) the snapshot holds, and
    the names of those it does not.
    """
    have = {p.get("wikidata") for p in places}
    missing = sorted(name for q, name in checklist.items() if q not in have)
    return {
        "checked": len(checklist),
        "found": len(checklist) - len(missing),
        "missing": missing,
    }


def reach(r: dict) -> tuple[int, float]:
    """
    How widely known a place is: the number of Wikipedias with a page on it (Wikidata),
    then how much its English page is read.
    """
    return (r.get("sites") or 0, r.get("popularity") or 0.0)


def popularity_tiers(kept: list[dict]) -> dict[str, int]:
    """
    Popularity 2 to 5 from each place's reach, ranked across the whole country (every
    language alike): the top 2.5% get 5, the next 7.5% 4, the next 25% 3, the rest 2.
    """
    ranked = sorted(kept, key=reach, reverse=True)
    n = len(ranked)
    return {
        r["id"]: 5 if i < n * 0.025 else 4 if i < n * 0.10 else 3 if i < n * 0.35 else 2
        for i, r in enumerate(ranked)
    }


def cap(kept: list[dict], types: list[dict]) -> list[dict]:
    """
    At most a type's `max` places of that type, the best known ones, in their order
    (Lakes of Belarus has hundreds of pages).
    """
    drop: set[str] = set()
    for i, t in enumerate(types):
        if not t.get("max"):
            continue
        mine = sorted((r for r in kept if r["type"] == i), key=reach, reverse=True)
        drop |= {r["id"] for r in mine[t["max"] :]}
    return [r for r in kept if r["id"] not in drop]


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def singular(label: str) -> str:
    """A type's label for one place: "Beaches" is "Beach", "Palaces" "Palace"."""
    if label.endswith("ches"):
        return label[:-2]
    return label.removesuffix("s")


def plain(text: str) -> str:
    """A Commons author field is HTML (a link to the user page): its text only."""
    return re.sub(
        r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", text or ""))
    ).strip()


def commons_name(name: str | None) -> str:
    """A file name as Wikipedia's pages give it: underscores, no "File:"."""
    return (name or "").removeprefix("File:").replace(" ", "_")


def photo_choices(r: dict) -> list[str]:
    """
    Where a place whose page has no usable photo looks next, in order: Wikidata's
    photo, then its photo of the place's inside or at night.
    """
    files = [r.get("wd_image"), *r.get("wd_views", [])]
    return list(dict.fromkeys(f for f in files if f))


PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")
# a picture used for this many places of a country is a general one (a map of the
# country, a symbol), not a photo of any of them
SHARED = 3


def is_photo(name: str, not_a_photo: list[str]) -> bool:
    """A photo file, not a drawing, video, map, flag or logo (by words in its name)."""
    low = name.lower().replace("_", " ")
    if not low.endswith(PHOTO_TYPES):
        return False
    return not any(
        re.search(r"(^|[^a-z])" + re.escape(w.replace("_", " ")) + r"($|[^a-z])", low)
        for w in not_a_photo
    )


def usable(img: dict | None) -> bool:
    """A photo is only shown with its licence, so one without a licence is left out."""
    return bool(img and img.get("thumb") and img.get("license"))


def english_text(r: dict, summaries: dict) -> str:
    """
    The text of the English page (`en_page`) of a place found by its page in another
    language; empty when it has none.
    """
    page = r.get("en_page")
    return summaries.get(("en", page["pageid"]), "") if page else ""


def build(
    kept: list[dict],
    types: list[dict],
    area_of,
    summaries: dict,
    images: dict,
    not_a_photo: list[str] = (),
) -> tuple[list[dict], dict]:
    """
    The places file and the photo file. `area_of(lon, lat)` gives a point's (district,
    division) slugs; `summaries` and `images` are keyed by (language, page id) and
    (language, file name). A place's photo is its page's, else the first of its
    `more_photos` (keyed by ("commons", file name)) that has a licence and is a photo:
    not a map, flag or logo (`not_a_photo`), nor a picture shared by SHARED places.
    """
    choices: dict[str, list[tuple[str, dict]]] = {}
    for r in kept:
        keys = [(r["wiki"], r.get("image"))] + [
            ("commons", f) for f in r.get("more_photos", [])
        ]
        choices[r["id"]] = [
            (key[1], images[key])
            for key in keys
            if key[1]
            and usable(images.get(key))
            and is_photo(key[1], list(not_a_photo))
        ]
    uses = Counter(n for c in choices.values() for n in {name for name, _ in c})
    tiers = popularity_tiers(kept)
    places: list[dict] = []
    photos: dict[str, dict] = {}
    slugs: set[str] = set()
    for r in kept:
        t = types[r["type"]]
        district, division = area_of(r["lon"], r["lat"])
        slug = slugify(r["name"]) or r["id"]
        if slug in slugs:
            slug = f"{slug}-{r['pageid']}"
        slugs.add(slug)
        desc = r.get("desc_en")
        page = f"https://{r['wiki']}.wikipedia.org/?curid={r['pageid']}"
        text = {"wiki": r["wiki"], "pageid": r["pageid"], "title": r["title"]}
        if english_text(r, summaries):
            text = {"wiki": "en", **r["en_page"]}
        summary = summaries.get((text["wiki"], text["pageid"]), "")
        place = {
            "id": r["id"],
            "slug": slug,
            "name": r["name"],
            "district": district,
            "division": division,
            "latitude": r["lat"],
            "longitude": r["lon"],
            "coordinate_source": r["coord_source"],
            "category": t["category"],
            "categories": [t["category"]],
            "description": desc[:1].upper() + desc[1:]
            if desc
            else singular(t["label"]),
            "popularity": tiers.get(r["id"], 2),
            "tags": [t["label"]],
            "sources": [
                {
                    "title": "Wikipedia"
                    if r["wiki"] == "en"
                    else f"Wikipedia ({r['wiki']})",
                    "url": page,
                }
            ],
            "wikipedia": f"{r['wiki']}:{r['title']}",
            "summary": summary,
            "summary_lang": text["wiki"] if summary else "",
            "text_source": {
                "title": text["title"],
                "url": f"https://{text['wiki']}.wikipedia.org/?curid={text['pageid']}",
                "license": TEXT_LICENSE["name"],
                "license_url": TEXT_LICENSE["url"],
            },
        }
        place["wikidata"] = r.get("qid") or ""
        places.append(place)
        img = next((i for name, i in choices[r["id"]] if uses[name] < SHARED), None)
        if img:
            # without the tracking query Wikimedia adds to thumbnail links (?utm_…)
            large = img["thumb"].split("?", 1)[0]
            # Wikimedia makes a 500 px copy only of a photo wider than that; a small
            # original is its own thumbnail
            small = (
                large.replace("/960px-", "/500px-")
                if img.get("thumb_width", 0) >= 960
                else large
            )
            photos[r["id"]] = {
                "author": plain(img.get("artist", "")),
                "license": img.get("license") or "",
                "license_url": img.get("license_url") or "",
                "page": img.get("page") or "",
                "url": small,
                "url_large": large,
            }
    return places, photos
