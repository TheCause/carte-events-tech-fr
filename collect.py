#!/usr/bin/env python3
"""Collecte les événements tech francophones et exporte un GeoJSON RFC 7946."""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import re
import sqlite3
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from langdetect import DetectorFactory, LangDetectException, detect
from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "public/events.geojson"
AFUP = "afup_lettre_ouverte"
ALAFRENCH = "alafrench"
TODAY = dt.datetime.now(dt.timezone.utc).date().isoformat()
DetectorFactory.seed = 0

COUNTRIES = {
    "FR": (
        "France",
        "Paris|Lyon|Nantes|Bordeaux|Toulouse|Lille|Rennes|Montpellier|Grenoble|Strasbourg|"
        "Marseille|Aix-en-Provence|Clermont-Ferrand|Tours|Caen|Brest|Nice|Valbonne|Rouen|"
        "Dijon|Metz|Nancy|Pau|Poitiers|Angers|Orléans|Annecy|Avignon|Reims|Limoges|Niort|"
        "La Rochelle|Vannes|Lorient|Quimper|Saint-Étienne|Chambéry|Valence|Besançon|Mulhouse|"
        "Amiens|Le Mans|Le Havre|Nîmes|Perpignan|Toulon|Bayonne|Biarritz|Bidart|Laval|Blois|"
        "Bourges|Troyes|Arras|Valenciennes|Roubaix|Villeneuve-d'Ascq|Marcq-en-Barœul|Villeurbanne|"
        "Nanterre|Puteaux|Courbevoie|Villejuif|Saint-Ouen|Issy-les-Moulineaux|Boulogne-Billancourt|"
        "Saint-Denis|Montreuil|Levallois-Perret|Massy|Palaiseau|Châtillon|Balma|Labège|Blagnac|"
        "Mérignac|Pessac|Talence|Échirolles|Meylan|Saint-Herblain|Rezé|Cesson-Sévigné",
    ),
    "GP": ("Guadeloupe", "Pointe-à-Pitre|Baie-Mahault|Les Abymes|Basse-Terre"),
    "MQ": ("Martinique", "Fort-de-France|Le Lamentin|Schoelcher"),
    "GF": ("Guyane", "Cayenne|Kourou"),
    "RE": ("La Réunion", "Saint-Denis de La Réunion|Saint-Pierre de La Réunion|Saint-Paul de La Réunion|Le Tampon"),
    "YT": ("Mayotte", "Mamoudzou"),
    "NC": ("Nouvelle-Calédonie", "Nouméa"),
    "PF": ("Polynésie française", "Papeete"),
    "BE": ("Belgique", "Bruxelles|Liège|Namur|Louvain-la-Neuve|Mons|Charleroi"),
    "CH": ("Suisse", "Genève|Lausanne|Neuchâtel|Fribourg|Sion|Yverdon-les-Bains"),
    "LU": ("Luxembourg", "Luxembourg|Esch-sur-Alzette|Mondorf-les-Bains"),
    "CA": ("Canada", "Montréal|Québec|Sherbrooke|Gatineau|Trois-Rivières"),
    "SN": ("Sénégal", "Dakar"),
    "CI": ("Côte d’Ivoire", "Abidjan|Yamoussoukro"),
    "MA": ("Maroc", "Casablanca|Rabat|Marrakech|Tanger|Fès|Kénitra|El Jadida|Agadir"),
    "TN": ("Tunisie", "Tunis|Sfax|Sousse"),
    "CM": ("Cameroun", "Yaoundé|Douala"),
    "MG": ("Madagascar", "Antananarivo|Antsirabe"),
}

TECH = re.compile(
    r"\b(?:dev|tech|code|coding|software|logiciel\w*|informatique|programmation|num[eé]rique|"
    r"ia|ai|llm|rag|ml|agent\w*|data|cloud|devops|linux|open[ -]?source|rust|python|php|"
    r"symfony|laravel|drupal|wordpress|prestashop|magento|sylius|odoo|javascript|typescript|"
    r"react|vue|svelte|angular|node|java|kotlin|golang|swift|ios|android|flutter|mobile|"
    r"cyber\w*|infosec|s[eé]curit[eé]|pentest|hacking|agile|scrum|craft\w*|api|kubernetes|"
    r"docker|proxmox|serverless|aws|azure|gcp|snowflake|dbt|airflow|web|ux|ui|a11y|accessibilit[eé]|"
    r"produit|product|qa|test\w*|hackathon|afup|devfest|gdg|jug|mug|postgres\w*|mysql|sql|"
    r"iot|embarqu[eé]|embedded|[eé]lectronique|electronics|hardware|xr|vr|dsi|cto|ciso)\b",
    re.I,
)

ADL_TECH = re.compile(
    r"\b(?:conf[eé]rence\w*|salon|forum|jdll|rpll|alposs|capitole[- ]du[- ]libre|"
    r"hackathon|sprint|coding|programmation|python|rust|php|java|javascript|typescript|"
    r"git|docker|kubernetes|proxmox|nixos|bsd|openbsd|freebsd|postgresql|mysql|sql|"
    r"ia|llm|cyber\w*|cryptoparty|openstreetmap|mapathon|auto[- ]?h[eé]berg\w*|yunohost|"
    r"kernel|embarqu[eé]|arduino|raspberry|godot)\b",
    re.I,
)
ADL_EXCLUDE = re.compile(
    r"\b(?:permanence\w*|adieu[- ]windows|repair[- ]?caf[eé]|reconditionnement|"
    r"libre[- ][aà][- ]vous|[eé]mission[- ]radio|initiation|d[eé]butant\w*|seniors?|"
    r"entraide|accompagnement|couture|tricot|jardin\w*|cuisine|d[eé]mailnagement)\b",
    re.I,
)

TOPIC_RULES = (
    ("ia", re.compile(r"\b(?:ia|ai|genai|gen[- ]ai|llm\w*|rag|agent\w*|machine[- ]learning|deep[- ]learning|mistral|claude|openai|openllm|inf[eé]rence)\b", re.I)),
    ("cyber", re.compile(r"\b(?:cyber\w*|s[eé]curit[eé]|security|infosec|pentest\w*|hacking|ctf|sstic|cesin|post[- ]quantique|r[eé]silience|zero[- ]trust)\b", re.I)),
    ("cloud", re.compile(r"\b(?:cloud|devops|kubernetes|k8s|kcd|docker|serverless|aws|azure|gcp|ovh\w*|proxmox|sre|platform[- ]engineering|observability|finops|infra\w*)\b", re.I)),
    ("data", re.compile(r"\b(?:data|sql|postgres\w*|mysql|mongodb|clickhouse|snowflake|dbt|airflow|analytics|big[- ]data|semweb|graphe\w*)\b", re.I)),
    ("oss", re.compile(r"\b(?:open[- ]?source|logiciels?[- ]libres?|foss\w*|fosdem|alposs|rpll|linux|gnu|debian|ubuntu|openstreetmap|osm|wikimedia|drupal|wordpress|typo3|ow2\w*|commons)\b", re.I)),
    ("greentech", re.compile(r"\b(?:green[- ]?io|green[- ]?it|greentech|sobri[eé]t[eé]|[eé]co[- ]?conception|num[eé]rique[- ]responsable|climat|sustainab\w*)\b", re.I)),
    ("produit", re.compile(r"\b(?:agile|scrum|produit|product|ux|ui|design\w*|a11y|accessibilit[eé]|dsi|cto|leaddev)\b", re.I)),
    ("dev", re.compile(r"\b(?:dev\w*|code\w*|coding|software|craft\w*|programmation|python|php|symfony|laravel|rust|java|kotlin|javascript|typescript|react|vue|angular|swift|ios|android|flutter|mobile|api\w*|qa|test\w*|jug|gdg|afup|afpy|confoo)\b", re.I)),
)


def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c)).strip()


CITIES = {norm(city): (city, code) for code, (_, names) in COUNTRIES.items() for city in names.split("|")}
CITY_ALIASES = {
    "brussels": CITIES["bruxelles"],
    "geneva": CITIES["geneve"],
    "sophia antipolis": CITIES["valbonne"],
    "sophia-antipolis": CITIES["valbonne"],
    "la defense": CITIES["puteaux"],
    "paris la defense": CITIES["puteaux"],
    "loire valley": CITIES["blois"],
}
CITIES.update(CITY_ALIASES)

METRO_AREAS = {
    "nanterre": "paris", "chatillon": "paris", "issy-les-moulineaux": "paris",
    "boulogne-billancourt": "paris", "saint-denis": "paris", "montreuil": "paris",
    "courbevoie": "paris", "puteaux": "paris", "levallois-perret": "paris",
    "villejuif": "paris", "saint-ouen": "paris", "massy": "paris", "palaiseau": "paris",
    "villeurbanne": "lyon",
    "roubaix": "lille", "villeneuve-d'ascq": "lille", "marcq-en-baroeul": "lille",
    "balma": "toulouse", "labege": "toulouse", "blagnac": "toulouse",
    "merignac": "bordeaux", "pessac": "bordeaux", "talence": "bordeaux",
    "echirolles": "grenoble", "meylan": "grenoble", "saint-martin-d'heres": "grenoble",
    "saint-herblain": "nantes", "reze": "nantes",
    "cesson-sevigne": "rennes",
    "valbonne": "nice",
}

