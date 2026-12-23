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

    def test_every_country_leaves_out_places_without_a_point_of_their_own(self):
        for code in ("BD", "FR", "ES", "JP", "US"):
            self.assertIs(build_places.settings(code)["approximate"], False)

    def test_the_settings_name_the_languages_a_page_may_be_in(self):
        spain, china = build_places.settings("ES"), build_places.settings("CN")
        self.assertIn("ca", spain["local_wikis"])
        self.assertIn("zh", china["local_wikis"])
        self.assertEqual(spain["wikidata_min_sites"], 1)
        others = spain["other_wikis"]
        self.assertEqual(len(others), len(set(others)))
        self.assertIn("de", others)
        # written mostly by bots
        self.assertFalse({"ceb", "war", "arz", "lld"} & set(others))


class WikivoyageRecordsTest(unittest.TestCase):
    def test_listed_places_not_destinations_events_nor_those_found_already(self):
        listed = [
            {"kind": "see", "name": "Shibuya Crossing", "wikidata": "Q10"},
            {"kind": "do", "name": "Kabuki-za", "wikidata": "Q11"},
            {"kind": "see", "name": "[[Hakuba]]", "wikidata": "Q12"},  # a town
            {"kind": "see", "name": "Kyoto", "wikidata": "Q13"},  # its own article
            {"kind": "see", "name": "Kinkaku-ji", "wikidata": "Q14"},  # found already
            {"kind": "see", "name": "Somewhere", "wikidata": ""},
            {"kind": "do", "name": "Fireworks", "wikidata": "Q15"},  # an event
        ]
        asked = []

        def item_places(w, qids, roots, langs):
            asked.extend(qids)
            return [
                {
                    "qid": "Q10",
                    "roots": ["Q618123"],  # a place, of no kind of sight
                    "sites": 9,
                    "lang": "en",
                    "title": "SC",
                },
                {"qid": "Q11", "roots": ["Q5"], "sites": 4, "lang": "ja", "title": "K"},
                {"qid": "Q15", "roots": [], "sites": 3, "lang": "en", "title": "F"},
            ]

        with (
            mock.patch("wiki.wikivoyage_articles", return_value={"Kyoto": "Q13"}),
            mock.patch("wiki.wikivoyage_listings", return_value=listed),
            mock.patch("wiki.item_places", item_places),
            mock.patch("wiki.page_ids", lambda w, lang, titles: {t: t for t in titles}),
            mock.patch(
                "wiki.page_details",
                lambda w, lang, ids: {i: {"title": i, "lang": lang} for i in ids},
            ),
            mock.patch("builtins.print"),
        ):
            got = build_places.wikivoyage_records(
                None,
                "JP",
                ["en", "ja"],
                [(3, {"classes": ["Q5"]}), (4, {"classes": ["Q6"], "default": True})],
                ["Q17"],
                [{"qid": "Q14"}],
            )
        self.assertEqual(asked, ["Q10", "Q11", "Q15"])
        self.assertEqual(
            got,
            [
                {"title": "SC", "lang": "en", "type": 4, "via": "wikivoyage"},
                {"title": "K", "lang": "ja", "type": 3, "via": "wikivoyage"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
