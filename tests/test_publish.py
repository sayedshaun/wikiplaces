"""Tests of the release steps (no network):  python3 -I -m unittest discover -s tests"""

import csv
import gzip
import hashlib
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import publish
import sqlite_db


def place(i: int) -> dict:
    return {
        "id": f"wp-{i}",
        "slug": f"place-{i}",
        "name": f"Place {i}",
        "district": "dhaka",
        "division": "dhaka",
        "latitude": 23.7,
        "longitude": 90.4,
        "coordinate_source": "wikipedia",
        "category": "religious",
        "categories": ["religious"],
        "description": "Mosque in Dhaka",
        "popularity": 3,
        "tags": ["Mosques"],
        "sources": [
            {"title": "Wikipedia", "url": f"https://en.wikipedia.org/?curid={i}"}
        ],
        "wikipedia": f"en:Place {i}",
        "summary": f"Place {i} is a mosque.",
        "summary_lang": "en",
        "text_source": {
            "title": f"Place {i}",
            "url": f"https://en.wikipedia.org/?curid={i}",
            "license": "CC BY-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        },
        "wikidata": f"Q{i}",
    }


def build(root: pathlib.Path, cc: str, places: int, partial: bool = False) -> None:
    d = root / cc
    d.mkdir(parents=True)
    files = {
        "places": "places-aaaaaaaaaaaa.json",
        "place_images": "place_images-bbbbbbbbbbbb.json",
    }
    (d / files["places"]).write_text(json.dumps([place(i) for i in range(places)]))
    (d / files["place_images"]).write_text("{}")
    (d / "version.json").write_text(
        json.dumps(
            {
                "country": cc.upper(),
                "built": "2027-01-01T00:00:00Z",
                "places": places,
                "photos": 0,
                "files": files,
                "partial": partial,
            }
        )
    )


def indexed(root: pathlib.Path, places: dict[str, int]) -> None:
    """The latest release's index.json, as stage reads it."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.json").write_text(
        json.dumps({"countries": {cc: {"places": n} for cc, n in places.items()}})
    )


def check(i: int, popularity: int, km: int) -> dict:
    return {
        "id": f"wp-{i}",
        "name": f"Place {i}",
        "popularity": popularity,
        "latitude": 23.43,
        "longitude": 90.24,
        "wikidata_latitude": 23.7,
        "wikidata_longitude": 90.4,
        "km_apart": km,
    }


def released(
    root: pathlib.Path, cc: str, places: int, checks: list[dict] | None = None
) -> None:
    version = {
        "country": cc.upper(),
        "built": "2026-12-01T00:00:00Z",
        "places": places,
        "photos": 0,
    }
    if checks is not None:
        version["coordinate_checks"] = checks
    publish.package(cc, [place(i) for i in range(places)], {}, version, root)


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.out, self.prev, self.rel = root / "out", root / "prev", root / "release"
        self.cur = root / "cur"
        self.out.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def places(self, cc: str) -> int:
        db = self.rel / f"{cc}.sqlite"
        with gzip.open(self.rel / f"{cc}.sqlite.gz") as g:
            db.write_bytes(g.read())
        return len(sqlite_db.read(db)[0])

    def test_stage_releases_one_database_with_its_facts_inside(self):
        build(self.out, "bd", 100)
        indexed(self.prev, {"bd": 90})
        self.assertEqual(publish.stage("bd", self.out, self.prev, self.rel), "new")
        self.assertEqual([f.name for f in self.rel.iterdir()], ["bd.sqlite.gz"])
        self.assertEqual(self.places("bd"), 100)
        entry = publish.describe(self.rel / "bd.sqlite.gz")
        data = (self.rel / "bd.sqlite.gz").read_bytes()
        self.assertEqual(
            entry,
            {
                "country": "BD",
                "built": "2027-01-01T00:00:00Z",
                "places": 100,
                "photos": 0,
                "file": "bd.sqlite.gz",
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            },
        )

    def test_stage_refuses_far_fewer_places(self):
        build(self.out, "bd", 50)
        indexed(self.prev, {"bd": 100})
        self.assertEqual(publish.stage("bd", self.out, self.prev, self.rel), "refused")
        self.assertFalse((self.rel / "bd.sqlite.gz").exists())
        self.assertEqual(
            publish.stage("bd", self.out, self.prev, self.rel, force=True), "new"
        )

    def test_stage_first_partial_and_missing(self):
        build(self.out, "bd", 10)
        build(self.out, "np", 5, partial=True)
        self.assertEqual(publish.stage("bd", self.out, self.prev, self.rel), "first")
        self.assertEqual(publish.stage("np", self.out, self.prev, self.rel), "partial")
        self.assertEqual(publish.stage("in", self.out, self.prev, self.rel), "none")

    def test_finish_in_progress_lists_only_what_is_built(self):
        released(self.cur, "bd", 100)
        released(self.prev, "np", 30)
        state = publish.finish(self.cur, self.prev, self.rel, ["bd", "np"], False)
        self.assertEqual(state, {"bd": "built", "np": "missing"})
        index = json.loads((self.rel / "index.json").read_text())
        self.assertEqual(
            (index["complete"], sorted(index["countries"])), (False, ["bd"])
        )
        self.assertFalse((self.rel / "np.sqlite.gz").exists())

    def test_finish_complete_carries_the_rest(self):
        released(self.cur, "bd", 100)
        released(self.prev, "np", 30)
        state = publish.finish(self.cur, self.prev, self.rel, ["bd", "np", "in"], True)
        self.assertEqual(state, {"bd": "built", "np": "carried", "in": "missing"})
        self.assertEqual(self.places("np"), 30)
        index = json.loads((self.rel / "index.json").read_text())
        self.assertEqual(
            (index["complete"], sorted(index["countries"])), (True, ["bd", "np"])
        )
        np = index["countries"]["np"]
        data = (self.rel / "np.sqlite.gz").read_bytes()
        self.assertEqual(
            (np["file"], np["places"], np["bytes"], np["sha256"]),
            ("np.sqlite.gz", 30, len(data), hashlib.sha256(data).hexdigest()),
        )

    def test_reindex_changes_only_the_rebuilt_country(self):
        released(self.cur, "bd", 100)
        released(self.cur, "np", 30)
        publish.finish(self.cur, self.prev, self.cur, ["bd", "np"], True)
        before = json.loads((self.cur / "index.json").read_text())
        released(self.rel, "bd", 120)
        out = self.rel.parent / "idx" / "index.json"
        publish.reindex("bd", self.cur / "index.json", self.rel, out)
        after = json.loads(out.read_text())
        data = (self.rel / "bd.sqlite.gz").read_bytes()
        bd = after["countries"]["bd"]
        self.assertEqual(
            (bd["places"], bd["bytes"], bd["sha256"]),
            (120, len(data), hashlib.sha256(data).hexdigest()),
        )
        self.assertEqual(after["countries"]["np"], before["countries"]["np"])
        self.assertEqual((after["format"], after["complete"]), (before["format"], True))

    def test_retry_lists_what_this_run_did_not_build(self):
        released(self.cur, "bd", 10)  # built 2026-12-01T00:00:00Z
        released(self.cur, "np", 10)
        todo = publish.retry(
            self.cur,
            ["bd", "np", "in", "jp"],
            "2026-11-30T00:00:00Z",
            {"in": 1, "jp": 3, "pk": 2, "bd": 1},
        )
        # bd and np built; in fails again; jp has had its tries; pk was not tried
        self.assertEqual(todo, {"in": 2, "pk": 2})
        # np's database is older than the run: not built by it
        self.assertEqual(
            publish.retry(self.cur, ["np"], "2026-12-02T00:00:00Z", {}), {"np": 1}
        )

    def test_finish_gathers_the_coordinates_to_check(self):
        released(self.cur, "bd", 10, [check(1, 3, 40), check(2, 5, 30)])
        # built before the checks were kept: none
        released(self.cur, "in", 10)
        released(self.prev, "np", 10, [check(3, 3, 90)])
        publish.finish(self.cur, self.prev, self.rel, ["bd", "in", "np"], True)
        csv_path = self.rel / publish.CHECKS_FILE
        with csv_path.open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(
            [(r["country"], r["id"], r["popularity"], r["km_apart"]) for r in rows],
            [
                ("BD", "wp-2", "5", "30"),
                ("NP", "wp-3", "3", "90"),
                ("BD", "wp-1", "3", "40"),
            ],
        )
        body = publish.issue_body(csv_path, "snapshot-2027-01", "o/r", top=2)
        self.assertIn("**3 places** in `snapshot-2027-01`", body)
        self.assertIn(
            "releases/download/snapshot-2027-01/coordinates-to-check.csv", body
        )
        self.assertIn("[Place 2](https://en.wikipedia.org/?curid=2) `wp-2`", body)
        self.assertNotIn("wp-1`", body)

    def test_finish_writes_an_empty_list_when_nothing_to_check(self):
        released(self.cur, "bd", 10)
        publish.finish(self.cur, self.prev, self.rel, ["bd"], False)
        with (self.rel / publish.CHECKS_FILE).open() as f:
            self.assertEqual(list(csv.DictReader(f)), [])
        self.assertIn(
            "**0 places**",
            publish.issue_body(self.rel / publish.CHECKS_FILE, "t", "o/r"),
        )


class SqliteTest(unittest.TestCase):
    def test_round_trip_search_and_same_bytes(self):
        places = [place(1), {**place(2), "name": "Lalbagh Fort", "tags": []}]
        photos = {
            "wp-2": {
                "author": "A",
                "license": "CC BY-SA 4.0",
                "license_url": "https://x/l",
                "page": "https://commons.wikimedia.org/wiki/File:F.jpg",
                "url": "https://x/500px-F.jpg",
                "url_large": "https://x/960px-F.jpg",
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            t = pathlib.Path(tmp)
            sqlite_db.write(t / "a.sqlite", places, photos, {"country": "BD"})
            got_places, got_photos, meta = sqlite_db.read(t / "a.sqlite")
            self.assertEqual((got_places, got_photos), (places, photos))
            self.assertEqual((meta["country"], meta["schema"]), ("BD", "2"))
            self.assertEqual(meta["text_license"], "CC BY-SA 4.0")
            db = sqlite3.connect(t / "a.sqlite")
            columns = [r[1] for r in db.execute("PRAGMA table_info(places)")]
            db.close()
            self.assertNotIn("text_license", columns)
            db = sqlite3.connect(t / "a.sqlite")
            found = db.execute(
                "SELECT p.id FROM place_search s JOIN places p ON p.rowid = s.rowid "
                "WHERE place_search MATCH 'fort'"
            ).fetchall()
            db.close()
            self.assertEqual(found, [("wp-2",)])
            # the same data gives the same file, so an unchanged country is unchanged
            sqlite_db.write(t / "b.sqlite", places, photos, {"country": "BD"})
            sqlite_db.gzip_to(t / "a.sqlite", t / "a.gz")
            sqlite_db.gzip_to(t / "b.sqlite", t / "b.gz")
            self.assertEqual((t / "a.gz").read_bytes(), (t / "b.gz").read_bytes())

    def test_summaries_under_different_licences_are_an_error(self):
        other = {**place(2), "text_source": {**place(2)["text_source"], "license": "X"}}
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            sqlite_db.write(pathlib.Path(tmp) / "a.sqlite", [place(1), other], {}, {})

    def test_an_unknown_place_field_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            sqlite_db.write(
                pathlib.Path(tmp) / "a.sqlite", [{**place(1), "new": 1}], {}, {}
            )


if __name__ == "__main__":
    unittest.main()
