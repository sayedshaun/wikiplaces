"""Tests of the request loop (no network):  python3 -I -m unittest discover -s tests"""

import gzip
import io
import json
import pathlib
import sys
import unittest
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


if __name__ == "__main__":
    unittest.main()
