<div align="center">

# 🗺️ WikiPlaces

**Places worth visiting in every country, from Wikipedia and Wikidata, as one free SQLite database per country. Rebuilt every month.**

Temples, mosques and churches · forts, palaces and museums · national parks, waterfalls, lakes and beaches · and more

[![Monthly build](https://github.com/sayedshaun/wikiplaces/actions/workflows/monthly.yml/badge.svg)](https://github.com/sayedshaun/wikiplaces/actions/workflows/monthly.yml)
[![Latest release](https://img.shields.io/github/v/release/sayedshaun/wikiplaces?label=snapshot&color=0a7d6f)](https://github.com/sayedshaun/wikiplaces/releases/latest)
[![Code: MIT](https://img.shields.io/badge/code-MIT-blue)](LICENSE)
[![Data: CC BY-SA 4.0](https://img.shields.io/badge/data-CC%20BY--SA%204.0-orange)](DATA_LICENSE.md)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)

[**Get the data**](#-get-the-data) · [**Data format**](#-data-format) · [**How it compares**](#-how-it-compares) · [**How it works**](#-how-it-works) · [**Contributing**](#-contributing)

</div>

---

## ✨ What you get

For **227 countries and territories**, one file of places each, where every place has:

| | |
|---|---|
| 📍 **Where** | Coordinates, plus its **district and division** (the country's own administrative areas) |
| 🏷️ **What** | An English name, a short description and a category: `religious`, `historical`, `nature`, `waterfall`, `beach`, … |
| 📖 **About** | The lead section of its Wikipedia page, with the credit that text needs |
| 🖼️ **Photo** | A link to its lead photo on Wikimedia Commons, with author and licence |
| ⭐ **Popularity** | 2 to 5, ranked within the country, so you can show what matters first |

**Why not just query Wikipedia?** Its search caps each category and skips pages without coordinates. WikiPlaces reads **whole
categories** in English *and* the country's own languages (Bangla for Bangladesh, Japanese for Japan, …), then asks Wikidata
for every castle, temple, museum, lake, volcano, heritage site, … in the country that those categories missed, and reads what
English Wikivoyage's travellers list to see and do there (Shibuya Crossing, Kabuki-za, Cape Sōya). A place those two give
with no page in English or a local language is read from another Wikipedia that has one, so its text is in that language. It fills missing
coordinates from Wikidata (and settles which one is right when the two disagree), keeps only places inside the country, and drops pages that aren't places to visit: by their words, and by what Wikidata says they are (a shop, a school, a
station, a power plant), unless they are a listed heritage site. You get the result as
one file, with nothing to set up and no API key.

---

## 📦 Get the data

Every month is a [GitHub Release](https://github.com/sayedshaun/wikiplaces/releases). Use `latest` to always get the newest
complete one:

```
https://github.com/sayedshaun/wikiplaces/releases/latest/download/index.json        every country: built, counts, file, size, sha256
https://github.com/sayedshaun/wikiplaces/releases/latest/download/<cc>.sqlite.gz    one country: places, photos and a search index
https://github.com/sayedshaun/wikiplaces/releases/latest/download/coordinates-to-check.csv   places whose coordinates need a hand check
```

`<cc>` is the two-letter country code in lower case: `bd`, `jp`, `fr`, `us`, … Each database is a gzipped SQLite file, from a few KB
to about 3 MB (Germany); all 227 together are about 80 MB. A database is complete on its own: its `meta` table says when it was
built, how many places and photos it has, and how to credit them.

<table>
<tr><th>Shell</th><th>Python</th></tr>
<tr><td>

```bash
curl -L https://github.com/sayedshaun/wikiplaces/\
releases/latest/download/jp.sqlite.gz \
  | gunzip > jp.sqlite

sqlite3 jp.sqlite "SELECT name, district
  FROM places WHERE popularity = 5"
```

</td><td>

```python
import gzip, sqlite3, urllib.request

URL = ("https://github.com/sayedshaun/wikiplaces"
       "/releases/latest/download/{}.sqlite.gz")

data = urllib.request.urlopen(URL.format("jp")).read()
open("jp.sqlite", "wb").write(gzip.decompress(data))

db = sqlite3.connect("jp.sqlite")
top = db.execute("SELECT name FROM places "
                 "WHERE popularity = 5").fetchall()
```

</td></tr>
</table>

> [!TIP]
> **Building an app?** Android and iOS open SQLite directly. To hold several countries, `ATTACH` each downloaded file and copy its
> rows into the app's own database, replacing that country's rows on an update. Don't send every phone to GitHub: put a small cache
> in front (any CDN or caching proxy that fetches `releases/latest/download/<file>`) and check `index.json`; download a country again
> only when its `sha256` changes.

### How releases work

```mermaid
flowchart LR
    A["📅 1st of the month<br/>snapshot-YYYY-MM<br/>(pre-release)"] --> B["🔨 Countries added<br/>as each one finishes"]
    B --> C{"Every country in,<br/>or the 10th?"}
    C -- no --> B
    C -- yes --> D["✅ Becomes the latest release"]
```

- **The latest release always holds every country.** If a country's build fails one month, or comes out with far fewer places than
  last time (a sign that something broke), it keeps the previous month's files, and the release notes say so.
- **Older months stay downloadable**, one release per month.

---

## 📄 Data format

One SQLite database per country, with four tables:

| Table | What it holds |
|---|---|
| `places` | One row per place (fields below). `categories`, `tags` and `sources` are JSON arrays: read them with `json_each()`. |
| `photos` | At most one photo per place (`place_id`), with its author and licence. |
| `place_search` | Full-text search (FTS4) over `name`, `description` and `summary`; its `rowid` is the place's `rowid`. |
| `meta` | `key`/`value`: `country`, `built`, `places`, `photos`, `schema`, `credits`, and `text_license` and `text_license_url`: the licence of every summary (CC BY-SA 4.0). `coordinate_checks` (JSON) lists the places whose Wikipedia and Wikidata points lie more than 25 km apart with nothing to tell which is right. |

```sql
-- forts in Dhaka division, best known first, with their photo
SELECT p.name, p.district, ph.url, ph.author, ph.license
FROM places p LEFT JOIN photos ph ON ph.place_id = p.id
WHERE p.category = 'historical' AND p.division = 'dhaka'
ORDER BY p.popularity DESC;

-- search
SELECT p.name FROM place_search s JOIN places p ON p.rowid = s.rowid
WHERE place_search MATCH 'waterfall*';
```

### `places`

| Column | Example | Meaning |
|---|---|---|
| `id` | `wp-51940532` | `wp-<page id>` for an English Wikipedia page; `<lang>wp-<page id>` (`bnwp-1162292`) for a page only the country's own Wikipedia has. Stable while the page lives. |
| `slug` | `sajek-valley` | Unique in the country. |
| `name`, `description` | `Sajek Valley`, `Tourist spot in Bangladesh` | English. A local-only page's English name and description come from Wikidata; with no English name there, `name` is the page's own title, in its language. |
| `district`, `division` | `rangamati`, `chattogram` | Slugs of the country's second and first administrative levels (geoBoundaries, or the outlines in `areas/<cc>/`). Districts that share a name end in their division's slug (`sao-sebastiao-sao-paulo`). |
| `latitude`, `longitude` | `23.3857`, `92.292` | |
| `coordinate_source` | `fixed` | `wikipedia`, `wikidata` or `fixed` (by `fixes/<cc>.json`). **A place no source gives a point for is left out**, so every place can be shown on a map. (A country whose settings say `"approximate": true` keeps it as `approximate`, at the centre of its town or district.) Wikipedia's point is used unless it is missing or 0, 0, or Wikidata's lies more than 25 km away and is the right one: on the land when Wikipedia's is not, or when Wikipedia's is whole degrees (`24, 90`) or minutes typed as decimals (`23.43, 90.24` for 23°43′, 90°24′, which read as minutes lands on Wikidata's). Within 25 km, Wikidata's is used when only Wikipedia's is rounded to about a kilometre (`42.27, 2.96`, where Catalan Wikipedia puts 107 sights of one town). The build log lists the disagreements neither side wins, furthest apart first, to fix by hand. |
| `category`, `categories` | `hills`, `["hills"]` | From `config/place_types.json`: `religious`, `historical`, `nature`, `hills`, `waterfall`, `beach`, … |
| `popularity` | `4` | 2 to 5, ranked within the country (top 2.5% get 5): by how many Wikipedias have a page on the place, then by how much its English page is read. |
| `tags` | `["Hill stations"]` | What it was found as: a Wikipedia category, or a kind of place Wikidata knows (`Castles`). |
| `sources` | `[{"title": "Wikipedia", "url": "…"}]` | |
| `wikipedia`, `wikidata` | `en:Sajek Valley`, `Q27925937` | Its page, and its Wikidata item (empty when it has none). |
| `summary`, `summary_lang` | `Sajek Valley is a popular tourist spot …`, `en` | The page's lead section as plain text: in English when there is an English page, else in the local language, else in another language that has a page (`summary_lang` says which). Empty when there is none. |
| `text_source_title`, `text_source_url` | `Sajek Valley`, `https://en.wikipedia.org/?curid=51940532` | The page the summary is from. **Show them, with the licence in `meta`, wherever you show the summary.** |

### `photos`

| Column | Meaning |
|---|---|
| `place_id` | The place's `id`. |
| `url`, `url_large` | 500 px and 960 px wide links to Wikimedia's image servers. |
| `page` | The photo's page on Wikimedia Commons. |
| `author`, `license`, `license_url` | **Show the author and licence with the photo.** |

A place's photo is the one at the top of its Wikipedia page, else its Wikidata photo (else Wikidata's photo of its inside or at
night). No photo is copied, and only free files from Wikimedia Commons are used; maps, flags, logos, drawings and videos never are.

---

## ⚖️ How it compares

Other open sources of places, and why this project exists alongside them. Check each project's current terms before you rely on it.

| | Wikivoyage listings | OpenTripMap | Overture / Foursquare OS Places | OpenStreetMap | **WikiPlaces** |
|---|:---:|:---:|:---:|:---:|:---:|
| Sights only, not shops and cafés | mostly | ✅ | ❌ mostly businesses | mixed | ✅ |
| A description to show | short, uneven | ❌ | ❌ | ❌ | ✅ Wikipedia lead, with credit |
| Places only the local Wikipedia has | ❌ | ❌ | ❌ | partly | ✅ with English names |
| Popularity, to sort what matters | ❌ | partly | ❌ | ❌ | ✅ |
| District and division of each place | ❌ | ❌ | ❌ | ❌ | ✅ |
| Open files, commercial use, no API key | ✅ CC BY-SA | ❌ hosted API | ✅ CDLA / Apache-2.0 | ✅ ODbL (share-alike) | ✅ CC BY-SA |

Each is good at something else: **OpenStreetMap** and **Overture** for small spots Wikipedia has no page about (viewpoints, local
parks), and **Wikivoyage** for travellers' tips. They may become extra sources here later.

---

## ⚙️ How it works

```mermaid
flowchart LR
    subgraph Wikimedia
      WP["Wikipedia<br/>English + local languages"]
      WD["Wikidata<br/>sights by kind, names,<br/>coordinates, links"]
      CM["Commons<br/>photos and credits"]
      WV["Wikivoyage<br/>places to see and do"]
    end
    GB["geoBoundaries<br/>districts"]
    WP & WD & CM & WV & GB --> B["build_places.py<br/>one country"]
    B --> F["filter: in the country?<br/>a place to visit?<br/>duplicates?"]
    F --> R["rank and cap<br/>(popularity)"]
    R --> P["publish.py<br/>→ this month's release"]
```

A GitHub Actions workflow runs **every day at 03:00 UTC**. It builds only what this month's release doesn't hold yet: every country
on the 1st, and only what's left on the other days. Two countries build at a time, and each goes into the release as soon as it
finishes. A run that stops (a time limit, a cancelled run, a Wikimedia outage) loses nothing, and the next run carries on.

**Each build checks its own coverage:** it looks for the country's World Heritage Sites (and their parts) among the places it
kept and prints which it missed (`coverage` in `out/<cc>/version.json`). Japan finds 172 of 175; the three it misses are a
prefecture and two groups of sites spread over many places.

**The data is never committed.** Git keeps every version of every file forever, so monthly data would make the repository grow
without end. Releases hold files up to 2 GB each without counting toward the repository's size. The repository holds only code and
settings, and GitHub Actions is free for public repositories, so rebuilding the whole world each month costs nothing.

### 🤝 Polite to Wikimedia

The build follows Wikimedia's [API etiquette](https://www.mediawiki.org/wiki/API:Etiquette) and
[User-Agent policy](https://meta.wikimedia.org/wiki/User-Agent_policy):

- **One request at a time** per country, at most two countries at once, with a short pause before each request.
- **An honest User-Agent** that names the project and how to reach it (`WIKIPLACES_CONTACT`, else this repository's address).
- **Compressed answers** (gzip), and batches of 50 pages or items per request.
- **`maxlag=5`:** while Wikimedia's servers are behind, the build waits as long as they ask. Only when a replica has stayed a little
  behind for two minutes (Wikidata's can for hours, seen from some data centres) does it accept up to 30 seconds of lag, for an hour.
- **Country-wide questions to Wikidata** (every castle in Japan) go to [QLever](https://qlever.dev/wikidata), a fast public
  copy of Wikidata's query service, a few per country, not to Wikimedia's own query service. Only while QLever says it was asked too
  much do the light ones go to Wikimedia's.
- **Backs off** on "too many requests" or a server error, using `Retry-After` when given, and gives up on a country after two hours.

<details>
<summary><b>📁 Repository layout</b></summary>

```
.github/workflows/monthly.yml   daily: builds what this month's release still lacks, two countries at a time
scripts/build_places.py         builds one country, several, or all into out/<cc>/
scripts/wiki.py                 polite Wikipedia / Wikidata / Commons access
scripts/assemble.py             pages → places: in the country? a place to visit? duplicates, coordinates, popularity (pure, tested)
scripts/areas.py, geo.py        districts and divisions: areas/<cc>/ when present, else geoBoundaries
scripts/make_countries.py       writes countries/generated.json from Wikidata: ISO codes and the Wikipedias of official languages
scripts/publish.py              adds each built country to the month's release as <cc>.sqlite.gz; finishes the month (index.json, last month's files for the rest)
scripts/sqlite_db.py            the database of one country: its tables, and writing and reading it
config/countries.json           every country: code, its name as Wikipedia's categories write it, whether it has administrative areas
config/place_types.json         the categories read in every country ("Mosques in {country}" → religious), caps, words that mark a non-place,
                                and the kinds of place asked of Wikidata (castle, Buddhist temple, waterfall, … → their category), which
                                Wikivoyage's listings take too
config/filters.json             more words that mark a non-place, matched as whole words, and the Wikidata kinds that are none
countries/default.json          extra categories and how deep each is read, for every country; how known a place found only
                                through Wikidata must be, and how many such places a country takes
countries/generated.json        generated by make_countries.py; never edited by hand
countries/<cc>.json             one country's own settings over the two above
fixes/<cc>.json                 corrections: hide, rename, move, each with a note
areas/<cc>/                     a country's own district outlines when geoBoundaries' are not the ones wanted (Bangladesh)
tests/                          unit tests, no network
Makefile                        shortcuts: make test, lint, format, check, build
.pre-commit-config.yaml         checks on every commit: ruff (88 columns, ruff.toml), file checks, unit tests
```

</details>

<details>
<summary><b>🛠️ Run it yourself</b></summary>

Python 3.11 or newer, standard library only. `make` lists the shortcuts.

```bash
export WIKIPLACES_CONTACT=you@example.com   # Wikimedia asks every bot for a contact
make setup                                   # once: turn on the pre-commit hooks
make test                                    # unit tests, no network
make lint                                    # ruff, 88 columns (make format fixes)
make build CC="bd np"                        # one or more countries into out/
make build-all                               # every country: a day or more; run again to carry on
```

Every commit runs ruff (lint and format), basic file checks and the unit tests through
[pre-commit](https://pre-commit.com); `make check` runs them all on every file.

</details>

<details>
<summary><b>🔧 Running it in your own fork</b></summary>

No secrets are needed. Optional settings, under **Settings → Secrets and variables → Actions → Variables**:

| Name | What |
|---|---|
| `COUNTRIES` | Countries to build, space separated, or `all` (the default) |
| `WIKIPLACES_CONTACT` | Contact sent to Wikimedia; the repository's address when unset |

- **Start a build by hand:** go to **Actions → Monthly build → Run workflow**, and optionally name countries to build again.
- **Finishing the month:** the month is finished when every country is in, or on the 10th at the latest. Any country still missing
  then keeps last month's files.
- **Safety check:** if a country's new build has under 80% of last month's places, it isn't added. Its job fails, so GitHub e-mails
  you.
- **Inactive repositories:** GitHub pauses scheduled workflows in a public repository after 60 days without a commit. It e-mails
  first, and one click (or a commit) turns them back on.

</details>

---

## 🙌 Contributing

Most help needs no code: a fix or a missing category for one country. See [CONTRIBUTING.md](CONTRIBUTING.md).

## 📜 Licence and credits

- **Code:** [MIT](LICENSE).
- **Data:** [CC BY-SA 4.0](DATA_LICENSE.md).

Built from the work of **Wikipedia** and **Wikimedia Commons** contributors (CC BY-SA 4.0, and each photo's own licence),
**Wikidata** (CC0) and **[geoBoundaries](https://www.geoboundaries.org)** (CC BY 4.0).

<sub>Not affiliated with the Wikimedia Foundation.</sub>
