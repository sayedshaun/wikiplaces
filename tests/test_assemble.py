"""
Tests of the snapshot's pure parts (no network):  python3 -I -m unittest discover -s
tests
"""

import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import assemble
from geo import Territory

from areas import Area

FILTERS = pathlib.Path(__file__).resolve().parent.parent / "config" / "filters.json"

# a square of land, 1 degree a side, at 90..91 E, 23..24 N
LAND = Territory(
    [[[(90.0, 23.0), (91.0, 23.0), (91.0, 24.0), (90.0, 24.0), (90.0, 23.0)]]]
)
LAND_OUTLINE = [[[(90.0, 23.0), (91.0, 23.0), (91.0, 24.0), (90.0, 23.0)]]]
TYPES = [
    {"label": "Hill stations", "category": "hills"},
    {"label": "Other attractions", "category": "attraction"},
]


def area_of(lon, lat):
    """two areas: west and east of 90.5 E"""
    return ("east", "b") if lon > 90.5 else ("west", "a")


def page(
    pageid,
    title,
    wiki="en",
    lat=23.5,
    lon=90.5,
    qid=None,
    desc="Tourist spot",
    t=0,
    code=None,
    image=None,
    read=None,
):
    return {
        "wiki": wiki,
        "pageid": pageid,
        "title": title,
        "description": desc,
        "lat": lat,
        "lon": lon,
        "coord_country": code,
        "qid": qid,
        "image": image,
        "popularity": read,
        "type": t,
    }


def select(records, wd=None, fixes=None):
    return assemble.select(
        records, "BD", ["festival", "city in"], LAND, wd or {}, fixes or {}
    )


class TerritoryTest(unittest.TestCase):
    def test_inside_near_and_far(self):
        self.assertTrue(LAND.contains(90.5, 23.5))
        self.assertFalse(LAND.contains(91.05, 23.5))
        self.assertTrue(LAND.within(91.05, 23.5, 10.0))  # about 5 km off the edge
        self.assertFalse(LAND.within(92.0, 23.5, 10.0))