CITY_PATTERN = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(CITIES, key=len, reverse=True))) + r")(?!\w)")
POSTAL_CITY_PATTERN = re.compile(r"\b\d{5}\s+(" + "|".join(map(re.escape, sorted(CITIES, key=len, reverse=True))) + r")(?!\w)")
ALL_CITY_FORMS = sorted({*CITIES.keys(), *(city.lower() for city, _ in CITIES.values())}, key=len, reverse=True)
STREET_POSTAL_RE = re.compile(
    r"\b(\d{1,4}(?:\s*(?:bis|ter))?[\s,]+(?:rue|avenue|av\.|boulevard|bd\.|place|all[eé]e|quai|cours|"
    r"esplanade|parvis|chemin|route|passage|voie|mail|impasse)\s+[^\n,;|<>]{2,60}?)[,\s—–-]+"
    r"((?:0[1-9]|[1-8]\d|9[0-5]|97[1-6])\d{3})\s+("
    + "|".join(map(re.escape, ALL_CITY_FORMS))
    + r")(?!\w)",
    re.I,
)
POSTAL_EXTRACT_RE = re.compile(
    r"\b((?:0[1-9]|[1-8]\d|9[0-5]|97[1-6]|98[6-8])\d{3}|[A-Za-z]\d[A-Za-z]\s?\d[A-Za-z]\d|\d{4})\b"
)
LEGAL_NOISE_RE = re.compile(
    r"\b(?:si[eè]ge\s+social|siret|siren|mentions?\s+l[eé]gales?|h[eé]berg\w+|association\s+loi)\b",
    re.I,
)
COUNTRY_CODES = {norm(name): code for code, (name, _) in COUNTRIES.items()}
COUNTRY_CODES.update({norm(code): code for code in COUNTRIES})
COUNTRY_CODES.update({
    "cote d'ivoire": "CI", "ivory coast": "CI", "belgium": "BE", "switzerland": "CH",
    "morocco": "MA", "tunisia": "TN", "senegal": "SN", "cameroon": "CM",
    "reunion": "RE", "ile de la reunion": "RE", "new caledonia": "NC", "french polynesia": "PF", "french guiana": "GF",
})
TLD_COUNTRIES = {
    "fr": "FR", "re": "RE", "gp": "GP", "mq": "MQ", "gf": "GF", "yt": "YT", "nc": "NC", "pf": "PF",
    "be": "BE", "ch": "CH", "lu": "LU", "ca": "CA", "sn": "SN", "ci": "CI", "ma": "MA", "tn": "TN", "cm": "CM", "mg": "MG",
}
ONLINE = {"online", "en ligne", "virtual", "remote", "distanciel"}
VENUE_IGNORE = ONLINE | {
    "tba", "tbd", "a definir", "a venir", "a confirmer",
    "lieu a confirmer", "lieu a definir", "lieu non communique", "online event",
}
ONLINE_TITLE = re.compile(r"(?:\[\s*(?:visio|en ligne|online|distanciel|remote|webinaire|webinar)\s*\]|\b(?:en ligne|en visio|visio|webinaire)\b)", re.I)
NON_EVENT_RE = re.compile(r"\b(?:adh[eé]sion\w*|cotisation\w*|boutique)\b", re.I)
MAX_EVENT_DAYS = 14
AGENDA = re.compile(r"\b(?:agenda|calendrier|calendar|event(?:s)?|evenement(?:s)?|meetup(?:s)?|conference(?:s)?|prochain(?:e|es|s)?)\b")
NATIONAL_HINT = re.compile(r"\b(?:france|francophone|francophonie|national\w*)\b", re.I)

AGGREGATOR_HOSTS = {"dev.events", "developers.events", "agenda-tech.com"}
SHARED_HOSTS = AGGREGATOR_HOSTS | {
    "meetup.com", "luma.com", "lu.ma", "eventbrite.fr", "eventbrite.com", "billetweb.fr",
    "helloasso.com", "gdg.community.dev", "sessionize.com", "pretalx.com", "kommunity.com",
    "mobilizon.fr", "joinfost.io", "agendadulibre.org",
}

ALAFRENCH_RE = re.compile(r"\b(?:a[- ]la[- ]french(?!\s*(?:tech|touch|guinguette))|alafrench)\b")
MONTH_NUMBERS = {
    "janvier": 1, "january": 1, "jan": 1, "janv": 1,
    "fevrier": 2, "february": 2, "feb": 2, "fev": 2, "fevr": 2,
    "mars": 3, "march": 3, "mar": 3,
    "avril": 4, "april": 4, "apr": 4, "avr": 4,
    "mai": 5, "may": 5,
    "juin": 6, "june": 6, "jun": 6,
    "juillet": 7, "july": 7, "jul": 7, "juil": 7,
    "aout": 8, "august": 8, "aug": 8,
    "septembre": 9, "september": 9, "sep": 9, "sept": 9,
    "octobre": 10, "october": 10, "oct": 10,
    "novembre": 11, "november": 11, "nov": 11,
    "decembre": 12, "december": 12, "dec": 12,
}
HUMAN_MONTH_RE = re.compile(
    r"\b(\d{1,2})(?:\s*(?:-|–|—|au|to)\s*(\d{1,2}))?\s+("
    + "|".join(sorted(MONTH_NUMBERS, key=len, reverse=True))
    + r")\.?\s+(20\d{2})\b"
)
HUMAN_NUMERIC_DATE_RE = re.compile(r"\b(\d{2})[./](\d{2})[./](20\d{2})\b")
EVENT_PLATFORM_RE = re.compile(
    r"^https?://(?:portal\.joinfost\.io/event/|luma\.com/|lu\.ma/|(?:www\.)?meetup\.com/[^/]+/events/|"
    r"(?:www\.)?billetweb\.fr/|(?:www\.)?eventbrite\.[a-z.]+/)",
    re.I,
)


@dataclass
class Event:
    title: str
    url: str
    start: str | None
    end: str | None
    city: str
    code: str
    online: bool = False
    sources: list[str] = field(default_factory=list)
    extra_urls: list[str] = field(default_factory=list)
    cfp_url: str = ""
    cfp_end: str | None = None
    coords: tuple[float, float] | None = None
    topics: list[str] = field(default_factory=list)
    venue: str = ""
    address: str = ""
    postal_code: str = ""
    precision: str = ""


def string(value):
    return value.strip() if isinstance(value, str) else ""


def infer_topics(text):
    matched = [slug for slug, pattern in TOPIC_RULES if pattern.search(text)]
    return matched[:3]


def french(text, language=""):
    if language:
        return language.lower().replace("_", "-").split("-")[0] in {"fr", "fra", "fre", "french", "français"}
    cleaned = re.sub(r"https?://\S+", "", BeautifulSoup(text, "lxml").get_text(" ", strip=True))
    try:
        return len(cleaned) >= 12 and detect(cleaned) == "fr"
    except LangDetectException:
        return False


def url_for(value, base):
    try:
        url = urljoin(base, string(value))
        parsed = urlsplit(url)
        if parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.username and not parsed.password:
            return parsed._replace(fragment="").geturl()
    except ValueError:
        pass
    return ""


def host_of(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def dedicated_host(url):
    host = host_of(url)
    if not host or any(host == domain or host.endswith("." + domain) for domain in SHARED_HOSTS):
        return ""
    return host


def root_domain(host):
    parts = host.split(".")
    if len(parts) >= 2 and parts[-2] not in {"co", "com", "org", "asso", "gouv"}:
        return ".".join(parts[-2:])
    return host


def url_rank(url):
    host = host_of(url)
    if not host:
        return 0
    if any(host == domain or host.endswith("." + domain) for domain in AGGREGATOR_HOSTS):
        return 1
    if any(host == domain or host.endswith("." + domain) for domain in SHARED_HOSTS):
        return 2
    return 3


def metro_city(city, code=""):
    normalized = norm(city)
    if not normalized:
        return ""
    canonical_norm = norm(CITIES.get(normalized, (city, code))[0])
    return METRO_AREAS.get(canonical_norm, METRO_AREAS.get(normalized, canonical_norm))


def clean_title(title, strip_parens=False):
    cleaned = re.sub(r"\[[^\]]*\]", " ", title)
    if strip_parens:
        cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    cleaned = re.sub(r"(?<!\w)(?:19|20)\d{2}(?!\w)|'\d{2}(?!\w)", " ", cleaned)
    cleaned = re.sub(r"[^\w\s]", " ", norm(cleaned))
    return re.sub(r"\s+", " ", cleaned).strip()


def strip_city_tokens(cleaned_title, city):
    if not city:
        return cleaned_title
    tokens = {norm(city), metro_city(city)}
    for alias, (canonical, _) in CITY_ALIASES.items():
        if norm(canonical) in tokens:
            tokens.add(alias)
    pattern = r"\b(?:" + "|".join(map(re.escape, sorted(filter(None, tokens), key=len, reverse=True))) + r")\b"
    stripped = re.sub(r"\s+", " ", re.sub(pattern, " ", cleaned_title)).strip()
    return stripped if len(stripped) >= 5 else cleaned_title


def clean_afup_label(link):
    clone = BeautifulSoup(str(link), "lxml")
    for badge in clone.select(".sig__badge, .sig__new, .badge, sup"):
        if norm(badge.get_text(" ", strip=True)) in {"new", "nouveau"}:
            badge.decompose()
    raw = clone.get_text(" ", strip=True)
    return re.sub(r"^(?:new|nouveau)\s+", "", raw).strip()


def date(value):
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc).date().isoformat()
        return dt.date.fromisoformat(string(value)[:10]).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def parse_human_dates(text):
    normalized = norm(text)
    for match in HUMAN_MONTH_RE.finditer(normalized):
        day1, day2, month_name, year = match.groups()
        month = MONTH_NUMBERS[month_name]
        try:
            start = dt.date(int(year), month, int(day1)).isoformat()
            end = dt.date(int(year), month, int(day2 or day1)).isoformat()
            if start <= end and end >= TODAY:
                return start, end
        except ValueError:
            continue
    for match in HUMAN_NUMERIC_DATE_RE.finditer(normalized):
        day, month, year = match.groups()
        try:
            iso = dt.date(int(year), int(month), int(day)).isoformat()
            if iso >= TODAY:
                return iso, iso
        except ValueError:
            continue
    return None, None


def _visible_text(soup):
    clone = BeautifulSoup(str(soup), "lxml")
    for hidden in clone.select("[aria-hidden='true'], script, style"):
        hidden.decompose()
    return clone.get_text(" ", strip=True)


def nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from nodes(child)


def scripts(soup, **attrs):
    for tag in soup.find_all("script", attrs=attrs):
        try:
            yield json.loads(tag.get_text())
        except ValueError:
            continue


def types(node):
    value = node.get("@type", [])
    return {string(item).rsplit("/", 1)[-1] for item in (value if isinstance(value, list) else [value])}


def schema_events(soup):
    for payload in scripts(soup, type="application/ld+json"):
        for node in nodes(payload):
            if any(name.endswith("Event") for name in types(node)) and node.get("name"):
                yield node


def in_scope(city, code, text, online=False, language=""):
    if online:
        return french(text, language)
    return code in COUNTRIES and (code not in {"BE", "CH", "CA"} or CITIES.get(norm(city), ("", ""))[1] == code or french(text, language))


def _valid_coords(lat, lon):
    try:
        lat_f, lon_f = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
        return None
    if not (-90 <= lat_f <= 90 and -180 <= lon_f <= 180):
        return None
    if abs(lat_f) < 1e-4 and abs(lon_f) < 1e-4:
        return None
    return lat_f, lon_f


def _clean_venue(venue, city=""):
    cleaned = re.sub(r"\s+", " ", string(venue)).strip(" ,;-–—|")
    if not cleaned:
        return ""
    v_norm = norm(cleaned)
    if v_norm in VENUE_IGNORE or v_norm in COUNTRY_CODES:
        return ""
    city_norm = norm(city)
    canonical_norm = norm(CITIES.get(city_norm, (city, ""))[0]) if city_norm else ""
    city_norms = {c for c in (city_norm, canonical_norm) if c}
    for alias, (canonical, _) in CITY_ALIASES.items():
        if norm(canonical) in city_norms:
            city_norms.add(alias)
    if v_norm in city_norms:
        return ""
    raw_parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    while len(raw_parts) > 1 and (norm(raw_parts[-1]) in COUNTRY_CODES or norm(raw_parts[-1]) in city_norms):
        raw_parts.pop()
    cleaned = ", ".join(raw_parts).strip(" ,;-–—|")
    if not cleaned or norm(cleaned) in city_norms or norm(cleaned) in COUNTRY_CODES or len(cleaned) < 2:
        return ""
    return cleaned


STREET_SEGMENT_RE = re.compile(
    r"^(?:\d{1,5}\s*(?:bis|ter|[a-z])?\b\s*(?:rue|avenue|av\.?|boulevard|bd\.?|place|all[eé]e|quai|cours|"
    r"esplanade|parvis|chemin|route|passage|voie|mail|impasse|street|st\.?|road|rd\.?|blvd\.?)\b|"
    r"(?:rue|avenue|av\.?|boulevard|bd\.?|place|all[eé]e|quai|cours|esplanade|parvis|chemin|route|passage|voie|mail|impasse)\s+\S+)",
    re.I,
)
FLOOR_NOISE_RE = re.compile(r"^(?:suite|bureau|apt|étage|etage|niveau|b[aâ]timent|bat\.?|acc[eè]s)\b", re.I)


def _clean_street(street, city="", postal_code="", venue=""):
    raw = re.sub(r"\s+", " ", string(street)).strip(" ,;-–—|")
    postal = re.sub(r"\s+", " ", string(postal_code)).strip()
    if not raw or norm(raw) in VENUE_IGNORE:
        return "", postal
    raw = re.sub(r"\bRte\b\.?", "Route", raw, flags=re.I)
    raw = re.sub(r"\bBoul\.(?=\s|$)", "Boulevard", raw, flags=re.I)
    if not postal:
        if m := POSTAL_EXTRACT_RE.search(raw):
            postal = m.group(1).upper()
    city_norm = norm(city)
    canonical_norm = norm(CITIES.get(city_norm, (city, ""))[0]) if city_norm else ""
    metro_norm = metro_city(city) if city else ""
    city_tokens = {c for c in (city_norm, canonical_norm, metro_norm) if c}

    def _is_redundant_tail(seg):
        s = norm(seg)
        if not s or (len(s) == 2 and s.isalpha()) or s in COUNTRY_CODES or s in city_tokens or s in {"quebec", "qc", "ile-de-france", "idf"}:
            return True
        if postal and s == norm(postal):
            return True
        if re.fullmatch(r"(?:qc\s+)?[a-z]\d[a-z]\s?\d[a-z]\d", s) or FLOOR_NOISE_RE.search(s):
            return True
        for ct in city_tokens:
            if re.fullmatch(rf"(?:[a-z]{{1,2}}-)?(?:\d{{4,5}}|[a-z]\d[a-z]\s?\d[a-z]\d)\s+{re.escape(ct)}(?:\s+cedex(?:\s*\d+)?)?", s):
                return True
        return False

    parts = [p.strip() for p in raw.split(",") if p.strip()]
    while len(parts) > 1 and _is_redundant_tail(parts[-1]):
        parts.pop()
    if venue and len(parts) > 1 and norm(parts[0]) == norm(venue):
        parts.pop(0)
    cleaned = ", ".join(parts).strip(" ,;-–—|")
    for ct in sorted(city_tokens, key=len, reverse=True):
        cleaned = re.sub(
            rf"[\s,;-]+(?:[A-Za-z]{{1,2}}-)?\d{{4,5}}\s+{re.escape(ct)}(?:\s+cedex(?:\s*\d+)?)?$",
            "",
            cleaned,
            flags=re.I,
        ).strip(" ,;-–—|")
    subparts = [p.strip(" ,;:") for p in re.split(r"\s*(?:,|\s[-–—]\s)\s*", cleaned) if p.strip(" ,;:")]
    if len(subparts) > 1 and not STREET_SEGMENT_RE.search(subparts[0]):
        for sub in subparts[1:]:
            if STREET_SEGMENT_RE.search(sub):
                cleaned = sub
                break
    elif len(subparts) > 1 and STREET_SEGMENT_RE.search(subparts[0]) and FLOOR_NOISE_RE.search(subparts[1]):
        cleaned = subparts[0]
    c_norm = norm(cleaned)
    if (
        len(cleaned) < 3
        or _is_redundant_tail(cleaned)
        or c_norm.isdigit()
        or re.fullmatch(r"\d{4,5}\s+cedex(?:\s*\d+)?", c_norm)
    ):
        return "", postal
    return cleaned, postal


def _normalize_location(event):
    if event.online:
        event.venue = event.address = event.postal_code = event.precision = ""
        event.coords = None
        return event
    event.venue = _clean_venue(event.venue, event.city)
    event.address, event.postal_code = _clean_street(event.address, event.city, event.postal_code, event.venue)
    if event.venue and event.address and norm(event.venue) == norm(event.address):
        event.venue = ""
    if metro_city(event.city, event.code) == "paris":
        hay = f"{norm(event.venue)} {norm(event.address)}"
        if re.search(r"\bcnit\b", hay) or "2 place de la defense" in hay:
            if not event.venue:
                event.venue = "CNIT Forest"
            if not event.address:
                event.address = "2 Place de la Défense"
            if not event.postal_code or event.postal_code.startswith("920"):
                event.postal_code = "92800"
            if norm(event.city) in {"paris", "la defense", "paris la defense", ""}:
                event.city, event.code = "Puteaux", "FR"
    if event.coords and not event.precision:
        event.precision = "exact"
    return event


