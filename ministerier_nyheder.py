#!/usr/bin/env python3
"""Ministerienyt og Styrelsesnyt: samlede officielle nyhedsarkiver.

Programmet henter officielle nyheder fra de konfigurerede departementer,
styrelser og myndigheder, gemmer separate arkiver fra 1. januar 2026 og bygger:

* site/index.html  - søgbar, mobilvenlig hjemmeside
* site/feed.xml    - samlet RSS 2.0-feed
* health.json     - kildestatus fra seneste kørsel
* diagnostics.json- intern kvalitetsrapport fra seneste kørsel
* diagnostics.html- læsbar intern kvalitetsrapport (ikke publiceret på Pages)
* source_state.json- vedvarende cache-/fejltilstand pr. kilde
* alerts.json      - aktive driftsalarmer efter gentagne tekniske fejl
* source_audit.json- seneste fulde månedlige kildeaudit
* archive.json     - vedvarende arkiv, som GitHub Actions committer tilbage

Kilderne ligger i sources.json. Hver kilde kan bruge RSS/Atom, HTML-arkiver,
paginering og XML-sitemaps. Metoderne kombineres i stedet for at stoppe efter
første fund, så historikken bliver så komplet som muligt.
"""
from __future__ import annotations

import argparse
import email.utils
import gzip
import difflib
import unicodedata
import hashlib
import html
import json
import os
import re
import sys
import time
import struct
import zlib
from collections import Counter, deque
from statistics import median
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse
from xml.etree import ElementTree as ET

import feedparser
import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from defusedxml import ElementTree as SafeET
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from update_gate import RUNNERS, broad_failure

APP_VERSION = "9.0.5"
ARCHIVE_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
USER_AGENT = f"Ministerienyt/{APP_VERSION} (+https://github.com/JakobRud/Ministerienyt; public Danish government news aggregator)"
CONNECT_TIMEOUT = 12
READ_TIMEOUT = 35
REQUEST_DELAY_SECONDS = 0.25
MAX_LISTING_PAGES_PER_SOURCE = 160
DEFAULT_FAST_LISTING_PAGES = 4
DEFAULT_DEEP_LISTING_PAGES = 24
MAX_SITEMAP_FILES_PER_SOURCE = 100
MAX_ERROR_MESSAGES_PER_SOURCE = 12
ARCHIVE_SCHEMA_VERSION = 19
DEFAULT_SOURCE_RETRY_ATTEMPTS = 2
DEFAULT_SOURCE_RETRY_WAIT_SECONDS = 5
DEFAULT_ALERT_AFTER_FAILURES = 3
DEFAULT_HISTORICAL_SCAN_HOURS = 168
DEFAULT_SITEMAP_SCAN_HOURS = 24
DEFAULT_LATE_DISCOVERY_GRACE_DAYS = 7
DEFAULT_PAGE_SIZE = 10
DEFAULT_INITIAL_HTML_CARDS = 200
DEFAULT_STALLED_AFTER_HOURS = 2
DATE_PATTERN_MIN_ITEMS = 8
IMPOSSIBLE_CHANGE_MIN_BASELINE = 10
IMPOSSIBLE_CHANGE_RATIO = 0.2

RUNTIME_CONFIG: dict = {}


def cfg_int(name: str, default: int, minimum: int = 0, maximum: int = 100000) -> int:
    try:
        value = int(RUNTIME_CONFIG.get(name, default))
    except Exception:
        value = default
    return max(minimum, min(maximum, value))


def parse_iso_datetime(value: object) -> datetime | None:
    if not value:
        return None
    try:
        dt = date_parser.parse(str(value))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except Exception:
        return None


def due_since(value: object, hours: int) -> bool:
    stamp = parse_iso_datetime(value)
    if stamp is None:
        return True
    return datetime.now(timezone.utc) - stamp >= timedelta(hours=max(1, hours))

DANISH_MONTHS = {
    "januar": 1,
    "jan": 1,
    "februar": 2,
    "feb": 2,
    "marts": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "maj": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "oktober": 10,
    "okt": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}
DANISH_MONTH_PATTERN = "|".join(
    sorted((re.escape(name) for name in DANISH_MONTHS), key=len, reverse=True)
)
MONTH_NAMES = [
    "",
    "januar",
    "februar",
    "marts",
    "april",
    "maj",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "december",
]

SKIP_SEGMENTS = {
    "presse",
    "kontakt",
    "abonner",
    "abonnement",
    "tilmeld",
    "nyhedsbrev",
    "nyheder",
    "nyhedsarkiv",
    "aktuelt",
    "pressemeddelelser",
    "pressemeddelelse",
    "arkiv",
    "search",
    "soeg",
    "soeg2",
    "sog",
    "page",
    "side",
    "rss",
    "feed",
    "atom",
    "nyheder-rss",
    "faglige-nyheder",
    "2026",
}
GENERIC_LINK_TITLES = {
    "læs mere",
    "laes mere",
    "se mere",
    "mere",
    "read more",
    "åbn",
    "aabn",
    "nyhed",
    "pressemeddelelse",
    "image",
    "billede",
}
BAD_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".mp3",
    ".mp4",
}
TRACKING_QUERY_KEYS = {
    "embed",
    "searchid",
    "documentoffset",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
}
PAGINATION_QUERY_KEYS = {
    "pg",
    "page",
    "p",
    "offset",
    "start",
    "skip",
    "pagenumber",
    "currentpage",
    "pageindex",
}

# Domæneskift, hvor gamle og nye officielle URL'er kan pege på samme artikel.
# Bruges kun til intern dublet-/cacheidentifikation; det viste link bevares.
CANONICAL_HOST_ALIASES = {
    "foedevarestyrelsen.dk": "foedevarestyrelsen.dk",
    "ism.dk": "www.ism.dk",
    "skim.dk": "www.ism.dk",
    # FUDM bevarer artikelstierne fra UFM. Den gamle identitet er stabil.
    "ufm.dk": "ufm.dk",
    "fudm.dk": "ufm.dk",
    "aeldremin.dk": "baebm.dk",
    "baebm.dk": "baebm.dk",
    # Nye links følger det gamle www-arkiv. Bevar forskellen mellem gamle
    # www- og ikke-www-poster, så historiske ID'er og datoer ikke kollapser.
    "mndv.dk": "www.mgtp.dk",
    # Transportministeriets gamle trm.dk og det nuvaerende bltm.dk
    # behandles som samme officielle kilde ved intern identifikation.
    "trm.dk": "www.bltm.dk",
    "bltm.dk": "www.bltm.dk",
    # Danmarks Domstoles offentlige CDN afviser automatiske hentninger, mens
    # det officielle Umbraco-origin udstiller det samme aktuelle arkiv.
    "domstol.dk": "www.domstol.dk",
    "domstoldk.euwest01.umbraco.io": "www.domstol.dk",
}


# Afviste kandidater gemmes kun som diagnostik i repositoryets rod. Filen
# publiceres ikke via GitHub Pages og indgår ikke i forsiden.
REJECTED_CANDIDATES: dict[tuple[str, str, str], dict] = {}

REJECTION_REASON_DA = {
    "missing_safe_publication_date": "Ingen sikker publiceringsdato",
    "future_publication_date": "Publiceringsdato ligger i fremtiden",
    "before_archive_start": "Publiceringsdato er før 1. januar 2026",
    "generic_title": "Manglende eller generisk overskrift",
    "not_article_url": "URL matcher ikke kildens nyhedsartikler",
    "source_filter_mismatch": "Artiklen tilhører ikke den valgte myndighed",
}


@dataclass(frozen=True)
class Item:
    source: str
    title: str
    url: str
    published: datetime
    description: str = ""
    article_id: str = ""
    first_seen_at: datetime | None = None


@dataclass
class Candidate:
    url: str
    title: str = ""
    context: str = ""
    published: datetime | None = None
    discovered_by: str = "HTML"
    title_priority: int = 0


@dataclass
class SourceStatus:
    name: str
    home_url: str
    fresh_items: int = 0
    archived_items: int = 0
    listing_pages: int = 0
    sitemap_files: int = 0
    article_candidates: int = 0
    article_fetches: int = 0
    known_candidates_skipped: int = 0
    accepted_new: int = 0
    retry_attempts: int = 0
    historical_pages_skipped: int = 0
    historical_scan_performed: bool = False
    fast_mode: bool = False
    pagination_limited: bool = False
    sitemap_skipped_by_cache: bool = False
    sitemap_scan_performed: bool = False
    self_test: str = "unknown"
    public_warning: bool | None = None
    issue_since: str = ""
    issue_slots: int = 0
    last_good: str = ""
    self_test_notes: list[str] | None = None
    date_pattern_warning: str = ""
    redirects: list[str] | None = None
    unexpected_redirects: list[str] | None = None
    crawl_seconds: float = 0.0
    last_published_at: str = ""
    days_since_last_publication: int | None = None
    median_publication_gap_days: float | None = None
    silence_threshold_days: int | None = None
    silence_warning: bool = False
    expected_candidate_count: float | None = None
    candidate_volume_ratio: float | None = None
    expected_articles_30_days: float | None = None
    quality_flags: list[str] | None = None
    methods: list[str] | None = None
    errors: list[str] | None = None
    recovery_errors: list[str] | None = None
    retired_from: str = ""
    public_site_warning: str = ""
    recovery_outcome: str = ""
    excluded_genres: list[str] | None = None
    listing_sample: list[str] | None = None

    def __post_init__(self) -> None:
        if self.methods is None:
            self.methods = []
        if self.errors is None:
            self.errors = []
        if self.self_test_notes is None:
            self.self_test_notes = []
        if self.redirects is None:
            self.redirects = []
        if self.unexpected_redirects is None:
            self.unexpected_redirects = []
        if self.quality_flags is None:
            self.quality_flags = []


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value or "")).strip()


def normalize_host(host: str) -> str:
    return (host or "").lower().split(":", 1)[0].removeprefix("www.")


def unwrap_redirect_url(url: str) -> str:
    """Pak kendte søge-/redirectlinks ud, især bm.ankiro.dk."""
    current = url
    for _ in range(4):
        parsed = urlparse(current)
        host = normalize_host(parsed.netloc)
        query = parse_qs(parsed.query)
        embedded = query.get("url", [""])[0]
        if host.endswith("ankiro.dk") and embedded:
            current = unquote(embedded)
            continue
        break
    return current


def normalize_url(url: str, *, keep_query: bool = True) -> str:
    url = unwrap_redirect_url(url.strip())
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return ""

    query = ""
    if keep_query and parsed.query:
        kept: list[tuple[str, str]] = []
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            folded = key.casefold()
            if folded.startswith("utm_") or folded in TRACKING_QUERY_KEYS:
                continue
            kept.append((key, value))
        query = urlencode(sorted(kept))

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", query, ""))


DMIKG_ARCHIVE_PREFIX = "/om-dmi-kort-og-grunddata/nyheder/nyhedsarkiv/"
KDS_ARCHIVE_PREFIX = "/om-klimadatastyrelsen/nyheder/nyhedsarkiv/"
# Disse to gamle adresser findes endnu ikke på det nye domæne. Bevar dem
# som historik i stedet for at opfinde en ny artikeladresse.
KDS_UNMIGRATED_PATHS = {
    "2026/november/api-noegler-og-organisationer-paa-dataforsyningens-nye-driftsplatform",
    "2026/api-noegler-og-organisationer-paa-dataforsyningens-nye-driftsplatform",
}


def migrated_kds_url(url: str) -> str:
    parsed = urlparse(url)
    if normalize_host(parsed.netloc) == "klimadatastyrelsen.dk" and parsed.path.startswith(KDS_ARCHIVE_PREFIX):
        suffix = parsed.path[len(KDS_ARCHIVE_PREFIX):]
        if suffix.rstrip("/") not in KDS_UNMIGRATED_PATHS:
            return urlunparse(("https", "dmikg.dk", DMIKG_ARCHIVE_PREFIX + suffix, "", parsed.query, ""))
    return url


OIM_NAME = "Økonomi- og Indenrigsministeriet"
OIM_NEWS = "https://www.oim.dk/nyheder"
OEM_PREFIX = "https://oem.dk/nyheder/nyhedsarkiv/2026/"
# Kun verificerede flytninger. Flere rådgivere har samme overskrift, og
# den nye juni-adresse med den gamle titel tilhører en anden rådgiver.
OIM_MOVES = {
    "august/1-milliard-kroner-til-landets-mest-pressede-kommuner":
        "aug/1-milliard-kroner-til-landets-mest-pressede-kommuner",
    "august/ny-undersoegelse-viser-stor-tilfredshed-blandt-foraeldre-til-boern-i-dagtilbud":
        "aug/ny-undersoegelse-viser-stor-tilfredshed-blandt-foraeldre-til-boern-i-dagtilbud",
    "august/udnaevnelse-af-overvismand":
        "aug/jakob-roland-munch-udnaevnes-til-overvismand-og-morten-overgaard-ravn-udnaevnes-til-vismand",
    "december/kommunernes-skatter-for-2027":
        "nov/kommunernes-skatter-for-2027",
    "juli/udmelding-om-tilskud-og-udligning-for-2027-er-nu-sendt-ud-til-kommuner-og-regioner":
        "jul/udmelding-om-tilskud-og-udligning-for-2027-er-nu-sendt-ud-til-kommuner-og-regioner",
    "juni/aftale-om-regionernes-oekonomi-sikrer-markant-loeft-og-akutplan-for-boerne-og-ungepsykiatrien":
        "jun/aftale-om-regionernes-oekonomi-sikrer-markant-loeft-og-akutplan-for-boerne-og-ungepsykiatrien",
    "juni/mette-ejrnaes-fortsaetter-som-vismand":
        "jun/mette-ejrnaes-fortsaetter-som-vismand",
    "juni/ny-saerlig-raadgiver-morten":
        "jun/oekonomi-og-indenrigsministeren-ansaetter-saerlig-raadgiver-juni",
    "juni/oekonomi-og-indenrigsministeren-ansaetter-saerlig-raadgiver-trine":
        "jun/oekonomi-og-indenrigsministeren-ansaetter-saerlig-raadgiver",
    "juni/pia-olsen-dyhr-er-udnaevnt-som-ny-oekonomi-og-indenrigsminister":
        "jun/pia-olsen-dyhr-er-udnaevnt-som-ny-oekonomi-og-indenrigsminister",
    "juni/regeringen-og-kl-indgaar-aftale-om-markant-loeft-af-den-borgernaere-velfaerd":
        "jun/regeringen-og-kl-indgaar-aftale-om-markant-loeft-af-den-borgernaere-velfaerd",
    "maj/oekonomiske-udsigter-maj-2026":
        "maj/oekonomiske-udsigter-maj-2026",
    "november/ny-fordeling-af-sundhedskroner-til-landets-regioner-er-paa-plads":
        "nov/ny-fordeling-af-sundhedskroner-til-landets-regioner-er-paa-plads",
    "oktober/ny-rapport-fra-de-oekonomiske-raads-formandskab":
        "okt/ny-rapport-fra-de-oekonomiske-raads-formandskab",
    "oktober/oekonomi-og-indenrigsministeren-ansaetter-saerlig-raadgiver":
        "okt/oekonomi-og-indenrigsministeren-ansaetter-saerlig-raadgiver",
    "september/10-kommuner-faar-mulighed-for-at-aendre-skatten-i-2027":
        "sep/10-kommuner-faar-mulighed-for-at-aendre-skatten-i-2027",
    "september/der-bliver-ikke-omvalg-i-koebenhavn":
        "sep/der-bliver-ikke-omvalg-i-koebenhavn",
    "september/nyt-lovforslag-skal-sikre-et-mere-effektivt-og-haandfast-tilsyn-med-kommuner-og-regioner":
        "sep/nyt-lovforslag-skal-sikre-et-mere-effektivt-og-haandfast-tilsyn-med-kommuner-og-regioner",
    "september/regeringen-viderefoerer-eftersynet-af-ministeriernes-adfaerdsforudsaetninger":
        "sep/regeringen-viderefoerer-eftersynet-af-ministeriernes-adfaerdsforudsaetninger",
}
OIM_ORIGINALS = {f"{OIM_NEWS}/2026/{new}": OEM_PREFIX + old + "/" for old, new in OIM_MOVES.items()}

# Kun de to verificerede flytninger. Lokale nyheder er ikke en ny kilde.
NATUR_MOVES = {
    "https://naturstyrelsen.dk/nyheder/2026/november/" + slug:
    "https://naturstyrelsen.dk/kontakt-os-lokalt/lokale-nyheder/2026/december/" + slug
    for slug in (
        "vandreruter-og-eventyr-for-store-og-smaa-i-naturnationalpark-fussingoe",
        "julerute-i-naturnationalpark-fussingoe",
    )
}
NATUR_ORIGINALS = {new: old for old, new in NATUR_MOVES.items()}

# Medst. 088-26 erstatter 086-26. Begge findes fortsat i samme kildeliste.
MEDST_086 = ("https://medst.dk/nyheder/nyhedsarkiv/2026-1/december/"
             "cirkulaere-om-satsregulering-pr-1-januar-2027-for-tjenesterejser/")
MEDST_088 = MEDST_086.rstrip("/") + "-1/"


def canonical_url(url: str) -> str:
    normalized = normalize_url(url, keep_query=True)
    if not normalized:
        return ""
    if normalized.startswith(OIM_NEWS + "/2026/"):
        normalized = OIM_ORIGINALS.get(normalized.rstrip("/"), normalized)
    if normalized.startswith("https://naturstyrelsen.dk/"):
        normalized = NATUR_ORIGINALS.get(normalized.rstrip("/"), normalized)
    if normalized.rstrip("/") == MEDST_086[:-1]:
        normalized = MEDST_088
    parsed = urlparse(normalized)
    path = parsed.path.rstrip("/") + "/"
    netloc = parsed.netloc
    alias = CANONICAL_HOST_ALIASES.get(normalize_host(parsed.netloc))
    if alias:
        netloc = alias
    # Bevar den gamle interne identitet ved både domæne- og stiskift.
    migrated = urlparse(migrated_kds_url(normalized))
    if normalize_host(migrated.netloc) == "dmikg.dk" and migrated.path.startswith(DMIKG_ARCHIVE_PREFIX):
        netloc = "www.klimadatastyrelsen.dk"
        path = KDS_ARCHIVE_PREFIX + migrated.path[len(DMIKG_ARCHIVE_PREFIX):].rstrip("/") + "/"
    return urlunparse((parsed.scheme, netloc, path, "", parsed.query, ""))


def public_url_for_source(url: str, source: dict) -> str:
    """Omskriv en officiel origin-URL til kildens offentlige artikeladresse."""
    normalized = normalize_url(url, keep_query=True)
    parsed_normalized = urlparse(normalized)
    rewrites = source.get("public_path_rewrites", {})
    if isinstance(rewrites, dict):
        for old_prefix, new_prefix in rewrites.items():
            old_prefix = str(old_prefix)
            if parsed_normalized.path.casefold().startswith(old_prefix.casefold()):
                rewritten_path = str(new_prefix) + parsed_normalized.path[len(old_prefix):]
                normalized = normalize_url(
                    urlunparse((
                        parsed_normalized.scheme,
                        parsed_normalized.netloc,
                        rewritten_path,
                        "",
                        parsed_normalized.query,
                        "",
                    )),
                    keep_query=True,
                )
                parsed_normalized = urlparse(normalized)
                break
    public_origin = normalize_url(str(source.get("public_origin", "")), keep_query=False)
    if not normalized or not public_origin:
        return normalized
    parsed = parsed_normalized
    public = urlparse(public_origin)
    if not public.scheme or not public.netloc:
        return normalized
    return normalize_url(
        urlunparse((public.scheme, public.netloc, parsed.path, "", parsed.query, "")),
        keep_query=True,
    )


def source_fetch_url(url: str, source: dict) -> str:
    """Brug kun en udtrykkeligt konfigureret offentlig origin til hentning."""
    if source.get("fetch_public_origin") and same_source_site(url, source):
        return public_url_for_source(url, source)
    return url


def identity_title_key(title: str) -> str:
    """Stabil titelkerne til artikelidentitet uafhaengigt af URL/domaene."""
    value = unicodedata.normalize("NFKC", clean_text(title)).casefold()
    value = re.sub(r"^(?:pressemeddelelse|nyhed|aktuelt)\s*[:\-–—]\s*", "", value)
    value = re.sub(r"[^0-9a-zæøå]+", " ", value)
    words = re.sub(r"\s+", " ", value).strip().split()
    # De foerste ord er normalt stabile, selv hvis en rubrik efterfoelgende
    # faar en lille redaktionel tilfoejelse.
    return " ".join(words[:24])


def make_article_id(source: str, title: str, published: datetime) -> str:
    day = published.astimezone(timezone.utc).date().isoformat()
    basis = f"{clean_text(source).casefold()}|{day}|{identity_title_key(title)}"
    return "a6-" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def with_item_identity(item: Item, *, first_seen_at: datetime | None = None, article_id: str = "") -> Item:
    if item.source == "Medarbejder- og Kompetencestyrelsen" and item.url.rstrip("/") in (MEDST_086[:-1], MEDST_088[:-1]):
        item = replace(item, url=MEDST_088, published=datetime(2026, 12, 17, tzinfo=timezone.utc))
    seen = first_seen_at or item.first_seen_at or item.published
    seen = (seen if seen.tzinfo else seen.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    ident = article_id or item.article_id or make_article_id(item.source, item.title, item.published)
    return Item(item.source, item.title, item.url, item.published, item.description, ident, seen)


def ritzau_release_id(url: str) -> str:
    parsed = urlparse(url)
    if parsed.hostname != "via.ritzau.dk":
        return ""
    match = re.match(r"^/(?:pressemeddelelse|release)/([0-9]+)(?:/|$)", parsed.path)
    return match.group(1) if match else ""


def same_source_article_identity(a: Item, b: Item) -> bool:
    if a.source != b.source:
        return False
    if abs((a.published - b.published).total_seconds()) > 2 * 86400:
        return False
    release_a, release_b = ritzau_release_id(a.url), ritzau_release_id(b.url)
    if release_a and release_b:
        return release_a == release_b
    left, right = identity_title_key(a.title), identity_title_key(b.title)
    if not left or not right:
        return False
    if left == right:
        return True
    if min(len(left), len(right)) < 26:
        return False
    return difflib.SequenceMatcher(None, left, right).ratio() >= 0.965


def browser_seen_alias_ids(url: str) -> list[str]:
    """Returner tidligere URL-identiteter, saa domaeneskift ikke ser nye ud.

    Browseren fra aeldre Ministerienyt-versioner har gemt hash-ID'er af de
    davarende URL'er. Ved officielle domaeneskift inkluderer vi derfor de
    gamle og nye host-varianter som aliases uden at aendre det viste link.
    """
    normalized = normalize_url(url, keep_query=True)
    if not normalized:
        return []
    parsed = urlparse(normalized)
    host = normalize_host(parsed.netloc)
    path = parsed.path.rstrip("/") + "/"
    query = parsed.query
    variants: set[str] = set()

    migrated = urlparse(migrated_kds_url(normalized))
    if normalize_host(migrated.netloc) == "dmikg.dk" and migrated.path.startswith(DMIKG_ARCHIVE_PREFIX):
        suffix = migrated.path[len(DMIKG_ARCHIVE_PREFIX):].rstrip("/") + "/"
        for netloc, prefix in [
            ("klimadatastyrelsen.dk", KDS_ARCHIVE_PREFIX),
            ("www.klimadatastyrelsen.dk", KDS_ARCHIVE_PREFIX),
            ("dmikg.dk", DMIKG_ARCHIVE_PREFIX),
            ("www.dmikg.dk", DMIKG_ARCHIVE_PREFIX),
        ]:
            legacy = urlunparse((parsed.scheme, netloc, prefix + suffix, "", query, ""))
            variants.add(hashlib.sha256(legacy.encode("utf-8")).hexdigest())

    groups = []
    if host in {"trm.dk", "bltm.dk"}:
        groups = ["trm.dk", "www.trm.dk", "bltm.dk", "www.bltm.dk"]
    elif host == "foedevarestyrelsen.dk":
        groups = ["foedevarestyrelsen.dk", "www.foedevarestyrelsen.dk"]
    elif host in {"ism.dk", "skim.dk"}:
        groups = ["ism.dk", "www.ism.dk", "skim.dk", "www.skim.dk"]
    elif host in {"ufm.dk", "fudm.dk"}:
        groups = ["ufm.dk", "www.ufm.dk", "fudm.dk", "www.fudm.dk"]
    elif host in {"aeldremin.dk", "baebm.dk"}:
        groups = ["aeldremin.dk", "www.aeldremin.dk", "baebm.dk", "www.baebm.dk"]
    elif host in {"mgtp.dk", "mndv.dk"}:
        groups = ["mgtp.dk", "www.mgtp.dk", "mndv.dk", "www.mndv.dk"]

    for netloc in groups:
        legacy = urlunparse((parsed.scheme, netloc, path, "", query, ""))
        variants.add(hashlib.sha256(legacy.encode("utf-8")).hexdigest())

    primary = hashlib.sha256(canonical_url(url).encode("utf-8")).hexdigest()
    if primary:
        variants.add(primary)
    return sorted(variants)


def source_hosts(source: dict) -> set[str]:
    urls = [source.get("home_url", ""), *source.get("start_urls", []), *source.get("historical_start_urls", []), *source.get("sitemap_urls", [])]
    hosts = {normalize_host(urlparse(url).netloc) for url in urls if url}
    for value in source.get("extra_hosts", []):
        host = normalize_host(urlparse(value).netloc) if "://" in value else normalize_host(value)
        if host:
            hosts.add(host)
    return hosts


def source_origins(source: dict) -> set[str]:
    result: set[str] = set()
    for url in [source.get("home_url", ""), *source.get("start_urls", []), *source.get("historical_start_urls", [])]:
        parsed = urlparse(url)
        if parsed.scheme and parsed.netloc:
            result.add(urlunparse((parsed.scheme, parsed.netloc, "", "", "", "")))
    return result


def same_source_site(url: str, source: dict) -> bool:
    return normalize_host(urlparse(url).netloc) in source_hosts(source)


def plausible_published_date(dt: datetime) -> datetime | None:
    """Normalisér en publiceringsdato og afvis enhver dato i fremtiden.

    Ministerienyt viser kun allerede publicerede artikler. Derfor accepterer vi
    ikke planlagte udgivelsesdatoer eller datoer, som ved en fejl er hentet fra
    artikelteksten. En datoværdi uden tidszone behandles som UTC.
    """
    dt = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    if dt.year < 2000:
        return None
    if dt > datetime.now(timezone.utc):
        return None
    return dt


def parse_date_unchecked(value: str) -> datetime | None:
    """Parse de samme datoformater som parse_date, men uden fremtidsfilter.

    Bruges kun diagnostisk til at kunne skelne mellem "ingen sikker dato" og
    "en ellers sikker publiceringsdato ligger i fremtiden". Funktionen må ikke
    bruges til at godkende en artikel.
    """
    if not value:
        return None
    value = clean_text(value)

    match = re.search(
        r"\b(20\d{2}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?",
        value,
        flags=re.IGNORECASE,
    )
    if match:
        try:
            parsed = date_parser.parse(match.group(0))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        except Exception:
            pass

    match = re.search(
        r"\b(\d{1,2})\.?\s+(" + DANISH_MONTH_PATTERN + r")\.?,?\s+(20\d{2})\b",
        value.casefold(),
    )
    if match:
        try:
            return datetime(
                int(match.group(3)), DANISH_MONTHS[match.group(2)], int(match.group(1)), tzinfo=timezone.utc
            )
        except ValueError:
            return None

    match = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d{2})\b", value)
    if match:
        try:
            return datetime(int(match.group(3)), int(match.group(2)), int(match.group(1)), tzinfo=timezone.utc)
        except ValueError:
            return None

    english_month = re.search(
        r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b",
        value,
        flags=re.IGNORECASE,
    )
    if english_month and re.search(r"\b20\d{2}\b", value):
        try:
            parsed = date_parser.parse(value, dayfirst=True, fuzzy=True)
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        except Exception:
            pass
    return None


def future_date(value: str) -> datetime | None:
    parsed = parse_date_unchecked(value)
    if parsed and parsed > datetime.now(timezone.utc):
        return parsed
    return None


def parse_date(value: str) -> datetime | None:
    if not value:
        return None
    value = clean_text(value)

    # ISO-format, også med millisekunder og tidszone.
    match = re.search(
        r"\b(20\d{2}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?",
        value,
        flags=re.IGNORECASE,
    )
    if match:
        try:
            parsed = date_parser.parse(match.group(0))
            result = plausible_published_date(parsed)
            if result:
                return result
        except Exception:
            pass

    # Dansk månedsnavn: 3. juni 2026.
    match = re.search(
        r"\b(\d{1,2})\.?\s+(" + DANISH_MONTH_PATTERN + r")\.?,?\s+(20\d{2})\b",
        value.casefold(),
    )
    if match:
        try:
            return plausible_published_date(
                datetime(
                    int(match.group(3)),
                    DANISH_MONTHS[match.group(2)],
                    int(match.group(1)),
                    tzinfo=timezone.utc,
                )
            )
        except ValueError:
            return None

    # 03-06-2026, 03.06.2026 eller 03/06/2026.
    match = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d{2})\b", value)
    if match:
        try:
            return plausible_published_date(
                datetime(
                    int(match.group(3)),
                    int(match.group(2)),
                    int(match.group(1)),
                    tzinfo=timezone.utc,
                )
            )
        except ValueError:
            return None

    # RFC-datoer fra RSS/Atom, fx "Sat, 1 Aug 2026 09:00:00 +0200".
    english_month = re.search(
        r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b",
        value,
        flags=re.IGNORECASE,
    )
    if english_month and re.search(r"\b20\d{2}\b", value):
        try:
            parsed = date_parser.parse(value, dayfirst=True, fuzzy=True)
            return plausible_published_date(parsed)
        except Exception:
            pass
    return None

def parse_labeled_publication_date(value: str) -> datetime | None:
    """Læs kun en dato, når teksten eksplicit markerer den som publiceringsdato."""
    if not value:
        return None
    text = clean_text(value)
    month_names = DANISH_MONTH_PATTERN
    date_pattern = (
        rf"(\d{{1,2}}\.?\s+(?:{month_names})\.?,?\s+20\d{{2}}"
        r"|\d{1,2}[.\-/]\d{1,2}[.\-/]20\d{2}"
        r"|20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)"
    )
    match = re.search(
        rf"\b(?:publiceret|offentliggjort|udgivet|publiceringsdato)\b\s*(?:den\s*)?(?::|[-–—])?\s*{date_pattern}",
        text,
        flags=re.IGNORECASE,
    )
    return parse_date(match.group(1)) if match else None


def metadata_publication_dates(soup: BeautifulSoup) -> list[datetime]:
    """Returnér publiceringsdatoer fra sidens strukturerede, officielle metadata."""
    values: list[str] = []
    for key, value in [
        ("property", "article:published_time"),
        ("property", "og:published_time"),
        ("property", "cludo:DstPubReleaseDateTime"),
        ("name", "article:published_time"),
        ("itemprop", "datePublished"),
        ("name", "date"),
        ("name", "publish-date"),
        ("name", "manual-date"),
        ("name", "dcterms.date"),
    ]:
        for tag in soup.find_all("meta", attrs={key: value}):
            if tag.get("content"):
                values.append(str(tag["content"]))

    # Semantiske <time>-felter er metadata. Almindelige <time>-tags i brødteksten
    # bruges ikke, medmindre de tydeligt er markeret som publiceringsdato.
    for tag in soup.find_all("time"):
        attrs_text = " ".join(
            [
                str(tag.get("itemprop", "")),
                str(tag.get("class", "")),
                str(tag.get("id", "")),
                str(tag.get("aria-label", "")),
            ]
        ).casefold()
        nearby = clean_text(tag.parent.get_text(" ", strip=True) if tag.parent else "")[:350]
        is_publication_time = (
            "datepublished" in attrs_text
            or "publish" in attrs_text
            or "publiceret" in attrs_text
            or parse_labeled_publication_date(nearby) is not None
        )
        if not is_publication_time:
            continue
        if tag.get("datetime"):
            values.append(str(tag["datetime"]))
        else:
            values.append(tag.get_text(" ", strip=True))

    # JSON-LD: datePublished er førstevalg. dateCreated bruges kun som officiel
    # fallback, hvis siden ikke leverer datePublished.
    published_values: list[str] = []
    created_values: list[str] = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        stack = obj if isinstance(obj, list) else [obj]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                if current.get("datePublished"):
                    published_values.append(str(current["datePublished"]))
                if current.get("dateCreated"):
                    created_values.append(str(current["dateCreated"]))
                stack.extend(v for v in current.values() if isinstance(v, (dict, list)))
            elif isinstance(current, list):
                stack.extend(current)
    values.extend(published_values or created_values)

    result: list[datetime] = []
    for value in values:
        parsed = parse_date(value)
        if parsed:
            result.append(parsed)
    return result


def labeled_publication_date_from_soup(soup: BeautifulSoup) -> datetime | None:
    """Find en synlig 'Publiceret …'-dato uden at scanne artikelens brødtekst."""
    label_re = re.compile(r"\b(?:publiceret|offentliggjort|udgivet|publiceringsdato)\b", re.IGNORECASE)
    for text_node in soup.find_all(string=label_re):
        node = getattr(text_node, "parent", None)
        # GoBasic: en særskilt Publiceret-label efterfølges af et datofelt.
        # Accepter kun det direkte søskendefelt med eksplicit data-date.
        if node is not None and re.fullmatch(r"(?:publiceret|offentliggjort|udgivet|publiceringsdato)\s*:?[\s\xa0]*", clean_text(node.get_text(" ", strip=True)), flags=re.IGNORECASE):
            sibling = node.find_next_sibling()
            if sibling is not None and sibling.get("data-date"):
                parsed = parse_date(str(sibling["data-date"]))
                if parsed:
                    return parsed
        # Gå kun få niveauer op og accepter kun små metadata-lignende blokke.
        for _ in range(4):
            if node is None:
                break
            text = clean_text(node.get_text(" ", strip=True))
            if 0 < len(text) <= 500:
                parsed = parse_labeled_publication_date(text)
                if parsed:
                    return parsed
            node = getattr(node, "parent", None)
    return None


def exact_date_text(value: str) -> datetime | None:
    """Læs en tekst, kun hvis hele feltet i praksis er en dato.

    Bruges udelukkende i afgrænsede metadata-/kortområder. Det er derfor ikke
    en genvej til at scanne artikelens brødtekst for datoer.
    """
    if not value:
        return None
    value = clean_text(value)
    month_names = DANISH_MONTH_PATTERN
    weekday_prefix = r"(?:(?:mandag|tirsdag|onsdag|torsdag|fredag|lørdag|søndag)\s+den\s+)?"
    patterns = [
        weekday_prefix + rf"\d{{1,2}}\.?\s+(?:{month_names})\.?,?\s+20\d{{2}}(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{{1,2}}[.:]\d{{2}})?\.?$",
        weekday_prefix + r"\d{1,2}[./-]\d{1,2}[./-]20\d{2}(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{1,2}[.:]\d{2})?\.?$",
        weekday_prefix + r"20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$",
    ]
    if not any(re.fullmatch(pattern, value, flags=re.IGNORECASE) for pattern in patterns):
        return None
    return parse_date(value)


def header_publication_date_from_soup(soup: BeautifulSoup) -> datetime | None:
    """Læs en umærket datolinje umiddelbart før artikelens H1.

    Nogle officielle ministeriesider (fx svmn.dk) viser publiceringsdatoen som
    en selvstændig datolinje lige før overskriften, uden schema.org-metadata og
    uden ordet 'Publiceret'. Vi accepterer kun en dato, hvis hele tekstnoden er
    en dato og den ligger blandt de nærmeste tekstnoder FØR H1. Dermed kan en
    dato senere i brødteksten aldrig blive brugt som publiceringsdato.
    """
    h1 = soup.find("h1")
    if h1 is None:
        return None
    checked = 0
    for text_node in h1.find_all_previous(string=True):
        value = clean_text(str(text_node))
        if not value:
            continue
        checked += 1
        parsed = exact_date_text(value)
        if parsed:
            return parsed
        # Hold søgningen helt tæt på artikelhovedet; navigationsdatoer længere
        # oppe på siden må ikke kunne blive valgt.
        if checked >= 12:
            break
    return None


def after_header_publication_date_from_soup(
    soup: BeautifulSoup,
    max_text_nodes: int = 4,
) -> datetime | None:
    """Læs en ren datolinje i den afgrænsede artikelheader efter H1.

    Flere officielle ministeriesider viser publiceringsdatoen efter H1, men
    placerer en manchet, artikeltype eller anden kort metadata før selve datoen.
    Fallbacken er fortsat opt-in pr. kilde. Den accepterer kun en tekstnode,
    der *udelukkende* består af en dato, og den søger højst et konfigureret antal
    ikke-tomme tekstnoder efter H1. Dermed kan vi håndtere fx STM, KUM, MGTP,
    MSSB, MIM og BAEBM uden at genindføre vilkårlig scanning af brødteksten.
    """
    h1 = soup.find("h1")
    if h1 is None:
        return None
    try:
        max_text_nodes = max(1, min(int(max_text_nodes), 20))
    except Exception:
        max_text_nodes = 4
    checked = 0
    for text_node in h1.find_all_next(string=True):
        if h1 in getattr(text_node, "parents", []):
            continue
        value = clean_text(str(text_node))
        if not value:
            continue
        checked += 1
        parsed = exact_date_text(value)
        if parsed:
            return parsed
        if checked >= max_text_nodes:
            break
    return None


def plain_listing_date_from_node(node) -> datetime | None:
    """Læs en ren datolinje fra ét officielt nyhedskort.

    Denne fallback er opt-in pr. kilde og bruges fx på kum.dk, hvor datoen står
    i samme kort som overskrift/manchet, men uden 'Publiceret'-label. Vi ser kun
    efter tekstnoder, der udelukkende består af en dato.
    """
    for text_node in node.find_all(string=True):
        parsed = exact_date_text(str(text_node))
        if parsed:
            return parsed
    return None


def configured_article_date_values(soup: BeautifulSoup, source: dict | None) -> list[str]:
    """Læs kun datofelter, som er udtrykkeligt godkendt for den konkrete kilde."""
    if not source:
        return []
    selectors = source.get("article_date_selectors", [])
    if isinstance(selectors, str):
        selectors = [selectors]
    values: list[str] = []
    for selector in selectors:
        try:
            nodes = soup.select(str(selector))
        except Exception:
            continue
        for node in nodes:
            value = next(
                (
                    str(node.get(attribute, ""))
                    for attribute in ("data-date", "datetime", "content")
                    if node.get(attribute)
                ),
                node.get_text(" ", strip=True),
            )
            if clean_text(value):
                values.append(value)
    return values


def date_from_soup(soup: BeautifulSoup, source: dict | None = None) -> datetime | None:
    """Find artikelens publiceringsdato uden at læse vilkårlige brødtekstdatoer.

    Prioritet:
    1) officielle strukturerede metadata (article:published_time, datePublished osv.)
    2) en synlig dato eksplicit markeret 'Publiceret', 'Udgivet' mv.
    3) kun for opt-in-kilder: en ren datolinje helt tæt på artikelens H1
       (før H1 eller, for særskilt godkendte layouts, umiddelbart efter H1)

    Der er bevidst ingen fallback til hele sidens tekst.
    """
    metadata_dates = metadata_publication_dates(soup)
    if metadata_dates:
        return metadata_dates[0]
    for value in configured_article_date_values(soup, source):
        parsed = parse_date(value)
        if parsed:
            return parsed
    labeled = labeled_publication_date_from_soup(soup)
    if labeled:
        return labeled
    if source and source.get("allow_unlabeled_header_date"):
        header_date = header_publication_date_from_soup(soup)
        if header_date:
            return header_date
    if source and source.get("allow_unlabeled_after_h1_date"):
        after_header_date = after_header_publication_date_from_soup(
            soup, source.get("after_h1_date_max_text_nodes", 4)
        )
        if after_header_date:
            return after_header_date
    return None


def date_from_listing_node(node, source: dict | None = None) -> datetime | None:
    """Læs publiceringsdato fra et afgrænset officielt nyhedskort."""
    metadata_dates = metadata_publication_dates(node)
    if metadata_dates:
        return metadata_dates[0]
    labeled = parse_labeled_publication_date(clean_text(node.get_text(" ", strip=True)))
    if labeled:
        return labeled
    # Et <time datetime> i en liste er i sig selv semantisk metadata og ikke
    # artikelbrødtekst. Det må derfor bruges som næste listing-fallback.
    for tag in node.find_all("time"):
        value = str(tag.get("datetime", "")) or tag.get_text(" ", strip=True)
        parsed = parse_date(value)
        if parsed:
            return parsed
    # GoBasic-arkiver leverer publiceringstidspunktet i et data-date-felt på
    # resultatkortet, svarende til et semantisk <time datetime>-felt.
    for tag in node.select("[data-date]"):
        parsed = parse_date(str(tag.get("data-date", "")))
        if parsed:
            return parsed
    if source and source.get("allow_plain_listing_date"):
        return plain_listing_date_from_node(node)
    return None


def trusted_future_publication_date_from_soup(
    soup: BeautifulSoup,
    source: dict | None = None,
) -> datetime | None:
    """Find kun en FREMTIDIG dato i de samme sikre felter som date_from_soup.

    Funktionen er diagnostik til afvisningsloggen. Den scanner aldrig den
    egentlige artikelbrødtekst for vilkårlige datoer.
    """
    raw_values: list[str] = []
    raw_values.extend(configured_article_date_values(soup, source))
    for key, value in [
        ("property", "article:published_time"),
        ("property", "og:published_time"),
        ("name", "article:published_time"),
        ("itemprop", "datePublished"),
        ("name", "date"),
        ("name", "publish-date"),
        ("name", "dcterms.date"),
    ]:
        for tag in soup.find_all("meta", attrs={key: value}):
            if tag.get("content"):
                raw_values.append(str(tag["content"]))

    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        stack = obj if isinstance(obj, list) else [obj]
        published_values: list[str] = []
        created_values: list[str] = []
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                if current.get("datePublished"):
                    published_values.append(str(current["datePublished"]))
                if current.get("dateCreated"):
                    created_values.append(str(current["dateCreated"]))
                stack.extend(v for v in current.values() if isinstance(v, (dict, list)))
            elif isinstance(current, list):
                stack.extend(current)
        raw_values.extend(published_values or created_values)

    label_re = re.compile(r"\b(?:publiceret|offentliggjort|udgivet|publiceringsdato)\b", re.IGNORECASE)
    month_names = DANISH_MONTH_PATTERN
    date_pattern = (
        rf"(\d{{1,2}}\.?\s+(?:{month_names})\.?,?\s+20\d{{2}}"
        r"|\d{1,2}[.\-/]\d{1,2}[.\-/]20\d{2}"
        r"|20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)"
    )
    for text_node in soup.find_all(string=label_re):
        node = getattr(text_node, "parent", None)
        for _ in range(4):
            if node is None:
                break
            value = clean_text(node.get_text(" ", strip=True))
            if 0 < len(value) <= 500:
                match = re.search(
                    rf"\b(?:publiceret|offentliggjort|udgivet|publiceringsdato)\b\s*(?:den\s*)?(?::|[-–—])?\s*{date_pattern}",
                    value,
                    flags=re.IGNORECASE,
                )
                if match:
                    raw_values.append(match.group(1))
            node = getattr(node, "parent", None)

    if source and source.get("allow_unlabeled_header_date"):
        h1 = soup.find("h1")
        if h1 is not None:
            checked = 0
            for text_node in h1.find_all_previous(string=True):
                value = clean_text(str(text_node))
                if not value:
                    continue
                checked += 1
                month_names = DANISH_MONTH_PATTERN
                patterns = [
                    rf"^\d{{1,2}}\.?\s+(?:{month_names})\.?,?\s+20\d{{2}}(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{{1,2}}[.:]\d{{2}})?$",
                    r"^\d{1,2}[./-]\d{1,2}[./-]20\d{2}(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{1,2}[.:]\d{2})?$",
                    r"^20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$",
                ]
                if any(re.fullmatch(pattern, value, flags=re.IGNORECASE) for pattern in patterns):
                    raw_values.append(value)
                if checked >= 12:
                    break

    if source and source.get("allow_unlabeled_after_h1_date"):
        h1 = soup.find("h1")
        if h1 is not None:
            checked = 0
            try:
                max_nodes = max(1, min(int(source.get("after_h1_date_max_text_nodes", 4)), 20))
            except Exception:
                max_nodes = 4
            month_names = DANISH_MONTH_PATTERN
            patterns = [
                rf"^\d{{1,2}}\.?\s+(?:{month_names})\.?,?\s+20\d{{2}}(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{{1,2}}[.:]\d{{2}})?$",
                r"^\d{1,2}[./-]\d{1,2}[./-]20\d{2}(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{1,2}[.:]\d{2})?$",
                r"^20\d{2}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$",
            ]
            for text_node in h1.find_all_next(string=True):
                if h1 in getattr(text_node, "parents", []):
                    continue
                value = clean_text(str(text_node))
                if not value:
                    continue
                checked += 1
                if any(re.fullmatch(pattern, value, flags=re.IGNORECASE) for pattern in patterns):
                    raw_values.append(value)
                if checked >= max_nodes:
                    break

    futures = [future_date(value) for value in raw_values]
    futures = [value for value in futures if value]
    return min(futures) if futures else None


def trusted_future_publication_date_from_context(context: str, source: dict) -> datetime | None:
    """Diagnostisk fremtidsdato fra et afgrænset listing-kort."""
    text = clean_text(context)
    if not text:
        return None
    # Mærket publiceringsdato er altid sikker metadata.
    label_match = re.search(
        r"\b(?:publiceret|offentliggjort|udgivet|publiceringsdato)\b.{0,60}?"
        r"(\d{1,2}[./-]\d{1,2}[./-]20\d{2}|\d{1,2}\.?\s+(?:"
        + DANISH_MONTH_PATTERN
        + r")\.?,?\s+20\d{2}|20\d{2}-\d{2}-\d{2})",
        text,
        flags=re.IGNORECASE,
    )
    if label_match:
        future = future_date(label_match.group(1))
        if future:
            return future

    if source.get("allow_plain_listing_date"):
        # Context kommer fra ét afgrænset nyhedskort; find dato-tokenet, men kun
        # på kilder hvor denne fallback eksplicit er godkendt.
        patterns = [
            r"\b\d{1,2}[./-]\d{1,2}[./-]20\d{2}\b",
            r"\b\d{1,2}\.?\s+(?:" + DANISH_MONTH_PATTERN + r")\.?,?\s+20\d{2}\b",
            r"\b20\d{2}-\d{2}-\d{2}\b",
        ]
        for pattern in patterns:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                future = future_date(match.group(0))
                if future:
                    return future
    return None


def strip_source_title_suffix(value: str, source: dict | None = None) -> str:
    """Fjern et eksplicit godkendt sitenavn fra slutningen af en rubrik."""
    title = clean_text(value)
    suffixes = (source or {}).get("title_suffixes", [])
    if isinstance(suffixes, str):
        suffixes = [suffixes]
    for raw_suffix in suffixes:
        suffix = clean_text(str(raw_suffix))
        if suffix and title.casefold().endswith(suffix.casefold()):
            candidate = clean_text(title[:-len(suffix)])
            if candidate and not is_generic_title(candidate):
                return candidate
    return title


def title_from_soup(soup: BeautifulSoup, source: dict | None = None) -> str:
    """Find den egentlige artikeloverskrift.

    Nogle ministeriesider bruger ministeriets navn som ``og:title`` på alle
    artikler. En meningsfuld H1 er derfor førstevalg. Hvis H1 er generisk
    (fx blot "Nyhed"), falder vi tilbage til OpenGraph/Twitter/title.
    """
    h1 = soup.find("h1")
    h1_title = strip_source_title_suffix(
        h1.get_text(" ", strip=True) if h1 else "", source
    )
    source_name = clean_text(str((source or {}).get("name", "")))
    if h1_title and not is_generic_title(h1_title):
        if not source_name or h1_title.casefold() != source_name.casefold():
            return h1_title

    for attrs in ({"property": "og:title"}, {"name": "twitter:title"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            value = strip_source_title_suffix(str(tag["content"]), source)
            if value and (not source_name or value.casefold() != source_name.casefold()):
                return value
    if h1_title:
        return h1_title
    return strip_source_title_suffix(
        soup.title.get_text(" ", strip=True) if soup.title else "", source
    )


def strip_leading_publication_date(value: str) -> str:
    """Fjern publiceringsmetadata fra starten af en manchet/brødtekst.

    Datoen vises allerede separat på nyhedskortet. Funktionen er bevidst
    begrænset til starten af teksten, så datoer inde i den egentlige artikel
    ikke fjernes. Den køres også ved HTML-rendering, så gamle poster i
    archive.json bliver rettet uden at arkivet skal slettes.
    """
    text = clean_text(value)
    if not text:
        return ""

    month_names = DANISH_MONTH_PATTERN
    date_pattern = (
        rf"(?:\d{{1,2}}\.?\s+(?:{month_names})\.?,?\s+20\d{{2}}"
        r"|\d{1,2}[.\-/]\d{1,2}[.\-/]20\d{2}"
        r"|20\d{2}-\d{2}-\d{2})"
    )
    prefix_pattern = (
        r"(?:(?:pressemeddelelse|nyhed)(?:\s*-\s*ligestilling)?\s*(?:[/|–—-]\s*)?)?"
        r"(?:(?:publiceret|offentliggjort|udgivet|opdateret|senest\s+opdateret)"
        r"\s*(?:den\s*)?(?::|[-–—])?\s*)?"
    )
    time_pattern = r"(?:\s*(?:kl\.?|klokken)\s*\d{1,2}(?::|\.)\d{2})?"
    trailing_separator = r"\s*(?:[|/–—:-]\s*)?"

    # Højst et par runder er nødvendige, fx hvis både type og dato gentages.
    for _ in range(3):
        updated = re.sub(
            rf"^{prefix_pattern}{date_pattern}{time_pattern}{trailing_separator}",
            "",
            text,
            count=1,
            flags=re.IGNORECASE,
        ).strip()
        if updated == text:
            break
        text = updated
    return clean_text(text)


def tidy_description_text(value: str, title: str = "") -> str:
    """Rens en manchet eller det første brødtekstafsnit fra en artikelside."""
    text = strip_leading_publication_date(value)
    if not text:
        return ""

    if title and text.casefold().startswith(title.casefold()):
        text = text[len(title) :].lstrip(" .:–—-/")

    # Datoen kan stå umiddelbart efter en gentaget overskrift.
    text = strip_leading_publication_date(text)
    return clean_text(text)


def is_boilerplate_description(value: str) -> bool:
    """Genkend kendt sidetekst, som ikke beskriver den konkrete artikel."""
    folded = clean_text(value).casefold()
    return any(
        folded.startswith(prefix)
        for prefix in (
            "kulturministeriets væsentligste opgaver består i ministerrådgivning",
            "indholdet på denne side er leveret af ",
            "indholdet er leveret af ",
            "indholdet på denne side vedrører regeringen ",
            "indholdet vedrører regeringen ",
        )
    ) or bool(re.match(r"^kontakt .+ for yderligere oplysninger(?: her)?\.?$", folded))


def useful_description(value: str, title: str = "") -> str:
    text = tidy_description_text(value, title)
    if len(text) < 40:
        return ""
    folded = text.casefold()
    if title and folded == title.casefold():
        return ""
    if any(
        folded.startswith(prefix)
        for prefix in (
            "vi bruger cookies",
            "denne hjemmeside bruger cookies",
            "gå til sidens indhold",
            "beskæftigelsesministeriet nyheder",
        )
    ):
        return ""
    if is_boilerplate_description(text):
        return ""
    return text[:900]


def description_from_soup(
    soup: BeautifulSoup,
    title: str = "",
    selectors: Iterable[str] | None = None,
) -> str:
    """Find en kort, læsbar manchet eller begyndelsen af brødteksten.

    Nogle ministeriesider har ingen brugbar meta-description. Derfor søger vi
    også i JSON-LD, manchet-/lead-felter og de første afsnit efter H1. Når en
    kilde har egne selectors, prioriteres sidens synlige tekst før metadata.
    Det er især nødvendigt på bm.dk's pressemeddelelser.
    """
    scope = soup.find("main") or soup.find("article") or soup

    def from_selectors(values: Iterable[str]) -> str:
        seen_nodes: set[int] = set()
        for selector in values:
            try:
                nodes = scope.select(selector)
            except Exception:
                continue
            for node in nodes:
                marker = id(node)
                if marker in seen_nodes:
                    continue
                seen_nodes.add(marker)
                candidate = useful_description(node.get_text(" ", strip=True), title)
                if candidate:
                    return candidate
        return ""

    configured = list(selectors or [])
    if configured:
        candidate = from_selectors(configured)
        if candidate:
            return candidate

        h1 = scope.find("h1")
        if h1:
            for paragraph in h1.find_all_next("p", limit=16):
                if scope is not soup and paragraph not in scope.descendants:
                    break
                candidate = useful_description(paragraph.get_text(" ", strip=True), title)
                if candidate:
                    return candidate

    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        stack = obj if isinstance(obj, list) else [obj]
        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                for field in ("description", "articleBody"):
                    if current.get(field):
                        candidate = useful_description(str(current[field]), title)
                        if candidate:
                            return candidate
                stack.extend(v for v in current.values() if isinstance(v, (dict, list)))
            elif isinstance(current, list):
                stack.extend(current)

    for attrs in (
        {"property": "og:description"},
        {"name": "description"},
        {"name": "twitter:description"},
    ):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            candidate = useful_description(str(tag["content"]), title)
            if candidate:
                return candidate

    preferred = [
        ".manchet",
        ".lead",
        ".intro",
        ".teaser",
        ".article__lead",
        ".article__intro",
        ".article-summary",
        ".page-intro",
        '[class*="manchet"]',
        '[class*="lead"]',
        '[class*="intro"]',
    ]
    candidate = from_selectors(preferred)
    if candidate:
        return candidate

    h1 = scope.find("h1")
    if h1:
        for paragraph in h1.find_all_next("p", limit=16):
            if scope is not soup and paragraph not in scope.descendants:
                break
            candidate = useful_description(paragraph.get_text(" ", strip=True), title)
            if candidate:
                return candidate

    for paragraph in scope.find_all("p"):
        candidate = useful_description(paragraph.get_text(" ", strip=True), title)
        if candidate:
            return candidate
    return ""

def article_targets_in_node(node, base_url: str, source: dict) -> set[str]:
    result: set[str] = set()
    for link in node.find_all("a", href=True):
        target = normalize_url(urljoin(base_url, str(link["href"])), keep_query=True)
        if target and looks_like_article(target, source):
            result.add(canonical_url(target))
    return result


def listing_context_node(anchor, target: str, base_url: str, source: dict):
    """Find det mindste kort, som indeholder både artiklen og dens dato.

    Flere ministeriesider – især kum.dk – har ét link omkring overskriften og
    et andet link omkring manchetten. Det gamle udtræk kunne derfor bruge
    manchetten som overskrift og et tal i teksten som årstal. Her går vi op i
    DOM-træet, indtil vi finder det fælles artikelkort med en rigtig dato.
    """
    target_key = canonical_url(target)
    fallback = None
    # Nogle arkiver (bl.a. Domstolene og Rigsarkivet) bruger selve <a>-tagget
    # som komplet nyhedskort med dato, rubrik og manchet. Afgræns det først,
    # så et fælles parent-element ikke får første korts rubrik på alle links.
    anchor_text = clean_text(anchor.get_text(" ", strip=True))
    anchor_target = canonical_url(
        normalize_url(urljoin(base_url, str(anchor.get("href", ""))), keep_query=True)
    )
    if (
        anchor_target == target_key
        and 10 <= len(anchor_text) <= 5000
        and parse_date(anchor_text)
    ):
        return anchor
    for node in anchor.parents:
        if getattr(node, "name", None) not in {"article", "li", "div", "section", "tr"}:
            continue
        text = clean_text(node.get_text(" ", strip=True))
        if not (10 <= len(text) <= 5000):
            continue
        targets = article_targets_in_node(node, base_url, source)
        if target_key not in targets or len(targets) > 2:
            continue
        if fallback is None:
            fallback = node
        if parse_date(text):
            return node
    return fallback or anchor.parent or anchor


def heading_title_in_node(node, target: str, base_url: str) -> str:
    target_key = canonical_url(target)
    for heading in node.find_all(["h1", "h2", "h3", "h4", "h5"]):
        link = heading.find("a", href=True)
        if link:
            linked = canonical_url(normalize_url(urljoin(base_url, str(link["href"])), keep_query=True))
            if linked != target_key:
                continue
        title = clean_text(heading.get_text(" ", strip=True))
        if not is_generic_title(title):
            return title
    return ""


def listing_description(node, target: str, base_url: str, title: str) -> str:
    target_key = canonical_url(target)
    choices: list[str] = []
    for link in node.find_all("a", href=True):
        linked = canonical_url(normalize_url(urljoin(base_url, str(link["href"])), keep_query=True))
        if linked != target_key:
            continue
        text = clean_text(link.get_text(" ", strip=True))
        if not text or text.casefold() == title.casefold() or is_generic_title(text):
            continue
        if 25 <= len(text) <= 1200:
            choices.append(text)
    for paragraph in node.find_all("p"):
        text = clean_text(paragraph.get_text(" ", strip=True))
        if text and text.casefold() != title.casefold() and 25 <= len(text) <= 1200:
            choices.append(text)
    if not choices:
        return ""
    # En manchet er typisk længere end overskriften, men kortere end hele kortet.
    return max(choices, key=len)[:900]


def listing_fields(anchor, target: str, base_url: str, source: dict) -> tuple[str, str, datetime | None, int]:
    if normalize_host(urlparse(target).netloc) == "dst.dk" and re.fullmatch(r"/nyt/\d+/?", urlparse(target).path):
        # Perioden i rubrik og manchet er ofte IKKE udgivelsesdatoen.
        # Brug udelukkende den tilhørende udgivelsesrækkes datofelt.
        row = anchor.find_parent(class_="release-row")
        field = row.select_one(".rel-type-date") if row else None
        match = re.fullmatch(r"Nyt fra Danmarks Statistik\s*/\s*(\d{1,2}\.\d{1,2}\.20\d{2})",
                             clean_text(field.get_text(" ", strip=True))) if field else None
        published = parse_date(match.group(1)) if match else None
        if published:
            lead = row.select_one(".flash-text")
            return (clean_text(anchor.get_text(" ", strip=True)),
                    clean_text(lead.get_text(" ", strip=True)) if lead else "", published, 3)
    node = listing_context_node(anchor, target, base_url, source)
    title = heading_title_in_node(node, target, base_url)
    priority = 3 if title else 1
    if not title:
        title = clean_text(anchor.get_text(" ", strip=True))
        if getattr(anchor.parent, "name", "") in {"h1", "h2", "h3", "h4", "h5"}:
            priority = 3
    description = listing_description(node, target, base_url, title)
    published = date_from_listing_node(node, source)
    return title, description, published, priority


class ConnectionBudgetAdapter(HTTPAdapter):
    """Efter én forbindelsestimeout bruges andre værter resten af forsøget."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.unreachable_origins: set[tuple[str, str]] = set()

    def send(self, request, **kwargs):
        parsed = urlparse(request.url or "")
        origin = (parsed.scheme, parsed.netloc.casefold())
        if origin in self.unreachable_origins:
            raise requests.exceptions.ConnectTimeout(
                f"Connect timeout: {parsed.hostname} blev allerede forsøgt i denne kildehentning."
            )
        try:
            return super().send(request, **kwargs)
        except requests.exceptions.ConnectTimeout:
            self.unreachable_origins.add(origin)
            raise


def create_session(*, fast: bool = False) -> requests.Session:
    # Den hyppige kørsel har allerede genforsøg på kildeniveau. Undgå at
    # gange hvert forsøg op med skjulte HTTP-genforsøg og lange Retry-After-pauser.
    retry = Retry(total=0, respect_retry_after_header=False, raise_on_status=False) if fast else Retry(
        total=2,
        connect=2,
        read=2,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD"}),
        raise_on_status=False,
    )
    adapter_type = ConnectionBudgetAdapter if fast else HTTPAdapter
    adapter = adapter_type(max_retries=retry, pool_connections=10, pool_maxsize=10)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "da,en;q=0.7"})
    return session


def fetch(
    session: requests.Session,
    url: str,
    *,
    read_timeout: float | None = None,
) -> requests.Response:
    effective_read_timeout = READ_TIMEOUT if read_timeout is None else max(READ_TIMEOUT, min(float(read_timeout), 60.0))
    response = session.get(url, timeout=(CONNECT_TIMEOUT, effective_read_timeout), allow_redirects=True)
    response.raise_for_status()
    if REQUEST_DELAY_SECONDS:
        time.sleep(REQUEST_DELAY_SECONDS)
    return response


def html_soup(response: requests.Response) -> BeautifulSoup:
    """Prøv UTF-8 ved HTML-svar uden HTTP-tegnsæt, som requests ellers læser som latin-1."""
    content = getattr(response, "content", None)
    content_type = getattr(response, "headers", {}).get("Content-Type", "")
    if isinstance(content, bytes) and not re.search(r"\bcharset\s*=", content_type, re.I):
        try:
            return BeautifulSoup(content.decode("utf-8-sig"), "html.parser")
        except UnicodeDecodeError:
            pass
    return BeautifulSoup(response.text, "html.parser")


def append_error(status: SourceStatus, message: str) -> None:
    message = clean_text(message)
    if message and len(status.errors or []) < MAX_ERROR_MESSAGES_PER_SOURCE:
        assert status.errors is not None
        status.errors.append(message[:400])


def is_rate_limit_error(exc: Exception | str) -> bool:
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) == 429:
        return True
    message = clean_text(str(exc)).casefold()
    return "429" in message or "too many requests" in message or "too many 429" in message


def record_rejection(
    source: str,
    title: str,
    url: str,
    reason: str,
    *,
    discovered_by: str = "",
    detail: str = "",
    detected_date: datetime | None = None,
) -> None:
    normalized_url = normalize_url(url, keep_query=True) or url
    key = (source, canonical_url(normalized_url) or normalized_url, reason)
    entry = {
        "source": source,
        "title": clean_text(title),
        "url": normalized_url,
        "reason": reason,
        "reason_da": REJECTION_REASON_DA.get(reason, reason),
        "discovered_by": discovered_by,
        "detail": clean_text(detail)[:500],
    }
    if detected_date:
        entry["detected_date"] = detected_date.astimezone(timezone.utc).isoformat()
    existing = REJECTED_CANDIDATES.get(key)
    if existing:
        # Bevar mest informative titel/detalje og kombiner fundmetoder.
        if len(entry["title"]) > len(existing.get("title", "")):
            existing["title"] = entry["title"]
        if len(entry["detail"]) > len(existing.get("detail", "")):
            existing["detail"] = entry["detail"]
        methods = [m for m in (existing.get("discovered_by", "") + "+" + discovered_by).split("+") if m]
        existing["discovered_by"] = "+".join(dict.fromkeys(methods))
        if detected_date and not existing.get("detected_date"):
            existing["detected_date"] = detected_date.astimezone(timezone.utc).isoformat()
        return
    REJECTED_CANDIDATES[key] = entry


def save_rejection_log(path: Path) -> None:
    entries = sorted(
        REJECTED_CANDIDATES.values(),
        key=lambda entry: (entry.get("reason", ""), entry.get("source", ""), entry.get("title", "")),
    )
    counts = Counter(entry.get("reason", "unknown") for entry in entries)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "Diagnostik fra seneste crawl. Filen publiceres ikke på GitHub Pages.",
        "total_rejected": len(entries),
        "summary_by_reason": dict(sorted(counts.items())),
        "rejected": entries,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def path_has_archive_year(url: str) -> bool:
    return bool(re.search(r"/(?:20)?26(?:/|$)", urlparse(url).path))


def explicit_archive_year(url: str) -> int | None:
    """Returnér et eksplicit firecifret år som sit eget URL-stisegment."""
    match = re.search(r"/(20\d{2})(?:/|$)", urlparse(url).path)
    return int(match.group(1)) if match else None


def publication_date_from_url_path(url: str) -> datetime | None:
    """Brug kun en dato, når URL-stien entydigt slutter med /YYYY/MM/DD."""
    match = re.search(r"/(20\d{2})/(\d{1,2})/(\d{1,2})/?$", urlparse(url).path)
    if not match:
        return None
    try:
        return datetime(*(int(part) for part in match.groups()), tzinfo=timezone.utc)
    except ValueError:
        return None


def looks_like_article(url: str, source: dict) -> bool:
    url = normalize_url(url, keep_query=True)
    if not url or not same_source_site(url, source):
        return False
    parsed = urlparse(url)
    lowered_path = parsed.path.casefold()
    if any(lowered_path.endswith(ext) for ext in BAD_EXTENSIONS):
        return False

    prefixes = source.get("article_prefixes", [])
    if prefixes and not any(lowered_path.startswith(prefix.casefold().rstrip("/") + "/") for prefix in prefixes):
        return False

    article_url_regex = clean_text(str(source.get("article_url_regex", "")))
    if article_url_regex:
        try:
            path_and_query = parsed.path + (("?" + parsed.query) if parsed.query else "")
            if not re.search(article_url_regex, path_and_query, flags=re.IGNORECASE):
                return False
        except re.error:
            return False

    article_exclude_regex = clean_text(str(source.get("article_exclude_regex", "")))
    if article_exclude_regex:
        try:
            path_and_query = parsed.path + (("?" + parsed.query) if parsed.query else "")
            if re.search(article_exclude_regex, path_and_query, flags=re.IGNORECASE):
                return False
        except re.error:
            return False

    segments = [segment for segment in parsed.path.split("/") if segment]
    if not segments:
        return False
    last = segments[-1].casefold()
    if last in SKIP_SEGMENTS or last.endswith(("-rss", "-feed")) or re.fullmatch(r"20\d{2}", last):
        return False
    if last in DANISH_MONTHS or re.fullmatch(r"(?:jan|feb|mar|apr|jun|jul|aug|sep|okt|nov|dec)", last):
        return False
    if len(segments) > 1:
        parent = segments[-2].casefold()
        if parent in {"page", "side"} and last.isdecimal():
            return False
        if re.fullmatch(r"20\d{2}", parent) and re.fullmatch(r"0?[1-9]|1[0-2]", last):
            return False
    # En officiel artikel kan have både en kort forkortelse og et tal som
    # sidste stisegment. Brug kildegrænserne og de kendte arkivruter ovenfor.
    return True


def is_generic_title(title: str) -> bool:
    folded = clean_text(title).casefold().strip(" .:–—-→↗")
    return not folded or folded in GENERIC_LINK_TITLES or len(folded) < 6


def is_generic_item_title(title: str, source_name: str) -> bool:
    """Genkend både generiske linktekster og en fejlagtig titel lig kildenavnet."""
    folded_title = clean_text(title).casefold().strip(" .:–—-→↗")
    folded_source = clean_text(source_name).casefold().strip(" .:–—-→↗")
    return is_generic_title(title) or bool(folded_source and folded_title == folded_source)


def merge_candidate(existing: Candidate | None, new: Candidate) -> Candidate:
    if existing is None:
        return new
    title = existing.title
    title_priority = existing.title_priority
    if (
        new.title_priority > title_priority
        or (is_generic_title(title) and not is_generic_title(new.title))
        or (
            new.title_priority == title_priority
            and not is_generic_title(new.title)
            and len(title) > 220
            and len(new.title) < len(title)
        )
    ):
        title = new.title
        title_priority = new.title_priority
    context = new.context if len(new.context) > len(existing.context) else existing.context
    published = existing.published or new.published
    discovered_by = existing.discovered_by
    if new.discovered_by not in discovered_by.split("+"):
        discovered_by += "+" + new.discovered_by
    return Candidate(existing.url, title, context, published, discovered_by, title_priority)


def discovered_feed_urls(soup: BeautifulSoup, base_url: str) -> list[str]:
    result: list[str] = []
    for link in soup.find_all("link", href=True):
        rel = " ".join(link.get("rel", [])).casefold()
        mime = str(link.get("type", "")).casefold()
        if "alternate" in rel and any(token in mime for token in ("rss", "atom", "xml")):
            result.append(normalize_url(urljoin(base_url, str(link["href"])), keep_query=True))
    return [url for url in result if url]


def listing_link_candidate(anchor, target: str, current_url: str, source: dict) -> bool:
    if source.get("disable_listing_pagination"):
        return False
    target = normalize_url(target, keep_query=True)
    if not target or not same_source_site(target, source) or looks_like_article(target, source):
        return False
    if canonical_url(target) == canonical_url(current_url):
        return False

    text = clean_text(anchor.get_text(" ", strip=True)).casefold()
    rel_tokens = {clean_text(str(value)).casefold() for value in anchor.get("rel", [])}
    class_tokens = {clean_text(str(value)).casefold() for value in anchor.get("class", [])}
    parsed = urlparse(target)
    query_keys = {key.casefold() for key, _ in parse_qsl(parsed.query, keep_blank_values=True)}
    path = parsed.path.casefold()

    next_like = (
        text in {"næste", "naeste", "next", "›", "»", ">", "flere", "flere nyheder", "ældre", "aeldre", "older"}
        or "flere nyheder" in text
        or "næste" in text
        or "naeste" in text
        or "next" in rel_tokens
        or any(token.endswith("--next") or token.endswith("-next") for token in class_tokens)
    )
    if source.get("pagination_next_only"):
        return next_like
    if next_like:
        return True
    if re.fullmatch(r"\d{1,3}", text):
        return True
    if query_keys & PAGINATION_QUERY_KEYS:
        return True
    if re.search(r"/(?:page|side)/\d+/?$", path):
        return True
    if (text.isdigit() and int(text) in active_archive_years()) or path_has_archive_year(target):
        return True

    configured = {canonical_url(url) for url in [*source.get("start_urls", []), *source.get("historical_start_urls", [])]}
    return canonical_url(target) in configured


def gobasic_search_response(session: requests.Session, endpoint: str, payload: dict,
                           headers: dict, status: SourceStatus) -> requests.Response:
    """GoBasic-søgning er læsende: genforsøg én gang ved et kort netværksudfald."""
    for attempt in range(2):
        try:
            response = session.post(endpoint, json=payload, headers=headers,
                                    timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            transient = isinstance(exc, (requests.Timeout, requests.ConnectionError)) or (
                getattr(getattr(exc, "response", None), "status_code", None) in {502, 503, 504}
            )
            if attempt or not transient:
                raise
            status.retry_attempts += 1
            status.recovery_errors = [*(status.recovery_errors or []),
                                      f"GoBasic-genforsøg: {clean_text(str(exc))[:350]}"]
            time.sleep(1)
    raise AssertionError("GoBasic-genforsøg afsluttedes uden svar")


def gobasic_dynamic_listing_pages(
    session: requests.Session,
    source: dict,
    shell_soup: BeautifulSoup,
    base_url: str,
    status: SourceStatus,
    page_limit: int,
) -> list[BeautifulSoup]:
    """Hent resultatsider fra GoBasic-arkiver, som ellers kun vises via JS."""
    if source.get("gobasic_dynamic_list") is False or page_limit <= 0:
        return []

    selector = clean_text(str(source.get("gobasic_list_selector", ""))) or ".archive-search-result[data-config]"
    config_node = shell_soup.select_one(selector)
    if config_node is None:
        if source.get("gobasic_dynamic_list"):
            append_error(status, f"GoBasic-listen blev ikke fundet med selector {selector}.")
        return []
    if not source.get("gobasic_dynamic_list") and any(
        looks_like_article(urljoin(base_url, str(anchor.get("href", ""))), source)
        for anchor in shell_soup.find_all("a", href=True)
    ):
        # Automatisk reserve kun ved en tom liste med den officielle GoBasic-
        # arkivkonfiguration. Statiske lister udløser ikke ekstra API-kald.
        return []
    try:
        config = json.loads(str(config_node.get("data-config", "")))
    except Exception as exc:
        append_error(status, f"GoBasic-konfigurationen kunne ikke læses: {exc}")
        return []

    endpoint = clean_text(str(source.get("gobasic_endpoint", ""))) or "/gbapi/search/getPage"
    endpoint_url = normalize_url(urljoin(base_url, endpoint), keep_query=True)
    parsed_base = urlparse(base_url)
    origin = urlunparse((parsed_base.scheme, parsed_base.netloc, "", "", "", ""))
    if not endpoint_url or not origin:
        append_error(status, "GoBasic-endpointet er ugyldigt.")
        return []

    result: list[BeautifulSoup] = []
    received_items = 0
    for page in range(1, page_limit + 1):
        payload = {
            "config": config,
            "page": page,
            "userInput": {
                "query": "",
                "months": [],
                "categorizations": [],
                "additionalFilters": {},
                "template": "All",
            },
            "lastGroupName": "",
            "rootFolders": None,
        }
        try:
            response = gobasic_search_response(
                session, endpoint_url, payload,
                {"Referer": base_url, "Origin": origin}, status,
            )
            data = response.json()
            page_html = str(data.get("pageHtml", "")) if isinstance(data, dict) else ""
        except Exception as exc:
            append_error(status, f"GoBasic-resultatside {page} kunne ikke hentes: {exc}")
            break
        if REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS)
        if not page_html:
            break

        page_soup = BeautifulSoup(page_html, "html.parser")
        if not page_soup.find("a", href=True):
            break
        result.append(page_soup)
        status.listing_pages += 1
        if "GoBasic API" not in (status.methods or []):
            status.methods.append("GoBasic API")

        page_dates = [
            parsed
            for node in page_soup.select("[data-date]")
            if (parsed := parse_date(str(node.get("data-date", "")))) is not None
        ]
        if page_dates and max(page_dates) < ARCHIVE_START:
            break

        total_raw = data.get("totalResultCount", 0) if isinstance(data, dict) else 0
        if isinstance(total_raw, dict):
            total_raw = total_raw.get("All", 0)
        try:
            total = int(total_raw or 0)
        except (TypeError, ValueError):
            total = 0
        page_size = len(page_soup.select(".item"))
        received_items += page_size
        if total and received_items >= total:
            break
    return result


def listpage_dynamic_listing_pages(
    session: requests.Session,
    source: dict,
    shell_soup: BeautifulSoup,
    base_url: str,
    status: SourceStatus,
    page_limit: int,
) -> list[BeautifulSoup]:
    """Hent Forsvarsministeriets JS-lister via sidernes officielle endpoint."""
    if not source.get("listpage_dynamic_list") or page_limit <= 0:
        return []

    scripts = "\n".join(tag.string or tag.get_text(" ", strip=True) for tag in shell_soup.find_all("script"))

    def script_value(*names: str, default: str = "") -> str:
        for name in names:
            match = re.search(
                rf"\b(?:var|let|const)?\s*{re.escape(name)}\s*=\s*['\"]?([^;'\"\s]+)",
                scripts,
                flags=re.IGNORECASE,
            )
            if match:
                return clean_text(match.group(1))
        return default

    root_id = script_value("rootId")
    page_type = script_value("pageType", "pagetype", default="49")
    authority = script_value("pageAuthority", "authority")
    culture = script_value("cultureInfo", "culture", default="da")
    sorting = script_value("sortingVal", "sorting", default="PublishedDescending")
    if not root_id:
        append_error(status, "Den dynamiske ListPage-liste manglede rootId.")
        return []

    try:
        advertised_count = int(script_value("itemCount", default="500"))
    except (TypeError, ValueError):
        advertised_count = 500
    try:
        count = max(20, min(int(source.get("listpage_item_count", advertised_count)), 1000))
    except (TypeError, ValueError):
        count = max(20, min(advertised_count, 1000))
    try:
        retry_count = max(20, min(int(source.get("listpage_retry_item_count", 50)), count))
    except (TypeError, ValueError):
        retry_count = min(50, count)
    endpoint = normalize_url(
        urljoin(base_url, clean_text(str(source.get("listpage_endpoint", ""))) or "/ListPage/UpdateList"),
        keep_query=True,
    )
    params = {
        "sorting": clean_text(str(source.get("listpage_sorting", ""))) or sorting,
        "rootId": root_id,
        "pagetype": page_type,
        "authority": authority,
        "subjects": "",
        "intervals": "",
        "eventtype": "",
        "count": count,
        "pageAuthority": authority,
        "cultureInfo": culture,
    }
    response = None
    last_error: Exception | None = None
    request_counts = [count] + ([retry_count] if retry_count < count else [])
    for request_count in request_counts:
        params["count"] = request_count
        try:
            response = session.get(
                endpoint,
                params=params,
                headers={"Referer": base_url},
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            )
            response.raise_for_status()
            break
        except Exception as exc:
            last_error = exc
            response = None
    if response is None:
        append_error(status, f"Dynamisk ListPage-liste kunne ikke hentes: {last_error}")
        return []
    if REQUEST_DELAY_SECONDS:
        time.sleep(REQUEST_DELAY_SECONDS)
    page_soup = html_soup(response)
    if not page_soup.find("a", href=True):
        append_error(status, "Den dynamiske ListPage-liste returnerede ingen links.")
        return []
    status.listing_pages += 1
    # Endpointet returnerer én bevidst afgrænset, nyeste blok. Kandidatantallet
    # kan derfor ikke sammenlignes med ældre fulde hentninger uden falsk alarm.
    status.pagination_limited = True
    if "Officiel ListPage API" not in (status.methods or []):
        status.methods.append("Officiel ListPage API")
    return [page_soup]


def crawl_listing_pages(
    session: requests.Session,
    source: dict,
    status: SourceStatus,
    source_state: dict | None = None,
    *,
    fast: bool = False,
    full_audit: bool = False,
) -> tuple[dict[str, Candidate], list[str]]:
    source_state = source_state or {}
    status.fast_mode = fast
    active_urls = [normalize_url(url, keep_query=True) for url in source.get("start_urls", [])]
    historical_urls = [normalize_url(url, keep_query=True) for url in source.get("historical_start_urls", [])]
    historical_due = (not fast) and (
        full_audit or due_since(
            source_state.get("last_historical_scan_at"),
            cfg_int("historical_scan_hours", DEFAULT_HISTORICAL_SCAN_HOURS, 1, 24 * 31),
        )
    )
    historical_keys = {canonical_url(url) for url in historical_urls if url}
    queued_urls = [url for url in active_urls if url]
    if historical_due:
        queued_urls.extend(url for url in historical_urls if url)
        status.historical_scan_performed = bool(historical_urls)
    else:
        status.historical_pages_skipped = len([url for url in historical_urls if url])
    queue: deque[str] = deque(queued_urls)
    visited: set[str] = set()
    candidates: dict[str, Candidate] = {}
    feed_urls: list[str] = []

    configured_max_pages = int(source.get("max_listing_pages", MAX_LISTING_PAGES_PER_SOURCE))
    if full_audit:
        max_pages = configured_max_pages
    elif fast:
        # Besøg alle aktive indgange, men kun få paginerede sider. Den daglige
        # dybe kørsel og den månedlige audit tager sig af resten af arkivet.
        fast_pages = max(1, min(20, int(source.get("fast_listing_pages", cfg_int("fast_listing_pages", DEFAULT_FAST_LISTING_PAGES, 1, 20)))))
        max_pages = min(configured_max_pages, max(len(queued_urls), fast_pages))
    else:
        deep_pages = cfg_int("deep_listing_pages", DEFAULT_DEEP_LISTING_PAGES, 4, 80)
        max_pages = min(configured_max_pages, max(len(queued_urls), deep_pages))
    archive_cutoff_reached = False
    try:
        listing_page_delay = max(0.0, min(float(source.get("listing_page_delay_seconds", 0) or 0), 15.0))
    except (TypeError, ValueError):
        listing_page_delay = 0.0
    while queue and len(visited) < max_pages:
        requested_url = source_fetch_url(queue.popleft(), source)
        page_key = normalize_url(requested_url, keep_query=True)
        if not page_key or page_key in visited:
            continue
        visited.add(page_key)
        if listing_page_delay and len(visited) > 1:
            time.sleep(listing_page_delay)
        try:
            listing_read_timeout = source.get("listing_read_timeout_seconds")
            if listing_read_timeout is None:
                response = fetch(session, requested_url)
            else:
                response = fetch(session, requested_url, read_timeout=float(listing_read_timeout))
        except Exception as exc:
            requested_key = canonical_url(requested_url)
            is_active_entry = any(requested_key == canonical_url(url) for url in active_urls)
            allow_partial_failure = bool(source.get("allow_partial_pagination_failure"))
            allow_rate_limit = bool(source.get("allow_partial_on_pagination_throttle")) and is_rate_limit_error(exc)
            if (
                status.listing_pages > 0
                and not is_active_entry
                and (allow_partial_failure or allow_rate_limit)
            ):
                status.pagination_limited = True
                status.quality_flags.append(
                    "En senere listeside kunne ikke hentes; den aktuelle forside blev hentet, og arkivet blev bevaret."
                )
                queue.clear()
                break
            append_error(status, f"Liste kunne ikke hentes: {requested_url}: {exc}")
            continue

        final_url = normalize_url(response.url, keep_query=True) or requested_url
        if canonical_url(final_url) != canonical_url(requested_url):
            redirect_note = f"{requested_url} -> {final_url}"
            if redirect_note not in (status.redirects or []):
                assert status.redirects is not None
                status.redirects.append(redirect_note[:500])
            if not same_source_site(final_url, source):
                assert status.unexpected_redirects is not None
                status.unexpected_redirects.append(redirect_note[:500])
        content_type = (response.headers.get("content-type") or "").casefold()
        prefix = response.content[:500].lstrip().lower()
        if any(token in content_type for token in ("rss", "atom", "xml")) or prefix.startswith(b"<?xml"):
            feed_urls.append(final_url)
            continue

        status.listing_pages += 1
        soup = html_soup(response)
        feed_urls.extend(discovered_feed_urls(soup, final_url))

        dynamic_budget = max(0, max_pages - status.listing_pages)
        if fast and source.get("gobasic_fast_pages_per_entry"):
            dynamic_budget = min(dynamic_budget, max(1, int(source["gobasic_fast_pages_per_entry"])))
        listing_soups: list[tuple[BeautifulSoup, bool, str]] = [(soup, True, "HTML")]
        listing_soups.extend(
            (dynamic_soup, False, "GoBasic API")
            for dynamic_soup in gobasic_dynamic_listing_pages(
                session, source, soup, final_url, status, dynamic_budget
            )
        )
        dynamic_budget = max(0, max_pages - status.listing_pages)
        listing_soups.extend(
            (dynamic_soup, False, "Officiel ListPage API")
            for dynamic_soup in listpage_dynamic_listing_pages(
                session, source, soup, final_url, status, dynamic_budget
            )
        )

        for listing_soup, follow_pagination, method in listing_soups:
            page_dates: list[datetime] = []
            undated_dst = False
            configured_selectors = source.get("article_link_selectors", [])
            if isinstance(configured_selectors, str):
                configured_selectors = [configured_selectors]
            allowed_article_anchors: set[int] | None = None
            if configured_selectors:
                allowed_article_anchors = set()
                for selector in configured_selectors:
                    try:
                        allowed_article_anchors.update(
                            id(anchor) for anchor in listing_soup.select(str(selector))
                        )
                    except Exception as exc:
                        append_error(status, f"Ugyldig artikel-selector {selector}: {exc}")
            for anchor in listing_soup.find_all("a", href=True):
                raw_target = urljoin(final_url, str(anchor["href"]))
                target = normalize_url(raw_target, keep_query=True)
                if not target:
                    continue

                if looks_like_article(target, source):
                    if allowed_article_anchors is not None and id(anchor) not in allowed_article_anchors:
                        continue
                    title, context, published, title_priority = listing_fields(
                        anchor, target, final_url, source
                    )
                    if source.get("name") == "Danmarks Statistik" and not published:
                        undated_dst = True
                    if source.get("require_listing_date") and not published:
                        continue
                    candidate = Candidate(
                        url=target,
                        title=title,
                        context=context,
                        published=published,
                        discovered_by=method,
                        title_priority=title_priority,
                    )
                    key = canonical_url(target)
                    candidates[key] = merge_candidate(candidates.get(key), candidate)
                    if published:
                        page_dates.append(published)
                elif follow_pagination and listing_link_candidate(anchor, target, final_url, source):
                    if not historical_due and (canonical_url(target) in historical_keys or path_has_archive_year(target)):
                        continue
                    if target not in visited:
                        queue.append(target)

            if (
                follow_pagination
                and source.get("stop_pagination_before_archive_start")
                and page_dates
                and not undated_dst
                and max(page_dates) < ARCHIVE_START
            ):
                archive_cutoff_reached = True
                queue.clear()
                break

    if queue and not full_audit:
        status.pagination_limited = True
    elif queue and not archive_cutoff_reached:
        append_error(
            status,
            f"Sikkerhedsgrænsen på {max_pages} listesider blev nået; kontrollér kilden ved meget store arkiver.",
        )
    return candidates, list(dict.fromkeys(url for url in feed_urls if url))


def feed_candidate_urls(source: dict, discovered: Iterable[str]) -> list[str]:
    if source.get("disable_feeds"):
        return []
    result = [normalize_url(url, keep_query=True) for url in source.get("rss_urls", [])]
    result.extend(discovered)
    for start_url in source.get("start_urls", []):
        separator = "&" if "?" in start_url else "?"
        result.append(normalize_url(start_url + separator + "rss=true", keep_query=True))
    return list(dict.fromkeys(url for url in result if url))


def strip_markup(value: str) -> str:
    if not value:
        return ""
    return clean_text(BeautifulSoup(value, "html.parser").get_text(" ", strip=True))


def collect_feed_items(
    session: requests.Session,
    source: dict,
    feed_urls: Iterable[str],
    status: SourceStatus,
    known_urls: set[str] | None = None,
) -> list[Item]:
    result: dict[str, Item] = {}
    used = False
    requires_article_filter = bool(
        source.get("required_article_text") or source.get("excluded_article_text")
    )
    for feed_url in feed_candidate_urls(source, feed_urls):
        try:
            response = fetch(session, feed_url)
        except Exception:
            continue
        content_type = (response.headers.get("content-type") or "").casefold()
        prefix = response.content[:500].lower()
        if not any(token in content_type for token in ("xml", "rss", "atom")) and b"<rss" not in prefix and b"<feed" not in prefix:
            continue

        feed = feedparser.parse(response.content)
        if not feed.entries:
            continue
        used = True
        for entry in feed.entries:
            # Delte nyhedsarkiver skal filtreres på selve artikelsiden. De samme
            # URL'er findes via HTML-listen og bliver behandlet dér.
            if requires_article_filter:
                continue
            published = None
            future_published = None
            for field in ("published", "updated", "created"):
                value = getattr(entry, field, None)
                if value:
                    parsed = parse_date(str(value))
                    if parsed:
                        published = parsed
                        break
                    if future_published is None:
                        future_published = future_date(str(value))
            link = normalize_url(str(getattr(entry, "link", "") or ""), keep_query=True)
            title = clean_text(str(getattr(entry, "title", "") or ""))
            if not link or not looks_like_article(link, source):
                continue
            if is_generic_item_title(title, source["name"]):
                record_rejection(source["name"], title, link, "generic_title", discovered_by="RSS/Atom")
                continue
            if not published:
                if future_published:
                    record_rejection(
                        source["name"], title, link, "future_publication_date",
                        discovered_by="RSS/Atom", detected_date=future_published,
                    )
                else:
                    record_rejection(source["name"], title, link, "missing_safe_publication_date", discovered_by="RSS/Atom")
                continue
            if published < ARCHIVE_START:
                record_rejection(
                    source["name"], title, link, "before_archive_start",
                    discovered_by="RSS/Atom", detected_date=published,
                )
                continue
            link = public_url_for_source(link, source)
            key = canonical_url(link)
            if known_urls is not None and key in known_urls:
                status.known_candidates_skipped += 1
                continue
            description = strip_markup(str(getattr(entry, "summary", "") or ""))[:900]
            item = with_item_identity(
                Item(source["name"], title, link, published, description),
                first_seen_at=datetime.now(timezone.utc),
            )
            result[key] = better_item(result.get(key), item)
    if used:
        status.methods.append("RSS/Atom")
    return list(result.values())

def decompress_if_needed(content: bytes) -> bytes:
    if content.startswith(b"\x1f\x8b"):
        try:
            return gzip.decompress(content)
        except Exception:
            return content
    return content


def xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].casefold()


def sitemap_seed_urls(session: requests.Session, source: dict, status: SourceStatus) -> list[str]:
    result = [normalize_url(url, keep_query=True) for url in source.get("sitemap_urls", [])]
    if source.get("supplement_with_sitemap") and result:
        return result
    for origin in source_origins(source):
        result.extend(
            [
                normalize_url(origin + "/sitemap.xml", keep_query=True),
                normalize_url(origin + "/sitemap_index.xml", keep_query=True),
            ]
        )
        try:
            response = fetch(session, origin + "/robots.txt")
            for line in response.text.splitlines():
                if line.casefold().startswith("sitemap:"):
                    result.append(normalize_url(line.split(":", 1)[1].strip(), keep_query=True))
        except Exception:
            pass
    return list(dict.fromkeys(source_fetch_url(url, source) for url in result if url))


def discover_sitemap_candidates(
    session: requests.Session,
    source: dict,
    status: SourceStatus,
) -> dict[str, Candidate]:
    queue: deque[str] = deque(sitemap_seed_urls(session, source, status))
    visited: set[str] = set()
    result: dict[str, Candidate] = {}

    while queue and len(visited) < MAX_SITEMAP_FILES_PER_SOURCE:
        sitemap_url = queue.popleft()
        key = normalize_url(sitemap_url, keep_query=True)
        if not key or key in visited:
            continue
        visited.add(key)
        try:
            response = fetch(session, sitemap_url)
            content = decompress_if_needed(response.content)
            root = SafeET.fromstring(content)
        except Exception:
            continue

        status.sitemap_files += 1
        root_name = xml_local_name(root.tag)
        if root_name == "sitemapindex":
            for node in root.iter():
                if xml_local_name(node.tag) == "loc" and node.text:
                    nested = normalize_url(node.text.strip(), keep_query=True)
                    if nested and nested not in visited:
                        queue.append(nested)
            continue

        if root_name != "urlset":
            continue

        for url_node in list(root):
            if xml_local_name(url_node.tag) != "url":
                continue
            loc = ""
            lastmod = None
            for child in list(url_node):
                name = xml_local_name(child.tag)
                if name == "loc" and child.text:
                    loc = normalize_url(child.text.strip(), keep_query=True)
                elif name == "lastmod" and child.text:
                    lastmod = parse_date(child.text.strip())
            if not loc or not looks_like_article(loc, source):
                continue

            # Et eksplicit gammelt år i URL-stien vinder over en nyere lastmod.
            # Mange CMS'er ændrer lastmod på hele sitemap'et ved en skabelonændring,
            # og ellers bliver tusindvis af gamle artikler hentet i en fuld audit.
            archive_year = explicit_archive_year(loc)
            if archive_year is not None and archive_year < ARCHIVE_START.year:
                continue
            if archive_year is None and not (lastmod and lastmod >= ARCHIVE_START):
                continue
            # Nogle officielle sites, bl.a. PET, har selve publiceringsdatoen som
            # URL'ens tre sidste segmenter. Den er sikrere end sitemap-lastmod,
            # som ofte blot er tidspunktet for en senere skabelonændring.
            candidate = Candidate(
                loc,
                published=publication_date_from_url_path(loc),
                discovered_by="Sitemap",
            )
            item_key = canonical_url(loc)
            result[item_key] = merge_candidate(result.get(item_key), candidate)

    if queue:
        append_error(
            status,
            f"Sikkerhedsgrænsen på {MAX_SITEMAP_FILES_PER_SOURCE} sitemap-filer blev nået.",
        )
    if result:
        status.methods.append("Sitemap")
    return result


def context_description(candidate: Candidate) -> str:
    text = clean_text(candidate.context)
    if candidate.title and text.casefold().startswith(candidate.title.casefold()):
        text = text[len(candidate.title) :].lstrip(" .:–—-/")
    text = re.sub(
        r"^(?:pressemeddelelse|nyhed)(?:\s*-\s*ligestilling)?\s*/?\s*\d{1,2}[.-]\d{1,2}[.-]20\d{2}\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return clean_text(text)[:900]


def source_text_filter_matches(source: dict, text: str) -> bool:
    """Afgræns delte officielle arkiver til den myndighed, der udgav artiklen."""
    folded = clean_text(text).casefold()
    required = source.get("required_article_text", [])
    excluded = source.get("excluded_article_text", [])
    if isinstance(required, str):
        required = [required]
    if isinstance(excluded, str):
        excluded = [excluded]
    required_terms = [clean_text(str(value)).casefold() for value in required if clean_text(str(value))]
    excluded_terms = [clean_text(str(value)).casefold() for value in excluded if clean_text(str(value))]
    if required_terms and not any(term in folded for term in required_terms):
        return False
    if excluded_terms and any(term in folded for term in excluded_terms):
        return False
    return True


def item_from_candidate(
    session: requests.Session,
    source: dict,
    candidate: Candidate,
    status: SourceStatus,
) -> Item | None:
    title = clean_text(candidate.title)
    published = candidate.published
    description = context_description(candidate)
    final_url = candidate.url
    article_soup = None
    fetch_error = ""

    # Samme afgrænsning som sitemap-discovery: et eksplicit gammelt årsarkiv
    # er uden for dækningen, også når en migreret side mangler datofelter.
    archive_year = explicit_archive_year(final_url)
    if archive_year is not None and archive_year < ARCHIVE_START.year:
        record_rejection(
            source["name"], title, final_url, "before_archive_start",
            discovered_by=candidate.discovered_by,
        )
        return None

    if published and published < ARCHIVE_START:
        record_rejection(
            source["name"], title, final_url, "before_archive_start",
            discovered_by=candidate.discovered_by, detected_date=published,
        )
        return None

    must_fetch = (
        bool(source.get("always_fetch_articles"))
        or bool(source.get("required_article_text"))
        or bool(source.get("excluded_article_text"))
        or not published
        or is_generic_item_title(title, source["name"])
    )
    if must_fetch:
        try:
            response = fetch(session, source_fetch_url(candidate.url, source))
            status.article_fetches += 1
            final_url = normalize_url(response.url, keep_query=True) or candidate.url
            article_soup = html_soup(response)
            published = date_from_soup(article_soup, source) or published
            page_title = title_from_soup(article_soup, source)
            if page_title and not is_generic_item_title(page_title, source["name"]):
                title = page_title
            page_description = description_from_soup(
                article_soup,
                title,
                source.get("description_selectors"),
            )
            if page_description:
                description = page_description
        except Exception as exc:
            fetch_error = str(exc)
            append_error(status, f"Artikel kunne ikke hentes: {candidate.url}: {exc}")

    if source.get("required_article_text") or source.get("excluded_article_text"):
        article_text = article_soup.get_text(" ", strip=True) if article_soup is not None else ""
        if not source_text_filter_matches(source, article_text):
            record_rejection(
                source["name"], title, final_url, "source_filter_mismatch",
                discovered_by=candidate.discovered_by,
                detail=("Artikelhentning fejlede: " + fetch_error) if fetch_error else "",
                detected_date=published,
            )
            return None

    if not published:
        future_published = None
        if article_soup is not None:
            future_published = trusted_future_publication_date_from_soup(article_soup, source)
        if future_published is None:
            future_published = trusted_future_publication_date_from_context(candidate.context, source)
        if future_published:
            record_rejection(
                source["name"], title, final_url, "future_publication_date",
                discovered_by=candidate.discovered_by,
                detail=("Artikelhentning fejlede: " + fetch_error) if fetch_error else "",
                detected_date=future_published,
            )
        else:
            record_rejection(
                source["name"], title, final_url, "missing_safe_publication_date",
                discovered_by=candidate.discovered_by,
                detail=("Artikelhentning fejlede: " + fetch_error) if fetch_error else "",
            )
        return None
    if published < ARCHIVE_START:
        record_rejection(
            source["name"], title, final_url, "before_archive_start",
            discovered_by=candidate.discovered_by, detected_date=published,
        )
        return None
    if is_generic_item_title(title, source["name"]):
        record_rejection(source["name"], title, final_url, "generic_title", discovered_by=candidate.discovered_by)
        return None
    if not looks_like_article(final_url, source):
        # Bevar den officielle, genkendte artikeladresse, når et site internt
        # viderestiller til en visningscontroller. DST's /nyt/<id> ender fx på
        # NytHtml?cid=<id>, selv om den korte adresse er den offentlige permalink.
        if looks_like_article(candidate.url, source):
            final_url = candidate.url
        else:
            record_rejection(source["name"], title, final_url, "not_article_url", discovered_by=candidate.discovered_by)
            return None
    final_url = public_url_for_source(final_url, source)
    return with_item_identity(
        Item(source["name"], title, final_url, published, description[:900]),
        first_seen_at=datetime.now(timezone.utc),
    )

def better_item(existing: Item | None, new: Item) -> Item:
    if existing is None:
        return with_item_identity(new, first_seen_at=new.first_seen_at or datetime.now(timezone.utc))
    if normalize_host(urlparse(new.url).netloc) == "via.ritzau.dk" and normalize_host(urlparse(existing.url).netloc) != "via.ritzau.dk":
        # Reserven må tilføje en ny historie, men erstatter ikke en allerede
        # matchet artikel eller dens dato og adresse hos afsenderen.
        return existing
    title = existing.title
    if is_generic_item_title(title, existing.source) and not is_generic_item_title(new.title, new.source):
        title = new.title
    elif len(new.title) > len(title) and not is_generic_item_title(new.title, new.source):
        title = new.title
    existing_description_is_boilerplate = is_boilerplate_description(existing.description)
    new_description_is_boilerplate = is_boilerplate_description(new.description)
    if existing_description_is_boilerplate != new_description_is_boilerplate:
        description = existing.description if new_description_is_boilerplate else new.description
    else:
        description = new.description if len(new.description) > len(existing.description) else existing.description
    published = existing.published
    if abs((new.published - existing.published).total_seconds()) < 48 * 3600:
        published = min(existing.published, new.published)
    seen_values = [dt for dt in (existing.first_seen_at, new.first_seen_at) if dt is not None]
    first_seen = min(seen_values) if seen_values else published
    article_id = existing.article_id or new.article_id
    merged = Item(new.source or existing.source, title, new.url or existing.url, published, description, article_id, first_seen)
    return with_item_identity(merged, first_seen_at=first_seen, article_id=article_id)



def ritzau_public_url(raw_url: str) -> str:
    parsed = urlparse(urljoin("https://via.ritzau.dk", raw_url))
    path = parsed.path
    if path.startswith("/release/"):
        path = "/pressemeddelelse/" + path[len("/release/") :]
    return normalize_url(urlunparse((parsed.scheme, parsed.netloc, path, "", parsed.query, "")), keep_query=True)


def collect_ritzau_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    pressroom_id = source.get("ritzau_pressroom_id")
    if not pressroom_id:
        return [], False

    page_size = int(source.get("ritzau_page_size", 20))
    max_pages = int(source.get("ritzau_max_pages", 50))
    result: dict[str, Item] = {}
    api_ok = False
    candidate_count = 0

    for page in range(max_pages):
        endpoint = (
            f"https://via.ritzau.dk/public-website-api/pressroom/{pressroom_id}/"
            f"releases/{page_size}/{page}"
        )
        try:
            response = fetch(session, endpoint)
            payload = response.json()
            api_ok = True
        except Exception as exc:
            append_error(status, f"Via Ritzau API kunne ikke hentes: {exc}")
            break

        releases = payload.get("releases", []) if isinstance(payload, dict) else []
        if not releases:
            break

        reached_older = False
        for release in releases:
            if not isinstance(release, dict):
                continue
            raw_release_date = str(release.get("date", ""))
            published = parse_date(raw_release_date)
            if not published:
                future_published = future_date(raw_release_date)
                versions = release.get("versions", {})
                version = versions.get("da") if isinstance(versions, dict) else {}
                title_hint = clean_text(str(version.get("title", ""))) if isinstance(version, dict) else ""
                url_hint = ritzau_public_url(str(version.get("url", ""))) if isinstance(version, dict) else endpoint
                record_rejection(
                    source["name"], title_hint, url_hint,
                    "future_publication_date" if future_published else "missing_safe_publication_date",
                    discovered_by="Via Ritzau API", detected_date=future_published,
                )
                continue
            if published < ARCHIVE_START:
                reached_older = True
                continue
            versions = release.get("versions", {})
            if not isinstance(versions, dict) or not versions:
                continue
            version = versions.get("da") or next(iter(versions.values()), {})
            if not isinstance(version, dict):
                continue
            title = clean_text(str(version.get("title", "")))
            url = ritzau_public_url(str(version.get("url", "")))
            if not url or is_generic_item_title(title, source["name"]):
                continue
            candidate_count += 1
            key = canonical_url(url)
            if key in known_urls:
                status.known_candidates_skipped += 1
                continue
            description = clean_text(str(version.get("metadescription", "")))[:900]
            result[key] = with_item_identity(
                Item(source["name"], title, url, published, description),
                first_seen_at=datetime.now(timezone.utc),
            )

        paging = payload.get("paging", {}) if isinstance(payload, dict) else {}
        total = int(paging.get("count", 0) or 0) if isinstance(paging, dict) else 0
        if reached_older or (total and (page + 1) * page_size >= total):
            break

    if api_ok:
        status.methods.append("Via Ritzau API")
        status.article_candidates += candidate_count
    return sorted(result.values(), key=lambda item: item.published, reverse=True), api_ok


def collect_verified_archive_items(
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Indlæs et lokalt, manuelt verificeret grundarkiv som crawler-reserve.

    Funktionen bruges kun til kilder, hvor den officielle liste kan afvise
    GitHub Actions, selv om den virker i en almindelig browser. Grundarkivet
    indeholder udelukkende poster kontrolleret mod den officielle kildeliste;
    en normal live-crawl kan fortsat supplere det med nyere poster.
    """
    archive_name = clean_text(str(source.get("verified_archive_file", "")))
    if not archive_name:
        return [], False
    archive_path = (Path(__file__).resolve().parent / archive_name).resolve()
    project_root = Path(__file__).resolve().parent
    if archive_path.parent != project_root:
        append_error(status, "Det verificerede grundarkiv skal ligge i projektets rod.")
        return [], False
    try:
        payload = json.loads(archive_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("source") != source["name"]:
            raise ValueError("kildenavnet matcher ikke konfigurationen")
        rows = payload.get("items", [])
        if not isinstance(rows, list) or not rows:
            raise ValueError("arkivet indeholder ingen poster")
    except Exception as exc:
        append_error(status, f"Verificeret grundarkiv kunne ikke indlæses: {exc}")
        return [], False

    result: dict[str, Item] = {}
    candidate_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = clean_text(str(row.get("title", "")))
        url = normalize_url(str(row.get("url", "")), keep_query=True)
        published = parse_date(str(row.get("published", "")))
        if not title or not url or not published or published < ARCHIVE_START:
            continue
        if not looks_like_article(url, source):
            continue
        candidate_count += 1
        key = canonical_url(url)
        if key in known_urls:
            status.known_candidates_skipped += 1
            continue
        description = clean_text(str(row.get("description", "")))[:900]
        result[key] = with_item_identity(
            Item(source["name"], title, url, published, description),
            first_seen_at=datetime.now(timezone.utc),
        )

    if candidate_count != len(rows):
        append_error(
            status,
            f"Verificeret grundarkiv indeholdt {len(rows) - candidate_count} ugyldige poster.",
        )
        return [], False
    status.listing_pages += 1
    status.article_candidates += candidate_count
    status.methods.append("Verificeret ERST-arkiv")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), True


def collect_politi_news_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent Rigspolitiets daterede resultater fra politi.dk's officielle API."""
    district = clean_text(str(source.get("politi_news_district", "")))
    start_urls = source.get("start_urls", [])
    if not district:
        return [], False
    if not start_urls:
        append_error(status, "Politi-kilden mangler en start-URL.")
        return [], False
    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    try:
        shell = fetch(session, start_url)
        soup = html_soup(shell)
        component = soup.select_one('[ng-controller="newsListController"][ng-init]')
        init_value = str(component.get("ng-init", "")) if component else ""
        match = re.fullmatch(r"\s*init\((.*)\)\s*", init_value, flags=re.DOTALL)
        if not match:
            raise ValueError("nyhedslistens init-model blev ikke fundet")
        model = json.loads(match.group(1))
        list_id = clean_text(str(model.get("ListId", "")))
        language = clean_text(str(model.get("Language", "da"))) or "da"
        if not list_id:
            raise ValueError("nyhedslistens ListId blev ikke fundet")
        endpoint = normalize_url(urljoin(start_url, "/api/news/getNewsResults"), keep_query=True)
        now = datetime.now(timezone.utc)
        response = session.get(
            endpoint,
            params={
                "page": 1,
                "pageSize": max(20, min(int(source.get("politi_news_limit", 500)), 1000)),
                "fromDate": ARCHIVE_START.isoformat(),
                "toDate": now.isoformat(),
                "newsType": clean_text(str(source.get("politi_news_type", "Alle"))) or "Alle",
                "itemId": list_id,
                "language": language,
                "districtQuery": district,
                "isNewsList": "true",
            },
            headers={"Referer": start_url},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("NewsList", []) if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            raise ValueError("NewsList var ikke en liste")
    except Exception as exc:
        append_error(status, f"Politiets officielle nyheds-API kunne ikke hentes: {exc}")
        return [], False
    if REQUEST_DELAY_SECONDS:
        time.sleep(REQUEST_DELAY_SECONDS)

    result: dict[str, Item] = {}
    candidate_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = clean_text(str(row.get("Headline", "")))
        url = normalize_url(str(row.get("Link", "")), keep_query=True)
        raw_date = row.get("ListDate") or row.get("PublishDate") or ""
        published = parse_date(str(raw_date))
        if not title or not url or not looks_like_article(url, source):
            continue
        candidate_count += 1
        if not published:
            record_rejection(
                source["name"], title, url, "missing_safe_publication_date",
                discovered_by="Politiets nyheds-API",
            )
            continue
        if published < ARCHIVE_START:
            continue
        key = canonical_url(url)
        if key in known_urls:
            status.known_candidates_skipped += 1
            continue
        description = clean_text(str(row.get("Manchet", "")))[:900]
        result[key] = with_item_identity(
            Item(source["name"], title, url, published, description),
            first_seen_at=datetime.now(timezone.utc),
        )

    status.listing_pages += 1
    status.article_candidates = candidate_count
    status.methods.append("Politiets nyheds-API")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), True


def nested_value(value: object, *path: str) -> object:
    current = value
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def article_records(value: object) -> list[dict]:
    """Find artikelobjekter i et officielt API-svar uden at låse os til én wrapper."""
    result: list[dict] = []
    seen: set[int] = set()

    def visit(current: object) -> None:
        marker = id(current)
        if marker in seen:
            return
        seen.add(marker)
        if isinstance(current, list):
            if current and all(isinstance(entry, dict) for entry in current):
                for entry in current:
                    keys = {str(key).casefold() for key in entry}
                    if "title" in keys and ("url" in keys or "path" in keys or "attributes" in keys):
                        result.append(entry)
            for entry in current:
                visit(entry)
        elif isinstance(current, dict):
            for child in current.values():
                if isinstance(child, (dict, list)):
                    visit(child)

    visit(value)
    unique: list[dict] = []
    fingerprints: set[str] = set()
    for record in result:
        try:
            fingerprint = json.dumps(record, ensure_ascii=False, sort_keys=True)
        except Exception:
            fingerprint = repr(record)
        if fingerprint not in fingerprints:
            fingerprints.add(fingerprint)
            unique.append(record)
    return unique


def next_index_page_id(next_data: object, start_url: str) -> object:
    """Find side-id'et, også hvis Next.js flytter page-objektet i JSON-træet."""
    exact = nested_value(next_data, "props", "pageProps", "content", "page", "id")
    if exact:
        return exact
    target_path = (urlparse(start_url).path or "/").rstrip("/") or "/"
    found: object = None

    def visit(current: object) -> None:
        nonlocal found
        if found is not None:
            return
        if isinstance(current, dict):
            candidate_id = current.get("id")
            paths = [current.get("url"), current.get("path")]
            if candidate_id and any(
                isinstance(path, str)
                and ((urlparse(path).path or "/").rstrip("/") or "/") == target_path
                for path in paths
            ):
                found = candidate_id
                return
            for child in current.values():
                if isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(current, list):
            for child in current:
                if isinstance(child, (dict, list)):
                    visit(child)

    visit(next_data)
    return found


def collect_next_index_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent nyheder fra Skatteforvaltningens offentlige Next.js-søge-API."""
    if not source.get("next_index_search"):
        return [], False
    start_urls = source.get("start_urls", [])
    index_name = clean_text(str(source.get("next_index_name", "")))
    if not start_urls or not index_name:
        append_error(status, "Next.js-kilden mangler start-URL eller indeksnavn.")
        return [], False
    if source.get("next_index_all_entries") and len(start_urls) > 1:
        # Et departement kan have separate kataloger for nyheder og presse.
        # Hvert katalog får sit eget officielle side-id; fejl på den ene
        # indgang må ikke gøre den anden indgang usynlig.
        combined: dict[str, Item] = {}
        any_succeeded = False
        any_failed = False
        for entry_url in dict.fromkeys(start_urls):
            entry_source = dict(source, start_urls=[entry_url], next_index_all_entries=False)
            items, succeeded = collect_next_index_items(session, entry_source, known_urls, status)
            any_succeeded = any_succeeded or succeeded
            any_failed = any_failed or not succeeded
            for item in items:
                key = canonical_url(item.url)
                combined[key] = better_item(combined.get(key), item)
        if any_succeeded and any_failed:
            status.public_site_warning = (
                "Et af kildens nyhedskataloger kunne ikke hentes; dækningen kan være ufuldstændig."
            )
        return sorted(combined.values(), key=lambda item: item.published, reverse=True), any_succeeded
    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    page_id: object = None
    api_base_url = start_url
    shell_failed = False
    for attempt in range(2):
        try:
            shell = fetch(session, start_url)
            api_base_url = normalize_url(getattr(shell, "url", ""), keep_query=True) or start_url
            soup = html_soup(shell)
            next_data_node = soup.find("script", id="__NEXT_DATA__")
            next_data = json.loads(next_data_node.string or next_data_node.get_text()) if next_data_node else {}
            page_id = next_index_page_id(next_data, api_base_url)
        except Exception as exc:
            if attempt == 1:
                append_error(status, f"Officielt nyheds-API kunne ikke hentes: {exc}")
                shell_failed = True
                break
        if page_id:
            break
        if attempt == 0:
            status.retry_attempts += 1
            if REQUEST_DELAY_SECONDS:
                time.sleep(REQUEST_DELAY_SECONDS)

    fallback_endpoint = ""
    if not page_id:
        # Kun et udtrykkeligt verificeret, offentligt fælles indeks må bruges
        # som reserve. URL og nyhedsrod kommer fra kildekonfigurationen.
        fallback_endpoint = normalize_url(str(source.get("next_index_fallback_api_url", "")), keep_query=True)
        fallback_parent = clean_text(str(source.get("next_index_fallback_parent_id", "")))
        if fallback_endpoint and fallback_parent:
            page_id = fallback_parent
            if shell_failed:
                status.public_site_warning = (
                    "Nyhedsdata hentes via myndighedernes fælles officielle API, "
                    "men udgiverens nyhedsside kan ikke hentes; artikellinks kan være utilgængelige."
                )
        else:
            fallback_endpoint = ""

    if not page_id:
        # Nogle myndigheder flytter en eksisterende nyhedsside væk fra Next.js.
        # Efter et ekstra forsøg får HTML/RSS/sitemap derfor lov at tage over.
        # De normale selvtests advarer stadig, hvis ingen metode finder noget.
        status.quality_flags.append(
            "Det konfigurerede Next.js-API er ikke længere tilgængeligt; andre hentemetoder blev anvendt."
        )
        return [], False

    try:
        endpoint = fallback_endpoint or normalize_url(urljoin(api_base_url, "/api/indexSearch"), keep_query=True)
        request_origin = urlunparse((*urlparse(endpoint)[:2], "", "", "", ""))
        limit = source.get("next_index_limit", 1000)
        if status.fast_mode:
            limit = source.get("next_index_fast_limit", limit)
        payload = {
            "index": index_name,
            "parentGId": str(page_id),
            "query": "*",
            "tags": None,
            "types": None,
            "operatorForTagsAndTypes": "and",
            "sort": "date",
            "limit": max(20, min(int(limit), 2000)),
            "lang": clean_text(str(source.get("next_index_language", "da"))) or "da",
        }
        response = session.post(
            endpoint,
            json=payload,
            headers={"Referer": request_origin + "/" if fallback_endpoint else api_base_url, "Origin": request_origin},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
        response.raise_for_status()
        api_payload = response.json()
    except Exception as exc:
        append_error(status, f"Officielt nyheds-API kunne ikke hentes: {exc}")
        return [], False
    if REQUEST_DELAY_SECONDS:
        time.sleep(REQUEST_DELAY_SECONDS)

    records = article_records(api_payload)
    result: dict[str, Item] = {}
    candidate_count = 0
    for record in records:
        title = clean_text(str(record.get("title", "")))
        raw_url = record.get("url") or record.get("path") or ""
        if isinstance(raw_url, dict):
            raw_url = raw_url.get("alias") or raw_url.get("url") or ""
        url = normalize_url(urljoin(api_base_url, str(raw_url)), keep_query=True)
        raw_date = record.get("date") or record.get("published") or record.get("publishDate") or record.get("created")
        published = parse_date(str(raw_date or ""))
        if not title or not url or not looks_like_article(url, source):
            continue
        candidate_count += 1
        if not published:
            record_rejection(
                source["name"], title, url, "missing_safe_publication_date",
                discovered_by="Officielt nyheds-API",
            )
            continue
        if published < ARCHIVE_START:
            continue
        key = canonical_url(url)
        if key in known_urls:
            status.known_candidates_skipped += 1
            continue
        description = strip_markup(str(
            record.get("description") or record.get("summary") or record.get("teaser") or ""
        ))[:900]
        result[key] = with_item_identity(
            Item(source["name"], title, url, published, description),
            first_seen_at=datetime.now(timezone.utc),
        )

    status.listing_pages += 1
    status.article_candidates += candidate_count
    if "Officielt nyheds-API" not in status.methods:
        status.methods.append("Officielt nyheds-API")
    if fallback_endpoint:
        status.methods.append("Fælles officielt API (reserve)")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), True


def content_overview_root_key(next_data: object) -> str:
    """Find nøgle til nyhedsarkivet i MST-platformens officielle Next-data."""
    sections = nested_value(
        next_data, "props", "pageProps", "content", "page", "properties", "pageSections"
    )
    if not isinstance(sections, list):
        return ""
    for section in sections:
        content = section.get("content", {}) if isinstance(section, dict) else {}
        if not isinstance(content, dict) or content.get("documentType") != "contentPageOverview":
            continue
        properties = content.get("properties", {})
        root = properties.get("rootFolder", {}) if isinstance(properties, dict) else {}
        if isinstance(root, dict) and root.get("key"):
            return clean_text(str(root["key"]))
    return ""


def collect_mst_news_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent nyheder fra MST-platformens officielle, offentlige nyheds-API."""
    if not source.get("mst_news_api"):
        return [], False
    start_urls = source.get("start_urls", [])
    if not start_urls:
        append_error(status, "MST-nyhedskilden mangler start-URL.")
        return [], False
    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    try:
        shell = fetch(session, start_url)
        soup = html_soup(shell)
        next_data_node = soup.find("script", id="__NEXT_DATA__")
        next_data = json.loads(next_data_node.string or next_data_node.get_text()) if next_data_node else {}
        root_key = content_overview_root_key(next_data)
        api_base = clean_text(str(nested_value(next_data, "runtimeConfig", "NEXT_PUBLIC_SEARCH_API_URL") or ""))
        if not api_base:
            runtime_node = soup.find("script", id="__PUBLIC_RUNTIME_CONFIG__")
            public_runtime = json.loads(runtime_node.string or runtime_node.get_text()) if runtime_node else {}
            api_base = clean_text(str(nested_value(public_runtime, "NEXT_PUBLIC_SEARCH_API_URL") or ""))
        api_hostname = clean_text(str(nested_value(next_data, "props", "pageProps", "content", "host") or ""))
        if not root_key or not api_base or not api_hostname:
            raise ValueError("arkivnøgle, API-adresse eller værts-id blev ikke fundet")
        endpoint = normalize_url(urljoin(api_base.rstrip("/") + "/", "api/News/Search"), keep_query=True)
    except Exception as exc:
        append_error(status, f"Officielt MST-nyheds-API kunne ikke forberedes: {exc}")
        return [], False

    result: dict[str, Item] = {}
    candidate_count = 0
    page_size = 100
    max_pages = max(1, min(int(source.get("mst_news_max_pages", 5)), 20))
    api_succeeded = False
    for page in range(max_pages):
        try:
            response = session.post(
                endpoint,
                json={
                    "key": root_key,
                    "documentTypes": ["articlePage"],
                    "subjects": [],
                    "categories": [],
                    "takeAmount": page_size,
                    "skipAmount": page * page_size,
                    "to": None,
                    "from": None,
                    "direction": None,
                    "UserTextInputField": "",
                },
                headers={
                    "Referer": start_url,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Hostname": api_hostname,
                },
                timeout=(CONNECT_TIMEOUT, max(READ_TIMEOUT, 60)),
            )
            response.raise_for_status()
            payload = response.json()
            rows = payload.get("searchResults", []) if isinstance(payload, dict) else []
            if not isinstance(rows, list):
                rows = []
        except Exception as exc:
            append_error(status, f"Officielt MST-nyheds-API kunne ikke hentes: {exc}")
            return sorted(result.values(), key=lambda item: item.published, reverse=True), api_succeeded
        api_succeeded = True
        status.listing_pages += 1
        page_dates: list[datetime] = []
        for record in rows:
            if not isinstance(record, dict):
                continue
            title = clean_text(str(record.get("header") or record.get("name") or ""))
            url = normalize_url(urljoin(start_url, str(record.get("url") or "")), keep_query=True)
            published = parse_date(str(record.get("date") or ""))
            if published:
                page_dates.append(published)
            if not title or not url or not looks_like_article(url, source):
                continue
            candidate_count += 1
            if not published:
                record_rejection(
                    source["name"], title, url, "missing_safe_publication_date",
                    discovered_by="Officielt MST-nyheds-API",
                )
                continue
            if published < ARCHIVE_START:
                continue
            key = canonical_url(url)
            if key in known_urls:
                status.known_candidates_skipped += 1
                continue
            description = strip_markup(str(record.get("lead") or ""))[:900]
            result[key] = with_item_identity(
                Item(source["name"], title, url, published, description),
                first_seen_at=datetime.now(timezone.utc),
            )
        pagination = payload.get("pagination", {}) if isinstance(payload, dict) else {}
        total_results = int(pagination.get("totalResults", len(rows)) or len(rows)) if isinstance(pagination, dict) else len(rows)
        if not rows or (page + 1) * page_size >= total_results:
            break
        if page_dates and min(page_dates) < ARCHIVE_START:
            break
        if REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS)

    status.article_candidates += candidate_count
    status.methods.append("Officielt MST-nyheds-API")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), api_succeeded


def typed_documents(value: object) -> list[dict]:
    """Find TypedDocuments-listen i Skatteforvaltningens søge-API-svar."""
    if isinstance(value, dict):
        documents = value.get("TypedDocuments")
        if isinstance(documents, list):
            return [entry for entry in documents if isinstance(entry, dict)]
        for child in value.values():
            found = typed_documents(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = typed_documents(child)
            if found:
                return found
    return []


def search_field(fields: dict, name: str) -> object:
    value = fields.get(name, {})
    if not isinstance(value, dict):
        return value
    if value.get("Value") is not None:
        return value.get("Value")
    values = value.get("Values")
    if isinstance(values, list) and values:
        return values[0]
    return ""


def collect_next_search_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent et nyere Next.js-nyhedskatalog via dets officielle søge-API."""
    if not source.get("next_search_api"):
        return [], False
    start_urls = source.get("start_urls", [])
    engine_id = clean_text(str(source.get("next_search_engine_id", "")))
    theme = clean_text(str(source.get("next_search_theme", "")))
    if not start_urls or not engine_id or not theme:
        append_error(status, "Next.js-søgekilden mangler start-URL, engine-id eller tema.")
        return [], False
    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    try:
        shell = fetch(session, start_url)
        soup = html_soup(shell)
        next_data_node = soup.find("script", id="__NEXT_DATA__")
        next_data = json.loads(next_data_node.string or next_data_node.get_text()) if next_data_node else {}
        page_id = nested_value(next_data, "props", "pageProps", "content", "page", "id")
        if not page_id:
            raise ValueError("sidens page.id blev ikke fundet")
        language = clean_text(str(source.get("next_search_language", "da"))) or "da"
        group = f"{theme}_{page_id}_{language}"
        endpoint = normalize_url(urljoin(start_url, f"/api/search/{engine_id}"), keep_query=True)
        response = session.get(
            endpoint,
            params={
                "group": group,
                "query": "*",
                "sort": "date",
                "operator": "and",
                "limit": max(20, min(int(source.get("next_search_limit", 1000)), 10000)),
            },
            headers={"Referer": start_url},
            timeout=(CONNECT_TIMEOUT, max(READ_TIMEOUT, int(source.get("next_search_timeout", 60)))),
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        append_error(status, f"Officielt katalog-API kunne ikke hentes: {exc}")
        return [], False
    if REQUEST_DELAY_SECONDS:
        time.sleep(REQUEST_DELAY_SECONDS)

    records = typed_documents(payload)
    result: dict[str, Item] = {}
    for record in records:
        fields = record.get("Fields", {})
        if not isinstance(fields, dict):
            continue
        title = clean_text(str(search_field(fields, "Title") or ""))
        url = normalize_url(urljoin(start_url, str(search_field(fields, "Url") or "")), keep_query=True)
        published = parse_date(str(search_field(fields, "ArticleDate") or ""))
        if not title or not url or not looks_like_article(url, source):
            continue
        if not published:
            record_rejection(
                source["name"], title, url, "missing_safe_publication_date",
                discovered_by="Officielt katalog-API",
            )
            continue
        if published < ARCHIVE_START:
            continue
        key = canonical_url(url)
        if key in known_urls:
            status.known_candidates_skipped += 1
            continue
        description = strip_markup(str(search_field(fields, "Description") or ""))[:900]
        result[key] = with_item_identity(
            Item(source["name"], title, url, published, description),
            first_seen_at=datetime.now(timezone.utc),
        )

    status.listing_pages += 1
    status.article_candidates += len(records)
    status.methods.append("Officielt katalog-API")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), True


def collect_drupal_jsonapi_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent publicerede nyheder fra et officielt Drupal JSON:API-endpoint."""
    endpoint_raw = clean_text(str(source.get("drupal_jsonapi_endpoint", "")))
    if not endpoint_raw:
        return [], False
    start_url = normalize_url(str(source.get("start_urls", [source.get("home_url", "")])[0]), keep_query=True)
    endpoint = normalize_url(urljoin(start_url, endpoint_raw), keep_query=True)
    rows: list[dict] = []
    pages_fetched = 0
    try:
        next_url = endpoint
        params: dict | None = {
            "page[limit]": max(20, min(int(source.get("drupal_jsonapi_limit", 50)), 50)),
            "sort": "-created",
            "filter[status]": 1,
        }
        for _ in range(max(1, min(int(source.get("drupal_jsonapi_max_pages", 10)), 20))):
            response = session.get(
                next_url,
                params=params,
                headers={"Referer": start_url, "Accept": "application/vnd.api+json"},
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            )
            response.raise_for_status()
            payload = response.json()
            page_rows = payload.get("data", []) if isinstance(payload, dict) else []
            if not isinstance(page_rows, list) or not page_rows:
                break
            rows.extend(row for row in page_rows if isinstance(row, dict))
            pages_fetched += 1
            page_dates = [
                parse_date(str((row.get("attributes") or {}).get("created", "")))
                for row in page_rows if isinstance(row.get("attributes"), dict)
            ]
            if any(date and date < ARCHIVE_START for date in page_dates):
                break
            next_link = nested_value(payload, "links", "next", "href")
            if not next_link:
                break
            next_url = normalize_url(str(next_link), keep_query=True)
            params = None
    except Exception as exc:
        append_error(status, f"Drupal-nyheds-API kunne ikke hentes: {exc}")
        return [], False
    if REQUEST_DELAY_SECONDS:
        time.sleep(REQUEST_DELAY_SECONDS)

    result: dict[str, Item] = {}
    candidate_count = 0
    for row in rows:
        attrs = row.get("attributes", {}) if isinstance(row, dict) else {}
        if not isinstance(attrs, dict):
            continue
        title = clean_text(str(attrs.get("title", "")))
        path = attrs.get("path", {})
        raw_url = path.get("alias", "") if isinstance(path, dict) else ""
        if not raw_url:
            node_id = attrs.get("drupal_internal__nid")
            raw_url = f"/node/{node_id}" if node_id else ""
        url = normalize_url(urljoin(start_url, str(raw_url)), keep_query=True)
        published = parse_date(str(
            attrs.get("field_publication_date") or attrs.get("field_date") or attrs.get("created") or ""
        ))
        if not title or not url or not looks_like_article(url, source):
            continue
        candidate_count += 1
        if not published:
            record_rejection(
                source["name"], title, url, "missing_safe_publication_date",
                discovered_by="Drupal JSON:API",
            )
            continue
        if published < ARCHIVE_START:
            continue
        key = canonical_url(url)
        if key in known_urls:
            status.known_candidates_skipped += 1
            continue
        raw_description = (
            attrs.get("field_description") or attrs.get("field_summary") or attrs.get("field_teaser") or ""
        )
        if isinstance(raw_description, dict):
            raw_description = raw_description.get("processed") or raw_description.get("value") or ""
        description = strip_markup(str(raw_description))[:900]
        result[key] = with_item_identity(
            Item(source["name"], title, url, published, description),
            first_seen_at=datetime.now(timezone.utc),
        )

    status.listing_pages += pages_fetched
    status.article_candidates += candidate_count
    status.methods.append("Drupal JSON:API")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), True


def collect_umbraco_search_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent et officielt nyhedsarkiv fra KFST-platformens søge-API."""
    if not source.get("umbraco_search_api"):
        return [], False
    start_urls = source.get("start_urls", [])
    endpoint_raw = clean_text(str(source.get("umbraco_search_endpoint", "")))
    include = clean_text(str(source.get("umbraco_search_include", "")))
    culture = clean_text(str(source.get("umbraco_search_culture", "")))
    page_id = clean_text(str(source.get("umbraco_search_page_id", "")))
    if not start_urls or not endpoint_raw or not include or not culture or not page_id:
        append_error(status, "Umbraco-søgekilden mangler start-URL eller API-parametre.")
        return [], False

    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    endpoint = normalize_url(urljoin(start_url, endpoint_raw), keep_query=True)
    result: dict[str, Item] = {}
    candidate_count = 0
    api_succeeded = False
    max_pages = max(1, min(int(source.get("umbraco_search_max_pages", 20)), 50))

    for page in range(max_pages):
        try:
            response = session.post(
                endpoint,
                data={
                    "topic": "0",
                    "include": include,
                    "culture": culture,
                    "currentPageId": page_id,
                    "years": str(active_archive_years()[-1]),
                    "dateSorting": "2",  # Nyeste først på den officielle side.
                    "page": str(page),
                },
                headers={
                    "Referer": start_url,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                timeout=(CONNECT_TIMEOUT, max(READ_TIMEOUT, 60)),
            )
            response.raise_for_status()
            payload = response.json()
            rows = payload.get("Results", []) if isinstance(payload, dict) else []
            if not isinstance(rows, list):
                raise ValueError("Results var ikke en liste")
        except Exception as exc:
            append_error(status, f"Officielt Umbraco-søge-API kunne ikke hentes: {exc}")
            return sorted(result.values(), key=lambda item: item.published, reverse=True), api_succeeded

        api_succeeded = True
        status.listing_pages += 1
        for record in rows:
            if not isinstance(record, dict):
                continue
            title = clean_text(str(record.get("Name") or ""))
            url = normalize_url(urljoin(start_url, str(record.get("Url") or "")), keep_query=True)
            published = parse_date(str(record.get("Date") or ""))
            if not title or not url or not looks_like_article(url, source):
                continue
            candidate_count += 1
            if not published:
                record_rejection(
                    source["name"], title, url, "missing_safe_publication_date",
                    discovered_by="Officielt Umbraco-søge-API",
                )
                continue
            if published < ARCHIVE_START:
                continue
            key = canonical_url(url)
            if key in known_urls:
                status.known_candidates_skipped += 1
                continue
            description = strip_markup(str(record.get("Teaser") or ""))[:900]
            result[key] = with_item_identity(
                Item(source["name"], title, url, published, description),
                first_seen_at=datetime.now(timezone.utc),
            )

        total = int(payload.get("TotalResults", len(rows)) or len(rows))
        page_size = int(payload.get("PageSize", len(rows)) or len(rows) or 1)
        if not rows or (page + 1) * page_size >= total:
            break
        if REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS)

    status.article_candidates += candidate_count
    status.methods.append("Officielt Umbraco-søge-API")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), api_succeeded


def collect_vive_news_items(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    status: SourceStatus,
) -> tuple[list[Item], bool]:
    """Hent VIVEs nyheder og debatindlæg fra sidens officielle JSON-API."""
    if not source.get("vive_news_api"):
        return [], False
    start_urls = source.get("start_urls", [])
    endpoint_raw = clean_text(str(source.get("vive_news_endpoint", "/api/news")))
    page_id = clean_text(str(source.get("vive_news_page_id", "")))
    culture_id = clean_text(str(source.get("vive_news_culture_id", "")))
    if not start_urls or not endpoint_raw or not page_id or not culture_id:
        append_error(status, "VIVE-kilden mangler start-URL, side-id eller kultur-id.")
        return [], False

    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    endpoint = normalize_url(urljoin(start_url, endpoint_raw), keep_query=True)
    limit = max(16, min(int(source.get("vive_news_limit", 100)), 500))
    max_pages = max(1, min(int(source.get("vive_news_max_pages", 5)), 20))
    result: dict[str, Item] = {}
    candidate_count = 0
    api_succeeded = False

    for page in range(max_pages):
        offset = page * limit
        empty_retries = 0
        while True:
            try:
                response = session.get(
                    endpoint,
                    params={
                        "pageId": page_id,
                        "cultureId": culture_id,
                        "years": str(active_archive_years()[-1]),
                        "limit": limit,
                        "offset": offset,
                    },
                    headers={"Referer": start_url, "Accept": "application/json"},
                    timeout=(CONNECT_TIMEOUT, max(READ_TIMEOUT, 60)),
                )
                response.raise_for_status()
                payload = response.json()
                rows = payload.get("data", []) if isinstance(payload, dict) else []
                if not isinstance(rows, list):
                    raise ValueError("data var ikke en liste")
            except Exception as exc:
                append_error(status, f"VIVEs officielle nyheds-API kunne ikke hentes: {exc}")
                return sorted(result.values(), key=lambda item: item.published, reverse=True), api_succeeded

            if page == 0 and not rows and empty_retries == 0:
                # VIVEs API kan lejlighedsvis svare 200 med en tom dataliste,
                # selv om samme forespørgsel kort efter returnerer hele arkivet.
                empty_retries += 1
                status.retry_attempts += 1
                if REQUEST_DELAY_SECONDS:
                    time.sleep(REQUEST_DELAY_SECONDS)
                continue
            break

        api_succeeded = True
        status.listing_pages += 1
        for record in rows:
            if not isinstance(record, dict):
                continue
            title = clean_text(str(record.get("title") or record.get("name") or ""))
            url = normalize_url(urljoin(start_url, str(record.get("url") or "")), keep_query=True)
            published = parse_date(str(record.get("date8601") or record.get("date") or ""))
            if not title or not url or not looks_like_article(url, source):
                continue
            candidate_count += 1
            if not published:
                record_rejection(
                    source["name"], title, url, "missing_safe_publication_date",
                    discovered_by="VIVE nyheds-API",
                )
                continue
            if published < ARCHIVE_START:
                continue
            key = canonical_url(url)
            if key in known_urls:
                status.known_candidates_skipped += 1
                continue
            description = strip_markup(str(record.get("teaser") or ""))[:900]
            result[key] = with_item_identity(
                Item(source["name"], title, url, published, description),
                first_seen_at=datetime.now(timezone.utc),
            )

        pagination = payload.get("pagination", {}) if isinstance(payload, dict) else {}
        total = int(pagination.get("total", len(rows)) or len(rows)) if isinstance(pagination, dict) else len(rows)
        if not rows or offset + len(rows) >= total:
            break
        if REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS)

    status.article_candidates += candidate_count
    status.methods.append("VIVE nyheds-API")
    return sorted(result.values(), key=lambda item: item.published, reverse=True), api_succeeded


def collect_nyidanmark_candidates(
    session: requests.Session,
    source: dict,
    status: SourceStatus,
) -> tuple[dict[str, Candidate], bool]:
    """Hent det fælles SIRI/US-arkiv fra Ny i Danmarks officielle nyheds-API.

    API'et leverer rubrik, URL og publiceringsdato. Selve artikelsiden hentes
    efterfølgende, så den eksisterende kildefiltrering fortsat afgør, om
    artiklen tilhører SIRI, Udlændingestyrelsen eller begge myndigheder.
    """
    endpoint_raw = clean_text(str(source.get("nyidanmark_news_api", "")))
    if not endpoint_raw:
        return {}, False
    start_urls = source.get("start_urls", [])
    if not start_urls:
        append_error(status, "Ny i Danmark-kilden mangler en start-URL.")
        return {}, False
    start_url = normalize_url(str(start_urls[0]), keep_query=True)
    endpoint = normalize_url(urljoin(start_url, endpoint_raw), keep_query=True)
    try:
        response = fetch(session, endpoint)
        payload = response.json()
        rows = payload.get("newsArticles", []) if isinstance(payload, dict) else payload
        if isinstance(rows, str):
            rows = json.loads(rows)
        if not isinstance(rows, list):
            raise ValueError("newsArticles var ikke en liste")
    except Exception as exc:
        append_error(status, f"Ny i Danmarks officielle nyheds-API kunne ikke hentes: {exc}")
        return {}, False

    result: dict[str, Candidate] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = clean_text(str(row.get("ArticleTitle", "")))
        url = normalize_url(urljoin(start_url, str(row.get("Url", ""))), keep_query=True)
        raw_date = row.get("PublishingDateTime") or row.get("PublishingDate") or ""
        published = parse_date(str(raw_date))
        if not title or not url or not looks_like_article(url, source):
            continue
        if not published:
            record_rejection(
                source["name"], title, url, "missing_safe_publication_date",
                discovered_by="Ny i Danmark API",
            )
            continue
        if published < ARCHIVE_START:
            continue
        key = canonical_url(url)
        result[key] = merge_candidate(
            result.get(key),
            Candidate(
                url=url,
                title=title,
                published=published,
                discovered_by="Ny i Danmark API",
                title_priority=3,
            ),
        )

    status.listing_pages += 1
    status.methods.append("Ny i Danmark API")
    return result, True

def nationalbank_rows(soup):
    """Pressearkivet indeholder også markedsmeddelelser. Kun /presse/arkiv/ tillades."""
    for card in soup.select("dnb-tile[link][meta-data]"):
        ref = json.loads(card["link"])
        meta = json.loads(card["meta-data"])
        stamp = nested_value(meta, "publishTime", "dateTime")
        if not stamp or meta.get("type") not in (None, "", "Pressemeddelelse"):
            continue
        published = datetime.fromisoformat(stamp)
        if published.tzinfo is None:
            published = published.replace(tzinfo=ZoneInfo("Europe/Copenhagen"))
        yield ref.get("url"), ref.get("text"), published.isoformat(), card.get("text", "")


def digital_health_rows(session, url, soup):
    node = soup.select_one("dsd-newslistpage[data-json]")
    if not node:
        raise ValueError("Nyhedslisten mangler.")
    model = json.loads(node["data-json"])
    parent = model["parentKey"]
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", parent) or model["apiPrefix"] != "/assets-dsd/api":
        raise ValueError("Ukendt konfiguration af nyhedslisten.")
    endpoint = urljoin(url, "/assets-dsd/api/comp/dsd/newslist?parentKey=" + parent)
    for row in fetch(session, endpoint).json():
        intro = BeautifulSoup(row.get("manchet") or "", "html.parser").get_text(" ", strip=True)
        yield row.get("link"), row.get("title"), row.get("date"), intro


def institute_rows(session, url, soup, status, limit):
    """Bevar titel, udgivelsestid og manchet fra det samme nyhedskort."""
    for page in range(limit):
        if page:
            soup = html_soup(fetch(session, url + "?page=" + str(page)))
        cards = soup.select(".node--type-news")
        if not cards:
            raise ValueError("Institut for Menneskerettigheder: ingen nyhedskort.")
        status.listing_pages += 1
        dates = []
        for card in cards:
            anchor = card.select_one("h3 a[href]")
            stamp = card.select_one("time[datetime]")
            if not anchor or not stamp:
                append_error(status, "Nyhedskort mangler link eller dato.")
                continue
            date = stamp["datetime"]
            dates.append(date[:10])
            title = clean_text(anchor.get_text(" ", strip=True))
            intro = card.select_one(".field-intro")
            description = clean_text(intro.get_text(" ", strip=True)) if intro else ""
            kind = card.select_one(".bundle-fieldnode")
            if kind and clean_text(kind.get_text()).casefold() not in {"nyhed", "pressemeddelelse"}:
                continue
            if re.match(r"^(?:kronik|debat(?:indlæg)?|kommentar|invitation|tilmeld dig|kom til|"
                        r"her kan du møde|præg menneskerettighedsdebatten på folkemødet|"
                        r"studer menneskerettigheder|institut for menneskerettigheder (?:inviterer|søger))\b",
                        title, re.I) or re.match(r"^(?:kronik:|debat(?:indlæg)?:|\d+ unge søges\b)", description, re.I):
                continue
            yield anchor["href"], title, date, description
        if not soup.select_one('a[rel~="next"]') or (dates and max(dates) < ARCHIVE_START.date().isoformat()):
            return
    status.pagination_limited = True


def institute_news_article(session, address, status):
    # Oversigtskortet siger "Nyhed" selv ved kronikker. Genren står på artiklen.
    status.article_fetches += 1
    page = html_soup(fetch(session, address))
    if not page.select_one("article h1"):
        raise ValueError("Ingen artikeloverskrift.")
    label = page.select_one("article .octo-slug")
    genre = clean_text(label.get_text(" ", strip=True)).casefold() if label else ""
    return not re.match(r"^(?:kronik|debat(?:indlæg)?|kommentar|replik|invitation|arrangement|konference|webinar)\b", genre)


def collect_catalogue(session, source, known_urls, status, *, previous, fast, full_audit):
    url = source["start_urls"][0]
    kind = source["news_catalogue"]
    items = {}
    seen = set()
    try:
        soup = html_soup(fetch(session, url))
        if kind == "nationalbank":
            rows = nationalbank_rows(soup)
        elif kind == "digital_health":
            rows = digital_health_rows(session, url, soup)
        elif kind == "human_rights":
            initial = not previous.get("last_success_at") or previous.get("incomplete_scan")
            limit = 60 if full_audit or initial else (2 if fast else 12)
            status.excluded_genres = [] if full_audit else list(previous.get("excluded_genres") or [])[-256:]
            rows = institute_rows(session, url, soup, status, limit)
        else:
            raise ValueError("Ukendt nyhedskatalog.")
        for link, title, stamp, intro in rows:
            address = normalize_url(urljoin(url, link or ""), keep_query=False)
            if not address.startswith("https://") or not looks_like_article(address, source):
                continue
            title = clean_text((title or "").replace("\u00ad", ""))
            published = parse_date(stamp or "")
            if not published or published < ARCHIVE_START or is_generic_item_title(title, source["name"]):
                continue
            key = canonical_url(address)
            if key in seen:
                continue
            seen.add(key)
            if not fast and kind != "human_rights":
                status.listing_sample = ((status.listing_sample or []) + [address])[:24]
            if key in known_urls:
                status.known_candidates_skipped += 1
                continue
            if kind == "human_rights":
                fingerprint = hashlib.sha256((key + "\n" + title).encode()).hexdigest()[:32]
                if fingerprint in status.excluded_genres:
                    continue
                try:
                    if not institute_news_article(session, address, status):
                        status.excluded_genres.append(fingerprint)
                        continue
                except (requests.RequestException, ValueError) as exc:
                    append_error(status, f"Artikel kunne ikke genrekontrolleres: {address}: {exc}")
                    if is_rate_limit_error(exc) or len(status.errors) >= 3:
                        break
                    continue
            description = clean_text((intro or "").replace("\u00ad", ""))[:900]
            items[key] = with_item_identity(Item(source["name"], title, address, published, description),
                                            first_seen_at=datetime.now(timezone.utc))
        if not seen and not status.listing_pages:
            raise ValueError("Ingen genkendelige artikler i nyhedskataloget.")
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
        append_error(status, f"Nyhedskatalog kunne ikke hentes: {url}: {exc}")
    if seen:
        status.listing_pages = max(1, status.listing_pages)
        status.methods.append("Nyheds-API" if kind == "digital_health" else "HTML")
    status.article_candidates = len(seen)
    status.fresh_items = status.accepted_new = len(items)
    return sorted(items.values(), key=lambda item: item.published, reverse=True), status


def collect_source(
    session: requests.Session,
    source: dict,
    known_urls: set[str],
    source_state: dict | None = None,
    *,
    fast: bool = False,
    full_audit: bool = False,
) -> tuple[list[Item], SourceStatus]:
    status = SourceStatus(source["name"], source.get("home_url", source.get("start_urls", [""])[0]))
    status.fast_mode = fast

    if source.get("news_catalogue"):
        return collect_catalogue(session, source, known_urls, status,
                                 previous=source_state or {},
                                 fast=fast, full_audit=full_audit)

    umbraco_items, umbraco_ok = collect_umbraco_search_items(session, source, known_urls, status)
    if umbraco_ok and not source.get("umbraco_search_supplemental"):
        status.fresh_items = len(umbraco_items)
        status.accepted_new = len(umbraco_items)
        return umbraco_items, status

    vive_items, vive_ok = collect_vive_news_items(session, source, known_urls, status)
    if vive_ok and not source.get("vive_news_supplemental"):
        status.fresh_items = len(vive_items)
        status.accepted_new = len(vive_items)
        return vive_items, status

    politi_items, politi_ok = collect_politi_news_items(session, source, known_urls, status)
    if politi_ok and not source.get("politi_news_supplemental"):
        status.fresh_items = len(politi_items)
        status.accepted_new = len(politi_items)
        return politi_items, status

    search_items, search_ok = collect_next_search_items(session, source, known_urls, status)
    if search_ok and not source.get("next_search_supplemental"):
        status.fresh_items = len(search_items)
        status.accepted_new = len(search_items)
        return search_items, status

    next_items, next_ok = collect_next_index_items(session, source, known_urls, status)
    if next_ok and not source.get("next_index_supplemental"):
        status.fresh_items = len(next_items)
        status.accepted_new = len(next_items)
        return next_items, status

    drupal_items, drupal_ok = collect_drupal_jsonapi_items(session, source, known_urls, status)
    if drupal_ok and not source.get("drupal_jsonapi_supplemental"):
        status.fresh_items = len(drupal_items)
        status.accepted_new = len(drupal_items)
        return drupal_items, status

    mst_items, mst_ok = collect_mst_news_items(session, source, known_urls, status)
    if mst_ok and not source.get("mst_news_supplemental"):
        # Søgeindekset kan svare 200 og stadig mangle de seneste dages nyheder.
        if source.get("supplement_with_sitemap"):
            candidates = discover_sitemap_candidates(session, source, status)
            status.sitemap_scan_performed = True
            seen = known_urls | {canonical_url(item.url) for item in mst_items}
            status.article_candidates = max(status.article_candidates, len(candidates))
            for key, candidate in candidates.items():
                if key not in seen:
                    item = item_from_candidate(session, source, candidate, status)
                    if item and canonical_url(item.url) not in seen:
                        mst_items.append(item)
                        seen.add(canonical_url(item.url))
            mst_items.sort(key=lambda item: item.published, reverse=True)
        status.fresh_items = len(mst_items)
        status.accepted_new = len(mst_items)
        return mst_items, status

    verified_items, verified_ok = collect_verified_archive_items(source, known_urls, status)
    verified_candidate_count = status.article_candidates if verified_ok else 0

    ritzau_items, ritzau_ok = ([], False) if source.get("ritzau_on_failure") else collect_ritzau_items(
        session, source, known_urls, status
    )
    ritzau_candidate_count = (
        status.article_candidates - verified_candidate_count if ritzau_ok else 0
    )
    if ritzau_ok and not source.get("ritzau_supplemental"):
        status.fresh_items = len(ritzau_items)
        return ritzau_items, status

    source_state = source_state or {}
    nyidanmark_candidates, nyidanmark_ok = collect_nyidanmark_candidates(session, source, status)
    listing_candidates, discovered_feeds = crawl_listing_pages(
        session, source, status, source_state, fast=fast, full_audit=full_audit
    )
    if listing_candidates:
        status.methods.append("HTML")
    elif verified_ok and source.get("verified_archive_ignores_cloudflare_403"):
        # ERSTs Cloudflare-regel afviser jævnligt GitHub Actions med en kendt
        # 403-challenge. Det verificerede grundarkiv er netop sikkerhedsnettet
        # for denne situation, så den forventede afvisning skal ikke vises som
        # en kildefejl. Andre fejl bevares og er fortsat synlige i diagnostikken.
        status.errors = [
            message for message in (status.errors or [])
            if not (
                message.startswith("Liste kunne ikke hentes:")
                and "erhvervsstyrelsen.dk/nyheder" in message
                and "403 Client Error" in message
            )
        ]

    feed_items = collect_feed_items(session, source, discovered_feeds, status, known_urls)
    needs_sitemap_fallback = (
        not listing_candidates
        and not nyidanmark_candidates
        and "RSS/Atom" not in (status.methods or [])
        and not ritzau_ok
        and not nyidanmark_ok
    )
    sitemap_due = full_audit or needs_sitemap_fallback or source.get("supplement_with_sitemap") or (
        (not fast) and due_since(
            source_state.get("last_sitemap_scan_at"),
            cfg_int("sitemap_scan_hours", DEFAULT_SITEMAP_SCAN_HOURS, 1, 24 * 31),
        )
    )
    if source.get("disable_sitemap"):
        sitemap_candidates = {}
    elif sitemap_due:
        sitemap_candidates = discover_sitemap_candidates(session, source, status)
        status.sitemap_scan_performed = True
    else:
        sitemap_candidates = {}
        status.sitemap_skipped_by_cache = True

    candidates = dict(nyidanmark_candidates)
    for key, candidate in listing_candidates.items():
        candidates[key] = merge_candidate(candidates.get(key), candidate)
    for key, candidate in sitemap_candidates.items():
        candidates[key] = merge_candidate(candidates.get(key), candidate)
    if source.get("ritzau_on_failure") and not candidates and (status.errors or not source_crawl_ok(status)):
        ritzau_items, ritzau_ok = collect_ritzau_items(session, source, known_urls, status)
        ritzau_candidate_count = status.article_candidates - verified_candidate_count
        if ritzau_ok and ritzau_candidate_count:
            status.public_site_warning = "Kildens webarkiv kunne ikke hentes. Officielle pressemeddelelser hentes via Ritzau; øvrige nyheder kan mangle."
        elif ritzau_ok:
            status.methods.remove("Via Ritzau API")
            append_error(status, "Via Ritzau-reserven indeholdt ingen aktuelle kandidater.")
    status.article_candidates = (
        len(candidates) + verified_candidate_count + ritzau_candidate_count
    )

    fresh: dict[str, Item] = {}
    for item in search_items:
        key = canonical_url(item.url)
        fresh[key] = better_item(fresh.get(key), item)
    for item in next_items:
        key = canonical_url(item.url)
        fresh[key] = better_item(fresh.get(key), item)
    for item in drupal_items:
        key = canonical_url(item.url)
        fresh[key] = better_item(fresh.get(key), item)
    for item in verified_items:
        key = canonical_url(item.url)
        fresh[key] = better_item(fresh.get(key), item)
    for item in ritzau_items:
        key = canonical_url(item.url)
        fresh[key] = better_item(fresh.get(key), item)
    for item in feed_items:
        key = canonical_url(item.url)
        fresh[key] = better_item(fresh.get(key), item)

    if not fast:
        status.listing_sample = [row.url for row in listing_candidates.values()
                                 if row.published is None or row.published >= ARCHIVE_START][:24]
    for key, candidate in candidates.items():
        if key in known_urls:
            status.known_candidates_skipped += 1
            continue
        item = item_from_candidate(session, source, candidate, status)
        if item:
            item_key = canonical_url(item.url)
            fresh[item_key] = better_item(fresh.get(item_key), item)

    status.fresh_items = len(fresh)
    status.accepted_new = len(fresh)
    return sorted(fresh.values(), key=lambda item: item.published, reverse=True), status


def evaluate_source_self_test(status: SourceStatus, previous_state: dict | None = None) -> None:
    previous_state = previous_state or {}
    notes: list[str] = []
    if not source_crawl_ok(status):
        status.self_test = "fail"
        notes.append("Ingen teknisk vellykket hentemetode i denne kørsel.")
    else:
        status.self_test = "pass"
        if status.unexpected_redirects:
            status.self_test = "warn"
            notes.append("En officiel URL viderestillede til et uventet domæne.")
        if status.public_site_warning:
            status.self_test = "warn"
            notes.append(status.public_site_warning)
        previous_candidates = max(
            int(previous_state.get("last_full_candidate_count", 0) or 0),
            int(previous_state.get("last_candidate_count", 0) or 0),
            int(float(previous_state.get("expected_candidate_count", 0) or 0)),
        )
        if previous_candidates > 0 and status.listing_pages > 0 and status.article_candidates == 0 and "RSS/Atom" not in (status.methods or []):
            status.self_test = "warn"
            notes.append("Nyhedssiden kunne hentes, men ingen artikelkandidater blev genkendt; layoutet kan være ændret.")
        if (
            not status.fast_mode
            and not status.pagination_limited
            and not status.historical_pages_skipped
            and not status.sitemap_skipped_by_cache
            and previous_candidates >= IMPOSSIBLE_CHANGE_MIN_BASELINE
            and status.article_candidates < max(2, int(previous_candidates * IMPOSSIBLE_CHANGE_RATIO))
        ):
            status.self_test = "warn"
            notes.append(
                f"Kandidatantal faldt fra {previous_candidates} til {status.article_candidates}; "
                "arkivet bevares uændret som sikkerhedsnet."
            )
        if status.errors and status.self_test == "pass":
            status.self_test = "warn"
            notes.append("Kilden havde delvise hentefejl, men mindst én metode lykkedes.")

        missing_safe = sum(
            1 for entry in REJECTED_CANDIDATES.values()
            if entry.get("source") == status.name
            and entry.get("reason") == "missing_safe_publication_date"
        )
        date_scope = missing_safe + max(0, int(status.accepted_new or 0))
        if missing_safe >= 3 and date_scope and missing_safe / date_scope >= 0.75:
            status.self_test = "warn"
            notes.append(
                f"{missing_safe} kandidater blev afvist uden sikker publiceringsdato; "
                "datodækningen bør kontrolleres, selv om kilden teknisk kunne hentes."
            )
    reliable_volume_check = not (
        status.fast_mode
        or status.pagination_limited
        or status.historical_pages_skipped
        or status.sitemap_skipped_by_cache
    )
    expected_raw = previous_state.get(
        "expected_candidate_count",
        previous_state.get("last_full_candidate_count", 0),
    )
    try:
        expected = float(expected_raw or 0)
    except (TypeError, ValueError):
        expected = 0.0
    if expected > 0:
        status.expected_candidate_count = round(expected, 1)
        status.candidate_volume_ratio = round(status.article_candidates / expected, 3)
    if (
        reliable_volume_check
        and expected >= 10
        and status.article_candidates < expected * 0.55
    ):
        status.quality_flags.append(
            f"Kandidatniveauet er {status.article_candidates} mod forventet ca. {expected:.0f}."
        )
    status.self_test_notes = notes


def evaluate_source_public_warning(status: SourceStatus, previous_state: dict | None = None) -> None:
    """Vis kun handlingskrævende kildefejl offentligt; behold resten i diagnostikken."""
    previous_state = previous_state or {}
    status.public_warning = status.self_test in {"warn", "fail"}
    if not status.public_warning:
        return

    previous_failures = int(previous_state.get("consecutive_failures", 0) or 0)
    if status.self_test == "fail" and not source_crawl_ok(status) and previous_failures == 0:
        # En enkelt timeout er normalt et kortvarigt netværksproblem. Arkivet
        # bevares, og fejlen står fortsat i health/diagnostics. Den endelige
        # vurdering af varighed sker efter genforsøg i publication_policy.
        status.public_warning = False
        return

    partial_note = "Kilden havde delvise hentefejl, men mindst én metode lykkedes."
    notes = list(status.self_test_notes or [])
    if status.self_test == "warn" and notes == [partial_note] and source_crawl_ok(status):
        expected_raw = previous_state.get(
            "expected_candidate_count",
            previous_state.get("last_full_candidate_count", 0),
        )
        try:
            expected = float(expected_raw or 0)
        except (TypeError, ValueError):
            expected = 0.0
        current = max(0, int(status.article_candidates or 0))
        coverage_ok = current > 0 and (expected <= 0 or current >= expected * 0.75)
        if coverage_ok:
            # En alternativ metode har leveret normal dækning. Den mislykkede
            # ekstrametode er nyttig diagnostik, men ikke en offentlig advarsel.
            status.public_warning = False

    empty_result_note = "Nyhedssiden kunne hentes, men ingen artikelkandidater blev genkendt; layoutet kan være ændret."
    if status.self_test == "warn" and notes == [empty_result_note] and status.article_candidates == 0:
        repeated_empty_result = (
            previous_state.get("last_self_test") == "warn"
            and int(previous_state.get("last_candidate_count", 0) or 0) == 0
        )
        if not repeated_empty_result:
            # Et enkelt tomt, men teknisk gyldigt API-svar kan være en kortvarig
            # backendfejl. Det bliver i diagnostikken og bliver først offentligt,
            # hvis den fortsætter længe nok på tværs af opdateringer.
            status.public_warning = False


def source_has_public_warning(status: SourceStatus) -> bool:
    if status.public_warning is not None:
        return status.public_warning
    return status.self_test in {"warn", "fail"}


def annotate_date_pattern_warning(status: SourceStatus, items: list[Item]) -> None:
    if len(items) < DATE_PATTERN_MIN_ITEMS:
        return
    counts = Counter(item.published.date().isoformat() for item in items)
    date_value, count = counts.most_common(1)[0]
    if count / len(items) >= 0.9:
        status.date_pattern_warning = (
            f"{count}/{len(items)} accepterede poster har samme publiceringsdato {date_value}. "
            "Kontrollér datoparseren, hvis mønsteret fortsætter."
        )
        if status.self_test == "pass":
            status.self_test = "warn"
        if status.self_test_notes is not None:
            status.self_test_notes.append(status.date_pattern_warning)


def source_is_retired(source: dict, now: datetime | None = None) -> bool:
    since = source.get("retired_from")
    if not since:
        return False
    today = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Europe/Copenhagen")).date()
    return today >= datetime.fromisoformat(since).date()


def needs_dns_recovery(status: SourceStatus) -> bool:
    """Kun totalt mislykkede DNS-hentninger; TLS-, layout- og HTTP-fejl ændres ikke."""
    return not status.retired_from and not source_crawl_ok(status) and any(
        marker in str(error).casefold()
        for error in status.errors or []
        for marker in ("nameresolutionerror", "temporary failure in name resolution", "failed to resolve")
    )


def is_transient_source_error(message: str) -> bool:
    text = clean_text(message).casefold()
    if any(marker in text for marker in ("ssl", "certificate", "403", "404", "cloudflare")):
        return False
    return bool(re.search(r"\b(?:408|429|500|502|503|504)\s+(?:client|server)\s+error\b", text)) or any(
        marker in text for marker in (
            "timeout", "timed out", "remotedisconnected", "remote end closed",
            "connection aborted", "connection reset", "connectionerror", "protocolerror",
            "nameresolutionerror", "temporary failure in name resolution", "failed to resolve",
        )
    )


def needs_partial_recovery(status: SourceStatus) -> bool:
    """Genkontrollér reelle, delvise netværksudfald med fungerende reserve."""
    return bool(
        not status.retired_from and source_crawl_ok(status)
        and source_has_public_warning(status) and status.article_candidates > 0
        and status.errors and all(is_transient_source_error(error) for error in status.errors)
        and not (status.fast_mode and any(is_rate_limit_error(error) for error in status.errors))
    )


def public_source_notes(status: SourceStatus) -> list[str]:
    if not source_crawl_ok(status):
        return ["Opdateringen er forsinket. Tidligere nyheder er bevaret."]
    if status.public_site_warning:
        return [status.public_site_warning]
    if status.unexpected_redirects:
        return ["Kilden har ændret adresse. Kontrollér artiklerne hos udgiveren."]
    partial_note = "Kilden havde delvise hentefejl, men mindst én metode lykkedes."
    if needs_partial_recovery(status) and status.self_test_notes == [partial_note]:
        checked = "Automatisk genkontrol er udført; næste opdatering prøver igen." if status.recovery_outcome else "Siden prøver automatisk igen."
        return ["En af kildens indgange har forbindelsesproblemer. Nyheder hentes fortsat, og arkivet bevares. " + checked]
    if status.self_test_notes and not status.errors:
        return list(status.self_test_notes)
    if not status.article_candidates:
        return ["Kilden svarer, men der kunne ikke findes artikler. Arkivet er bevaret."]
    return ["Nogle nyheder kan mangle. Vi prøver automatisk igen."]


def connection_timeout(status: SourceStatus) -> bool:
    return not source_crawl_ok(status) and any(
        "connecttimeout" in msg.casefold() or "connect timeout" in msg.casefold()
        for msg in status.errors or []
    )


def publication_policy(statuses: list[SourceStatus], previous: dict,
                       now: datetime, slot: str) -> None:
    """Efter alle genforsøg: én hændelse pr. tidsrum, teknik i diagnostikken."""
    for row in statuses:
        old = previous.get(row.name, {})
        row.last_good = old.get("last_success_at") or ""
        if row.retired_from:
            continue
        failed = not source_crawl_ok(row)
        issue = failed or row.unexpected_redirects or row.public_site_warning or source_has_public_warning(row) or (
            row.self_test == "warn" and not row.article_candidates
        )
        if not issue:
            row.issue_since, row.issue_slots = "", 0
            continue
        # En reserve med normal dækning tæller ikke som en fejl.
        same_slot = bool(slot and slot == old.get("issue_slot"))
        row.issue_slots = int(old.get("issue_slots") or 0) + (0 if same_slot else 1)
        row.issue_since = old.get("issue_since") or now.isoformat()
        try:
            since = datetime.fromisoformat(row.issue_since)
            elapsed = now - since
        except (ValueError, TypeError):
            row.issue_since, elapsed = now.isoformat(), timedelta()
        # Ved opgradering: bevar tidligere dokumenterede, langvarige udfald.
        if failed and not old.get("issue_since") and int(old.get("consecutive_failures") or 0) >= 3 and row.last_good:
            try:
                last_good = datetime.fromisoformat(row.last_good)
                if now - last_good >= timedelta(hours=2):
                    row.issue_since = row.last_good
                    row.issue_slots = max(row.issue_slots, 4)
                    elapsed = now - last_good
            except (TypeError, ValueError):
                pass
        serious = bool(row.unexpected_redirects)
        row.public_warning = serious or (row.issue_slots >= 3 and elapsed >= timedelta(hours=2))


def collect_fresh_items(
    sources: list[dict],
    known_urls: set[str],
    source_state: dict[str, dict] | None = None,
    *,
    fast: bool = False,
    full_audit: bool = False,
) -> tuple[list[Item], list[SourceStatus]]:
    session = create_session(fast=fast and not full_audit)
    audit_session: requests.Session | None = None
    all_items: dict[str, Item] = {}
    statuses: list[SourceStatus] = []
    dns_recovery: list[tuple[int, dict, float]] = []
    partial_recovery: list[tuple[int, dict, float]] = []
    source_state = source_state or {}
    max_attempts = cfg_int("source_retry_attempts", DEFAULT_SOURCE_RETRY_ATTEMPTS, 1, 4)
    wait_seconds = cfg_int("source_retry_wait_seconds", DEFAULT_SOURCE_RETRY_WAIT_SECONDS, 0, 30)

    timed_out_hosts: set[str] = set()
    for index, source in enumerate(sources, start=1):
        if source_is_retired(source):
            statuses.append(SourceStatus(
                source["name"], source.get("home_url", ""),
                retired_from=source["retired_from"], self_test="retired", public_warning=False,
            ))
            continue
        print(f"[{index}/{len(sources)}] Henter {source['name']} ...", file=sys.stderr)
        started = time.monotonic()
        items: list[Item] = []
        status = SourceStatus(source["name"], source.get("home_url", ""))
        source_full_audit = full_audit or bool(source.get("_full_audit_on_refresh"))
        source_fast = fast and not source_full_audit
        if fast and not full_audit and source_full_audit and audit_session is None:
            audit_session = create_session()
        source_session = audit_session if audit_session is not None and source_full_audit else session
        status.fast_mode = source_fast
        previous = source_state.get(source["name"], {})
        first_errors: list[str] = []
        for attempt in range(1, max_attempts + 1):
            if source_fast and isinstance(source_session, requests.Session):
                adapter = source_session.get_adapter("https://")
                if isinstance(adapter, ConnectionBudgetAdapter):
                    adapter.unreachable_origins.clear()
            try:
                items, status = collect_source(
                    source_session, source, known_urls, previous,
                    fast=source_fast, full_audit=source_full_audit,
                )
            except Exception as exc:
                status = SourceStatus(source["name"], source.get("home_url", ""))
                status.fast_mode = source_fast
                append_error(status, f"Uventet kildefejl: {exc}")
                items = []
            status.retry_attempts += attempt - 1
            previous_volume = max(
                int(previous.get("last_full_candidate_count", 0) or 0),
                int(previous.get("last_candidate_count", 0) or 0),
                int(float(previous.get("expected_candidate_count", 0) or 0)),
            )
            retry_empty = (
                attempt == 1 and attempt < max_attempts and previous_volume > 0
                and status.article_candidates == 0 and status.known_candidates_skipped == 0
                and not items and source_crawl_ok(status)
            )
            if source_crawl_ok(status) and not retry_empty:
                if first_errors:
                    status.recovery_errors = [*(status.recovery_errors or []), *first_errors[:3]]
                break
            if source_fast and any(is_rate_limit_error(error) for error in status.errors or []):
                # Vent til næste planlagte kørsel, hvis kilden beder os om at sænke farten.
                break
            if source_fast and connection_timeout(status):
                host = urlparse(source.get("home_url") or status.home_url or "").hostname
                if host:
                    timed_out_hosts.add(host)
                if len(timed_out_hosts) >= 3:
                    # Fortsæt med alle kilder. Undgå ventetid på identiske
                    # genforsøg fra samme net ved et samtidigt udfald.
                    break
            first_errors.extend(status.errors or [])
            if attempt < max_attempts:
                print(f"  -> {'tomt resultat' if retry_empty else 'teknisk fejl'}; prøver igen ({attempt + 1}/{max_attempts}) ...", file=sys.stderr)
                if wait_seconds:
                    time.sleep(wait_seconds)

        evaluate_source_self_test(status, previous)
        annotate_date_pattern_warning(status, items)
        evaluate_source_public_warning(status, previous)
        for item in items:
            key = canonical_url(item.url) or item.article_id
            all_items[key] = better_item(all_items.get(key), item)
        duration = time.monotonic() - started
        status.crawl_seconds = round(duration, 3)
        statuses.append(status)
        if needs_dns_recovery(status) and len(dns_recovery) < 3:
            dns_recovery.append((len(statuses) - 1, source, time.monotonic()))
        elif needs_partial_recovery(status) and len(partial_recovery) < 3:
            partial_recovery.append((len(statuses) - 1, source, time.monotonic()))
        method_text = ", ".join(dict.fromkeys(status.methods or [])) or "ingen fund"
        print(
            f"  -> {len(items)} nye/opdaterede, {status.article_candidates} kandidater, "
            f"{method_text}, selvtest={status.self_test}, {duration:.1f} sek.",
            file=sys.stderr,
        )

    session.close()
    if audit_session is not None:
        audit_session.close()
    # Vent til de øvrige kilder er behandlet. En kort resolverfejl får dermed
    # tid til at forsvinde, i stedet for kun at få to tætliggende forsøg.
    # Samlet højst tre ekstra forsøg. Totale DNS-udfald prioriteres først.
    for position, source, failed_at in (dns_recovery + partial_recovery)[:3]:
        old = statuses[position]
        dns_attempt = needs_dns_recovery(old)
        label = "DNS-genkontrol" if dns_attempt else "Forbindelsesgenkontrol"
        previous = source_state.get(source["name"], {})
        remaining = 15 - (time.monotonic() - failed_at)
        if remaining > 0:
            time.sleep(remaining)
        print(f"{label} før udgivelse: {source['name']}", file=sys.stderr)
        started = time.monotonic()
        recovery_session = create_session(fast=old.fast_mode)
        try:
            items, recovered = collect_source(
                recovery_session, source, known_urls | set(all_items), previous,
                fast=old.fast_mode,
                full_audit=full_audit or bool(source.get("_full_audit_on_refresh")),
            )
            for item in items:
                key = canonical_url(item.url) or item.article_id
                all_items[key] = better_item(all_items.get(key), item)
            recovered_items = [item for item in all_items.values() if item.source == source["name"]]
            recovered.fresh_items = len(recovered_items)
            recovered.accepted_new = len(recovered_items)
            evaluate_source_self_test(recovered, previous)
            annotate_date_pattern_warning(recovered, recovered_items)
            evaluate_source_public_warning(recovered, previous)
            recovery_ok = source_crawl_ok(recovered) and (
                dns_attempt or (
                    not source_has_public_warning(recovered) and not recovered.errors
                    and recovered.article_candidates >= old.article_candidates
                )
            )
            if recovery_ok:
                recovered.retry_attempts += old.retry_attempts + 1
                recovered.recovery_errors = [*(old.recovery_errors or []), *(old.errors or []), *(recovered.recovery_errors or [])]
                recovered.recovery_outcome = "recovered" if not source_has_public_warning(recovered) else "partial"
                recovered.crawl_seconds = round(old.crawl_seconds + time.monotonic() - started, 3)
                statuses[position] = recovered
            else:
                for error in recovered.errors or []:
                    if error not in (old.errors or []):
                        append_error(old, label + ": " + error)
        except Exception as exc:
            append_error(old, f"{label} mislykkedes: {exc}")
        finally:
            recovery_session.close()
        if statuses[position] is old:
            old.recovery_outcome = "unresolved"
            old.fresh_items = sum(1 for item in all_items.values() if item.source == source["name"])
            old.accepted_new = old.fresh_items
            old.retry_attempts += 1
            old.crawl_seconds = round(old.crawl_seconds + time.monotonic() - started, 3)

    return sorted(all_items.values(), key=lambda item: item.published, reverse=True), statuses


def item_from_archive_dict(raw: dict) -> Item | None:
    try:
        published = parse_date(str(raw.get("published", "")))
        if not published or published < ARCHIVE_START:
            return None
        source = clean_text(str(raw.get("source", "")))
        title = clean_text(str(raw.get("title", "")))
        url = normalize_url(str(raw.get("url", "")), keep_query=True)
        if source == "Naturstyrelsen":
            url = NATUR_MOVES.get(url.rstrip("/"), url)
        if source == OIM_NAME and url.startswith(OEM_PREFIX):
            suffix = url[len(OEM_PREFIX):].rstrip("/")
            if suffix in OIM_MOVES:
                url = f"{OIM_NEWS}/2026/{OIM_MOVES[suffix]}"
                if suffix == "juni/mette-ejrnaes-fortsaetter-som-vismand":
                    published = datetime(2026, 6, 23, tzinfo=timezone.utc)
        if source == "Klimadatastyrelsen":
            url = migrated_kds_url(url)
        # Det gamle domæne sender nu artikeladresser til forsiden. De samme
        # arkivstier er verificeret på FUDM; bevar indhold og artikelidentitet.
        parsed_url = urlparse(url)
        if (
            source == "Ministeriet for Natur og Dyrevelfærd"
            and parsed_url.netloc == "www.mgtp.dk"
            and parsed_url.path.startswith("/nyheder/")
        ):
            url = urlunparse(("https", "www.mndv.dk", parsed_url.path, "", parsed_url.query, ""))
        if (
            source == "Forsknings-, Uddannelses- og Digitaliseringsministeriet"
            and normalize_host(parsed_url.netloc) == "ufm.dk"
            and re.match(r"^/aktuelt/(?:nyheder|pressemeddelelser)/\d{4}/", parsed_url.path)
        ):
            url = urlunparse(("https", "fudm.dk", parsed_url.path, "", parsed_url.query, ""))
        if (
            source == "Sundheds- og Kirkeministeriet"
            and normalize_host(parsed_url.netloc) == "ism.dk"
            and parsed_url.path.startswith("/nyheder/")
        ):
            url = urlunparse(("https", "www.skim.dk", parsed_url.path, "", parsed_url.query, ""))
        if (
            source == "Fødevarestyrelsen"
            and normalize_host(parsed_url.netloc) == "foedevarestyrelsen.dk"
            and parsed_url.path.startswith(("/nyheder/pressemeddelelser/", "/nyheder/webnyheder/"))
        ):
            url = urlunparse(("https", "www.foedevarestyrelsen.dk", parsed_url.path, "", parsed_url.query, ""))
        description = clean_text(str(raw.get("description", "")))[:900]
        if not source or is_generic_title(title) or not url:
            return None
        first_seen = parse_iso_datetime(raw.get("first_seen_at")) or published
        article_id = clean_text(str(raw.get("article_id", "")))
        return with_item_identity(
            Item(source, title, url, published, description, article_id, first_seen),
            first_seen_at=first_seen,
            article_id=article_id,
        )
    except Exception:
        return None


def load_archive(path: Path, allowed_sources: set[str]) -> tuple[list[Item], int]:
    if not path.exists():
        return [], 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Advarsel: kunne ikke læse {path}: {exc}", file=sys.stderr)
        return [], 0
    schema_version = int(raw.get("schema_version", 0) or 0) if isinstance(raw, dict) else 0
    rows = raw.get("items", []) if isinstance(raw, dict) else raw
    result: dict[str, Item] = {}
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = item_from_archive_dict(row)
            if not item or item.source not in allowed_sources:
                continue
            key = canonical_url(item.url)
            result[key] = better_item(result.get(key), item)
    return sorted(result.values(), key=lambda item: item.published, reverse=True), schema_version

def prepare_refresh_merge(
    existing: list[Item],
    fresh: list[Item],
    statuses: list[SourceStatus],
    refresh_sources: set[str],
) -> tuple[list[Item], list[Item]]:
    """Udskift kun en schema-genopbygning, hvis den nye crawl ser plausibel ud."""
    if not refresh_sources:
        return existing, fresh
    status_lookup = {status.name: status for status in statuses}
    fresh_by_source: dict[str, list[Item]] = {}
    existing_by_source: dict[str, list[Item]] = {}
    for item in fresh:
        fresh_by_source.setdefault(item.source, []).append(item)
    for item in existing:
        existing_by_source.setdefault(item.source, []).append(item)

    keep_existing = [item for item in existing if item.source not in refresh_sources]
    accepted_fresh = [item for item in fresh if item.source not in refresh_sources]
    for name in sorted(refresh_sources):
        old_rows = existing_by_source.get(name, [])
        new_rows = fresh_by_source.get(name, [])
        status = status_lookup.get(name)
        crawl_ok = bool(status and source_crawl_ok(status))
        suspicious_drop = (
            len(old_rows) >= IMPOSSIBLE_CHANGE_MIN_BASELINE
            and len(new_rows) < max(2, int(len(old_rows) * IMPOSSIBLE_CHANGE_RATIO))
        )
        if not crawl_ok or suspicious_drop:
            keep_existing.extend(old_rows)
            accepted_fresh.extend(new_rows)
            if status:
                status.self_test = "warn" if crawl_ok else "fail"
                note = (
                    f"Schema-genopbygning blev ikke anvendt: {len(old_rows)} gamle mod {len(new_rows)} nye poster. "
                    "Senest gode arkiv er bevaret."
                )
                if status.self_test_notes is not None and note not in status.self_test_notes:
                    status.self_test_notes.append(note)
        else:
            accepted_fresh.extend(new_rows)
    return keep_existing, accepted_fresh


def merge_archive(existing: Iterable[Item], fresh: Iterable[Item]) -> list[Item]:
    """Flet uden at goere artikelidentiteten afhaengig af URL'en.

    URL er stadig foerste og sikreste match. Hvis et officielt domaene eller en
    artikelsti aendres, kan samme kilde/dato og en meget ens titel genbruge det
    eksisterende permanente article_id og first_seen_at.
    """
    merged: dict[str, Item] = {}
    id_to_key: dict[str, str] = {}
    source_day_keys: dict[tuple[str, str], list[str]] = {}

    def resolve_collision(item: Item) -> Item:
        # Behold den første posts ID. Samme rubrik og dato kan dække to møder.
        key = id_to_key.get(item.article_id)
        if key is not None:
            previous = ritzau_release_id(merged[key].url)
            current = ritzau_release_id(item.url)
            if previous and current and previous != current:
                basis = f"{item.article_id}|ritzau|{current}"
                return replace(item, article_id="a6-" + hashlib.sha256(basis.encode()).hexdigest()[:32])
        return item

    def add(item: Item, *, prefer_existing_identity: Item | None = None) -> None:
        if item.published < ARCHIVE_START:
            return
        item = with_item_identity(
            item,
            article_id=(prefer_existing_identity.article_id if prefer_existing_identity else item.article_id),
            first_seen_at=(prefer_existing_identity.first_seen_at if prefer_existing_identity else item.first_seen_at),
        )
        item = resolve_collision(item)
        existing_id_key = id_to_key.get(item.article_id)
        if existing_id_key and existing_id_key in merged:
            merged[existing_id_key] = better_item(merged[existing_id_key], item)
            return
        key = canonical_url(item.url) or item.article_id
        if key in merged:
            merged[key] = better_item(merged[key], item)
        else:
            merged[key] = item
        id_to_key[merged[key].article_id] = key
        day_key = (merged[key].source, merged[key].published.date().isoformat())
        if key not in source_day_keys.setdefault(day_key, []):
            source_day_keys[day_key].append(key)

    for item in existing:
        add(item)

    for raw in fresh:
        item = with_item_identity(raw, first_seen_at=raw.first_seen_at or datetime.now(timezone.utc))
        canonical = canonical_url(item.url)
        if canonical and canonical in merged:
            merged[canonical] = better_item(merged[canonical], item)
            continue
        item = resolve_collision(item)
        existing_key = id_to_key.get(item.article_id)
        if existing_key and existing_key in merged:
            merged[existing_key] = better_item(merged[existing_key], item)
            continue

        # URL-uafhaengigt fallbackmatch. Kontroller samme dag samt dagen foer/efter.
        candidate_keys: list[str] = []
        for offset in (-1, 0, 1):
            day = (item.published + timedelta(days=offset)).date().isoformat()
            candidate_keys.extend(source_day_keys.get((item.source, day), []))
        matched_key = next((key for key in candidate_keys if same_source_article_identity(merged[key], item)), None)
        if matched_key:
            old = merged[matched_key]
            merged[matched_key] = better_item(old, with_item_identity(item, article_id=old.article_id, first_seen_at=old.first_seen_at))
            continue
        add(item)

    return sorted(merged.values(), key=lambda item: item.published, reverse=True)


def archive_signature(items: Iterable[Item]) -> tuple[tuple[str, str, str, str, str, str, str], ...]:
    return tuple(
        sorted(
            (
                item.source,
                item.title,
                canonical_url(item.url),
                item.published.isoformat(),
                item.description,
                item.article_id,
                (item.first_seen_at or item.published).isoformat(),
            )
            for item in items
        )
    )


def repair_archive_text(items: list[Item], path: Path) -> list[Item]:
    """Ret kun den dokumenterede version af et felt; gemte ID'er og datoer følger med."""
    if not path.is_file():
        return items
    repairs = json.loads(path.read_text(encoding="utf-8"))
    result = []
    for item in items:
        fields = repairs.get(canonical_url(item.url), {})
        changes = {}
        for field in ("title", "description"):
            if field in fields:
                checksum, corrected = fields[field]
                if hashlib.sha256(getattr(item, field).encode("utf-8")).hexdigest() == checksum:
                    changes[field] = corrected
        result.append(replace(item, **changes) if changes else item)
    return result


def save_archive(path: Path, items: list[Item]) -> None:
    payload = {
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "archive_start": ARCHIVE_START.date().isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "items": [
            {
                "source": item.source,
                "title": item.title,
                "url": item.url,
                "published": item.published.isoformat(),
                "description": item.description,
                "article_id": item.article_id or make_article_id(item.source, item.title, item.published),
                "first_seen_at": (item.first_seen_at or item.published).astimezone(timezone.utc).isoformat(),
            }
            for item in items
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)



@dataclass(frozen=True)
class DisplayEntry:
    primary: Item
    also: tuple[Item, ...] = ()


def active_archive_years(now: datetime | None = None) -> list[int]:
    """År, som crawleren må besøge; kommende år aktiveres først, når de begynder."""
    current_year = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Europe/Copenhagen")).year
    return list(range(ARCHIVE_START.year, max(ARCHIVE_START.year, current_year) + 1))


def expand_source_archive_years(source: dict, now: datetime | None = None) -> dict:
    """Gør 2026-baserede kilder årsrullende uden at kontakte eller vise fremtidige år."""
    years = active_archive_years(now)
    if years == [ARCHIVE_START.year]:
        return source
    result = dict(source)
    base_year = str(ARCHIVE_START.year)
    for field in ("start_urls", "historical_start_urls", "article_prefixes"):
        values = result.get(field)
        if not isinstance(values, list):
            continue
        expanded: list[str] = []
        for year in reversed(years):
            for raw in values:
                value = str(raw)
                candidate = value.replace(base_year, str(year)) if base_year in value else value
                if candidate not in expanded:
                    expanded.append(candidate)
        result[field] = expanded
    for field in ("article_url_regex", "article_exclude_regex"):
        value = clean_text(str(result.get(field, "")))
        if value and base_year in value:
            year_pattern = "(?:" + "|".join(str(year) for year in years) + ")"
            result[field] = value.replace(base_year, year_pattern)
    return result


def duplicate_title_key(title: str) -> str:
    value = unicodedata.normalize("NFKC", clean_text(title)).casefold()
    value = re.sub(r"^(?:pressemeddelelse|nyhed|aktuelt)\s*[:\-–—]\s*", "", value)
    value = re.sub(r"[^0-9a-zæøå]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def duplicate_match(a: Item, b: Item) -> bool:
    """Konservativ dubletkontrol på tværs af officielle kilder."""
    if a.source == b.source:
        return False
    if abs((a.published - b.published).total_seconds()) > 2 * 86400:
        return False
    left, right = duplicate_title_key(a.title), duplicate_title_key(b.title)
    if not left or not right:
        return False
    if left == right and min(len(left), len(right)) >= 18:
        return True
    if min(len(left), len(right)) < 32:
        return False
    matcher = difflib.SequenceMatcher(None, left, right)
    # Regeringen.dk genpublicerer ofte ministeriestof med minimale rubrikændringer.
    threshold = 0.94 if "Regeringen.dk" in {a.source, b.source} else 0.975
    if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold or matcher.ratio() < threshold:
        return False
    # Ved dubletter mellem to ministerier kræves ekstra tekstlig støtte, hvis
    # beskrivelser findes, for at undgå at samle to enslydende men forskellige sager.
    if "Regeringen.dk" not in {a.source, b.source} and a.description and b.description:
        left_desc = duplicate_title_key(a.description[:240])
        right_desc = duplicate_title_key(b.description[:240])
        if left_desc and right_desc and difflib.SequenceMatcher(None, left_desc, right_desc).ratio() < 0.72:
            return False
    return True


DK = ZoneInfo("Europe/Copenhagen")


def display_order(entry):
    """Lad aldrig sen opdagelse flytte en artikel til en anden udgivelsesdato."""
    item = entry.primary
    published = item.published.astimezone(timezone.utc)
    day = published.astimezone(DK).date()
    if not any((published.hour, published.minute, published.second, published.microsecond)) and item.first_seen_at:
        seen = item.first_seen_at.astimezone(DK)
        if seen.date() == day:
            return day, seen.timestamp()
    return day, published.timestamp()


def deduplicate_for_display(items: Iterable[Item]) -> list[DisplayEntry]:
    entries: list[DisplayEntry] = []
    first = 0
    for item in sorted(items, key=lambda row: row.published, reverse=True):
        # Senere kandidater bliver kun ældre. Overhold samme to-døgnsgrænse.
        while first < len(entries) and (entries[first].primary.published - item.published).total_seconds() > 172800:
            first += 1
        best_index = None
        best_score = -1.0
        item_key = duplicate_title_key(item.title)
        for index in range(first, len(entries)):
            entry = entries[index]
            if not duplicate_match(item, entry.primary):
                continue
            score = difflib.SequenceMatcher(None, item_key, duplicate_title_key(entry.primary.title)).ratio()
            score -= min(abs((item.published - entry.primary.published).total_seconds()) / 86400, 2) * 0.01
            if score > best_score:
                best_score, best_index = score, index
        if best_index is None:
            entries.append(DisplayEntry(item))
            continue
        current = entries[best_index]
        # Hvis Regeringen.dk blev fundet først, foretrækkes ministeriets egen artikel som hovedlink.
        if current.primary.source == "Regeringen.dk" and item.source != "Regeringen.dk":
            entries[best_index] = DisplayEntry(item, (current.primary, *current.also))
        else:
            extras = current.also if any(extra.article_id == item.article_id for extra in current.also) else current.also + (item,)
            entries[best_index] = DisplayEntry(current.primary, extras)

    return sorted(entries, key=display_order, reverse=True)


def infer_article_type(item: Item, source: dict | None = None) -> str:
    path = urlparse(item.url).path.casefold()
    title = item.title.casefold()
    if "pressemeddelelse" in path or "pressemeddelelser" in path or title.startswith("pressemeddelelse"):
        return "Pressemeddelelse"
    if re.search(r"/(?:tale|taler)/", path) or title.startswith("tale:"):
        return "Tale"
    if "debatindlaeg" in path or "debatindlæg" in title:
        return "Debatindlæg"
    if "rapport" in path or title.startswith("rapport:"):
        return "Rapport"
    default_type = clean_text(str((source or {}).get("default_article_type", "")))
    if default_type:
        return default_type
    if "/nyhed" in path or "/aktuelt/" in path or item.source == "Regeringen.dk":
        return "Nyhed"
    return ""


CONTENT_STOPWORDS = {
    "alle", "andre", "bliver", "blev", "bruge", "danske", "den", "der", "det",
    "dette", "efter", "eller", "fra", "faar", "for", "fordi", "har", "hos", "ikke",
    "kan", "med", "mere", "mod", "nye", "nyt", "ogsaa", "om", "over", "paa", "skal",
    "som", "til", "under", "ved", "vil", "vores", "være", "var", "samt",
}


def significant_content_tokens(value: str, source_name: str = "") -> set[str]:
    """Centrale ord til et konservativt internt sammenhængstjek."""
    def latinize(text: str) -> str:
        return text.casefold().replace("æ", "ae").replace("ø", "oe").replace("å", "aa")

    normalized = unicodedata.normalize("NFKD", latinize(clean_text(value)))
    ascii_value = "".join(char for char in normalized if not unicodedata.combining(char))
    source_tokens = {
        token for token in re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", latinize(source_name)))
        if len(token) >= 4
    }
    return {
        token for token in re.findall(r"[a-z0-9]+", ascii_value)
        if len(token) >= 4 and token not in CONTENT_STOPWORDS and token not in source_tokens
    }


def article_content_consistency_flags(item: Item) -> list[str]:
    """Find tydelige rubrik-/manchet-/link-brud uden at afvise artiklen.

    Resultatet bruges kun i den interne diagnostik. Kontrollen er bevidst
    forsigtig, fordi en god manchet ikke altid gentager rubrikkens ord.
    """
    title_tokens = significant_content_tokens(item.title, item.source)
    slug = urlparse(item.url).path.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
    slug_tokens = significant_content_tokens(slug, item.source)
    flags: list[str] = []
    title_slug_overlap = title_tokens & slug_tokens
    if (
        len(title_tokens) >= 2
        and len(slug_tokens) >= 3
        and not title_slug_overlap
        and not re.fullmatch(r"\d+", slug.replace(" ", ""))
    ):
        flags.append("Rubrik og linksti deler ingen centrale ord.")
    return flags


def source_content_consistency_warnings(items: list[Item]) -> list[tuple[Item, list[str]]]:
    """Find især forskudte listekort, hvor en manchet tilhører en anden rubrik."""
    title_tokens = [significant_content_tokens(item.title, item.source) for item in items]
    slug_tokens = [
        significant_content_tokens(
            urlparse(item.url).path.rstrip("/").rsplit("/", 1)[-1].replace("-", " "),
            item.source,
        )
        for item in items
    ]
    result: list[tuple[Item, list[str]]] = []
    for index, item in enumerate(items):
        flags: list[str] = []
        description_tokens = significant_content_tokens(item.description, item.source)
        own_overlap = len(title_tokens[index] & description_tokens)
        best_other_overlap = max(
            (
                len(other_tokens & description_tokens)
                for other_index, other_tokens in enumerate(title_tokens)
                if other_index != index
            ),
            default=0,
        )
        if (
            len(description_tokens) >= 5
            and len(title_tokens[index] & slug_tokens[index]) >= 2
            and own_overlap == 0
            and best_other_overlap >= 4
        ):
            flags.append("Manchetten matcher en anden rubrik i samme kilde bedre.")
        own_link_overlap = len(title_tokens[index] & slug_tokens[index])
        best_other_link_overlap = max(
            (
                len(title_tokens[index] & other_slug_tokens)
                for other_index, other_slug_tokens in enumerate(slug_tokens)
                if other_index != index
            ),
            default=0,
        )
        if (
            len(title_tokens[index]) >= 3
            and best_other_link_overlap >= 3
            and best_other_link_overlap >= own_link_overlap + 2
        ):
            flags.append("Rubrikken matcher en anden linksti i samme kilde bedre.")
        if flags:
            result.append((item, flags))
    return result


def annotate_silence_warnings(statuses: list[SourceStatus], items: list[Item]) -> None:
    """Markér kilder, der er usædvanligt stille i forhold til deres egen rytme.

    Advarslen er bevidst konservativ: kilden skal have publiceret på mindst seks
    forskellige dage inden for de seneste 90 dage, og medianen mellem
    publiceringsdagene skal være højst syv dage. Tærsklen er mindst 10 dage og
    cirka tre gange den normale median, så almindeligt lavfrekvente kilder ikke
    fejlagtigt markeres som defekte.
    """
    now = datetime.now(timezone.utc)
    today = now.date()
    by_source: dict[str, list[Item]] = {}
    for item in items:
        by_source.setdefault(item.source, []).append(item)

    for status in statuses:
        source_items = by_source.get(status.name, [])
        if status.retired_from:
            continue
        if not source_items:
            continue
        latest = max(source_items, key=lambda item: item.published)
        status.last_published_at = latest.published.astimezone(timezone.utc).isoformat()
        status.days_since_last_publication = max(0, (today - latest.published.date()).days)

        recent_items = [
            item for item in source_items
            if 0 <= (today - item.published.date()).days <= 90
        ]
        status.expected_articles_30_days = round(len(recent_items) / 3, 1)
        publication_days = sorted({item.published.date() for item in recent_items})
        if len(publication_days) < 6:
            continue
        gaps = [
            (publication_days[index] - publication_days[index - 1]).days
            for index in range(1, len(publication_days))
            if (publication_days[index] - publication_days[index - 1]).days > 0
        ]
        if len(gaps) < 5:
            continue
        typical_gap = float(median(gaps))
        status.median_publication_gap_days = round(typical_gap, 1)
        if typical_gap > 7:
            continue
        threshold = max(10, min(30, int(round(typical_gap * 3))))
        status.silence_threshold_days = threshold
        status.silence_warning = bool(
            status.days_since_last_publication is not None
            and status.days_since_last_publication >= threshold
        )
        if status.silence_warning:
            status.quality_flags.append(
                f"Ingen artikel i {status.days_since_last_publication} dage; normal tærskel er {threshold} dage."
            )


def source_crawl_ok(status: SourceStatus) -> bool:
    return bool((status.methods or []) or status.listing_pages > 0 or status.sitemap_files > 0)


def source_health_ok(status: SourceStatus) -> bool:
    # "OK" er en teknisk kildestatus: kunne crawleren hente/aflæse kilden?
    # Publiceringsfrekvens må ikke gøre en ellers fungerende kilde "ikke OK".
    return source_crawl_ok(status)


def load_source_state(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": 1, "sources": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("sources", {}), dict):
            return raw
    except Exception as exc:
        print(f"Advarsel: kunne ikke læse {path}: {exc}", file=sys.stderr)
    return {"schema_version": 1, "sources": {}}


def update_source_state(previous_payload: dict, statuses: list[SourceStatus]) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    old_sources = previous_payload.get("sources", {}) if isinstance(previous_payload, dict) else {}
    rows: dict[str, dict] = {}
    for status in statuses:
        old = old_sources.get(status.name, {}) if isinstance(old_sources, dict) else {}
        if status.retired_from:
            rows[status.name] = {**old, "retired_from": status.retired_from}
            continue
        ok = source_crawl_ok(status)
        consecutive = 0 if ok else int(old.get("consecutive_failures", 0) or 0) + 1
        row = dict(old) if isinstance(old, dict) else {}
        row.update({
            "consecutive_failures": consecutive,
            "issue_since": status.issue_since,
            "issue_slots": status.issue_slots,
            "issue_slot": os.getenv("MINISTERIENYT_SLOT", "") if status.issue_since else "",
            "last_attempt_at": now,
            "last_self_test": status.self_test,
            "last_candidate_count": status.article_candidates,
            "last_fresh_items": status.fresh_items,
            "last_methods": list(dict.fromkeys(status.methods or [])),
            "last_errors": list(status.errors or []),
        })
        if status.excluded_genres is not None:
            row["excluded_genres"] = status.excluded_genres[-256:]
            row["incomplete_scan"] = bool(status.errors)
        if status.recovery_outcome:
            row["last_recovery_at"] = now
            row["last_recovery_outcome"] = status.recovery_outcome
            row["recovered_runs"] = int(old.get("recovered_runs", 0) or 0) + int(status.recovery_outcome == "recovered")
        if (
            not status.fast_mode
            and not status.pagination_limited
            and not status.historical_pages_skipped
            and not status.sitemap_skipped_by_cache
            and status.self_test not in {"warn", "fail"}
        ):
            row["last_full_candidate_count"] = status.article_candidates
            previous_expected_raw = old.get("expected_candidate_count", 0)
            try:
                previous_expected = float(previous_expected_raw or 0)
            except (TypeError, ValueError):
                previous_expected = 0.0
            current_candidates = max(0, int(status.article_candidates or 0))
            if current_candidates > 0:
                row["expected_candidate_count"] = round(
                    current_candidates
                    if previous_expected <= 0
                    else previous_expected * 0.8 + current_candidates * 0.2,
                    1,
                )
        if ok:
            row["last_success_at"] = now
        if status.historical_scan_performed and ok:
            row["last_historical_scan_at"] = now
        if status.sitemap_scan_performed and ok:
            row["last_sitemap_scan_at"] = now
        rows[status.name] = row
    return {
        "schema_version": 1,
        "updated_at": now,
        "note": "Vedvarende driftsstatus til retry, cache og fejlalarmer. Publiceres ikke på GitHub Pages.",
        "sources": rows,
    }


def alerts_payload(state_payload: dict, statuses: list[SourceStatus]) -> dict:
    threshold = cfg_int("alert_after_failures", DEFAULT_ALERT_AFTER_FAILURES, 2, 12)
    state_sources = state_payload.get("sources", {}) if isinstance(state_payload, dict) else {}
    alerts: list[dict] = []
    status_lookup = {status.name: status for status in statuses}
    for name, row in state_sources.items():
        if row.get("retired_from"):
            continue
        failures = int((row or {}).get("consecutive_failures", 0) or 0)
        if failures < threshold:
            continue
        status = status_lookup.get(name)
        alerts.append({
            "source": name,
            "severity": "error",
            "consecutive_failures": failures,
            "message": f"Kilden har fejlet teknisk i {failures} kørsel(er) i træk.",
            "errors": list((status.errors if status else []) or (row or {}).get("last_errors", []))[:5],
        })
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "threshold": threshold,
        "active_alerts": len(alerts),
        "alerts": alerts,
    }


def source_audit_payload(sources: list[dict], statuses: list[SourceStatus], *, full_audit: bool) -> dict:
    status_lookup = {status.name: status for status in statuses}
    rows = []
    for source in sources:
        status = status_lookup.get(source["name"])
        rows.append({
            "source": source["name"],
            "home_url": source.get("home_url", ""),
            "active_start_urls": source.get("start_urls", []),
            "historical_start_urls": source.get("historical_start_urls", []),
            "rss_urls": source.get("rss_urls", []),
            "technical_ok": bool(status and source_crawl_ok(status)),
            "self_test": status.self_test if status else "missing",
            "methods": list(dict.fromkeys((status.methods or []) if status else [])),
            "redirects": list((status.redirects or []) if status else []),
            "unexpected_redirects": list((status.unexpected_redirects or []) if status else []),
            "errors": list((status.errors or []) if status else []),
        })
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "full_audit": full_audit,
        "source_count": len(rows),
        "technical_ok": sum(1 for row in rows if row["technical_ok"]),
        "sources": rows,
    }


def build_diagnostics_html(diagnostics: dict, alerts: dict, audit: dict) -> str:
    def e(value: object) -> str:
        return html.escape(str(value or ""))
    source_rows = []
    for row in diagnostics.get("sources", []):
        notes = list(row.get("self_test_notes", []) or [])
        notes.extend(row.get("quality_flags", []) or [])
        notes = " · ".join(dict.fromkeys(notes))
        expected = row.get("expected_articles_30_days")
        expected_text = "–" if expected is None else str(expected)
        rejection_rate = round(float(row.get("rejection_rate", 0) or 0) * 100)
        review_class = ' class="review"' if row.get("review_recommended") else ""
        source_rows.append(
            f"<tr{review_class}>"
            f"<td>{e(row.get('source'))}</td>"
            f"<td><strong>{e(row.get('quality_score'))}</strong></td>"
            f"<td>{e(row.get('self_test'))}</td>"
            f"<td>{e(row.get('article_candidates'))}</td>"
            f"<td>{e(expected_text)}</td>"
            f"<td>{e(row.get('known_candidates_skipped'))}</td>"
            f"<td>{e(row.get('fresh_items'))}</td>"
            f"<td>{e(row.get('rejected_during_current_crawl'))} ({e(rejection_rate)} %)</td>"
            f"<td>{e(row.get('content_consistency_warnings'))}</td>"
            f"<td>{e(row.get('crawl_seconds'))}</td>"
            f"<td>{e(notes)}</td>"
            "</tr>"
        )
    alert_html = "<p>Ingen aktive driftsalarmer.</p>"
    if alerts.get("alerts"):
        alert_html = "<ul>" + "".join(
            f"<li><strong>{e(row.get('source'))}</strong>: {e(row.get('message'))}</li>"
            for row in alerts["alerts"]
        ) + "</ul>"
    return f'''<!doctype html><html lang="da"><head><meta charset="utf-8"><meta name="robots" content="noindex,nofollow,noarchive"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Ministerienyt diagnostik</title><style>body{{font:14px/1.45 system-ui,sans-serif;margin:28px;color:#18222c}}h1,h2{{margin:.4em 0}}.meta{{color:#5d6974}}.table-wrap{{overflow:auto}}table{{border-collapse:collapse;width:100%;margin-top:12px}}th,td{{border:1px solid #dce2e7;padding:7px 8px;text-align:left;vertical-align:top}}th{{background:#f1f3f5}}tr.review{{background:#fff7e6}}code{{background:#f1f3f5;padding:1px 4px}}</style></head><body><h1>Ministerienyt – intern kvalitetsrapport</h1><p class="meta">Genereret {e(diagnostics.get('generated_at'))}. Denne fil ligger kun i repositoryet og publiceres ikke som en del af GitHub Pages.</p><p>Arkiv: <strong>{e(diagnostics.get('archive_items'))}</strong> · viste historier: <strong>{e(diagnostics.get('display_items_after_deduplication'))}</strong> · kilder OK: <strong>{e(diagnostics.get('healthy_sources'))}/{e(diagnostics.get('source_count'))}</strong> · anbefalet kontrol: <strong>{e(diagnostics.get('sources_recommended_for_review'))}</strong> · kørsel: <strong>{e(diagnostics.get('runtime_seconds'))} sek.</strong></p><h2>Driftsalarmer</h2>{alert_html}<h2>Kildekvalitet</h2><p class="meta">Kvalitetsscoren er en intern prioriteringshjælp. Den påvirker ikke artiklerne eller den offentlige kildestatus.</p><div class="table-wrap"><table><thead><tr><th>Kilde</th><th>Score</th><th>Selvtest</th><th>Kandidater</th><th>Forv. artikler/30 dage</th><th>Kendte sprunget over</th><th>Nye/opdaterede</th><th>Afvist</th><th>Sammenhængstjek</th><th>Sek.</th><th>Noter</th></tr></thead><tbody>{''.join(source_rows)}</tbody></table></div><h2>Kildeaudit</h2><p>Seneste audit: <code>{e(audit.get('generated_at'))}</code> · fuld audit: <strong>{'ja' if audit.get('full_audit') else 'nej'}</strong>.</p></body></html>'''


def archive_notice(item, lookup):
    if item.source == OIM_NAME and item.url.startswith(OEM_PREFIX):
        return {"notice": "Arkivpost: Originalen er ikke tilgængelig på ministeriets nye hjemmeside.",
                "replacement": OIM_NEWS, "replacement_label": "Ministeriets nyhedsarkiv"}
    source = lookup.get(item.source, {})
    if source.get("archive_notice") and source_is_retired(source):
        return {"notice": source["archive_notice"], "replacement": source["retirement_notice"]}
    return {}


FEED_TOPICS = ("Arbejdsmiljø", "Beskæftigelse", "Bolig", "Digitalisering", "Energi",
               "EU", "Forsvar", "Klima", "Kultur", "Landbrug", "Miljø", "Skat", "Sundhed",
               "Transport", "Uddannelse", "Ukraine", "Økonomi")


def write_reader_assets(folder, entries, lookup, shards, url, config, stamp):
    """Stabile adresser til RSS-læsere. Ingen brugerprofiler på serveren."""
    url = normalize_url(url, keep_query=False).rstrip("/") + "/"
    dest = folder / "feeds"
    dest.mkdir(exist_ok=True, parents=True)
    by_source = {s.get("_filter_name", name): [] for name, s in lookup.items()}
    by_topic = {name: [] for name in FEED_TOPICS}
    patterns = {name: re.compile(r"\b" + name + (r"\b" if name == "EU" else ""), re.I) for name in FEED_TOPICS}
    recent = []
    for entry in sorted(entries, key=display_order, reverse=True):
        item = entry.primary
        if len(recent) < 80:
            payload = display_entry_payload(entry, lookup)
            recent.append({key: payload[key] for key in ("id", "sources", "title", "search", "first_seen", "published")})
        handled = set()
        for other in (item, *entry.also):
            group = lookup.get(other.source, {}).get("_filter_name", other.source)
            if group not in handled and not archive_notice(other, lookup):
                by_source.setdefault(group, []).append(DisplayEntry(other))
                handled.add(group)
        if not archive_notice(item, lookup):
            text = item.title + " " + (item.description or "")[:280]
            for name, pattern in patterns.items():
                if len(by_topic[name]) < 50 and pattern.search(text):
                    by_topic[name].append(entry)
    feeds = []
    aliases = {key.casefold(): row["_filter_name"].casefold() for key, row in lookup.items()
               if row.get("_filter_name") and key != row["_filter_name"]}
    for kind, groups in [("Kilde", by_source), ("Emne", by_topic)]:
        for name, rows in sorted(groups.items()):
            # Gamle abonnenter skal fortsat kunne bruge den oprindelige adresse.
            identity = hashlib.sha256((kind + ":" + name.casefold()).encode()).hexdigest()[:16]
            path = "feeds/" + identity + ".xml"
            cfg = dict(config, rss_title=config.get("site_name","Ministerienyt") + " · " + name,
                       rss_description="Seneste 50 artikler · " + kind + ": " + name)
            selected = rows[:50]
            changed = max((x.primary.first_seen_at or x.primary.published for x in selected), default=ARCHIVE_START)
            (folder/path).write_bytes(build_rss(selected, url, url+path, lookup, cfg, updated_at=changed))
            feeds.append({"name": name, "kind": kind, "path": path})
            if kind == "Kilde":
                for old, current in aliases.items():
                    if name.casefold() == current:
                        old_id = hashlib.sha256(("Kilde:" + old).encode()).hexdigest()[:16]
                        (dest / (old_id+".xml")).write_bytes((folder/path).read_bytes())
    for name, obj in (("reader", {"shards": shards, "feeds": feeds, "aliases": aliases}),
                      ("recent", {"updated": stamp.isoformat(), "items": recent})):
        (folder/(name+".json")).write_text(json.dumps(obj, ensure_ascii=False, separators=(",",":")), encoding="utf-8")


def link_verdict(address, final, code, source):
    if code in (404, 410):
        return "missing"
    if not 200 <= code < 300:
        return "inconclusive"
    if canonical_url(address) == canonical_url(final):
        return "ok"
    roots = [source.get("home_url", ""), *source.get("start_urls", [])]
    if not urlparse(final).path.strip("/") or any(canonical_url(final) == canonical_url(x) for x in roots if x):
        return "redirect_to_front_or_listing"
    return "redirect"


def sample_links(sources, items, day, full=False):
    """Roterende stikprøver i baggrundskørsler. Ændrer aldrig det offentlige arkiv."""
    available = {s["name"]: [] for s in sources if not source_is_retired(s)}
    for item in items:
        if item.source in available and item.url.startswith("https://"):
            available[item.source].append(item)
    groups = sorted(name for name, rows in available.items() if rows)
    checks = []
    if not groups:
        return checks
    width = len(groups) if full else min(8, len(groups))
    lookup = {s["name"]:s for s in sources}
    with create_session(fast=True) as session:
        for k in range(width):
            pos = day.toordinal()*width+k
            name = groups[pos % len(groups)]
            rows = sorted(available[name], key=lambda x:x.published, reverse=True)
            index = pos // len(groups)
            item = rows[(index//2) % len(rows) if index % 2 else 0]
            check = dict(source=name, url=item.url, result="inconclusive")
            try:
                with session.get(item.url, timeout=(3, 5), stream=True) as response:
                    check.update(code=response.status_code, final=response.url,
                                 result=link_verdict(item.url, response.url, response.status_code, lookup[name]))
            except (requests.RequestException, ValueError):
                pass
            checks.append(check)
    return checks



def build_rss(
    entries: Iterable[DisplayEntry],
    site_url: str,
    feed_url: str,
    source_lookup: dict[str, dict],
    ui_config: dict | None = None,
    *,
    updated_at: datetime | None = None,
) -> bytes:
    ui_config = ui_config or {}
    site_name = clean_text(str(ui_config.get("site_name", "Ministerienyt"))) or "Ministerienyt"
    rss_title = clean_text(str(ui_config.get("rss_title", f"{site_name} – officielle nyheder")))
    rss_description = clean_text(str(ui_config.get(
        "rss_description",
        "Samlet arkiv med officielle nyheder og pressemeddelelser fra 1. januar 2026.",
    )))
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = rss_title
    ET.SubElement(channel, "link").text = site_url
    ET.SubElement(channel, "description").text = rss_description
    ET.SubElement(channel, "language").text = "da"
    ET.SubElement(channel, "lastBuildDate").text = email.utils.format_datetime(updated_at or datetime.now(timezone.utc))
    ET.SubElement(channel, "generator").text = f"{site_name} {APP_VERSION}"
    if feed_url:
        atom = "http://www.w3.org/2005/Atom"
        ET.register_namespace("atom", atom)
        ET.SubElement(channel, f"{{{atom}}}link", {"href": feed_url, "rel": "self", "type": "application/rss+xml"})

    for entry in entries:
        item = entry.primary
        source_name = presented_source_name(item, source_lookup)
        node = ET.SubElement(channel, "item")
        ET.SubElement(node, "title").text = f"{source_name}: {item.title}"
        notice = archive_notice(item, source_lookup)
        ET.SubElement(node, "link").text = notice["replacement"] if notice.get("replacement_label") else item.url
        guid = ET.SubElement(node, "guid", {"isPermaLink": "false"})
        guid.text = hashlib.sha256(canonical_url(item.url).encode("utf-8")).hexdigest()
        ET.SubElement(node, "pubDate").text = email.utils.format_datetime(item.published)
        ET.SubElement(node, "category").text = source_name
        article_type = infer_article_type(item, source_lookup.get(item.source))
        if article_type:
            ET.SubElement(node, "category").text = article_type
        # RSS-kilde kræver selve originalfeedets URL. Kilden står allerede
        # i titel og kategori; det offentlige artikellink hører kun til i link.
        description = item.description
        if notice:
            description = notice["notice"] + " " + description
        if entry.also:
            extras = ", ".join(presented_source_name(other, source_lookup) for other in entry.also)
            description = clean_text((description + " " if description else "") + f"Også publiceret på {extras}.")
        if description:
            ET.SubElement(node, "description").text = description

    ET.indent(rss, space="  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def fmt_date_da(dt: datetime) -> str:
    dt = dt.astimezone(ZoneInfo("Europe/Copenhagen"))
    return f"{dt.day}. {MONTH_NAMES[dt.month]} {dt.year}"


def fmt_datetime_da(dt: datetime) -> str:
    try:
        local = dt.astimezone(ZoneInfo("Europe/Copenhagen"))
    except Exception:
        local = dt.astimezone(timezone.utc)
    return f"{local.day}. {MONTH_NAMES[local.month]} {local.year} kl. {local:%H:%M}"


def esc(value: str) -> str:
    return html.escape(value or "", quote=True)


def source_presentation(
    sources: list[dict], statuses: list[SourceStatus], ui_config: dict,
    now: datetime | None = None,
) -> tuple[list[dict], list[SourceStatus], dict[str, dict], dict[str, str]]:
    """Saml myndigheder fra ikrafttrædelsesdagen uden at ændre crawl/arkiv/cache.

    Gamle kildeidentiteter forbliver stabile; kun den offentlige kildeliste og
    filtreringen samles. Historiske kort beholder deres oprindelige afsender.
    """
    today = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("Europe/Copenhagen")).date()
    lookup = {source["name"]: dict(source) for source in sources}
    status_lookup = {status.name: status for status in statuses}
    display_sources = list(lookup.values())
    display_statuses = list(statuses)
    aliases: dict[str, str] = {}
    for transition in ui_config.get("authority_transitions", []):
        effective = datetime.fromisoformat(transition["effective_from"]).date()
        if today < datetime.fromisoformat(transition.get("group_from", transition["effective_from"])).date():
            continue
        members = transition["sources"]
        if members and not any(member in lookup for member in members):
            continue  # Visning med en afgrænset kildeliste.
        if not members or any(name not in lookup for name in members):
            raise ValueError("En myndighedssammenlægning refererer til en ukendt kilde.")
        name = transition["name"]
        group = dict(lookup[members[0]], name=name)
        group["home_url"] = transition.get("home_url", group.get("home_url", ""))
        for member in members:
            lookup[member]["_filter_name"] = name
            lookup[member]["_presentation_since"] = effective.isoformat()
            if member != name:
                aliases[member.casefold()] = name.casefold()
        lookup[name] = group
        display_sources = [source for source in display_sources if source["name"] not in members]
        display_sources.append(group)
        component_statuses = [status_lookup[member] for member in members if member in status_lookup]
        combined = SourceStatus(name, group["home_url"])
        active_members = [st for st in component_statuses if not st.retired_from]
        if len(active_members) == 1:
            combined.last_good = active_members[0].last_good
        for field in ("fresh_items", "archived_items", "listing_pages", "sitemap_files",
                      "article_candidates", "article_fetches", "known_candidates_skipped", "accepted_new"):
            setattr(combined, field, sum(getattr(status, field) for status in component_statuses))
        combined.methods = list(dict.fromkeys(method for status in component_statuses for method in status.methods or []))
        combined.public_warning = any(source_has_public_warning(status) for status in component_statuses)
        combined.self_test = "warn" if combined.public_warning else "pass"
        for status in component_statuses:
            if source_has_public_warning(status):
                combined.self_test_notes.extend(f"{status.name}: {note}" for note in status.self_test_notes or [])
                combined.errors.extend(f"{status.name}: {error}" for error in status.errors or [])
        if component_statuses and not any(source_crawl_ok(status) for status in component_statuses):
            combined.self_test = "fail"
        display_statuses = [status for status in display_statuses if status.name not in members]
        display_statuses.append(combined)
    return display_sources, display_statuses, lookup, aliases


def presented_source_name(item: Item, source_lookup: dict[str, dict]) -> str:
    source = source_lookup.get(item.source, {})
    since = source.get("_presentation_since")
    if since and item.published.astimezone(ZoneInfo("Europe/Copenhagen")).date().isoformat() >= since:
        return source.get("_filter_name", item.source)
    return item.source


def display_entry_payload(entry: DisplayEntry, source_lookup: dict[str, dict]) -> dict:
    """Kompakt, sikker kortmodel til både den første HTML og de opdelte årsarkiver."""
    item = entry.primary
    description = tidy_description_text(item.description, item.title)
    if len(description) > 280:
        description = description[:277].rstrip() + "..."
    article_id = item.article_id or make_article_id(item.source, item.title, item.published)
    first_seen = (item.first_seen_at or item.published).astimezone(timezone.utc).isoformat()
    article_type = infer_article_type(item, source_lookup.get(item.source))
    all_sources = [item.source, *(other.source for other in entry.also)]
    filter_sources = list(dict.fromkeys(source_lookup.get(name, {}).get("_filter_name", name) for name in all_sources))
    searchable_sources = list(dict.fromkeys([*all_sources, *filter_sources]))
    responsible_ministry = clean_text(str(source_lookup.get(item.source, {}).get("responsible_ministry", "")))
    notice = archive_notice(item, source_lookup)
    return {
        "id": article_id,
        "aliases": " ".join(browser_seen_alias_ids(item.url)),
        "published": item.published.isoformat(),
        "first_seen": first_seen,
        "day": item.published.astimezone(DK).date().isoformat(),
        "order": int(display_order(entry)[1]*1000),
        **notice,
        "sources": "|".join(source.casefold() for source in filter_sources),
        "search": " ".join([*searchable_sources, responsible_ministry, item.title, description, article_type]).casefold(),
        "source": presented_source_name(item, source_lookup),
        "type": article_type,
        "date": fmt_date_da(item.published),
        "title": item.title,
        "description": description,
        "url": notice["replacement"] if notice.get("replacement_label") else item.url,
        "also": [{"source": presented_source_name(other, source_lookup), "url": other.url} for other in entry.also],
    }


def render_display_card(payload: dict) -> str:
    type_html = f'<span class="type-badge">{esc(str(payload.get("type", "")))}</span>' if payload.get("type") else ""
    also = payload.get("also", []) if isinstance(payload.get("also"), list) else []
    also_html = ""
    if also:
        links = ", ".join(
            f'<a href="{esc(str(other.get("url", "")))}" target="_blank" rel="noopener noreferrer">{esc(str(other.get("source", "")))}</a>'
            for other in also if isinstance(other, dict)
        )
        also_html = f'<span class="also-published">Også publiceret på {links}</span>'
    description = clean_text(str(payload.get("description", "")))
    title = clean_text(str(payload.get("title", "")))
    url = clean_text(str(payload.get("url", "")))
    if payload.get("notice"):
        return f'''<article class="card" data-id="{esc(payload['id'])}" data-seen-aliases="{esc(payload['aliases'])}" data-published="{esc(payload['published'])}" data-first-seen="{esc(payload['first_seen'])}" data-sources="{esc(payload['sources'])}" data-search="{esc(payload['search'])}" data-original="{esc(url)}">
  <div class="meta"><span class="source-name">{esc(payload['source'])}</span>{type_html}<time datetime="{esc(payload['published'])}">{esc(payload['date'])}</time><span class="new-badge">Ny siden sidst</span></div>
  <h2>{esc(title)}</h2><p>{esc(description)}</p>
  <div class="card-footer"><div class="card-actions"><span class="historic">{esc(payload['notice'])}</span><a class="more" target="_blank" rel="noopener noreferrer" href="{esc(payload['replacement'])}">{esc(payload.get('replacement_label', 'Nyhedsarkiv hos Digital Sundhed Danmark'))}</a></div>{also_html}</div>
</article>'''
    return f'''<article class="card" data-id="{esc(str(payload.get('id', '')))}" data-seen-aliases="{esc(str(payload.get('aliases', '')))}" data-published="{esc(str(payload.get('published', '')))}" data-first-seen="{esc(str(payload.get('first_seen', '')))}" data-sources="{esc(str(payload.get('sources', '')))}" data-search="{esc(str(payload.get('search', '')))}">
  <div class="meta"><span class="source-name">{esc(str(payload.get('source', '')))}</span>{type_html}<time datetime="{esc(str(payload.get('published', '')))}">{esc(str(payload.get('date', '')))}</time><span class="new-badge">Ny siden sidst</span></div>
  <h2><a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(title)}</a></h2>
  {f'<p>{esc(description)}</p>' if description else ''}
  <div class="card-footer"><div class="card-actions"><a class="more" href="{esc(url)}" target="_blank" rel="noopener noreferrer">Læs hos kilden</a><button class="copy-link" type="button" data-copy-url="{esc(url)}" aria-label="Kopiér link til {esc(title)}">Kopiér link</button><button type="button" class="share-article" aria-haspopup="dialog" aria-label="Del artikel: {esc(title)}">Del</button></div>{also_html}</div>
</article>'''


def write_archive_shards(
    site_dir: Path,
    entries: list[DisplayEntry],
    source_lookup: dict[str, dict],
) -> list[dict]:
    """Skriv kompakte årsarkiver. Kun år med artikler bliver oprettet og annonceret."""
    archive_dir = site_dir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    grouped: dict[int, list[dict]] = {}
    for entry in sorted(entries, key=display_order, reverse=True):
        grouped.setdefault(entry.primary.published.astimezone(DK).year, []).append(display_entry_payload(entry, source_lookup))
    manifest: list[dict] = []
    for year in sorted(grouped, reverse=True):
        items = grouped[year]
        payload = {"version": APP_VERSION, "year": year, "count": len(items), "items": items}
        filename = f"{year}.json"
        (archive_dir / filename).write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        manifest.append({"year": year, "url": f"archive/{filename}", "count": len(items)})
    return manifest



def build_html(
    entries: list[DisplayEntry],
    feed_url: str,
    sources: list[dict],
    statuses: list[SourceStatus],
    *,
    site_url: str = "",
    noindex: bool = False,
    goatcounter_code: str = "",
    ui_config: dict | None = None,
    archive_shards: list[dict] | None = None,
    presentation_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> str:
    ui_config = ui_config or {}
    active_count = sum(not status.retired_from for status in statuses)
    failed_count = sum(not status.retired_from and not source_crawl_ok(status) for status in statuses)
    sources, statuses, source_lookup, source_aliases = source_presentation(sources, statuses, ui_config, presentation_at)
    site_name = clean_text(str(ui_config.get("site_name", "Ministerienyt"))) or "Ministerienyt"
    site_kind = clean_text(str(ui_config.get("site_kind", "ministries"))).casefold()
    agency_mode = site_kind == "agencies"
    page_heading = clean_text(str(ui_config.get(
        "page_heading",
        "Nyheder fra danske styrelser og myndigheder" if agency_mode else "Nyheder fra danske ministerier",
    )))
    favorites_label = clean_text(str(ui_config.get(
        "favorites_label", "Mine myndigheder" if agency_mode else "Mine ministerier"
    )))
    favorites_help = clean_text(str(ui_config.get(
        "favorites_help",
        "Vælg myndigheder nedenfor. Brug derefter knappen til kun at vise deres nyheder."
        if agency_mode else
        "Vælg ministerier nedenfor. Brug derefter knappen til kun at vise deres nyheder.",
    )))
    storage_namespace = re.sub(
        r"[^a-z0-9-]+", "-", str(ui_config.get("storage_namespace", site_name)).casefold()
    ).strip("-") or "ministerienyt"
    ministry_href = clean_text(str(ui_config.get("ministerienyt_href", "./"))) or "./"
    agency_href = clean_text(str(ui_config.get("styrelsesnyt_href", "styrelsesnyt/"))) or "styrelsesnyt/"
    dedup_explanation = clean_text(str(ui_config.get(
        "dedup_explanation",
        "Samme historie fra flere styrelser eller myndigheder samles i ét kort."
        if agency_mode else
        "Artikler med samme historie hos et ministerium og Regeringen.dk samles i ét kort.",
    )))
    page_size = max(5, min(100, int(ui_config.get("page_size", DEFAULT_PAGE_SIZE) or DEFAULT_PAGE_SIZE)))
    initial_html_cards = max(50, min(250, int(ui_config.get("initial_html_cards", DEFAULT_INITIAL_HTML_CARDS) or DEFAULT_INITIAL_HTML_CARDS)))
    late_discovery_grace_days = max(0, min(30, int(ui_config.get("late_discovery_grace_days", DEFAULT_LATE_DISCOVERY_GRACE_DAYS) or DEFAULT_LATE_DISCOVERY_GRACE_DAYS)))
    stalled_after_hours = max(1, min(24, int(ui_config.get("stalled_after_hours", DEFAULT_STALLED_AFTER_HOURS) or DEFAULT_STALLED_AFTER_HOURS)))
    footer_about = clean_text(str(ui_config.get("footer_about", f"{site_name} samler links til officielle kilder · Artikler åbner hos udgiveren.")))
    footer_about_mobile = clean_text(str(ui_config.get("footer_about_mobile", f"{site_name} · officielle kilder · artikler åbner hos udgiveren")))
    contact_name = "Jakob Flintegaard Rud"
    contact_email = "jakob@rud.net"
    ministries = sorted((source["name"] for source in sources), key=str.casefold)
    status_lookup = {status.name: status for status in statuses}
    raw_counts = Counter()
    content_types_by_source: dict[str, set[str]] = {}
    for entry in entries:
        primary_source = source_lookup.get(entry.primary.source, {}).get("_filter_name", entry.primary.source)
        raw_counts[primary_source] += 1
        primary_type = infer_article_type(entry.primary, source_lookup.get(entry.primary.source)) or "Nyhed"
        content_types_by_source.setdefault(primary_source, set()).add(primary_type)
        counted_sources = {primary_source}
        for extra in entry.also:
            extra_source = source_lookup.get(extra.source, {}).get("_filter_name", extra.source)
            if extra_source not in counted_sources:
                raw_counts[extra_source] += 1
                counted_sources.add(extra_source)
            extra_type = infer_article_type(extra, source_lookup.get(extra.source)) or "Nyhed"
            content_types_by_source.setdefault(extra_source, set()).add(extra_type)
    updated = updated_at or datetime.now(timezone.utc)
    broad = broad_failure(failed_count, active_count)
    # En reserve på samme netværksudfald hører under fællesbeskeden.
    partial_network = {
        row.name for row in statuses if broad and source_crawl_ok(row) and row.issue_since
        and not row.unexpected_redirects and row.errors
        and any("connecttimeout" in e.casefold() or "connect timeout" in e.casefold() for e in row.errors)
    }
    quality_warning_count = sum(1 for status in statuses if source_has_public_warning(status)
                                and (not broad or source_crawl_ok(status)) and status.name not in partial_network)
    incident_html = ""
    if broad:
        reserve_text = ""
        if partial_network:
            reserve_text = ("Én anden kilde er delvist hentet. " if len(partial_network) == 1
                            else f"Yderligere {len(partial_network)} kilder er delvist hentet. ")
        incident_html = (
            '<p class="coverage-notice"><strong>Delvis dækning.</strong> '
            f'{failed_count} af {active_count} kilder kunne ikke hentes. '
            f'{reserve_text}Nyheder fra disse kilder kan være forsinkede. Arkivet er bevaret, '
            'og kilderne prøves igen automatisk.</p>'
        )

    entries = sorted(entries, key=display_order, reverse=True)
    archive_shards = archive_shards or []
    initial_entries = entries[:initial_html_cards] if archive_shards else entries
    cards = [render_display_card(display_entry_payload(entry, source_lookup)) for entry in initial_entries]
    available_years = sorted({entry.primary.published.astimezone(DK).year for entry in entries}, reverse=True)
    year_buttons = ['<button class="year-button" type="button" data-year="" aria-pressed="true">Alle</button>'] + [
        f'<button class="year-button" type="button" data-year="{year}" aria-pressed="false">{year}</button>'
        for year in available_years
    ]

    options = ['<option value="">Alle kilder</option>'] + [
        f'<option value="{esc(name.casefold())}">{esc(name)}</option>' for name in ministries
    ]
    favorite_checks = "".join(
        f'<label class="favorite-option"><input type="checkbox" value="{esc(name.casefold())}" data-label="{esc(name)}"> <span>{esc(name)}</span></label>'
        for name in ministries
    )

    source_rows: list[str] = []
    source_table_parent_header = "<th>Tilhørsforhold</th>" if agency_mode else ""
    for name in ministries:
        source = source_lookup[name]
        status = status_lookup.get(name)
        methods = ", ".join(dict.fromkeys(status.methods or [])) if status else "Arkiv"
        if not methods:
            methods = "Arkiv"
        crawl_ok = source_crawl_ok(status) if status else False
        quality_warning = bool(status and source_has_public_warning(status))
        if status and status.retired_from:
            state = '<span>Arkiv</span>'
        elif not crawl_ok and (broad or not quality_warning):
            label = "Afventer" if broad or not status or not status.last_good else "Gemt"
            if status and status.last_good:
                try:
                    label += " · " + datetime.fromisoformat(status.last_good).astimezone(
                        ZoneInfo("Europe/Copenhagen")).strftime("%d.%m. %H:%M")
                except ValueError:
                    pass
            state = f'<span class="source-pending">{esc(label)}</span>'
            quality_warning = False
        elif name in partial_network:
            state = '<span class="source-pending">Delvist hentet</span>'
            quality_warning = False
        elif quality_warning and not crawl_ok:
            state = '<span class="source-warn">Forsinket</span>'
        elif quality_warning:
            state = '<span class="source-warn">Bemærkning</span>'
        else:
            state = '<span class="source-ok">OK</span>'
        notes: list[str] = []
        if status and status.retired_from:
            notes.append("Kilden er ophørt; arkivet bevares. Hentning stoppet fra " + status.retired_from + ".")
        if quality_warning and status:
            notes.extend(public_source_notes(status))
        notes = list(dict.fromkeys(clean_text(note) for note in notes if clean_text(note)))
        note_html = f'<span class="source-note">{esc(" ".join(notes))}</span>' if notes else '<span class="source-note-empty" aria-hidden="true">–</span>'
        parent_cell = (
            f'<td data-label="Tilhørsforhold">{esc(clean_text(str(source.get("responsible_ministry", ""))))}</td>'
            if agency_mode else ""
        )
        observed_types = content_types_by_source.get(name, set())
        if not observed_types:
            observed_types = {clean_text(str(source.get("default_article_type", "Nyhed"))) or "Nyhed"}
        content_profile = ", ".join(sorted(observed_types, key=str.casefold))
        source_rows.append(
            f'''<tr><td><a href="{esc(source.get('home_url', source['start_urls'][0]))}" target="_blank" rel="noopener noreferrer">{esc(name)}</a></td>{parent_cell}<td data-label="Indhold">{esc(content_profile)}</td><td data-label="Artikler">{raw_counts.get(name, 0)}</td><td data-label="Status">{state}</td><td data-label="Fundet via">{esc(methods)}</td><td data-label="Bemærkning">{note_html}</td></tr>'''
        )

    source_warning_label = ""
    if quality_warning_count:
        warning_word = "bemærkning" if quality_warning_count == 1 else "bemærkninger"
        source_warning_label = f" · {quality_warning_count} {warning_word}"
    if broad:
        source_warning_label = f" · Delvis dækning: {failed_count} af {active_count} kilder kunne ikke hentes" + source_warning_label
    if agency_mode:
        displayed = sum(not source_is_retired(source, presentation_at) for source in sources)
        source_count_label = "1 myndighed" if displayed == 1 else f"{displayed} myndigheder"
    else:
        source_count_label = f"{len(ministries)} kilder"

    feed_href = esc(feed_url or "feed.xml")
    robots_meta = '<meta name="robots" content="noindex,nofollow,noarchive">' if noindex else ''
    canonical_url_value = normalize_url(site_url, keep_query=False)
    if canonical_url_value:
        canonical_url_value = canonical_url_value.rstrip("/") + "/"
    canonical_href = esc(canonical_url_value)
    page_title = f"{site_name} – {page_heading}"
    scope = "danske styrelser og myndigheder" if agency_mode else "danske ministerier og Regeringen.dk"
    page_description = clean_text(str(ui_config.get("seo_description") or (
        f"Find nyheder og pressemeddelelser fra {scope}. "
        "Søg i arkivet fra 2026, filtrér efter kilde og dato, og læs hos den officielle afsender."
    )))
    preview_url = urljoin(canonical_url_value, "deling.png")
    social_image = esc(preview_url)
    schema = {"@context": "https://schema.org", "@type": "CollectionPage", "name": page_title,
              "description": page_description, "url": canonical_url_value, "inLanguage": "da",
              "image": preview_url, "isPartOf": {"@type": "WebSite", "name": "Ministerienyt",
              "url": urljoin(canonical_url_value, "../" if agency_mode else "./")}}
    encoded = json.dumps(schema, ensure_ascii=False).replace("<", "\\u003c")
    structured_data = f'<script type="application/ld+json">{encoded}</script>' if canonical_url_value and not noindex else ""
    social_meta = (
        f'<link rel="canonical" href="{canonical_href}">'
        f'<meta property="og:type" content="website"><meta property="og:locale" content="da_DK">'
        f'<meta property="og:title" content="{esc(site_name)}"><meta property="og:description" content="{esc(page_description)}">'
        f'<meta property="og:url" content="{canonical_href}"><meta property="og:image" content="{social_image}">'
        f'<meta property="og:site_name" content="Ministerienyt"><meta property="og:image:type" content="image/png">'
        f'<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
        f'<meta property="og:image:alt" content="{esc(page_title)}"><meta name="twitter:image:alt" content="{esc(page_title)}">'
        f'<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{esc(site_name)}">'
        f'<meta name="twitter:description" content="{esc(page_description)}"><meta name="twitter:image" content="{social_image}">'
        if canonical_url_value else ""
    )

    # GoatCounter-koden er et offentligt subdomænenavn, fx "ministerienyt" i
    # ministerienyt.goatcounter.com. Kun et sikkert DNS-label accepteres.
    goatcounter_code = clean_text(str(goatcounter_code or "")).strip().casefold()
    if goatcounter_code.endswith(".goatcounter.com"):
        goatcounter_code = goatcounter_code[:-len(".goatcounter.com")]
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", goatcounter_code):
        goatcounter_code = ""
    visit_counter_html = (
        '<span class="footer-sep" aria-hidden="true">·</span>'
        '<span class="visit-counter" id="visit-counter-wrap">Unikke besøg seneste 30 dage:&nbsp;'
        '<span id="visit-counter" aria-live="polite">–</span></span>'
        if goatcounter_code else ""
    )
    about_contact_button = (
        '<button id="about-contact-open" class="footer-link-button" type="button" '
        'aria-haspopup="dialog" aria-controls="about-contact-dialog">'
        '<span class="about-label-long">Om siden og kontakt</span>'
        '<span class="about-label-short">Om</span></button>'
    )
    about_contact_dialog = f'''<dialog id="about-contact-dialog" class="about-contact-dialog" aria-labelledby="about-contact-title">
<div class="about-contact-content"><h2 id="about-contact-title">Om siden og kontakt</h2>
<p>Ministerienyt og Styrelsesnyt er et uafhængigt og uofficielt hobbyprojekt, som er udviklet og drives af {esc(contact_name)}. Siden samler links og korte uddrag fra danske ministerier, styrelser og myndigheder.</p>
<p>Indholdet tilhører de oprindelige udgivere, og artiklerne åbnes altid hos den officielle kilde.</p>
<p>Oversigten kan være forsinket eller ufuldstændig. Kontrollér altid oplysningerne hos den officielle kilde.</p>
<h3>Kontakt</h3><p>Har du fundet en fejl, savner du en relevant myndighed, eller har du forslag til siden, er du velkommen til at skrive til <a href="mailto:{esc(contact_email)}">{esc(contact_email)}</a>.</p>
<form method="dialog" class="about-contact-actions"><button class="about-contact-close" type="submit">Luk</button></form></div>
</dialog>'''
    goatcounter_html = ""
    if goatcounter_code:
        counter_host = f"https://{goatcounter_code}.goatcounter.com"
        goatcounter_html = f'''<script data-goatcounter="{esc(counter_host)}/count" data-goatcounter-settings='{{"path":"/ministerienyt"}}' async src="https://gc.zgo.at/count.js"></script>
<script>
(() => {{
  const output = document.getElementById('visit-counter');
  if (!output) return;
  // Alle Ministerienyt-visninger spores som den samme faste sti. Dermed tæller
  // reloads, søgninger og filterskift ikke som nye besøg i samme GoatCounter-session.
  const startDate = new Date();
  startDate.setDate(startDate.getDate() - 30);
  const start = `${{startDate.getFullYear()}}-${{String(startDate.getMonth()+1).padStart(2,'0')}}-${{String(startDate.getDate()).padStart(2,'0')}}`;
  const counterPath = encodeURIComponent('/ministerienyt');
  fetch('{esc(counter_host)}/counter/' + counterPath + '.json?start=' + encodeURIComponent(start), {{mode: 'cors'}})
    .then(response => {{ if (!response.ok) throw new Error('counter'); return response.json(); }})
    .then(data => {{
      const raw = String(data && data.count != null ? data.count : '');
      const digits = raw.replace(/\\D/g, '');
      if (digits) output.textContent = Number(digits).toLocaleString('da-DK');
    }})
    .catch(() => {{ output.textContent = '–'; }});
}})();
</script>'''

    style = r'''
:root{--ink:#18222c;--muted:#5d6974;--line:#dce2e7;--bg:#f4f6f7;--paper:#fff;--brand:#7d1b2a;--brand2:#5f1420;--new:#fff7e6;--ok:#236c3b;--warn:#865900;--max:1120px}*{box-sizing:border-box}[hidden]{display:none!important}html{color-scheme:light;scroll-behavior:smooth}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:inherit}button{font:inherit}a:focus-visible,input:focus-visible,select:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid #0867c8;outline-offset:3px}.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}.top{background:var(--brand2);color:#fff}.wrap{width:min(calc(100% - 32px),var(--max));margin:auto}.top .wrap{min-height:48px;display:flex;align-items:center;justify-content:space-between;gap:18px}.brand{font-weight:800;letter-spacing:.01em}.top-actions{display:flex;align-items:center;gap:12px}.rss{color:#fff;text-decoration:none}.rss:hover{text-decoration:underline}.install-app{border:1px solid rgba(255,255,255,.55);background:transparent;color:#fff;border-radius:7px;padding:5px 9px;font-size:.78rem;font-weight:750;cursor:pointer}.hero{background:var(--paper);border-bottom:1px solid var(--line)}.hero .wrap{padding:14px 0 12px}h1{font-size:clamp(1.85rem,4vw,2.8rem);line-height:1.04;letter-spacing:-.035em;margin:0;max-width:900px}.run-status{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;margin-top:8px;color:var(--muted);font-size:.82rem}.controls{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(220px,.9fr) auto;gap:9px;margin-top:13px;align-items:end}input,select{width:100%;min-height:42px;border:1px solid #aeb8c2;border-radius:7px;background:#fff;color:var(--ink);padding:7px 10px;font:inherit}.quick-actions{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.filter-button,.favorites-menu>summary,.period-button{min-height:42px;border:1px solid #aeb8c2;border-radius:7px;background:#fff;color:var(--ink);padding:8px 11px;font:700 .88rem/1.1 system-ui;cursor:pointer;display:inline-flex;align-items:center}.filter-button[aria-pressed="true"],.period-button[aria-pressed="true"]{background:var(--brand2);color:#fff;border-color:var(--brand2)}.period-row{display:flex;align-items:center;gap:7px;margin-top:9px;flex-wrap:wrap;color:var(--muted);font-size:.82rem}.period-row .period-button{min-height:34px;padding:5px 9px;font-size:.8rem}.favorites-menu{position:relative}.favorites-menu>summary{list-style:none}.favorites-menu>summary::-webkit-details-marker{display:none}.favorites-panel{position:absolute;z-index:20;right:0;top:48px;width:min(520px,calc(100vw - 32px));background:#fff;border:1px solid var(--line);border-radius:9px;box-shadow:0 10px 30px rgba(0,0,0,.14);padding:13px}.favorites-help{margin:0 0 9px!important;color:var(--muted)}.mine-filter{margin-bottom:10px}.favorites-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px 16px;max-height:300px;overflow:auto}.favorite-option{display:flex;gap:7px;align-items:flex-start;font-size:.88rem}.favorite-option input{width:auto;min-height:auto;margin-top:3px}.topics-form{display:grid;grid-template-columns:1fr auto;gap:7px}.topics-form .filter-button{white-space:nowrap}.topics-actions{display:flex;gap:7px;align-items:center;margin-top:9px}.topics-preview{margin-top:9px;color:var(--muted);font-size:.82rem;overflow-wrap:anywhere}.favorites-footer{display:flex;justify-content:space-between;gap:12px;align-items:center;margin-top:10px;padding-top:9px;border-top:1px solid var(--line);color:var(--muted);font-size:.82rem}.text-button{border:0;background:none;color:var(--brand2);font-weight:750;cursor:pointer;padding:3px}main.wrap{padding:20px 0 46px}.head{display:flex;justify-content:space-between;align-items:end;gap:20px;margin-bottom:10px}.head h2{font-size:1.14rem;margin:0}#count{margin:0;color:var(--muted)}.head-left{display:grid;gap:3px}.new-summary{border:0;background:none;padding:0;color:var(--brand2);font:750 .86rem/1.35 system-ui;cursor:pointer;text-align:left;text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}.new-summary:disabled{color:var(--muted);cursor:default;text-decoration:none}.list{display:grid;gap:9px}.card{background:var(--paper);border:1px solid var(--line);border-radius:9px;padding:16px 18px}.card.is-new{border-left:5px solid var(--brand);padding-left:14px;background:var(--new);box-shadow:0 2px 8px rgba(95,20,32,.07)}.card:hover{border-color:#c3cbd2}.meta{display:flex;gap:5px 10px;flex-wrap:wrap;align-items:center;color:var(--muted);font-size:.81rem}.source-name{color:var(--brand2);font-weight:800}.type-badge{display:inline-flex;background:#edf0f2;color:#46525d;border-radius:999px;padding:1px 7px;font-size:.7rem;font-weight:800}.new-badge{display:none;background:#f0d9dd;color:var(--brand2);border-radius:999px;padding:2px 7px;font-size:.7rem;line-height:1.4;text-transform:uppercase;letter-spacing:.04em;font-weight:850}.card.is-new .new-badge{display:inline-flex}.card h2{font-size:clamp(1.07rem,2.3vw,1.36rem);line-height:1.23;letter-spacing:-.01em;margin:5px 0 7px;font-weight:500}.card.is-new h2{font-weight:800}.card h2 a{text-decoration:none;font-weight:inherit}.card h2 a:hover{text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:3px}.card p{color:#414d57;margin:0 0 8px;max-width:900px;line-height:1.4}.card-footer{display:flex;gap:8px 16px;align-items:center;flex-wrap:wrap}.more{display:inline-flex;color:var(--brand2);font-size:.84rem;font-weight:800;text-decoration:none}.more:hover{text-decoration:underline}.copy-link{border:0;background:none;padding:0;color:var(--muted);font-size:.8rem;font-weight:700;cursor:pointer;text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}.copy-link.copied{color:var(--ok);text-decoration:none}.also-published{font-size:.78rem;color:var(--muted)}.also-published a{font-weight:750}.load-more{display:block;margin:18px auto 0;border:1px solid #aeb8c2;background:#fff;border-radius:8px;padding:9px 15px;font-weight:800;color:var(--ink);cursor:pointer}.empty{display:none;background:#fff;border:1px dashed #b8c1c8;border-radius:9px;padding:26px;text-align:center;color:var(--muted)}.sources{margin-top:24px;border-top:1px solid var(--line);padding-top:14px}.sources>summary{font-weight:800;cursor:pointer}.source-count{color:var(--muted);font-weight:500}.sources-content{padding-top:8px;color:var(--muted);font-size:.88rem}.sources-content p{margin:0 0 10px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;background:#fff;color:var(--ink);font-size:.82rem}th,td{text-align:left;border-bottom:1px solid var(--line);padding:8px 10px;vertical-align:top}th{background:#f0f3f5}.source-note{display:block;min-width:240px;max-width:430px;color:#5d4a22}.source-note-empty{color:#a2abb3}.source-ok{color:var(--ok);font-weight:800}.source-warn{color:var(--warn);font-weight:800}footer{background:#fff;border-top:1px solid var(--line)}footer .wrap{padding:12px 0 16px;color:var(--muted);font-size:.82rem}footer p{margin:2px 0}.footer-meta{display:flex;align-items:center;gap:5px;flex-wrap:wrap}.footer-sep{color:#a2abb3}.visit-counter{white-space:nowrap}.changelog{display:inline-block;position:relative;margin-left:3px}.changelog>summary{display:inline;cursor:pointer;font-size:.76rem;color:#55616e;list-style:none;text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}.changelog>summary::-webkit-details-marker{display:none}.changelog-panel{margin-top:9px;border:1px solid var(--line);background:#f8f9fa;border-radius:8px;padding:11px 13px;max-width:720px;color:var(--ink);font-size:.8rem}.changelog-panel h3{margin:0 0 7px;font-size:.9rem}.changelog-panel ul{margin:5px 0 8px;padding-left:20px}.changelog-panel li{margin:2px 0}.mobile-dock{display:none}
@media(max-width:900px){.controls{grid-template-columns:1fr 1fr}.quick-actions{grid-column:1/-1}}
@media(max-width:650px){body{padding-bottom:68px}.wrap{width:min(calc(100% - 22px),var(--max))}.top .wrap{min-height:44px}.top-actions{gap:8px}.rss{font-size:.84rem}.install-app{font-size:.72rem;padding:4px 7px}.controls{grid-template-columns:1fr}.quick-actions{grid-column:auto;gap:6px}.quick-actions .filter-button,.quick-actions .favorites-menu>summary{min-height:38px;padding:7px 9px;font-size:.8rem}.period-row{gap:5px}.period-row .period-button{flex:1;justify-content:center}.hero .wrap{padding:12px 0 11px}.card{padding:13px 14px;border-radius:8px}.card.is-new{padding-left:10px}.card h2{font-size:1.08rem;margin-top:4px}.card p{font-size:.91rem;line-height:1.35}.meta{font-size:.75rem}.card-footer{gap:7px 13px}.head{align-items:start;flex-direction:column;gap:3px}.favorites-grid{grid-template-columns:1fr}.favorites-panel{position:fixed;left:10px;right:10px;bottom:64px;top:auto;width:auto;max-height:70vh;overflow:auto}.mobile-dock{position:fixed;display:grid;grid-template-columns:repeat(3,1fr);left:0;right:0;bottom:0;z-index:50;background:rgba(255,255,255,.97);border-top:1px solid var(--line);padding:max(6px,env(safe-area-inset-bottom)) 8px 7px;box-shadow:0 -3px 14px rgba(0,0,0,.08)}.mobile-dock button{border:0;background:none;color:#4c5964;padding:5px 3px;font-size:.74rem;font-weight:750;cursor:pointer}.mobile-dock button.active{color:var(--brand2);font-weight:900}.mobile-dock button span{display:block;font-size:1rem;line-height:1.05;margin-bottom:1px}.table-wrap{margin-inline:-4px}th,td{padding:7px 8px}}

/* v5.5-v5.6: finpudsning, overblik og robust footer */
:root{--max:1060px}.top .wrap{min-height:42px}.hero .wrap{padding:10px 0 9px}h1{font-size:clamp(1.7rem,3.4vw,2.35rem)}.run-status{margin-top:5px;gap:5px 11px}.controls{margin-top:10px}.period-row{margin-top:7px}main.wrap{padding-top:17px}.updated-status{white-space:nowrap}.updated-status.stale{color:var(--warn);font-weight:750}.stale-warning{display:inline-flex;align-items:center;border-radius:999px;padding:1px 7px;background:#fff0cf;color:#784e00;font-size:.74rem;font-weight:800}.share-view{gap:5px}.card{padding:15px 17px}.card.is-new{padding-left:13px}.meta{min-height:22px;gap:4px 9px}.card h2{margin:6px 0 6px}.card p{max-width:none;margin-bottom:9px}.card-footer{display:flex;justify-content:space-between;align-items:center;gap:8px 18px;margin-top:10px;padding-top:9px;border-top:1px solid #edf0f2}.card-actions{display:flex;align-items:center;gap:8px 16px;flex-wrap:wrap}.also-published{margin-left:auto;text-align:right}.head{align-items:center}.head-tools{display:flex;align-items:center;gap:10px}#count{font-size:.86rem;white-space:nowrap}.back-to-top{position:fixed;right:18px;bottom:18px;z-index:45;width:42px;height:42px;border:1px solid #b9c2c9;border-radius:50%;background:rgba(255,255,255,.96);color:var(--brand2);box-shadow:0 4px 16px rgba(0,0,0,.12);font-size:1.2rem;font-weight:900;cursor:pointer}.back-to-top:hover{background:#fff;border-color:#8e9aa3}footer .wrap{padding:10px 0 12px;display:grid;grid-template-rows:auto auto;row-gap:5px;color:var(--muted);font-size:.81rem}.footer-row{margin:0!important;min-width:0;display:flex;align-items:center;flex-wrap:nowrap;white-space:nowrap;line-height:1.35}.footer-about{font-size:.82rem}.footer-meta{gap:0}.footer-sep{flex:0 0 auto;margin:0 9px;color:#a2abb3}.footer-about-long,.footer-about-short{min-width:0}.footer-about-short{display:none}.changelog{display:inline-flex;align-items:center;position:relative;margin:0;flex:0 0 auto}.changelog>summary{display:inline-flex;align-items:center;font-size:.79rem;line-height:1.35}.visit-counter{display:inline-flex;align-items:center;white-space:nowrap;flex:0 0 auto}@media(min-width:1400px){.wrap{width:min(calc(100% - 48px),var(--max))}}@media(max-width:650px){.top .wrap{min-height:40px}.hero .wrap{padding:9px 0 8px}h1{font-size:1.72rem}.run-status{font-size:.78rem}.controls{margin-top:9px}.card{padding:12px 13px}.card.is-new{padding-left:9px}.card-footer{align-items:flex-start;flex-direction:column;gap:6px}.also-published{margin-left:0;text-align:left}.head-tools{width:100%;justify-content:space-between}.back-to-top{right:12px;bottom:78px;width:40px;height:40px}footer .wrap{padding:9px 0 11px;row-gap:4px;font-size:.72rem}.footer-row{white-space:nowrap;overflow:visible}.footer-about-long{display:none}.footer-about-short{display:inline}.footer-sep{margin:0 5px}.changelog>summary{font-size:.72rem}.visit-counter{font-size:.72rem}}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important}}
/* v6.2: dæknings-, delings- og kvalitetsrettelser */
.health-link{display:inline-flex;align-items:center;gap:5px;padding:2px 7px;border-radius:999px;background:#eef6f0}.health-link::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}.health-link.warn{background:#fff3dc}.controls{padding:7px;border:1px solid #e5e9ec;border-radius:10px;background:#fafbfb}.filter-button,.favorites-menu>summary,.period-button,input,select{transition:border-color .15s ease,box-shadow .15s ease,background .15s ease}.filter-button:hover,.favorites-menu>summary:hover,.period-button:hover{border-color:#7f8b95}.card{transition:border-color .15s ease,box-shadow .15s ease,transform .15s ease}.card:hover{box-shadow:0 3px 12px rgba(24,34,44,.06);transform:translateY(-1px)}.source-name{letter-spacing:.005em}footer .wrap{display:grid!important;grid-template-columns:1fr!important;grid-template-rows:minmax(18px,auto) minmax(18px,auto)!important;row-gap:4px!important;padding:9px 0 11px!important}.footer-row{display:block!important;width:100%;margin:0!important;line-height:1.35!important;white-space:nowrap!important}.footer-meta-inner{display:inline-flex;align-items:center;white-space:nowrap}.footer-about-short{display:none}.footer-meta .changelog{display:inline-flex!important;vertical-align:middle}.footer-meta .visit-counter{display:inline-flex!important;vertical-align:middle}.changelog-panel{white-space:normal}@media(max-width:650px){.controls{padding:7px}.card:hover{transform:none}.footer-about-long{display:none!important}.footer-about-short{display:inline!important}.footer-row{font-size:.7rem!important}.footer-sep{margin:0 4px!important}.footer-meta-inner{max-width:100%}.visit-counter{font-size:.7rem!important}.changelog>summary{font-size:.7rem!important}}

.footer-row.footer-meta{display:flex!important;align-items:center!important;flex-wrap:nowrap!important;white-space:nowrap!important}.footer-row.footer-about{display:block!important;white-space:nowrap!important}.footer-meta>a,.footer-meta>.footer-sep,.footer-meta>.changelog,.footer-meta>.visit-counter{flex:0 0 auto}.footer-meta-inner{display:contents!important}
.brand-nav{display:flex;align-items:stretch;align-self:stretch;gap:2px}.brand-link{display:flex;align-items:center;padding:0 10px;color:rgba(255,255,255,.78);text-decoration:none;font-weight:750;letter-spacing:.01em;border-bottom:3px solid transparent}.brand-link:first-child{padding-left:0}.brand-link:hover{color:#fff}.brand-link.active{color:#fff;border-bottom-color:#fff;font-weight:850}@media(max-width:650px){.brand-link{padding:0 7px;font-size:.88rem}.brand-link:first-child{padding-left:0}}
.outage-status{display:inline-flex;align-items:center;gap:5px;margin-left:7px;color:var(--warn);font-size:.78rem;font-weight:750}.outage-status::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor;flex:0 0 auto}@media(max-width:650px){.outage-status{display:flex;margin:5px 0 0;font-size:.7rem}}

/* v7.4: årsopdelt, progressivt indlæst arkiv */
.year-row{display:flex;align-items:center;gap:7px;margin-top:7px;flex-wrap:wrap;color:var(--muted);font-size:.82rem}.year-button{min-height:34px;border:1px solid #aeb8c2;border-radius:7px;background:#fff;color:var(--ink);padding:5px 9px;font:700 .8rem/1.1 system-ui;cursor:pointer;display:inline-flex;align-items:center;transition:border-color .15s ease,box-shadow .15s ease,background .15s ease}.year-button:hover{border-color:#7f8b95}.year-button[aria-pressed="true"]{background:var(--brand2);color:#fff;border-color:var(--brand2)}.archive-loading{color:var(--muted);font-size:.82rem}
@media(max-width:650px){.year-row{gap:5px}.year-row .year-button{flex:1;justify-content:center}}

/* v7.5: kompakt om- og kontaktfelt */
.footer-link-button{border:0;background:none;padding:0;color:inherit;font:inherit;cursor:pointer;text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}.about-label-short{display:none}.about-contact-dialog{width:min(680px,calc(100vw - 28px));max-height:min(82vh,720px);border:1px solid var(--line);border-radius:12px;padding:0;background:#fff;color:var(--ink);box-shadow:0 18px 60px rgba(0,0,0,.22)}.about-contact-dialog::backdrop{background:rgba(24,34,44,.48)}.about-contact-content{padding:22px 24px}.about-contact-content h2{margin:0 0 13px;font-size:1.35rem;letter-spacing:-.015em}.about-contact-content h3{margin:18px 0 5px;font-size:1rem}.about-contact-content p{margin:0 0 10px;color:#414d57}.about-contact-content a{color:var(--brand2);font-weight:750}.about-contact-actions{display:flex;justify-content:flex-end;margin-top:18px}.about-contact-close{border:1px solid #aeb8c2;border-radius:7px;background:#fff;color:var(--ink);padding:7px 13px;font-weight:750;cursor:pointer}.footer-meta>.footer-link-button{flex:0 0 auto}@media(max-width:650px){.about-label-long{display:none}.about-label-short{display:inline}.about-contact-content{padding:18px}.about-contact-dialog{max-height:78vh}.footer-link-button{font-size:.7rem}}

'''
    style += r"""
.source-pending{color:#495762;font-size:.81rem}.coverage-notice{margin:8px 0;padding:10px 12px;color:#664600;border-left:3px solid #986300;background:#fffaea;border-radius:4px;line-height:1.5;font-size:.92rem}
#find-favorite{width:100%;margin:7px 0}
#reset-view,#retry-archive,.copy-link,.more{min-height:32px}
.card-actions .more{display:inline-flex;align-items:center;gap:6px}
.card-actions .more::after{content:"";width:.44em;height:.44em;border-top:2px solid currentColor;border-right:2px solid currentColor;background:linear-gradient(135deg,transparent 39%,currentColor 40% 59%,transparent 60%)}
.outage-status.available{color:#225d3c}#reload-view{margin-left:6px}.head-tools{flex-wrap:wrap}
:focus-visible{outline:3px solid #1268b3;outline-offset:3px}.brand-link:focus-visible,.top a:focus-visible{outline-color:white;outline-offset:-3px}
.controls>*{min-width:0}.favorites-panel,.topics-preview,.card,.sources td{overflow-wrap:anywhere}
.footer-row.footer-meta{flex-wrap:wrap!important;white-space:normal!important}
.footer-row.footer-about{white-space:normal!important}
@media(min-width:651px) and (max-width:1070px){
.controls{grid-template-columns:repeat(2,minmax(0,1fr))}.quick-actions{grid-column:1/-1;position:relative}.favorites-menu{position:static}.favorites-panel{left:0;right:auto;top:calc(100% + 6px);max-width:100%}}
@media(max-width:850px){
.sources table,.sources tbody,.sources tr,.sources td{display:block;width:100%;min-width:0}
.sources thead{position:absolute;clip:rect(0,0,0,0);width:1px;height:1px;overflow:hidden}
.sources tr{border-bottom:1px solid var(--line);padding:10px 4px}
.sources td{padding:3px 4px;border:0;text-align:left;white-space:normal}
.sources td:not(:first-child)::before{content:attr(data-label) ": ";font-weight:650;color:#475667}
.sources td:first-child{font-weight:700}
}
@media(max-width:650px){
.top .wrap{flex-wrap:wrap}.brand-link{min-height:42px}
.head-tools{gap:4px 12px}
.period-row>span{display:none}.period-row{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px}
.period-row .period-button{padding:5px 1px;min-height:40px;font-size:clamp(.72rem,3.3vw,.83rem)}
.quick-actions{display:grid;grid-template-columns:2fr 3fr;gap:6px}
.quick-actions>button,.quick-actions summary{width:100%;justify-content:center;text-align:center;overflow-wrap:anywhere}
.quick-actions .favorites-menu{min-width:0}.hero .wrap{padding-top:7px}.head{gap:4px}
main.wrap{padding-top:10px}
.quick-actions .filter-button,.quick-actions .favorites-menu>summary,.period-button,.mobile-dock button{min-height:42px}
input[type=search],input[type=text],select{font-size:16px}
.mobile-dock{padding-bottom:max(7px,env(safe-area-inset-bottom))}
body{padding-bottom:calc(78px + env(safe-area-inset-bottom))}
html{scroll-padding-bottom:calc(80px + env(safe-area-inset-bottom))}
.favorites-panel{bottom:calc(68px + env(safe-area-inset-bottom));max-height:calc(90vh - 70px)}
}

.share-article{border:0;background:none;color:var(--brand);font-weight:700;font-size:.84rem;min-height:36px;padding:0 4px;cursor:pointer}
.share-article:hover{text-decoration:underline}
#share-dialog:not([open]){display:none}
#share-dialog{width:min(440px,calc(100vw - 28px));padding:20px;max-height:85vh;border:1px solid var(--line);border-radius:14px;color:var(--ink);background:white;margin:auto;box-shadow:0 15px 65px #18222c33}
#share-dialog::backdrop{background:#14202f75}
#share-dialog form{display:flex;justify-content:space-between;align-items:center}
#share-dialog h2{margin:0;font-size:1.28rem}
#share-dialog form button{background:none;border:none;color:var(--brand);cursor:pointer;padding:9px;font-weight:bold}
#share-detail{font-size:.94rem;line-height:1.45;overflow-wrap:anywhere;white-space:pre-line;margin:12px 0}
#share-address{width:100%;padding:10px;border:1px solid #abb8c0;border-radius:6px;color:#42505d;background:#f6f8fa;font-size:16px}
.share-options{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;margin-top:15px}
.share-options :is(a,button){border:1px solid var(--line);background:white;display:flex;align-items:center;justify-content:center;text-align:center;border-radius:8px;cursor:pointer;min-height:44px;color:var(--brand2);font:inherit;font-weight:bold;font-size:.9rem;text-decoration:none}
.share-options :is(a,button):hover{border-color:var(--brand)}
#share-copy{color:white;background:var(--brand)}
#share-device[hidden]{display:none}
#share-copy:has(+ [hidden]){grid-column:1/-1}
#share-message:not(:empty){margin-top:12px;color:var(--ink)}
@media(max-width:420px){.card-actions{gap:4px 12px}.share-article,.copy-link,.card-actions .more{min-height:40px}}
"""
    script = r'''
(() => {
  const search = document.getElementById('search');
  const sourceSelect = document.getElementById('source');
  const newOnly = document.getElementById('new-only');
  const mineOnly = document.getElementById('mine-only');
  const favoritesMenu = document.getElementById('favorites-menu');
  const favoritesSummary = document.getElementById('favorites-summary');
  const favoriteBoxes = [...favoritesMenu.querySelectorAll('input[type="checkbox"]')];
  const favoritesCount = document.getElementById('favorites-count');
  const clearFavorites = document.getElementById('clear-favorites');
  const topicsMenu = document.getElementById('topics-menu');
  const topicsSummary = document.getElementById('topics-summary');
  const topicsForm = document.getElementById('topics-form');
  const topicsInput = document.getElementById('topics-input');
  const topicsOnly = document.getElementById('topics-only');
  const topicsPreview = document.getElementById('topics-preview');
  const clearTopics = document.getElementById('clear-topics');
  const periodButtons = [...document.querySelectorAll('.period-button')];
  const yearButtons = [...document.querySelectorAll('.year-button')];
  const loadMore = document.getElementById('load-more');
  const cards = [...document.querySelectorAll('.card')];
  const count = document.getElementById('count');
  const empty = document.getElementById('empty');
  const newSummary = document.getElementById('new-summary');
  const installApp = document.getElementById('install-app');
  const mobileSearch = document.getElementById('mobile-search');
  const mobileNew = document.getElementById('mobile-new');
  const mobileFavorites = document.getElementById('mobile-favorites');
  const shareView = document.getElementById('share-view');
  const backToTop = document.getElementById('back-to-top');
  const updatedStatus = document.getElementById('updated-status');
  const outageStatus = document.getElementById('outage-status');
  const aboutContactOpen = document.getElementById('about-contact-open');
  const aboutContactDialog = document.getElementById('about-contact-dialog');
  const SITE_NAME = {site_name_json};
  const FAVORITES_LABEL = {favorites_label_json};
  const SEEN_KEY = {seen_key_json};
  const VISIT_KEY = {visit_key_json};
  const FAVORITES_KEY = {favorites_key_json};
  const SOURCE_ALIASES = {source_aliases_json};
  const TOPICS_KEY = {topics_key_json};
  const PAGE_SIZE = {page_size};
  const ARCHIVE_TOTAL = {archive_total};
  const ARCHIVE_SHARDS = {archive_shards_json};
  const norm = value => (value || '').toLocaleLowerCase('da-DK').trim();
  const currentSource = value => SOURCE_ALIASES[norm(value)] || norm(value);
  let previousIds = null;
  let lastVisit = null;
  let visibleLimit = PAGE_SIZE;
  let favorites = new Set();
  let topics = [];
  let periodDays = '';
  let selectedYear = '';
  let archiveLoadPromise = null;
  let fullArchiveLoaded = ARCHIVE_SHARDS.length === 0;

  try {
    const raw = localStorage.getItem(SEEN_KEY);
    if (raw) previousIds = new Set(JSON.parse(raw));
    lastVisit = localStorage.getItem(VISIT_KEY);
    const favRaw = localStorage.getItem(FAVORITES_KEY);
    if (favRaw) favorites = new Set(JSON.parse(favRaw).map(currentSource));
    const topicsRaw = localStorage.getItem(TOPICS_KEY);
    if (topicsRaw) topics = JSON.parse(topicsRaw).map(norm).filter(Boolean).slice(0, 20);
  } catch (error) {
    previousIds = null;
    lastVisit = null;
    favorites = new Set();
    topics = [];
  }

  const currentIds = cards.map(card => card.dataset.id).filter(Boolean);
  const lastVisitMs = Date.parse(lastVisit || '') || 0;
  const LATE_DISCOVERY_GRACE_MS = {late_discovery_grace_days} * 24 * 60 * 60 * 1000;
  const STALLED_MIN_AGE_MS = {stalled_after_hours} * 60 * 60 * 1000;

  function updateIsLate(stamp, now) {
    return now - stamp > STALLED_MIN_AGE_MS;
  }

  function wasSeenBefore(card) {
    if (!previousIds) return false;
    if (card.dataset.id && previousIds.has(card.dataset.id)) return true;
    const aliases = (card.dataset.seenAliases || '').split(/\s+/).filter(Boolean);
    return aliases.some(id => previousIds.has(id));
  }

  let newCount = 0;
  if (previousIds) {
    const nowMs = Date.now();
    for (const card of cards) {
      if (!card.dataset.id || wasSeenBefore(card)) continue;
      const publishedMs = Date.parse(card.dataset.published || '') || 0;
      const firstSeenMs = Date.parse(card.dataset.firstSeen || '') || publishedMs;
      // Artiklen skal faktisk vaere blevet fundet siden sidste besog. Derudover
      // skal publiceringsdatoen enten ligge efter sidste besog eller inden for
      // tolerancen for lidt forsinket discovery. Historisk backfill bliver i
      // arkivet, men kan dermed ikke pludselig se ulæst ud.
      const discoveredSinceVisit = Boolean(lastVisitMs && firstSeenMs >= lastVisitMs);
      const publishedSinceVisit = Boolean(lastVisitMs && publishedMs >= lastVisitMs);
      const recentLateDiscovery = Boolean(publishedMs && publishedMs <= nowMs && (nowMs - publishedMs) <= LATE_DISCOVERY_GRACE_MS);
      if (discoveredSinceVisit && (publishedSinceVisit || recentLateDiscovery)) {
        card.classList.add('is-new');
        newCount++;
      }
    }
  }

  const list = document.getElementById('list');
  cards.sort((a, b) => {
    const newDifference = Number(b.classList.contains('is-new')) - Number(a.classList.contains('is-new'));
    if (newDifference !== 0) return newDifference;
    const aTime = Date.parse(a.dataset.published || '') || 0;
    const bTime = Date.parse(b.dataset.published || '') || 0;
    return bTime - aTime;
  });
  for (const card of cards) list.appendChild(card);

  function recordFromCard(card) {
    return {
      id: card.dataset.id || '', aliases: card.dataset.seenAliases || '',
      published: card.dataset.published || '', first_seen: card.dataset.firstSeen || '',
      sources: card.dataset.sources || '', search: card.dataset.search || '',
      source: card.querySelector('.source-name').textContent,
      title: card.querySelector('h2').textContent,
      type: card.querySelector('.type-badge')?.textContent || '',
      description: card.querySelector('p')?.textContent || '',
      url: card.dataset.original || card.querySelector('h2 a')?.href,
      notice: card.querySelector('.historic')?.textContent || '',
      also: [...card.querySelectorAll('.also-published a')].map(a=>({source:a.textContent,url:a.href})),
      element: card, isNew: card.classList.contains('is-new')
    };
  }

  function recordIsNew(record) {
    if (!previousIds || !record.id) return false;
    if (previousIds.has(record.id)) return false;
    const aliases = (record.aliases || '').split(/\s+/).filter(Boolean);
    if (aliases.some(id => previousIds.has(id))) return false;
    const nowMs = Date.now();
    const publishedMs = Date.parse(record.published || '') || 0;
    const firstSeenMs = Date.parse(record.first_seen || '') || publishedMs;
    const discoveredSinceVisit = Boolean(lastVisitMs && firstSeenMs >= lastVisitMs);
    const publishedSinceVisit = Boolean(lastVisitMs && publishedMs >= lastVisitMs);
    const recentLateDiscovery = Boolean(publishedMs && publishedMs <= nowMs && (nowMs - publishedMs) <= LATE_DISCOVERY_GRACE_MS);
    return discoveredSinceVisit && (publishedSinceVisit || recentLateDiscovery);
  }

  function makeLink(url, text, className = '') {
    const link = document.createElement('a');
    link.href = url || '#';
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = text || '';
    if (className) link.className = className;
    return link;
  }

  function createCard(record) {
    if (record.element) return record.element;
    const card = document.createElement('article');
    card.className = 'card';
    card.dataset.id = record.id || '';
    card.dataset.seenAliases = record.aliases || '';
    card.dataset.published = record.published || '';
    card.dataset.firstSeen = record.first_seen || record.published || '';
    card.dataset.sources = record.sources || '';
    card.dataset.search = record.search || '';
    if (record.isNew) card.classList.add('is-new');

    const meta = document.createElement('div');
    meta.className = 'meta';
    const sourceName = document.createElement('span');
    sourceName.className = 'source-name';
    sourceName.textContent = record.source || '';
    meta.appendChild(sourceName);
    if (record.type) {
      const badge = document.createElement('span');
      badge.className = 'type-badge';
      badge.textContent = record.type;
      meta.appendChild(badge);
    }
    const time = document.createElement('time');
    time.dateTime = record.published || '';
    time.textContent = record.date || '';
    meta.appendChild(time);
    const newBadge = document.createElement('span');
    newBadge.className = 'new-badge';
    newBadge.textContent = 'Ny siden sidst';
    meta.appendChild(newBadge);
    card.appendChild(meta);

    const heading = document.createElement('h2');
    if (record.notice) heading.textContent = record.title;
    else heading.appendChild(makeLink(record.url, record.title));
    card.appendChild(heading);
    if (record.description) {
      const description = document.createElement('p');
      description.textContent = record.description;
      card.appendChild(description);
    }
    const footer = document.createElement('div');
    footer.className = 'card-footer';
    const actions = document.createElement('div');
    actions.className = 'card-actions';
    if (record.notice) {
      const note = document.createElement('span');
      note.className = 'historic';
      note.textContent = record.notice;
      actions.append(note, makeLink(record.replacement, record.replacement_label || 'Nyhedsarkiv hos Digital Sundhed Danmark', 'more'));
    } else {
    actions.appendChild(makeLink(record.url, 'Læs hos kilden', 'more'));
    const copy = document.createElement('button');
    copy.className = 'copy-link';
    copy.type = 'button';
    copy.dataset.copyUrl = record.url || '';
    copy.setAttribute('aria-label', 'Kopiér link til ' + (record.title || 'artikel'));
    copy.textContent = 'Kopiér link';
    actions.appendChild(copy);
    const share = document.createElement('button');
    share.type = 'button';
    share.className = 'share-article';
    share.setAttribute('aria-haspopup', 'dialog');
    share.setAttribute('aria-label', 'Del artikel: ' + record.title);
    share.textContent = 'Del';
    actions.appendChild(share);
    }
    footer.appendChild(actions);
    if (Array.isArray(record.also) && record.also.length) {
      const also = document.createElement('span');
      also.className = 'also-published';
      also.appendChild(document.createTextNode('Også publiceret på '));
      record.also.forEach((other, index) => {
        if (index) also.appendChild(document.createTextNode(', '));
        also.appendChild(makeLink(other.url, other.source));
      });
      footer.appendChild(also);
    }
    card.appendChild(footer);
    record.element = card;
    return card;
  }

  /* reader */
  let records = cards.map(recordFromCard).map(indexRecord);

  function sortRecords() {
    records.sort((a, b) => {
      const newDifference = Number(Boolean(b.isNew)) - Number(Boolean(a.isNew));
      if (newDifference !== 0) return newDifference;
      return compareRecords(a,b);
    });
  }
  sortRecords();

  const archiveNotice = document.getElementById('archive-notice');
  const retryArchive = document.getElementById('retry-archive');
  const resetView = document.getElementById('reset-view');
  const oldestInline = Math.min(...records.map(r => Date.parse(r.published)));
  let savedArchive = false;
  function showArchiveNotice(message) {
    archiveNotice.querySelector('span').textContent = message;
    archiveNotice.hidden = false;
  }

  async function ensureFullArchive() {
    if (fullArchiveLoaded) return true;
    if (archiveLoadPromise) return archiveLoadPromise;
    archiveLoadPromise = (async () => {
      savedArchive = false;
      retryArchive.disabled = true;
      count.textContent = 'Henter hele arkivet…';
      try {
        const payloads = await Promise.all(ARCHIVE_SHARDS.map(async shard => {
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), 18000);
          try {
            const response = await fetch(shard.url, {cache: 'no-cache', signal: controller.signal});
            if (!response.ok) throw new Error('Arkiv ' + shard.year + ' kunne ikke hentes');
            const data = await response.json();
            const validLink = url => /^https?:\/\//i.test(url);
            if (!data || data.year !== shard.year || !Array.isArray(data.items) ||
                !data.items.length || data.items.length !== data.count ||
                new Set(data.items.map(r => r.id)).size !== data.count ||
                !data.items.every(r => r.id && r.title && r.sources && r.search && validLink(r.url) && (!r.notice || validLink(r.replacement)) && Number.isFinite(Date.parse(r.published)) &&
                  (!r.also || r.also.every(other => validLink(other.url))))) throw new Error('Ugyldigt arkiv');
            if (response.headers.get('X-Saved-Archive') || data.count < shard.count) savedArchive = true;
            return data;
          } finally {
            clearTimeout(timer);
          }
        }));
        const known = new Map(records.map(record => [record.id, record]));
        let addedNew = 0;
        for (const payload of payloads) {
          for (const record of (payload && Array.isArray(payload.items) ? payload.items : [])) {
            if (!record || !record.id || known.has(record.id)) continue;
            record.isNew = recordIsNew(record);
            if (record.isNew) addedNew++;
            known.set(record.id, indexRecord(record));
          }
        }
        records = [...known.values()];
        newCount += addedNew;
        sortRecords();
        fullArchiveLoaded = true;
        archiveNotice.hidden = true;
        if (savedArchive) showArchiveNotice('Der vises en gemt udgave af arkivet. Nyere artikler kan mangle.');
        updateNewSummary();
        return true;
      } catch (error) {
        console.warn(error);
        showArchiveNotice('Hele arkivet kunne ikke hentes. Der søges kun i de ' + records.length + ' indlæste artikler.');
        return false;
      } finally {
        retryArchive.disabled = false;
        archiveLoadPromise = null;
      }
    })();
    return archiveLoadPromise;
  }

  function visitText(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat('da-DK', {dateStyle: 'medium', timeStyle: 'short'}).format(date);
  }

  let latestOnlineStamp = 0;
  let lastCheck = 0;
  async function updateFreshness() {
    if (!updatedStatus) return;
    const stamp = Date.parse(updatedStatus.dataset.updated || '');
    if (!stamp) return;
    const now = Date.now();
    const ageMs = Math.max(0, now - stamp);
    const minutes = Math.floor(ageMs / 60000);
    let relative;
    if (minutes < 1) relative = 'Senest opdateret netop nu';
    else if (minutes < 60) relative = 'Senest opdateret for ' + minutes + ' min. siden';
    else if (minutes < 120) relative = 'Senest opdateret for 1 time siden';
    else if (minutes < 1440) relative = 'Senest opdateret for ' + Math.floor(minutes / 60) + ' timer siden';
    else {
      const days = Math.floor(minutes / 1440);
      relative = 'Senest opdateret for ' + days + (days === 1 ? ' dag siden' : ' dage siden');
    }
    updatedStatus.textContent = relative;
    if (!outageStatus) return;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      outageStatus.hidden = false;
      outageStatus.textContent = 'Offline – viser gemte nyheder';
      return;
    }
    const late = updateIsLate(stamp, now);
    if (typeof document !== 'undefined' && document.hidden) return;
    if (!late && latestOnlineStamp <= stamp) outageStatus.hidden = true;
    if (minutes < 30 || (!late && now - lastCheck < 300000)) return;
    lastCheck = now;
    // Et åbent faneblad kan være gammelt, selv om serveren udgiver til tiden.
    const controller = new AbortController();
    let verified = false;
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch('status.json', {cache: 'no-store', signal: controller.signal});
      if (response.ok) {
        const online = Date.parse((await response.json()).updated_at || '');
        if (online > 0 && online <= Date.now() + 300000) {
          latestOnlineStamp = Math.max(latestOnlineStamp, online);
          verified = true;
        }
      }
    } catch (error) {
      // Vis stadig den kendte alder, når netadgang eller status mangler.
    } finally {
      window.clearTimeout(timeout);
    }
    const newest = Math.max(stamp, latestOnlineStamp);
    const age = Math.floor((Date.now() - newest) / 3600000);
    if (!late && newest <= stamp) return;
    if (typeof document !== 'undefined') outageStatus.classList.toggle('available', newest > stamp && !updateIsLate(newest, Date.now()));
    outageStatus.hidden = false;
    outageStatus.textContent = !verified && late ? 'Seneste opdatering kunne ikke bekræftes' : updateIsLate(newest, Date.now())
      ? 'Ingen opdatering i ' + age + '+ timer'
      : 'Nyere opdatering klar – genindlæs siden';
    if (typeof document !== 'undefined') document.getElementById('reload-view').hidden = !verified || newest <= stamp;
    outageStatus.title = 'Seneste opdatering: ' + new Intl.DateTimeFormat('da-DK', {
      timeZone: 'Europe/Copenhagen', dateStyle: 'medium', timeStyle: 'short'
    }).format(new Date(newest)) + ' dansk tid.';
  }

  updateFreshness();
  window.addEventListener('offline', updateFreshness);
  window.addEventListener('online', () => { lastCheck = 0; updateFreshness(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) updateFreshness(); });
  window.setInterval(updateFreshness, 60000);
  document.getElementById('reload-view').addEventListener('click', () => location.reload());

  function updateNewSummary() {
    const n = combinedNewCount();
    newOnly.textContent = n ? 'Kun nye (' + n + ')' : 'Kun nye';
    newOnly.title = n ? 'Vis nyheder fundet siden sidste besøg' : 'Ingen nye markeret siden sidste besøg';
    if (both.checked && otherRecords) {
      const total = combinedNewCount();
      newSummary.textContent = total ? 'Nye i begge arkiver: '+total : 'Ingen nye markeret i de to arkiver.';
    } else if (!previousIds) {
      newSummary.textContent = 'Nye artikler markeres fra dit næste besøg.';
    } else if (newCount === 0) {
      newSummary.textContent = 'Ingen nye artikler siden dit sidste besøg.';
    } else {
      const when = visitText(lastVisit);
      newSummary.textContent = (newCount === 1 ? '1 ny artikel' : newCount + ' nye artikler') +
        ' siden dit sidste besøg' + (when ? ' (' + when + ')' : '');
    }
  }
  updateNewSummary();

  try {
    const merged = [...(previousIds ? [...previousIds] : []), ...currentIds];
    const unique = [...new Set(merged)].slice(-10000);
    localStorage.setItem(SEEN_KEY, JSON.stringify(unique));
    localStorage.setItem(VISIT_KEY, new Date().toISOString());
  } catch (error) {}

  function saveFavorites() {
    try { localStorage.setItem(FAVORITES_KEY, JSON.stringify([...favorites])); } catch (error) {}
  }

  function syncFavoritesUI() {
    for (const box of favoriteBoxes) box.checked = favorites.has(box.value);
    favoritesCount.textContent = favorites.size === 1 ? '1 valgt' : favorites.size + ' valgt';
    if (favoritesSummary) favoritesSummary.textContent = favorites.size ? '★ ' + FAVORITES_LABEL + ' (' + favorites.size + ')' : '★ ' + FAVORITES_LABEL;
    mineOnly.textContent = mineOnly.getAttribute('aria-pressed') === 'true' ? 'Viser kun mine' : 'Vis kun mine';
  }

  function parseTopics(value) {
    return [...new Set((value || '').split(/[,;\n]+/).map(norm).filter(Boolean))].slice(0, 20);
  }

  function saveTopics() {
    try { localStorage.setItem(TOPICS_KEY, JSON.stringify(topics)); } catch (error) {}
  }

  function syncTopicsUI() {
    const countText = topics.length === 1 ? '1 emne' : topics.length + ' emner';
    topicsSummary.textContent = topics.length ? 'Mine emner (' + topics.length + ')' : 'Mine emner';
    topicsPreview.textContent = topics.length ? countText + ': ' + topics.join(', ') : 'Ingen emner gemt';
    topicsInput.value = topics.join(', ');
    topicsOnly.textContent = topicsOnly.getAttribute('aria-pressed') === 'true' ? 'Viser mine emner' : 'Vis mine emner';
  }

  function syncPeriods() {
    for (const button of periodButtons) {
      button.setAttribute('aria-pressed', button.dataset.days === periodDays ? 'true' : 'false');
    }
  }

  function syncYears() {
    for (const button of yearButtons) {
      button.setAttribute('aria-pressed', button.dataset.year === selectedYear ? 'true' : 'false');
    }
  }

  function syncMobile() {
    if (mobileNew) {
      mobileNew.classList.toggle('active', newOnly.getAttribute('aria-pressed') === 'true');
      mobileNew.querySelector('span').textContent = combinedNewCount() ? 'Nye ' + combinedNewCount() : 'Nye';
    }
    if (mobileFavorites) mobileFavorites.classList.toggle('active', mineOnly.getAttribute('aria-pressed') === 'true');
  }

  function recordSources(record) {
    return record.names || (record.sources || '').split('|').filter(Boolean);
  }

  const dayFormat = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/Copenhagen', year: 'numeric', month: '2-digit', day: '2-digit'
  });
  function copenhagenDateKey(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const parts = Object.fromEntries(dayFormat.formatToParts(date).map(part => [part.type, part.value]));
    return parts.year + '-' + parts.month + '-' + parts.day;
  }

  let filterRun = 0;
  async function applyFilters(resetLimit = false) {
    const thisRun = ++filterRun;
    if (resetLimit) visibleLimit = PAGE_SIZE;
    const extra = extraFilters();
    const filterRequested = Boolean(extra ||
      norm(search.value) || norm(sourceSelect.value) ||
      newOnly.getAttribute('aria-pressed') === 'true' ||
      mineOnly.getAttribute('aria-pressed') === 'true' ||
      topicsOnly.getAttribute('aria-pressed') === 'true' || periodDays || selectedYear
    );
    const inlineCoversPeriod = periodDays && Number.isFinite(oldestInline) && (periodDays === 'today'
      ? copenhagenDateKey(oldestInline) < copenhagenDateKey(new Date())
      : oldestInline < Date.now() - Number(periodDays) * 86400000);
    const needsArchive = (both.checked || !inlineCoversPeriod) && (filterRequested || visibleLimit > records.length);
    if (!needsArchive && !savedArchive) archiveNotice.hidden = true;
    const parallel = both.checked ? otherArchive() : null;
    if (!fullArchiveLoaded && needsArchive) {
      await ensureFullArchive();
      if (thisRun !== filterRun) return;
    }
    if (both.checked) {
      await parallel;
      if (thisRun !== filterRun) return;
    }
    const query = norm(search.value);
    const terms = readTerms(query);
    syncCrossSources();
    const selected = norm(sourceSelect.value);
    const onlyNew = newOnly.getAttribute('aria-pressed') === 'true';
    const onlyMine = mineOnly.getAttribute('aria-pressed') === 'true';
    const onlyTopics = topicsOnly.getAttribute('aria-pressed') === 'true';
    const todayKey = periodDays === 'today' ? copenhagenDateKey(new Date()) : '';
    const cutoff = periodDays && periodDays !== 'today' ? Date.now() - Number(periodDays) * 86400000 : 0;
    const matching = [];
    const pool = both.checked ? mergedRecords() : records;
    for (const record of pool) {
      if ((fromDay.value && record.day < fromDay.value) || (toDay.value && record.day > toDay.value) ||
          (genre.value && genre.value !== record.type) || (savedOnly.checked && !saved.has(record.key))) continue;
      const sources = recordSources(record);
      const matchSource = !selected || sources.includes(selected);
      const matchMine = !onlyMine || sources.some(source => favorites.has(source));
      const matchTopics = !onlyTopics || topics.some(topic => (record.search || '').includes(topic));
      const published = record.ms;
      const matchPeriod = periodDays === 'today'
        ? record.day === todayKey
        : (!cutoff || published >= cutoff);
      const matchYear = !selectedYear || record.day.slice(0,4) === selectedYear;
      const match = terms.every(t=>record.search.includes(t.word) !== t.exclude) && matchSource && matchMine && matchTopics &&
        matchPeriod && matchYear && (!onlyNew || record.isNew);
      if (match) matching.push(record);
    }
    const hasFilters = Boolean(extra || query || selected || onlyNew || onlyMine || onlyTopics || periodDays || selectedYear);
    resetView.hidden = !hasFilters;
    const partial = (needsArchive && !fullArchiveLoaded) || (both.checked && !otherRecords);
    results = matching;
    byId('csv').disabled = !!(partial || savedArchive || !matching.length);
    updateControls();
    updateNewSummary();
    const totalMatching = (!hasFilters && !fullArchiveLoaded) ? ARCHIVE_TOTAL : matching.length;
    const shown = Math.min(visibleLimit, matching.length);
    const fragment = document.createDocumentFragment();
    for (const record of matching.slice(0, shown)) fragment.appendChild(draw(record, terms));
    list.replaceChildren(fragment);
    const remaining = Math.max(0, totalMatching - shown);
    if (totalMatching === 0) count.textContent = hasFilters ? '0 resultater' : '0 artikler';
    else if (remaining > 0) count.textContent = 'Viser ' + shown + ' af ' + totalMatching + (hasFilters ? ' resultater' : ' artikler');
    else if (hasFilters) count.textContent = totalMatching === 1 ? '1 resultat' : totalMatching + ' resultater';
    else count.textContent = totalMatching === 1 ? '1 artikel' : totalMatching + ' artikler';
    if (partial) count.textContent = shown + ' vist · ufuldstændigt arkiv';
    empty.textContent = onlyNew && !combinedNewCount() ? newSummary.textContent : 'Ingen nyheder matcher dit filter.';
    empty.style.display = totalMatching || partial ? 'none' : 'block';
    loadMore.hidden = remaining === 0 || (partial && shown >= records.length);
    if (remaining > 0) {
      const next = Math.min(PAGE_SIZE, remaining);
      loadMore.textContent = remaining <= PAGE_SIZE ? 'Vis de sidste ' + remaining + ' nyheder' : 'Vis ' + next + ' flere nyheder';
    }
    const url = new URL(location);
    addFilters(url, query, selected, onlyNew, onlyMine, onlyTopics);
    try { history.replaceState(null, '', url); } catch (error) { /* Nogle browsere begrænser hurtige URL-skift. */ }
    syncPeriods();
    syncYears();
    syncTopicsUI();
    syncMobile();
  }

  function toggleNew() {
    newOnly.setAttribute('aria-pressed', newOnly.getAttribute('aria-pressed') === 'true' ? 'false' : 'true');
    applyFilters(true);
  }

  function toggleMine() {
    if (!favorites.size) {
      favoritesMenu.open = true;
      favoritesMenu.scrollIntoView({behavior: 'smooth', block: 'center'});
      return;
    }
    favoritesMenu.open = false;
    mineOnly.setAttribute('aria-pressed', mineOnly.getAttribute('aria-pressed') === 'true' ? 'false' : 'true');
    if (mineOnly.getAttribute('aria-pressed') === 'true') sourceSelect.value = '';
    syncFavoritesUI();
    applyFilters(true);
  }

  function toggleTopics() {
    if (!topics.length) {
      topicsMenu.open = true;
      topicsInput.focus();
      return;
    }
    topicsMenu.open = false;
    topicsOnly.setAttribute(
      'aria-pressed',
      topicsOnly.getAttribute('aria-pressed') === 'true' ? 'false' : 'true'
    );
    syncTopicsUI();
    applyFilters(true);
  }

  const params = new URLSearchParams(location.search);
  restoreExtra(params);
  const validFavoriteValues = new Set(favoriteBoxes.map(box => box.value));
  const sharedFavorites = params.getAll('favorit').map(currentSource).filter(value => validFavoriteValues.has(value));
  const sharedTopics = [...new Set(params.getAll('emne').map(norm).filter(Boolean))].slice(0, 20);
  if (sharedFavorites.length) favorites = new Set(sharedFavorites);
  if (sharedTopics.length) topics = sharedTopics;
  if (params.get('q')) search.value = params.get('q');
  if (params.get('kilde')) sourceSelect.value = currentSource(params.get('kilde'));
  if (params.get('nye') === '1') newOnly.setAttribute('aria-pressed', 'true');
  if (params.get('mine') === '1' && favorites.size) mineOnly.setAttribute('aria-pressed', 'true');
  if (params.get('emner') === '1' && topics.length) topicsOnly.setAttribute('aria-pressed', 'true');
  if (['today', '3', '7', '30'].includes(params.get('periode'))) periodDays = params.get('periode');
  const availableYears = new Set(yearButtons.map(button => button.dataset.year).filter(Boolean));
  if (availableYears.has(params.get('aar'))) selectedYear = params.get('aar');
  syncFavoritesUI();
  syncTopicsUI();
  syncPeriods();
  syncYears();

  retryArchive.addEventListener('click', () => {
    if (savedArchive) { location.reload(); return; }
    applyFilters(false);
  });
  resetView.addEventListener('click', () => {
    closePanels();
    clearExtra();
    search.value = sourceSelect.value = periodDays = selectedYear = '';
    for (const button of [newOnly, mineOnly, topicsOnly]) button.setAttribute('aria-pressed', 'false');
    syncPeriods(); syncYears(); syncFavoritesUI(); syncTopicsUI();
    applyFilters(true);
    search.focus();
  });
  const findFavorite = document.getElementById('find-favorite');
  findFavorite.addEventListener('input', () => {
    for (const box of favoriteBoxes) box.closest('label').hidden = !norm(box.dataset.label).includes(norm(findFavorite.value));
  });
  let typing;
  search.addEventListener('input', () => {clearTimeout(typing);typing=setTimeout(()=>applyFilters(true),100);});
  sourceSelect.addEventListener('change', () => {
    mineOnly.setAttribute('aria-pressed', 'false');
    syncFavoritesUI();
    applyFilters(true);
  });
  newOnly.addEventListener('click', toggleNew);
  mineOnly.addEventListener('click', toggleMine);
  topicsOnly.addEventListener('click', toggleTopics);
  topicsForm.addEventListener('submit', event => {
    event.preventDefault();
    topics = parseTopics(topicsInput.value);
    if (!topics.length) topicsOnly.setAttribute('aria-pressed', 'false');
    saveTopics();
    syncTopicsUI();
    applyFilters(true);
  });
  clearTopics.addEventListener('click', () => {
    topics = [];
    topicsOnly.setAttribute('aria-pressed', 'false');
    saveTopics();
    syncTopicsUI();
    applyFilters(true);
  });
  periodButtons.forEach(button => button.addEventListener('click', () => {
    fromDay.value = toDay.value = '';
    periodDays = button.dataset.days || '';
    applyFilters(true);
  }));
  yearButtons.forEach(button => button.addEventListener('click', () => {
    fromDay.value = toDay.value = '';
    selectedYear = button.dataset.year || '';
    applyFilters(true);
  }));
  favoriteBoxes.forEach(box => box.addEventListener('change', () => {
    box.checked ? favorites.add(box.value) : favorites.delete(box.value);
    if (mineOnly.getAttribute('aria-pressed') === 'true' && !favorites.size) mineOnly.setAttribute('aria-pressed', 'false');
    saveFavorites();
    syncFavoritesUI();
    applyFilters(true);
  }));
  clearFavorites.addEventListener('click', () => {
    favorites.clear();
    mineOnly.setAttribute('aria-pressed', 'false');
    saveFavorites();
    syncFavoritesUI();
    applyFilters(true);
  });
  loadMore.addEventListener('click', () => {
    visibleLimit += PAGE_SIZE;
    applyFilters(false);
  });

  async function copyText(value) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch (error) { /* Afvist udklipsholder: prøv traditionel kopiering. */ }
    }
    const area = document.createElement('textarea');
    area.value = value;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    (document.querySelector('dialog[open]') || document.body).appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (error) {}
    area.remove();
    if (!ok) window.prompt('Kopiér linket her:', value);
    return ok;
  }

  list.addEventListener('click', async event => {
    const button = event.target.closest('.copy-link');
    if (!button || !list.contains(button)) return;
    const original = 'Kopiér link';
    try {
      const ok = await copyText(button.dataset.copyUrl || '');
      button.textContent = ok ? 'Kopieret ✓' : original;
      button.classList.toggle('copied', ok);
      if (ok) setTimeout(() => { button.textContent = original; button.classList.remove('copied'); }, 1800);
    } catch (error) {
      button.textContent = original;
    }
  });

  function addFilters(url, query, selected, onlyNew, onlyMine, onlyTopics) {
    extraParams(url);
    query ? url.searchParams.set('q', search.value.trim()) : url.searchParams.delete('q');
    selected ? url.searchParams.set('kilde', sourceSelect.value) : url.searchParams.delete('kilde');
    onlyNew ? url.searchParams.set('nye', '1') : url.searchParams.delete('nye');
    onlyMine ? url.searchParams.set('mine', '1') : url.searchParams.delete('mine');
    url.searchParams.delete('favorit');
    if (onlyMine) {
      for (const favorite of [...favorites].sort()) url.searchParams.append('favorit', favorite);
    }
    onlyTopics ? url.searchParams.set('emner', '1') : url.searchParams.delete('emner');
    url.searchParams.delete('emne');
    if (onlyTopics) {
      for (const topic of topics) url.searchParams.append('emne', topic);
    }
    periodDays ? url.searchParams.set('periode', periodDays) : url.searchParams.delete('periode');
    selectedYear ? url.searchParams.set('aar', selectedYear) : url.searchParams.delete('aar');
  }

  const shareDialog = document.getElementById('share-dialog');
  const address = document.getElementById('share-address');
  const device = document.getElementById('share-device');
  const message = document.getElementById('share-message');
  let shareData;
  function openShare(title, url, heading, detail) {
    if (!shareDialog || !shareDialog.showModal) {
      window.prompt('Kopiér linket her:', url);
      return;
    }
    shareData = {title, url};
    document.getElementById('share-heading').textContent = heading;
    document.getElementById('share-detail').textContent = detail;
    address.value = url;
    message.textContent = '';
    device.hidden = typeof navigator.share !== 'function';
    document.getElementById('share-email').href = 'mailto:?subject=' + encodeURIComponent(title) + '&body=' + encodeURIComponent(title + '\r\n\r\n' + url);
    document.getElementById('share-linkedin').href = 'https://www.linkedin.com/sharing/share-offsite/?url=' + encodeURIComponent(url);
    shareDialog.showModal();
  }
  address.addEventListener('click', () => address.select());
  document.getElementById('share-copy').addEventListener('click', async () => {
    const data = shareData;
    const ok = await copyText(data.url);
    if (shareData === data) message.textContent = ok ? 'Link kopieret ✓' : 'Markér og kopiér linket i feltet.';
  });
  device.addEventListener('click', async () => {
    const data = shareData;
    try {
      await navigator.share(data);
      if (shareData === data) shareDialog.close();
    } catch (error) {
      if (shareData === data && error.name !== 'AbortError') message.textContent = 'Kunne ikke åbne deling. Kopiér linket i stedet.';
    }
  });
  list.addEventListener('click', event => {
    const button = event.target.closest('.share-article');
    if (!button) return;
    const link = button.closest('article').querySelector('h2 a');
    openShare(link.textContent, link.href, 'Del artikel', link.textContent + '\nDirekte link til ' + link.hostname);
  });
  if (shareView) shareView.addEventListener('click', () => {
    const url = new URL(location.href);
    url.search = url.hash = '';
    addFilters(url, norm(search.value), sourceSelect.value, false,
      mineOnly.getAttribute('aria-pressed') === 'true', topicsOnly.getAttribute('aria-pressed') === 'true');
    const notes = extraNotes();
    if (savedOnly.checked) notes.push('Gemte artikler er personlige og deles ikke');
    if (url.searchParams.has('q')) notes.push('Søgning: ' + search.value.trim());
    if (sourceSelect.value) notes.push(sourceSelect.selectedOptions[0].textContent);
    if (periodDays) notes.push(periodDays === 'today' ? 'I dag' : periodDays + ' dage');
    if (selectedYear) notes.push(selectedYear);
    if (url.searchParams.has('favorit')) notes.push('Favoritter: ' + url.searchParams.getAll('favorit').join(', '));
    if (url.searchParams.has('emne')) notes.push('Emner: ' + url.searchParams.getAll('emne').join(', '));
    const details = notes.length ? 'Linket indeholder:\n' + notes.join(' · ') : 'Linket åbner ' + SITE_NAME + ' uden filtre.';
    openShare(SITE_NAME, url.href, 'Del visning', details +
      (newOnly.getAttribute('aria-pressed') === 'true' ? '\n“Nye siden sidst” er personligt og deles ikke.' : ''));
  });

  if (aboutContactOpen && aboutContactDialog) {
    aboutContactOpen.addEventListener('click', () => {
      if (typeof aboutContactDialog.showModal === 'function') aboutContactDialog.showModal();
      else aboutContactDialog.setAttribute('open', '');
    });
    aboutContactDialog.addEventListener('click', event => {
      if (event.target === aboutContactDialog) aboutContactDialog.close();
    });
  }

  document.addEventListener('keydown', event => {
    const target = event.target;
    if (document.querySelector('dialog[open]')) return;
    const editable = target instanceof HTMLElement &&
      (target.matches('input, textarea, select') || target.isContentEditable);
    if (event.key === '/' && !editable && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      search.focus();
      search.select();
      return;
    }
    if (event.key === 'Escape') {
      if (document.querySelector('dialog[open]')) return;
      if (favoritesMenu.open || topicsMenu.open) {
        const menu = favoritesMenu.open ? favoritesMenu : topicsMenu;
        menu.open = false;
        menu.querySelector('summary').focus();
        return;
      }
      const expanded = document.querySelector('.disclosure[aria-expanded="true"]');
      if (expanded) {
        closePanels();
        expanded.focus();
        return;
      }
      if (search.value) {
        search.value = '';
        applyFilters(true);
      }
      if (document.activeElement === search) search.blur();
    }
  });

  function syncBackToTop() {
    if (backToTop) backToTop.hidden = window.scrollY < 650;
  }
  window.addEventListener('scroll', syncBackToTop, {passive: true});
  if (backToTop) backToTop.addEventListener('click', () => window.scrollTo({top: 0, behavior: 'smooth'}));
  syncBackToTop();

  if (mobileSearch) mobileSearch.addEventListener('click', () => {
    document.querySelector('.hero').scrollIntoView({behavior: 'smooth', block: 'start'});
    setTimeout(() => search.focus({preventScroll: true}), 350);
  });
  if (mobileNew) mobileNew.addEventListener('click', toggleNew);
  if (mobileFavorites) mobileFavorites.addEventListener('click', () => {
    closePanels();
    panel('filters9',true);
    favoritesMenu.open = true;
    document.querySelector('.hero').scrollIntoView({behavior: 'smooth', block: 'start'});
  });

  let deferredInstallPrompt = null;
  const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent);
  const isStandalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    deferredInstallPrompt = event;
    if (installApp && !isStandalone) installApp.hidden = false;
  });
  if (installApp && isIOS && !isStandalone) installApp.hidden = false;
  if (installApp) installApp.addEventListener('click', async () => {
    if (deferredInstallPrompt) {
      deferredInstallPrompt.prompt();
      try { await deferredInstallPrompt.userChoice; } catch (error) {}
      deferredInstallPrompt = null;
      installApp.hidden = true;
    } else if (isIOS) {
      alert('På iPhone/iPad: tryk Del og vælg “Føj til hjemmeskærm”.');
    }
  });
  window.addEventListener('appinstalled', () => { if (installApp) installApp.hidden = true; });
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => navigator.serviceWorker.register('service-worker.js').catch(() => {}));
  }

  applyFilters(true);
})();
'''
    reader_style = Path(__file__).with_name("redaktion.css").read_text(encoding="utf-8")
    script = script.replace("/* reader */", Path(__file__).with_name("redaktion.js").read_text(encoding="utf-8"))
    script = (script
        .replace('{page_size}', str(page_size))
        .replace('{late_discovery_grace_days}', str(late_discovery_grace_days))
        .replace('{stalled_after_hours}', str(stalled_after_hours))
        .replace('{archive_total}', str(len(entries)))
        .replace('{archive_shards_json}', json.dumps(archive_shards, ensure_ascii=False, separators=(",", ":")))
        .replace('{site_name_json}', json.dumps(site_name, ensure_ascii=False))
        .replace('{favorites_label_json}', json.dumps(favorites_label, ensure_ascii=False))
        .replace('{seen_key_json}', json.dumps(f'{storage_namespace}.seenArticleIds.v2'))
        .replace('{visit_key_json}', json.dumps(f'{storage_namespace}.lastVisit.v2'))
        .replace('{favorites_key_json}', json.dumps(f'{storage_namespace}.favoriteSources.v1'))
        .replace('{source_aliases_json}', json.dumps(source_aliases, ensure_ascii=False))
        .replace('{topics_key_json}', json.dumps('ministerienyt.savedTopics.v1')))
    changelog_html = '''<details class="changelog"><summary>v6.3</summary><div class="changelog-panel"><h3>Ændringslog</h3><strong>v6.3</strong><ul><li>Workflowet opdaterer hver time kl. 06–18 samt kl. 21, 00 og 03 i dansk tid; de hyppige tjek er begrænset til få aktive sider pr. kilde.</li><li>En diskret driftsbemærkning vises først efter to udeblevne planlagte opdateringer.</li><li>Kildetjek og advarsler er fjernet fra toppen; konkrete bemærkninger vises i stedet under “Kilder og dækning”.</li><li>“Mine ministerier” samler nu valg og filtrering i én tydelig menu.</li><li>Mellemrum ved tælleren for unikke besøg er rettet.</li></ul><strong>v6.2</strong><ul><li>Sitemap-baserede kilder kontrolleres nu ved hver kørsel, når HTML, RSS og Ritzau ikke giver kandidater.</li><li>Fuld audit springer sikre før-2026-URLer over og kan startes manuelt fra Actions.</li><li>Gamle generiske overskrifter kan heles automatisk, og det medfølgende arkiv har fået 10 manglende artikler.</li><li>Delte visninger med “Mine ministerier” indeholder nu de valgte favoritter.</li><li>Kvalitetsadvarsler, social metadata og offentlig status.json er gjort tydeligere.</li></ul><strong>v6.1</strong><ul><li>Datoaflæsning rettet for STM, Kulturministeriet, Natur og Dyrevelfærd, Samfundssikkerhed og Miljø.</li><li>Miljøministeriets officielle Via Ritzau-pressroom bruges som supplerende discovery-kilde, så det dynamiske arkiv ikke giver huller.</li><li>Artikeloverskrifter foretrækker nu en meningsfuld H1 frem for generiske site-metadata, bl.a. hos BAEBM.</li><li>Selvtesten advarer internt, hvis mange kandidater findes men kasseres pga. manglende sikker dato.</li><li>Berørte kilder genopbygges kontrolleret fra schema 9.</li></ul><strong>v6.0</strong><ul><li>Automatiske selvtests, genforsøg, cache og senest-gode-resultat beskytter alle 22 kilder.</li><li>Permanente artikel-ID'er og stærkere dubletkontrol gør domæne- og URL-skift mindre synlige for brugerne.</li><li>Interne driftsalarmer efter gentagne reelle kildefejl samt månedlig fuld kildeaudit.</li><li>Udvidet diagnostics.json og en intern diagnostics.html med kandidater, afvisninger, cache og selvtest.</li><li>Visuel finpudsning af status, filtre, kort og footer uden at gøre forsiden mere kompleks.</li></ul><strong>v5.6</strong><ul><li>Historisk backfill markeres ikke længere som "Ny siden sidst"; lidt forsinkede artikler får en 7-dages tolerance.</li><li>TRM/BLTM-domæneskift behandles som samme artikelidentitet, hvor URL-stien svarer til hinanden.</li><li>Footeren er låst til to kompakte rækker med en kort mobiltekst.</li><li>Workflowet kører to gange i timen for at mindske virkningen af forsinkede eller droppede GitHub-schedules.</li></ul><strong>v5.5</strong><ul><li>Footer strammet op til to tydelige linjer på almindelige skærme.</li><li>Mere kompakt topområde og mere ensartede artikelkort.</li><li>Relativ status for seneste opdatering samt advarsel, hvis siden ikke er blevet opdateret i over tre timer.</li><li>Del visning-knap, tydeligere resultattæller og tastaturgenveje.</li><li>Diskret Til toppen-knap og finpudset layout på mobil og meget brede skærme.</li></ul><strong>v5.4</strong><ul><li>Diskret tæller for unikke besøg på hele Ministerienyt de seneste 30 dage via valgfri GoatCounter-integration.</li><li>Footer komprimeret: RSS-feed, version og besøgstal samles på samme linje.</li><li>RSS-linket fjernet fra topbjælken, så det kun vises ét sted.</li><li>Den ekstra introduktionslinje under overskriften er fjernet for en lavere top.</li></ul><strong>v5.3</strong><ul><li>BAEBM-kilden gjort robust over for domæneskiftet mellem aeldremin.dk og baebm.dk.</li><li>BAEBM accepterer nu den officielle rene datolinje umiddelbart efter artikeloverskriften.</li><li>Kildestatus måler nu kun teknisk crawl-status; perioder uden nye artikler reducerer ikke antallet af kilder OK.</li></ul><strong>v5.2</strong><ul><li>Alle 21 aktive ministerielle nyhedskilder gennemgået pr. 24. august 2026.</li><li>Børne-, Ældre- og Boligministeriets aktive domæne opdateret til baebm.dk.</li><li>Ekstra officielle RSS- og årsarkiver tilføjet, hvor de giver mere robust dækning.</li></ul><strong>v5.1</strong><ul><li>Advarsel ved usædvanlig stilhed fra normalt aktive kilder.</li><li>Kopiér-link på hver artikel.</li><li>Filtre for alle, 7 dage og 30 dage.</li><li>Installerbar webapp (PWA) og forbedret mobilbetjening.</li><li>Intern diagnostics.json med kvalitetsmålinger.</li></ul><strong>v5.0</strong><ul><li>Kildestatus, dubletkontrol, artikeltyper, favoritter og delbare filtre.</li></ul><strong>v4.7</strong><ul><li>Nye siden sidst sorteres øverst.</li></ul><strong>v4.6</strong><ul><li>Skjult log over afviste kandidater.</li></ul><strong>v4.5</strong><ul><li>Sikker datohåndtering for bl.a. Kulturministeriet og Skatte- og Vækstministeriet.</li></ul></div></details>'''
    changelog_html = changelog_html.replace(
        '<summary>v6.3</summary><div class="changelog-panel"><h3>Ændringslog</h3><strong>v6.3</strong>',
        f'<summary>v{APP_VERSION}</summary><div class="changelog-panel"><h3>Ændringslog</h3>'
        '<strong>v9.0.5</strong><ul><li>Når en dato mangler i Finanstilsynets nyhedsliste, bruges også datoen lige efter artiklens overskrift.</li></ul>'
        '<strong>v9.0.4</strong><ul><li>Naturstyrelsens nyheder hentes også fra styrelsens sitemap. To flyttede artikler om Fussingø har fået nye links.</li><li>Linket til satser for tjenesterejser i 2027 peger på det rettede cirkulære 088-26.</li></ul>'
        '<strong>v9.0.3</strong><ul><li>Opdaterede links til Økonomi- og Indenrigsministeriet og supplerende hentning af nyheder fra Miljøstyrelsen.</li></ul>'
        '<strong>v9.0.2</strong><ul><li>Forskellige pressemeddelelser fra Via Ritzau vises hver for sig, selv når overskrift og dato er ens.</li></ul>'
        '<strong>v9.0.1</strong><ul><li>Kompakt topbjælke med opdateringstid, perioder og filtre. Vælg “Kun overskrifter” under Mere for et tættere overblik.</li></ul>'
        '<strong>v9.0</strong><ul><li>Søg i begge arkiver med flere ord, fraser, fravalg, datoer og type. Gem artikler og eksportér resultater til Excel.</li><li>Personlige RSS-valg, frivillige beskeder i åbne faner og mørkt tema. Forbedret kildekontrol og sortering.</li></ul>'
        '<strong>v8.4</strong><ul><li>Del et direkte link til en officiel artikel eller en filtreret visning via e-mail, LinkedIn eller enhedens delingsmenu.</li><li>Begge visninger har fået nye delingsbilleder og tydeligere sidetitler.</li></ul>'
        '<strong>v8.3.1</strong><ul><li>Ved gentagne forbindelsesfejl prøver vi de berørte kilder fra et andet netværk, også når kun få kilder er ramt.</li></ul>'
        '<strong>v8.3</strong><ul><li>Styrelsesnyt har fået nyheder fra NSK, Digital Sundhed Danmark og Institut for Menneskerettigheder samt pressemeddelelser fra Danmarks Nationalbank.</li><li>Kildelisten tæller aktive myndigheder og samler fra 1. januar 2027 Sundhedsdatastyrelsen med Digital Sundhed Danmark. Tidligere artikler beholder deres afsender.</li></ul>'
        '<strong>v8.2.2</strong><ul><li>Ved fælles forbindelsesfejl prøver vi de berørte kilder fra et andet netværk før udgivelse. Vellykkede hentninger bevares.</li></ul>'
        '<strong>v8.2.1</strong><ul><li>Ved en udeblevet opdatering eller gentagne DNS-fejl på reserven skifter vi hurtigere driftsmiljø. Udgivelsen giver GitHub tid til at registrere de nye filer.</li></ul>'
        '<strong>v8.2</strong><ul><li>Ved større udfald samles beskeden, og næste hentning kan skifte driftsmiljø. Kortvarige problemer gemmes internt.</li><li>Sikker arkivsøgning, hurtigere periodevalg, tydeligere offlinebeskeder og bedre betjening på telefon og tablet.</li></ul>'
        '<strong>v8.1.1</strong><ul><li>Begge visninger opdateres hvert 30. minut døgnet rundt. GitHubs reserve springer allerede gennemførte tidsrum over.</li></ul>'
        '<strong>v8.1</strong><ul><li>Visningerne udgives uafhængigt. En langsom kilde eller arkivkontrol holder ikke den anden visning tilbage.</li><li>Opdateringer startes hver halve time kl. 06–18 og hver time resten af døgnet. Ved over to timer uden opdatering vises en driftsbemærkning.</li><li>Begge visninger starter med 10 nyheder. Knappen til flere nyheder indlæser op til 10 ad gangen.</li></ul>'
        '<strong>v8.0.9</strong><ul><li>Kortere køretid ved forbindelsesudfald: En utilgængelig vært sættes på pause resten af henteforsøget. Andre officielle indgange prøves fortsat.</li><li>Ved mange samtidige udfald bliver næste kørsel ikke sprunget over efter en delvis udgivelse. Dækningen vises tydeligt under Kilder og dækning.</li></ul>'
        '<strong>v8.0.8</strong><ul><li>Fejl i danske tegn i rubrikker og beskrivelser er rettet i begge arkiver. Officielle UTF-8-sider uden tegnsæt i HTTP-svaret læses korrekt.</li></ul>'
        '<strong>v8.0.7</strong><ul><li>Opdateringsforsinkelser vises efter 90 minutter på hverdage kl. 07–18, når mindst to planlagte opdateringer er udeblevet.</li><li>Begge visninger hentes sideløbende. Hyppige kørsler undgår gentagne HTTP-ventetider, mens den dybe kontrol bevares.</li></ul>'
        '<strong>v8.0.6</strong><ul><li>Officielle nyheder sorteres ikke længere fra på grund af en kort webadresse. Arkiv- og listesider filtreres fortsat fra.</li></ul>'
        '<strong>v8.0.5</strong><ul><li>Delvise, midlertidige forbindelsesfejl med fungerende reserve får automatisk en senere genkontrol med en ny session.</li><li>Højst tre ekstra kildeforsøg pr. kørsel. Historik bevares, og vedvarende fejl samt manglende dækning vises fortsat.</li><li>Bemærkninger forklarer nu, når nyheder fortsat hentes, mens en indgang har forbindelsesproblemer.</li></ul>'
        '<strong>v8.0.4</strong><ul><li>Skatte- og Vækstministeriets nye dynamiske nyheds- og pressekataloger hentes via det officielle API.</li><li>Natur- og Dyrevelfærdsministeriets nye mndv.dk-domæne understøttes med bevaret historik og læsemarkeringer.</li><li>Spillemyndigheden får en verificeret reserve via myndighedernes fælles officielle søgeindeks. En utilgængelig nyhedsside vises fortsat som en konkret bemærkning.</li></ul>'
        '<strong>v8.0.3</strong><ul><li>DMI, Kort og Grunddata hentes fra den nye officielle hjemmeside og fortsat fra DMI. Verificerede historiske links flyttes med bevaret artikelidentitet.</li><li>SGAVs kommende navneskifte og Dyrevelfærdskontrollens etablering registreres til opfølgning; nye kilder aktiveres først efter kontrol.</li></ul>'
        '<strong>v8.0.2</strong><ul><li>DREAM bruger sit officielle sitemap som reserve for det tomme nyhedsarkiv.</li><li>GoBasic-søgninger genforsøges ved kortvarige netværksfejl. Fejl fra et overstået forsøg bevares som diagnostik.</li><li>Natur og Dyrevelfærds lette opdateringer henter den nyeste resultatside; dybe kontroller dækker fortsat arkivet.</li></ul>'
        '<strong>v8.0.1</strong><ul><li>DNS-fejl genkontrolleres med en ny forbindelse før udgivelse; vedvarende fejl vises fortsat.</li><li>Sundhedsdatastyrelsens kilde overgår til bevaret arkiv fra 1. januar 2027. Kommende myndighedsændringer er dokumenteret.</li></ul>'
        '<strong>v8.0</strong><ul><li>Opdateringskontrol undgår dobbelte hentninger, og bygge- og udgivelsestrin er adskilt. Understøtter en uafhængig ekstern udløser.</li><li>Fem kilder med usædvanlig stilhed er kontrolleret mod de officielle arkiver.</li><li>Fødevarestyrelsen hentes fra den fungerende www-adresse med normal certifikatkontrol; eksisterende artikellinks og identiteter bevares.</li><li>Om siden forklarer nu, at oversigten kan være forsinket eller ufuldstændig.</li></ul>'
        '<strong>v7.5.6</strong><ul><li>Folketingets Ombudsmands dynamiske nyhedsarkiv hentes nu gennem sidens officielle GoBasic-listefunktion.</li><li>Hele årsarkivet gennemgås, og eksisterende artikler og læsemarkeringer bevares.</li><li>Tomme GoBasic-arkiver genkendes automatisk ud fra sidens officielle listekonfiguration.</li></ul>'
        '<strong>v7.5.5</strong><ul><li>Fælles datolæsning for GoBasic og nye API-indstillinger for Miljøstyrelsen og Naturstyrelsen.</li><li>Sundheds- og Kirkeministeriets domæneskift samt Anklagemyndighedens nye nyhedsarkiv understøttes.</li><li>Socialministeriets officielle pressekanal supplerer hjemmesiden ved adgangsfejl.</li><li>Uventede tomme svar prøves igen én gang. Fejlede kontroller sænker ikke det normale sammenligningsniveau; reelle fejl og manglende dækning vises fortsat.</li></ul>'
        '<strong>v7.5.4</strong><ul><li>Banedanmarks officielle Via Ritzau-pressekanal supplerer nu bane.dk, så pressemeddelelser fortsat kan hentes ved udfald på hjemmesiden.</li><li>Arkivet bevares og dubletter samles. En vedvarende fejl på bane.dk vises fortsat, hvis den alternative kanal ikke giver fuld dækning.</li></ul>'
        '<strong>v7.5.3</strong><ul><li>Forsknings-, Uddannelses- og Digitaliseringsministeriets nyhedsindgange opdateres til fudm.dk efter domæneskiftet.</li><li>Eksisterende UFM-artikellinks peger på det nye arkiv; artikelidentiteter, datoer og læsemarkeringer bevares.</li><li>Artikler fra tydeligt ældre årsarkiver frasorteres uden misvisende datobemærkninger.</li></ul>'
        '<strong>v7.5.2</strong><ul><li>Lette friskhedstjek planlægges hver halve time kl. 06–22 i dansk tid og suppleres med natlige kontroller.</li><li>Driftsbemærkningen følger den nye plan og vises fortsat tidligst efter tre timer.</li></ul>'
        '<strong>v7.5.1</strong><ul><li>Medarbejder- og Kompetencestyrelsens officielle datofelt understøttes, så artikler fra 2025 frasorteres korrekt uden en misvisende bemærkning.</li><li>DMI og Klimadatastyrelsen vises fra 1. december 2026 som DMI, Kort og Grunddata. Begge arkiver hentes fortsat; historiske afsendere og favoritvalg bevares.</li></ul>'
        '<strong>v7.5</strong><ul><li>Footeren har fået “Om siden og kontakt” med en kort beskrivelse af Ministerienyt og Styrelsesnyt som et uafhængigt, uofficielt hobbyprojekt.</li><li>Kontaktoplysninger til Jakob Flintegaard Rud vises i et tilgængeligt dialogfelt med mail-link til jakob@rud.net.</li></ul>'
        '<strong>v7.4.4</strong><ul><li>VIVEs API prøves straks igen, hvis det svarer korrekt, men midlertidigt returnerer en tom resultatliste.</li><li>Et enkelt nulresultat bliver i den interne diagnostik og vises først som offentlig bemærkning, hvis næste kørsel også finder nul kandidater.</li></ul>'
        '<strong>v7.4.3</strong><ul><li>En enkelt total timeout bliver i den interne diagnostik og vises først offentligt, hvis næste kørsel også fejler; det fjerner Rigspolitiets misvisende engangsbemærkning.</li><li>En delvis fejl bliver intern, når en alternativ metode stadig leverer normal dækning; PETs fungerende sitemap giver derfor ikke en bemærkning på grund af en samtidig forsidetimeout.</li></ul>'
        '<strong>v7.4.2</strong><ul><li>It-tilsynets dynamiske nyheds-API prøves nu igen, hvis sidens page-id midlertidigt mangler, så en kortvarig ufuldstændig side ikke giver en misvisende bemærkning.</li><li>Page-id’et kan findes efter et internt layoutskift, og hvis Next.js-metoden reelt forsvinder, falder crawleren tilbage til HTML, RSS eller sitemap; en total kildefejl opdages fortsat af selvtesten.</li></ul>'
        '<strong>v7.4.1</strong><ul><li>Driftsbemærkningen om manglende opdateringer vises tidligst efter tre timer og fortsat kun, når mindst to planlagte kørsler ser ud til at være udeblevet.</li><li>Styrelsen for Samfundssikkerheds senere arkivsider får længere svartid; en enkelt timeout efter en vellykket forside giver ikke længere en offentlig kildebemærkning, mens det bevarede arkiv fortsat fungerer som sikkerhedsnet.</li></ul>'
        '<strong>v7.4</strong><ul><li>Kun de 200 nyeste kort ligger i den første HTML; resten hentes og tegnes trinvist fra kompakte årsarkiver, når de skal bruges.</li><li>Søgning, Mine emner, kilde- og periodefiltre arbejder fortsat på hele arkivet, mens siden starter væsentligt lettere.</li><li>Årsfilter og crawler-ruter følger automatisk de år, der faktisk er begyndt og har artikler; 2027 bliver derfor først synligt efter den første artikel fra 2027.</li></ul>'
        '<strong>v7.3</strong><ul><li>Forbrugerombudsmanden, Dansk Sprognævn, VIVE, Folketingets Ombudsmand og Rigsrevisionen er tilføjet; Styrelsesnyt har nu 79 aktive kilder.</li><li>Forbrugerombudsmanden og VIVE bruger deres officielle data-API’er, mens de tre øvrige kilder læses fra afgrænsede officielle 2026-arkiver.</li><li>Kildelistens kolonne Ministerområde hedder nu Tilhørsforhold, så Folketingets uafhængige kontrolorganer vises korrekt.</li></ul>'
        '<strong>v7.2.2</strong><ul><li>DMI følger kun det officielle nyhedsarkiv, henter langsommere og håndterer afviste senere arkivsider med det bevarede arkiv som sikkerhedsnet.</li><li>Færdselsstyrelsens officielle data-date-felt læses nu også sikkert på artikelsiden.</li><li>FE, FMI og Beredskabsstyrelsens afgrænsede ListPage-svar sammenlignes ikke længere med ældre fulde kandidatantal.</li></ul>'
        '<strong>v7.2.1</strong><ul><li>FMI bruger 30 poster og Beredskabsstyrelsen 50, så deres ListPage-kald ikke længere giver timeout-bemærkninger.</li><li>ListPage-kilder følger sidens officielle antal poster og prøver automatisk igen med 50, hvis et større kald fejler.</li><li>Et vellykket reduceret genforsøg tæller som en normal hentning og giver ikke en kildebemærkning.</li></ul>'
        '<strong>v7.2</strong><ul><li>Mine emner gemmer op til 20 søgeemner lokalt og bruger dem på både Ministerienyt og Styrelsesnyt.</li><li>Kildelisten viser nu, om arkivet indeholder nyheder, pressemeddelelser, taler, rapporter eller debatindlæg.</li><li>Den interne diagnostik lærer hver kildes normale kandidatniveau og publiceringsrytme og prioriterer pludselige fald, høj frasortering, stilhed og mulige rubrik-/manchet-/linkbrud med en kvalitetsscore.</li></ul>'
        '<strong>v7.1.4</strong><ul><li>Forsvarets officielle ListPage-endpoint bruger nu 50 poster pr. kald og giver ikke længere timeout-bemærkningen.</li><li>Dansk Dekommissionerings datobaserede artikelstier genkendes, så alle 8 nyheder fra 2026 hentes med rene rubrikker.</li><li>Skatteankestyrelsen, Havarikommissionen og Styrelsen for Undervisning og Kvalitet er fjernet, fordi de ikke har egentlige nyhedsarkiver; Styrelsesnyt har nu 74 aktive kilder.</li></ul>'
        '<strong>v7.1.3</strong><ul><li>ERST genopbygges med alle 32 verificerede nyheder fra myndighedens officielle 2026-oversigt.</li><li>Den kendte Cloudflare-403 fra ERST giver ikke længere en kildebemærkning, når det verificerede grundarkiv fungerer.</li><li>Via Ritzau bruges fortsat som supplement, så den kontrollerede kørsel giver 33 ERST-poster i alt.</li></ul>'
        '<strong>v7.1.2</strong><ul><li>KFST henter alle årets pressemeddelelser fra myndighedens officielle sitemap uden at følge uvedkommende 2026-links som listesider.</li><li>Banedanmarks fulde 2026-arkiv hentes dagligt via den officielle Vis flere-visning.</li><li>Erhvervsstyrelsens egen nyhedsliste er igen hovedkilde; Via Ritzau bruges kun som supplement.</li></ul>'
        '<strong>v7.1.1</strong><ul><li>Periodevalget Alle står nu først, efterfulgt af I dag, 3 dage, 7 dage og 30 dage.</li><li>Styrelsesnyts kilder med bemærkninger eller få 2026-artikler er gennemgået og kildeopsætningen er justeret, hvor kontrollen viste mangler.</li><li>Administrations- og Servicestyrelsen er fjernet, fordi myndigheden ikke har et egentligt nyhedsarkiv; Styrelsesnyt har nu 77 aktive kilder.</li></ul>'
        '<strong>v7.1</strong><ul><li>Periodefilteret har nu valgene I dag og 3 dage ud over 7 dage, 30 dage og Alle.</li><li>I dag følger dansk kalenderdato, og alle periodevalg kan fortsat deles som en del af visningens URL.</li><li>Den afsluttende kildekontrol strammer sekventiel paginering og de officielle katalogkilder yderligere.</li></ul>'
        '<strong>v7.0.3</strong><ul><li>Styrelsesnyt understøtter nu de officielle GoBasic-, ListPage-, Next.js- og Drupal-kilder, så dynamiske nyhedsarkiver ikke længere fremstår tomme.</li><li>Kendte navigationssider frasorteres før artikelkontrollen, og datolæsning samt kilderuter er opdateret efter gennemgangen.</li><li>Regeringen.dk genopbygges med korrekt publiceringsdato og uden generelle metadata som artikelbeskrivelse. Fuld audit stopper sikkert, når den har passeret 1. januar 2026.</li></ul>'
        '<strong>v7.0.2</strong><ul><li>Banedanmarks gemte fejlkombination af rubrik, link og manchet genopbygges og kontrolleres fremover på artikelsiden.</li><li>En kilde med nul arkiverede artikler viser blot 0 i artikelkolonnen; nul i sig selv udløser ikke længere en bemærkning.</li></ul>'
        '<strong>v7.0.1</strong><ul><li>Forældede myndighedslinks og artikelstier er rettet efter officielle redesigns og domæneskift.</li><li>Banedanmarks aktuelle bane.dk-adresse og de nye nyhedsoversigter hos blandt andre DMI, Sundhedsstyrelsen og Rigsarkivet understøttes.</li></ul>'
        '<strong>v7.0</strong><ul><li>Styrelsesnyt er tilføjet som en selvstændig hovedside med egne kilder, eget arkiv, RSS-feed og lokale brugerindstillinger.</li>'
        '<li>Ministerienyt og Styrelsesnyt kan vælges direkte ved siden af hinanden i topbjælken.</li>'
        '<li>Dubletter samles inden for hver side, mens samme historie fortsat kan fremgå én gang på begge hovedsider.</li></ul>'
        '<strong>v6.3.1</strong><ul><li>Kulturministeriets synlige artikelmanchet prioriteres nu over ministeriets generelle metadata.</li>'
        '<li>Allerede gemte KUM-beskrivelser med den kendte organisationstekst heles ved en kontrolleret engangsopdatering.</li></ul>'
        '<strong>v6.3</strong>',
        1,
    )
    token = str(ui_config.get("google_site_verification", "")).strip()
    verification = f'<meta name="google-site-verification" content="{token}">' if re.fullmatch(r"[a-zA-Z0-9_-]{10,256}", token) else ""
    ministry_active = " active" if not agency_mode else ""
    agency_active = " active" if agency_mode else ""
    ministry_current = ' aria-current="page"' if not agency_mode else ""
    agency_current = ' aria-current="page"' if agency_mode else ""
    brand_navigation = (
        '<nav class="brand-nav" aria-label="Hovedsider">'
        f'<a class="brand-link{ministry_active}" href="{esc(ministry_href)}"{ministry_current}>Ministerienyt</a>'
        f'<a class="brand-link{agency_active}" href="{esc(agency_href)}"{agency_current}>Styrelsesnyt</a>'
        '</nav>'
    )
    return f'''<!doctype html>
<html lang="da"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">{robots_meta}{verification}<meta name="description" content="{esc(page_description)}">{social_meta}<meta name="theme-color" content="#5f1420"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="default"><title>{esc(page_title)}</title><link rel="alternate" type="application/rss+xml" title="{esc(site_name)} RSS" href="{feed_href}"><link rel="manifest" href="manifest.webmanifest"><link rel="apple-touch-icon" href="icon-192.png">
<style>{style}{reader_style}</style><noscript><style>.workbench,.controls,.toolbar,.period-row,.year-row,.mobile-dock,.copy-link,.share-article,#share-view,#new-summary,#about-contact-open{{display:none!important}}</style></noscript></head><body>
<div class="top"><div class="wrap">
  {brand_navigation}
  <div class="top-actions"><span id="updated-status" class="updated-status" data-updated="{esc(updated.isoformat())}" title="Senest opdateret {esc(fmt_datetime_da(updated))}">Opdateret {esc(fmt_datetime_da(updated))}</span>
    <span class="time-small" title="{esc(fmt_datetime_da(updated))}"><span>Opdateret </span><time datetime="{esc(updated.isoformat())}">{updated.astimezone(DK):%H:%M}</time></span>
  </div>
</div></div>
<header class="hero"><div class="wrap">
  <h1 class="sr-only">{esc(page_heading)}</h1>
  <div class="run-status"><span id="outage-status" class="outage-status" aria-live="polite" hidden></span><button type="button" class="text-button" id="reload-view" hidden>Genindlæs</button></div>
  <div class="controls" role="search">
    <div class="search-field"><label class="sr-only" for="search">Søg i nyheder</label><input id="search" type="search" placeholder="Søg i nyheder" aria-describedby="search-tip" aria-label="Søg i nyheder" autocomplete="off"></div><div class="source-field"><label class="sr-only" for="source">Kilde</label><select id="source">{''.join(options)}</select></div>
    <button id="new-only" class="filter-button" type="button" aria-pressed="false" aria-describedby="new-summary">Kun nye</button>
    <span id="new-summary" class="sr-only" aria-live="polite"></span>
    <button id="tools9" class="filter-button disclosure" type="button" aria-expanded="false" aria-controls="reader9" title="Del visning, hent CSV, vælg tema og følg nyheder">Mere</button>
  </div>
  <div class="toolbar">
    <div class="period-row" role="group" aria-label="Tidsperiode"><button class="period-button" type="button" data-days="" aria-pressed="true">Alle</button><button class="period-button" type="button" data-days="today" aria-pressed="false">I dag</button><button class="period-button" type="button" data-days="3" aria-pressed="false">3 dage</button><button class="period-button" type="button" data-days="7" aria-pressed="false">7 dage</button><button class="period-button" type="button" data-days="30" aria-pressed="false">30 dage</button></div>
    <button id="filters9" class="filter-button disclosure" type="button" aria-expanded="false" aria-controls="options9" title="Begge arkiver, gemte artikler, favoritter, emner, dato og type">Filtre</button>
    <div class="result-meta">
      <button type="button" class="text-button" id="reset-view" hidden>Nulstil filtre</button>
      <p id="count" aria-live="polite" aria-atomic="true">{len(entries)} artikler</p>
    </div>
  </div>
  <div id="active-filters" role="group" aria-label="Aktive filtre"></div>
  <div class="workbench">
<section id="options9" hidden aria-label="Flere søgefiltre">
<div class="tools personal">
  <label class="choice"><input type="checkbox" id="both">Begge arkiver</label>
  <label class="choice"><input type="checkbox" id="saved-only"><span id="save-count">Gemte</span></label>
  <details id="favorites-menu" class="favorites-menu"><summary id="favorites-summary">★ {esc(favorites_label)}</summary><div class="favorites-panel"><p class="favorites-help">{esc(favorites_help)}</p><button id="mine-only" class="filter-button mine-filter" type="button" aria-pressed="false">Vis kun mine</button><input type="search" id="find-favorite" aria-label="Søg blandt kilder" placeholder="Søg blandt kilder"><div class="favorites-grid">{favorite_checks}</div><div class="favorites-footer"><span id="favorites-count">0 valgt</span><button id="clear-favorites" class="text-button" type="button">Ryd valg</button></div></div></details><details id="topics-menu" class="favorites-menu topics-menu"><summary id="topics-summary">Mine emner</summary><div class="favorites-panel"><p class="favorites-help">Gem op til 20 emner adskilt med komma. De samme emner bruges på Ministerienyt og Styrelsesnyt.</p><form id="topics-form" class="topics-form"><label class="sr-only" for="topics-input">Mine emner</label><input id="topics-input" type="text" placeholder="Fx klima, Ukraine, arbejdsmiljø" autocomplete="off"><button class="filter-button" type="submit">Gem</button></form><div class="topics-actions"><button id="topics-only" class="filter-button" type="button" aria-pressed="false">Vis mine emner</button><button id="clear-topics" class="text-button" type="button">Ryd emner</button></div><div id="topics-preview" class="topics-preview" aria-live="polite">Ingen emner gemt</div></div></details>
</div>
<div class="year-row" {'hidden' if len(available_years) < 2 else ''} role="group" aria-label="År"><span>År:</span>{''.join(year_buttons)}</div>
<div class="tools dates"><label>Fra og med <input type="date" id="from-day" min="2026-01-01"></label>
<label>Til og med <input type="date" id="to-day" min="2026-01-01"></label>
<label>Type <select id="genre"><option value="">Alle typer</option><option>Nyhed</option><option>Pressemeddelelse</option><option>Rapport</option></select></label></div>
<p hidden id="cross-hint">Kilder fra begge arkiver vises. Samme historie kan optræde i begge. Mine favoritter gælder denne visning.</p>
<p id="search-tip">Alle ord skal være med, uanset rækkefølge. Brug “dansk økonomi” for en præcis frase og -skat for at udelade et ord.</p>
</section>
<section id="reader9" hidden aria-label="Værktøjer">
<div class="tools"><button id="share-view" aria-haspopup="dialog" class="filter-button share-view" type="button" title="Del eller kopiér den aktuelle filtrerede visning">Del visning</button><button id="csv" type="button">Hent resultater som CSV</button>
<label class="choice"><input type="checkbox" id="short-list">Kun overskrifter</label>
<button id="install-app" class="install-app" type="button" hidden>Installér app</button>
<label>Tema <select id="theme"><option value="auto">Følg enheden</option><option value="light">Lyst</option><option value="dark">Mørkt</option></select></label></div>
<p>Gemte artikler, emner og valg gemmes kun i denne browser. CSV-filen indeholder alle match, også dem du ikke har foldet ud.</p>
<h3>Følg med via RSS</h3>
<div class="tools"><select id="rss-pick" aria-label="Vælg RSS-kilde eller emne"><option value="feed.xml">Hele denne visning</option></select>
<a href="feed.xml" id="rss-url" target="_blank" rel="noopener">Åbn RSS</a>
<button id="copy-rss" type="button">Kopiér RSS-link</button><button type="button" id="opml">Hent mine kilder (OPML)</button></div>
<p>Vælg en kilde eller et fast emne fra denne visning. Importér OPML i din RSS-læser for at følge alle dine favoritkilder herfra.</p>
<h3>Beskeder i browseren</h3>
<button id="notify9" type="button" aria-pressed="false">Slå beskeder til</button>
<p id="notify-info">Få besked om nye artikler fra dine valgte favoritter eller om dine gemte emner, mens denne visning er åben. Kræver browserens tilladelse. Enheder i dvale kan forsinke beskeder.</p>
</section>
<p id="setting-status" role="status"></p><p id="cross-status" role="status"></p>
</div>

</div></header>
<main class="wrap"><noscript><p>JavaScript er slået fra. Du kan læse de indlæste nyheder og åbne <a href="{feed_href}">hele RSS-feedet</a>.</p></noscript>
<div class="coverage-notice" id="archive-notice" role="status" hidden><span></span> <button type="button" id="retry-archive" class="text-button">Prøv igen</button></div><section class="list" id="list" aria-label="Nyheder">{''.join(cards)}</section><button id="load-more" class="load-more" type="button" hidden>Vis flere nyheder</button><div class="empty" id="empty">Ingen nyheder matcher dit filter.</div><details class="sources" id="sources"><summary>Kilder og dækning <span class="source-count">({esc(source_count_label)}{esc(source_warning_label)})</span></summary><div class="sources-content">{incident_html}<p>{esc(dedup_explanation)} Kolonnen “Indhold” viser de artikeltyper, der findes i arkivet. “OK” betyder, at kilden kunne hentes. “Gemt” og “Afventer” viser seneste vellykkede hentning, hvis tidspunktet kendes. “Forsinket” og “Bemærkning” angiver vedvarende eller væsentlige problemer. “Arkiv” er en ophørt kilde.</p><div class="table-wrap"><table><thead><tr><th>Kilde</th>{source_table_parent_header}<th>Indhold</th><th>Artikler</th><th>Status</th><th>Fundet via</th><th>Bemærkning</th></tr></thead><tbody>{''.join(source_rows)}</tbody></table></div></div></details></main>
<footer><div class="wrap"><div class="footer-row footer-about"><span class="footer-about-long">{esc(footer_about)}</span><span class="footer-about-short">{esc(footer_about_mobile)}</span></div><div class="footer-row footer-meta"><a href="{feed_href}">RSS-feed</a><span class="footer-sep" aria-hidden="true">·</span>{about_contact_button}<span class="footer-sep" aria-hidden="true">·</span>{changelog_html}{visit_counter_html}</div></div></footer>
{about_contact_dialog}
<dialog id="share-dialog" aria-labelledby="share-heading" aria-describedby="share-detail">
<form method="dialog"><h2 id="share-heading">Del</h2><button aria-label="Luk deling">Luk</button></form>
<p id="share-detail"></p>
<input id="share-address" type="text" readonly aria-label="Link til deling">
<div class="share-options">
<button type="button" id="share-copy">Kopiér link</button><button type="button" id="share-device" hidden>Del via enhed</button>
<a id="share-email">E-mail</a><a id="share-linkedin" aria-label="Del på LinkedIn (åbner i ny fane)" target="_blank" rel="noopener noreferrer">LinkedIn</a>
</div><div role="status" id="share-message"></div></dialog>
<button id="back-to-top" class="back-to-top" type="button" aria-label="Til toppen" title="Til toppen" hidden>↑</button>
<nav class="mobile-dock" aria-label="Hurtige handlinger"><button id="mobile-search" type="button"><span>⌕</span>Søg</button><button id="mobile-new" type="button"><span>Nye</span>Kun nye</button><button id="mobile-favorites" type="button"><span>★</span>Mine</button></nav>
<script>{script}</script>
{structured_data}
{goatcounter_html}
</body></html>'''


def load_previous_health(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("sources", []) if isinstance(payload, dict) else []
        return {str(row.get("name", "")): row for row in rows if isinstance(row, dict) and row.get("name")}
    except Exception:
        return {}


def health_payload(statuses: list[SourceStatus], items: list[Item], previous: dict[str, dict], display_count: int) -> dict:
    counts = Counter(item.source for item in items)
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for status in statuses:
        status.archived_items = counts.get(status.name, 0)
        raw = asdict(status)
        raw.pop("excluded_genres", None)
        raw["methods"] = list(dict.fromkeys(raw.get("methods") or []))
        crawl_ok = source_crawl_ok(status)
        ok = source_health_ok(status)
        previous_row = previous.get(status.name, {})
        raw["crawl_ok"] = crawl_ok
        raw["ok"] = ok
        raw["last_checked_at"] = previous_row.get("last_checked_at") if status.retired_from else now
        raw["last_successful_at"] = now if crawl_ok else previous_row.get("last_successful_at")
        rows.append(raw)
    runner = os.getenv("MINISTERIENYT_CRAWL_RUNNER", "")
    active_count = sum(not row.get("retired_from") for row in rows)
    failed_count = sum(not row.get("retired_from") and not row["crawl_ok"] for row in rows)
    return {
        "version": APP_VERSION,
        "updated_at": now,
        "archive_start": ARCHIVE_START.date().isoformat(),
        "total_archive_items": len(items),
        "display_items_after_deduplication": display_count,
        "source_count": len(statuses),
        "healthy_sources": sum(1 for row in rows if row.get("ok")),
        "active_source_count": active_count,
        "unreachable_sources": failed_count,
        "coverage_degraded": broad_failure(failed_count, active_count),
        "crawl_runner": runner if runner in RUNNERS else "",
        "crawl_slot": os.getenv("MINISTERIENYT_SLOT", ""),
        "crawl_slot_retry": os.getenv("MINISTERIENYT_SLOT_RETRY", "") == "true",
        "retired_source_count": sum(1 for row in rows if row.get("retired_from")),
        "unusually_silent_sources": sum(1 for row in rows if row.get("silence_warning")),
        "sources": rows,
    }


def diagnostics_payload(
    statuses: list[SourceStatus],
    items: list[Item],
    display_entries: list[DisplayEntry],
    duplicates_merged: int,
    elapsed_seconds: float,
    sources: list[dict] | None = None,
) -> dict:
    source_lookup = {source["name"]: source for source in (sources or [])}
    rejected = list(REJECTED_CANDIDATES.values())
    rejected_by_source: dict[str, Counter] = {}
    for entry in rejected:
        rejected_by_source.setdefault(str(entry.get("source", "")), Counter())[str(entry.get("reason", "unknown"))] += 1
    items_by_source: dict[str, list[Item]] = {}
    for item in items:
        items_by_source.setdefault(item.source, []).append(item)

    rows = []
    for status in statuses:
        source_items = sorted(items_by_source.get(status.name, []), key=lambda item: item.published, reverse=True)
        reasons = rejected_by_source.get(status.name, Counter())
        latest = source_items[0] if source_items else None
        rejected_count = sum(reasons.values())
        crawl_decisions = rejected_count + max(0, int(status.fresh_items or 0))
        rejection_rate = round(rejected_count / crawl_decisions, 3) if crawl_decisions else 0.0
        consistency_rows = source_content_consistency_warnings(source_items)
        consistency_count = len(consistency_rows)
        consistency_samples = [
            {"title": item.title, "url": item.url, "flags": flags}
            for item, flags in consistency_rows[:5]
        ]
        quality_flags = list(status.quality_flags or [])
        if rejection_rate >= 0.75 and rejected_count >= 5:
            quality_flags.append(
                f"{rejected_count} kandidater blev frasorteret ({round(rejection_rate * 100)} % af crawlens afgørelser)."
            )
        configured_mismatch_threshold = source_lookup.get(status.name, {}).get(
            "content_consistency_review_threshold"
        )
        try:
            mismatch_threshold = max(1, int(configured_mismatch_threshold))
        except (TypeError, ValueError):
            mismatch_threshold = max(2, int(len(source_items) * 0.1))
        if consistency_count >= mismatch_threshold:
            quality_flags.append(
                f"{consistency_count} arkivposter bør stikprøvekontrolleres for rubrik, manchet eller link."
            )
        quality_flags = list(dict.fromkeys(quality_flags))
        candidate_volume_warning = any(
            flag.startswith("Kandidatniveauet er ") for flag in quality_flags
        )
        quality_score = 100
        if status.self_test == "fail":
            quality_score -= 40
        elif status.self_test == "warn":
            quality_score -= 20
        if candidate_volume_warning:
            quality_score -= 20
        if rejection_rate >= 0.75 and rejected_count >= 5:
            quality_score -= 15
        if consistency_count >= mismatch_threshold:
            quality_score -= 15
        if status.silence_warning:
            quality_score -= 10
        quality_score = max(0, quality_score)
        rows.append({
            "name": status.name,
            "source": status.name,
            "crawl_ok": source_crawl_ok(status),
            "self_test": status.self_test,
            "self_test_notes": status.self_test_notes or [],
            "health_ok": source_health_ok(status),
            "unusual_silence": status.silence_warning,
            "days_since_last_publication": status.days_since_last_publication,
            "median_publication_gap_days": status.median_publication_gap_days,
            "silence_threshold_days": status.silence_threshold_days,
            "expected_articles_30_days": status.expected_articles_30_days,
            "expected_candidate_count": status.expected_candidate_count,
            "candidate_volume_ratio": status.candidate_volume_ratio,
            "candidate_volume_warning": candidate_volume_warning,
            "crawl_seconds": status.crawl_seconds,
            "listing_pages": status.listing_pages,
            "sitemap_files": status.sitemap_files,
            "article_candidates": status.article_candidates,
            "article_fetches": status.article_fetches,
            "known_candidates_skipped": status.known_candidates_skipped,
            "retry_attempts": status.retry_attempts,
            "historical_pages_skipped": status.historical_pages_skipped,
            "historical_scan_performed": status.historical_scan_performed,
            "fast_mode": status.fast_mode,
            "pagination_limited": status.pagination_limited,
            "sitemap_scan_performed": status.sitemap_scan_performed,
            "sitemap_skipped_by_cache": status.sitemap_skipped_by_cache,
            "fresh_items": status.fresh_items,
            "accepted_from_current_crawl": status.fresh_items,
            "date_pattern_warning": status.date_pattern_warning,
            "redirects": status.redirects or [],
            "unexpected_redirects": status.unexpected_redirects or [],
            "rejected_during_current_crawl": rejected_count,
            "rejection_rate": rejection_rate,
            "rejection_reasons": dict(sorted(reasons.items())),
            "content_consistency_warnings": consistency_count,
            "content_consistency_samples": consistency_samples,
            "quality_score": quality_score,
            "quality_flags": quality_flags,
            "review_recommended": bool(
                status.self_test in {"warn", "fail"} or quality_flags
            ),
            "archive_items": len(source_items),
            "methods": list(dict.fromkeys(status.methods or [])),
            "errors": status.errors or [],
            "latest_article": ({
                "title": latest.title,
                "url": latest.url,
                "published": latest.published.astimezone(timezone.utc).isoformat(),
            } if latest else None),
        })

    all_reason_counts = Counter(str(entry.get("reason", "unknown")) for entry in rejected)
    review_count = sum(1 for row in rows if row.get("review_recommended"))
    return {
        "version": APP_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "Intern kvalitetsrapport fra seneste crawl. Filen publiceres ikke via GitHub Pages.",
        "runtime_seconds": round(elapsed_seconds, 3),
        "archive_items": len(items),
        "display_items_after_deduplication": len(display_entries),
        "duplicates_merged": duplicates_merged,
        "article_candidates": sum(status.article_candidates for status in statuses),
        "accepted_from_current_crawl": sum(status.fresh_items for status in statuses),
        "rejected_during_current_crawl": len(rejected),
        "rejection_reasons": dict(sorted(all_reason_counts.items())),
        "source_count": len(statuses),
        "healthy_sources": sum(1 for status in statuses if source_health_ok(status)),
        "unusually_silent_sources": sum(1 for status in statuses if status.silence_warning),
        "sources_recommended_for_review": review_count,
        "sources": rows,
    }


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def _point_segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if not length_sq:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    qx, qy = ax + t * dx, ay + t * dy
    return ((px - qx) ** 2 + (py - qy) ** 2) ** 0.5


def pwa_icon_png(size: int) -> bytes:
    background = (95, 20, 32, 255)
    foreground = (255, 255, 255, 255)
    segments = [
        (0.22, 0.76, 0.22, 0.24),
        (0.22, 0.24, 0.50, 0.56),
        (0.50, 0.56, 0.78, 0.24),
        (0.78, 0.24, 0.78, 0.76),
    ]
    stroke = 0.055
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        ny = (y + 0.5) / size
        for x in range(size):
            nx = (x + 0.5) / size
            pixel = foreground if any(
                _point_segment_distance(nx, ny, *segment) <= stroke for segment in segments
            ) else background
            raw.extend(pixel)
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return signature + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _png_chunk(b"IEND", b"")


def generate_pwa_assets(site_dir: Path, ui_config: dict | None = None) -> None:
    ui_config = ui_config or {}
    site_name = clean_text(str(ui_config.get("site_name", "Ministerienyt"))) or "Ministerienyt"
    page_description = clean_text(str(ui_config.get(
        "page_description",
        "Samlet overblik over officielle nyheder fra danske ministerier og Regeringen.dk.",
    )))
    storage_namespace = re.sub(
        r"[^a-z0-9-]+", "-", str(ui_config.get("storage_namespace", site_name)).casefold()
    ).strip("-") or "ministerienyt"
    site_dir.mkdir(parents=True, exist_ok=True)
    asset = "styrelsesnyt-deling.png" if ui_config.get("site_kind") == "agencies" else "ministerienyt-deling.png"
    (site_dir / "deling.png").write_bytes(Path(__file__).with_name(asset).read_bytes())
    manifest = {
        "name": site_name,
        "short_name": site_name,
        "description": page_description,
        "id": "./",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#f4f6f7",
        "theme_color": "#5f1420",
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    (site_dir / "manifest.webmanifest").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (site_dir / "icon-192.png").write_bytes(pwa_icon_png(192))
    (site_dir / "icon-512.png").write_bytes(pwa_icon_png(512))
    service_worker = r'''const CACHE = '{namespace}-v{version}';
const CACHE_PREFIX = '{namespace}-v';
const ROOT = new URL(self.registration.scope).pathname;
const SHELL = ['./', './manifest.webmanifest', './icon-192.png', './icon-512.png'];
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key.startsWith(CACHE_PREFIX) && key !== CACHE).map(key => caches.delete(key)))).then(() => self.clients.claim()));
});
async function networkFirst(request, key, year) {
  let response;
  try {
    response = await fetch(request);
    if (!response.ok) throw new Error('HTTP ' + response.status);
    if (year) {
      const data = await response.clone().json();
      if (data.year !== year || !Array.isArray(data.items) || !data.items.length ||
          data.items.length !== data.count || new Set(data.items.map(r => r.id)).size !== data.count ||
          !data.items.every(r => r.id && r.title && r.sources && r.search && Number.isFinite(Date.parse(r.published)) &&
            /^https?:\/\//i.test(r.url) && (!r.also || r.also.every(other => /^https?:\/\//i.test(other.url))))) {
        throw new Error('Ugyldigt arkiv');
      }
    } else {
      const text = await response.clone().text();
      if (!text.includes('id="updated-status"') || !text.includes('</html>')) throw new Error('Ugyldig side');
    }
    try {
      const cache = await caches.open(CACHE);
      await cache.put(key, response.clone());
    } catch (error) { /* Lagerplads må ikke blokere en gyldig visning. */ }
    return response;
  } catch (error) {
    const saved = await caches.match(key, {cacheName: CACHE});
    if (saved && year) {
      const headers = new Headers(saved.headers);
      headers.set('X-Saved-Archive', '1');
      return new Response(saved.body, {headers});
    }
    if (saved) return saved;
    if (response && !response.ok) return response;
    return Response.error();
  }
}
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(self.clients.openWindow(self.registration.scope));
});
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith(ROOT)) return;
  const relative = url.pathname.slice(ROOT.length);
  if (event.request.mode === 'navigate' && (relative === '' || relative === 'index.html')) {
    event.respondWith(networkFirst(event.request, './', 0));
    return;
  }
  const archive = relative.match(/^archive\/(\d{4})\.json$/);
  if (archive) {
    event.respondWith(networkFirst(event.request, event.request, Number(archive[1])));
    return;
  }
  if (/^(?:manifest\.webmanifest|icon-192\.png|icon-512\.png)$/.test(relative)) {
    event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request).then(response => {
      const copy = response.clone();
      caches.open(CACHE).then(cache => cache.put(event.request, copy));
      return response;
    })));
  }
});
'''.replace("{namespace}", storage_namespace).replace("{version}", APP_VERSION)
    (site_dir / "service-worker.js").write_text(service_worker, encoding="utf-8")



def load_site_config(path: Path) -> dict:
    defaults = {
        "site_name": "Ministerienyt",
        "site_kind": "ministries",
        "page_heading": "Nyheder fra danske ministerier",
        "page_description": "Samlet arkiv over officielle nyheder fra danske ministerier og Regeringen.dk siden 1. januar 2026.",
        "rss_title": "Ministerienyt – nyheder fra danske ministerier og Regeringen.dk",
        "rss_description": "Samlet arkiv med officielle nyheder og pressemeddelelser fra 1. januar 2026.",
        "favorites_label": "Mine ministerier",
        "favorites_help": "Vælg ministerier nedenfor. Brug derefter knappen til kun at vise deres nyheder.",
        "storage_namespace": "ministerienyt",
        "ministerienyt_href": "./",
        "styrelsesnyt_href": "styrelsesnyt/",
        "noindex": False,
        "goatcounter_code": "",
        "page_size": DEFAULT_PAGE_SIZE,
        "late_discovery_grace_days": DEFAULT_LATE_DISCOVERY_GRACE_DAYS,
        "stalled_after_hours": DEFAULT_STALLED_AFTER_HOURS,
        "historical_scan_hours": DEFAULT_HISTORICAL_SCAN_HOURS,
        "sitemap_scan_hours": DEFAULT_SITEMAP_SCAN_HOURS,
        "fast_listing_pages": DEFAULT_FAST_LISTING_PAGES,
        "deep_listing_pages": DEFAULT_DEEP_LISTING_PAGES,
        "source_retry_attempts": DEFAULT_SOURCE_RETRY_ATTEMPTS,
        "source_retry_wait_seconds": DEFAULT_SOURCE_RETRY_WAIT_SECONDS,
        "alert_after_failures": DEFAULT_ALERT_AFTER_FAILURES,
        "footer_about": "Ministerienyt samler links til officielle kilder · Artikler åbner hos udgiveren.",
        "footer_about_mobile": "Ministerienyt · officielle kilder · artikler åbner hos udgiveren",
    }
    if not path.exists():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            defaults.update(raw)
    except Exception as exc:
        print(f"Advarsel: kunne ikke læse {path}: {exc}", file=sys.stderr)
    return defaults


def load_sources_config(path: Path) -> list[dict]:
    """Læs både den oprindelige kildeliste og en liste med fælles standarder."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        sources = raw
    elif isinstance(raw, dict) and isinstance(raw.get("sources"), list):
        defaults = raw.get("defaults", {}) if isinstance(raw.get("defaults"), dict) else {}
        sources = [{**defaults, **source} for source in raw["sources"] if isinstance(source, dict)]
    else:
        raise ValueError(f"{path} skal indeholde en kildeliste eller et objekt med feltet 'sources'.")
    sources = [expand_source_archive_years(source) for source in sources]
    if not sources:
        raise ValueError(f"{path} indeholder ingen kilder.")
    names = [clean_text(str(source.get("name", ""))) for source in sources]
    if any(not name for name in names):
        raise ValueError(f"{path} indeholder en kilde uden navn.")
    if len(names) != len(set(names)):
        raise ValueError(f"{path} indeholder dublerede kildenavne.")
    for source in sources:
        for field in ("article_url_regex", "article_exclude_regex"):
            article_url_regex = clean_text(str(source.get(field, "")))
            if not article_url_regex:
                continue
            try:
                re.compile(article_url_regex)
            except re.error as exc:
                raise ValueError(
                    f"{path} har ugyldigt {field} for {source.get('name')}: {exc}"
                ) from exc
    return sources


def network_targets(payload: dict) -> set[str]:
    """Afgræns en ekstra hentning til forbindelsesudfald, aldrig HTTP- eller indholdsfejl."""
    active = [r for r in payload["sources"] if not r.get("retired_from")]
    failed = [SourceStatus(**{k: v for k, v in r.items() if k in SourceStatus.__dataclass_fields__})
              for r in active if r.get("crawl_ok") is False]
    dns = {s.name for s in failed if needs_dns_recovery(s)}
    network = dns | {s.name for s in failed if connection_timeout(s)}
    # Flere uafhængige værter tyder på et fælles netproblem på runneren.
    hosts = set()
    for failure in failed:
        if failure.name in network:
            match = re.search(r"host=['\"]([^'\"]+)", " ".join(failure.errors or []))
            host = match[1] if match else urlparse(failure.home_url).hostname
            if host:
                hosts.add(host.lower().removeprefix("www."))
    if len(hosts) >= 4 or broad_failure(len(network), len(active)):
        return network
    # Små grupper kan være utilgængelige i timevis fra ét net. Tæl forskellige
    # opdateringstidspunkter, ikke genforsøg inden for samme tidsrum.
    targets = {s.name for s in failed if s.name in network and (s.issue_slots or 0) >= 2}
    if payload.get("crawl_runner", "").startswith("macos-"):
        targets.update(dns)
    return targets


def recover_network(sources, known_urls, previous, first):
    targets = network_targets(first)
    names = [s["name"] for s in sources]
    if not targets or names != [r["name"] for r in first["sources"]]:
        raise ValueError("Ingen gyldig reservehentning til denne kildeliste.")
    selected = [s for s in sources if s["name"] in targets]
    fresh, retried = collect_fresh_items(selected, known_urls, previous, fast=True)
    improved = {s.name: s for s in retried if s.name in targets and source_crawl_ok(s)
                and not s.unexpected_redirects and not s.public_site_warning}
    statuses = []
    for row in first["sources"]:
        name = row["name"]
        if name in improved:
            status = improved[name]
            status.recovery_errors = (row.get("errors") or [])[:3] + (status.recovery_errors or [])
            status.recovery_outcome = "recovered"
        else:
            status = SourceStatus(**{k: v for k, v in row.items() if k in SourceStatus.__dataclass_fields__})
        statuses.append(status)
    return [item for item in fresh if item.source in improved], statuses, set(improved)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recover-network", action="store_true")
    parser.add_argument("--sources", default="sources.json")
    parser.add_argument("--archive", default="archive.json")
    parser.add_argument("--rss-output", default="site/feed.xml")
    parser.add_argument("--html-output", default="site/index.html")
    parser.add_argument("--health-output", default="health.json")
    parser.add_argument("--diagnostics-output", default="diagnostics.json")
    parser.add_argument("--diagnostics-html", default="diagnostics.html")
    parser.add_argument("--source-state", default="source_state.json")
    parser.add_argument("--alerts-output", default="alerts.json")
    parser.add_argument("--source-audit-output", default="source_audit.json")
    crawl_mode = parser.add_mutually_exclusive_group()
    crawl_mode.add_argument("--fast", action="store_true")
    crawl_mode.add_argument("--full-audit", action="store_true")
    parser.add_argument("--status-output", default="")  # bagudkompatibel kopi, hvis ønsket
    parser.add_argument("--rejected-log", default="rejected_candidates.json")
    parser.add_argument("--config", default="site_config.json")
    parser.add_argument("--site-url", default="https://example.invalid/")
    parser.add_argument("--feed-url", default="")
    args = parser.parse_args()

    started = time.monotonic()
    REJECTED_CANDIDATES.clear()
    sources_path = Path(args.sources)
    sources = load_sources_config(sources_path)
    source_lookup = {source["name"]: source for source in sources}
    allowed_sources = set(source_lookup)
    config = load_site_config(Path(args.config))
    RUNTIME_CONFIG.clear()
    RUNTIME_CONFIG.update(config)
    source_state_path = Path(args.source_state)
    previous_source_state = load_source_state(source_state_path)
    previous_source_rows = previous_source_state.get("sources", {}) if isinstance(previous_source_state, dict) else {}
    archive_path = Path(args.archive)
    existing, archive_version = load_archive(archive_path, allowed_sources)
    original_archive_signature = archive_signature(existing)
    repairs_path = Path(__file__).with_name("article_text_repairs.json")
    existing = repair_archive_text(existing, repairs_path)
    refresh_sources = {
        source["name"] for source in sources
        if int(source.get("refresh_before_schema", 0) or 0) > archive_version
    }
    if refresh_sources:
        print(
            "Kontrolleret schema-genopbygning for: " + ", ".join(sorted(refresh_sources)) +
            ". Det gamle arkiv bevares, indtil den nye crawl består selvtesten.",
            file=sys.stderr,
        )
        for source in sources:
            if source["name"] in refresh_sources and source.get("full_audit_on_refresh"):
                source["_full_audit_on_refresh"] = True
    known_urls = {
        canonical_url(item.url) for item in existing
        if (
            item.source not in refresh_sources
            and not is_generic_item_title(item.title, item.source)
            and canonical_url(item.url)
        )
    }
    print(f"Eksisterende arkiv: {len(existing)} artikler.", file=sys.stderr)

    first = None
    if args.recover_network:
        first = json.loads(Path(args.health_output).read_text(encoding="utf-8"))
        if not args.fast or not os.getenv("MINISTERIENYT_SLOT") or first["crawl_slot"] != os.getenv("MINISTERIENYT_SLOT"):
            raise ValueError("Reservehentning kræver samme tidsrum.")
        fresh, statuses, improved = recover_network(sources, known_urls, previous_source_rows, first)
        if not improved:
            print("Ingen forbedring; den oprindelige visning bevares.")
            return 0
        refresh_sources.clear()
        for row in json.loads(Path(args.rejected_log).read_text(encoding="utf-8"))["rejected"]:
            key = (row["source"], canonical_url(row["url"]) or row["url"], row["reason"])
            REJECTED_CANDIDATES.setdefault(key, row)
    else:
        fresh, statuses = collect_fresh_items(
            sources, known_urls, previous_source_rows,
            fast=bool(args.fast), full_audit=bool(args.full_audit),
        )
    save_rejection_log(Path(args.rejected_log))
    print(f"Afvisningslog: {len(REJECTED_CANDIDATES)} kandidater.", file=sys.stderr)
    safe_existing, safe_fresh = prepare_refresh_merge(existing, fresh, statuses, refresh_sources)
    merged = merge_archive(safe_existing, safe_fresh)
    if not merged:
        print("Ingen artikler kunne findes, og arkivet er tomt. Output blev ikke overskrevet.", file=sys.stderr)
        return 2

    annotate_silence_warnings(statuses, merged)

    if (not archive_path.exists() or archive_version < ARCHIVE_SCHEMA_VERSION
            or original_archive_signature != archive_signature(merged)):
        save_archive(archive_path, merged)
        print(f"Arkivet blev opdateret: {len(merged)} artikler.", file=sys.stderr)
    else:
        print("Arkivet er uændret.", file=sys.stderr)

    display_entries = deduplicate_for_display(merged)
    duplicates_merged = len(merged) - len(display_entries)
    print(f"Dubletkontrol: {duplicates_merged} kildedubletter samlet.", file=sys.stderr)

    rss_output = Path(args.rss_output)
    html_output = Path(args.html_output)
    health_output = Path(args.health_output)
    diagnostics_output = Path(args.diagnostics_output)
    diagnostics_html_output = Path(args.diagnostics_html)
    alerts_output = Path(args.alerts_output)
    source_audit_output = Path(args.source_audit_output)
    for output in (rss_output, html_output, health_output, diagnostics_output, diagnostics_html_output, alerts_output, source_audit_output, source_state_path):
        output.parent.mkdir(parents=True, exist_ok=True)

    checked = statuses if first is None else [s for s in statuses if s.name in improved]
    publication_policy(checked, previous_source_rows, datetime.now(timezone.utc),
                       os.getenv("MINISTERIENYT_SLOT", ""))
    previous_health = load_previous_health(health_output)
    health = health_payload(statuses, merged, previous_health, len(display_entries))
    if first is not None:
        # Ingen kunstig fornyelse af kilde- eller sidetid, ingen dobbelttælling.
        health["sources"] = [row if row["name"] in improved else previous_health[row["name"]]
                             for row in health["sources"]]
        for key in ("updated_at", "crawl_runner", "crawl_slot", "crawl_slot_retry"):
            health[key] = first[key]
        health["recovery_runner"] = os.environ.get("MINISTERIENYT_CRAWL_RUNNER", "")
        health["network_recovered"] = sorted(improved)
    health_output.write_text(json.dumps(health, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.status_output:
        status_output = Path(args.status_output)
        status_output.parent.mkdir(parents=True, exist_ok=True)
        status_output.write_text(json.dumps(health, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    presentation_at = datetime.now(timezone.utc)
    _, _, display_lookup, _ = source_presentation(sources, statuses, config, presentation_at)
    data_updated_at = datetime.fromisoformat(health["updated_at"])
    rss_output.write_bytes(build_rss(display_entries, args.site_url, args.feed_url, display_lookup, config, updated_at=data_updated_at))
    archive_shards = write_archive_shards(html_output.parent, display_entries, display_lookup)
    write_reader_assets(html_output.parent, display_entries, display_lookup, archive_shards, args.site_url, config, data_updated_at)
    html_output.write_text(
        build_html(
            display_entries, args.feed_url or "feed.xml", sources, statuses,
            site_url=args.site_url,
            noindex=bool(config.get("noindex")),
            goatcounter_code=str(config.get("goatcounter_code", "")),
            ui_config=config,
            archive_shards=archive_shards,
            presentation_at=presentation_at,
            updated_at=data_updated_at,
        ),
        encoding="utf-8",
    )
    robots = "User-agent: *\nDisallow: /\n" if config.get("noindex") else "User-agent: *\nAllow: /\n"
    (html_output.parent / "robots.txt").write_text(robots, encoding="utf-8")
    generate_pwa_assets(html_output.parent, config)

    elapsed = time.monotonic() - started
    diagnostics = diagnostics_payload(
        statuses, merged, display_entries, duplicates_merged, elapsed, sources
    )
    diagnostics_output.write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    new_source_state = update_source_state(previous_source_state, checked)
    if first is not None:
        new_source_state["sources"] = {**previous_source_rows, **new_source_state["sources"]}
    source_state_path.write_text(json.dumps(new_source_state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    alerts = alerts_payload(new_source_state, statuses)
    alerts_output.write_text(json.dumps(alerts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    current_audit = source_audit_payload(sources, statuses, full_audit=bool(args.full_audit))
    if args.full_audit or not source_audit_output.exists():
        audit = current_audit
        source_audit_output.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        try:
            audit = json.loads(source_audit_output.read_text(encoding="utf-8"))
        except Exception:
            audit = current_audit
    site_name = clean_text(str(config.get("site_name", "Ministerienyt"))) or "Ministerienyt"
    if not args.fast:
        # Teknisk sammenligning: en afvigelse kan også være en legitim frasortering.
        published_urls = {canonical_url(it.url) for it in merged}
        comparisons = []
        for st in statuses:
            sample = st.listing_sample or []
            if sample or st.quality_flags or st.unexpected_redirects or not source_crawl_ok(st):
                comparisons.append(dict(source=st.name, sampled=len(sample),
                    not_in_archive=[u for u in sample if canonical_url(u) not in published_urls],
                    checks=[*(st.quality_flags or []), *(st.unexpected_redirects or []), *(st.self_test_notes or [])]))
        audit["monitoring"] = dict(checked_at=presentation_at.isoformat(), coverage=comparisons,
                                   links=sample_links(sources, merged, presentation_at.astimezone(DK).date(), args.full_audit))
        source_audit_output.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    diagnostics_html = build_diagnostics_html(diagnostics, alerts, audit)
    if site_name != "Ministerienyt":
        diagnostics_html = diagnostics_html.replace("Ministerienyt", site_name)
    diagnostics_html_output.write_text(diagnostics_html, encoding="utf-8")

    covered = sum(1 for source in sources if any(item.source == source["name"] for item in merged))
    silent = sum(1 for status in statuses if status.silence_warning)
    print(
        f"Færdig: {len(merged)} arkivposter / {len(display_entries)} viste historier fra "
        f"{covered}/{len(sources)} kilder. Usædvanligt stille: {silent}. Kørselstid: {elapsed / 60:.1f} min.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
