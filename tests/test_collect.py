import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
from bs4 import BeautifulSoup

import collect


class CollectTestCase(unittest.TestCase):
    def test_clean_afup_label_strips_new_badge_without_corrupting_names(self):
        link_badge = BeautifulSoup(
            '<a class="sig__inner" href="https://ncrafts.io/"><span class="sig__badge">new</span> NewCrafts</a>',
            "lxml",
        ).select_one("a")
        self.assertEqual(collect.clean_afup_label(link_badge), "NewCrafts")

        link_inline = BeautifulSoup(
            '<a class="sig__inner" href="https://www.lacantine-brest.net/">new La Cantine Brest</a>',
            "lxml",
        ).select_one("a")
        self.assertEqual(collect.clean_afup_label(link_inline), "La Cantine Brest")

        link_preserve = BeautifulSoup(
            '<a class="sig__inner" href="https://example.org/">New Wave Tech</a>',
            "lxml",
        ).select_one("a")
        self.assertEqual(collect.clean_afup_label(link_preserve), "New Wave Tech")

    def test_parse_schema_detects_visio_prefix_and_excludes_foreign_non_francophone_countries(self):
        future = "2099-05-10"
        visio = collect.parse_schema(
            {
                "@type": "Event",
                "name": "[VISIO] Café Yeeso - Spécial Networking",
                "description": "Rencontre en ligne de la communauté tech.",
                "startDate": future,
                "url": "https://www.meetup.com/yeeso/events/1/",
                "location": {"@type": "Place", "address": {"addressLocality": "Lyon", "addressCountry": "FR"}},
            },
            "https://www.meetup.com/",
            "meetup",
            require_tech=True,
            multilingual_french=True,
        )
        self.assertIsNotNone(visio)
        self.assertTrue(visio.online)
        self.assertEqual(visio.city, "En ligne")
        self.assertEqual(visio.code, "")

        foreign = collect.parse_schema(
            {
                "@type": "Event",
                "name": "SymfonyCon Warsaw 2099",
                "startDate": future,
                "url": "https://live.symfony.com/2099-warsaw/",
                "location": {"@type": "Place", "address": {"addressLocality": "Warsaw", "addressCountry": "PL"}},
            },
            "https://symfony.com/",
            collect.AFUP,
        )
        self.assertIsNone(foreign)

        annual_membership = collect.parse_schema(
            {
                "@type": "Event",
                "name": "Adhésion Agile Rennes 2099",
                "startDate": "2099-01-07",
                "endDate": "2099-12-30",
                "url": "https://www.billetweb.fr/adhesion-agile-rennes-2099",
                "location": {"@type": "Place", "address": {"addressLocality": "Rennes", "addressCountry": "FR"}},
            },
            "https://www.agilerennes.org/",
            collect.AFUP,
        )
        self.assertIsNone(annual_membership)

    def test_meetup_filters_non_tech_and_english_in_multilingual_cities(self):
        future = "2099-06-15"
        non_tech = collect.parse_schema(
            {
                "@type": "Event",
                "name": "Vernissage de l’exposition photo « Portraits »",
                "description": "Venez découvrir les photographies exposées dans notre galerie.",
                "startDate": future,
                "url": "https://www.meetup.com/coworking-toulouse/events/42/",
            },
            "https://www.meetup.com/",
            "meetup",
            city="Toulouse",
            code="FR",
            require_tech=True,
            multilingual_french=True,
        )
        self.assertIsNone(non_tech)

        english_montreal = collect.parse_schema(
            {
                "@type": "Event",
                "name": "Building AI Voice Agents: DevPro Workshop",
                "description": "Join us in Montreal to build real-time voice agents with Python and LLMs.",
                "startDate": future,
                "inLanguage": "en",
                "url": "https://www.meetup.com/gdg-montreal/events/99/",
            },
            "https://www.meetup.com/",
            "meetup",
            city="Montréal",
            code="CA",
            require_tech=True,
            multilingual_french=True,
        )
        self.assertIsNone(english_montreal)

        french_montreal = collect.parse_schema(
            {
                "@type": "Event",
                "name": "Atelier Python et IA générative à Montréal",
                "description": "Venez coder ensemble un projet d'intelligence artificielle en Python.",
                "startDate": future,
                "url": "https://www.meetup.com/python-montreal/events/100/",
            },
            "https://www.meetup.com/",
            "meetup",
            city="Montréal",
            code="CA",
            require_tech=True,
            multilingual_french=True,
        )
        self.assertIsNotNone(french_montreal)
        self.assertEqual(french_montreal.city, "Montréal")

    def test_tag_afup_links_meetup_domains_and_absorbs_redundant_undated_communities(self):
        events = [
            collect.Event("SnowCamp", "https://snowcamp.io/", None, None, "", "", False, [collect.AFUP]),
            collect.Event("SnowCamp 2027", "https://snowcamp.io/", "2027-01-14", "2027-01-16", "Grenoble", "FR", False, ["developers.events"]),
            collect.Event("Mixit", "https://mixitconf.org/", None, None, "", "", False, [collect.AFUP]),
            collect.Event("MiXit", "https://dev.events/conferences/mixit", "2027-04-22", "2027-04-23", "Lyon", "FR", False, ["dev.events"]),
            collect.Event("Software Crafters Lyon", "https://www.meetup.com/software-craftsmanship-lyon/", None, None, "Lyon", "FR", False, [collect.AFUP]),
            collect.Event("Coding Dojo", "https://www.meetup.com/fr-FR/software-craftsmanship-lyon/events/123/", "2027-02-10", "2027-02-10", "Villeurbanne", "FR", False, ["meetup"]),
            collect.Event("Human Talks", "https://humantalks.com/", None, None, "", "FR", False, [collect.AFUP]),
        ]
        collect.tag_afup_meetups(events)

        by_title = {e.title: e for e in events}
        self.assertNotIn("SnowCamp", by_title)
        self.assertIn(collect.AFUP, by_title["SnowCamp 2027"].sources)

        self.assertNotIn("Mixit", by_title)
        self.assertIn(collect.AFUP, by_title["MiXit"].sources)
        self.assertIn("https://mixitconf.org/", by_title["MiXit"].extra_urls)

        self.assertIn(collect.AFUP, by_title["Coding Dojo"].sources)
        self.assertIn("Human Talks", by_title)

    def test_deduplicate_merges_metro_cities_years_overlapping_dates_and_promotes_official_url(self):
        raw = [
            collect.Event(
                "DevFest Paris 2026",
                "https://dev.events/conferences/dev-fest-paris-2026-qko0tfdl",
                "2026-11-27",
                "2026-11-27",
                "Nanterre",
                "FR",
                False,
                ["dev.events"],
            ),
            collect.Event(
                "DevFest Paris 2026",
                "https://devfest.gdgparis.fr/",
                "2026-11-27",
                "2026-11-27",
                "Paris",
                "FR",
                False,
                ["developers.events"],
            ),
            collect.Event(
                "DevFest Paris 2026 [External Ticket]",
                "https://www.meetup.com/fr-FR/gdg-paris/events/316006107/",
                "2026-11-27",
                "2026-11-27",
                "Nanterre",
                "FR",
                False,
                [collect.AFUP],
            ),
            collect.Event(
                "apidays Paris",
                "https://dev.events/conferences/apidays-paris",
                "2026-11-30",
                "2026-12-03",
                "Paris",
                "FR",
                False,
                ["dev.events"],
            ),
            collect.Event(
                "Apidays Paris",
                "https://www.apidays.global/paris",
                "2026-12-01",
                "2026-12-03",
                "Paris",
                "FR",
                False,
                ["developers.events"],
            ),
            collect.Event(
                "Devoxx France",
                "https://dev.events/conferences/devoxx-france",
                "2027-04-07",
                "2027-04-09",
                "Paris",
                "FR",
                False,
                ["dev.events"],
            ),
            collect.Event(
                "Devoxx France 2027",
                "https://www.devoxx.fr/",
                "2027-04-07",
                "2027-04-09",
                "Paris",
                "FR",
                False,
                ["developers.events"],
            ),
        ]

        deduped = collect.deduplicate(raw)
        self.assertEqual(len(deduped), 3)

        devfest = deduped[0]
        self.assertEqual(devfest.url, "https://devfest.gdgparis.fr/")
        self.assertEqual(devfest.title, "DevFest Paris 2026")
        self.assertEqual(devfest.sources, [collect.AFUP, "dev.events", "developers.events"])

        apidays = deduped[1]
        self.assertEqual(apidays.url, "https://www.apidays.global/paris")
        self.assertEqual(apidays.start, "2026-11-30")
        self.assertEqual(apidays.end, "2026-12-03")

        devoxx = deduped[2]
        self.assertEqual(devoxx.url, "https://www.devoxx.fr/")
        self.assertEqual(devoxx.title, "Devoxx France 2027")

    def test_infer_afup_location_distinguishes_local_and_national_communities(self):
        self.assertEqual(collect.infer_afup_location("DevLille", "https://devlille.fr/", ["DevLille"]), ("Lille", "FR"))
        body = BeautifulSoup("<html><body><footer>Association loi 1901 basée à Rennes</footer></body></html>", "lxml")
        self.assertEqual(collect.infer_afup_location("BreizhCamp", "https://www.breizhcamp.org/", ["BreizhCamp"], body), ("Rennes", "FR"))

        multi_city = BeautifulSoup("<html><body><footer>Antennes à Paris, Lyon, Nantes et Bordeaux</footer></body></html>", "lxml")
        self.assertEqual(collect.infer_afup_location("Human Talks", "https://humantalks.com/", ["Human Talks"], multi_city), ("", ""))
        self.assertEqual(collect.infer_afup_location("Drupal France", "https://www.drupal.fr/", ["Drupal France"], multi_city), ("", "FR"))
        self.assertEqual(collect.infer_afup_location("PHP Morocco", "https://phpmorocco.ma/", ["PHP Morocco"]), ("", "MA"))

    def test_geocoder_uses_cache_and_exports_rfc7946_geojson(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if "data.geopf.fr" in str(request.url):
                return httpx.Response(
                    200,
                    json={"features": [{"geometry": {"coordinates": [2.3522, 48.8566]}, "properties": {"score": 0.95}}]},
                )
            raise AssertionError(f"Unexpected network call: {request.url}")

        with closing(sqlite3.connect(":memory:")) as db, httpx.Client(transport=httpx.MockTransport(handler)) as client:
            geocoder = collect.Geocoder(db)
            coords = geocoder.coordinates(client, "Paris", "FR")
            self.assertEqual(coords, (48.8566, 2.3522))
            # Second call hits SQLite cache without network
            cached = geocoder.coordinates(None, "Paris", "FR")
            self.assertEqual(cached, (48.8566, 2.3522))

            with tempfile.TemporaryDirectory() as tmpdir:
                out = Path(tmpdir) / "events.geojson"
                events = [
                    collect.Event("Paris Web", "https://www.paris-web.fr/", "2027-10-01", "2027-10-02", "Paris", "FR", False, [collect.AFUP]),
                    collect.Event("Conf En Ligne", "https://example.fr/live", "2027-10-05", "2027-10-05", "En ligne", "", True, ["luma"]),
                ]
                with patch.object(collect, "Geocoder", return_value=geocoder):
                    collect.export(client, events, geocoder, out)
                payload = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(payload["type"], "FeatureCollection")
                self.assertEqual(payload["metadata"]["total"], 2)
                # RFC 7946: [longitude, latitude]
                self.assertEqual(payload["features"][0]["geometry"]["coordinates"], [2.3522, 48.8566])
                self.assertIsNone(payload["features"][1]["geometry"])

    def test_alafrench_source_and_tagging(self):
        home_html = """
        <html lang="fr"><body>
          <div aria-hidden="true">01/01/2099 NOISE</div>
          <h1>À\xa0LA FRENCH CONFÉRENCE</h1>
          <p>CONF · 03.12.2099 · PARIS</p>
          <a href="https://portal.joinfost.io/event/fost-2099/123/a-la-french-conf-paris-2099">[ CHOISIR CE TICKET ]</a>
          <a href="https://portal.joinfost.io/event/fost-2099/123/addons">Options</a>
        </body></html>
        """
        portal_html = """
        <html lang="fr"><head><title>A la French Conf Paris 2099</title></head><body>
          <h1>A la French Conf Paris 2099</h1>
          <p>3 décembre 2099 · CNIT FOREST, 2 Place de la Défense, 92092 Puteaux</p>
        </body></html>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if url == "https://alafrench.org/":
                return httpx.Response(200, text=home_html, headers={"content-type": "text/html"})
            if "a-la-french-conf-paris-2099" in url:
                return httpx.Response(200, text=portal_html, headers={"content-type": "text/html"})
            raise AssertionError(f"Unexpected request: {url}")

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            events = list(collect.alafrench(client))
        self.assertEqual(len(events), 1)
        conf = events[0]
        self.assertEqual(conf.title, "À la French Conférence")
        self.assertEqual(conf.url, "https://alafrench.org/")
        self.assertEqual(conf.start, "2099-12-03")
        self.assertEqual(conf.city, "Puteaux")
        self.assertEqual(conf.code, "FR")
        self.assertEqual(conf.sources, ["alafrench"])
        self.assertEqual(len(conf.extra_urls), 1)

        sample = [
            collect.Event("Apéro Live À la French Lyon", "https://luma.com/abc", "2099-10-10", "2099-10-10", "Lyon", "FR", False, ["luma"]),
            collect.Event("Bienvenue à la French Tech Bordeaux", "https://meetup.com/ftbx/events/1", "2099-10-11", "2099-10-11", "Bordeaux", "FR", False, ["meetup"]),
        ]
        collect.tag_alafrench(sample)
        self.assertIn("alafrench", sample[0].sources)
        self.assertNotIn("alafrench", sample[1].sources)

    def test_agendadulibre_agendatech_cfp_outremer_and_topics(self):
        adl_payload = [
            {
                "id": 101,
                "title": "Install Party Linux & Atelier Python",
                "description": "<p>Découverte des logiciels libres et programmation Python.</p>",
                "start_time": "2099-03-15T10:00:00.000Z",
                "end_time": "2099-03-15T18:00:00.000Z",
                "city": "Saint-Denis",
                "region": "La Réunion",
                "url": "https://lug-reunion.example.org/",
                "latitude": -20.8823,
                "longitude": 55.4504,
                "tags": "linux logiciels-libres python",
            },
            {
                "id": 102,
                "title": "Atelier couture solidaire",
                "description": "<p>Atelier créatif</p>",
                "start_time": "2099-03-16T10:00:00.000Z",
                "end_time": "2099-03-16T18:00:00.000Z",
                "city": "Lyon",
                "region": "Auvergne-Rhône-Alpes",
                "tags": "atelier couture",
            },
        ]
        at_index = '<html><body><a href="/events/cyber-conf-2099">Voir</a></body></html>'
        at_detail = """
        <html><head><script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Event","name":"Cyber Conf Reims 2099",
         "description":"Conférence cybersécurité et cloud souverain.",
         "startDate":"2099-04-10","endDate":"2099-04-11",
         "location":{"@type":"Place","address":{"addressLocality":"Reims","addressCountry":"FR"}},
         "organizer":{"@type":"Organization","name":"CyberReims","url":"https://cyberreims.example.fr/"}}
        </script></head></html>
        """
        cfps_payload = [
            {
                "link": "https://conference-hall.io/cyber-reims-2099",
                "untilDate": 4079558400000,  # 2099-04-02
                "conf": {
                    "name": "Cyber Conf Reims 2099",
                    "date": [4080249600000],
                    "hyperlink": "https://cyberreims.example.fr/",
                },
            }
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if url == "https://www.agendadulibre.org/events.json":
                return httpx.Response(200, json=adl_payload)
            if url == "https://www.agenda-tech.com/agenda":
                return httpx.Response(200, text=at_index)
            if url == "https://www.agenda-tech.com/events/cyber-conf-2099":
                return httpx.Response(200, text=at_detail)
            if url == "https://developers.events/all-cfps.json":
                return httpx.Response(200, json=cfps_payload)
            raise AssertionError(f"Unexpected request: {url}")

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            adl_events = list(collect.agendadulibre(client))
            self.assertEqual(len(adl_events), 1)
            self.assertEqual(adl_events[0].code, "RE")
            self.assertEqual(adl_events[0].coords, (-20.8823, 55.4504))
            self.assertIn("oss", adl_events[0].topics)
            self.assertIn("dev", adl_events[0].topics)

            at_events = list(collect.agendatech(client))
            self.assertEqual(len(at_events), 1)
            self.assertEqual(at_events[0].city, "Reims")
            self.assertIn("cyber", at_events[0].topics)
            collect.enrich_cfps(client, at_events)
            self.assertEqual(at_events[0].cfp_url, "https://conference-hall.io/cyber-reims-2099")
            self.assertIsNotNone(at_events[0].cfp_end)

    def test_precision_hierarchy_ban_guards_obfuscated_luma_and_enrichment(self):
        future = "2099-09-18"
        # 1. Meetup duplicated city/country suffix cleaning + venue extraction
        meetup_ev = collect.parse_schema(
            {
                "@type": "Event",
                "name": "Meetup Airflow & Data",
                "description": "Soirée technique autour d'Airflow et Python.",
                "startDate": future,
                "url": "https://www.meetup.com/airflow-paris/events/1/",
                "location": {
                    "@type": "Place",
                    "name": "Datadog",
                    "address": {
                        "@type": "PostalAddress",
                        "streetAddress": "21 Rue de Châteaudun, 75009 Paris, France, Paris",
                        "addressLocality": "Paris",
                        "addressCountry": "fr",
                    },
                },
            },
            "https://www.meetup.com/",
            "meetup",
            require_tech=True,
            multilingual_french=True,
        )
        self.assertIsNotNone(meetup_ev)
        self.assertEqual(meetup_ev.venue, "Datadog")
        self.assertEqual(meetup_ev.address, "21 Rue de Châteaudun")
        self.assertEqual(meetup_ev.postal_code, "75009")
        self.assertIsNone(meetup_ev.coords)

        # 2. Luma 'guests-only' obfuscated Place.geo (Place.name == 'Puteaux, France', no streetAddress) is ignored
        obfuscated = collect.parse_schema(
            {
                "@type": "Event",
                "name": "Atelier Agents IA",
                "description": "Rencontre francophone des développeurs d'agents IA.",
                "startDate": future,
                "url": "https://luma.com/private-ai",
                "location": {
                    "@type": "Place",
                    "name": "Puteaux, France",
                    "address": {"@type": "PostalAddress", "addressLocality": "Puteaux", "addressCountry": "FR"},
                    "geo": {"@type": "GeoCoordinates", "latitude": 48.8925961387, "longitude": 2.2360182229},
                },
            },
            "https://luma.com/paris",
            "luma",
            tech_and_french=True,
        )
        self.assertIsNotNone(obfuscated)
        self.assertEqual(obfuscated.venue, "")
        self.assertEqual(obfuscated.address, "")
        self.assertIsNone(obfuscated.coords)

        # 3. Deduplication upgrades city-only event with exact/street donor
        city_only = collect.Event(
            "Tech.Rocks Summit 2099", "https://events.tech.rocks/e/2099", future, future, "Paris", "FR", False, ["developers.events"]
        )
        street_donor = collect.Event(
            "Tech.Rocks Summit",
            "https://www.agenda-tech.com/events/tech-rocks-2099",
            future,
            future,
            "Paris",
            "FR",
            False,
            ["agenda-tech.com"],
            venue="Théâtre de Paris",
            address="15 Rue Blanche",
            postal_code="75009",
        )
        merged = collect.deduplicate([city_only, street_donor])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].url, "https://events.tech.rocks/e/2099")
        self.assertEqual(merged[0].venue, "Théâtre de Paris")
        self.assertEqual(merged[0].address, "15 Rue Blanche")
        self.assertEqual(merged[0].postal_code, "75009")

        # 4. enrich_locations ignores legal footer address and extracts body/JSON-LD event address
        conf_ev = collect.Event(
            "Conf Cloud Rennes 2099", "https://cloudrennes.example.fr/", future, future, "Rennes", "FR", False, ["developers.events"]
        )
        conf_html = """
        <html lang="fr"><body>
          <main><p>Rendez-vous au 14 Rue Saint-hélier, 35000 Rennes pour deux jours de conférences.</p></main>
          <footer>Siège social : Association Loi 1901, 99 Rue de Rivoli, 75001 Paris — SIRET 123456789</footer>
        </body></html>
        """

        # 5. Geocoder.locate: exact > BAN address (rejecting wrong city & bare venue) > Nominatim BE > city centroid
        ban_calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if url == "https://cloudrennes.example.fr/":
                return httpx.Response(200, text=conf_html, headers={"content-type": "text/html"})
            if "data.geopf.fr" in url:
                q = request.url.params.get("q", "")
                kind = request.url.params.get("type", "")
                ban_calls.append((q, kind))
                if kind == "municipality":
                    return httpx.Response(
                        200,
                        json={"features": [{"geometry": {"coordinates": [-1.6778, 48.1173]}, "properties": {"score": 0.94}}]},
                    )
                if "21 Rue de Châteaudun" in q:
                    return httpx.Response(
                        200,
                        json={
                            "features": [{
                                "geometry": {"coordinates": [2.33841, 48.87632]},
                                "properties": {"score": 0.96, "type": "housenumber", "city": "Paris", "postcode": "75009"},
                            }]
                        },
                    )
                if "Rue Homonyme" in q:
                    # Wrong city returned by BAN (Marseille for a Rennes event) -> must be rejected!
                    return httpx.Response(
                        200,
                        json={
                            "features": [{
                                "geometry": {"coordinates": [5.3698, 43.2965]},
                                "properties": {"score": 0.88, "type": "street", "city": "Marseille", "postcode": "13001"},
                            }]
                        },
                    )
                return httpx.Response(200, json={"features": []})
            if "nominatim.openstreetmap.org" in url:
                return httpx.Response(
                    200,
                    json=[{"lat": "50.8467", "lon": "4.3525", "addresstype": "building"}],
                )
            raise AssertionError(f"Unexpected request: {url}")

        with closing(sqlite3.connect(":memory:")) as db, httpx.Client(transport=httpx.MockTransport(handler)) as client:
            collect.enrich_locations(client, [conf_ev])
            self.assertEqual(conf_ev.address, "14 Rue Saint-hélier")
            self.assertEqual(conf_ev.postal_code, "35000")

            geocoder = collect.Geocoder(db)
            geocoder.last_request = None

            # Tier 1: exact upstream coords (0 network calls)
            exact_ev = collect.Event(
                "Exact Conf", "https://example.fr", future, future, "Paris", "FR", coords=(48.87497, 2.29265), precision="exact"
            )
            self.assertEqual(geocoder.locate(None, exact_ev), ((48.87497, 2.29265), "exact"))

            # Bare venue WITHOUT street address must NEVER trigger BAN street geocoding
            bare_venue_ev = collect.Event(
                "Grand Salon", "https://example.fr/2", future, future, "Rennes", "FR", venue="Couvent des Jacobins"
            )
            coords_bare, prec_bare = geocoder.locate(client, bare_venue_ev)
            self.assertEqual(prec_bare, "city")
            self.assertEqual(coords_bare, (48.1173, -1.6778))
            self.assertTrue(all(kind == "municipality" for _, kind in ban_calls))

            # Tier 2: valid BAN street address
            coords_dd, prec_dd = geocoder.locate(client, meetup_ev)
            self.assertEqual(prec_dd, "address")
            self.assertEqual(coords_dd, (48.87632, 2.33841))

            # Wrong-city BAN match falls back cleanly to Tier 3 ('city')
            wrong_city_ev = collect.Event(
                "Rennes Meetup", "https://example.fr/3", future, future, "Rennes", "FR", address="10 Rue Homonyme"
            )
            coords_wc, prec_wc = geocoder.locate(client, wrong_city_ev)
            self.assertEqual(prec_wc, "city")
            self.assertEqual(coords_wc, (48.1173, -1.6778))

            # Foreign street address (BE) via Nominatim
            be_ev = collect.Event(
                "Brussels Rust", "https://example.be", future, future, "Bruxelles", "BE", address="12 Rue de la Loi", postal_code="1000"
            )
            coords_be, prec_be = geocoder.locate(client, be_ev)
            self.assertEqual(prec_be, "address")
            self.assertEqual(coords_be, (50.8467, 4.3525))


if __name__ == "__main__":
    unittest.main()