def parse_schema(node, base, source, city="", code="", *, tech_and_french=False, require_tech=False, multilingual_french=False):
    title = string(node.get("name"))
    description = string(node.get("description"))
    text = f"{title} {description}"
    language = node.get("inLanguage")
    if isinstance(language, dict):
        language = language.get("alternateName") or language.get("name")
    language = string(language)
    mode = string(node.get("eventAttendanceMode"))
    places = node.get("location") or []
    places = places if isinstance(places, list) else [places]
    physical = [p for p in places if isinstance(p, dict) and "VirtualLocation" not in types(p)]
    explicit_online = bool(ONLINE_TITLE.search(title))
    online = (explicit_online or "OnlineEventAttendanceMode" in mode or (
        not physical and any(isinstance(p, dict) and "VirtualLocation" in types(p) for p in places)
    )) and "MixedEventAttendanceMode" not in mode
    raw_venue = next((string(p.get("name")) for p in physical if string(p.get("name"))), "")
    address = next((p["address"] for p in physical if isinstance(p.get("address"), dict)), {})
    address_str = next((string(p["address"]) for p in physical if isinstance(p.get("address"), str) and string(p["address"])), "")
    postal_code = string(address.get("postalCode"))
    raw_street = string(address.get("streetAddress")) or address_str
    raw_locality = string(address.get("addressLocality"))
    if re.fullmatch(r"\d{5}", raw_locality):
        postal_code = postal_code or raw_locality
        raw_locality = (
            "Paris" if raw_locality.startswith("75")
            else "Lyon" if raw_locality.startswith("6900")
            else "Marseille" if raw_locality.startswith("130")
            else ""
        )
    if not raw_locality and address_str:
        pm = POSTAL_CITY_PATTERN.search(norm(address_str)) or CITY_PATTERN.search(norm(address_str))
        if pm:
            raw_locality = CITIES[pm.group(1 if pm.re is POSTAL_CITY_PATTERN else 0)][0]
    raw_locality = raw_locality or city
    country = address.get("addressCountry")
    if isinstance(country, dict):
        country = country.get("identifier") or country.get("name")
    country_str = string(country)
    code = COUNTRY_CODES.get(norm(country_str), code if not country_str else "")
    if postal_code.startswith("974") and norm(raw_locality) == "saint-denis":
        city, inferred_code = "Saint-Denis de La Réunion", "RE"
    else:
        city, inferred_code = CITIES.get(norm(raw_locality), (raw_locality, ""))
    code = code or inferred_code
    start = date(node.get("startDate"))
    end = date(node.get("endDate")) or start
    if not title or not start or end < TODAY or string(node.get("eventStatus")).endswith(("EventCancelled", "EventPostponed")):
        return None
    if (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days > MAX_EVENT_DAYS:
        return None
    if not online and country_str and not code:
        return None
    url = url_for(node.get("url") or node.get("@id"), base) or base
    if NON_EVENT_RE.search(f"{title} {url}"):
        return None
    if require_tech and not TECH.search(f"{text} {url}"):
        return None
    if tech_and_french and not (TECH.search(text) and french(text, language)):
        return None
    if multilingual_french and (online or code in {"BE", "CH", "CA"}) and not french(text, "" if online else language):
        return None
    if source != AFUP and not in_scope(city, code, text, online, "" if online and source == "meetup" else language):
        return None
    raw_coords = None
    if not online:
        for p in physical:
            geo = p.get("geo")
            if isinstance(geo, dict):
                raw_coords = _valid_coords(geo.get("latitude", geo.get("lat")), geo.get("longitude", geo.get("lon", geo.get("lng"))))
                if raw_coords:
                    break
            raw_coords = _valid_coords(p.get("latitude"), p.get("longitude"))
            if raw_coords:
                break
    cleaned_venue = _clean_venue(raw_venue, city)
    cleaned_street, cleaned_postal = _clean_street(raw_street, city, postal_code, cleaned_venue)
    coords = raw_coords if (raw_coords and (cleaned_venue or cleaned_street)) else None
    event = Event(
        title, url, start, end,
        "En ligne" if online else city,
        "" if online else code,
        online,
        [source],
        coords=coords,
        topics=infer_topics(text),
        venue=cleaned_venue,
        address=cleaned_street,
        postal_code=cleaned_postal,
        precision="exact" if coords else "",
    )
    return _normalize_location(event)


def get(client, url, **kwargs):
    try:
        response = client.get(url, **kwargs)
        response.raise_for_status()
        return response
    except httpx.HTTPError as exc:
        logging.warning("%s · %s", url, exc)
        return None


def _extract_cfp(cfp_dict, base_url):
    if not isinstance(cfp_dict, dict):
        return "", None
    until = date(cfp_dict.get("untilDate"))
    link = url_for(cfp_dict.get("link"), base_url)
    if until and until >= TODAY and link:
        return link, until
    return "", None


def developers(client):
    url = "https://developers.events/all-events.json"
    response = get(client, url)
    if response is None:
        return
    for item in response.json():
        if not isinstance(item, dict):
            continue
        title = string(item.get("name"))
        dates = sorted(day for value in item.get("date", []) or [] if (day := date(value)))
        if not title or not dates or dates[-1] < TODAY:
            continue
        if (dt.date.fromisoformat(dates[-1]) - dt.date.fromisoformat(dates[0])).days > MAX_EVENT_DAYS:
            continue
        city = string(item.get("city"))
        country = norm(string(item.get("country")))
        online = country in ONLINE or norm(city) in ONLINE or bool(ONLINE_TITLE.search(title))
        canonical, inferred = CITIES.get(norm(city), (city, ""))
        code = COUNTRY_CODES.get(country, inferred if not country else "")
        raw_tags = [string(tag.get("value")) for tag in item.get("tags", []) if isinstance(tag, dict)]
        languages = [string(tag.get("value")) for tag in item.get("tags", [])
                     if isinstance(tag, dict) and tag.get("key") == "language"]
        language = "fr" if any(french("", lang) for lang in languages if lang) else next(iter(languages), "")
        if item.get("status") in {"cancelled", "canceled", "postponed"}:
            continue
        text = f'{title} {string(item.get("description"))} {" ".join(raw_tags)}'
        if in_scope(canonical, code, text, online, language):
            event_url = url_for(item.get("hyperlink"), url) or url
            cfp_url, cfp_end = _extract_cfp(item.get("cfp"), event_url)
            yield Event(
                title, event_url, dates[0], dates[-1],
                "En ligne" if online else canonical,
                "" if online else code,
                online,
                ["developers.events"],
                cfp_url=cfp_url,
                cfp_end=cfp_end,
                topics=infer_topics(text),
            )


def enrich_cfps(client, events):
    """Enrichit les événements existants avec le flux ouvert all-cfps.json de developers.events."""
    response = get(client, "https://developers.events/all-cfps.json")
    if response is None:
        return
    try:
        items = response.json()
    except ValueError:
        return
    by_url = {}
    by_title = {}
    for event in events:
        if event.start:
            for u in [event.url, *event.extra_urls]:
                if host := dedicated_host(u):
                    by_url.setdefault(host, []).append(event)
            by_title.setdefault((clean_title(event.title), event.start[:7]), []).append(event)

    for entry in items:
        if not isinstance(entry, dict):
            continue
        until = date(entry.get("untilDate"))
        conf = entry.get("conf") or {}
        if not until or until < TODAY or not isinstance(conf, dict):
            continue
        conf_url = url_for(conf.get("hyperlink"), "https://developers.events/")
        cfp_link = url_for(entry.get("link"), conf_url or "https://developers.events/")
        if not cfp_link:
            continue
        conf_dates = sorted(day for v in conf.get("date", []) or [] if (day := date(v)))
        month_prefix = conf_dates[0][:7] if conf_dates else ""
        candidates = []
        if host := dedicated_host(conf_url):
            candidates.extend(by_url.get(host, ()))
        if not candidates and conf.get("name") and month_prefix:
            candidates.extend(by_title.get((clean_title(string(conf["name"])), month_prefix), ()))
        for target in candidates:
            if not target.cfp_url or (target.cfp_end or "") < until:
                target.cfp_url, target.cfp_end = cfp_link, until


def afup_agenda_links(soup, base):
    origin = host_of(base)
    seen = {urlsplit(base).path.rstrip("/")}
    for link in soup.select("a[href]"):
        url = url_for(link["href"], base)
        target = urlsplit(url)
        path = target.path.rstrip("/")
        if not path or path in seen or host_of(url) != origin:
            continue
        label = norm(link.get_text(" ", strip=True))
        if AGENDA.search(label) or AGENDA.search(norm(path).replace("_", "-")):
            seen.add(path)
            yield url


def infer_afup_location(title, url, head_metadata, html=None):
    inferred = CITY_PATTERN.search(norm(" ".join(head_metadata)))
    if inferred:
        return CITIES[inferred.group()]
    host_stem = host_of(url).split(".")[0]
    compact = norm(f"{title} {host_stem}")
    for city_norm in sorted(CITIES, key=len, reverse=True):
        if len(city_norm) >= 4 and city_norm in compact and city_norm not in {"mans", "pau", "nice"}:
            return CITIES[city_norm]
    if html is not None and not NATIONAL_HINT.search(title):
        snippets = [tag.get_text(" ", strip=True) for tag in html.select("h1, h2, h3, address, footer, [class*='lieu'], [class*='location'], [class*='venue']")]
        found = {CITIES[m.group()][0]: CITIES[m.group()] for m in CITY_PATTERN.finditer(norm(" ".join(snippets)))}
        if len(found) == 1:
            return next(iter(found.values()))
    for name_norm, country_code in COUNTRY_CODES.items():
        if len(name_norm) >= 4 and re.search(rf"(?<!\w){re.escape(name_norm)}(?!\w)", norm(title)):
            return "", country_code
    tld = host_of(url).rsplit(".", 1)[-1]
    if tld in TLD_COUNTRIES and (tld != "fr" or NATIONAL_HINT.search(title)):
        return "", TLD_COUNTRIES[tld]
    return "", ""


def _luma_next_events(soup, base, source, city="", code="", *, tech_and_french=False):
    for payload in scripts(soup, id="__NEXT_DATA__"):
        seen = set()
        for node in nodes(payload):
            if not (isinstance(node, dict) and node.get("name") and node.get("start_at")):
                continue
            if city and norm(string(node.get("name"))) == norm(city):
                continue
            event_url = url_for(node.get("url"), "https://luma.com/") if node.get("url") else base
            if event_url in seen:
                continue
            seen.add(event_url)
            geo_info = node.get("geo_address_info") or node.get("geo_address_json") or {}
            visibility = string(node.get("geo_address_visibility")).lower()
            is_public_loc = visibility in {"", "public"} and (
                not isinstance(geo_info, dict) or geo_info.get("mode") not in {"obfuscated", "hidden"}
            )
            loc_payload = {}
            if isinstance(geo_info, dict):
                loc_payload["address"] = {
                    "addressLocality": geo_info.get("city"),
                    "addressCountry": geo_info.get("country_code") or geo_info.get("country"),
                    "streetAddress": (geo_info.get("address") or geo_info.get("full_address")) if is_public_loc else "",
                }
                if is_public_loc and string(geo_info.get("description")):
                    loc_payload["name"] = string(geo_info.get("description"))
            if is_public_loc:
                coord = node.get("coordinate") or (geo_info.get("place_coordinate") if isinstance(geo_info, dict) else None)
                if isinstance(coord, dict):
                    loc_payload["geo"] = {"latitude": coord.get("latitude"), "longitude": coord.get("longitude")}
            event = parse_schema({
                "name": node["name"],
                "description": node.get("description") or node.get("description_md") or node.get("description_text"),
                "startDate": node["start_at"],
                "endDate": node.get("end_at"),
                "url": event_url,
                "inLanguage": node.get("language"),
                "eventAttendanceMode": "OnlineEventAttendanceMode" if node.get("location_type") == "online" else "",
                "location": loc_payload,
            }, base, source, city, code, tech_and_french=tech_and_french)
            if event:
                yield event


def _fetch_afup_entry(client, title, url):
    page = get(client, url)
    metadata = [title]
    upcoming = []
    city, code = "", ""
    html = None
    if page is not None:
        html = BeautifulSoup(page.content, "lxml")
        for selector in ('meta[property="og:title"]', 'meta[property="og:description"]', 'meta[name="description"]', 'meta[property="og:locality"]'):
            tag = html.select_one(selector)
            metadata.append(string(tag.get("content")) if tag else "")
        if html.title:
            metadata.append(html.title.get_text(" ", strip=True))
        home_url = str(page.url)
        home_events = list(schema_events(html))
        upcoming.extend(event for node in home_events if (event := parse_schema(node, home_url, AFUP)))
        if host_of(home_url) in {"luma.com", "lu.ma"}:
            upcoming.extend(_luma_next_events(html, home_url, AFUP))
        if not upcoming:
            for agenda_url in list(afup_agenda_links(html, home_url))[:2]:
                agenda = get(client, agenda_url, timeout=8)
                if agenda is not None:
                    agenda_html = BeautifulSoup(agenda.content, "lxml")
                    upcoming.extend(event for node in schema_events(agenda_html)
                                    if (event := parse_schema(node, str(agenda.url), AFUP)))
        if not upcoming:
            ext_seen = set()
            for link in html.select("a[href]"):
                ext_url = url_for(link.get("href"), home_url)
                if not ext_url or ext_url in ext_seen or not EVENT_PLATFORM_RE.search(ext_url):
                    continue
                ext_seen.add(ext_url)
                if len(ext_seen) > 4:
                    break
                detail = get(client, ext_url, timeout=8)
                if detail is not None:
                    detail_html = BeautifulSoup(detail.content, "lxml")
                    upcoming.extend(event for node in schema_events(detail_html)
                                    if (event := parse_schema(node, str(detail.url), AFUP)))
        for node in home_events:
            for place in nodes(node.get("location")):
                locality = string(place.get("addressLocality"))
                if locality:
                    address_country = place.get("addressCountry")
                    if isinstance(address_country, dict):
                        address_country = address_country.get("identifier") or address_country.get("name")
                    inferred_code = COUNTRY_CODES.get(norm(string(address_country)), "")
                    if not string(address_country) or inferred_code:
                        city, code = CITIES.get(norm(locality), (locality, inferred_code))
                        break
    if not city:
        city, inferred_code = infer_afup_location(title, url, metadata, html)
        code = code or inferred_code
    if upcoming:
        results = []
        for event in upcoming:
            if not event.online and not event.city and city:
                event.city, event.code = city, code
            if not event.topics:
                event.topics = infer_topics(" ".join(metadata))
            if event.url != url and url not in event.extra_urls:
                event.extra_urls.append(url)
            results.append(event)
        return results
    return [Event(title, url, None, None, city, code, False, [AFUP], topics=infer_topics(" ".join(metadata)))]


def afup(client):
    base = "https://lettreouverte.afup.org/"
    response = get(client, base)
    if response is None:
        return
    soup = BeautifulSoup(response.content, "lxml")
    excluded = {"afup.org", "github.com", "twitter.com", "x.com", "linkedin.com", "bsky.app", "mastodon.social", "pouet.chapril.org", "youtube.com"}
    links = soup.select("#signataires a.sig__inner[href]")
    if not links:
        logging.warning("Section des signataires introuvable ou vide sur %s", base)
        return
    targets = []
    seen = set()
    for link in links:
        url = url_for(link.get("href"), base)
        host = host_of(url)
        if not host or url in seen or any(host == domain or host.endswith("." + domain) for domain in excluded):
            continue
        seen.add(url)
        title = clean_afup_label(link) or host
        targets.append((title, url))
    with ThreadPoolExecutor(max_workers=6) as pool:
        for entries in pool.map(lambda item: _fetch_afup_entry(client, *item), targets):
            yield from entries


def alafrench(client):
    base = "https://alafrench.org/"
    response = get(client, base)
    if response is None:
        return
    soup = BeautifulSoup(response.content, "lxml")
    home_url = str(response.url)
    upcoming = [
        event
        for node in schema_events(soup)
        if (event := parse_schema(node, home_url, ALAFRENCH))
    ]
    if not upcoming:
        for agenda_url in list(afup_agenda_links(soup, home_url))[:2]:
            agenda = get(client, agenda_url, timeout=8)
            if agenda is not None:
                agenda_soup = BeautifulSoup(agenda.content, "lxml")
                upcoming.extend(
                    event
                    for node in schema_events(agenda_soup)
                    if (event := parse_schema(node, str(agenda.url), ALAFRENCH))
                )

    h1 = soup.find("h1")
    raw_h1 = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)) if h1 else ""
    home_title = "À la French Conférence" if norm(raw_h1) == "a la french conference" else (raw_h1 or "À la French Conférence")
    home_text = _visible_text(soup)
    home_city_match = CITY_PATTERN.search(norm(home_text))
    home_city, home_code = CITIES[home_city_match.group()] if home_city_match else ("Paris", "FR")

    seen_links = set()
    for link in soup.select("a[href]"):
        target = url_for(link.get("href"), home_url)
        if not target or target in seen_links or target.rstrip("/").endswith("/addons") or not EVENT_PLATFORM_RE.search(target):
            continue
        seen_links.add(target)
        detail = get(client, target)
        if detail is None:
            continue
        detail_soup = BeautifulSoup(detail.content, "lxml")
        detail_url = str(detail.url)
        structured = [
            event
            for node in schema_events(detail_soup)
            if (event := parse_schema(node, detail_url, ALAFRENCH))
        ]
        if structured:
            for event in structured:
                if home_url != event.url and home_url not in event.extra_urls:
                    event.extra_urls.append(home_url)
                upcoming.append(event)
            continue
        detail_text = _visible_text(detail_soup)
        start, end = parse_human_dates(detail_text)
        if not start:
            continue
        detail_h1 = detail_soup.find("h1")
        detail_title = (
            re.sub(r"\s+", " ", detail_h1.get_text(" ", strip=True))
            if detail_h1
            else (detail_soup.title.get_text(" ", strip=True) if detail_soup.title else home_title)
        )
        postal_match = POSTAL_CITY_PATTERN.search(norm(detail_text))
        city_match = postal_match or CITY_PATTERN.search(norm(detail_text))
        city, code = CITIES[city_match.group(1 if postal_match else 0)] if city_match else (home_city, home_code)
        is_flagship = bool(ALAFRENCH_RE.search(norm(detail_title))) and "conf" in norm(detail_title)
        primary_url = home_url if is_flagship else detail_url
        extras = [detail_url] if is_flagship and detail_url != home_url else ([home_url] if home_url != detail_url else [])
        street_match = STREET_POSTAL_RE.search(detail_text)
        venue = "CNIT Forest" if re.search(r"\bcnit\b", norm(detail_text)) else ""
        address = street_match.group(1) if street_match else ""
        postal_code = street_match.group(2) if street_match else ""
        upcoming.append(_normalize_location(Event(
            home_title if is_flagship else detail_title,
            primary_url,
            start,
            end,
            city,
            code,
            False,
            [ALAFRENCH],
            extras,
            topics=infer_topics(f"{home_title} {home_text}"),
            venue=venue,
            address=address,
            postal_code=postal_code,
        )))

    if not upcoming:
        start, end = parse_human_dates(home_text)
        if start:
            upcoming.append(Event(
                home_title, home_url, start, end, home_city, home_code, False, [ALAFRENCH],
                topics=infer_topics(f"{home_title} {home_text}"),
            ))

    if upcoming:
        yield from upcoming
    else:
        yield Event("À la French", home_url, None, None, home_city, home_code, False, [ALAFRENCH], topics=["dev", "ia"])