class SelectTest(unittest.TestCase):
    def test_keeps_the_first_type_and_drops_what_is_not_a_sight(self):
        kept = select(
            [
                page(1, "Sajek Valley", t=0),
                page(1, "Sajek Valley", t=1),
                page(2, "Diwali", desc="Hindu festival"),
                page(3, "List of hills"),
            ]
        )
        self.assertEqual([(r["name"], r["type"]) for r in kept], [("Sajek Valley", 0)])

    def test_whole_words_match_only_whole_words(self):
        records = [
            page(1, "Nilgiri", desc="Hill resort in Bandarban"),
            page(2, "Some band", desc="Rock band"),
            page(3, "Khatunganj", desc="Neighbourhood in Chittagong"),
        ]
        kept = assemble.select(
            records, "BD", [], LAND, {}, {}, ["band", "neighbourhood"]
        )
        self.assertEqual([r["name"] for r in kept], ["Nilgiri"])

    def test_country_tag_and_land(self):
        kept = select(
            [
                page(1, "Ours far off", lon=95.0, code="BD"),
                page(2, "Neighbour's", lon=92.0, code="IN"),
                page(3, "No tag, off the land", lon=92.0),
            ]
        )
        self.assertEqual([r["name"] for r in kept], ["Ours far off"])

    def test_a_country_tag_off_the_land_needs_wikidata_to_agree(self):
        kept = select(
            [
                page(1, "Overseas part", lon=95.0, code="BD", qid="Q1"),
                page(2, "Street in Ankara", lat=39.88, lon=32.69, code="BD", qid="Q2"),
                page(3, "Street at home", code="BD", qid="Q3"),
            ],
            wd={
                "Q1": {"countries": ["BD"]},
                "Q2": {"coord": (39.88, 32.69), "countries": ["TR"]},
                "Q3": {"countries": ["TR"]},
            },
        )
        # on the land, Wikidata's country does not matter
        self.assertEqual([r["name"] for r in kept], ["Overseas part", "Street at home"])

    def test_wikidata_country_is_not_asked_near_the_land_or_of_the_sovereign(self):
        kept = assemble.select(
            [
                # about 50 km off: an island the outline leaves out, or a disputed
                # border, kept as before whatever Wikidata says
                page(1, "Island near by", lon=91.5, code="BD", qid="Q1"),
                # far off, and Wikidata places it in the state the country belongs to
                page(2, "Far, in the sovereign", lon=95.0, code="BD", qid="Q2"),
                page(3, "Far, elsewhere", lon=95.0, code="BD", qid="Q3"),
            ],
            "BD",
            [],
            LAND,
            {
                "Q1": {"countries": ["TR"]},
                "Q2": {"countries": ["FR"]},
                "Q3": {"countries": ["TR"]},
            },
            {},
            ours=["BD", "FR"],
        )
        self.assertEqual(
            [r["name"] for r in kept], ["Island near by", "Far, in the sovereign"]
        )

    def test_no_point_at_zero_zero(self):
        kept = select(
            [
                page(1, "Blank", lat=0.0, lon=0.0, qid="Q1"),
                page(2, "Blank, nothing else", lat=0.0, lon=0.0),
            ],
            wd={"Q1": {"coord": (23.4, 90.6)}},
        )
        self.assertEqual(
            [(r["name"], r["lat"], r["coord_source"]) for r in kept],
            [("Blank", 23.4, "wikidata")],
        )

    def test_when_wikipedia_and_wikidata_disagree(self):
        kept = select(
            [
                # Wikipedia's point lost a digit: off the land, Wikidata's is on it
                page(1, "Lost digit", lat=2.35, lon=90.6, qid="Q1"),
                # Wikidata's minus sign is wrong: Wikipedia's is on the land
                page(2, "Wrong sign", lat=23.4, lon=90.6, qid="Q2"),
                # minutes typed as decimals (23°43′ as 23.43): rough, Wikidata's is not
                page(3, "Minutes", lat=23.43, lon=90.24, qid="Q3"),
                # both on the land and both precise: Wikipedia's, with the doubt kept
                page(4, "Unsure", lat=23.1234, lon=90.1234, qid="Q4"),
                # only imprecise, not a typo (read as minutes it is no nearer): doubt
                page(6, "Imprecise", lat=23.2, lon=90.2, qid="Q6"),
                # close enough: Wikipedia's, no doubt
                page(5, "Close", lat=23.5, lon=90.5, qid="Q5"),
            ],
            wd={
                "Q1": {"coord": (23.512, 90.6)},
                "Q2": {"coord": (23.4, -90.6)},
                "Q3": {"coord": (23.7294, 90.4122)},
                "Q4": {"coord": (23.8765, 90.8765)},
                "Q5": {"coord": (23.55, 90.55)},
                "Q6": {"coord": (23.7, 90.7)},
            },
        )
        self.assertEqual(
            [r["coord_wikidata"] for r in kept],
            [None, None, None, (23.8765, 90.8765), (23.7, 90.7), None],
        )
        self.assertEqual(
            [(r["name"], r["lat"], r["coord_source"], r["coord_doubt"]) for r in kept],
            [
                ("Lost digit", 23.512, "wikidata", None),
                ("Wrong sign", 23.4, "wikipedia", None),
                ("Minutes", 23.7294, "wikidata", None),
                ("Unsure", 23.1234, "wikipedia", 114),
                ("Imprecise", 23.2, "wikipedia", 75),
                ("Close", 23.5, "wikipedia", None),
            ],
        )

    def test_a_rounded_point_gives_way_to_a_finer_one(self):
        fine, town = (42.26591, 2.96012), (42.27, 2.96)
        choose = assemble.choose_point
        self.assertEqual(choose(town, fine, None), (fine, "wikidata", None))
        # whole minutes of arc (42°16′, 2°57′) are as rough as two decimals
        minutes = (42.266667, 2.95)
        self.assertEqual(choose(minutes, fine, None), (fine, "wikidata", None))
        self.assertEqual(choose(town, minutes, None), (town, "wikipedia", None))
        # Wikipedia's own exact point stays
        other = (42.26712, 2.96211)
        self.assertEqual(choose(other, fine, None), (other, "wikipedia", None))
        self.assertEqual(choose(other, town, None), (other, "wikipedia", None))

    def test_minutes_typed_as_decimals(self):
        self.assertAlmostEqual(assemble.as_minutes(23.43), 23.716667, places=5)
        self.assertAlmostEqual(assemble.as_minutes(-4.3), -4.5, places=5)
        self.assertIsNone(assemble.as_minutes(23.75))  # no 75th minute
        self.assertIsNone(assemble.as_minutes(23.4567))
        self.assertTrue(assemble.misread((24.0, 90.0), (23.81, 90.35)))
        self.assertTrue(assemble.misread((23.43, 90.24), (23.7294, 90.4122)))
        self.assertFalse(assemble.misread((23.2, 90.2), (23.7, 90.7)))

    def test_neither_on_the_land_keeps_the_nearer(self):
        kept = select(
            [page(1, "Island", lat=-40.2, lon=90.5, code="BD", qid="Q1")],
            wd={"Q1": {"coord": (22.5, 90.5), "countries": ["BD"]}},
        )
        self.assertEqual((kept[0]["lat"], kept[0]["coord_source"]), (22.5, "wikidata"))

    def test_coordinates_from_wikidata_when_wikipedia_has_none(self):
        kept = select(
            [page(1, "Ratargul Swamp Forest", lat=None, lon=None, qid="Q1")],
            wd={"Q1": {"coord": (23.4, 90.6)}},
        )
        self.assertEqual(
            (kept[0]["lat"], kept[0]["lon"], kept[0]["coord_source"]),
            (23.4, 90.6, "wikidata"),
        )

    def test_local_page_takes_its_english_name_else_its_own_and_is_not_a_second_copy(
        self,
    ):
        records = [
            page(1, "Sajek Valley", qid="Q1"),
            page(7, "সাজেক", wiki="bn", qid="Q1", desc="পর্যটন"),
            page(8, "চিম্বুক পাহাড়", wiki="bn", qid="Q2", desc="পাহাড়"),
            page(9, "নীলগিরি", wiki="bn", qid="Q3"),
        ]
        wd = {
            "Q1": {"label": "Sajek Valley"},
            "Q2": {"label": "Chimbuk hill", "description": "hill in Bandarban"},
            "Q3": {},
        }
        kept = select(records, wd)
        self.assertEqual(
            [(r["id"], r["name"], r["desc_en"]) for r in kept],
            [
                ("wp-1", "Sajek Valley", "Tourist spot"),
                ("bnwp-8", "Chimbuk hill", "hill in Bandarban"),
                ("bnwp-9", "নীলগিরি", None),  # its own title
            ],
        )

    def test_local_page_takes_its_english_pages_id(self):
        # the English page was not found under the types, but Wikidata knows it: the
        # place keeps the id the English page gives it, and a fix written for the
        # local page's own id still applies
        records = [
            page(8, "বায়তুল মোকাররম", wiki="bn", qid="Q1"),
            page(9, "চিম্বুক পাহাড়", wiki="bn", qid="Q2"),
        ]
        wd = {
            "Q1": {"label": "Baitul Mukarram", "en_pageid": 1345138},
            "Q2": {"label": "Chimbuk hill"},
        }
        kept = select(
            records, wd, fixes={"rename": {"bnwp-8": "Baitul Mukarram Mosque"}}
        )
        self.assertEqual(
            [(r["id"], r["name"], r["wiki"], r["pageid"]) for r in kept],
            [
                ("wp-1345138", "Baitul Mukarram Mosque", "bn", 8),
                ("bnwp-9", "Chimbuk hill", "bn", 9),
            ],
        )

    def test_fixes(self):
        records = [
            page(1, "Hidden"),
            page(2, "Badly named", qid="Q2"),
            page(3, "Nowhere", lat=None, lon=None),
        ]
        kept = select(
            records,
            fixes={
                "hide": ["wp-1"],
                "rename": {"Q2": "Well named"},
                "coordinates": {"wp-3": [90.1, 23.1]},
            },
        )
        self.assertEqual(
            [(r["name"], r["lat"]) for r in kept],
            [("Well named", 23.5), ("Nowhere", 23.1)],
        )


