"""
Tests of the build's own steps (no network):  python3 -I -m unittest discover -s
tests
"""

import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import build_places


class WikidataRecordsTest(unittest.TestCase):
    def test_a_big_country_takes_the_best_known_places_it_lacks(self):
        found = [  # as wiki.sights gives them: the best known first
            {
                "qid": f"Q{i}",
                "roots": ["Q5"],
                "sites": 50 - i,
                "lang": "en",
                "title": f"P{i}",
            }
            for i in range(1, 6)
        ]
        with (
            mock.patch("wiki.sights", return_value=found),
            mock.patch("wiki.page_ids", lambda w, lang, titles: {t: t for t in titles}),
            mock.patch(
                "wiki.page_details",
                lambda w, lang, ids: {i: {"title": i, "lang": lang} for i in ids},
            ),
            mock.patch("builtins.print"),
        ):
            got = build_places.wikidata_records(
                None,
                "XX",
                {"wikidata_max": 2},
                ["en"],
                [(7, {"classes": ["Q5"]})],
                ["Q1"],
                [{"qid": "Q1"}],  # a category found it already
            )
        self.assertEqual(
            got,
            [
                {"title": "P2", "lang": "en", "type": 7, "via": "wikidata"},
                {"title": "P3", "lang": "en", "type": 7, "via": "wikidata"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
