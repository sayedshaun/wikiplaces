"""Tests of the request loop (no network):  python3 -I -m unittest discover -s tests"""

import gzip
import http.client
import io
import json
import pathlib
import sys
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import wiki


class Answer(io.BytesIO):
    """A urlopen answer, gzip-compressed as Wikimedia sends it when asked."""

    def __init__(self, body: dict):
        super().__init__(gzip.compress(json.dumps(body).encode()))
        self.headers = {"Content-Encoding": "gzip"}


def answers(*bodies):
    """urlopen stand-in that gives the bodies in turn."""
    it = iter(bodies)
    return lambda *a, **k: Answer(next(it))


BUSY = {"error": {"code": "maxlag", "lag": 7}}


@mock.patch.dict("os.environ", {"WIKIPLACES_CONTACT": "test"})
class WaitTest(unittest.TestCase):
    def test_busy_server_is_waited_for_without_using_up_tries(self):
        w = wiki.Wiki(pause=0, tries=2, log=lambda *_: None)
        with (
            mock.patch("urllib.request.urlopen", answers(*[BUSY] * 5, {"ok": 1})),
            mock.patch("time.sleep") as sleep,
        ):
            self.assertEqual(w.get("https://example.org/w/api.php")["ok"], 1)
        self.assertEqual(
            len(sleep.call_args_list), 6 + 5
        )  # a pause before each of 6 requests, and 5 waits

    def test_a_busy_search_is_waited_for(self):
        busy = {"error": {"code": "cirrussearch-too-busy-error"}}
        bodies = iter([busy, {"ok": 1}])
        with (
            mock.patch("urllib.request.urlopen", lambda *a, **k: Answer(next(bodies))),
            mock.patch("time.sleep"),
        ):
            got = wiki.Wiki(log=lambda _: None).get("https://x.org/w/api.php")
        self.assertEqual(got, {"ok": 1})

    def test_a_long_small_lag_is_accepted_for_a_while(self):
        sent = []
        bodies = iter([{"error": {"code": "maxlag", "lag": 12}}] * 12 + [{"ok": 1}] * 2)

        def urlopen(req, **_):
            sent.append(
                urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)[
                    "maxlag"
                ][0]
            )
            return Answer(next(bodies))

        w = wiki.Wiki(pause=0, log=lambda *_: None)
        with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep"):
            w.get("https://example.org/w/api.php")
            w.get("https://example.org/w/api.php")
        # 5 until it has waited SLOW_AFTER, then 30 for this request and the next
        self.assertEqual(sent[0], "5")
        self.assertEqual(sent[-2:], ["30", "30"])
        self.assertLess(sent.index("30"), 12)

    def test_patience_runs_out(self):
        w = wiki.Wiki(pause=0, patience=20, log=lambda *_: None)
        with (
            mock.patch("urllib.request.urlopen", answers(*[BUSY] * 10)),
            mock.patch("time.sleep"),
            self.assertRaisesRegex(RuntimeError, "still busy"),
        ):
            w.get("https://example.org/w/api.php")

    def test_budget_runs_out_across_requests(self):
        w = wiki.Wiki(pause=0, patience=1000, budget=10, log=lambda *_: None)
        with (
            mock.patch(
                "urllib.request.urlopen", answers(BUSY, {"query": {}}, BUSY, BUSY)
            ),
            mock.patch("time.sleep"),
        ):
            w.get("https://example.org/w/api.php")
            with self.assertRaisesRegex(RuntimeError, "in all"):
                w.get("https://example.org/w/api.php")