class BuildTest(unittest.TestCase):
    def test_place_shape_text_credit_and_photo(self):
        kept = select(
            [
                page(1, "Sajek Valley", lon=90.9, image="Sajek_view.jpg", read=5.0),
                page(8, "চিম্বুক পাহাড়", wiki="bn", qid="Q2"),
            ],
            wd={"Q2": {"label": "Chimbuk hill"}},
        )
        images = {
            ("en", "Sajek_view.jpg"): {
                "thumb": "https://upload.wikimedia.org/x/960px-Sajek_view.jpg?utm_source=x",
                "thumb_width": 960,
                "page": "https://commons.wikimedia.org/wiki/File:Sajek_view.jpg",
                "artist": '<a href="/u">Some &amp; One</a>',
                "license": "CC BY-SA 4.0",
                "license_url": "https://creativecommons.org/licenses/by-sa/4.0",
            }
        }
        places, photos = assemble.build(
            kept, TYPES, area_of, {("en", 1): "Sajek Valley is a valley."}, images
        )
        sajek, chimbuk = places
        self.assertEqual(
            (
                sajek["id"],
                sajek["district"],
                sajek["category"],
                sajek["summary"],
                sajek["summary_lang"],
            ),
            ("wp-1", "east", "hills", "Sajek Valley is a valley.", "en"),
        )
        self.assertEqual(sajek["text_source"]["license"], "CC BY-SA 4.0")
        self.assertEqual(
            sorted(sajek),
            sorted(
                [
                    "id",
                    "slug",
                    "name",
                    "district",
                    "division",
                    "latitude",
                    "longitude",
                    "coordinate_source",
                    "category",
                    "categories",
                    "description",
                    "popularity",
                    "tags",
                    "sources",
                    "wikipedia",
                    "summary",
                    "summary_lang",
                    "text_source",
                    "wikidata",
                ]
            ),
        )
        self.assertEqual((sajek["wikidata"], chimbuk["wikidata"]), ("", "Q2"))
        self.assertEqual(
            sajek["text_source"]["url"], "https://en.wikipedia.org/?curid=1"
        )
        self.assertEqual(
            (
                chimbuk["wikipedia"],
                chimbuk["popularity"],
                chimbuk["description"],
                chimbuk["summary"],
            ),
            ("bn:চিম্বুক পাহাড়", 2, "Hill station", ""),
        )
        self.assertEqual(photos["wp-1"]["author"], "Some & One")
        self.assertEqual(
            photos["wp-1"]["url"], "https://upload.wikimedia.org/x/500px-Sajek_view.jpg"
        )
        self.assertNotIn("bnwp-8", photos)

    def test_text_is_the_english_pages_when_there_is_one(self):
        def text(summaries, **more):
            r = {
                "id": "wp-40020",
                "wiki": "es",
                "pageid": 7,
                "title": "Catedral de San Juan",
                "name": "Cathedral of St. John",
                "type": 0,
                "lat": 40.8,
                "lon": -73.9,
                "coord_source": "wikipedia",
                **more,
            }
            types = [{"label": "Churches", "category": "religious"}]
            places, _ = assemble.build(
                [r], types, lambda lon, lat: ("a", "b"), summaries, {}
            )
            p = places[0]
            return p["summary"], p["summary_lang"], p["text_source"]["url"]

        en = {"en_page": {"pageid": 40020, "title": "Cathedral of St. John"}}
        spanish = {("es", 7): "La catedral."}
        both = {**spanish, ("en", 40020): "The cathedral."}
        es_page = "https://es.wikipedia.org/?curid=7"
        self.assertEqual(
            text(both, **en),
            ("The cathedral.", "en", "https://en.wikipedia.org/?curid=40020"),
        )
        self.assertEqual(text(spanish, **en), ("La catedral.", "es", es_page))
        self.assertEqual(text(both), ("La catedral.", "es", es_page))

    def test_a_photo_without_a_licence_is_left_out(self):
        kept = select([page(1, "Sajek Valley", lon=90.9, image="Sajek_view.jpg")])
        images = {("en", "Sajek_view.jpg"): {"thumb": "https://x/a.jpg", "license": ""}}
        _, photos = assemble.build(kept, TYPES, area_of, {}, images)
        self.assertEqual(photos, {})

    def test_wikidata_photo_when_the_page_has_none_that_can_be_used(self):
        wd = {"Q1": {"image": "Fort view.jpg"}, "Q2": {"image": "Other.jpg"}}
        kept = select(
            [
                page(1, "Fort", qid="Q1", image="Poster.jpg"),  # non-free: not found
                page(2, "Lake", qid="Q2", lon=90.6, image="Lake.jpg"),
            ],
            wd=wd,
        )
        for r in kept:
            r["more_photos"] = assemble.photo_choices(r)
        images = {
            ("en", "Lake.jpg"): {"thumb": "https://x/lake.jpg", "license": "CC BY"},
            ("commons", "Fort_view.jpg"): {
                "thumb": "https://x/fort.jpg",
                "license": "CC BY-SA 4.0",
            },
            ("commons", "Other.jpg"): {"thumb": "https://x/o.jpg", "license": "CC0"},
        }
        _, photos = assemble.build(kept, TYPES, area_of, {}, images)
        self.assertEqual(photos["wp-1"]["url"], "https://x/fort.jpg")
        # the page's own photo comes first
        self.assertEqual(photos["wp-2"]["url"], "https://x/lake.jpg")

    def test_photo_choices_in_order(self):
        (r,) = select(
            [page(1, "Fort", qid="Q1")],
            wd={"Q1": {"image": "File:A b.jpg", "views": ["Inside.jpg", "A_b.jpg"]}},
        )
        self.assertEqual(assemble.photo_choices(r), ["A_b.jpg", "Inside.jpg"])
        # the first of them with a licence is the one shown
        r["more_photos"] = assemble.photo_choices(r)
        images = {
            ("commons", "A_b.jpg"): {"thumb": "https://x/a.jpg", "license": ""},
            ("commons", "Inside.jpg"): {"thumb": "https://x/i.jpg", "license": "CC0"},
        }
        _, photos = assemble.build([r], TYPES, area_of, {}, images)
        self.assertEqual(photos["wp-1"]["url"], "https://x/i.jpg")

    def test_maps_drawings_and_logos_are_not_photos(self):
        words = ["map", "flag", "coat of arms", "location"]
        for name, ok in [
            ("Sajek_view.jpg", True),
            ("Lalbagh Fort 2.JPG", True),
            ("Bangladesh_adm_location_map.svg", False),
            ("Nigeria_relief_location_map.jpg", False),
            ("Flag_of_Lebanon.png", False),
            ("Coat_of_arms_of_Dhaka.png", False),
            ("Om.svg", False),
            ("Walk.webm", False),
            ("Mapleton_lake.jpg", True),  # whole words only
            ("Map_of_Sylhet.jpg", False),
        ]:
            self.assertEqual(assemble.is_photo(name, words), ok, name)

    def test_the_real_word_list_keeps_rock_reliefs_and_drops_relief_maps(self):
        words = json.loads(FILTERS.read_text())["not_a_photo"]
        for name, ok in [
            ("Ardashir_i's_relief_at_Firuzabad,_Fars,_Iran.JPG", True),
            ("Iran_relief_location_map.jpg", False),
            ("Finland_physical_map.svg", False),
            ("Finland_Kymenlaakso_Region.svg", False),
        ]:
            self.assertEqual(assemble.is_photo(name, words), ok, name)

    def test_a_picture_shared_by_many_places_is_left_out(self):
        kept = select(
            [page(i, f"Place {i}", lon=90.5 + i / 100) for i in range(1, 5)]
            + [page(9, "Fort", lon=90.7, image="Fort.jpg")]
        )
        for r in kept[:4]:
            r["image"] = "Country.jpg"
        images = {
            ("en", "Country.jpg"): {"thumb": "https://x/c.jpg", "license": "CC0"},
            ("en", "Fort.jpg"): {"thumb": "https://x/f.jpg", "license": "CC0"},
        }
        _, photos = assemble.build(kept, TYPES, area_of, {}, images)
        self.assertEqual(list(photos), ["wp-9"])

    def test_popularity_counts_every_language_by_its_wikipedias(self):
        kept = select(
            [page(i, f"Place {i}", read=float(i)) for i in range(1, 40)]
            + [page(99, "Lake", wiki="be", qid="Q9")],
            wd={"Q9": {"label": "Big Lake", "sites": 30}},
        )
        tiers = assemble.popularity_tiers(kept)
        self.assertEqual(tiers["bewp-99"], 5)
        self.assertEqual(tiers["wp-39"], 4)

    def test_cap_keeps_the_best_known_of_a_type(self):
        types = [{"label": "Lakes", "max": 2}, {"label": "Forts"}]
        kept = select(
            [page(i, f"Lake {i}", read=float(i), t=0) for i in range(1, 6)]
            + [page(i, f"Fort {i}", t=1) for i in range(6, 10)]
        )
        ids = [r["id"] for r in assemble.cap(kept, types)]
        self.assertEqual(ids, ["wp-4", "wp-5", "wp-6", "wp-7", "wp-8", "wp-9"])

    def test_popularity_is_ranked_across_the_country(self):
        kept = select([page(i, f"Place {i}", read=float(i)) for i in range(1, 41)])
        tiers = assemble.popularity_tiers(kept)
        self.assertEqual(tiers["wp-40"], 5)
        self.assertEqual(sum(1 for t in tiers.values() if t == 5), 1)
        self.assertEqual(tiers["wp-1"], 2)


