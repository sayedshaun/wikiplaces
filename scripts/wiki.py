"""
Polite, read-only access to Wikipedia, Wikidata and Wikimedia Commons for the places
snapshot (standard library only).

One request at a time with a short pause, Wikimedia's `maxlag`, and a wait (as long as
the server asks) on "too many requests": the snapshot is built once a month, so it may
be slow but must never be rude to a shared public service.
"""

import gzip
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib


def user_agent() -> str:
    """
    Wikimedia asks every bot for a way to reach its operator: WIKIPLACES_CONTACT (a URL
    or e-mail), else the GitHub repo running it.
    """
    contact = os.environ.get("WIKIPLACES_CONTACT") or (
        f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
        if os.environ.get("GITHUB_REPOSITORY") and os.environ.get("GITHUB_SERVER_URL")
        else ""
    )
    if not contact:
        raise SystemExit(
            "Set WIKIPLACES_CONTACT to a URL or e-mail where Wikimedia can reach "
            "you (their User-Agent policy)."
        )
    return f"wikiplaces/1.0 (monthly places snapshot; {contact})"


WIKIDATA = "https://www.wikidata.org/w/api.php"
ENTITY = "http://www.wikidata.org/entity/"
# QLever's copy of Wikidata: it answers a whole country's sights in a minute, where the
# Wikidata Query Service times out (Japan's 30,000 shrines and temples)
QLEVER = "https://qlever.dev/api/wikidata"
# Wikidata's own query service: a minute at most per query, so only for the light ones,
# when QLever limits us
WDQS = "https://query.wikidata.org/sparql"
SPARQL_PREFIXES = """\
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX schema: <http://schema.org/>
PREFIX wikibase: <http://wikiba.se/ontology#>
"""
MAX_URL = (
    1800  # characters of query string sent in a URL; longer ones go as a POST body
)


def api(lang: str) -> str:
    """The Action API of one language's Wikipedia ("en", "bn")."""
    return f"https://{lang}.wikipedia.org/w/api.php"


# Wikimedia's maxlag: the API refuses while its replicas are more seconds behind than
# this, and the request waits
MAXLAG = 5
# after SLOW_AFTER seconds of refusals, accept MAXLAG_SLOW for SLOW_FOR seconds
MAXLAG_SLOW, SLOW_AFTER, SLOW_FOR = 30, 120, 3600
# how long, in all, a country's build may wait for a query server that limits us (429):
# QLever gives each client so much query time an hour, so a little over an hour
QUERY_PATIENCE = 4500


def error_text(e: urllib.error.HTTPError, most: int) -> str:
    """What a refusal says, on one line: unpacked, as servers compress these too."""
    raw = e.read()
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError, zlib.error):
            pass
    return " ".join(raw.decode(errors="replace").split())[:most]