@mock.patch.dict("os.environ", {"WIKIPLACES_CONTACT": "test"})
class WikidataTest(unittest.TestCase):
    def test_name_for_every_language_and_wikipedia_count(self):
        entity = {
            "labels": {"mul": {"value": "Douglas Adams"}},
            "sitelinks": {
                "enwiki": {},
                "frwiki": {},
                "commonswiki": {},
                "enwikiquote": {},
            },
        }
        with (
            mock.patch(
                "urllib.request.urlopen", answers({"entities": {"Q42": entity}})
            ),
            mock.patch("time.sleep"),
        ):
            got = wiki.wikidata(wiki.Wiki(log=lambda _: None), ["Q42"])
        self.assertEqual(
            (got["Q42"]["label"], got["Q42"]["sites"]), ("Douglas Adams", 2)
        )
        self.assertIsNone(got["Q42"]["image"])

    def test_photo_is_the_preferred_one_never_a_deprecated_one(self):
        def p18(name, rank="normal"):
            return {"mainsnak": {"datavalue": {"value": name}}, "rank": rank}

        def photo(claims):
            entity = {"claims": {"P18": claims}}
            with (
                mock.patch(
                    "urllib.request.urlopen", answers({"entities": {"Q1": entity}})
                ),
                mock.patch("time.sleep"),
            ):
                got = wiki.wikidata(wiki.Wiki(log=lambda _: None), ["Q1"])
            return got["Q1"]["image"]

        self.assertEqual(photo([p18("Old.jpg", "deprecated"), p18("A.jpg")]), "A.jpg")
        self.assertEqual(photo([p18("A.jpg"), p18("B.jpg", "preferred")]), "B.jpg")

    def test_countries_as_two_letter_codes(self):
        def p17(qid, rank="normal"):
            return {"mainsnak": {"datavalue": {"value": {"id": qid}}}, "rank": rank}

        def p297(code):
            return {"claims": {"P297": [{"mainsnak": {"datavalue": {"value": code}}}]}}

        place = {"claims": {"P17": [p17("Q43"), p17("Q902", "deprecated")]}}
        with (
            mock.patch(
                "urllib.request.urlopen",
                answers(
                    {"entities": {"Q1": place}},
                    {"entities": {"Q43": p297("tr")}},
                ),
            ),
            mock.patch("time.sleep"),
        ):
            got = wiki.wikidata(wiki.Wiki(log=lambda _: None), ["Q1"])
        self.assertEqual(got["Q1"]["countries"], ["TR"])

    def test_sovereigns_of_a_territory(self):
        def claims(prop, value):
            return {"claims": {prop: [{"mainsnak": {"datavalue": {"value": value}}}]}}

        with (
            mock.patch(
                "urllib.request.urlopen",
                answers(
                    {"query": {"search": [{"title": "Q17070"}]}},
                    {"entities": {"Q17070": claims("P17", {"id": "Q142"})}},
                    {"entities": {"Q142": claims("P297", "FR")}},
                ),
            ),
            mock.patch("time.sleep"),
        ):
            got = wiki.sovereigns(wiki.Wiki(log=lambda _: None), "re")
        self.assertEqual(got, ["RE", "FR"])


def sparql_rows(*rows):
    """A SPARQL JSON answer: items as addresses, the rest as literals."""

    def value(v):
        if v.startswith("Q"):
            return {"type": "uri", "value": wiki.ENTITY + v}
        if v.startswith("http"):
            return {"type": "uri", "value": v}
        return {"type": "literal", "value": v}

    return {
        "results": {"bindings": [{k: value(v) for k, v in r.items()} for r in rows]}
    }