# what each class is: a shop, a structure of worship, a marketplace
ROOTS = {
    "Q1": {"Q213441"},
    "Q2": {"Q1370598"},
    "Q3": {"Q330284"},
    "Q4": {"Q22698", "Q338313"},  # a business park is a park
}


class WikidataSightTest(unittest.TestCase):
    def no_sights(self, wd):
        return assemble.no_sight_items(
            wd, ROOTS, ["Q1370598", "Q22698"], ["Q213441", "Q330284"], ["Q338313"]
        )

    def test_a_shop_or_market_is_no_sight(self):
        self.assertEqual(
            self.no_sights(
                {
                    "Q10": {"classes": ["Q1"]},
                    "Q11": {"classes": ["Q3", "Q99"]},
                    "Q12": {"classes": ["Q99"]},  # unknown: kept
                    "Q13": {"classes": []},
                }
            ),
            {"Q10", "Q11"},
        )

    def test_a_business_park_is_no_sight_though_it_is_a_park(self):
        self.assertEqual(
            self.no_sights(
                {
                    "Q10": {"classes": ["Q4"]},
                    "Q11": {"classes": ["Q4"], "heritage": True},
                }
            ),
            {"Q10", "Q11"},
        )

    def test_a_sight_or_a_heritage_place_stays_whatever_else_it_is(self):
        self.assertEqual(
            self.no_sights(
                {
                    "Q10": {"classes": ["Q1", "Q2"]},  # a temple with a shop
                    "Q11": {"classes": ["Q3"], "heritage": True},  # an old bazaar
                }
            ),
            set(),
        )

    def test_select_drops_no_sights_and_minor_places_found_through_wikidata(self):
        kept = assemble.select(
            [
                page(1, "Chowk Bazaar", qid="Q10"),
                {**page(2, "Small shrine", qid="Q20"), "via": "wikidata"},
                {**page(3, "Big temple", qid="Q30"), "via": "wikidata"},
                page(4, "Category hill", qid="Q40"),
            ],
            "BD",
            [],
            LAND,
            {"Q20": {"sites": 1}, "Q30": {"sites": 4}, "Q40": {"sites": 1}},
            {},
            no_sights={"Q10"},
            min_sites=2,
        )
        self.assertEqual([r["name"] for r in kept], ["Big temple", "Category hill"])

    def test_a_sights_description_may_name_the_area_it_is_in(self):
        pages = [
            page(1, "Eco-Park", desc="Eco park of Banshkhali Upazila", qid="Q1"),
            page(2, "Shop", desc="Eco park of Banshkhali Upazila", qid="Q2"),
            page(3, "Thana", desc="Upazila of Dhaka", qid="Q3"),
        ]
        kept = assemble.select(
            pages,
            "BD",
            ["upazila"],
            LAND,
            {},
            {},
            sights={"Q1", "Q3"},
        )
        self.assertEqual([r["name"] for r in kept], ["Eco-Park"])

    def test_a_types_label_for_one_place(self):
        self.assertEqual(
            [assemble.singular(x) for x in ("Beaches", "Churches", "Palaces", "Zoos")],
            ["Beach", "Church", "Palace", "Zoo"],
        )

    def test_places_without_coordinates_go_roughly_where_their_categories_are(self):
        def area(name, lon):
            a = Area(name, name, LAND_OUTLINE)
            a.lat, a.lon = 23.5, lon
            return a

        west, east = area("west", 90.2), area("east", 90.8)

        def rec(pid, lon, cats, qid=None):
            lat = 23.5 if lon else None
            return {
                **page(pid, f"P{pid}", wiki="bn", lat=lat, lon=lon, qid=qid),
                "page_categories": cats,
            }

        records = [
            *(rec(i, 90.1, ["West", "Country"]) for i in (1, 2, 3)),
            *(rec(i, 90.9, ["East", "Country"]) for i in (4, 5, 6)),
            rec(7, None, ["West", "Country"]),
            rec(8, None, ["Country"]),  # a category of the whole country says nothing
            rec(9, None, ["West"], "Q9"),  # a bread
            rec(10, None, ["West"], "Q10"),  # in an area with a point
            rec(11, None, ["West", "East"]),  # undecided
            rec(12, None, ["West"], "Q12"),  # a kind of bread, of no class
        ]
        wd = {
            "Q9": {"classes": ["Q1"]},
            "Q10": {"classes": ["Q2"], "within": ["Q20"]},
            "Q12": {"kind": True},
        }
        rough = assemble.rough_points(
            records,
            wd,
            {"Q20": (23.6, 90.7)},
            LAND,
            lambda lon, lat: east if lon > 90.5 else west,
            {"Q10"},
        )
        self.assertEqual(rough, {("bn", 7): (23.5, 90.2), ("bn", 10): (23.6, 90.7)})
        kept = assemble.select(records[6:8], "BD", [], LAND, {}, {}, rough=rough)
        self.assertEqual(
            [(r["name"], r["coord_source"]) for r in kept], [("P7", "approximate")]
        )

    def test_a_heritage_place_is_kept_whatever_its_description_says(self):
        kept = select(
            [
                page(1, "Atomic Bomb Dome", desc="Ruins of a festival", qid="Q1"),
                page(2, "Spring Festival", desc="A festival", qid="Q2"),
            ],
            wd={"Q1": {"heritage": True}, "Q2": {}},
        )
        self.assertEqual([r["name"] for r in kept], ["Atomic Bomb Dome"])
        # whole words too, and a page without a description
        kept = assemble.select(
            [
                page(1, "Old Academy", desc="Historic academy", qid="Q1"),
                page(2, "New Academy", desc="Historic academy", qid="Q2"),
                page(3, "Plain", desc=None, qid="Q3"),
            ],
            "BD",
            [],
            LAND,
            {"Q1": {"heritage": True}},
            {},
            ["academy"],
        )
        self.assertEqual([r["name"] for r in kept], ["Old Academy", "Plain"])

    def test_coverage(self):
        got = assemble.coverage(
            [{"wikidata": "Q1"}, {"wikidata": ""}],
            {"Q1": "Kinkaku-ji", "Q2": "Sensō-ji", "Q3": "Himeji Castle"},
        )
        self.assertEqual(
            got,
            {"checked": 3, "found": 1, "missing": ["Himeji Castle", "Sensō-ji"]},
        )


if __name__ == "__main__":
    unittest.main()