def agendatech(client):
    """Collecte l'agenda éditorial Agenda Tech (agenda-tech.com)."""
    base = "https://www.agenda-tech.com"
    index = get(client, f"{base}/agenda")
    if index is None:
        return
    index_soup = BeautifulSoup(index.content, "lxml")
    current_ym = TODAY[:7]
    month_urls = sorted({
        url_for(a["href"], base)
        for a in index_soup.select("a[href^='/agenda/20']")
        if len(a["href"].rsplit("/", 1)[-1]) == 7 and a["href"].rsplit("/", 1)[-1] >= current_ym
    })[:10]

    event_urls = {url_for(a["href"], base) for a in index_soup.select("a[href^='/events/']")}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for resp in pool.map(lambda u: get(client, u), month_urls):
            if resp is not None:
                msoup = BeautifulSoup(resp.content, "lxml")
                event_urls.update(url_for(a["href"], base) for a in msoup.select("a[href^='/events/']"))

    def fetch_detail(event_url):
        resp = get(client, event_url, timeout=10)
        if resp is None:
            return []
        dsoup = BeautifulSoup(resp.content, "lxml")
        results = []
        for node in schema_events(dsoup):
            event = parse_schema(node, str(resp.url), "agenda-tech.com", require_tech=True)
            if event:
                org = node.get("organizer")
                org_url = url_for(org.get("url"), str(resp.url)) if isinstance(org, dict) else ""
                if org_url and dedicated_host(org_url) and org_url not in event.extra_urls and org_url != event.url:
                    event.extra_urls.append(org_url)
                results.append(event)
        return results

    with ThreadPoolExecutor(max_workers=5) as pool:
        for entries in pool.map(fetch_detail, sorted(filter(None, event_urls))):
            yield from entries