@mock.patch.dict("os.environ", {"WIKIPLACES_CONTACT": "test"})
class SightsTest(unittest.TestCase):
    def test_each_place_once_in_the_first_language_the_best_known_first(self):
        en = "https://en.wikipedia.org/wiki/Kinkaku-ji"
        ja = "https://ja.wikipedia.org/wiki/%E9%B9%BF%E8%8B%91%E5%AF%BA"
        only_ja = "https://ja.wikipedia.org/wiki/Some_Shrine"
        answer = sparql_rows(
            {"item": "Q2", "root": "Q1370598", "a": only_ja, "n": "3"},
            {"item": "Q1", "root": "Q358", "a": ja, "n": "40"},
            {"item": "Q1", "root": "Q1370598", "a": en, "n": "40"},
        )
        with (
            mock.patch("urllib.request.urlopen", answers(answer)),
            mock.patch("time.sleep"),
        ):
            got = wiki.sights(
                wiki.Wiki(log=lambda _: None),
                ["Q17"],
                ["Q1370598", "Q358"],
                ["en", "ja"],
                2,
                "Q358",
            )
        self.assertEqual(
            got,
            [
                {
                    "qid": "Q1",
                    "roots": ["Q1370598", "Q358"],
                    "sites": 40,
                    "lang": "en",
                    "title": "Kinkaku-ji",
                },
                {
                    "qid": "Q2",
                    "roots": ["Q1370598"],
                    "sites": 3,
                    "lang": "ja",
                    "title": "Some Shrine",
                },
            ],
        )

    def test_a_busy_query_server_is_asked_again(self):
        self.asked_again(urllib.error.HTTPError("u", 503, "busy", {}, None))

    def limit(self, times):
        """A query refused `times` times (429) and then answered; its waits and log."""
        good = Answer(sparql_rows({"c": "Q5", "root": "Q6"}))
        calls = iter(
            [
                urllib.error.HTTPError(
                    "u", 429, "limit", {"Retry-After": "10"}, io.BytesIO(b"budget used")
                )
                for _ in range(times)
            ]
            + [good]
        )

        def urlopen(*a, **k):
            got = next(calls)
            if isinstance(got, Exception):
                raise got
            return got

        log = []
        w = wiki.Wiki(pause=0, log=log.append)
        with (
            mock.patch("urllib.request.urlopen", urlopen),
            mock.patch("time.sleep") as sleep,
        ):
            got = w.sparql("SELECT")
        return got, [c.args[0] for c in sleep.call_args_list if c.args[0]], log

    def test_a_query_servers_limit_is_waited_out_for_over_an_hour(self):
        # more refusals than a failing server gets tries
        got, waits, log = self.limit(16)
        self.assertEqual(got, [{"c": "Q5", "root": "Q6"}])
        # as long as it asks, and longer each time
        self.assertEqual(waits[:4], [10, 10, 20, 40])
        self.assertGreater(sum(waits), 3000)
        self.assertIn("budget used", log[0])

    def test_a_query_servers_limit_is_not_waited_out_for_ever(self):
        with self.assertRaisesRegex(RuntimeError, "still limited.*budget used"):
            self.limit(100)

    def test_an_answer_cut_off_part_way_is_asked_again(self):
        self.asked_again(http.client.IncompleteRead(b"x" * 100))

    def asked_again(self, failure):
        calls = iter([failure, Answer(sparql_rows({"c": "Q5", "root": "Q6"}))])

        def urlopen(*a, **k):
            got = next(calls)
            if isinstance(got, Exception):
                raise got
            return got

        with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep"):
            got = wiki.Wiki(log=lambda _: None).sparql("SELECT")
        self.assertEqual(got, [{"c": "Q5", "root": "Q6"}])

    def servers(self, backup_answers):
        """
        Two queries while QLever limits us, with a backup that gives `backup_answers`
        in turn and QLever answering from its second request on: the rows, the servers
        asked and the log.
        """
        asked, log = [], []
        backup = iter(backup_answers)

        def urlopen(req, **k):
            asked.append(urllib.parse.urlsplit(req.full_url).netloc)
            if req.full_url == wiki.WDQS:
                got = next(backup)
                if isinstance(got, Exception):
                    raise got
                return got
            if asked.count("qlever.dev") > 1:
                return Answer(sparql_rows({"c": "Q1"}))
            raise urllib.error.HTTPError(
                "u",
                429,
                "limit",
                {"Retry-After": "600"},
                io.BytesIO(gzip.compress(b"budget used")),
            )

        w = wiki.Wiki(pause=0, log=log.append)
        with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep"):
            rows = [w.sparql("SELECT", backup=wiki.WDQS) for _ in range(2)]
        return rows, asked, log, w.limited

    def test_a_limited_query_goes_to_the_other_server(self):
        two = [Answer(sparql_rows({"c": "Q2"})) for _ in range(2)]
        rows, asked, log, limited = self.servers(two)
        self.assertEqual(rows, [[{"c": "Q2"}]] * 2)
        # and QLever is left alone for as long as it asked
        self.assertEqual(asked, ["qlever.dev"] + ["query.wikidata.org"] * 2)
        self.assertEqual(limited, 0)
        # its reason, though compressed, can be read
        self.assertIn("budget used", log[0])

    def test_a_limit_is_waited_out_when_the_other_server_fails_too(self):
        cut_off = Answer({})
        cut_off.seek(0, 2)
        cut_off.headers = {}
        rows, asked, _, limited = self.servers(
            [cut_off, urllib.error.HTTPError("u", 500, "timeout", {}, None)]
        )
        self.assertEqual(rows, [[{"c": "Q1"}]] * 2)
        self.assertEqual(asked.count("query.wikidata.org"), 2)
        self.assertEqual(limited, 600)

    def test_the_roots_of_a_class_are_found_step_by_step(self):
        # a souvenir shop is a shop is a building; a loop (Q8, Q9) ends
        up = {"Q1": ["Q2"], "Q2": ["Q3", "_:b0"], "Q8": ["Q9"], "Q9": ["Q8"]}

        def sparql(query, **k):
            asked = wiki.re.findall(r"wd:(Q\d+)", query)
            return [{"c": c, "p": p} for c in asked for p in up.get(c, [])]

        w = wiki.Wiki()
        with mock.patch.object(w, "sparql", sparql):
            got = wiki.class_roots(w, ["Q1", "Q3", "Q7", "Q8"], ["Q2", "Q3", "Q9"])
        self.assertEqual(got, {"Q1": {"Q2", "Q3"}, "Q3": {"Q3"}, "Q8": {"Q9"}})


class ListingsTest(unittest.TestCase):
    def test_the_places_to_see_and_do_with_their_items(self):
        page = """==See==
* {{see
| name=Kamigata [[Ukiyoe|ukiyo-e]] Museum | wikidata=Q123 | lat=34.6
| content=Prints {{IATA|KIX}} and more | price=&yen;500
}}
* {{Do | name=Sumo | wikidata= }}
* {{listing|type=see|name=Dotonbori|wikidata=Q1191563}}
* {{listing|type=eat|name=Kani Doraku|wikidata=Q9}}
* {{eat|name=Ramen|wikidata=Q8}}
* {{marker|name=Namba Station|Q20079977}}
* {{see|name=Odd|wikidata=not an item}}"""
        self.assertEqual(
            wiki.listings(page),
            [
                {
                    "kind": "see",
                    "name": "Kamigata [[Ukiyoe|ukiyo-e]] Museum",
                    "wikidata": "Q123",
                },
                {"kind": "do", "name": "Sumo", "wikidata": ""},
                {"kind": "see", "name": "Dotonbori", "wikidata": "Q1191563"},
                {"kind": "see", "name": "Odd", "wikidata": ""},
            ],
        )

    def test_a_listing_left_open_ends_with_the_page(self):
        self.assertEqual(
            wiki.listings("{{see|name=Half|wikidata=Q5"),
            [{"kind": "see", "name": "Half", "wikidata": ""}],
        )


if __name__ == "__main__":
    unittest.main()