class Wiki:
    def __init__(
        self,
        pause: float = 0.25,
        tries: int = 7,
        patience: float = 1800,
        budget: float = 2700,
        log=print,
    ):
        self.pause = pause
        self.tries = tries
        # how long, in all, one request may wait for a busy server (maxlag): Wikidata
        # can lag for many minutes
        self.patience = patience
        # how long all requests together may wait for busy servers before the build
        # gives up (reset for each country: see build_places.py). An outage of hours
        # then fails a country in under an hour instead of holding a runner for six;
        # the next day's run builds it again.
        self.budget = budget
        self.busy = 0.0
        # the same for a query server's limit (QUERY_PATIENCE)
        self.limited = 0.0
        # until when a query server that limits us asked not to be asked
        self.limited_until: dict[str, float] = {}
        self.log = log
        self.calls = 0
        # hosts whose replicas have lagged past MAXLAG for SLOW_AFTER seconds: until
        # when they are asked with MAXLAG_SLOW
        self.slow_until: dict[str, float] = {}

    def get(self, endpoint: str, **params) -> dict:
        """
        One API request, tried again after a pause when the server is busy or asks us to
        slow down.
        """
        params = {
            "format": "json",
            "formatversion": "2",
            **{k: str(v) for k, v in params.items()},
        }
        host = urllib.parse.urlsplit(endpoint).netloc
        wait = 3.0
        tries, waited = 0, 0.0
        slow_since = None
        while tries < self.tries:
            time.sleep(self.pause)
            self.calls += 1
            tries += 1
            slow = time.monotonic() < self.slow_until.get(host, 0)
            params["maxlag"] = str(MAXLAG_SLOW if slow else MAXLAG)
            query = urllib.parse.urlencode(params)
            # a batch of 50 long titles (photo file names) is too long for a URL (414):
            # such a request is sent as a POST, which the API reads the same
            url, body = (
                (endpoint + "?" + query, None)
                if len(query) < MAX_URL
                else (endpoint, query.encode())
            )
            try:
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={
                        "User-Agent": user_agent(),
                        "Accept": "application/json",
                        # compressed answers, as Wikimedia asks of bots: a tenth of the
                        # traffic
                        "Accept-Encoding": "gzip",
                    },
                )
                with urllib.request.urlopen(req, timeout=90) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    data = json.loads(raw)
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    asked = e.headers.get("Retry-After", "")
                    delay = float(asked) if asked.isdigit() else wait
                    self.log(
                        f"  {e.code} from "
                        f"{urllib.parse.urlsplit(endpoint).netloc}, waiting "
                        f"{delay:.0f} s"
                    )
                    time.sleep(delay)
                    wait = min(wait * 2, 300)
                    continue
                raise
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                TimeoutError,
                ConnectionError,
            ) as e:
                # HTTPException: IncompleteRead, a connection dropped part way
                self.log(f"  network error ({e}), waiting {wait:.0f} s")
                time.sleep(wait)
                wait = min(wait * 2, 300)
                continue
            error = data.get("error")
            if error and error.get("code") in (
                "maxlag",
                "ratelimited",
                "internal_api_error_DBQueryTimeoutError",
                "cirrussearch-too-busy-error",
            ):
                # the server is busy, not broken: wait (as long as it asks, within the
                # patience) without using up a try
                lag = error.get("lag")
                delay = max(wait, float(lag) if isinstance(lag, (int, float)) else 0)
                if waited + delay > self.patience or self.busy + delay > self.budget:
                    raise RuntimeError(
                        f"{endpoint}: still busy ({error.get('code')}) after "
                        f"{waited:.0f} s ({self.busy:.0f} s in all)"
                    )
                self.log(
                    (
                        f"  {urllib.parse.urlsplit(endpoint).netloc} busy "
                        f"({error.get('code')}"
                    )
                    + (f", {lag:.0f} s behind" if isinstance(lag, (int, float)) else "")
                    + f"), waiting {delay:.0f} s"
                )
                time.sleep(delay)
                waited += delay
                self.busy += delay
                tries -= 1
                # a replica that stays a little behind for long (Wikidata's, seen from
                # some data centres, for hours): accept a larger lag for a while instead
                # of waiting it out, as reads add little to its load; a large lag is
                # still waited for
                if error.get("code") == "maxlag" and not slow:
                    slow_since = (
                        slow_since if slow_since is not None else waited - delay
                    )
                    if waited - slow_since >= SLOW_AFTER:
                        self.slow_until[host] = time.monotonic() + SLOW_FOR
                        self.log(
                            f"  {host} has been behind for "
                            f"{waited - slow_since:.0f} s: accepting up to "
                            f"{MAXLAG_SLOW} s for {SLOW_FOR // 60:.0f} min"
                        )
                wait = min(wait * 2, 120)
                continue
            if error:
                raise RuntimeError(
                    f"{endpoint}: {error.get('code')}: {error.get('info')}"
                )
            return data
        raise RuntimeError(f"{endpoint}: no answer after {self.tries} tries")

    def sparql(
        self, query: str, endpoint: str = QLEVER, backup: str | None = None
    ) -> list[dict[str, str]]:
        """
        The rows of a SPARQL query (PREFIXES added), each value as a plain string: an
        item's id ("Q17") rather than its address, other values as they are. Tried again
        after a pause when the server is busy or the network fails. When it says we have
        asked too much (429), `backup` is asked once instead; without one, or when that
        fails too, the wait is as long as it takes, up to QUERY_PATIENCE in all.
        """
        host = urllib.parse.urlsplit(endpoint).netloc
        wait = 5.0
        tries = 0

        def from_backup() -> list[dict[str, str]] | None:
            nonlocal backup
            if not backup:
                return None
            other, backup = backup, None
            try:
                return self.sparql_once(query, other, 75)
            except (OSError, http.client.HTTPException, ValueError) as e:
                # OSError: HTTPError, URLError, TimeoutError; ValueError: it ran out of
                # time part way through its answer
                self.log(f"  {urllib.parse.urlsplit(other).netloc}: {e}")
                return None

        if time.monotonic() < self.limited_until.get(host, 0):
            rows = from_backup()
            if rows is not None:
                return rows
        while tries < self.tries:
            tries += 1
            try:
                return self.sparql_once(query, endpoint, 300)
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500:
                    raise RuntimeError(
                        f"{endpoint}: {e.code}: {error_text(e, 500)}"
                    ) from e
                asked = e.headers.get("Retry-After", "")
                delay = float(asked) if asked.isdigit() else wait
                why = ""
                if e.code == 429:
                    # a limit, not a failure: it uses up no try, and is not asked again
                    # sooner each time
                    tries -= 1
                    delay = max(delay, wait)
                    why = error_text(e, 300)
                    self.limited_until[host] = time.monotonic() + delay
                    if backup:
                        self.log(
                            f"  429 from {host} for {delay:.0f} s, asking "
                            f"{urllib.parse.urlsplit(backup).netloc}: {why}"
                        )
                        rows = from_backup()
                        if rows is not None:
                            return rows
                    if self.limited + delay > QUERY_PATIENCE:
                        raise RuntimeError(
                            f"{endpoint}: still limited after {self.limited:.0f} s: "
                            f"{why}"
                        ) from e
                    self.limited += delay
                self.log(
                    f"  {e.code} from {host}, waiting {delay:.0f} s"
                    + (f": {why}" if why else "")
                )
                time.sleep(delay)
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                TimeoutError,
                ConnectionError,
                ValueError,
            ) as e:
                # ValueError, IncompleteRead: an answer cut off part way
                self.log(f"  {endpoint}: {e}, waiting {wait:.0f} s")
                time.sleep(wait)
            wait = min(wait * 2, 300)
        raise RuntimeError(f"{endpoint}: no answer after {self.tries} tries")

    def sparql_once(
        self, query: str, endpoint: str, timeout: float
    ) -> list[dict[str, str]]:
        """One request of `sparql`, without trying again."""
        time.sleep(self.pause)
        self.calls += 1
        req = urllib.request.Request(
            endpoint,
            data=urllib.parse.urlencode({"query": SPARQL_PREFIXES + query}).encode(),
            headers={
                "User-Agent": user_agent(),
                "Accept": "application/sparql-results+json",
                "Accept-Encoding": "gzip",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
        return [
            {
                k: v["value"].removeprefix(ENTITY)
                if v.get("type") == "uri"
                else v["value"]
                for k, v in row.items()
            }
            for row in json.loads(raw)["results"]["bindings"]
        ]

    def query(self, endpoint: str, **params) -> tuple[list[dict], dict[str, list]]:
        """
        Every result of an action=query request, following `continue`: pages merged by
        id, lists (categorymembers, normalized) joined.
        """
        pages: dict = {}
        lists: dict[str, list] = {}
        cont: dict = {}
        while True:
            d = self.get(endpoint, action="query", **params, **cont)
            q = d.get("query", {})
            for p in q.get("pages", []):
                merged = pages.setdefault(p.get("pageid", p.get("title")), {})
                for k, v in p.items():
                    if isinstance(v, list) and isinstance(merged.get(k), list):
                        merged[k] = merged[k] + v
                    elif not merged.get(k):
                        merged[k] = v
            for k, v in q.items():
                if k != "pages" and isinstance(v, list):
                    lists.setdefault(k, []).extend(v)
            if "continue" not in d:
                return list(pages.values()), lists
            cont = d["continue"]


def chunks(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i : i + n]


def category_pages(
    w: Wiki, lang: str, category: str, depth: int, max_categories: int = 400
) -> list[tuple[int, str]]:
    """
    The articles (page id, title) in a category and its sub-categories down to `depth`
    levels, in the order they were found. Unlike a `deepcat:` search this never ranks or
    caps: a sight deep in "Tourist attractions in Bandarban District" is found as surely
    as one at the top, and the noise a whole category tree brings (festivals, animals,
    cities) is left to the filters.
    """
    seen_cats = {category}
    queue = [(category, 0)]
    found: dict[int, str] = {}
    while queue and len(seen_cats) <= max_categories:
        cat, d = queue.pop(0)
        _, lists = w.query(
            api(lang),
            list="categorymembers",
            cmtitle=cat,
            cmtype="page|subcat",
            cmlimit="max",
            cmprop="ids|title",
        )
        for m in lists.get("categorymembers", []):
            if m.get("ns") == 0:
                found.setdefault(m["pageid"], m["title"])
            elif m.get("ns") == 14 and d < depth and m["title"] not in seen_cats:
                seen_cats.add(m["title"])
                queue.append((m["title"], d + 1))
    return list(found.items())


def page_details(
    w: Wiki, lang: str, pageids: list[int], categories: bool = False
) -> dict[int, dict]:
    """
    Coordinates (with Wikipedia's country tag), short description, lead photo, Wikidata
    id and reading figure of each page; with `categories`, also the categories it is in
    (not the hidden ones, which are about its upkeep).
    """
    out: dict[int, dict] = {}
    more = {"cllimit": "max", "clshow": "!hidden"} if categories else {}
    for batch in chunks(pageids, 50):
        pages, _ = w.query(
            api(lang),
            pageids="|".join(map(str, batch)),
            prop="coordinates|description|pageimages|pageprops|cirrusdoc"
            + ("|categories" if categories else ""),
            coprop="country|globe",
            colimit="max",
            piprop="name",
            ppprop="wikibase_item",
            cdincludes="popularity_score",
            **more,
        )
        for p in pages:
            if "pageid" not in p or p.get("missing"):
                continue
            coord = next(
                (
                    c
                    for c in p.get("coordinates") or []
                    if c.get("globe", "earth") == "earth"
                ),
                None,
            )
            read = None
            doc = p.get("cirrusdoc") or []
            if doc:
                read = (doc[0].get("source") or {}).get("popularity_score")
            out[p["pageid"]] = {
                "wiki": lang,
                "pageid": p["pageid"],
                "title": p["title"],
                "description": p.get("description"),
                "lat": coord["lat"] if coord else None,
                "lon": coord["lon"] if coord else None,
                "coord_country": coord.get("country") if coord else None,
                "qid": (p.get("pageprops") or {}).get("wikibase_item"),
                "image": p.get("pageimage"),
                "popularity": read,
            }
            if categories:
                out[p["pageid"]]["page_categories"] = [
                    c["title"] for c in p.get("categories") or []
                ]
    return out


def extracts(w: Wiki, lang: str, pageids: list[int]) -> dict[int, str]:
    """
    The lead section of each page as plain text (Wikipedia gives at most 20 whole leads
    per request).
    """
    out: dict[int, str] = {}
    for batch in chunks(pageids, 20):
        pages, _ = w.query(
            api(lang),
            pageids="|".join(map(str, batch)),
            prop="extracts",
            exintro="1",
            explaintext="1",
            exlimit="20",
        )
        for p in pages:
            text = (p.get("extract") or "").strip()
            if "pageid" in p and text:
                out[p["pageid"]] = text
    return out


# sitelinks that end in "wiki" but are not a language's Wikipedia
NOT_WIKIPEDIA = {
    "commonswiki",
    "specieswiki",
    "metawiki",
    "wikidatawiki",
    "sourceswiki",
    "mediawikiwiki",
    "incubatorwiki",
}


def best_value(entity: dict, prop: str):
    """A property's preferred value, else its first that is not deprecated."""
    first = None
    for claim in (entity.get("claims") or {}).get(prop, []):
        v = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if v is None or claim.get("rank") == "deprecated":
            continue
        if claim.get("rank") == "preferred":
            return v
        first = first if first is not None else v
    return first


def wikidata(w: Wiki, qids: list[str]) -> dict[str, dict]:
    """
    English label and description, coordinates (P625), photos (P18, else inside or at
    night: file names on Wikimedia Commons), the countries it is in (P17, as two-letter
    codes), what it is (P31), whether it has a heritage designation (P1435) and how
    many Wikipedias have a page on it, of each Wikidata item.
    """
    out: dict[str, dict] = {}
    in_country: dict[str, list[str]] = {}
    for batch in chunks(sorted(set(qids)), 50):
        d = w.get(
            WIKIDATA,
            action="wbgetentities",
            ids="|".join(batch),
            props="labels|descriptions|claims|sitelinks",
            # "mul" is the name for every language, which Wikidata keeps instead of an
            # identical English one
            languages="en|mul",
        )
        for qid, e in (d.get("entities") or {}).items():
            if e.get("missing") is not None:
                continue
            coord = None
            for claim in (e.get("claims") or {}).get("P625", []):
                v = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                if v and claim.get("rank") != "deprecated":
                    coord = (v["latitude"], v["longitude"])
                    if claim.get("rank") == "preferred":
                        break
            in_country[qid] = [
                v["id"]
                for claim in (e.get("claims") or {}).get("P17", [])
                if claim.get("rank") != "deprecated"
                and isinstance(
                    v := ((claim.get("mainsnak") or {}).get("datavalue") or {}).get(
                        "value"
                    ),
                    dict,
                )
                and v.get("id")
            ]
            out[qid] = {
                "label": (
                    (e.get("labels") or {}).get("en")
                    or (e.get("labels") or {}).get("mul")
                    or {}
                ).get("value"),
                "description": ((e.get("descriptions") or {}).get("en") or {}).get(
                    "value"
                ),
                "coord": coord,
                # the English page's title, if there is one
                "enwiki": ((e.get("sitelinks") or {}).get("enwiki") or {}).get("title"),
                "image": best_value(e, "P18"),
                # last-resort photos: inside (P5775), at night (P3451)
                "views": [
                    v for v in (best_value(e, "P5775"), best_value(e, "P3451")) if v
                ],
                # what it is (P31): a shop or a port is no sight
                "classes": [
                    v["id"]
                    for claim in (e.get("claims") or {}).get("P31", [])
                    if claim.get("rank") != "deprecated"
                    and isinstance(
                        v := ((claim.get("mainsnak") or {}).get("datavalue") or {}).get(
                            "value"
                        ),
                        dict,
                    )
                    and v.get("id")
                ],
                # a kind of thing (P279: a bread, a sort of temple), not one place
                "kind": bool((e.get("claims") or {}).get("P279")),
                # the area it is in (P131): roughly where a place without coordinates is
                "within": [
                    v["id"]
                    for claim in (e.get("claims") or {}).get("P131", [])
                    if claim.get("rank") != "deprecated"
                    and isinstance(
                        v := ((claim.get("mainsnak") or {}).get("datavalue") or {}).get(
                            "value"
                        ),
                        dict,
                    )
                    and v.get("id")
                ],
                # a heritage designation (P1435): kept whatever it is
                "heritage": any(
                    c.get("rank") != "deprecated"
                    for c in (e.get("claims") or {}).get("P1435", [])
                ),
                "sites": sum(
                    1
                    for site in e.get("sitelinks") or {}
                    if site.endswith("wiki") and site not in NOT_WIKIPEDIA
                ),
            }
    codes = country_codes(w, sorted({c for cs in in_country.values() for c in cs}))
    for qid, cs in in_country.items():
        out[qid]["countries"] = sorted({codes[c] for c in cs if c in codes})
    return out


def page_ids(w: Wiki, lang: str, titles: list[str]) -> dict[str, int]:
    """Each page's id, by its title (as Wikidata's links give it)."""
    out: dict[str, int] = {}
    for batch in chunks(titles, 50):
        pages, lists = w.query(api(lang), titles="|".join(batch))
        back = {n["to"]: n["from"] for n in lists.get("normalized", [])}
        for p in pages:
            if "pageid" in p and not p.get("missing"):
                out[back.get(p["title"], p["title"])] = p["pageid"]
    return out


def country_codes(w: Wiki, qids: list[str]) -> dict[str, str]:
    """Each country item's two-letter code (P297), upper case."""
    out: dict[str, str] = {}
    for batch in chunks(qids, 50):
        d = w.get(WIKIDATA, action="wbgetentities", ids="|".join(batch), props="claims")
        for qid, e in (d.get("entities") or {}).items():
            code = best_value(e, "P297")
            if isinstance(code, str):
                out[qid] = code.upper()
    return out


def country_items(w: Wiki, code: str) -> list[str]:
    """The Wikidata items with this ISO code (P297): ["Q17"] for JP."""
    d = w.get(
        WIKIDATA,
        action="query",
        list="search",
        srsearch=f"haswbstatement:P297={code.upper()}",
        srlimit=5,
    )
    return [r["title"] for r in (d.get("query") or {}).get("search", [])]


def values(qids) -> str:
    return " ".join(f"wd:{q}" for q in qids)


def page_title(url: str) -> tuple[str, str]:
    """(language, title) of a Wikipedia page's address, as Wikidata links it."""
    host, _, path = url.partition("://")[2].partition("/wiki/")
    return host.split(".")[0], urllib.parse.unquote(path).replace("_", " ")


# Wikivoyage's listing templates of the places to see and things to do:
# {{see | name=... | wikidata=Q... }}, {{do ...}}, {{listing | type=see ...}}
LISTING = re.compile(r"\{\{\s*(see|do|listing)\s*\|", re.IGNORECASE)
QID = re.compile(r"Q[1-9][0-9]*")


def template_params(text: str, start: int) -> tuple[dict[str, str], int]:
    """
    The named parameters of the template whose "{{" is at `start`, and where it ends:
    nested templates and links ({{IATA|KIX}}, [[a|b]]) are kept whole.
    """
    depth, i, parts, last = 0, start, [], start + 2
    while i < len(text):
        two = text[i : i + 2]
        if two in ("{{", "[["):
            depth += 1
            i += 2
        elif two in ("}}", "]]"):
            depth -= 1
            i += 2
            if depth == 0:
                parts.append(text[last : i - 2])
                break
        elif text[i] == "|" and depth == 1:
            parts.append(text[last:i])
            last = i = i + 1
        else:
            i += 1
    params = {}
    for part in parts[1:]:
        key, eq, value = part.partition("=")
        if eq:
            params[key.strip().lower()] = value.strip()
    return params, i


def listings(text: str, kinds: tuple[str, ...] = ("see", "do")) -> list[dict]:
    """
    The listings of one Wikivoyage page of the `kinds` given, each with its "kind",
    "name" and "wikidata" (empty when it has none), in the order of the page.
    """
    out = []
    for m in LISTING.finditer(text):
        params, _ = template_params(text, m.start())
        kind = m.group(1).lower()
        kind = params.get("type", "").lower() if kind == "listing" else kind
        if kind not in kinds:
            continue
        qid = params.get("wikidata", "")
        out.append(
            {
                "kind": kind,
                "name": params.get("name", ""),
                "wikidata": qid if QID.fullmatch(qid) else "",
            }
        )
    return out


def sights(
    w: Wiki,
    countries: list[str],
    roots: list[str],
    langs: list[str],
    min_links: int = 0,
    heritage_root: str | None = None,
) -> list[dict]:
    """
    The places Wikidata puts in one of `countries` (P17) that have coordinates, a page
    on one of the `langs` Wikipedias and at least `min_links` sitelinks, and are an
    instance of a subclass of one of `roots` (a Shinto shrine is a structure of
    worship) or, when `heritage_root` is given, carry a heritage designation (P1435,
    given that root). Each place once: its page in the first of `langs` that has one,
    its roots in the order of `roots`, and its number of sitelinks ("sites"); the
    places with the most sitelinks first.
    """
    sites = ", ".join(f"<https://{lang}.wikipedia.org/>" for lang in langs)
    heritage = (
        f"UNION {{ ?item wdt:P1435 ?d . BIND(wd:{heritage_root} AS ?root) }}"
        if heritage_root
        else ""
    )
    rows = w.sparql(
        f"""SELECT DISTINCT ?item ?root ?a ?n WHERE {{
  VALUES ?country {{ {values(countries)} }}
  ?item wdt:P17 ?country ; wdt:P625 ?c ; wikibase:sitelinks ?n .
  FILTER(?n >= {int(min_links)})
  {{ VALUES ?root {{ {values(roots)} }} ?item wdt:P31/wdt:P279* ?root }} {heritage}
  ?a schema:about ?item ; schema:isPartOf ?w .
  FILTER(?w IN ({sites}))
}}"""
    )
    return places(rows, roots, langs)


def places(rows: list[dict], roots: list[str], langs: list[str]) -> list[dict]:
    """
    Rows of ?item, ?root (may be missing), ?a (a Wikipedia page of it) and ?n (its
    sitelinks) as places: each item once, with its page in the first of `langs` that has
    one, its roots in the order of `roots`, and "sites"; the best known first.
    """
    order = {r: i for i, r in enumerate(roots)}
    found: dict[str, dict] = {}
    for row in rows:
        lang, title = page_title(row["a"])
        if lang not in langs:
            continue
        place = found.setdefault(
            row["item"],
            {"qid": row["item"], "roots": set(), "sites": int(row.get("n", 0))},
        )
        if row.get("root"):
            place["roots"].add(row["root"])
        if "lang" not in place or langs.index(lang) < langs.index(place["lang"]):
            place.update(lang=lang, title=title)
    return sorted(
        (
            {**p, "roots": sorted(p["roots"], key=lambda r: order.get(r, len(order)))}
            for p in found.values()
        ),
        key=lambda p: -p["sites"],
    )


def item_places(
    w: Wiki, qids: list[str], roots: list[str], langs: list[str]
) -> list[dict]:
    """
    The given items as places (see `places`), those with a page on one of the `langs`
    Wikipedias; roots are those of `roots` each is an instance of, perhaps none.
    """
    sites = ", ".join(f"<https://{lang}.wikipedia.org/>" for lang in langs)
    rows: list[dict] = []
    for batch in chunks(sorted(set(qids)), 400):
        rows += w.sparql(
            f"""SELECT DISTINCT ?item ?root ?a ?n WHERE {{
  VALUES ?item {{ {values(batch)} }}
  ?item wikibase:sitelinks ?n .
  OPTIONAL {{ VALUES ?root {{ {values(roots)} }} ?item wdt:P31/wdt:P279* ?root }}
  ?a schema:about ?item ; schema:isPartOf ?w .
  FILTER(?w IN ({sites}))
}}""",
            backup=WDQS,
        )
    return places(rows, roots, langs)


WIKIVOYAGE = "https://en.wikivoyage.org/"


def wikivoyage_articles(w: Wiki, countries: list[str]) -> dict[str, str]:
    """
    English Wikivoyage's articles on the country and the places in it (its cities,
    regions, parks), each title with its item.
    """
    return {
        page_title(row["a"])[1]: row["item"]
        for row in w.sparql(
            f"""SELECT DISTINCT ?item ?a WHERE {{
  {{ VALUES ?country {{ {values(countries)} }} ?item wdt:P17 ?country }}
  UNION {{ VALUES ?item {{ {values(countries)} }} }}
  ?a schema:about ?item ; schema:isPartOf <{WIKIVOYAGE}> .
}}"""
        )
    }


def wikivoyage_listings(w: Wiki, titles: list[str]) -> list[dict]:
    """The see and do listings (see `listings`) of these English Wikivoyage pages."""
    out: list[dict] = []
    for batch in chunks(sorted(titles), 50):
        pages, _ = w.query(
            WIKIVOYAGE + "w/api.php",
            titles="|".join(batch),
            prop="revisions",
            rvprop="content",
            rvslots="main",
        )
        for p in sorted(pages, key=lambda p: p.get("title", "")):
            for rev in p.get("revisions") or []:
                out += listings(
                    ((rev.get("slots") or {}).get("main") or {}).get("content", "")
                )
    return out


def class_roots(w: Wiki, classes: list[str], roots: list[str]) -> dict[str, set]:
    """
    Which of `roots` each class is, itself included (P279*): a souvenir shop is a shop.
    Asked one step up at a time, all classes together, which any server answers at once;
    P279* itself takes Wikidata's own most of its minute.
    """
    parents: dict[str, set] = {}
    todo = set(classes)
    while todo:
        for c in todo:
            parents[c] = set()
        for batch in chunks(sorted(todo), 2000):
            for row in w.sparql(
                f"""SELECT DISTINCT ?c ?p WHERE {{
  VALUES ?c {{ {values(batch)} }}
  ?c wdt:P279 ?p
}}""",
                backup=WDQS,
            ):
                # an unknown value ("some class") is no item
                if QID.fullmatch(row["p"]):
                    parents[row["c"]].add(row["p"])
        todo = {p for c in todo for p in parents[c]} - parents.keys()
    wanted = set(roots)
    out: dict[str, set] = {}
    for c in set(classes):
        above, stack = {c}, [c]
        while stack:
            new = parents[stack.pop()] - above
            above |= new
            stack += new
        if above & wanted:
            out[c] = above & wanted
    return out


# World Heritage Site, part of a World Heritage Site
WORLD_HERITAGE = ("Q9259", "Q43113623")


def world_heritage(w: Wiki, countries: list[str]) -> dict[str, str]:
    """
    The country's World Heritage Sites and their parts that have coordinates and an
    English page, by item: the build checks it found them (its coverage).
    """
    return {
        row["item"]: page_title(row["a"])[1]
        for row in w.sparql(
            f"""SELECT DISTINCT ?item ?a WHERE {{
  VALUES ?country {{ {values(countries)} }}
  VALUES ?d {{ {values(WORLD_HERITAGE)} }}
  ?item wdt:P17 ?country ; wdt:P1435 ?d ; wdt:P625 ?c .
  ?a schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> .
}}""",
            backup=WDQS,
        )
    }


def sovereigns(w: Wiki, code: str) -> list[str]:
    """
    The country's code and the codes of the states it belongs to (P17 of the item with
    this ISO code, P297): ["RE", "FR"] for Réunion, ["BD"] for Bangladesh. Wikidata
    places a territory's sights in its sovereign state.
    """
    items = country_items(w, code)
    states: set[str] = set()
    if items:
        e = w.get(WIKIDATA, action="wbgetentities", ids="|".join(items), props="claims")
        for entity in (e.get("entities") or {}).values():
            for claim in (entity.get("claims") or {}).get("P17", []):
                v = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                if claim.get("rank") != "deprecated" and isinstance(v, dict):
                    states.add(v["id"])
    codes = set(country_codes(w, sorted(states)).values()) if states else set()
    return [code.upper(), *sorted(codes - {code.upper()})]


def local_categories(w: Wiki, lang: str, en_titles: list[str]) -> dict[str, str]:
    """
    The same categories on another language's Wikipedia, found through Wikidata's links
    between them (no category name is written by hand).
    """
    out: dict[str, str] = {}
    for batch in chunks(en_titles, 50):
        # both links are asked for, so each answer can be matched back to the English
        # title it came from
        d = w.get(
            WIKIDATA,
            action="wbgetentities",
            sites="enwiki",
            titles="|".join(batch),
            props="sitelinks",
            sitefilter=f"enwiki|{lang}wiki",
        )
        for e in (d.get("entities") or {}).values():
            links = e.get("sitelinks") or {}
            if links.get("enwiki") and links.get(f"{lang}wiki"):
                out[links["enwiki"]["title"]] = links[f"{lang}wiki"]["title"]
    return out


def image_info(w: Wiki, lang: str, files: list[str]) -> dict[str, dict]:
    """
    For each lead photo (file name as Wikipedia's page gives it): its addresses, author
    and licence. Only free files on Wikimedia Commons are returned: a file kept on the
    Wikipedia itself is usually a non-free one used under fair use, which may not be
    passed on.
    """
    out: dict[str, dict] = {}
    for batch in chunks(sorted(set(files)), 50):
        pages, lists = w.query(
            api(lang),
            titles="|".join("File:" + f for f in batch),
            prop="imageinfo",
            iiprop="url|extmetadata",
            iiurlwidth="960",
            iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl|NonFree|Credit",
            iiextmetadatalanguage="en",
        )
        back = {n["to"]: n["from"] for n in lists.get("normalized", [])}
        for p in pages:
            info = (p.get("imageinfo") or [None])[0]
            if not info or p.get("imagerepository") != "shared":
                continue
            meta = info.get("extmetadata") or {}

            def m(key: str, meta: dict = meta) -> str:
                return str((meta.get(key) or {}).get("value") or "")

            if m("NonFree").strip().lower() in ("true", "1", "yes"):
                continue
            name = (
                back.get(p["title"], p["title"]).removeprefix("File:").replace(" ", "_")
            )
            out[name] = {
                "thumb": info.get("thumburl") or info.get("url"),
                "thumb_width": info.get("thumbwidth") or info.get("width") or 0,
                "original": info.get("url"),
                "page": info.get("descriptionurl"),
                "artist": m("Artist"),
                "license": m("LicenseShortName"),
                "license_url": m("LicenseUrl"),
            }
    return out