def agendadulibre(client):
    """Collecte les événements tech et logiciels libres depuis le flux JSON public de l'Agenda du Libre."""
    url = "https://www.agendadulibre.org/events.json"
    response = get(client, url)
    if response is None:
        return
    try:
        items = response.json()
    except ValueError:
        return
    seen_series = set()
    for item in sorted(items, key=lambda x: string(x.get("start_time")) if isinstance(x, dict) else ""):
        if not isinstance(item, dict):
            continue
        title = string(item.get("title"))
        start = date(item.get("start_time"))
        end = date(item.get("end_time")) or start
        if not title or not start or not end or end < TODAY:
            continue
        if (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days > 7:
            continue
        tags_raw = string(item.get("tags"))
        desc_text = BeautifulSoup(string(item.get("description")), "lxml").get_text(" ", strip=True)
        full_text = f"{title} {tags_raw} {desc_text}"
        if not ADL_TECH.search(f"{title} {tags_raw}") or ADL_EXCLUDE.search(f"{title} {tags_raw}"):
            continue
        raw_city = string(item.get("city"))
        online = item.get("locality") == 1 or norm(raw_city) in ONLINE or bool(ONLINE_TITLE.search(title))
        series_key = (clean_title(title), norm(raw_city))
        if series_key in seen_series:
            continue
        seen_series.add(series_key)
        region = norm(string(item.get("region")))
        if "reunion" in region and norm(raw_city) == "saint-denis":
            city, code = "Saint-Denis de La Réunion", "RE"
        else:
            city, inferred = CITIES.get(norm(raw_city), (raw_city, ""))
            code = inferred or ("CH" if "suisse" in region else "BE" if "belgique" in region else "CA" if "quebec" in region else ("FR" if raw_city else ""))
        adl_link = f"https://www.agendadulibre.org/events/{item['id']}" if item.get("id") else url
        ext_url = url_for(item.get("url"), adl_link)
        primary_url = ext_url or adl_link
        extras = [adl_link] if ext_url and ext_url != adl_link else []
        lat, lon = item.get("latitude"), item.get("longitude")
        coords = _valid_coords(lat, lon) if not online else None
        topics = infer_topics(full_text)
        if "oss" not in topics:
            topics = (["oss", *topics])[:3]
        yield _normalize_location(Event(
            title, primary_url, start, end,
            "En ligne" if online else city,
            "" if online else code,
            online,
            ["agendadulibre.org"],
            extras,
            coords=coords,
            topics=topics,
            venue=string(item.get("place_name")),
            address=string(item.get("address")),
            precision="exact" if coords else "",
        ))


def fost(client):
    """Collecte les conférences fédérées de FOST Paris (joinfost.io/events/paris)."""
    base = "https://joinfost.io/events/paris"
    response = get(client, base)
    if response is None:
        return
    soup = BeautifulSoup(response.content, "lxml")
    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
    default_start, default_end = parse_human_dates(title_text)
    if not default_start:
        default_start, default_end = parse_human_dates(_visible_text(soup))
    if not default_start:
        return

    cards = []
    seen = set()
    for link in soup.select("a[href]"):
        label = re.sub(r"\s+", " ", link.get_text(" ", strip=True))
        if "→" not in label:
            continue
        href = url_for(link.get("href"), base)
        if not href or href in seen:
            continue
        seen.add(href)
        name, _, tagline = label.partition("→")
        name = name.strip()
        if name:
            cards.append((name, tagline.strip(), href))

    page_text = _visible_text(soup)
    default_cnit = bool(re.search(r"\bcnit\b", norm(page_text)))

    def resolve_card(card):
        name, tagline, href = card
        start, end = default_start, default_end
        city, code = "Puteaux", "FR"
        venue = "CNIT Forest" if default_cnit else ""
        address = "2 Place de la Défense" if default_cnit else ""
        postal_code = "92800" if default_cnit else ""
        if "portal.joinfost.io/event/" in href:
            detail = get(client, href, timeout=8)
            if detail is not None:
                dsoup = BeautifulSoup(detail.content, "lxml")
                dtext = _visible_text(dsoup)
                d_start, d_end = parse_human_dates(dtext)
                if d_start:
                    start, end = d_start, d_end
                pmatch = POSTAL_CITY_PATTERN.search(norm(dtext))
                if pmatch:
                    city, code = CITIES[pmatch.group(1)]
                if re.search(r"\bcnit\b", norm(dtext)):
                    venue, address, postal_code = "CNIT Forest", "2 Place de la Défense", "92800"
                elif smatch := STREET_POSTAL_RE.search(dtext):
                    venue = ""
                    address, postal_code = smatch.group(1), smatch.group(2)
        if end < TODAY:
            return None
        return _normalize_location(Event(
            name, href, start, end, city, code, False, ["fost"],
            topics=infer_topics(f"{name} {tagline}") or ["dev"],
            venue=venue,
            address=address,
            postal_code=postal_code,
        ))

    with ThreadPoolExecutor(max_workers=4) as pool:
        for event in pool.map(resolve_card, cards):
            if event is not None:
                yield event


def regional(client):
    pairs = (("EU", "FR"), ("EU", "BE"), ("EU", "CH"), ("EU", "LU"),
             ("NA", "CA"), ("AF", "SN"), ("AF", "CI"), ("AF", "MA"), ("AF", "TN"))

    def fetch_region(pair):
        region, code = pair
        url = f"https://dev.events/{region}/{code}"
        response = get(client, url)
        if response is None:
            return []
        results = []
        for node in schema_events(BeautifulSoup(response.content, "lxml")):
            event = parse_schema(node, str(response.url), "dev.events")
            if event is None:
                places = node.get("location") or []
                places = places if isinstance(places, list) else [places]
                addr = next((p["address"] for p in places if isinstance(p, dict) and isinstance(p.get("address"), dict)), {})
                loc_city = norm(string(addr.get("addressLocality")))
                if not string(addr.get("addressCountry")) and CITIES.get(loc_city, ("", ""))[1] == code:
                    event = parse_schema(node, str(response.url), "dev.events", code=code)
            if event and (event.online or event.code == code):
                results.append(event)
        return results

    with ThreadPoolExecutor(max_workers=4) as pool:
        for entries in pool.map(fetch_region, pairs):
            yield from entries


def luma(client):
    for slug, city, code in (("paris", "Paris", "FR"), ("bordeaux", "Bordeaux", "FR"),
                             ("brussels", "Bruxelles", "BE"), ("geneva", "Genève", "CH"),
                             ("montreal", "Montréal", "CA")):
        response = get(client, f"https://luma.com/{slug}")
        if response is None:
            continue
        soup = BeautifulSoup(response.content, "lxml")
        base = str(response.url)
        structured_urls = set()
        for node in schema_events(soup):
            title = string(node.get("name"))
            event_url = url_for(node.get("url"), base)
            if event_url != base and urlsplit(event_url).hostname in {"luma.com", "lu.ma"} and TECH.search(title) and not node.get("description"):
                detail = get(client, event_url)
                if detail is not None:
                    detail_soup = BeautifulSoup(detail.content, "lxml")
                    matching = next((item for item in schema_events(detail_soup) if item.get("name") == title), {})
                    node = {**node, **matching}
                    if not node.get("description"):
                        meta = detail_soup.select_one('meta[property="og:description"]')
                        if meta:
                            node["description"] = meta.get("content")
            event = parse_schema(node, base, "luma", city, code, tech_and_french=True)
            if event:
                structured_urls.add(event.url.rstrip("/"))
                yield event
        for event in _luma_next_events(soup, base, "luma", city, code, tech_and_french=True):
            if event.url.rstrip("/") not in structured_urls:
                structured_urls.add(event.url.rstrip("/"))
                yield event


def meetup(client):
    targets = (
        ("fr--Paris", "Paris", "FR"), ("fr--Lyon", "Lyon", "FR"), ("fr--Nantes", "Nantes", "FR"),
        ("fr--Toulouse", "Toulouse", "FR"), ("fr--Bordeaux", "Bordeaux", "FR"), ("fr--Lille", "Lille", "FR"),
        ("be--Brussels", "Bruxelles", "BE"), ("ch--Geneva", "Genève", "CH"), ("ca--qc--Montreal", "Montréal", "CA"),
    )

    def fetch_city(target):
        slug, city, code = target
        response = get(client, "https://www.meetup.com/fr-FR/find/", params={
            "location": slug, "source": "EVENTS", "categoryId": "546",
        })
        if response is None:
            return []
        return [
            event
            for node in schema_events(BeautifulSoup(response.content, "lxml"))
            if (event := parse_schema(
                node, str(response.url), "meetup", city, code,
                require_tech=True, multilingual_french=True,
            ))
        ]

    with ThreadPoolExecutor(max_workers=4) as pool:
        for entries in pool.map(fetch_city, targets):
            yield from entries


def meetup_group(url):
    parsed = urlsplit(url)
    if parsed.hostname not in {"meetup.com", "www.meetup.com"}:
        return None
    parts = parsed.path.lower().strip("/").split("/")
    if parts and re.fullmatch(r"[a-z]{2}-[a-z]{2}", parts[0]):
        parts = parts[1:]
    if parts and parts[0] and (len(parts) == 1 or parts[1] == "events"):
        return parts[0]
    return None


def tag_afup_meetups(events):
    """Rattache aux signataires AFUP les événements partageant un groupe Meetup, un domaine dédié ou un nom de communauté."""
    groups = {}
    domains = {}
    communities_by_name = {}

    for event in events:
        if AFUP not in event.sources:
            continue
        for url in [*event.extra_urls, event.url]:
            if group := meetup_group(url):
                groups.setdefault(group, url)
            if event.start is None and (domain := dedicated_host(url)):
                domains.setdefault(domain, event)
                domains.setdefault(root_domain(domain), event)
        if event.start is None:
            key = clean_title(event.title, strip_parens=True)
            if len(key) >= 4:
                communities_by_name.setdefault(key, event)

    absorbed = set()
    for event in events:
        if event.start is None:
            continue
        matched_community = None
        if AFUP not in event.sources and (group := meetup_group(event.url)) in groups:
            event.sources = sorted(set([*event.sources, AFUP]))
            if groups[group] != event.url and groups[group] not in event.extra_urls:
                event.extra_urls.append(groups[group])
        for url in [event.url, *event.extra_urls]:
            if domain := dedicated_host(url):
                matched_community = domains.get(domain) or domains.get(root_domain(domain))
                if matched_community:
                    break
        if matched_community is None:
            key = clean_title(event.title, strip_parens=True)
            candidate = communities_by_name.get(key)
            if candidate is None:
                for comm_key, comm in communities_by_name.items():
                    if len(comm_key) >= 7 and key.startswith(comm_key + " "):
                        candidate = comm
                        break
            if candidate and (
                not candidate.city or not event.city
                or metro_city(candidate.city, candidate.code) == metro_city(event.city, event.code)
            ):
                matched_community = candidate
        if matched_community is not None:
            absorbed.add(id(matched_community))
            event.sources = sorted(set([*event.sources, AFUP]))
            if not event.city and matched_community.city and not event.online:
                event.city, event.code = matched_community.city, matched_community.code
            for url in [matched_community.url, *matched_community.extra_urls]:
                if url and url != event.url and url not in event.extra_urls:
                    event.extra_urls.append(url)

    if absorbed:
        events[:] = [event for event in events if id(event) not in absorbed]


def tag_alafrench(events):
    """Rattache à À la French les événements mentionnant explicitement À la French ou alafrench."""
    for event in events:
        if ALAFRENCH in event.sources:
            continue
        haystack = norm(" ".join([event.title, event.url, *event.extra_urls]))
        if ALAFRENCH_RE.search(haystack):
            event.sources = sorted(set([*event.sources, ALAFRENCH]))


def _same_url(url_a, url_b):
    a, b = urlsplit(url_a), urlsplit(url_b)
    host_a, host_b = host_of(url_a), host_of(url_b)
    if not host_a or host_a != host_b or host_a in AGGREGATOR_HOSTS:
        return False
    path_a, path_b = a.path.rstrip("/"), b.path.rstrip("/")
    if host_a in SHARED_HOSTS:
        return bool(path_a) and path_a == path_b
    return path_a == path_b


def _dates_compatible(a, b, same_url=False):
    if (a.start is None) != (b.start is None):
        return False
    if a.start is None:
        return True
    a_start, a_end = a.start, a.end or a.start
    b_start, b_end = b.start, b.end or b.start
    if a_start <= b_end and b_start <= a_end:
        return True
    if same_url:
        delta = abs((dt.date.fromisoformat(a_start) - dt.date.fromisoformat(b_start)).days)
        return delta <= 2
    return False


def _titles_match(a, b, same_place, same_url):
    raw_sim = fuzz.ratio(norm(a.title), norm(b.title))
    if (same_place and raw_sim >= 87) or (same_url and raw_sim >= 70):
        return True
    clean_a, clean_b = clean_title(a.title), clean_title(b.title)
    if not clean_a or not clean_b:
        return False
    clean_sim = fuzz.ratio(clean_a, clean_b)
    if same_url and clean_sim >= 75:
        return True
    if not same_place:
        return False
    if len(min(clean_a, clean_b, key=len)) >= 5 and clean_sim >= 88:
        return True
    city_ref = a.city or b.city
    core_a, core_b = strip_city_tokens(clean_a, city_ref), strip_city_tokens(clean_b, city_ref)
    if len(min(core_a, core_b, key=len)) >= 5 and fuzz.ratio(core_a, core_b) >= 90:
        return True
    if a.start and a.start == b.start:
        base_a = clean_title(re.split(r"\s+[-–—]\s+", a.title, maxsplit=1)[0])
        base_b = clean_title(re.split(r"\s+[-–—]\s+", b.title, maxsplit=1)[0])
        if len(min(base_a, base_b, key=len)) >= 6 and base_a == base_b:
            return True
    return False


def _location_rank(event):
    if event.coords:
        return 3
    if event.address:
        return 2
    if event.city:
        return 1
    return 0


def _merge_location(target, donor):
    if target.online or donor.online:
        return
    donor_rank = _location_rank(donor)
    target_rank = _location_rank(target)
    if donor_rank > target_rank:
        if donor.city:
            target.city, target.code = donor.city, donor.code
        if donor.coords:
            target.coords = donor.coords
            target.precision = donor.precision or "exact"
        if donor.address:
            target.address = donor.address
            target.postal_code = donor.postal_code or target.postal_code
        if donor.venue:
            target.venue = donor.venue
    else:
        if not target.city and donor.city:
            target.city, target.code = donor.city, donor.code
        if not target.venue and donor.venue:
            target.venue = donor.venue
        if not target.address and donor.address:
            target.address = donor.address
        if not target.postal_code and donor.postal_code:
            target.postal_code = donor.postal_code
    _normalize_location(target)


def _merge_event(existing, incoming):
    existing.sources = sorted(set(existing.sources + incoming.sources))
    all_urls = [existing.url, *existing.extra_urls, incoming.url, *incoming.extra_urls]
    best_url = max(all_urls, key=lambda u: (url_rank(u), -all_urls.index(u)))
    existing.url = best_url
    existing.extra_urls = []
    for url in all_urls:
        if url and url != existing.url and url not in existing.extra_urls:
            existing.extra_urls.append(url)
    if "[" in existing.title and "[" not in incoming.title:
        existing.title = incoming.title
    elif "[" not in incoming.title and re.search(r"\b20\d{2}\b", incoming.title) and not re.search(r"\b20\d{2}\b", existing.title):
        existing.title = incoming.title
    if not existing.city and incoming.city and existing.online == incoming.online:
        existing.city, existing.code, existing.online = incoming.city, incoming.code, incoming.online
    _merge_location(existing, incoming)
    if incoming.cfp_url and (not existing.cfp_url or (incoming.cfp_end or "") > (existing.cfp_end or "")):
        existing.cfp_url, existing.cfp_end = incoming.cfp_url, incoming.cfp_end
    if incoming.topics:
        merged_topics = list(dict.fromkeys([*existing.topics, *incoming.topics]))
        existing.topics = merged_topics[:3]
    if existing.start and incoming.start:
        existing.start = min(existing.start, incoming.start)
    existing.end = max(filter(None, [existing.end, incoming.end]), default=existing.start)


EXCLUDED_ENRICH_HOSTS = {
    "wiki.openstreetmap.org", "github.com", "gitlab.com",
    "sessionize.com", "conference-hall.io", "pretalx.com",
}


def _extract_body_street(soup, event):
    clone = BeautifulSoup(str(soup), "lxml")
    for hidden in clone.select("footer, nav, [aria-hidden='true'], script, style"):
        hidden.decompose()
    body_text = clone.get_text(" ", strip=True)
    if metro_city(event.city, event.code) == "paris" and re.search(r"\bcnit\b", norm(body_text)):
        if not event.venue:
            event.venue = "CNIT Forest"
        if not event.address:
            event.address = "2 Place de la Défense"
        _normalize_location(event)
        return
    if event.code and event.code != "FR":
        return
    for match in STREET_POSTAL_RE.finditer(body_text):
        window = body_text[max(0, match.start() - 80):match.end() + 80]
        if LEGAL_NOISE_RE.search(window):
            continue
        street_raw, postal, city_raw = match.groups()
        matched_city, matched_code = CITIES.get(norm(city_raw), (city_raw, "FR"))
        if not event.city or metro_city(matched_city, matched_code) == metro_city(event.city, event.code):
            event.address = street_raw
            event.postal_code = postal
            if not event.city:
                event.city, event.code = matched_city, matched_code
            _normalize_location(event)
            return


def enrich_locations(client, events):
    """Enrichit le lieu exact des événements physiques datés dépourvus d'adresse ou de coordonnées."""
    url_to_events: dict[str, list[Event]] = {}
    for event in events:
        if not event.start or event.online or event.coords or event.address:
            continue
        picked = []
        for candidate_url in [event.url, *event.extra_urls]:
            host = host_of(candidate_url)
            if not host or any(host == d or host.endswith("." + d) for d in EXCLUDED_ENRICH_HOSTS):
                continue
            if dedicated_host(candidate_url) or EVENT_PLATFORM_RE.search(candidate_url):
                if candidate_url not in picked:
                    picked.append(candidate_url)
            if len(picked) >= 2:
                break
        for candidate_url in picked:
            url_to_events.setdefault(candidate_url, []).append(event)

    if not url_to_events:
        return

    def fetch_page(target_url):
        resp = get(client, target_url, timeout=8)
        return target_url, resp

    with ThreadPoolExecutor(max_workers=6) as pool:
        for target_url, resp in pool.map(fetch_page, sorted(url_to_events)):
            if resp is None:
                continue
            soup = BeautifulSoup(resp.content, "lxml")
            page_url = str(resp.url)
            ld_nodes = list(schema_events(soup))
            is_luma = host_of(page_url) in {"luma.com", "lu.ma"}
            for ev in url_to_events[target_url]:
                if ev.coords or ev.address:
                    continue
                for node in ld_nodes:
                    cand = parse_schema(node, page_url, AFUP, ev.city, ev.code)
                    if (
                        cand
                        and not cand.online
                        and _dates_compatible(ev, cand, same_url=True)
                        and (not ev.city or not cand.city or metro_city(ev.city, ev.code) == metro_city(cand.city, cand.code))
                    ):
                        _merge_location(ev, cand)
                        if ev.coords or ev.address:
                            break
                if not (ev.coords or ev.address) and is_luma:
                    for cand in _luma_next_events(soup, page_url, AFUP, ev.city, ev.code):
                        if not cand.online and _dates_compatible(ev, cand, same_url=True):
                            _merge_location(ev, cand)
                            if ev.coords or ev.address:
                                break
                if not (ev.coords or ev.address):
                    _extract_body_street(soup, ev)


def deduplicate(events):
    dated = []
    undated = []
    result = []
    for event in sorted(events, key=lambda item: (item.start is None, item.start or "", -url_rank(item.url), norm(item.title))):
        pool = undated if event.start is None else dated
        for existing in pool:
            same_url = any(
                _same_url(u1, u2)
                for u1 in [event.url, *event.extra_urls]
                for u2 in [existing.url, *existing.extra_urls]
            )
            if not _dates_compatible(event, existing, same_url=same_url):
                continue
            same_place = (
                event.online == existing.online
                and (event.code == existing.code or not event.code or not existing.code)
                and (not event.city or not existing.city or metro_city(event.city, event.code) == metro_city(existing.city, existing.code))
            )
            if _titles_match(event, existing, same_place, same_url):
                _merge_event(existing, event)
                break
        else:
            pool.append(event)
            result.append(event)
    return sorted(result, key=lambda event: (event.start or "9999", norm(event.title), event.url))


class Geocoder:
    BAN_CODES = {"FR", "GP", "MQ", "GF", "RE", "YT"}
    IDF_DEPTS = {"77", "78", "91", "92", "93", "94", "95"}

    def __init__(self, connection):
        self.connection = connection
        connection.execute("CREATE TABLE IF NOT EXISTS geocache (query TEXT PRIMARY KEY, lat REAL, lon REAL)")
        self.last_request = None
        self.unresolved = set()

    def _wait_nominatim(self):
        if self.last_request is not None:
            time.sleep(max(0, 15.1 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()

    def _ban_address(self, client, query, expected_city, expected_code, expected_postal=""):
        response = get(
            client,
            "https://data.geopf.fr/geocodage/search/",
            params={"q": query, "index": "address", "limit": 1},
        )
        if response is None:
            return None, False
        try:
            feature = next(iter(response.json().get("features") or ()), None)
            if not feature:
                return None, True
            props = feature.get("properties") or {}
            if props.get("type") not in {"housenumber", "street", "locality"} or float(props.get("score", 0)) < 0.65:
                return None, True
            res_city = string(props.get("city"))
            res_postcode = string(props.get("postcode"))
            if expected_code != "FR":
                dept_prefix = {"GP": "971", "MQ": "972", "GF": "973", "RE": "974", "YT": "976"}[expected_code]
                if not res_postcode.startswith(dept_prefix):
                    return None, True
            city_ok = bool(expected_city and metro_city(res_city, expected_code) == metro_city(expected_city, expected_code))
            idf_suburb_ok = bool(
                norm(expected_city) == "paris"
                and len(expected_postal) >= 2
                and expected_postal[:2] in self.IDF_DEPTS
                and res_postcode[:2] == expected_postal[:2]
            )
            no_city_postal_ok = bool(not expected_city and len(expected_postal) >= 2 and res_postcode[:2] == expected_postal[:2])
            if not (city_ok or idf_suburb_ok or no_city_postal_ok):
                return None, True
            lon, lat = feature["geometry"]["coordinates"]
            return _valid_coords(lat, lon), True
        except (ValueError, KeyError, TypeError):
            logging.warning("Réponse de la BAN illisible pour %s", query)
            return None, True

    def address_coordinates(self, client, address, postal_code, city, code):
        if not address or not code:
            return None
        canonical_city, _ = CITIES.get(norm(city), (city, code)) if city else ("", code)
        key = f"addr:{norm(address)}|{norm(postal_code)}|{norm(canonical_city)}|{code}"
        if key in self.unresolved:
            return None
        row = self.connection.execute("SELECT lat, lon FROM geocache WHERE query = ?", (key,)).fetchone()
        if row is not None:
            return (float(row[0]), float(row[1])) if row[0] is not None and row[1] is not None else None
        if client is None:
            return None

        coords = None
        api_responded = False
        if code in self.BAN_CODES:
            query_city = canonical_city.removesuffix(" de La Réunion")
            dept_hint = {"GP": "971", "MQ": "972", "GF": "973", "RE": "974", "YT": "976"}.get(code, "")
            postcode_part = postal_code or dept_hint
            primary_q = " ".join(part for part in (address, postcode_part, query_city) if part)
            coords, api_responded = self._ban_address(client, primary_q, canonical_city, code, postal_code)
            if coords is None and postal_code:
                if norm(canonical_city) == "paris" and postal_code[:2] in self.IDF_DEPTS:
                    coords, resp2 = self._ban_address(client, f"{address} {postal_code}", canonical_city, code, postal_code)
                    api_responded = api_responded or resp2
                elif query_city:
                    coords, resp2 = self._ban_address(client, f"{address} {query_city}", canonical_city, code, "")
                    api_responded = api_responded or resp2
        else:
            self._wait_nominatim()
            endpoint = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
            tail = " ".join(part for part in (postal_code, canonical_city) if part)
            response = get(
                client,
                endpoint,
                params={"q": ", ".join(filter(None, (address, tail))), "countrycodes": code.lower(), "format": "jsonv2", "limit": 1},
            )
            if response is not None:
                api_responded = True
                try:
                    item = next(iter(response.json() or ()), None)
                    if item and item.get("addresstype") not in {
                        "city", "town", "village", "municipality", "administrative", "state", "region", "country", "postcode",
                    }:
                        coords = _valid_coords(item.get("lat"), item.get("lon"))
                except (ValueError, KeyError, TypeError):
                    logging.warning("Réponse Nominatim illisible pour %s", address)

        if coords:
            with self.connection:
                self.connection.execute("INSERT OR REPLACE INTO geocache VALUES (?, ?, ?)", (key, *coords))
            return coords
        self.unresolved.add(key)
        if api_responded:
            with self.connection:
                self.connection.execute("INSERT OR REPLACE INTO geocache VALUES (?, ?, ?)", (key, None, None))
        return None

    def coordinates(self, client, city, code):
        if not city or not code:
            return None
        canonical_city, _ = CITIES.get(norm(city), (city, code))
        key = f"{norm(canonical_city)}|{code}"
        if key in self.unresolved:
            return None
        row = self.connection.execute("SELECT lat, lon FROM geocache WHERE query = ?", (key,)).fetchone()
        if row and row[0] is not None:
            return row
        if client is None:
            return None
        coords = None
        ban_checked = False
        if code in self.BAN_CODES:
            query_city = canonical_city.removesuffix(" de La Réunion")
            params = {"q": query_city, "index": "address", "type": "municipality", "limit": 1}
            if code != "FR":
                dept_prefix = {"GP": "971", "MQ": "972", "GF": "973", "RE": "974", "YT": "976"}[code]
                params["q"] = f"{query_city} {dept_prefix}"
            response = get(client, "https://data.geopf.fr/geocodage/search/", params=params)
            if response is not None:
                ban_checked = True
                try:
                    feature = next(iter(response.json()["features"]), None)
                    if feature and float(feature["properties"].get("score", 0)) >= .6:
                        lon, lat = feature["geometry"]["coordinates"]
                        coords = _valid_coords(lat, lon)
                except (ValueError, KeyError, TypeError):
                    logging.warning("Réponse de la BAN illisible pour %s", canonical_city)
        if coords is None and not ban_checked:
            self._wait_nominatim()
            endpoint = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
            query_city = canonical_city.removesuffix(" de La Réunion")
            response = get(client, endpoint, params={"city": query_city, "countrycodes": code.lower(), "format": "jsonv2", "limit": 1})
            if response is not None:
                try:
                    item = next(iter(response.json()), None)
                    if item:
                        coords = _valid_coords(item.get("lat"), item.get("lon"))
                except (ValueError, KeyError, TypeError):
                    logging.warning("Réponse Nominatim illisible pour %s", canonical_city)
        if coords:
            with self.connection:
                self.connection.execute("INSERT OR REPLACE INTO geocache VALUES (?, ?, ?)", (key, *coords))
            return coords
        self.unresolved.add(key)
        return None

    def locate(self, client, event):
        if event.online:
            return None, None
        if event.coords and (valid := _valid_coords(*event.coords)):
            return valid, (event.precision or "exact")
        if event.address and event.code:
            addr_coords = self.address_coordinates(client, event.address, event.postal_code, event.city, event.code)
            if addr_coords:
                return addr_coords, "address"
        city_coords = self.coordinates(client, event.city, event.code)
        if city_coords:
            return city_coords, "city"
        return None, None


def export(client, events, geocoder, output):
    features = []
    for event in events:
        coords, precision = geocoder.locate(client, event)
        geometry = {"type": "Point", "coordinates": [round(coords[1], 5), round(coords[0], 5)]} if coords else None
        display_city = event.city.removesuffix(" de La Réunion") if event.code == "RE" else event.city
        features.append({"type": "Feature", "geometry": geometry, "properties": {
            "name": event.title,
            "url": event.url,
            "extra_urls": event.extra_urls,
            "start_date": event.start,
            "end_date": event.end,
            "city": display_city,
            "country": COUNTRIES.get(event.code, ("", ""))[0],
            "venue": event.venue or None,
            "address": event.address or None,
            "location_precision": precision,
            "is_online": event.online,
            "is_afup_signatory": AFUP in event.sources,
            "sources": event.sources,
            "topics": event.topics,
            "cfp_url": event.cfp_url or None,
            "cfp_end_date": event.cfp_end,
        }})
    payload = {"type": "FeatureCollection", "metadata": {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "total": len(features),
    }, "features": features}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as temp:
        try:
            json.dump(payload, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
            temp.close()
            Path(temp.name).replace(output)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s · %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    contact = quote(os.environ.get("GEOCODER_CONTACT", "").strip(), safe=":/@.+-")
    headers = {"User-Agent": f"CarteEventsTechFrancophones/1.3 ({contact or 'collecteur open source'})",
               "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"}
    with httpx.Client(headers=headers, timeout=15, follow_redirects=True) as client, closing(sqlite3.connect(ROOT / ".geocache.sqlite")) as db:
        raw_events = []
        for source in (afup, alafrench, developers, agendatech, agendadulibre, fost, regional, luma, meetup):
            try:
                entries = list(source(client))
                raw_events.extend(entries)
                logging.info("%s · %s entrées", source.__name__, len(entries))
            except (ValueError, TypeError, AttributeError) as exc:
                logging.warning("%s · données illisibles (%s)", source.__name__, exc)
        if not raw_events:
            raise SystemExit("Aucune entrée collectée. Le GeoJSON existant est conservé.")
        tag_afup_meetups(raw_events)
        tag_alafrench(raw_events)
        events = deduplicate(raw_events)
        enrich_locations(client, events)
        enrich_cfps(client, events)
        export(client, events, Geocoder(db), OUTPUT)
        logging.info("%s · %s entrées distinctes", OUTPUT, len(events))


if __name__ == "__main__":
    main()
