#!/usr/bin/env python3
"""Små regressionstests for de kilde-layouts, der tidligere har givet fejl."""
import sys
import types
import unittest
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

try:
    import feedparser  # noqa: F401
except ImportError:  # gør filen testbar i offline udviklingsmiljøer
    sys.modules["feedparser"] = types.SimpleNamespace(parse=lambda content: types.SimpleNamespace(entries=[]))

from bs4 import BeautifulSoup
import ministerier_nyheder as m
import update_gate as gate


class ArticleTextEncodingTests(unittest.TestCase):
    def test_utf8_without_http_charset_and_legacy_html(self):
        body = "<h1>Ørum og Ålbæk får hjælp – igen</h1>"
        for encoding, expected_charset in (("utf-8", ""), ("iso-8859-1", "; charset=iso-8859-1")):
            with self.subTest(encoding=encoding):
                title = body.replace("–", "-") if encoding == "iso-8859-1" else body
                response = m.requests.Response()
                response._content = title.encode(encoding)
                response.headers["Content-Type"] = "text/html" + expected_charset
                response.encoding = m.requests.utils.get_encoding_from_headers(response.headers)
                self.assertEqual(m.html_soup(response).h1.get_text(), title[4:-5])

    def test_repairs_only_match_old_values_and_keep_identity(self):
        import hashlib
        url = "https://example.dk/nyheder/verificeret-rubrik"
        stamp = datetime(2026, 11, 17, tzinfo=timezone.utc)
        seen = datetime(2026, 11, 19, tzinfo=timezone.utc)
        old = m.Item("Kilde", "Nyheder fra Ã\x98rum", url, stamp, "Kildens værdi er allerede rettet.", "a-old", seen)
        payload = {m.canonical_url(url): {
            "title": [hashlib.sha256(old.title.encode()).hexdigest(), "Nyheder fra Ørum"],
            "description": [hashlib.sha256(b"a stale previous value").hexdigest(), "Skal ikke bruges."],
        }}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "repairs.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            [current] = m.repair_archive_text([old], path)
            self.assertEqual(m.repair_archive_text([current], path), [current])
        self.assertEqual(current, m.replace(old, title="Nyheder fra Ørum"))


class CoverageRecoveryTests(unittest.TestCase):
    def test_finanstilsynet_article_header_when_listing_date_missing(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json"))
                      if s["name"] == "Finanstilsynet")
        heading = '<h1 class="heading">Nyt fra kapitalmarkedsområdet – december 2026</h1>'
        stamp = ('<span class="datetime datetime-to-locale" data-date="2026-12-17T13:00:47Z">'
                 '17-12-2026</span>')
        def date(html):
            return m.date_from_soup(BeautifulSoup(html, "html.parser"), source)
        self.assertEqual(date(heading + stamp), datetime(2026, 12, 17, 13, 0, 47, tzinfo=timezone.utc))
        self.assertIsNone(date(heading + '<p>Se også</p>' + stamp))
        self.assertIsNone(m.date_from_soup(BeautifulSoup(heading + stamp, "html.parser"), {}))
        self.assertIsNone(date(heading + stamp.replace("2026-12-17", "2099-12-17")))
        meta = '<meta property="article:published_time" content="2026-12-16T08:00:00Z">'
        self.assertEqual(date(meta + heading + stamp), datetime(2026, 12, 16, 8, tzinfo=timezone.utc))

    def test_corrected_travel_circular_stays_current_in_both_orders(self):
        source = "Medarbejder- og Kompetencestyrelsen"
        original = m.Item(source, "Cirkulære om satsregulering pr. 1. januar 2027 for tjenesterejser",
                          m.MEDST_086, datetime(2026, 12, 16, tzinfo=timezone.utc), article_id="gemt")
        corrected = m.replace(original, url=m.MEDST_088, published=original.published+m.timedelta(days=1),
                              article_id="rettet")
        for saved in (original, m.replace(original, url=m.MEDST_088)):
            for entries in ([corrected, original], [original, corrected]):
                [row] = m.merge_archive([saved], entries)
                self.assertEqual((row.article_id, row.published, row.url), ("gemt", corrected.published, corrected.url))
                self.assertEqual(m.canonical_url(original.url), m.canonical_url(row.url))

    def test_naturstyrelsen_fussingoe_moves_keep_identity_without_importing_local_news(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json"))
                      if s["name"] == "Naturstyrelsen")
        for slug in ("julerute-i-naturnationalpark-fussingoe",
                     "vandreruter-og-eventyr-for-store-og-smaa-i-naturnationalpark-fussingoe"):
            old = "https://naturstyrelsen.dk/nyheder/2026/november/" + slug
            moved = "https://naturstyrelsen.dk/kontakt-os-lokalt/lokale-nyheder/2026/december/" + slug
            raw = dict(source="Naturstyrelsen", url=old, title="Juleeventyr i Fussingø",
                       published="2026-11-30T08:40:01Z", article_id="gemt-id")
            item = m.item_from_archive_dict(raw)
            self.assertEqual(item.url, moved)
            self.assertEqual(item.article_id, "gemt-id")
            self.assertEqual(m.canonical_url(old), m.canonical_url(moved))
            self.assertFalse(m.looks_like_article(moved, source))
            self.assertEqual(m.item_from_archive_dict(dict(raw, url=old+"-anden")).url, old+"-anden")

    def test_oim_different_advisers_and_unavailable_original(self):
        prefix = "https://oem.dk/nyheder/nyhedsarkiv/2026/juni/"
        slug = "oekonomi-og-indenrigsministeren-ansaetter-saerlig-raadgiver"
        def load(day, ending):
            return m.item_from_archive_dict(dict(
                source="Økonomi- og Indenrigsministeriet", article_id=f"id-{day}",
                title="Økonomi- og indenrigsministeren ansætter særlig rådgiver",
                url=prefix + ending + "/", published=f"2026-06-{day}T08:00:00Z"))
        first, second, third = load(11, slug), load(16, "ny-saerlig-raadgiver-morten"), load(25, slug+"-trine")
        self.assertEqual(second.url, "https://www.oim.dk/nyheder/2026/jun/"+slug+"-juni")
        self.assertEqual(third.url, "https://www.oim.dk/nyheder/2026/jun/"+slug)
        self.assertEqual(third.article_id, "id-25")
        self.assertEqual(m.canonical_url(third.url), prefix+slug+"-trine/")
        self.assertEqual(len(m.merge_archive([first, second, third], [])), 3)
        card = m.display_entry_payload(m.DisplayEntry(first), {})
        self.assertEqual(card["url"], "https://www.oim.dk/nyheder")
        self.assertIn("Arkivpost", m.render_display_card(card))
        self.assertNotIn("oem.dk", m.render_display_card(card))
        self.assertNotIn("Digital Sundhed", m.render_display_card(card))

    def test_mst_supplements_successful_but_stale_index(self):
        from unittest.mock import patch
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"]=="Miljøstyrelsen")
        old = m.Item(source["name"], "Tidligere nyhed", "https://mst.dk/nyheder/2026/maj/tidligere",
                     datetime(2026, 5, 1, tzinfo=timezone.utc))
        new = m.replace(old, url="https://mst.dk/nyheder/2026/juni/nye-tal", title="Nye tal for juni",
                        published=datetime(2026, 6, 1, tzinfo=timezone.utc))
        candidates = {m.canonical_url(x.url): m.Candidate(x.url) for x in (old, new)}
        with patch.object(m, "collect_mst_news_items", return_value=([old], True)), \
                patch.object(m, "discover_sitemap_candidates", return_value=candidates), \
                patch.object(m, "item_from_candidate", return_value=new) as read:
            items, _ = m.collect_source(None, source, set(), fast=True)
            self.assertEqual(items, [new, old])
            self.assertEqual(read.call_count, 1)
            self.assertEqual(read.call_args.args[2].url, new.url)

    def test_separate_ritzau_meetings_with_identical_headlines(self):
        stamp = datetime(2026, 10, 7, 7, 30, tzinfo=timezone.utc)
        releases = [
            m.with_item_identity(m.Item(
                "Udenrigsministeriet", "Møde i Det Udenrigspolitiske Nævn",
                f"https://via.ritzau.dk/pressemeddelelse/{number}/moede",
                stamp, f"Møde kl. {hour}.00."
            )) for number, hour in [(15209497, 14), (15209517, 15)]
        ]
        for first, second in (releases, releases[::-1]):
            merged = m.merge_archive([first], [second])
            self.assertEqual(len({x.article_id for x in merged}), 2)
            self.assertIn(first, merged)
            self.assertEqual({x.url: x.description for x in merged},
                             {x.url: x.description for x in releases})
            self.assertEqual(len(m.deduplicate_for_display(merged)), 2)
            self.assertEqual(m.merge_archive(merged, [second, first]), merged)
            self.assertEqual(m.merge_archive([], [first, second]), merged)
            revised = m.replace(second, url=second.url + "-nyt")
            self.assertEqual(len(m.merge_archive(merged, [revised])), 2)

    def test_pressroom_backup_does_not_replace_matched_official_archive_link(self):
        published = datetime(2026, 12, 9, 8, tzinfo=timezone.utc)
        item = m.with_item_identity(m.Item("Kilde", "Puljen giver tilskud til bredbånd i hele landet",
                                         "https://example.dk/nyheder/tilskud", published))
        backup = m.replace(item, url="https://via.ritzau.dk/pressemeddelelse/123/tilskud", published=published - m.timedelta(hours=1))
        self.assertEqual(m.merge_archive([item], [backup]), [item])

    def test_connection_timeout_stops_same_origin_but_not_official_backup(self):
        from unittest.mock import patch
        url = "https://offline.example.dk"
        backup = "https://backup.example.dk/nyheder"
        called = []

        def network(adapter, request, **kwargs):
            called.append(request.url)
            if request.url.startswith(url):
                raise m.requests.exceptions.ConnectTimeout("connect timeout", request=request)
            answer = m.requests.Response()
            answer.status_code = 200
            answer._content = b"official backup"
            answer.url = request.url
            answer.request = request
            return answer

        with patch.object(m.HTTPAdapter, "send", network), m.create_session(fast=True) as session:
            for path in ("/nyheder", "/robots.txt", "/sitemap.xml"):
                with self.assertRaises(m.requests.exceptions.ConnectTimeout):
                    session.get(url + path, timeout=1)
            self.assertEqual(session.get(backup, timeout=1).content, b"official backup")
            # Et andet forsøg skal afprøve forbindelsen på ny.
            session.get_adapter(url).unreachable_origins.clear()
            with self.assertRaises(m.requests.exceptions.ConnectTimeout):
                session.get(url + "/nyheder", timeout=1)
        self.assertEqual(called, [url + "/nyheder", backup, url + "/nyheder"])

    def test_many_failed_sources_are_reported_without_hiding_source_rows(self):
        sources = [{"name": f"Kilde {i}", "start_urls": [f"https://s{i}.example.dk/"]} for i in range(10)]
        statuses = [m.SourceStatus(s["name"], s["start_urls"][0], listing_pages=int(i >= 4), public_warning=i < 4)
                    for i, s in enumerate(sources)]
        data = m.health_payload(statuses, [], {}, 0)
        self.assertTrue(data["coverage_degraded"])
        self.assertEqual(data["unreachable_sources"], 4)
        html = m.build_html([], "feed.xml", sources, statuses)
        soup = BeautifulSoup(html, "html.parser")
        self.assertIn("4 af 10 kilder kunne ikke hentes", soup.select_one("#sources > summary").get_text())
        self.assertEqual(len(soup.select("#sources tbody tr")), len(sources))
        self.assertEqual(len(soup.select(".coverage-notice:not([hidden])")), 1)
        self.assertEqual(len(soup.select(".source-pending")), 4)
        self.assertFalse(soup.select(".source-warn"))


class NetworkRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sources = [{"name": str(i), "home_url": f"https://{i}.example.dk/"} for i in range(10)]
        rows = [m.SourceStatus(s["name"], s["home_url"], listing_pages=int(i > 4),
                               errors=["ConnectTimeoutError"] if i < 4 else ["HTTP 404"] if i == 4 else [])
                for i, s in enumerate(self.sources)]
        self.first = m.health_payload(rows, [], {}, 0)
        self.first["crawl_runner"] = gate.PRIMARY_RUNNER

    def test_only_selected_network_failures_can_replace_original_results(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        results = [m.SourceStatus(str(i), "", listing_pages=int(i != 1)) for i in range(4)]
        results[2].unexpected_redirects = ["Ukendt domæne"]
        items = [SimpleNamespace(source=str(i)) for i in range(6)]
        with patch.object(m, "collect_fresh_items", return_value=(items, results)) as fetch:
            fresh, rows, improved = m.recover_network(self.sources, set(), {}, self.first)
        self.assertEqual(fetch.call_args.args[0], self.sources[:4])
        self.assertEqual(improved, {"0", "3"})
        self.assertEqual([x.source for x in fresh], ["0", "3"])
        self.assertEqual(rows[1].errors, ["ConnectTimeoutError"])
        self.assertEqual(rows[4].errors, ["HTTP 404"])
        self.assertEqual(rows[5].listing_pages, 1)
        self.assertEqual(rows[0].recovery_errors, ["ConnectTimeoutError"])
        self.assertEqual(len(rows), len(self.sources))

    def test_dns_on_reserve_is_targeted_and_retired_or_http_are_excluded(self):
        self.first["sources"][0]["retired_from"] = "2026-10-15"
        self.first["sources"][1]["errors"] = ["NameResolutionError"]
        self.assertFalse(m.network_targets(self.first))
        self.first["crawl_runner"] = gate.INDEPENDENT_RUNNER
        self.assertEqual(m.network_targets(self.first), {"1"})

    def test_small_outage_retries_only_repeated_network_failures(self):
        rows = self.first["sources"]
        rows[0].update(issue_slots=2, errors=["Connection to host timed out. (connect timeout=12)"])
        rows[1].update(issue_slots=3, errors=["NameResolutionError"])
        rows[2].update(issue_slots=1, retry_attempts=3)
        rows[3].update(issue_slots=6, retired_from="2026-10-15")
        rows[4].update(issue_slots=7)  # HTTP 404
        rows[5].update(issue_slots=3, errors=["ConnectTimeoutError"])  # fungerende reserve
        for runner in gate.RUNNERS:
            self.first["crawl_runner"] = runner
            self.assertEqual(m.network_targets(self.first), {"0", "1"})

    def test_same_slot_retry_does_not_trigger_extra_runner(self):
        now = datetime.now(timezone.utc)
        status = m.SourceStatus("PET", "https://pet.dk/", errors=["ConnectTimeoutError"])
        old = {"PET": {"issue_slot": "a", "issue_slots": 1, "issue_since": now.isoformat()}}
        for slot, expected in [("a", set()), ("b", {"PET"})]:
            m.publication_policy([status], old, now, slot)
            self.assertEqual(m.network_targets(m.health_payload([status], [], {}, 0)), expected)

    def test_reuse_net_only_after_large_recovery(self):
        now = datetime.now(timezone.utc)
        self.first.update(network_recovered=["0","1","2","3"], recovery_runner=gate.INDEPENDENT_RUNNER,
                          sources=[dict(row, crawl_ok=True) for row in self.first["sources"]])
        self.assertEqual(gate.choose_runner([self.first], now), gate.INDEPENDENT_RUNNER)
        self.first["network_recovered"] = ["0"]
        self.assertEqual(gate.choose_runner([self.first], now), gate.PRIMARY_RUNNER)


class FreshnessTests(unittest.TestCase):
    def test_warning_starts_just_after_two_hours_for_each_view(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("Node kræves for at kontrollere sidens JavaScript.")
        source = {"name": "Kilde", "home_url": "https://example.dk", "start_urls": ["https://example.dk/nyheder"]}
        html = m.build_html([], "feed.xml", [source], [m.SourceStatus("Kilde", source["home_url"])])
        script = next(s.get_text() for s in BeautifulSoup(html, "html.parser").select("script")
                      if "function updateIsLate(" in s.get_text())
        freshness = script[script.index("  const STALLED_MIN_AGE_MS"):script.index("  function wasSeenBefore")]
        checks = [
            ("2026-12-11T08:45:00Z", "2026-12-11T10:44:59Z", False),
            ("2026-12-11T08:45:00Z", "2026-12-11T10:45:00Z", False),
            ("2026-12-11T08:45:00Z", "2026-12-11T10:45:01Z", True),
            ("2026-12-12T08:45:00Z", "2026-12-12T10:45:01Z", True),
            ("2026-12-10T23:25:00Z", "2026-12-11T01:25:01Z", True),
            ("2026-06-05T04:00:00Z", "2026-06-05T06:00:01Z", True),
        ]
        program = freshness + """
const assert = require('node:assert/strict');
for (const [updated, now, expected] of CHECKS) {
  assert.equal(updateIsLate(Date.parse(updated), Date.parse(now)), expected, now);
}
""".replace("CHECKS", json.dumps(checks))
        subprocess.run([node, "-e", program], check=True)
        view_logic = script[script.index("  let latestOnlineStamp"):script.index("  updateFreshness();")]
        browser = freshness + """
const assert = require('node:assert/strict');
const updatedStatus = {dataset: {updated: '2026-12-11T08:45:00Z'}};
const outageStatus = {};
const window = {setTimeout, clearTimeout};
Date.now = () => Date.parse('2026-12-11T11:00:00Z');
let online = null;
const fetch = async () => {
  if (!online) throw Error('offline');
  return {ok: true, json: async () => ({updated_at: online})};
};
""" + view_logic + """
(async () => {
  await updateFreshness();
  assert.equal(outageStatus.textContent, 'Seneste opdatering kunne ikke bekræftes');
  online = '2026-12-11T08:45:00Z';
  await updateFreshness();
  assert.equal(outageStatus.textContent, 'Ingen opdatering i 2+ timer');
  online = '2026-12-11T10:45:00Z';
  await updateFreshness();
  assert.equal(outageStatus.textContent, 'Nyere opdatering klar – genindlæs siden');
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        subprocess.run([node, "-e", browser], check=True)

    def test_fast_http_leaves_retry_after_to_the_next_scheduled_pass(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from unittest.mock import patch
        import urllib3.util.retry as retry

        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                self.send_response(429)
                self.send_header("Retry-After", "600")
                self.end_headers()

            def log_message(self, format, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with patch.object(retry.time, "sleep") as pause:
                    with m.create_session(fast=True) as session:
                        session.trust_env = False
                        self.assertEqual(session.get(url + "/fast", timeout=2).status_code, 429)
                    self.assertEqual(calls, ["/fast"])
                    pause.assert_not_called()
                    with m.create_session() as session:
                        session.trust_env = False
                        self.assertEqual(session.get(url + "/deep", timeout=2).status_code, 429)
                    self.assertEqual(calls[1:], ["/deep"] * 3)
                    pause.assert_called_with(600)
            finally:
                server.shutdown()
                worker.join(timeout=3)


class ShortArticleUrlTests(unittest.TestCase):
    def setUp(self):
        self.source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Fødevarestyrelsen")
        self.origin = self.source["home_url"].rstrip("/")

    def test_short_official_article_paths_and_navigation(self):
        for path in (
            "/nyheder/pressemeddelelser/2026/nov/bvd",
            "/nyheder/webnyheder/2026/jul/fvst",
            "/nyheder/webnyheder/2026/mar/bvd/",
            "/nyheder/webnyheder/2026/mar/42",
        ):
            with self.subTest(path=path):
                self.assertTrue(m.looks_like_article(self.origin + path, self.source))
        for path in (
            "/nyheder/webnyheder?Page=1",
            "/nyheder/webnyheder/2026/",
            "/nyheder/webnyheder/2026/jul/",
            "/nyheder/webnyheder/2026/07/",
            "/nyheder/webnyheder/side/2/",
            "/nyheder/webnyheder/page/2/",
            "/nyheder/webnyheder/2026/jul/bvd.pdf",
            "/kost-og-foedevarer/nyt/bvd",
        ):
            with self.subTest(path=path):
                self.assertFalse(m.looks_like_article(self.origin + path, self.source))
        self.assertFalse(m.looks_like_article("https://example.dk/nyheder/webnyheder/2026/jul/bvd", self.source))

    def test_sitemap_recovers_short_url_with_article_title_and_date(self):
        from unittest.mock import patch
        url = self.origin + "/nyheder/webnyheder/2026/jul/fvst"
        month_archive = url.rsplit("/", 1)[0]
        sitemap = self.origin + "/sitemap.xml"
        status = m.SourceStatus(self.source["name"], self.source["home_url"])
        xml = f"<urlset><url><loc>{url}</loc></url><url><loc>{month_archive}</loc></url></urlset>"
        page = '<h1>Ressortomlægning er trådt i kraft</h1><time itemprop="datePublished" datetime="2026-07-24T10:00:00Z"></time>'
        responses = {sitemap: types.SimpleNamespace(content=xml.encode()),
                     url: types.SimpleNamespace(url=url, text=page)}
        with patch.object(m, "sitemap_seed_urls", return_value=[sitemap]), patch.object(
            m, "fetch", side_effect=lambda _session, requested_url: responses[requested_url]
        ):
            candidates = m.discover_sitemap_candidates(None, self.source, status)
            self.assertEqual(list(candidates), [m.canonical_url(url)])
            item = m.item_from_candidate(None, self.source, next(iter(candidates.values())), status)
        self.assertIsNotNone(item)
        self.assertEqual(item.url, url)
        self.assertEqual(item.title, "Ressortomlægning er trådt i kraft")
        self.assertEqual(item.published.date().isoformat(), "2026-07-24")


class PartialConnectionRecoveryTests(unittest.TestCase):
    def fixture(self, recovery="good", error="503 Server Error: Service Unavailable", count=1, with_items=False):
        from unittest.mock import patch, MagicMock
        sources = [dict(name="Myndighed " + str(i), home_url="https://example.dk/", start_urls=["https://example.dk/nyheder"]) for i in range(count)]
        sources.append(dict(name="Anden kilde", home_url="https://other.dk/", start_urls=["https://other.dk/nyheder"]))
        calls=[];known_checks=[]
        def collect(session, source, known, *args, **kwargs):
            name=source["name"];calls.append(name);attempt=calls.count(name)
            status=m.SourceStatus(name, source["home_url"], fast_mode=True, listing_pages=1, article_candidates=50, methods=["Via Ritzau API"])
            items=[]
            if name.startswith("Myndighed"):
                if attempt==1 or recovery=="fail": status.errors=[error]
                elif recovery=="degraded": status.article_candidates=25
                elif recovery=="link_warning": status.public_site_warning="Artikellinks er stadig utilgængelige."
                else: status.article_candidates=100;status.methods.append("HTML")
                if with_items:
                    item=m.with_item_identity(m.Item(name, "En officiel nyhed fra myndigheden " + str(attempt), "https://example.dk/nyheder/en-officiel-nyhed-" + str(attempt), datetime(2026,11,1,tzinfo=timezone.utc)))
                    items=[item]
                    known_checks.append((attempt,set(known)))
            return items,status
        config=dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG.update(source_retry_attempts=2,source_retry_wait_seconds=0)
            state={s["name"]:{"expected_candidate_count":100,"consecutive_failures":2} for s in sources}
            with patch.object(m,"collect_source",side_effect=collect),patch.object(m,"create_session",side_effect=lambda **_:MagicMock()),patch.object(m.time,"sleep"):
                items,statuses=m.collect_fresh_items(sources,set(),state,fast=True)
        finally:m.RUNTIME_CONFIG.clear();m.RUNTIME_CONFIG.update(config)
        return calls,items,statuses,known_checks

    def test_partial_outage_is_rechecked_after_other_sources_and_recovers(self):
        calls,_,statuses,_=self.fixture()
        self.assertEqual(calls,["Myndighed 0","Anden kilde","Myndighed 0"])
        status=statuses[0]
        self.assertEqual(status.self_test,"pass")
        self.assertFalse(status.public_warning)
        self.assertEqual(status.recovery_outcome,"recovered")
        self.assertTrue(status.recovery_errors)
        self.assertFalse(status.errors)

    def test_persistent_partial_error_stays_visible_and_explains_automatic_check(self):
        _,_,statuses,_=self.fixture(recovery="fail")
        status=statuses[0]
        self.assertTrue(status.public_warning)
        self.assertEqual(status.recovery_outcome,"unresolved")
        self.assertEqual(status.article_candidates,50)
        self.assertIn("Automatisk genkontrol er udført", " ".join(m.public_source_notes(status)))
        self.assertTrue(status.errors)

    def test_degraded_retry_cannot_replace_better_initial_coverage(self):
        _,_,statuses,_=self.fixture(recovery="degraded")
        self.assertTrue(statuses[0].public_warning)
        self.assertEqual(statuses[0].article_candidates,50)
        self.assertEqual(statuses[0].recovery_outcome,"unresolved")

    def test_retry_keeps_first_and_second_attempt_articles_and_reuses_known_urls(self):
        _,items,statuses,known=self.fixture(with_items=True)
        self.assertEqual(len(items),2)
        self.assertEqual(statuses[0].fresh_items,2)
        self.assertEqual(statuses[0].accepted_new,2)
        self.assertIn(m.canonical_url("https://example.dk/nyheder/en-officiel-nyhed-1"),known[1][1])

    def test_deterministic_http_and_tls_failures_do_not_get_extra_attempts(self):
        for error in ["403 Client Error: Forbidden","404 Client Error: Not Found","SSLError: certificate verify failed"]:
            with self.subTest(error=error):
                calls,_,_,_=self.fixture(error=error)
                self.assertEqual(calls,["Myndighed 0","Anden kilde"])

    def test_automatic_extra_attempts_are_capped_at_three(self):
        calls,_,statuses,_=self.fixture(count=5)
        self.assertEqual(sum(name.startswith("Myndighed") for name in calls),8)
        self.assertEqual(sum(s.recovery_outcome=="recovered" for s in statuses),3)
        self.assertTrue(statuses[3].public_warning)
        self.assertTrue(statuses[4].public_warning)

    def test_real_public_link_warning_cannot_be_cleared_by_network_recovery(self):
        _,_,statuses,_=self.fixture(recovery="link_warning")
        self.assertTrue(statuses[0].public_warning)
        self.assertEqual(statuses[0].recovery_outcome,"unresolved")

    def test_recovery_state_is_retained_after_a_later_healthy_run(self):
        _,_,statuses,_=self.fixture()
        state=m.update_source_state({"sources":{}},statuses)
        row=state["sources"][statuses[0].name]
        self.assertEqual(row["recovered_runs"],1)
        self.assertEqual(row["last_recovery_outcome"],"recovered")
        status=m.SourceStatus(statuses[0].name,statuses[0].home_url,listing_pages=1,self_test="pass")
        updated=m.update_source_state(state,[status])["sources"][status.name]
        self.assertEqual(updated["last_recovery_at"],row["last_recovery_at"])
        self.assertEqual(updated["recovered_runs"],1)

    def test_error_classifier_matches_the_reported_environment_ministry_failure(self):
        self.assertTrue(m.is_transient_source_error("HTTPSConnectionPool: Max retries exceeded (Caused by ProtocolError('Connection aborted.', RemoteDisconnected('Remote end closed connection without response')))"))

    def test_public_summary_keeps_raw_errors_in_health_and_the_warning_visible(self):
        _,_,statuses,_=self.fixture(recovery="fail")
        status=statuses[0]
        source=dict(name=status.name,home_url=status.home_url,start_urls=[status.home_url])
        html=m.build_html([],"feed.xml",[source],[status])
        note=BeautifulSoup(html,"html.parser").select_one('.source-note').get_text()
        self.assertIn("Nyheder hentes fortsat",note)
        self.assertIn("Automatisk genkontrol",note)
        self.assertNotIn("503 Server Error",note)
        health=m.health_payload([status],[],{},0)
        self.assertTrue(health['sources'][0]['public_warning'])
        self.assertTrue(any("503 Server Error" in error for error in health['sources'][0]['errors']))

    def test_dns_recovery_has_priority_within_the_shared_three_attempt_budget(self):
        from unittest.mock import patch,MagicMock
        sources=[dict(name=name,home_url="https://example.dk/",start_urls=["https://example.dk/nyheder"]) for name in ['partial0','partial1','partial2','partial3','dns']]
        calls=[]
        def collect(session,source,*args,**kwargs):
            name=source['name'];calls.append(name);attempt=calls.count(name)
            status=m.SourceStatus(name,source['home_url'],fast_mode=True)
            if name=='dns' and attempt<=2:status.errors=["NameResolutionError: failed to resolve"]
            else:
                status.listing_pages=1;status.article_candidates=50 if attempt==1 else 100;status.methods=['HTML']
                if attempt==1:status.errors=['503 Server Error: Service Unavailable']
            return [],status
        config=dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG.update(source_retry_attempts=2,source_retry_wait_seconds=0)
            with patch.object(m,'collect_source',side_effect=collect),patch.object(m,'create_session',side_effect=lambda **_:MagicMock()),patch.object(m.time,'sleep'):
                _,statuses=m.collect_fresh_items(sources,set(),{s['name']:{'expected_candidate_count':100,'consecutive_failures':2} for s in sources},fast=True)
        finally:m.RUNTIME_CONFIG.clear();m.RUNTIME_CONFIG.update(config)
        self.assertEqual(calls[-3:],['dns','partial0','partial1'])
        self.assertEqual(sum(bool(s.recovery_outcome) for s in statuses),3)
        self.assertTrue(statuses[2].public_warning)


class RecoveryAndRetirementTests(unittest.TestCase):
    def collect_fixture(self, recover=True, error="NameResolutionError: Failed to resolve 'dekom.dk'"):
        from unittest.mock import patch, MagicMock
        sources = [{"name": name, "home_url": "https://example.dk/", "start_urls": ["https://example.dk/nyheder/"]} for name in ["Dansk Dekommissionering", "Anden kilde"]]
        calls = []
        def collect(session, source, *args, **kwargs):
            calls.append(source["name"])
            status = m.SourceStatus(source["name"], source["home_url"], fast_mode=True)
            if source["name"] == "Dansk Dekommissionering" and (not recover or calls.count(source["name"]) <= 2):
                status.errors.append(error)
            else:
                status.listing_pages = 1
                status.article_candidates = 11
                status.methods.append("HTML")
            return [], status
        config = dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG.update(source_retry_attempts=2, source_retry_wait_seconds=0)
            with patch.object(m, "collect_source", side_effect=collect), patch.object(m, "create_session", side_effect=lambda **_: MagicMock()), patch.object(m.time, "sleep"):
                _, statuses = m.collect_fresh_items(sources, set(), {sources[0]["name"]: {"consecutive_failures": 2}}, fast=True)
        finally:
            m.RUNTIME_CONFIG.clear(); m.RUNTIME_CONFIG.update(config)
        return calls, statuses

    def test_dns_recovery_runs_after_other_sources_and_keeps_diagnostics(self):
        calls, statuses = self.collect_fixture()
        self.assertEqual(calls, ["Dansk Dekommissionering", "Dansk Dekommissionering", "Anden kilde", "Dansk Dekommissionering"])
        status = statuses[0]
        self.assertEqual(status.self_test, "pass")
        self.assertFalse(status.public_warning)
        self.assertEqual(status.article_candidates, 11)
        self.assertTrue(status.recovery_errors)
        self.assertEqual(status.retry_attempts, 2)

    def test_persistent_dns_error_remains_failed_and_keeps_archive(self):
        _, statuses = self.collect_fixture(recover=False)
        self.assertTrue(statuses[0].public_warning)
        self.assertFalse(m.source_crawl_ok(statuses[0]))
        self.assertEqual(statuses[0].retry_attempts, 2)
        item = m.with_item_identity(m.Item("Dansk Dekommissionering", "Historisk nyhed", "https://dekom.dk/2026/10/07/test/", datetime(2026, 10, 7, tzinfo=timezone.utc)))
        self.assertEqual(m.merge_archive([item], []), [item])

    def test_certificate_failure_does_not_take_dns_recovery_route(self):
        calls, statuses = self.collect_fixture(recover=False, error="SSLError: certificate verify failed")
        self.assertEqual(calls.count("Dansk Dekommissionering"), 2)
        self.assertTrue(statuses[0].public_warning)

    def test_retirement_uses_danish_date_and_keeps_source_in_archive_config(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Sundhedsdatastyrelsen")
        self.assertFalse(m.source_is_retired(source, datetime(2026, 12, 15, 22, 59, tzinfo=timezone.utc)))
        self.assertTrue(m.source_is_retired(source, datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)))

    def test_retired_source_is_not_fetched_or_marked_fresh_or_alerted(self):
        from unittest.mock import patch, MagicMock
        source = {"name": "Ophørt kilde", "home_url": "https://example.dk/", "retired_from": "2026-01-01"}
        old = {"last_success_at": "2025-12-31", "consecutive_failures": 4}
        with patch.object(m, "collect_source") as collect, patch.object(m, "create_session", return_value=MagicMock()):
            _, statuses = m.collect_fresh_items([source], set(), {source["name"]: old}, full_audit=True)
        collect.assert_not_called()
        self.assertEqual(statuses[0].self_test, "retired")
        self.assertFalse(m.source_has_public_warning(statuses[0]))
        state = m.update_source_state({"sources": {source["name"]: old}}, statuses)
        self.assertEqual(state["sources"][source["name"]]["last_success_at"], old["last_success_at"])
        self.assertEqual(m.alerts_payload(state, statuses)["active_alerts"], 0)
        previous = {source["name"]: {"last_checked_at": "2025-12-31", "last_successful_at": "2025-12-31"}}
        health = m.health_payload(statuses, [], previous, 0)
        self.assertEqual(health["active_source_count"], 0)
        self.assertEqual(health["retired_source_count"], 1)
        self.assertEqual(health["sources"][0]["last_successful_at"], "2025-12-31")
        self.assertEqual(health["sources"][0]["last_checked_at"], "2025-12-31")
        html = m.build_html([], "feed.xml", [dict(source, start_urls=[source["home_url"]])], statuses)
        self.assertIn('<span>Arkiv</span>', html)
        self.assertIn("Kilden er ophørt; arkivet bevares.", html)

    def test_pending_authorities_are_documented_without_invented_active_sources(self):
        config = m.load_site_config(Path("agency_site_config.json"))
        planned = {row["name"] for row in config["authority_watchlist"]}
        active = {row["name"] for row in m.load_sources_config(Path("agency_sources.json"))}
        self.assertEqual(planned, {"Dyrevelfærdskontrollen", "Styrelsen for Arealer og Vand"})
        self.assertTrue(planned.isdisjoint(active))


class DecemberCatalogueRecoveryTests(unittest.TestCase):
    def test_nature_domain_move_preserves_archive_identity_and_seen_markers(self):
        source = next(s for s in m.load_sources_config(Path("sources.json")) if s["name"] == "Ministeriet for Natur og Dyrevelfærd")
        old = "https://www.mgtp.dk/nyheder/2026/dec/ny-skovlov-skaber-mere-friluftsliv"
        new = old.replace("www.mgtp.dk", "www.mndv.dk")
        self.assertEqual(source["home_url"], "https://www.mndv.dk/")
        self.assertTrue(m.looks_like_article(new, source))
        self.assertEqual(m.canonical_url(old), m.canonical_url(new))
        self.assertEqual(m.browser_seen_alias_ids(old), m.browser_seen_alias_ids(new))
        raw = dict(source=source["name"], title="Ny skovlov skaber mere friluftsliv", url=old,
                   published="2026-12-02T00:00:00+00:00", description="Den gemte manchet.",
                   article_id="stable-nature", first_seen_at="2026-12-02T08:00:00+00:00")
        item = m.item_from_archive_dict(raw)
        self.assertEqual(item.url, new)
        self.assertEqual(item.article_id, raw["article_id"])
        self.assertEqual(item.published.isoformat(), raw["published"])
        self.assertEqual(item.first_seen_at.isoformat(), raw["first_seen_at"])
        fresh = m.Item(item.source, item.title, new, item.published, item.description)
        merged = m.merge_archive([item], [fresh])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].article_id, raw["article_id"])

    def test_nature_domain_rewrite_is_scoped_to_its_own_news(self):
        raw = dict(source="Anden myndighed", title="En officiel nyhed om natur", url="https://mgtp.dk/nyheder/2026/sep/en-officiel-nyhed", published="2026-09-01T00:00:00+00:00")
        self.assertEqual(m.item_from_archive_dict(raw).url, raw["url"])
        raw["source"] = "Ministeriet for Natur og Dyrevelfærd"
        raw["url"] = "https://mgtp.dk/om-ministeriet/"
        self.assertEqual(m.item_from_archive_dict(raw).url, raw["url"])

    def test_nature_legacy_host_variants_do_not_collapse_historical_ids_or_dates(self):
        path = "/nyheder/2026/jan/minister-goer-det-nemmere-at-skyde-ulve-for-at-beskytte-husdyr"
        rows = [dict(source="Ministeriet for Natur og Dyrevelfærd", title="Minister gør det nemmere at skyde ulve for at beskytte husdyr", url=host + path, published=date, article_id=ident, first_seen_at=date)
                for host,date,ident in [("https://mgtp.dk", "2026-07-01T00:00:00+00:00", "legacy-early"), ("https://www.mgtp.dk", "2026-01-26T08:37:00+00:00", "legacy-later")]]
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "archive.json"
            archive.write_text(json.dumps({"items": rows}))
            items, _ = m.load_archive(archive, {rows[0]["source"]})
        self.assertEqual({i.article_id for i in items}, {r["article_id"] for r in rows})
        self.assertEqual({i.published.isoformat() for i in items}, {r["published"] for r in rows})

    def source(self):
        return dict(name="Testmyndighed", home_url="https://publisher.dk/",
                    start_urls=["https://publisher.dk/nyheder"], article_prefixes=["/nyheder/"],
                    next_index_search=True, next_index_name="publisher-da", next_index_fast_limit=50,
                    next_index_fallback_api_url="https://shared.dk/api/indexSearch",
                    next_index_fallback_parent_id="73543a1e-6bcf-4ba3-ba23-5bc29ea3b310")

    def shell(self, url):
        ident = url.rsplit("/", 1)[-1]
        data = {"props": {"pageProps": {"content": {"page": {"id": ident}}}}}
        return types.SimpleNamespace(url=url, text='<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>')

    def record(self, suffix="test", url=""):
        return dict(title="Officiel nyhed om nye regler " + suffix,
                    url=url or "https://publisher.dk/nyheder/nye-regler-for-virksomheder-" + suffix,
                    date="2026-11-29T00:00:00Z", description="Den officielle manchet.")

    def response(self, rows):
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: rows)

    def test_multiple_catalogues_use_distinct_ids_and_keep_both_streams(self):
        from unittest.mock import Mock, patch
        source = self.source()
        source.update(start_urls=["https://publisher.dk/nyheder", "https://publisher.dk/presse"], next_index_all_entries=True)
        session = Mock()
        session.post.side_effect = lambda url, **kw: self.response([self.record(kw["json"]["parentGId"])])
        status = m.SourceStatus(source["name"], source["home_url"])
        with patch.object(m, "fetch", side_effect=lambda session, url: self.shell(url)):
            items, ok = m.collect_next_index_items(session, source, set(), status)
        self.assertTrue(ok)
        self.assertEqual(len(items), 2)
        self.assertEqual([call.kwargs["json"]["parentGId"] for call in session.post.call_args_list], ["nyheder", "presse"])
        self.assertEqual(status.methods, ["Officielt nyheds-API"])

    def test_failed_catalogue_is_visible_even_when_other_stream_has_normal_volume(self):
        from unittest.mock import Mock, patch
        source = self.source()
        source.update(start_urls=["https://publisher.dk/nyheder", "https://publisher.dk/presse"], next_index_all_entries=True)
        session = Mock()
        session.post.side_effect = [self.response([self.record()]), m.requests.HTTPError("503 service unavailable")]
        status = m.SourceStatus(source["name"], source["home_url"])
        with patch.object(m, "fetch", side_effect=lambda session, url: self.shell(url)):
            items, ok = m.collect_next_index_items(session, source, set(), status)
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        state = {"expected_candidate_count": 1}
        m.evaluate_source_self_test(status, state)
        m.evaluate_source_public_warning(status, state)
        self.assertTrue(status.public_warning)
        self.assertTrue(any("nyhedskataloger" in note for note in status.self_test_notes))

    def test_fast_limits_leave_full_daily_crawl_enabled(self):
        from unittest.mock import Mock, patch
        source = self.source()
        session = Mock()
        session.post.return_value = self.response([self.record()])
        with patch.object(m, "fetch", side_effect=lambda session, url: self.shell(url)):
            for fast in [True, False]:
                m.collect_next_index_items(session, source, set(), m.SourceStatus(source["name"], source["home_url"], fast_mode=fast))
        self.assertEqual([call.kwargs["json"]["limit"] for call in session.post.call_args_list], [50, 1000])

    def test_official_fallback_filters_other_sources_and_keeps_link_warning(self):
        from unittest.mock import Mock, patch
        source = self.source()
        session = Mock()
        session.post.return_value = self.response([self.record(), self.record("wrong", "https://other.dk/nyheder/wrong")])
        status = m.SourceStatus(source["name"], source["home_url"])
        with patch.object(m, "fetch", side_effect=m.requests.HTTPError("404 Not Found")) as fetch:
            items, ok = m.collect_next_index_items(session, source, set(), status)
        self.assertTrue(ok)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].url.startswith("https://publisher.dk/"))
        self.assertEqual(session.post.call_args.args[0], source["next_index_fallback_api_url"])
        self.assertEqual(session.post.call_args.kwargs["json"]["parentGId"], source["next_index_fallback_parent_id"])
        self.assertEqual(session.post.call_args.kwargs["headers"]["Origin"], "https://shared.dk")
        state = {"expected_candidate_count": 1}
        m.evaluate_source_self_test(status, state)
        m.evaluate_source_public_warning(status, state)
        self.assertTrue(m.source_crawl_ok(status))
        self.assertTrue(status.public_warning)
        self.assertTrue(any("artikellinks" in note for note in status.self_test_notes))

    def test_incomplete_fallback_config_does_not_guess_api_parent(self):
        from unittest.mock import Mock, patch
        source = self.source()
        del source["next_index_fallback_parent_id"]
        session = Mock()
        with patch.object(m, "fetch", side_effect=m.requests.HTTPError("404 Not Found")):
            items, ok = m.collect_next_index_items(session, source, set(), m.SourceStatus(source["name"], source["home_url"]))
        self.assertFalse(ok)
        self.assertFalse(items)
        session.post.assert_not_called()

    def test_failed_fallback_remains_failed_and_preserves_archive(self):
        from unittest.mock import Mock, patch
        source = self.source()
        session = Mock()
        session.post.side_effect = m.requests.HTTPError("500 Internal Server Error")
        status = m.SourceStatus(source["name"], source["home_url"])
        with patch.object(m, "fetch", side_effect=m.requests.HTTPError("404 Not Found")):
            items, ok = m.collect_next_index_items(session, source, set(), status)
        self.assertFalse(ok)
        m.evaluate_source_self_test(status)
        m.evaluate_source_public_warning(status, {"consecutive_failures": 2})
        self.assertEqual(status.self_test, "fail")
        self.assertTrue(status.public_warning)
        old = m.with_item_identity(m.Item(source["name"], "Gemt nyhed om myndighedens arbejde", "https://publisher.dk/nyheder/old", datetime(2026, 11, 1, tzinfo=timezone.utc)))
        self.assertEqual(m.merge_archive([old], items), [old])

    def test_restored_primary_clears_warning_and_does_not_call_fallback(self):
        from unittest.mock import Mock, patch
        source = self.source()
        session = Mock()
        session.post.return_value = self.response([self.record()])
        status = m.SourceStatus(source["name"], source["home_url"])
        with patch.object(m, "fetch", side_effect=lambda session, url: self.shell(url)):
            _, ok = m.collect_next_index_items(session, source, set(), status)
        m.evaluate_source_self_test(status)
        m.evaluate_source_public_warning(status)
        self.assertTrue(ok)
        self.assertFalse(status.public_warning)
        self.assertFalse(status.public_site_warning)
        self.assertFalse(status.errors)
        self.assertEqual(session.post.call_args.args[0], "https://publisher.dk/api/indexSearch")


class DecemberAuthorityTests(unittest.TestCase):
    def test_kds_host_and_path_move_preserves_identity_and_read_markers(self):
        old = "https://www.klimadatastyrelsen.dk/om-klimadatastyrelsen/nyheder/nyhedsarkiv/2026/okt/bbr-flytter-ind-hos-klimdatastyrelsen"
        new = "https://dmikg.dk/om-dmi-kort-og-grunddata/nyheder/nyhedsarkiv/2026/okt/bbr-flytter-ind-hos-klimdatastyrelsen"
        self.assertEqual(m.canonical_url(old), m.canonical_url(new))
        self.assertEqual(m.browser_seen_alias_ids(old), m.browser_seen_alias_ids(new))
        raw = dict(source="Klimadatastyrelsen", title="BBR flytter ind hos Klimadatastyrelsen", url=old,
                   published="2026-10-30T00:00:00+00:00", description="Den gemte beskrivelse.",
                   article_id="stable-kds", first_seen_at="2026-10-30T08:00:00+00:00")
        item = m.item_from_archive_dict(raw)
        self.assertEqual(item.url, new)
        for field in ["source", "title", "description", "article_id"]:
            self.assertEqual(getattr(item, field), raw[field])
        self.assertEqual(item.published.isoformat(), raw["published"])
        self.assertEqual(item.first_seen_at.isoformat(), raw["first_seen_at"])
        current = m.Item(item.source, item.title, new, item.published, item.description)
        merged = m.merge_archive([item], [current])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].article_id, raw["article_id"])

    def test_unavailable_kds_links_are_preserved_without_inventing_replacements(self):
        for suffix in m.KDS_UNMIGRATED_PATHS:
            url = "https://www.klimadatastyrelsen.dk" + m.KDS_ARCHIVE_PREFIX + suffix
            self.assertEqual(m.migrated_kds_url(url), url)
        url = "https://example.dk" + m.KDS_ARCHIVE_PREFIX + "2026/okt/test"
        self.assertEqual(m.migrated_kds_url(url), url)
        self.assertNotEqual(m.canonical_url("https://dmikg.dk/om-os"), m.canonical_url("https://www.klimadatastyrelsen.dk/om-os"))

    def test_new_kds_source_uses_news_module_and_keeps_dmi_crawl(self):
        sources = m.load_sources_config(Path("agency_sources.json"))
        source = next(s for s in sources if s["name"] == "Klimadatastyrelsen")
        self.assertEqual(source["home_url"], "https://dmikg.dk/")
        self.assertTrue(source["gobasic_dynamic_list"])
        self.assertEqual(source["gobasic_list_selector"], ".module.dynamic-list[data-config]")
        self.assertFalse(source["disable_sitemap"])
        self.assertTrue(m.looks_like_article("https://dmikg.dk" + m.DMIKG_ARCHIVE_PREFIX + "2026/okt/en-nyhed", source))
        self.assertFalse(m.looks_like_article(source["start_urls"][0], source))
        self.assertTrue(any(s["name"] == "DMI" and s["home_url"] == "https://www.dmi.dk/" for s in sources))

    def test_watchlist_confirms_dyrevelfaerd_date_without_premature_stava_rename(self):
        config = m.load_site_config(Path("agency_site_config.json"))
        watch = {s["name"]: s for s in config["authority_watchlist"]}
        self.assertEqual(watch["Dyrevelfærdskontrollen"]["effective_from"], "2027-01-01")
        stava = watch["Styrelsen for Arealer og Vand"]
        self.assertNotIn("effective_from", stava)
        self.assertEqual(stava["previous_name"], "Styrelsen for Grøn Arealomlægning og Vandmiljø")
        self.assertFalse(any(t["name"] == stava["name"] for t in config["authority_transitions"]))
        sources = m.load_sources_config(Path("agency_sources.json"))
        shown, _, _, _ = m.source_presentation(sources, [], config, datetime(2027, 1, 2, tzinfo=timezone.utc))
        self.assertIn(stava["previous_name"], {s["name"] for s in shown})
        self.assertNotIn(stava["name"], {s["name"] for s in shown})
        self.assertEqual(config["authority_transitions"][0]["home_url"], "https://dmikg.dk/")


class NovemberSourceRecoveryTests(unittest.TestCase):
    def test_gobasic_retries_same_read_only_search_and_keeps_recovery_history(self):
        from unittest.mock import Mock, patch
        status = m.SourceStatus("Test", "https://example.dk/")
        response = Mock()
        session = Mock()
        session.post.side_effect = [m.requests.ReadTimeout("midlertidig timeout"), response]
        payload = {"page": 2, "config": {"test": True}}
        with patch.object(m.time, "sleep"):
            result = m.gobasic_search_response(session, "https://example.dk/gbapi/search/getPage", payload, {}, status)
        self.assertIs(result, response)
        self.assertEqual(session.post.call_count, 2)
        self.assertEqual(session.post.call_args_list[0], session.post.call_args_list[1])
        self.assertEqual(status.retry_attempts, 1)
        self.assertEqual(status.errors, [])
        self.assertTrue(status.recovery_errors)

    def test_gobasic_permanent_http_error_is_not_retried(self):
        from unittest.mock import Mock
        response = Mock(status_code=403)
        session = Mock()
        session.post.side_effect = m.requests.HTTPError("forbidden", response=response)
        with self.assertRaises(m.requests.HTTPError):
            m.gobasic_search_response(session, "https://example.dk/gbapi/search/getPage", {}, {}, m.SourceStatus("Test", "https://example.dk/"))
        self.assertEqual(session.post.call_count, 1)

    def test_gobasic_repeated_timeout_keeps_a_real_error(self):
        from unittest.mock import Mock, patch
        source = {"name": "Test", "home_url": "https://example.dk/", "gobasic_dynamic_list": True}
        shell = BeautifulSoup('<div class="archive-search-result" data-config="{}"></div>', "html.parser")
        status = m.SourceStatus("Test", source["home_url"])
        session = Mock()
        session.post.side_effect = m.requests.ReadTimeout("vedvarende timeout")
        with patch.object(m.time, "sleep"):
            pages = m.gobasic_dynamic_listing_pages(session, source, shell, source["home_url"], status, 3)
        self.assertEqual(pages, [])
        self.assertEqual(session.post.call_count, 2)
        self.assertTrue(status.errors)

    def test_successful_source_retry_does_not_recreate_old_warning(self):
        from unittest.mock import Mock, patch
        source = {"name": "Færdselsstyrelsen", "home_url": "https://www.fstyr.dk/"}
        failed = m.SourceStatus(source["name"], source["home_url"], errors=["Liste kunne ikke hentes: timeout"])
        succeeded = m.SourceStatus(source["name"], source["home_url"], listing_pages=2, article_candidates=30, methods=["HTML", "GoBasic API"], fast_mode=True)
        config = dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG.update(source_retry_attempts=2, source_retry_wait_seconds=0)
            with patch.object(m, "collect_source", side_effect=[([], failed), ([], succeeded)]), patch.object(m, "create_session", return_value=Mock()):
                _, statuses = m.collect_fresh_items([source], set(), {source["name"]: {"expected_candidate_count": 90}}, fast=True)
        finally:
            m.RUNTIME_CONFIG.clear(); m.RUNTIME_CONFIG.update(config)
        self.assertEqual(statuses[0].self_test, "pass")
        self.assertFalse(statuses[0].public_warning)
        self.assertEqual(statuses[0].errors, [])
        self.assertEqual(statuses[0].recovery_errors, failed.errors)

    def test_dream_sitemap_reserve_is_enabled_and_filters_old_years(self):
        from unittest.mock import patch
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "DREAM")
        self.assertFalse(source["disable_sitemap"])
        xml = b'<urlset><url><loc>https://dreamgruppen.dk/nyheder/2026/november/ny-analyse</loc></url><url><loc>https://dreamgruppen.dk/nyheder/2025/november/gammel-analyse</loc><lastmod>2026-11-17</lastmod></url><url><loc>https://dreamgruppen.dk/om-os</loc></url></urlset>'
        response = types.SimpleNamespace(content=xml)
        with patch.object(m, "sitemap_seed_urls", return_value=["https://dreamgruppen.dk/sitemap.xml"]), patch.object(m, "fetch", return_value=response):
            candidates = m.discover_sitemap_candidates(None, source, m.SourceStatus("DREAM", source["home_url"]))
        self.assertEqual(len(candidates), 1)
        self.assertIn("/2026/", next(iter(candidates.values())).url)
        self.assertIsNone(next(iter(candidates.values())).published)

    def test_nature_fast_budget_keeps_daily_deep_archive_enabled(self):
        source = next(s for s in m.load_sources_config(Path("sources.json")) if s["name"] == "Ministeriet for Natur og Dyrevelfærd")
        self.assertEqual(source["fast_listing_pages"], 2)
        self.assertTrue(source["historical_start_urls"])
        self.assertFalse(source.get("disable_sitemap", False))


class UpdateGateTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 10, 29, 12, tzinfo=timezone.utc)

    def stamp(self, minutes=5, version="8.0"):
        return {"version": version, "updated_at": (self.now - m.timedelta(minutes=minutes)).isoformat()}

    def test_primary_slots_in_danish_time(self):
        cases = {
            "2026-12-12T04:36:00Z": "2026-12-12T04:07:00Z",  # kl. 05.36
            "2026-12-12T04:37:00Z": "2026-12-12T04:37:00Z",  # kl. 05.37, ny opdatering
            "2026-12-12T05:07:00Z": "2026-12-12T05:07:00Z",  # kl. 06.07
            "2026-12-12T05:37:00Z": "2026-12-12T05:37:00Z",  # kl. 06.37
            "2026-12-12T17:03:00Z": "2026-12-12T16:37:00Z",  # kl. 18.03
            "2026-12-12T17:47:00Z": "2026-12-12T17:37:00Z",  # kl. 18.47, samme tidsrum som :37
            "2026-12-12T23:02:00Z": "2026-12-12T22:37:00Z",  # kl. 00.02, forrige tidsrum
            "2026-12-12T23:37:00Z": "2026-12-12T23:37:00Z",  # kl. 00.37, ny opdatering
            "2026-06-12T04:38:00Z": "2026-06-12T04:37:00Z",  # kl. 06.38 i sommertid
            "2026-10-25T01:03:00Z": "2026-10-25T00:37:00Z",  # før :07 i den gentagne time
            "2026-10-25T01:07:00Z": "2026-10-25T01:07:00Z",  # anden forekomst af kl. 02
        }
        for now, expected in cases.items():
            self.assertEqual(gate.update_slot(datetime.fromisoformat(now)), datetime.fromisoformat(expected))

    def test_each_public_view_uses_its_own_slot_and_only_retries_degraded_once(self):
        slot = gate.update_slot(self.now)
        failures = [{"crawl_ok": False, "errors": ["ConnectTimeoutError"]}] * 5
        healthy = [{"crawl_ok": True}] * 15
        self.assertEqual(gate.schedule_decision(dict(self.stamp(), crawl_slot=slot.isoformat()), self.now, slot), (False, False))
        self.assertEqual(gate.schedule_decision(dict(self.stamp(), crawl_slot=(slot-m.timedelta(hours=1)).isoformat()), self.now, slot), (True, False))
        disrupted = dict(self.stamp(11), sources=failures + healthy, crawl_slot=slot.isoformat())
        self.assertEqual(gate.schedule_decision(disrupted, self.now, slot), (True, True))
        self.assertEqual(gate.schedule_decision(dict(disrupted, crawl_slot_retry=True), self.now, slot), (False, False))
        self.assertEqual(gate.schedule_decision(dict(disrupted, updated_at=self.stamp(9)["updated_at"]), self.now, slot), (False, False))
        self.assertEqual(gate.choose_runner([disrupted], self.now), gate.INDEPENDENT_RUNNER)
        arm = dict(disrupted, crawl_runner=gate.ALTERNATE_RUNNER)
        self.assertEqual(gate.choose_runner([arm], self.now), gate.INDEPENDENT_RUNNER)
        reserve = dict(arm, crawl_runner=gate.INDEPENDENT_RUNNER)
        self.assertEqual(gate.choose_runner([reserve], self.now), gate.ALTERNATE_RUNNER)
        self.assertEqual(gate.choose_runner([dict(reserve, sources=healthy)], self.now), gate.INDEPENDENT_RUNNER)
        self.assertEqual(gate.choose_runner([dict(arm, **self.stamp(75))], self.now), gate.ALTERNATE_RUNNER)
        self.assertEqual(gate.choose_runner([dict(arm, sources=healthy)], self.now), gate.ALTERNATE_RUNNER)
        self.assertEqual(gate.choose_runner([dict(disrupted, sources=[{"crawl_ok": False, "errors": ["404 Not Found"]}] * 5 + healthy)], self.now), gate.PRIMARY_RUNNER)
        newer = dict(disrupted, updated_at=self.now.isoformat())
        self.assertEqual(gate.latest_runner_status(self.stamp(), newer), [newer])

    def test_missing_slot_stops_reselecting_busy_reserve_before_65_minutes(self):
        slot = gate.update_slot(self.now)
        now = slot + m.timedelta(minutes=1)
        for label in (gate.INDEPENDENT_RUNNER, gate.ALTERNATE_RUNNER):
            previous = slot - m.timedelta(minutes=30)
            status = dict(crawl_runner=label, crawl_slot=previous.isoformat(),
                          updated_at=(previous + m.timedelta(minutes=9)).isoformat())
            self.assertEqual(gate.choose_runner([status], now), label)
            # Mellemste job fik ingen maskine. Sidste resultat er kun 52 minutter gammelt.
            fallback = gate.choose_runner([status], now + m.timedelta(minutes=30))
            self.assertIn(fallback, (gate.PRIMARY_RUNNER, gate.ALTERNATE_RUNNER))
            self.assertNotEqual(fallback, label)
            for bad in (None, "ugyldig", "2026-10-29T10:37:00"):
                self.assertEqual(gate.choose_runner([dict(status, crawl_slot=bad)], now), label)

    def test_reserve_leaves_repeated_dns_failure_but_not_one_off_or_http_failure(self):
        for count, error, expected in ((1, "NameResolutionError", gate.INDEPENDENT_RUNNER),
                                       (2, "Failed to resolve pet.dk", gate.ALTERNATE_RUNNER),
                                       (3, "HTTP 404", gate.INDEPENDENT_RUNNER)):
            row = dict(crawl_ok=False, errors=[error], issue_slots=count)
            status = dict(self.stamp(), crawl_runner=gate.INDEPENDENT_RUNNER, sources=[row])
            self.assertEqual(gate.choose_runner([status], self.now), expected)
            self.assertEqual(gate.choose_runner([dict(status, crawl_runner=gate.PRIMARY_RUNNER)], self.now),
                             gate.PRIMARY_RUNNER)

    def test_invalid_missing_or_future_status_never_blocks_update(self):
        slot = gate.update_slot(self.now)
        for bad in (None, {}, {"version": "8.0", "updated_at": "forkert"},
                    dict(self.stamp(-10), crawl_slot=slot.isoformat())):
            self.assertEqual(gate.schedule_decision(bad, self.now, slot), (True, False))

    def test_status_network_failure_still_runs_and_emits_workflow_outputs(self):
        import os
        from unittest.mock import patch
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            env = {"VIEW": "agency", "MODE": "fast", "FORCE_UPDATE": "false",
                   "GITHUB_OUTPUT": str(output), "PAGES_URL": "https://example.dk/"}
            with patch.dict(os.environ, env), patch.object(gate, "read_public_status", side_effect=TimeoutError()), \
                    patch.object(gate, "read_failed_attempt", return_value=None):
                self.assertEqual(gate.main(), 0)
            result = dict(line.split("=", 1) for line in output.read_text().splitlines())
            self.assertEqual(result["run"], "true")
            self.assertEqual(result["runner"], gate.PRIMARY_RUNNER)
            self.assertEqual(result["retry"], "false")
            self.assertIsNotNone(datetime.fromisoformat(result["slot"]).tzinfo)

    def test_partially_uploaded_upgrade_keeps_previous_site_while_old_workflow_remains(self):
        import os
        from unittest.mock import patch
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            with patch.dict(os.environ, {"UPDATE_EVENT": "push", "GITHUB_OUTPUT": str(output)}, clear=True):
                self.assertEqual(gate.main(), 0)
            self.assertEqual(output.read_text(), "run=false\nmode=fast\n")

    def test_publish_is_serial_but_crawls_and_audits_are_not(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("YAML-validering køres særskilt, når PyYAML er installeret.")
        parent = yaml.load(Path(".github/workflows/pages.yml").read_text(), Loader=yaml.BaseLoader)
        workflow = yaml.load(Path(".github/workflows/pages-view.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertNotIn("needs", parent["jobs"]["minister"])
        self.assertNotIn("needs", parent["jobs"]["agency"])
        self.assertEqual(parent["jobs"]["minister"]["with"]["view"], "minister")
        self.assertEqual(parent["jobs"]["agency"]["with"]["view"], "agency")
        self.assertIn("inputs.view", workflow["concurrency"]["group"])
        self.assertIn("'live' || 'audit'", workflow["concurrency"]["group"])
        jobs = workflow["jobs"]
        self.assertNotIn("environment", jobs["crawl"])
        self.assertIn("environment", jobs["publish"])
        self.assertEqual(jobs["publish"]["needs"], ["crawl", "recover"])
        self.assertEqual(jobs["recover"]["permissions"], {"contents": "read"})
        self.assertNotIn("environment", jobs["recover"])
        self.assertIn("needs.crawl.result == 'success'", jobs["publish"]["if"])
        self.assertIn("!cancelled()", jobs["publish"]["if"])
        self.assertEqual(jobs["store-audit"]["needs"], "crawl")
        download = next(step for step in jobs["publish"]["steps"]
                        if step.get("uses", "").startswith("actions/download-artifact@"))
        self.assertIn("|| needs.crawl.outputs.artifact", download["with"]["name"])
        self.assertEqual(jobs["publish"]["concurrency"]["queue"], "max")
        self.assertEqual(jobs["publish"]["concurrency"], jobs["store-audit"]["concurrency"])


class IndependentPublicationTests(unittest.TestCase):
    def test_partial_publication_keeps_sibling_and_total_failure_keeps_both(self):
        import shutil
        import pages_pipeline as pipe

        def candidate(folder, timestamp, healthy):
            public = folder / "public"
            (public / "archive").mkdir(parents=True)
            (folder / "data").mkdir()
            for name in pipe.PUBLIC_FILES:
                (public / name).write_text(folder.name, encoding="utf-8")
            pipe.write_json(public / "status.json", {"updated_at": timestamp, "healthy_sources": healthy})
            (public / "archive" / "2026.json").write_text("{}", encoding="utf-8")
            (folder / "data" / "archive.json").write_text(folder.name, encoding="utf-8")

        with TemporaryDirectory() as work:
            root = Path(work)
            state = root / "state"
            before = "2026-12-12T10:00:00+00:00"
            after = "2026-12-12T10:30:00+00:00"
            candidate(state / "minister", before, 22)
            candidate(state / "agency", before, 79)
            updated = root / "updated"
            candidate(updated, after, 20)
            self.assertTrue(pipe.receive_live(root, state, updated, root / "live", "minister", "https://example.dk/"))
            self.assertEqual(pipe.validate_public(root / "live")["updated_at"], after)
            self.assertEqual(pipe.validate_public(root / "live" / "styrelsesnyt")["updated_at"], before)
            self.assertEqual((root / "live" / "styrelsesnyt" / "index.html").read_text(), "agency")

            unavailable = root / "unavailable"
            candidate(unavailable, after, 0)
            self.assertFalse(pipe.receive_live(root, state, unavailable, root / "unused", "agency", "https://example.dk/"))
            self.assertTrue((state / "agency" / "last_failure.json").is_file())
            self.assertFalse((root / "unused").exists())
            self.assertEqual(pipe.validate_public(state / "agency" / "public")["updated_at"], before)

            older = root / "older"
            shutil.copytree(updated, older)
            pipe.write_json(older / "public" / "status.json", {"updated_at": before, "healthy_sources": 22})
            with self.assertRaisesRegex(ValueError, "nyere resultat"):
                pipe.receive_live(root, state, older, root / "stale", "minister", "https://example.dk/")


class DateRegressionTests(unittest.TestCase):
    def test_explicit_publication_sibling_survives_large_gobasic_article(self):
        soup = BeautifulSoup('<div class="news-page"><h1>En rigtig nyhed</h1><span>Publiceret </span><span data-date="2026-10-09T08:21:00Z">09-10-2026</span><p>' + ('Lang artikeltekst. ' * 100) + 'Mødet er den 1. januar 2020.</p></div>', "html.parser")
        self.assertEqual(m.date_from_soup(soup).isoformat(), "2026-10-09T08:21:00+00:00")
        unrelated = BeautifulSoup('<h1>En rigtig nyhed</h1><span>Frist</span><span data-date="2026-10-09T08:21:00Z">09-10-2026</span>', "html.parser")
        self.assertIsNone(m.date_from_soup(unrelated))

    def test_mst_article_uses_publication_time_but_never_updated_metadata(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Miljøstyrelsen")
        soup = BeautifulSoup('<meta name="Search.Updated" content="2026-10-26"><h1>En rigtig nyhed</h1><time datetime="2026-10-22T09:13:25Z"><p class="ArticleDate_ArticleDate__NIJDx">22. oktober 2026</p></time>', "html.parser")
        self.assertEqual(m.date_from_soup(soup, source).isoformat(), "2026-10-22T09:13:25+00:00")
        soup.find("time").decompose()
        self.assertIsNone(m.date_from_soup(soup, source))


    def test_dst_cludo_publication_metadata(self):
        soup = BeautifulSoup(
            '<meta property="cludo:DstPubReleaseDateTime" content="07-09-2026 08:00">',
            "html.parser",
        )
        self.assertEqual(m.date_from_soup(soup, {}).date().isoformat(), "2026-09-07")

    def test_dst_listing_row_supplies_safe_date(self):
        soup = BeautifulSoup(
            '''<div class="row release-row"><span>Nyt fra Danmarks Statistik / <time>8.9.2026</time></span>
            <div class="flash-link"><a href="/nyt/52342">Rekordhøj eksport af varer og tjenester i juli</a></div>
            <p>I juli steg den samlede eksport.</p></div>''',
            "html.parser",
        )
        source = {
            "name": "Danmarks Statistik",
            "home_url": "https://www.dst.dk/",
            "start_urls": ["https://www.dst.dk/da/Statistik/udgivelser"],
            "article_prefixes": ["/nyt/"],
            "allow_plain_listing_date": True,
        }
        anchor = soup.find("a")
        _, _, published, _ = m.listing_fields(
            anchor, "https://www.dst.dk/nyt/52342", source["start_urls"][0], source
        )
        self.assertEqual(published.date().isoformat(), "2026-09-08")

    def test_danish_abbreviated_listing_month(self):
        self.assertEqual(m.parse_date("13 aug. 2026").date().isoformat(), "2026-08-13")

    def test_danish_weekday_listing_date(self):
        self.assertEqual(m.exact_date_text("onsdag den 3. juni 2026").date().isoformat(), "2026-06-03")

    def test_listing_date_accepts_terminal_sentence_period(self):
        self.assertEqual(m.exact_date_text("01. juli 2026.").date().isoformat(), "2026-07-01")

    def test_kulturministeriet_plain_listing_date(self):
        soup = BeautifulSoup('''<article><a href="/aktuelt/nyheder/test"><h2>Kulturminister vil beskytte det danske sprog</h2></a><p>Manchet.</p><span>20.08.2026</span></article>''', "html.parser")
        source = {"name":"Kulturministeriet","home_url":"https://kum.dk/","start_urls":["https://kum.dk/aktuelt/nyheder"],"article_prefixes":["/aktuelt/nyheder/"],"allow_plain_listing_date":True}
        _, _, published, _ = m.listing_fields(soup.find("a"), "https://kum.dk/aktuelt/nyheder/test", "https://kum.dk/aktuelt/nyheder", source)
        self.assertEqual(published.date().isoformat(), "2026-08-20")

    def test_baebm_date_after_h1(self):
        soup = BeautifulSoup('<h1>Nyhed</h1><div>07-08-2026</div><p>Brødtekst med 15-09-2026.</p>', "html.parser")
        self.assertEqual(m.date_from_soup(soup, {"allow_unlabeled_after_h1_date": True}).date().isoformat(), "2026-08-07")

    def test_svmn_date_before_h1(self):
        soup = BeautifulSoup('<div>17-08-2026</div><h1>Knap 100.000 danskere har fået glæde af kørselsfradraget</h1>', "html.parser")
        self.assertEqual(m.date_from_soup(soup, {"allow_unlabeled_header_date": True}).date().isoformat(), "2026-08-17")

    def test_configured_article_data_date_is_source_scoped(self):
        soup = BeautifulSoup(
            '<h1>Nyhed</h1><span class="datetime" data-date="2026-05-27T12:10:26Z">27-05-2026</span>',
            "html.parser",
        )
        self.assertIsNone(m.date_from_soup(soup, {}))
        source = {"article_date_selectors": [".datetime[data-date]"]}
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-05-27")

    def test_kefm_body_date_is_not_publication_date(self):
        soup = BeautifulSoup('<meta property="article:published_time" content="2026-07-02T09:00:00+02:00"><h1>Tommy Ahlers er ny bestyrelsesformand</h1><p>Tiltræder den 15. august 2026.</p>', "html.parser")
        self.assertEqual(m.date_from_soup(soup, {}).date().isoformat(), "2026-07-02")

    def test_statsministeriet_date_after_h1(self):
        soup = BeautifulSoup('<h1>Statsministeren skal drøfte luftforsvar med præsident Zelenskyy i Kyiv på flagdag</h1><ul><li>23.08.2026</li><li>Mette Frederiksen</li></ul><p>Brødtekst med 24.08.2026.</p>', "html.parser")
        source = {"allow_unlabeled_after_h1_date": True, "after_h1_date_max_text_nodes": 10}
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-08-23")

    def test_kulturministeriet_article_header_date(self):
        soup = BeautifulSoup('<h1>Kulturminister vil beskytte det danske sprog</h1><p>Kort manchet.</p><span>Pressemeddelelse</span><span>Nyhed</span><div>20.08.2026</div><p>Brødtekst med 01.09.2026.</p>', "html.parser")
        source = {"allow_unlabeled_after_h1_date": True, "after_h1_date_max_text_nodes": 12}
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-08-20")

    def test_kulturministeriet_prefers_article_lead_over_site_metadata(self):
        title = "For få bruger kulturpasset: Nu tager kulturministeren konsekvensen"
        correct_lead = (
            "Færre unge end forventet har søgt om at få et digitalt kulturpas. "
            "Derfor afsætter kulturministeren 20 mio. kr. til, at flere unge kan "
            "blive en del af skræddersyede kulturpasforløb."
        )
        soup = BeautifulSoup(
            '''<script type="application/ld+json">{"@type":"NewsArticle","description":"Kulturministeriets væsentligste opgaver består i ministerrådgivning og lovgivningsmæssige initiativer."}</script>
            <meta name="description" content="Kulturministeriets væsentligste opgaver består i ministerrådgivning og lovgivningsmæssige initiativer.">
            <main><h1>For få bruger kulturpasset: Nu tager kulturministeren konsekvensen</h1><p>Færre unge end forventet har søgt om at få et digitalt kulturpas. Derfor afsætter kulturministeren 20 mio. kr. til, at flere unge kan blive en del af skræddersyede kulturpasforløb.</p></main>''',
            "html.parser",
        )
        self.assertEqual(
            m.description_from_soup(soup, title, [".manchet", ".lead", ".intro"]),
            correct_lead,
        )

    def test_regeringen_boilerplate_is_replaced_by_visible_lead(self):
        title = "Dansk økonomi står stærkt trods global uro"
        lead = "Nye tal viser høj beskæftigelse og robuste offentlige finanser trods usikre internationale markeder."
        soup = BeautifulSoup(
            f'''<meta name="description" content="Indholdet på denne side er leveret af Indenrigs- og Sundhedsministeriet.">
            <main><h1>{title}</h1><p class="lead">{lead}</p></main>''',
            "html.parser",
        )
        self.assertTrue(m.is_boilerplate_description(
            "Indholdet på denne side vedrører regeringen Mette Frederiksen II (2022-2026)"
        ))
        self.assertEqual(m.description_from_soup(soup, title, [".lead"]), lead)

    def test_kulturministeriet_keeps_completed_one_time_schema_refresh(self):
        sources = json.loads(Path("sources.json").read_text(encoding="utf-8"))
        kulturministeriet = next(source for source in sources if source["name"] == "Kulturministeriet")
        self.assertEqual(kulturministeriet["refresh_before_schema"], 11)
        self.assertLessEqual(kulturministeriet["refresh_before_schema"], m.ARCHIVE_SCHEMA_VERSION)

    def test_mgtp_date_after_h1_corrects_body_event_date(self):
        soup = BeautifulSoup('<h1>Naturstyrelsen har skudt problemulv nær Houstrup</h1><div>14-08-2026</div><span>Nyhed</span><p>Naturstyrelsen har torsdag den 13. august skudt en problemulv.</p>', "html.parser")
        source = {"allow_unlabeled_after_h1_date": True, "after_h1_date_max_text_nodes": 8}
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-08-14")

    def test_mssb_date_after_lead(self):
        soup = BeautifulSoup('<h1>Gode råd til voksne og forældre: Tal med dit barn om kriser</h1><h2>Nu lanceres syv gode råd til voksne.</h2><ul><li>26.08.2026</li></ul><p>Brødtekst.</p>', "html.parser")
        source = {"allow_unlabeled_after_h1_date": True, "after_h1_date_max_text_nodes": 12}
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-08-26")

    def test_mim_date_after_lead(self):
        soup = BeautifulSoup('<h1>TotalEnergies politianmeldt for oliespild og kemikalieudledninger i Nordsøen</h1><p>Miljøstyrelsen har politianmeldt firmaet.</p><div>21. august 2026</div><p>Den 20. august har Miljøstyrelsen politianmeldt virksomheden.</p>', "html.parser")
        source = {"allow_unlabeled_after_h1_date": True, "after_h1_date_max_text_nodes": 14}
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-08-21")

    def test_baebm_prefers_article_h1_over_generic_og_title(self):
        soup = BeautifulSoup('<meta property="og:title" content="Børne-, Ældre- og Boligministeriet"><h1>Ny undersøgelse viser stor tilfredshed blandt forældre til børn i dagtilbud</h1>', "html.parser")
        source = {"name": "Børne-, Ældre- og Boligministeriet"}
        self.assertEqual(m.title_from_soup(soup, source), "Ny undersøgelse viser stor tilfredshed blandt forældre til børn i dagtilbud")

    def test_dekommissionering_strips_official_site_suffix_from_title(self):
        soup = BeautifulSoup(
            '<meta property="og:title" content="Åbent hus på Dansk Dekommissionering - Dansk Dekommissionering">',
            "html.parser",
        )
        source = {
            "name": "Dansk Dekommissionering",
            "title_suffixes": [" - Dansk Dekommissionering"],
        }
        self.assertEqual(
            m.title_from_soup(soup, source),
            "Åbent hus på Dansk Dekommissionering",
        )


class IdentityAndSafetyTests(unittest.TestCase):
    def item(self, source, title, url, day):
        dt = datetime.fromisoformat(day + "T08:00:00+00:00")
        return m.with_item_identity(m.Item(source, title, url, dt, "Kort beskrivelse"), first_seen_at=dt)

    def test_article_id_is_url_independent(self):
        title = "Samme transportnyhed med en lang og tydelig titel"
        a = self.item("By-, Land- og Transportministeriet", title, "https://trm.dk/nyheder/samme", "2026-04-02")
        b = self.item("By-, Land- og Transportministeriet", title, "https://bltm.dk/nyheder/samme", "2026-04-02")
        self.assertEqual(a.article_id, b.article_id)

    def test_cross_source_duplicate(self):
        title = "Regeringen lancerer en ny samlet indsats for grøn omstilling i Danmark"
        a = self.item("Regeringen.dk", title, "https://regeringen.dk/a", "2026-08-20")
        b = self.item("Klima-, Energi- og Forsyningsministeriet", title, "https://kefm.dk/b", "2026-08-20")
        self.assertTrue(m.duplicate_match(a, b))

    def test_agency_config_has_exactly_83_unique_official_sources(self):
        raw = json.loads(Path("agency_sources.json").read_text(encoding="utf-8"))
        sources = m.load_sources_config(Path("agency_sources.json"))
        names = [source["name"] for source in sources]
        self.assertEqual(len(sources), 83)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(source.get("responsible_ministry") for source in sources))
        self.assertEqual(raw["defaults"]["max_listing_pages"], 12)
        self.assertEqual(
            sorted(source["responsible_ministry"] for source in sources).count("Justitsministeriet"),
            10,
        )
        for source in sources:
            self.assertTrue(source.get("start_urls"), source["name"])
            for url in [source.get("home_url", ""), *source["start_urls"]]:
                parsed = urlparse(url)
                self.assertEqual(parsed.scheme, "https", f"{source['name']}: {url}")
                self.assertTrue(parsed.netloc, f"{source['name']}: {url}")
        for required in (
            "Statens Administration", "DREAM", "Civilstyrelsen",
            "Tilsynet med Efterretningstjenesterne", "CPR",
            "Forsvarsministeriets Auditørkorps",
            "Udviklings- og Forenklingsstyrelsen", "It-tilsynet",
            "Styrelsen for Patientklager",
            "Forbrugerombudsmanden", "Dansk Sprognævn", "VIVE",
            "Folketingets Ombudsmand", "Rigsrevisionen",
        ):
            self.assertIn(required, names)
        for removed in (
            "Administrations- og Servicestyrelsen",
            "Havarikommissionen",
            "Skatteankestyrelsen",
            "Styrelsen for Undervisning og Kvalitet",
        ):
            self.assertNotIn(removed, names)

    def test_police_source_is_limited_to_central_rigspolitiet_news(self):
        sources = m.load_sources_config(Path("agency_sources.json"))
        police = next(source for source in sources if source["name"] == "Rigspolitiet/politi.dk")
        self.assertEqual(police["start_urls"], ["https://politi.dk/nyhedsliste?district=Rigspolitiet"])
        self.assertTrue(m.looks_like_article("https://politi.dk/rigspolitiet/nyhedsliste/central-nyhed", police))
        self.assertFalse(m.looks_like_article("https://politi.dk/koebenhavns-politi/doegnrapporter/lokal-rapport", police))

    def test_agency_redesign_routes_are_current(self):
        sources = {source["name"]: source for source in m.load_sources_config(Path("agency_sources.json"))}
        expected = {
            "Konkurrence- og Forbrugerstyrelsen": "https://www.kfst.dk/Menu/Presse",
            "Danmarks Domstole/Domstolsstyrelsen": "https://domstoldk.euwest01.umbraco.io/aktuelt/",
            "Rigspolitiet/politi.dk": "https://politi.dk/nyhedsliste?district=Rigspolitiet",
            "PET": "https://pet.dk/",
            "Forsyningstilsynet": "https://forsyningstilsynet.dk/nyheder",
            "DMI": "https://www.dmi.dk/nyhedsoverblik",
            "Banedanmark": "https://www.bane.dk/da/Presse/Pressemeddelelser",
            "Det Nationale Forskningscenter for Arbejdsmiljø": "https://nfa.dk/nyt/",
            "Hjemmeværnet": "https://www.hjemmevaernet.dk/da/aktuelt/",
            "Skattestyrelsen": "https://sktst.dk/nyheder-og-pressemeddelelser",
            "Finanstilsynet": "https://www.finanstilsynet.dk/nyheder-og-presse/nyheder-og-pressemeddelelser",
            "Sundhedsstyrelsen": "https://www.sst.dk/nyheder",
            "Sundhedsdatastyrelsen": "https://sundhedsdatastyrelsen.dk/nyheder",
            "Slots- og Kulturstyrelsen": "https://slks.dk/nyheder/",
            "It-tilsynet": "https://itti.dk/publikationer",
            "Rigsarkivet": "https://www.rigsarkivet.dk/nyheder/",
            "Ankestyrelsen": "https://www.ast.dk/nyhedsarkiv",
        }
        for name, url in expected.items():
            self.assertIn(url, sources[name]["start_urls"], name)

        banedanmark = sources["Banedanmark"]
        self.assertTrue(m.looks_like_article(
            "https://www.bane.dk/da/Presse/Pressemeddelelser/Banedanmark-faar-ny-direktoer-for-Vedligehold",
            banedanmark,
        ))
        self.assertTrue(m.looks_like_article(
            "https://www.bane.dk/Presse/Pressemeddelelser/Nye-spor-og-perroner-paa-Kvissel-Station",
            banedanmark,
        ))
        self.assertEqual(
            m.public_url_for_source(
                "https://www.bane.dk/Presse/Pressemeddelelser/Nye-spor-og-perroner-paa-Kvissel-Station",
                banedanmark,
            ),
            "https://www.bane.dk/da/Presse/Pressemeddelelser/Nye-spor-og-perroner-paa-Kvissel-Station",
        )
        self.assertFalse(m.looks_like_article("https://www.bane.dk/da/om-banedanmark", banedanmark))

        self.assertEqual(
            sources["Danmarks Domstole/Domstolsstyrelsen"]["public_origin"],
            "https://www.domstol.dk",
        )
        self.assertTrue(sources["Ankestyrelsen"]["gobasic_dynamic_list"])
        self.assertEqual(sources["DMI"]["start_urls"], ["https://www.dmi.dk/nyhedsoverblik"])
        self.assertEqual(sources["DMI"]["listing_page_delay_seconds"], 3)
        self.assertEqual(sources["DMI"]["listing_read_timeout_seconds"], 60)
        self.assertTrue(sources["DMI"]["allow_partial_on_pagination_throttle"])
        self.assertTrue(sources["DMI"]["allow_partial_pagination_failure"])
        self.assertEqual(
            sources["Færdselsstyrelsen"]["article_date_selectors"],
            [".datetime[data-date]"],
        )
        self.assertEqual(sources["Forsvaret/Forsvarskommandoen"]["listpage_item_count"], 50)
        self.assertEqual(
            sources["Forsvarsministeriets Materiel- og Indkøbsstyrelse"]["listpage_item_count"],
            30,
        )
        self.assertEqual(sources["Beredskabsstyrelsen"]["listpage_item_count"], 50)
        self.assertEqual(sources["Styrelsen for Samfundssikkerhed"]["listing_read_timeout_seconds"], 60)
        self.assertTrue(sources["Styrelsen for Samfundssikkerhed"]["allow_partial_pagination_failure"])
        dekom = sources["Dansk Dekommissionering"]
        self.assertTrue(m.looks_like_article(
            "https://dekom.dk/2026/08/28/aabent-hus-paa-dansk-dekommissionering/",
            dekom,
        ))
        self.assertFalse(m.looks_like_article("https://dekom.dk/nyheder/", dekom))
        self.assertLessEqual(dekom["refresh_before_schema"], m.ARCHIVE_SCHEMA_VERSION)
        self.assertEqual(sources["Erhvervsstyrelsen"]["ritzau_pressroom_id"], 11727618)
        self.assertTrue(sources["Erhvervsstyrelsen"]["ritzau_supplemental"])
        self.assertTrue(sources["Erhvervsstyrelsen"]["require_listing_date"])
        self.assertEqual(
            sources["Erhvervsstyrelsen"]["verified_archive_file"],
            "erst_verified_archive.json",
        )
        self.assertTrue(sources["Erhvervsstyrelsen"]["verified_archive_ignores_cloudflare_403"])
        self.assertNotIn("historical_start_urls", sources["Erhvervsstyrelsen"])
        self.assertEqual(sources["Erhvervsstyrelsen"]["refresh_before_schema"], 17)
        self.assertLessEqual(
            sources["Erhvervsstyrelsen"]["refresh_before_schema"],
            m.ARCHIVE_SCHEMA_VERSION,
        )
        self.assertEqual(
            sources["Konkurrence- og Forbrugerstyrelsen"]["sitemap_urls"],
            ["https://kfst.dk/sitemap"],
        )
        self.assertTrue(sources["Konkurrence- og Forbrugerstyrelsen"]["disable_listing_pagination"])
        self.assertFalse(sources["Konkurrence- og Forbrugerstyrelsen"]["disable_sitemap"])
        self.assertTrue(sources["Forbrugerombudsmanden"]["umbraco_search_api"])
        self.assertEqual(sources["Forbrugerombudsmanden"]["refresh_before_schema"], m.ARCHIVE_SCHEMA_VERSION)
        self.assertTrue(sources["VIVE"]["vive_news_api"])
        self.assertEqual(sources["VIVE"]["refresh_before_schema"], m.ARCHIVE_SCHEMA_VERSION)
        self.assertTrue(sources["Rigsrevisionen"]["gobasic_dynamic_list"])
        self.assertTrue(sources["Folketingets Ombudsmand"]["allow_unlabeled_after_h1_date"])
        self.assertTrue(sources["Dansk Sprognævn"]["pagination_next_only"])
        self.assertEqual(sources["Sundhedsstyrelsen"]["ritzau_pressroom_id"], 13561973)
        self.assertTrue(sources["Rigsarkivet"]["disable_feeds"])
        self.assertEqual(sources["Rigsarkivet"]["refresh_before_schema"], 12)
        self.assertLessEqual(sources["Rigsarkivet"]["refresh_before_schema"], m.ARCHIVE_SCHEMA_VERSION)
        self.assertTrue(sources["Banedanmark"]["always_fetch_articles"])
        self.assertEqual(sources["Banedanmark"]["content_consistency_review_threshold"], 1)
        self.assertEqual(
            sources["Banedanmark"]["historical_start_urls"],
            ["https://www.bane.dk/da/Presse/Pressemeddelelser?take=100"],
        )
        self.assertEqual(sources["Banedanmark"]["refresh_before_schema"], 16)
        self.assertLessEqual(sources["Banedanmark"]["refresh_before_schema"], m.ARCHIVE_SCHEMA_VERSION)
        self.assertTrue(sources["Spillemyndigheden"]["next_index_search"])
        self.assertEqual(sources["Spillemyndigheden"]["next_index_name"], "spillemyndigheden-da")

    def test_finanstilsynet_pagination_is_not_an_article(self):
        sources = {source["name"]: source for source in m.load_sources_config(Path("agency_sources.json"))}
        source = sources["Finanstilsynet"]
        self.assertFalse(m.looks_like_article(
            "https://www.finanstilsynet.dk/nyheder-og-presse/nyheder-og-pressemeddelelser?page=3",
            source,
        ))

    def test_listing_pagination_can_be_disabled_for_sitemap_source(self):
        soup = BeautifulSoup('<a href="/vejledninger/2026/en-vejledning">2026</a>', "html.parser")
        source = {
            "name": "Konkurrence- og Forbrugerstyrelsen",
            "home_url": "https://kfst.dk/",
            "start_urls": ["https://kfst.dk/menu/presse"],
            "article_prefixes": ["/pressemeddelelser/"],
            "disable_listing_pagination": True,
        }
        anchor = soup.find("a")
        self.assertFalse(m.listing_link_candidate(
            anchor,
            "https://kfst.dk/vejledninger/2026/en-vejledning",
            "https://kfst.dk/menu/presse",
            source,
        ))

    def test_source_can_require_a_date_on_each_listing_card(self):
        body = '''<main>
          <nav><a href="/nyheder-og-notifikationer-fra-erhvervsstyrelsendk">Generel side uden dato</a></nav>
          <article><time>4. september 2026</time>
            <a href="/del-dine-erfaringer-med-baeredygtighedsrapportering">Del dine erfaringer med bæredygtighedsrapportering</a>
          </article>
        </main>'''
        source = {
            "name": "Erhvervsstyrelsen",
            "home_url": "https://erhvervsstyrelsen.dk/",
            "start_urls": ["https://erhvervsstyrelsen.dk/nyheder"],
            "article_url_regex": r"^/[a-z0-9]+(?:-[a-z0-9]+){3,}/?$",
            "allow_plain_listing_date": True,
            "require_listing_date": True,
            "disable_sitemap": True,
        }
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                url=source["start_urls"][0],
                headers={"content-type": "text/html"},
                content=body.encode(),
                text=body,
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(None, source, status)
        finally:
            m.fetch = original_fetch
        self.assertEqual(len(candidates), 1)
        candidate = next(iter(candidates.values()))
        self.assertEqual(candidate.published.date().isoformat(), "2026-09-04")

    def test_refresh_can_override_fast_mode_with_one_time_full_audit(self):
        source = {
            "name": "Testmyndighed",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "_full_audit_on_refresh": True,
        }
        calls = []
        original_collect_source = m.collect_source
        original_create_session = m.create_session
        try:
            m.create_session = lambda **_: types.SimpleNamespace(close=lambda: None)

            def fake_collect_source(session, current, known_urls, previous, *, fast, full_audit):
                calls.append((fast, full_audit))
                status = m.SourceStatus(current["name"], current["home_url"])
                status.listing_pages = 1
                status.methods.append("HTML")
                return [], status

            m.collect_source = fake_collect_source
            _, statuses = m.collect_fresh_items([source], set(), {}, fast=True)
        finally:
            m.collect_source = original_collect_source
            m.create_session = original_create_session
        self.assertEqual(calls, [(False, True)])
        self.assertFalse(statuses[0].fast_mode)

    def test_domstole_origin_is_canonicalized_and_published_on_public_host(self):
        source = {
            "name": "Danmarks Domstole/Domstolsstyrelsen",
            "home_url": "https://www.domstol.dk/",
            "start_urls": ["https://domstoldk.euwest01.umbraco.io/aktuelt/"],
            "extra_hosts": ["domstoldk.euwest01.umbraco.io"],
            "public_origin": "https://www.domstol.dk",
            "article_prefixes": ["/aktuelt/"],
        }
        origin_url = "https://domstoldk.euwest01.umbraco.io/aktuelt/2026/8/en-nyhed/"
        public_url = "https://www.domstol.dk/aktuelt/2026/8/en-nyhed/"
        self.assertTrue(m.looks_like_article(origin_url, source))
        self.assertEqual(m.canonical_url(origin_url), m.canonical_url(public_url))
        self.assertEqual(m.public_url_for_source(origin_url, source), public_url)

    def test_fudm_domain_move_preserves_identity_and_repairs_archived_links(self):
        source = next(s for s in m.load_sources_config(Path("sources.json")) if s["home_url"] == "https://fudm.dk/")
        old_url = "https://ufm.dk/aktuelt/pressemeddelelser/2026/oktober/en-rigtig-nyhed/"
        new_url = old_url.replace("ufm.dk", "fudm.dk")
        self.assertTrue(m.looks_like_article(new_url, source))
        self.assertEqual(m.canonical_url(old_url), m.canonical_url(new_url))
        self.assertEqual(m.browser_seen_alias_ids(old_url), m.browser_seen_alias_ids(new_url))
        raw = {
            "source": source["name"], "title": "En rigtig nyhed fra ministeriet",
            "url": old_url, "published": "2026-10-05T00:00:00+00:00",
            "description": "Den oprindelige beskrivelse bevares.",
            "article_id": "a6-original", "first_seen_at": "2026-10-06T12:00:00+00:00",
        }
        item = m.item_from_archive_dict(raw)
        self.assertEqual(item.url, new_url)
        self.assertEqual(item.article_id, raw["article_id"])
        self.assertEqual(item.description, raw["description"])
        self.assertEqual(item.first_seen_at.isoformat(), raw["first_seen_at"])
        self.assertEqual(item.published.isoformat(), raw["published"])
        current = m.Item(source["name"], item.title, new_url, item.published, item.description)
        self.assertEqual(len(m.merge_archive([item], [current])), 1)
        raw["url"] = "https://www.digmin.dk/digitalisering/nyheder/nyhedsarkiv/2026/jan/en-nyhed"
        self.assertEqual(m.item_from_archive_dict(raw).url, raw["url"])

    def test_old_archive_candidate_without_date_is_excluded_before_fetch(self):
        source = {"name": "Testministeriet", "home_url": "https://example.dk/"}
        original_fetch = m.fetch
        previous_rejections = dict(m.REJECTED_CANDIDATES)
        try:
            def forbidden_fetch(*args, **kwargs):
                self.fail("Et gammelt årsarkiv skal ikke hente artiklen for at finde en dato.")
            m.fetch = forbidden_fetch
            m.REJECTED_CANDIDATES.clear()
            status = m.SourceStatus(source["name"], source["home_url"])
            for year in (2020, 2021, 2022, 2025):
                candidate = m.Candidate(f"https://example.dk/nyheder/{year}/juni/en-gammel-nyhed/", "En gammel nyhed uden datofelt")
                self.assertIsNone(m.item_from_candidate(None, source, candidate, status))
            self.assertEqual(status.article_fetches, 0)
            self.assertTrue(all(row["reason"] == "before_archive_start" for row in m.REJECTED_CANDIDATES.values()))
            status.methods.append("HTML")
            status.article_candidates = 4
            m.evaluate_source_self_test(status)
            self.assertEqual(status.self_test, "pass")
        finally:
            m.fetch = original_fetch
            m.REJECTED_CANDIDATES.clear(); m.REJECTED_CANDIDATES.update(previous_rejections)

    def test_feed_discovery_can_be_disabled_for_broken_feed(self):
        source = {
            "start_urls": ["https://example.dk/nyheder/"],
            "rss_urls": ["https://example.dk/feed.xml"],
            "disable_feeds": True,
        }
        self.assertEqual(m.feed_candidate_urls(source, ["https://example.dk/auto.xml"]), [])

    def test_wrapped_article_card_isolated_from_sibling_titles(self):
        soup = BeautifulSoup('''<div class="list">
          <a class="card" href="/nyheder/foerste"><span>1. september 2026</span><h2>Første rubrik</h2><p>Første manchet.</p></a>
          <a class="card" href="/nyheder/anden"><span>25. august 2026</span><h2>Anden rubrik</h2><p>Anden manchet.</p></a>
        </div>''', "html.parser")
        source = {
            "name": "Testmyndighed",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder/"],
            "article_prefixes": ["/nyheder/"],
            "allow_plain_listing_date": True,
        }
        anchor = soup.select('a[href="/nyheder/anden"]')[0]
        title, _, published, _ = m.listing_fields(
            anchor,
            "https://example.dk/nyheder/anden",
            "https://example.dk/nyheder/",
            source,
        )
        self.assertEqual(title, "Anden rubrik")
        self.assertEqual(published.date().isoformat(), "2026-08-25")

    def test_table_row_keeps_slks_title_and_date_together(self):
        soup = BeautifulSoup('''<table><tr>
          <td><h2><a href="/en-kulturhistorisk-nyhed">En kulturhistorisk nyhed</a></h2>
          <p>En kort og konkret manchet.</p></td><td>25. juli 2026</td>
        </tr><tr><td><h2><a href="/en-anden-nyhed">En anden nyhed</a></h2></td>
          <td>2. juni 2026</td></tr></table>''', "html.parser")
        source = {
            "name": "Slots- og Kulturstyrelsen",
            "home_url": "https://slks.dk/",
            "start_urls": ["https://slks.dk/nyheder/"],
            "article_url_regex": r"^/[a-z0-9][a-z0-9-]{7,}/?$",
            "allow_plain_listing_date": True,
        }
        anchor = soup.select_one('a[href="/en-kulturhistorisk-nyhed"]')
        title, _, published, _ = m.listing_fields(
            anchor,
            "https://slks.dk/en-kulturhistorisk-nyhed",
            "https://slks.dk/nyheder/",
            source,
        )
        self.assertEqual(title, "En kulturhistorisk nyhed")
        self.assertEqual(published.date().isoformat(), "2026-07-25")

    def test_gobasic_empty_archive_auto_detects_but_static_lists_add_no_calls(self):
        source = {"name": "Testministeriet", "home_url": "https://example.dk/", "article_prefixes": ["/nyheder/"]}
        config = '<div class="archive-search-result" data-config="{}"></div>'
        calls = []
        class Session:
            def post(self, url, **kwargs):
                calls.append(url)
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"pageHtml": '<div class="item"><a href="/nyheder/en-rigtig-nyhed">En rigtig nyhed</a></div>', "totalResultCount": {"All": 1}})
        status = m.SourceStatus(source["name"], source["home_url"])
        pages = m.gobasic_dynamic_listing_pages(Session(), source, BeautifulSoup(config, "html.parser"), "https://example.dk/nyheder", status, 2)
        self.assertEqual(len(pages), 1)
        self.assertEqual(len(calls), 1)
        static = BeautifulSoup(config + '<a href="/nyheder/en-statisk-nyhed">En rigtig nyhed</a>', "html.parser")
        self.assertEqual(m.gobasic_dynamic_listing_pages(Session(), source, static, "https://example.dk/nyheder", status, 2), [])
        self.assertEqual(m.gobasic_dynamic_listing_pages(Session(), source, BeautifulSoup('<div>Intet GoBasic-arkiv</div>', "html.parser"), "https://example.dk/nyheder", status, 2), [])
        self.assertEqual(len(calls), 1)
        self.assertEqual(status.errors, [])
        source["gobasic_dynamic_list"] = False
        self.assertEqual(m.gobasic_dynamic_listing_pages(Session(), source, BeautifulSoup(config, "html.parser"), "https://example.dk/nyheder", status, 2), [])
        self.assertEqual(len(calls), 1)

    def test_food_authority_www_move_preserves_archive_and_identity(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Fødevarestyrelsen")
        old_url = "https://foedevarestyrelsen.dk/nyheder/webnyheder/2026/oktober/en-rigtig-nyhed"
        new_url = old_url.replace("https://", "https://www.", 1)
        raw = {"source": source["name"], "title": "En rigtig nyhed fra styrelsen", "url": old_url, "published": "2026-10-27T00:00:00+00:00", "first_seen_at": "2026-10-27T12:00:00+00:00", "article_id": "a6-food-original"}
        item = m.item_from_archive_dict(raw)
        self.assertEqual(item.url, new_url)
        self.assertEqual(item.article_id, raw["article_id"])
        self.assertEqual(item.first_seen_at.isoformat(), raw["first_seen_at"])
        self.assertEqual(m.canonical_url(old_url), m.canonical_url(new_url))
        self.assertEqual(m.browser_seen_alias_ids(old_url), m.browser_seen_alias_ids(new_url))
        self.assertTrue(all(u.startswith("https://www.foedevarestyrelsen.dk/") for u in source["start_urls"]))

    def test_food_authority_fetches_configured_valid_origin_before_article_request(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Fødevarestyrelsen")
        old_url = "https://foedevarestyrelsen.dk/nyheder/webnyheder/2026/oktober/en-rigtig-nyhed"
        new_url = old_url.replace("https://", "https://www.", 1)
        calls = []
        original_fetch = m.fetch
        try:
            def fake_fetch(session, url, **kwargs):
                calls.append(url)
                self.assertEqual(url, new_url)
                return types.SimpleNamespace(url=new_url, text='<h1>En rigtig nyhed fra styrelsen</h1><time itemprop="datePublished" datetime="2026-10-27T10:00:00Z"></time><p>Den rigtige beskrivelse fra styrelsen.</p>')
            m.fetch = fake_fetch
            status = m.SourceStatus(source["name"], source["home_url"])
            item = m.item_from_candidate(None, source, m.Candidate(old_url, "En rigtig nyhed fra styrelsen"), status)
        finally:
            m.fetch = original_fetch
        self.assertIsNotNone(item)
        self.assertEqual(item.url, new_url)
        self.assertEqual(calls, [new_url])
        self.assertEqual(status.errors, [])
        # Publicering på en anden origin må ikke i sig selv flytte hentningen.
        self.assertEqual(m.source_fetch_url("https://origin.example/nyheder/en-nyhed", {"public_origin": "https://public.example"}), "https://origin.example/nyheder/en-nyhed")

    def test_food_authority_fast_mode_checks_both_news_streams(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Fødevarestyrelsen")
        shell = '<div class="archive-search-result" data-config="{}"></div>'
        post_calls = []
        get_calls = []
        class Session:
            def post(self, url, **kwargs):
                stream = "pressemeddelelser" if "pressemeddelelser" in kwargs["headers"]["Referer"] else "webnyheder"
                post_calls.append((stream, kwargs["json"]["page"]))
                page = f'<div class="item"><h2><a href="/nyheder/{stream}/2026/en-rigtig-nyhed">En rigtig nyhed fra {stream}</a></h2><span data-date="2026-10-27T10:00:00Z">Dato</span></div>'
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"pageHtml": page, "totalResultCount": {"All": 100}})
        original_fetch = m.fetch
        try:
            def fake_fetch(session, url, **kwargs):
                get_calls.append(url)
                return types.SimpleNamespace(url=url, text=shell, content=shell.encode(), headers={"content-type": "text/html"})
            m.fetch = fake_fetch
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(Session(), source, status, fast=True)
        finally:
            m.fetch = original_fetch
        self.assertEqual(post_calls, [("pressemeddelelser", 1), ("webnyheder", 1)])
        self.assertEqual(len(get_calls), 2)
        self.assertEqual(status.listing_pages, 4)
        self.assertEqual(len(candidates), 2)
        self.assertEqual(status.errors, [])

    def test_ombudsman_dynamic_archive_finds_dated_articles_in_empty_shell(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Folketingets Ombudsmand")
        shell = '<div class="archive-search-result" data-config="{}"></div>'
        calls = []
        class Session:
            def post(self, url, **kwargs):
                page = kwargs["json"]["page"]
                calls.append(page)
                if page > 2:
                    raise AssertionError("Kald efter sidste resultatside")
                body = f'<div class="item"><h2><a href="/find-viden/nyheder/2026/en-officiel-nyhed-{page}">En officiel nyhed {page}</a></h2><span data-date="2026-10-0{page}T10:00:00Z">Dato</span></div>'
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"pageHtml": body, "totalResultCount": {"All": 2}})
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(url=source["start_urls"][0], headers={"content-type": "text/html"}, content=shell.encode(), text=shell)
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(Session(), source, status, full_audit=True)
        finally:
            m.fetch = original_fetch
        self.assertEqual(calls, [1, 2])
        self.assertEqual(len(candidates), 2)
        self.assertEqual({c.published.date().isoformat() for c in candidates.values()}, {"2026-10-01", "2026-10-02"})
        self.assertIn("GoBasic API", status.methods)
        self.assertEqual(status.errors, [])

    def test_gobasic_stops_after_short_final_page(self):
        source = {"name": "Testministeriet", "home_url": "https://example.dk/", "gobasic_dynamic_list": True}
        shell = BeautifulSoup('<div class="archive-search-result" data-config="{}"></div>', "html.parser")
        calls = []
        class Session:
            def post(self, url, **kwargs):
                page = kwargs["json"]["page"]
                calls.append(page)
                if page > 2:
                    raise AssertionError("Kald efter sidste officielle resultatside")
                count = 3 if page == 1 else 1
                page_html = ''.join(f'<div class="item"><a href="/nyheder/{page}-{i}">Nyhed</a></div>' for i in range(count))
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"pageHtml": page_html, "totalResultCount": {"All": 4}})
        status = m.SourceStatus(source["name"], source["home_url"])
        pages = m.gobasic_dynamic_listing_pages(Session(), source, shell, "https://example.dk/nyheder", status, 4)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(len(pages), 2)
        self.assertEqual(status.errors, [])

    def test_gobasic_dynamic_archive_returns_article_candidates(self):
        source = {
            "name": "Ankestyrelsen",
            "home_url": "https://www.ast.dk/",
            "start_urls": ["https://www.ast.dk/nyhedsarkiv"],
            "article_prefixes": ["/nyhedsarkiv/2026/"],
            "gobasic_dynamic_list": True,
            "max_listing_pages": 2,
        }
        config = json.dumps({"options": {"specification": {"options": {"maxItemsShown": 10}}}})
        shell = f'<div class="archive-search-result" data-config=\'{config}\'></div>'
        page_html = '''<div class="item">
          <h2><a href="/nyhedsarkiv/2026/sep/en-ny-officiel-afgoerelse">En ny officiel afgørelse</a></h2>
          <span data-date="2026-09-02T11:09:38Z">02-09-2026</span>
          <p>Kort beskrivelse af afgørelsen.</p>
        </div>'''

        class FakeSession:
            def __init__(self):
                self.calls = []

            def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {
                        "pageHtml": page_html,
                        "totalResultCount": {"All": 1},
                    },
                )

        fake_session = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                url="https://www.ast.dk/nyhedsarkiv",
                headers={"content-type": "text/html; charset=utf-8"},
                content=shell.encode(),
                text=shell,
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(fake_session, source, status)
        finally:
            m.fetch = original_fetch

        self.assertEqual(len(candidates), 1)
        candidate = next(iter(candidates.values()))
        self.assertEqual(candidate.title, "En ny officiel afgørelse")
        self.assertEqual(candidate.published.date().isoformat(), "2026-09-02")
        self.assertIn("GoBasic API", status.methods)
        self.assertEqual(fake_session.calls[0][0], "https://www.ast.dk/gbapi/search/getPage")
        self.assertEqual(fake_session.calls[0][1]["headers"]["Referer"], "https://www.ast.dk/nyhedsarkiv")

    def test_shared_archive_source_filter_keeps_agencies_separate(self):
        siri = {"required_article_text": ["Publiceret af: SIRI", "Publiceret af SIRI"]}
        us = {"required_article_text": ["Publiceret af: Udlændingestyrelsen"]}
        article = "Nyhed Publiceret af: SIRI Denne tekst handler om en ny ordning."
        self.assertTrue(m.source_text_filter_matches(siri, article))
        self.assertFalse(m.source_text_filter_matches(us, article))

    def test_article_url_regex_rejects_non_news_route(self):
        source = {
            "home_url": "https://example.dk/",
            "article_url_regex": r"^/artikler/20\d{2}/",
        }
        self.assertTrue(m.looks_like_article("https://example.dk/artikler/2026/en-nyhed", source))
        self.assertFalse(m.looks_like_article("https://example.dk/om-os/kontakt", source))

    def test_article_url_may_end_with_year_month_day(self):
        source = {
            "home_url": "https://example.dk/",
            "article_prefixes": ["/myndighed/nyhedsliste/"],
        }
        self.assertTrue(m.looks_like_article(
            "https://example.dk/myndighed/nyhedsliste/en-nyhed/2026/09/03",
            source,
        ))

    def test_article_exclude_regex_rejects_navigation_but_keeps_news(self):
        source = {
            "name": "Test",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
            "article_exclude_regex": r"^/nyheder/(?:kalender|tilmeld)/?$",
        }
        self.assertFalse(m.looks_like_article("https://example.dk/nyheder/kalender", source))
        self.assertTrue(m.looks_like_article("https://example.dk/nyheder/en-rigtig-artikel", source))

    def test_article_selector_ignores_navigation_with_same_url_pattern(self):
        source = {
            "name": "Anklagemyndigheden",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/da/nyheder"],
            "article_prefixes": ["/da/"],
            "article_link_selectors": [".news-list .news-card > a[href]"],
            "allow_plain_listing_date": True,
        }
        body = '''<nav><a href="/da/karriere">Karriere</a></nav>
        <div class="news-list"><div class="news-card">
          <a href="/da/en-rigtig-nyhed">En rigtig nyhed</a><span>02-07-2026</span>
        </div></div>'''
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                url=source["start_urls"][0],
                headers={"content-type": "text/html"},
                content=body.encode(),
                text=body,
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(None, source, status)
        finally:
            m.fetch = original_fetch
        self.assertEqual(len(candidates), 1)
        candidate = next(iter(candidates.values()))
        self.assertEqual(candidate.title, "En rigtig nyhed")
        self.assertEqual(candidate.published.date().isoformat(), "2026-07-02")

    def test_nyidanmark_api_returns_dated_candidates(self):
        source = {
            "name": "Styrelsen for International Rekruttering og Integration",
            "home_url": "https://siri.dk/",
            "start_urls": ["https://www.nyidanmark.dk/da/Nyheder"],
            "extra_hosts": ["www.nyidanmark.dk"],
            "article_prefixes": ["/da/Nyheder/"],
            "nyidanmark_news_api": "/api/news/getNews?newsTypeTag=all",
        }
        rows = [{
            "PublishingDate": "08-07-2026",
            "PublishingDateTime": "2026-07-08T09:30:00",
            "ArticleTitle": "Ny digital ansøgning er lanceret",
            "Url": "/da/Nyheder/2026/07/SIRI-lancering",
        }]
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                json=lambda: {"newsArticles": json.dumps(rows)},
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, ok = m.collect_nyidanmark_candidates(None, source, status)
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(len(candidates), 1)
        candidate = next(iter(candidates.values()))
        self.assertEqual(candidate.title, "Ny digital ansøgning er lanceret")
        self.assertEqual(candidate.published.date().isoformat(), "2026-07-08")
        self.assertIn("Ny i Danmark API", status.methods)

    def test_politi_news_api_returns_rigspolitiet_items(self):
        source = {
            "name": "Rigspolitiet/politi.dk",
            "home_url": "https://politi.dk/rigspolitiet",
            "start_urls": ["https://politi.dk/nyhedsliste?district=Rigspolitiet"],
            "article_prefixes": ["/rigspolitiet/nyhedsliste/"],
            "politi_news_district": "Rigspolitiet",
        }
        model = json.dumps({"ListId": "list-1", "Language": "da"}).replace('"', '&quot;')
        shell = f'<section ng-controller="newsListController" ng-init="init({model})"></section>'

        class FakeSession:
            def get(self, url, **kwargs):
                self.url = url
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {"NewsList": [{
                        "Headline": "Rigspolitiet har udsendt en ny meddelelse",
                        "Link": "https://politi.dk/rigspolitiet/nyhedsliste/en-meddelelse/2026/09/03",
                        "ListDate": "2026-09-03T16:53:46+02:00",
                        "Manchet": "En korrekt manchet fra Rigspolitiets officielle oversigt.",
                    }]},
                )

        fake = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                text=shell,
                url="https://politi.dk/nyhedsliste?district=Rigspolitiet",
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            items, ok = m.collect_politi_news_items(fake, source, set(), status)
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].published.date().isoformat(), "2026-09-03")
        self.assertEqual(fake.kwargs["params"]["districtQuery"], "Rigspolitiet")
        self.assertIn("Politiets nyheds-API", status.methods)

    def test_next_index_api_returns_dated_official_articles(self):
        source = {
            "name": "Skattestyrelsen",
            "home_url": "https://sktst.dk/",
            "start_urls": ["https://sktst.dk/nyheder-og-pressemeddelelser"],
            "article_prefixes": ["/nyheder-og-pressemeddelelser/"],
            "next_index_search": True,
            "next_index_name": "sktst-da",
        }
        shell = '<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"content":{"page":{"id":"page-1"}}}}}</script>'

        class FakeSession:
            def post(self, url, **kwargs):
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {"results": [{
                        "title": "Ny vejledning til virksomheder",
                        "url": "/nyheder-og-pressemeddelelser/ny-vejledning-til-virksomheder",
                        "date": "2026-09-02T08:00:00Z",
                        "description": "Vejledningen gør reglerne lettere at anvende i praksis.",
                    }]},
                )

        fake = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                text=shell,
                url="https://sktst.dk/nyheder-og-pressemeddelelser",
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            items, ok = m.collect_next_index_items(fake, source, set(), status)
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].published.date().isoformat(), "2026-09-02")
        self.assertEqual(fake.kwargs["json"]["parentGId"], "page-1")
        self.assertIn("Officielt nyheds-API", status.methods)

    def test_next_index_api_follows_shell_origin_without_post_redirect(self):
        source = {
            "name": "Spillemyndigheden",
            "home_url": "https://www.spillemyndigheden.dk/",
            "start_urls": ["https://www.spillemyndigheden.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
            "next_index_search": True,
            "next_index_name": "spillemyndigheden-da",
        }
        shell = '<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"content":{"page":{"id":"page-2"}}}}}</script>'

        class FakeSession:
            def post(self, url, **kwargs):
                self.url = url
                self.kwargs = kwargs
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"results": []})

        fake = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                text=shell,
                url="https://spillemyndigheden.dk/nyheder",
            )
            _, ok = m.collect_next_index_items(
                fake, source, set(), m.SourceStatus(source["name"], source["home_url"])
            )
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(fake.url, "https://spillemyndigheden.dk/api/indexSearch")
        self.assertEqual(fake.kwargs["headers"]["Origin"], "https://spillemyndigheden.dk")

    def test_next_index_api_missing_page_id_falls_back_without_public_error(self):
        source = {
            "name": "Flyttet myndighed",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
            "next_index_search": True,
            "next_index_name": "gammelt-indeks",
        }

        class FakeSession:
            def post(self, *args, **kwargs):
                raise AssertionError("API'et må ikke kaldes uden et page-id")

        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                text="<html><body><main>Almindelig HTML-side</main></body></html>",
                url="https://example.dk/nyheder",
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            items, ok = m.collect_next_index_items(FakeSession(), source, set(), status)
        finally:
            m.fetch = original_fetch

        self.assertFalse(ok)
        self.assertEqual(items, [])
        self.assertEqual(status.errors, [])
        self.assertEqual(status.retry_attempts, 1)
        self.assertTrue(any("Next.js-API" in note for note in status.quality_flags))

    def test_next_index_api_retries_transient_missing_page_id(self):
        source = {
            "name": "It-tilsynet",
            "home_url": "https://itti.dk/",
            "start_urls": ["https://itti.dk/publikationer"],
            "article_prefixes": ["/publikationer/"],
            "next_index_search": True,
            "next_index_name": "itti-da",
        }
        shells = iter([
            "<html><body>Midlertidigt ufuldstændig side</body></html>",
            '<script id="__NEXT_DATA__" type="application/json">'
            '{"props":{"pageProps":{"content":{"page":{"id":"itti-page"}}}}}'
            "</script>",
        ])

        class FakeSession:
            def post(self, url, **kwargs):
                self.kwargs = kwargs
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"results": []})

        fake = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(
                text=next(shells), url="https://itti.dk/publikationer"
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            _, ok = m.collect_next_index_items(fake, source, set(), status)
        finally:
            m.fetch = original_fetch

        self.assertTrue(ok)
        self.assertEqual(status.retry_attempts, 1)
        self.assertEqual(status.errors, [])
        self.assertEqual(fake.kwargs["json"]["parentGId"], "itti-page")

    def test_next_index_page_id_survives_moved_page_object(self):
        payload = {
            "props": {
                "pageProps": {
                    "newWrapper": {
                        "current": {"id": "moved-page", "url": "/publikationer"}
                    }
                }
            }
        }
        self.assertEqual(
            m.next_index_page_id(payload, "https://itti.dk/publikationer"),
            "moved-page",
        )

    def test_it_tilsynet_keeps_dynamic_index_api(self):
        payload = json.loads((Path(__file__).with_name("agency_sources.json")).read_text(encoding="utf-8"))
        source = next(row for row in payload["sources"] if row["name"] == "It-tilsynet")
        self.assertTrue(source.get("next_index_search"))
        self.assertEqual(source.get("next_index_name"), "itti-da")

    def test_mst_api_reads_separate_public_runtime_configuration(self):
        source = {"name": "Miljøstyrelsen", "home_url": "https://mst.dk/", "start_urls": ["https://mst.dk/nyheder"], "article_prefixes": ["/nyheder/"], "mst_news_api": True}
        shell = '<script id="__NEXT_DATA__">' + json.dumps({"props": {"pageProps": {"content": {"host": "http://mst.local:3001", "page": {"properties": {"pageSections": [{"content": {"documentType": "contentPageOverview", "properties": {"rootFolder": {"key": "news-root"}}}}]}}}}}}) + '</script><script id="__PUBLIC_RUNTIME_CONFIG__">{"NEXT_PUBLIC_SEARCH_API_URL":"https://search.mst.dk/"}</script>'
        calls = []
        class Session:
            def post(self, url, **kwargs):
                calls.append((url, kwargs))
                return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"searchResults": [{"header": "En rigtig nyhed fra styrelsen", "url": "/nyheder/2026/oktober/en-rigtig-nyhed", "date": "2026-10-22T09:13:25Z"}], "pagination": {"totalResults": 1}})
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(text=shell)
            status = m.SourceStatus(source["name"], source["home_url"])
            items, ok = m.collect_mst_news_items(Session(), source, set(), status)
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(status.errors, [])
        self.assertEqual(calls[0][0], "https://search.mst.dk/api/News/Search")
        self.assertEqual(calls[0][1]["json"]["key"], "news-root")
        self.assertEqual(calls[0][1]["headers"]["Hostname"], "http://mst.local:3001")

    def test_new_anklagemyndigheden_archive_excludes_regional_update_stream(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Anklagemyndigheden")
        self.assertIn("type=post", source["start_urls"][0])
        self.assertTrue(m.looks_like_article("https://anklagemyndigheden.dk/dom-i-voldssag-ankes-ikke/", source))
        self.assertFalse(m.looks_like_article("https://anklagemyndigheden.dk/anklagerupdates/en-lokal-sag/", source))
        anchor = BeautifulSoup('<a href="?type=post&amp;from=2026-01-01&amp;pg=2">Næste</a>', "html.parser").a
        self.assertTrue(m.listing_link_candidate(anchor, "https://anklagemyndigheden.dk/nyheder/?type=post&from=2026-01-01&pg=2", source["start_urls"][0], source))

    def test_skim_move_preserves_article_identity_and_seen_aliases(self):
        source = next(s for s in m.load_sources_config(Path("sources.json")) if s["name"] == "Sundheds- og Kirkeministeriet")
        self.assertTrue(source["gobasic_dynamic_list"])
        self.assertIn("https://www.skim.dk/nyheder/2026", source["start_urls"])
        old_url = "https://www.ism.dk/nyheder/2026/oktober/en-rigtig-nyhed"
        new_url = old_url.replace("www.ism.dk", "www.skim.dk")
        raw = {"source": "Sundheds- og Kirkeministeriet", "title": "En rigtig nyhed fra ministeriet", "url": old_url, "published": "2026-10-09T00:00:00+00:00", "article_id": "a6-old", "first_seen_at": "2026-10-10T12:00:00+00:00"}
        item = m.item_from_archive_dict(raw)
        self.assertEqual(item.url, new_url)
        self.assertEqual(item.article_id, raw["article_id"])
        self.assertEqual(item.first_seen_at.isoformat(), raw["first_seen_at"])
        self.assertEqual(m.canonical_url(old_url), m.canonical_url(new_url))
        self.assertEqual(m.browser_seen_alias_ids(old_url), m.browser_seen_alias_ids(new_url))

    def test_successful_empty_source_with_history_retries_once(self):
        source = {"name": "Testministeriet", "home_url": "https://example.dk/"}
        calls = []
        original = m.collect_source
        session_original = m.create_session
        config = dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG.update(source_retry_attempts=2, source_retry_wait_seconds=0)
            m.create_session = lambda **_: types.SimpleNamespace(close=lambda: None)
            def collect(*args, **kwargs):
                calls.append(1)
                status = m.SourceStatus(source["name"], source["home_url"])
                status.fast_mode = True
                status.listing_pages = 1
                status.methods.append("HTML")
                status.article_candidates = 0 if len(calls) == 1 else 20
                return [], status
            m.collect_source = collect
            _, rows = m.collect_fresh_items([source], set(), {source["name"]: {"last_full_candidate_count": 20}}, fast=True)
        finally:
            m.collect_source = original
            m.create_session = session_original
            m.RUNTIME_CONFIG.clear(); m.RUNTIME_CONFIG.update(config)
        self.assertEqual(len(calls), 2)
        self.assertEqual(rows[0].retry_attempts, 1)
        self.assertFalse(rows[0].public_warning)

    def test_failed_empty_scan_keeps_healthy_baseline_across_runs(self):
        status = m.SourceStatus("Testministeriet", "https://example.dk/")
        status.listing_pages = 1
        status.methods.append("HTML")
        previous = {"last_full_candidate_count": 20, "expected_candidate_count": 20, "last_self_test": "pass", "last_candidate_count": 20}
        m.evaluate_source_self_test(status, previous)
        m.evaluate_source_public_warning(status, previous)
        state = m.update_source_state({"sources": {status.name: previous}}, [status])["sources"][status.name]
        self.assertEqual(state["last_full_candidate_count"], 20)
        self.assertEqual(state["expected_candidate_count"], 20)
        m.evaluate_source_self_test(status, state)
        m.evaluate_source_public_warning(status, state)
        self.assertTrue(status.public_warning)
        self.assertEqual(status.self_test, "warn")

    def test_mst_news_api_returns_dated_official_articles(self):
        source = {
            "name": "Naturstyrelsen",
            "home_url": "https://naturstyrelsen.dk/",
            "start_urls": ["https://naturstyrelsen.dk/nyheder"],
            "article_url_regex": "^/nyheder/2026/",
            "mst_news_api": True,
        }
        shell = '''<script id="__NEXT_DATA__" type="application/json">{
          "props":{"pageProps":{"content":{"host":"http://naturstyrelsen.local:3001","page":{"properties":{"pageSections":[
            {"content":{"documentType":"contentPageOverview","properties":{"rootFolder":{"key":"news-root"}}}}
          ]}}}}},"runtimeConfig":{"NEXT_PUBLIC_SEARCH_API_URL":"https://search.mst.dk/"}
        }</script>'''

        class FakeSession:
            def post(self, url, **kwargs):
                self.url = url
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {
                        "searchResults": [{
                            "url": "https://naturstyrelsen.dk/nyheder/2026/august/ny-naturindsats",
                            "header": "Ny naturindsats er sat i gang",
                            "lead": "Indsatsen skal give mere plads til naturen.",
                            "date": "2026-08-21T10:51:05",
                        }],
                        "pagination": {"totalResults": 1},
                    },
                )

        fake = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(text=shell)
            status = m.SourceStatus(source["name"], source["home_url"])
            items, ok = m.collect_mst_news_items(fake, source, set(), status)
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].published.date().isoformat(), "2026-08-21")
        self.assertEqual(fake.url, "https://search.mst.dk/api/News/Search")
        self.assertEqual(fake.kwargs["json"]["key"], "news-root")
        self.assertEqual(fake.kwargs["headers"]["Hostname"], "http://naturstyrelsen.local:3001")
        self.assertIn("Officielt MST-nyheds-API", status.methods)

    def test_next_search_api_returns_catalog_articles(self):
        source = {
            "name": "Spillemyndigheden",
            "home_url": "https://spillemyndigheden.dk/",
            "start_urls": ["https://spillemyndigheden.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
            "next_search_api": True,
            "next_search_engine_id": 15242,
            "next_search_theme": "SPILLEMYNDIGHEDEN",
        }
        shell = '<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"content":{"page":{"id":"catalog-1"}}}}}</script>'

        class FakeSession:
            def get(self, url, **kwargs):
                self.url = url
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {"TypedDocuments": [{"Fields": {
                        "Title": {"Value": "Nyt om ansvarligt spil"},
                        "Url": {"Value": "/nyheder/nyt-om-ansvarligt-spil"},
                        "ArticleDate": {"Value": "2026-08-28T08:00:00Z"},
                        "Description": {"Values": ["Nyheden beskriver de seneste tiltag på spilområdet."]},
                    }}]},
                )

        fake = FakeSession()
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(text=shell)
            status = m.SourceStatus(source["name"], source["home_url"])
            items, ok = m.collect_next_search_items(fake, source, set(), status)
        finally:
            m.fetch = original_fetch
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(fake.kwargs["params"]["group"], "SPILLEMYNDIGHEDEN_catalog-1_da")
        self.assertEqual(items[0].published.date().isoformat(), "2026-08-28")
        self.assertIn("Officielt katalog-API", status.methods)

    def test_forbrugerombudsmand_search_api_returns_press_releases(self):
        source = {
            "name": "Forbrugerombudsmanden",
            "home_url": "https://forbrugerombudsmanden.dk/",
            "start_urls": ["https://forbrugerombudsmanden.dk/menu/nyheder-og-presse/pressemeddelelser"],
            "article_prefixes": ["/pressemeddelelser/2026/"],
            "umbraco_search_api": True,
            "umbraco_search_endpoint": "/umbraco/api/searchApi/post",
            "umbraco_search_include": "118061",
            "umbraco_search_culture": "6",
            "umbraco_search_page_id": "79039",
        }

        class FakeSession:
            def post(self, url, **kwargs):
                self.url = url
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {
                        "Results": [{
                            "Name": "Forbrugerombudsmanden offentliggør nye anbefalinger",
                            "Url": "/pressemeddelelser/2026/20260904-nye-anbefalinger",
                            "Date": "2026-09-04T00:00:00",
                            "Teaser": "Anbefalingerne gør reglerne tydeligere for virksomheder.",
                        }],
                        "TotalResults": 1,
                        "PageSize": 10,
                    },
                )

        fake = FakeSession()
        status = m.SourceStatus(source["name"], source["home_url"])
        items, ok = m.collect_umbraco_search_items(fake, source, set(), status)
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].published.date().isoformat(), "2026-09-04")
        self.assertEqual(fake.kwargs["data"]["dateSorting"], "2")
        self.assertIn("Officielt Umbraco-søge-API", status.methods)

    def test_vive_news_api_returns_dated_items(self):
        source = {
            "name": "VIVE",
            "home_url": "https://www.vive.dk/",
            "start_urls": ["https://www.vive.dk/da/nyheder-og-debat/"],
            "article_prefixes": ["/da/nyheder-og-debat/"],
            "vive_news_api": True,
            "vive_news_endpoint": "/api/news",
            "vive_news_page_id": "10714",
            "vive_news_culture_id": "1113",
        }

        class FakeSession:
            def get(self, url, **kwargs):
                self.url = url
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {
                        "pagination": {"total": 1, "limit": 100, "offset": 0},
                        "data": [{
                            "title": "Ny VIVE-analyse af dansk velfærd",
                            "url": "/da/nyheder-og-debat/2026/ny-vive-analyse/",
                            "date8601": "2026-09-08",
                            "teaser": "Analysen belyser udviklingen på velfærdsområdet.",
                        }],
                    },
                )

        fake = FakeSession()
        status = m.SourceStatus(source["name"], source["home_url"])
        items, ok = m.collect_vive_news_items(fake, source, set(), status)
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].published.date().isoformat(), "2026-09-08")
        self.assertEqual(fake.kwargs["params"]["years"], "2026")
        self.assertIn("VIVE nyheds-API", status.methods)

    def test_vive_news_api_retries_transient_empty_result(self):
        source = {
            "name": "VIVE",
            "home_url": "https://www.vive.dk/",
            "start_urls": ["https://www.vive.dk/da/nyheder-og-debat/"],
            "article_prefixes": ["/da/nyheder-og-debat/"],
            "vive_news_api": True,
            "vive_news_endpoint": "/api/news",
            "vive_news_page_id": "10714",
            "vive_news_culture_id": "1113",
        }

        class FakeSession:
            def __init__(self):
                self.calls = 0

            def get(self, url, **kwargs):
                self.calls += 1
                rows = [] if self.calls == 1 else [{
                    "title": "VIVE udgiver ny analyse",
                    "url": "/da/nyheder-og-debat/2026/vive-udgiver-ny-analyse/",
                    "date8601": "2026-09-28",
                }]
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: {"pagination": {"total": len(rows)}, "data": rows},
                )

        fake = FakeSession()
        status = m.SourceStatus(source["name"], source["home_url"])
        items, ok = m.collect_vive_news_items(fake, source, set(), status)
        self.assertTrue(ok)
        self.assertEqual(fake.calls, 2)
        self.assertEqual(status.retry_attempts, 1)
        self.assertEqual(status.article_candidates, 1)
        self.assertEqual(len(items), 1)

    def test_listpage_api_returns_dynamic_news_cards(self):
        source = {
            "name": "Forsvaret/Forsvarskommandoen",
            "home_url": "https://www.forsvaret.dk/",
            "start_urls": ["https://www.forsvaret.dk/da/nyheder/"],
            "article_prefixes": ["/da/nyheder/"],
            "listpage_dynamic_list": True,
        }
        shell = BeautifulSoup(
            "<script>var rootId = 801; var pageType = 49; var itemCount = '30'; var pageAuthority = 266; var cultureInfo = 'da';</script>",
            "html.parser",
        )

        class FakeSession:
            def get(self, url, **kwargs):
                self.kwargs = kwargs
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    text='<article><a href="/da/nyheder/2026/en-nyhed">En nyhed fra Forsvaret</a></article>',
                )

        fake = FakeSession()
        status = m.SourceStatus(source["name"], source["home_url"])
        pages = m.listpage_dynamic_listing_pages(
            fake, source, shell, source["start_urls"][0], status, 1
        )
        self.assertEqual(len(pages), 1)
        self.assertEqual(fake.kwargs["params"]["rootId"], "801")
        self.assertEqual(fake.kwargs["params"]["sorting"], "PublishedDescending")
        self.assertEqual(fake.kwargs["params"]["count"], 30)
        self.assertTrue(status.pagination_limited)
        self.assertIn("Officiel ListPage API", status.methods)

    def test_listpage_api_retries_with_smaller_count_without_warning(self):
        source = {
            "name": "Beredskabsstyrelsen",
            "home_url": "https://www.brs.dk/",
            "start_urls": ["https://www.brs.dk/da/nyheder/"],
            "article_prefixes": ["/da/nyheder/"],
            "listpage_dynamic_list": True,
        }
        shell = BeautifulSoup(
            "<script>var rootId = 652; var pageType = 49; var itemCount = '500'; var pageAuthority = 267; var cultureInfo = 'da';</script>",
            "html.parser",
        )

        class FakeSession:
            def __init__(self):
                self.counts = []

            def get(self, url, **kwargs):
                self.counts.append(kwargs["params"]["count"])
                if len(self.counts) == 1:
                    raise m.requests.ReadTimeout("første kald tog for lang tid")
                return types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    text='<article><a href="/da/nyheder/2026/en-nyhed">En nyhed fra Beredskabsstyrelsen</a></article>',
                )

        fake = FakeSession()
        status = m.SourceStatus(source["name"], source["home_url"])
        pages = m.listpage_dynamic_listing_pages(
            fake, source, shell, source["start_urls"][0], status, 1
        )
        self.assertEqual(len(pages), 1)
        self.assertEqual(fake.counts, [500, 50])
        self.assertEqual(status.errors, [])
        self.assertTrue(status.pagination_limited)
        self.assertIn("Officiel ListPage API", status.methods)

    def test_limited_listpage_does_not_trigger_candidate_drop_warning(self):
        status = m.SourceStatus("Testmyndighed", "https://example.dk/")
        status.listing_pages = 2
        status.article_candidates = 20
        status.pagination_limited = True
        status.methods.extend(["HTML", "Officiel ListPage API"])
        m.evaluate_source_self_test(status, {"last_full_candidate_count": 500})
        self.assertEqual(status.self_test, "pass")
        self.assertFalse(any("Kandidatantal faldt" in note for note in status.self_test_notes))

    def test_later_pagination_failure_is_kept_internal_for_configured_source(self):
        source = {
            "name": "DMI",
            "home_url": "https://www.dmi.dk/",
            "start_urls": ["https://www.dmi.dk/nyhedsoverblik"],
            "article_prefixes": ["/nyheder/"],
            "pagination_next_only": True,
            "allow_partial_pagination_failure": True,
            "max_listing_pages": 4,
        }
        first_page = '''<article><a href="/nyheder/2026/en-nyhed">En DMI-nyhed</a>
          <time datetime="2026-09-17">17. september 2026</time></article>
          <a href="/nyhedsoverblik?page=2">next</a>'''
        calls = []
        original_fetch = m.fetch
        try:
            def fake_fetch(session, url):
                calls.append(url)
                if len(calls) == 1:
                    return types.SimpleNamespace(
                        url=url,
                        headers={"content-type": "text/html"},
                        content=first_page.encode(),
                        text=first_page,
                    )
                raise m.requests.ConnectionError("senere side afviste forbindelsen")
            m.fetch = fake_fetch
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(object(), source, status, {}, full_audit=True)
        finally:
            m.fetch = original_fetch
        self.assertEqual(len(candidates), 1)
        self.assertEqual(len(calls), 2)
        self.assertTrue(status.pagination_limited)
        self.assertEqual(status.errors, [])
        self.assertTrue(any("senere listeside" in flag for flag in status.quality_flags))

    def test_entry_page_failure_is_still_public_for_partial_source(self):
        source = {
            "name": "DMI",
            "home_url": "https://www.dmi.dk/",
            "start_urls": ["https://www.dmi.dk/nyhedsoverblik"],
            "article_prefixes": ["/nyheder/"],
            "allow_partial_pagination_failure": True,
        }
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: (_ for _ in ()).throw(
                m.requests.ConnectionError("indgangen kunne ikke hentes")
            )
            status = m.SourceStatus(source["name"], source["home_url"])
            m.crawl_listing_pages(object(), source, status, {}, full_audit=True)
        finally:
            m.fetch = original_fetch
        self.assertFalse(status.pagination_limited)
        self.assertTrue(status.errors)

    def test_fetch_can_use_longer_source_specific_read_timeout(self):
        class FakeSession:
            def get(self, url, **kwargs):
                self.kwargs = kwargs
                return types.SimpleNamespace(raise_for_status=lambda: None)
        fake = FakeSession()
        m.fetch(fake, "https://example.dk/nyheder", read_timeout=60)
        self.assertEqual(fake.kwargs["timeout"], (m.CONNECT_TIMEOUT, 60.0))

    def test_refresh_guard_keeps_last_good(self):
        old = [self.item("Testministeriet", f"Gammel artikel nummer {i} med en tydelig titel", f"https://x.dk/n/{i}", f"2026-01-{i+1:02d}") for i in range(10)]
        fresh = [self.item("Testministeriet", "Kun én artikel efter parserændring", "https://x.dk/n/new", "2026-08-20")]
        status = m.SourceStatus("Testministeriet", "https://x.dk/")
        status.listing_pages = 1
        status.self_test = "pass"
        kept, accepted = m.prepare_refresh_merge(old, fresh, [status], {"Testministeriet"})
        self.assertEqual((len(kept), len(accepted), status.self_test), (10, 1, "warn"))


    def test_source_state_and_alert_threshold(self):
        status = m.SourceStatus("Testministeriet", "https://x.dk/")
        status.self_test = "fail"
        state = {"schema_version": 1, "sources": {"Testministeriet": {"consecutive_failures": 2}}}
        updated = m.update_source_state(state, [status])
        self.assertEqual(updated["sources"]["Testministeriet"]["consecutive_failures"], 3)
        old_cfg = dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG["alert_after_failures"] = 3
            alerts = m.alerts_payload(updated, [status])
        finally:
            m.RUNTIME_CONFIG.clear(); m.RUNTIME_CONFIG.update(old_cfg)
        self.assertEqual(alerts["active_alerts"], 1)

    def test_first_total_timeout_is_kept_internal_until_next_run(self):
        status = m.SourceStatus("Rigspolitiet/politi.dk", "https://politi.dk/")
        status.self_test = "fail"
        status.self_test_notes = ["Ingen teknisk vellykket hentemetode i denne kørsel."]
        m.evaluate_source_public_warning(status, {"consecutive_failures": 0})
        self.assertFalse(status.public_warning)

        m.evaluate_source_public_warning(status, {"consecutive_failures": 1})
        self.assertTrue(status.public_warning)

    def test_healthy_fallback_keeps_partial_timeout_internal(self):
        status = m.SourceStatus("PET", "https://pet.dk/")
        status.methods.append("Sitemap")
        status.sitemap_files = 1
        status.article_candidates = 8
        status.errors = ["Forsiden fik timeout"]
        status.self_test = "warn"
        status.self_test_notes = ["Kilden havde delvise hentefejl, men mindst én metode lykkedes."]
        m.evaluate_source_public_warning(status, {"expected_candidate_count": 7.4})
        self.assertFalse(status.public_warning)

        status.article_candidates = 2
        m.evaluate_source_public_warning(status, {"expected_candidate_count": 8})
        self.assertTrue(status.public_warning)

    def test_first_empty_candidate_result_is_kept_internal_until_next_run(self):
        note = "Nyhedssiden kunne hentes, men ingen artikelkandidater blev genkendt; layoutet kan være ændret."
        status = m.SourceStatus("VIVE", "https://www.vive.dk/")
        status.methods.append("VIVE nyheds-API")
        status.listing_pages = 1
        status.self_test = "warn"
        status.self_test_notes = [note]

        m.evaluate_source_public_warning(
            status,
            {"last_self_test": "pass", "last_candidate_count": 72},
        )
        self.assertFalse(status.public_warning)

        m.evaluate_source_public_warning(
            status,
            {"last_self_test": "warn", "last_candidate_count": 0},
        )
        self.assertTrue(status.public_warning)

    def test_source_quality_learns_expected_candidate_level(self):
        status = m.SourceStatus("Testministeriet", "https://x.dk/")
        status.listing_pages = 1
        status.article_candidates = 20
        status.methods.append("HTML")
        previous_row = {"expected_candidate_count": 50}
        m.evaluate_source_self_test(status, previous_row)
        self.assertEqual(status.expected_candidate_count, 50)
        self.assertEqual(status.candidate_volume_ratio, 0.4)
        self.assertTrue(any("forventet" in flag for flag in status.quality_flags))
        state = {"schema_version": 1, "sources": {"Testministeriet": previous_row}}
        updated = m.update_source_state(state, [status])
        self.assertEqual(updated["sources"]["Testministeriet"]["expected_candidate_count"], 44.0)

    def test_banedanmark_ritzau_supplements_failed_site_and_keeps_warning(self):
        source = next(s for s in m.load_sources_config(Path("agency_sources.json")) if s["name"] == "Banedanmark")
        self.assertTrue(source["ritzau_supplemental"])
        self.assertEqual(source["ritzau_pressroom_id"], 13562702)
        payload = {"paging": {"count": 1}, "releases": [{
            "date": "2026-10-19T10:46:26Z", "versions": {"da": {
                "title": "Nu kører Svendborgbanen på digitalt signalsystem",
                "url": "/release/15232600/signalsystem?publisherId=13562702&lang=da",
                "metadescription": "Banedanmark har taget det nye signalsystem i brug.",
            }},
        }]}
        calls = []
        original_fetch = m.fetch
        try:
            def fake_fetch(session, url, **kwargs):
                calls.append(url)
                if "/pressroom/13562702/releases/" in url:
                    return types.SimpleNamespace(json=lambda: payload)
                raise RuntimeError("503 Service Unavailable")
            m.fetch = fake_fetch
            fresh, status = m.collect_source(None, source, set(), fast=True)
        finally:
            m.fetch = original_fetch
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0].source, "Banedanmark")
        self.assertTrue(fresh[0].url.startswith("https://via.ritzau.dk/pressemeddelelse/15232600/"))
        self.assertIn(source["start_urls"][0], calls)
        self.assertIn("Via Ritzau API", status.methods)
        self.assertTrue(status.errors)
        m.evaluate_source_self_test(status, {"last_full_candidate_count": 105})
        m.evaluate_source_public_warning(status, {"expected_candidate_count": 105})
        self.assertTrue(status.public_warning)
        old = m.with_item_identity(m.Item("Banedanmark", fresh[0].title,
            "https://www.bane.dk/da/Presse/Pressemeddelelser/signalsystem",
            datetime(2026, 10, 19, tzinfo=timezone.utc), "Eksisterende beskrivelse"))
        merged = m.merge_archive([old], fresh)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].article_id, old.article_id)
        self.assertEqual(merged[0].first_seen_at, old.first_seen_at)

    def test_content_consistency_finds_banedanmark_style_mismatch(self):
        wrong = m.Item(
            "Banedanmark",
            "Banedanmark får ny direktør for Vedligehold",
            "https://www.bane.dk/da/Presse/Pressemeddelelser/Banedanmark-faar-ny-direktoer-for-Vedligehold",
            datetime.fromisoformat("2026-09-01T08:00:00+00:00"),
            "Byggepladserne nedlægges, og cykelstien ved Brabrandstien åbner igen efter arbejdet ved Aarhus H.",
        )
        matching_other = m.Item(
            "Banedanmark",
            "Byggepladserne nedlægges og cykelstien ved Brabrandstien åbner igen",
            "https://www.bane.dk/da/Presse/Pressemeddelelser/Byggepladserne-nedlaegges-og-cykelstien-ved-Brabrandstien-aabner-igen",
            datetime.fromisoformat("2026-08-28T08:00:00+00:00"),
            "Arbejdet med at nedlægge de midlertidige byggepladser er gået i gang.",
        )
        warnings = {
            item.title: flags
            for item, flags in m.source_content_consistency_warnings([wrong, matching_other])
        }
        self.assertIn(
            "Manchetten matcher en anden rubrik i samme kilde bedre.",
            warnings[wrong.title],
        )

        status = m.SourceStatus("Banedanmark", "https://www.bane.dk/")
        status.listing_pages = 1
        status.self_test = "pass"
        diagnostics = m.diagnostics_payload(
            [status],
            [wrong, matching_other],
            [m.DisplayEntry(wrong), m.DisplayEntry(matching_other)],
            0,
            1.0,
            [{"name": "Banedanmark", "content_consistency_review_threshold": 1}],
        )
        row = diagnostics["sources"][0]
        self.assertEqual(row["content_consistency_warnings"], 1)
        self.assertTrue(row["review_recommended"])
        self.assertLess(row["quality_score"], 100)


    def test_self_test_warns_when_safe_dates_are_mostly_missing(self):
        status = m.SourceStatus("Testministeriet", "https://x.dk/")
        status.listing_pages = 1
        status.accepted_new = 1
        old = dict(m.REJECTED_CANDIDATES)
        try:
            m.REJECTED_CANDIDATES.clear()
            for i in range(4):
                m.REJECTED_CANDIDATES[f"missing-{i}"] = {"source": "Testministeriet", "reason": "missing_safe_publication_date"}
            m.evaluate_source_self_test(status, {})
        finally:
            m.REJECTED_CANDIDATES.clear(); m.REJECTED_CANDIDATES.update(old)
        self.assertEqual(status.self_test, "warn")
        self.assertTrue(any("sikker publiceringsdato" in note for note in status.self_test_notes))

    def test_ritzau_can_supplement_dynamic_html_source(self):
        source = {
            "name": "Testministeriet",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
            "ritzau_pressroom_id": 123,
            "ritzau_supplemental": True,
            "disable_sitemap": True,
        }
        item = self.item(
            "Testministeriet",
            "En officiel pressemeddelelse fundet via Ritzau",
            "https://via.ritzau.dk/pressemeddelelse/test",
            "2026-08-21",
        )
        original_ritzau = m.collect_ritzau_items
        original_listing = m.crawl_listing_pages
        original_feed = m.collect_feed_items
        calls = {"listing": 0}
        try:
            def fake_ritzau(session, src, known, status):
                status.article_candidates = 1
                status.methods.append("Via Ritzau API")
                return [item], True
            def fake_listing(session, src, status, source_state, fast=False, full_audit=False):
                calls["listing"] += 1
                status.listing_pages = 1
                return {}, []
            m.collect_ritzau_items = fake_ritzau
            m.crawl_listing_pages = fake_listing
            m.collect_feed_items = lambda *args, **kwargs: []
            items, status = m.collect_source(None, source, set(), {}, full_audit=False)
        finally:
            m.collect_ritzau_items = original_ritzau
            m.crawl_listing_pages = original_listing
            m.collect_feed_items = original_feed
        self.assertEqual(calls["listing"], 1)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, item.title)
        self.assertEqual(status.article_candidates, 1)

    def test_erst_verified_archive_survives_cloudflare_403(self):
        sources = {source["name"]: source for source in m.load_sources_config(Path("agency_sources.json"))}
        source = sources["Erhvervsstyrelsen"]
        original_ritzau = m.collect_ritzau_items
        original_listing = m.crawl_listing_pages
        original_feed = m.collect_feed_items
        try:
            m.collect_ritzau_items = lambda *args, **kwargs: ([], False)

            def fake_listing(session, src, status, source_state, fast=False, full_audit=False):
                m.append_error(
                    status,
                    "Liste kunne ikke hentes: https://erhvervsstyrelsen.dk/nyheder: "
                    "403 Client Error: Forbidden",
                )
                return {}, []

            m.crawl_listing_pages = fake_listing
            m.collect_feed_items = lambda *args, **kwargs: []
            items, status = m.collect_source(None, source, set(), {}, full_audit=False)
        finally:
            m.collect_ritzau_items = original_ritzau
            m.crawl_listing_pages = original_listing
            m.collect_feed_items = original_feed

        self.assertEqual(len(items), 32)
        self.assertEqual(status.article_candidates, 32)
        self.assertIn("Verificeret ERST-arkiv", status.methods)
        self.assertEqual(status.errors, [])
        self.assertEqual(items[0].title, "Del dine erfaringer med bæredygtighedsrapportering")

    def test_sitemap_fallback_runs_when_no_other_discovery_method_works(self):
        source = {
            "name": "Testministeriet",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
        }
        original_ritzau = m.collect_ritzau_items
        original_listing = m.crawl_listing_pages
        original_feed = m.collect_feed_items
        original_sitemap = m.discover_sitemap_candidates
        original_due = m.due_since
        calls = {"sitemap": 0}
        try:
            m.collect_ritzau_items = lambda *args, **kwargs: ([], False)
            m.crawl_listing_pages = lambda *args, **kwargs: ({}, [])
            m.collect_feed_items = lambda *args, **kwargs: []
            m.due_since = lambda *args, **kwargs: False
            def fake_sitemap(session, src, status):
                calls["sitemap"] += 1
                status.sitemap_files = 1
                return {}
            m.discover_sitemap_candidates = fake_sitemap
            _, status = m.collect_source(None, source, set(), {"last_sitemap_scan_at": datetime.now(timezone.utc).isoformat()})
        finally:
            m.collect_ritzau_items = original_ritzau
            m.crawl_listing_pages = original_listing
            m.collect_feed_items = original_feed
            m.discover_sitemap_candidates = original_sitemap
            m.due_since = original_due
        self.assertEqual(calls["sitemap"], 1)
        self.assertTrue(status.sitemap_scan_performed)

    def test_fast_crawl_limits_pagination_without_warning(self):
        source = {
            "name": "Testministeriet",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "historical_start_urls": ["https://example.dk/nyheder/2026"],
            "article_prefixes": ["/nyheder/"],
        }
        calls = []
        original_fetch = m.fetch
        old_cfg = dict(m.RUNTIME_CONFIG)
        try:
            m.RUNTIME_CONFIG["fast_listing_pages"] = 4
            def fake_fetch(session, url):
                calls.append(url)
                page = len(calls)
                body = (
                    f'<a href="/nyheder/artikel-{page}">En tydelig artikeloverskrift nummer {page}</a>'
                    f'<a href="/nyheder?page={page + 1}">Næste</a>'
                )
                return types.SimpleNamespace(
                    url=url,
                    headers={"content-type": "text/html"},
                    content=body.encode(),
                    text=body,
                )
            m.fetch = fake_fetch
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(None, source, status, {}, fast=True)
        finally:
            m.fetch = original_fetch
            m.RUNTIME_CONFIG.clear(); m.RUNTIME_CONFIG.update(old_cfg)
        self.assertEqual(status.listing_pages, 4)
        self.assertEqual(len(candidates), 4)
        self.assertTrue(status.fast_mode)
        self.assertTrue(status.pagination_limited)
        self.assertEqual(status.errors, [])
        self.assertNotIn(source["historical_start_urls"][0], calls)

    def test_fast_state_keeps_deep_candidate_baseline(self):
        status = m.SourceStatus("Testministeriet", "https://example.dk/")
        status.fast_mode = True
        status.listing_pages = 4
        status.article_candidates = 3
        status.methods.append("HTML")
        previous = {"schema_version": 1, "sources": {"Testministeriet": {"last_full_candidate_count": 120}}}
        updated = m.update_source_state(previous, [status])
        self.assertEqual(updated["sources"]["Testministeriet"]["last_full_candidate_count"], 120)

    def test_workflow_schedule_runs_every_half_hour_and_keeps_separate_audit(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("YAML-validering køres særskilt, når PyYAML er installeret.")
        workflow = yaml.load(Path(".github/workflows/pages.yml").read_text(), Loader=yaml.BaseLoader)
        schedule = workflow["on"]["schedule"]
        self.assertEqual({row["cron"] for row in schedule},
                         {"17,47 * * * *", gate.DEEP_SCHEDULE, gate.AUDIT_SCHEDULE})
        self.assertTrue(all(row["timezone"] == "Europe/Copenhagen" for row in schedule))

    def test_next_only_pagination_ignores_far_numeric_page_links(self):
        source = {
            "name": "Danmarks Statistik",
            "home_url": "https://www.dst.dk/",
            "start_urls": ["https://www.dst.dk/da/Statistik/udgivelser"],
            "article_prefixes": ["/nyt/"],
            "pagination_next_only": True,
        }
        soup = BeautifulSoup(
            '<a href="?page=701">701</a><a href="?page=2">Næste</a>',
            "html.parser",
        )
        current = source["start_urls"][0]
        numeric, next_link = soup.find_all("a")
        self.assertFalse(m.listing_link_candidate(numeric, "https://www.dst.dk/da/Statistik/udgivelser?page=701", current, source))
        self.assertTrue(m.listing_link_candidate(next_link, "https://www.dst.dk/da/Statistik/udgivelser?page=2", current, source))

    def test_next_only_pagination_accepts_accessible_next_class_without_text(self):
        source = {
            "name": "Dansk Sprognævn",
            "home_url": "https://dsn.dk/",
            "start_urls": ["https://dsn.dk/nyheder/"],
            "article_prefixes": ["/nyheder-og-arrangementer/"],
            "pagination_next_only": True,
        }
        soup = BeautifulSoup(
            '<a class="mtt-simple-pagination__toggle mtt-simple-pagination__toggle--next" '
            'href="https://dsn.dk/nyheder/?pagenumber=2"></a>',
            "html.parser",
        )
        anchor = soup.find("a")
        self.assertTrue(m.listing_link_candidate(
            anchor, anchor["href"], source["start_urls"][0], source
        ))

    def test_full_audit_stops_cleanly_on_first_all_old_listing_page(self):
        source = {
            "name": "Sekventielt arkiv",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
            "allow_plain_listing_date": True,
            "pagination_next_only": True,
            "stop_pagination_before_archive_start": True,
            "max_listing_pages": 10,
        }
        pages = {
            "https://example.dk/nyheder": '''<article><a href="/nyheder/aktuel">Aktuel nyhed</a><time>02.09.2026</time></article>
              <a href="/nyheder?page=2">Næste</a>''',
            "https://example.dk/nyheder?page=2": '''<article><a href="/nyheder/gammel">Gammel nyhed</a><time>02.09.2025</time></article>
              <a href="/nyheder?page=3">Næste</a>''',
        }
        calls = []
        original_fetch = m.fetch
        try:
            def fake_fetch(session, url):
                calls.append(url)
                body = pages[url]
                return types.SimpleNamespace(
                    url=url,
                    headers={"content-type": "text/html"},
                    content=body.encode(),
                    text=body,
                )
            m.fetch = fake_fetch
            status = m.SourceStatus(source["name"], source["home_url"])
            candidates, _ = m.crawl_listing_pages(None, source, status, {}, full_audit=True)
        finally:
            m.fetch = original_fetch
        self.assertEqual(calls, ["https://example.dk/nyheder", "https://example.dk/nyheder?page=2"])
        self.assertEqual(len(candidates), 2)
        self.assertEqual(status.errors, [])

    def test_sitemap_ignores_explicit_old_year_even_with_new_lastmod(self):
        source = {
            "name": "Testministeriet",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
        }
        xml = b'''<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.dk/nyheder/2025/gammel-artikel</loc><lastmod>2026-08-27</lastmod></url>
          <url><loc>https://example.dk/nyheder/2026/ny-artikel</loc><lastmod>2026-08-27</lastmod></url>
        </urlset>'''
        original_seeds = m.sitemap_seed_urls
        original_fetch = m.fetch
        try:
            m.sitemap_seed_urls = lambda *args, **kwargs: ["https://example.dk/sitemap.xml"]
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(content=xml)
            result = m.discover_sitemap_candidates(None, source, m.SourceStatus(source["name"], source["home_url"]))
        finally:
            m.sitemap_seed_urls = original_seeds
            m.fetch = original_fetch
        self.assertEqual(list(result.values())[0].url, "https://example.dk/nyheder/2026/ny-artikel")
        self.assertEqual(len(result), 1)

    def test_sitemap_uses_exact_date_at_end_of_article_url(self):
        source = {
            "name": "PET",
            "home_url": "https://pet.dk/",
            "start_urls": ["https://pet.dk/"],
            "article_prefixes": ["/presse/nyheder/2026/"],
        }
        xml = b'''<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://pet.dk/presse/nyheder/2026/nyhed/2026/5/29</loc><lastmod>2026-09-01</lastmod></url>
        </urlset>'''
        original_seeds = m.sitemap_seed_urls
        original_fetch = m.fetch
        try:
            m.sitemap_seed_urls = lambda *args, **kwargs: ["https://pet.dk/sitemap.xml"]
            m.fetch = lambda *args, **kwargs: types.SimpleNamespace(content=xml)
            result = m.discover_sitemap_candidates(None, source, m.SourceStatus(source["name"], source["home_url"]))
        finally:
            m.sitemap_seed_urls = original_seeds
            m.fetch = original_fetch
        candidate = next(iter(result.values()))
        self.assertEqual(candidate.published.date().isoformat(), "2026-05-29")

    def test_url_publication_date_rejects_invalid_or_nonterminal_dates(self):
        self.assertIsNone(m.publication_date_from_url_path("https://example.dk/nyhed/2026/2/30"))
        self.assertIsNone(m.publication_date_from_url_path("https://example.dk/2026/5/29/nyhed"))

    def test_article_keeps_public_permalink_after_internal_controller_redirect(self):
        source = {
            "name": "Danmarks Statistik",
            "home_url": "https://www.dst.dk/",
            "start_urls": ["https://www.dst.dk/da/Statistik/udgivelser"],
            "article_prefixes": ["/nyt/"],
        }
        candidate = m.Candidate("https://www.dst.dk/nyt/52342", title="Foreløbig titel")
        html = '''<meta property="cludo:DstPubReleaseDateTime" content="07-09-2026 08:00">
          <h1>Rekordhøj eksport af varer og tjenester i juli</h1><p class="lead">En kort manchet.</p>'''
        response = types.SimpleNamespace(
            url="https://www.dst.dk/da/Statistik/udgivelser/NytHtml?cid=52342",
            text=html,
        )
        original_fetch = m.fetch
        try:
            m.fetch = lambda *args, **kwargs: response
            item = m.item_from_candidate(None, source, candidate, m.SourceStatus(source["name"], source["home_url"]))
        finally:
            m.fetch = original_fetch
        self.assertIsNotNone(item)
        self.assertEqual(item.url, candidate.url)
        self.assertEqual(item.published.date().isoformat(), "2026-09-07")

    def test_better_item_heals_title_equal_to_source_name(self):
        old = self.item("Testministeriet", "Testministeriet", "https://example.dk/nyheder/test", "2026-08-20")
        new = self.item("Testministeriet", "En rigtig og meningsfuld artikeloverskrift", "https://example.dk/nyheder/test", "2026-08-20")
        self.assertEqual(m.better_item(old, new).title, new.title)

    def test_better_item_heals_kulturministeriet_boilerplate_description(self):
        dt = datetime.fromisoformat("2026-09-01T08:00:00+00:00")
        old = m.Item(
            "Kulturministeriet", "Kulturpas", "https://kum.dk/aktuelt/nyheder/kulturpas", dt,
            "Kulturministeriets væsentligste opgaver består i ministerrådgivning og lovgivningsmæssige initiativer. Kulturministeriet består af et departement og en styrelse.",
        )
        new = m.Item(
            "Kulturministeriet", "Kulturpas", "https://kum.dk/aktuelt/nyheder/kulturpas", dt,
            "Færre unge end forventet har søgt om at få et digitalt kulturpas.",
        )
        self.assertEqual(m.better_item(old, new).description, new.description)

    def test_rss_and_category_routes_are_not_articles(self):
        source = {"home_url": "https://example.dk/", "article_prefixes": ["/nyheder/"]}
        self.assertFalse(m.looks_like_article("https://example.dk/nyheder/nyheder-rss", source))
        self.assertFalse(m.looks_like_article("https://example.dk/nyheder/faglige-nyheder", source))

    def test_archive_identity_survives_serialization_fields(self):
        item = self.item("Testministeriet", "En stabil artikelidentitet med en tydelig titel", "https://x.dk/nyheder/stabil", "2026-08-20")
        raw = {"source": item.source, "title": item.title, "url": item.url, "published": item.published.isoformat(), "description": item.description, "article_id": item.article_id, "first_seen_at": item.first_seen_at.isoformat()}
        loaded = m.item_from_archive_dict(raw)
        self.assertEqual(loaded.article_id, item.article_id)
        self.assertEqual(loaded.first_seen_at, item.first_seen_at)

    def test_footer_is_two_rows(self):
        item = self.item("Testministeriet", "En testartikel med tilstrækkelig lang titel", "https://example.dk/nyheder/test", "2026-08-20")
        source = {"name":"Testministeriet","home_url":"https://example.dk/","start_urls":["https://example.dk/nyheder"],"article_prefixes":["/nyheder/"]}
        status = m.SourceStatus("Testministeriet", "https://example.dk/")
        status.listing_pages = 1
        html = m.build_html(
            [m.DisplayEntry(item)], "feed.xml", [source], [status],
            site_url="https://example.dk/ministerienyt/",
            goatcounter_code="ministerienyt", ui_config={},
        )
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.select("footer .footer-row")
        self.assertEqual(len(rows), 2)
        self.assertEqual(soup.select_one(".changelog > summary").get_text(strip=True), f"v{m.APP_VERSION}")
        self.assertEqual(
            soup.select_one("#about-contact-open .about-label-long").get_text(strip=True),
            "Om siden og kontakt",
        )
        dialog = soup.select_one("#about-contact-dialog")
        self.assertIsNotNone(dialog)
        self.assertIn("uofficielt hobbyprojekt", dialog.get_text(" ", strip=True))
        self.assertIn("Oversigten kan være forsinket eller ufuldstændig.", dialog.get_text(" ", strip=True))
        self.assertIn("Kontrollér altid oplysningerne hos den officielle kilde.", dialog.get_text(" ", strip=True))
        self.assertIn("Jakob Flintegaard Rud", dialog.get_text(" ", strip=True))
        self.assertEqual(dialog.select_one('a[href^="mailto:"]')["href"], "mailto:jakob@rud.net")
        self.assertIn("aboutContactDialog.showModal()", html)
        self.assertIn("Kulturministeriets synlige artikelmanchet", html)
        self.assertEqual([link.get_text(strip=True) for link in soup.select(".brand-nav .brand-link")], ["Ministerienyt", "Styrelsesnyt"])
        self.assertEqual(soup.select_one(".brand-nav .brand-link.active").get_text(strip=True), "Ministerienyt")
        self.assertEqual(soup.select_one(".brand-nav a[href='styrelsesnyt/']").get_text(strip=True), "Styrelsesnyt")
        self.assertIn("Unikke besøg seneste 30 dage", rows[1].get_text(" ", strip=True))
        self.assertIn("dage:&nbsp;<span id=\"visit-counter\"", html)
        outage = soup.select_one("header #outage-status")
        self.assertIsNotNone(outage)
        self.assertTrue(outage.has_attr("hidden"))
        self.assertIsNone(soup.select_one("#sources > summary #outage-status"))
        self.assertIn("const STALLED_MIN_AGE_MS = 2 * 60 * 60 * 1000", html)
        self.assertNotIn("Opdatering forsinket", html)
        self.assertEqual(soup.select_one('link[rel="canonical"]')["href"], "https://example.dk/ministerienyt/")
        self.assertEqual(soup.select_one('meta[property="og:title"]')["content"], "Ministerienyt")
        self.assertIn("params.getAll('favorit')", html)
        self.assertIn("url.searchParams.append('favorit', favorite)", html)
        self.assertIn("params.getAll('emne')", html)
        self.assertIn("ministerienyt.savedTopics.v1", html)
        self.assertIsNotNone(soup.select_one("#topics-menu #topics-only"))
        self.assertIn("De samme emner bruges på Ministerienyt og Styrelsesnyt", html)
        self.assertEqual(len(soup.select("#favorites-menu")), 1)
        self.assertIsNotNone(soup.select_one("#favorites-menu #mine-only"))
        self.assertIsNone(soup.select_one(".quick-actions > #mine-only"))
        self.assertNotIn("★ Favoritter", html)
        period_buttons = soup.select(".period-row .period-button")
        self.assertEqual(
            [(button.get_text(strip=True), button.get("data-days")) for button in period_buttons],
            [("Alle", ""), ("I dag", "today"), ("3 dage", "3"), ("7 dage", "7"), ("30 dage", "30")],
        )
        self.assertIn("['today', '3', '7', '30']", html)
        self.assertIn("timeZone: 'Europe/Copenhagen'", html)
        self.assertIn("record.day === todayKey", html)

    def test_archive_years_roll_forward_only_when_the_year_begins(self):
        source = {
            "start_urls": ["https://example.dk/nyheder/2026/"],
            "article_prefixes": ["/nyheder/2026/"],
            "article_url_regex": r"^/nyheder/2026/",
        }
        during_2026 = m.expand_source_archive_years(
            source, datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
        )
        self.assertEqual(during_2026["start_urls"], ["https://example.dk/nyheder/2026/"])
        self.assertNotIn("2027", during_2026["article_url_regex"])

        during_2027 = m.expand_source_archive_years(
            source, datetime(2027, 1, 1, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(
            during_2027["start_urls"],
            ["https://example.dk/nyheder/2027/", "https://example.dk/nyheder/2026/"],
        )
        self.assertIn("(?:2026|2027)", during_2027["article_url_regex"])

    def test_progressive_archive_limits_html_and_only_shows_years_with_articles(self):
        source = {
            "name": "Testministeriet",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
        }
        status = m.SourceStatus(source["name"], source["home_url"])
        status.listing_pages = 1
        entries = []
        for day in range(230):
            published = datetime(2026, 1, 1, tzinfo=timezone.utc) + m.timedelta(days=day)
            item = m.Item(
                source["name"], f"Testartikel nummer {day} med en tydelig titel",
                f"https://example.dk/nyheder/{day}", published,
            )
            entries.append(m.DisplayEntry(item))
        with TemporaryDirectory() as tmp:
            shards = m.write_archive_shards(Path(tmp), entries, {source["name"]: source})
            html = m.build_html(entries, "feed.xml", [source], [status], archive_shards=shards)
            soup = BeautifulSoup(html, "html.parser")
            self.assertEqual(len(soup.select("article.card")), 200)
            self.assertEqual(shards, [{"year": 2026, "url": "archive/2026.json", "count": 230}])
            self.assertTrue((Path(tmp) / "archive" / "2026.json").exists())
            self.assertIsNone(soup.select_one('.year-button[data-year="2027"]'))
            self.assertIn('const ARCHIVE_TOTAL = 230', html)
            self.assertIn('ensureFullArchive()', html)

            future = m.Item(
                source["name"], "Første artikel i det nye år med en tydelig titel",
                "https://example.dk/nyheder/2027/foerste", datetime(2027, 1, 2, tzinfo=timezone.utc),
            )
            future_entries = [m.DisplayEntry(future), *entries]
            future_shards = m.write_archive_shards(Path(tmp), future_entries, {source["name"]: source})
            future_html = m.build_html(
                future_entries, "feed.xml", [source], [status], archive_shards=future_shards
            )
            future_soup = BeautifulSoup(future_html, "html.parser")
            self.assertIsNotNone(future_soup.select_one('.year-button[data-year="2027"]'))
            self.assertEqual([row["year"] for row in future_shards], [2027, 2026])

    def test_styrelsesnyt_is_independent_main_page(self):
        item = self.item("Digitaliseringsstyrelsen", "Ny digital løsning gør hverdagen enklere", "https://digst.dk/nyheder/test", "2026-08-20")
        source = {
            "name": "Digitaliseringsstyrelsen",
            "home_url": "https://digst.dk/",
            "start_urls": ["https://digst.dk/nyheder/"],
            "article_prefixes": ["/nyheder/"],
            "responsible_ministry": "Forsknings-, Uddannelses- og Digitaliseringsministeriet",
        }
        status = m.SourceStatus(source["name"], source["home_url"])
        status.listing_pages = 1
        config = {
            "site_name": "Styrelsesnyt",
            "site_kind": "agencies",
            "page_heading": "Nyheder fra danske styrelser og myndigheder",
            "favorites_label": "Mine myndigheder",
            "storage_namespace": "styrelsesnyt",
            "ministerienyt_href": "../",
            "styrelsesnyt_href": "./",
        }
        html = m.build_html(
            [m.DisplayEntry(item)], "feed.xml", [source], [status],
            site_url="https://example.dk/ministerienyt/styrelsesnyt/", ui_config=config,
        )
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(soup.title.get_text(strip=True), "Styrelsesnyt – Nyheder fra danske styrelser og myndigheder")
        self.assertEqual(soup.select_one("h1").get_text(strip=True), "Nyheder fra danske styrelser og myndigheder")
        self.assertEqual(soup.select_one(".brand-nav .brand-link.active").get_text(strip=True), "Styrelsesnyt")
        self.assertEqual(soup.select_one(".brand-nav a[href='../']").get_text(strip=True), "Ministerienyt")
        self.assertIn("Mine myndigheder", soup.select_one("#favorites-summary").get_text(" ", strip=True))
        self.assertIn('"styrelsesnyt.seenArticleIds.v2"', html)
        self.assertNotIn('"ministerienyt.seenArticleIds.v2"', html)
        self.assertIn("Forsknings-, Uddannelses- og Digitaliseringsministeriet", html)
        self.assertIn("Samme historie fra flere styrelser eller myndigheder samles i ét kort.", html)
        self.assertIn("ministerienyt.savedTopics.v1", html)
        self.assertEqual(soup.select_one("#sources thead tr").get_text(" ", strip=True).count("Indhold"), 1)
        self.assertIn("Tilhørsforhold", soup.select_one("#sources thead tr").get_text(" ", strip=True))
        self.assertNotIn("Ministerområde", soup.select_one("#sources thead tr").get_text(" ", strip=True))

    def test_styrelsesnyt_rss_has_own_identity(self):
        item = self.item("Digitaliseringsstyrelsen", "Ny digital løsning gør hverdagen enklere", "https://digst.dk/nyheder/test", "2026-08-20")
        rss = m.build_rss(
            [m.DisplayEntry(item)],
            "https://example.dk/styrelsesnyt/",
            "https://example.dk/styrelsesnyt/feed.xml",
            {item.source: {}},
            {"site_name": "Styrelsesnyt", "rss_title": "Styrelsesnyt – nyheder fra danske styrelser og myndigheder"},
        ).decode("utf-8")
        self.assertIn("Styrelsesnyt – nyheder fra danske styrelser og myndigheder", rss)
        self.assertIn(f"Styrelsesnyt {m.APP_VERSION}", rss)

    def test_zero_articles_does_not_create_source_note(self):
        source = {
            "name": "Myndighed uden artikler",
            "home_url": "https://example.dk/",
            "start_urls": ["https://example.dk/nyheder"],
            "article_prefixes": ["/nyheder/"],
        }
        status = m.SourceStatus(source["name"], source["home_url"])
        status.listing_pages = 1
        status.self_test = "pass"
        html = m.build_html([], "feed.xml", [source], [status])
        soup = BeautifulSoup(html, "html.parser")
        row = soup.select_one("#sources tbody tr")
        cells = row.select("td")
        self.assertEqual(cells[1].get_text(" ", strip=True), "Nyhed")
        self.assertEqual(cells[2].get_text(" ", strip=True), "0")
        self.assertEqual(cells[3].get_text(" ", strip=True), "OK")
        self.assertEqual(cells[-1].get_text(" ", strip=True), "–")
        self.assertNotIn("Ingen artikler fundet fra kilden", html)
        self.assertNotIn("bemærkning", soup.select_one("#sources summary").get_text(" ", strip=True).casefold())

    def test_quality_warning_is_visible_separately_from_technical_status(self):
        item = self.item("Testministeriet", "En testartikel med en tydelig titel", "https://example.dk/nyheder/test", "2026-08-20")
        source = {"name":"Testministeriet","home_url":"https://example.dk/","start_urls":["https://example.dk/nyheder"],"article_prefixes":["/nyheder/"]}
        status = m.SourceStatus("Testministeriet", "https://example.dk/")
        status.listing_pages = 1
        status.self_test = "warn"
        status.self_test_notes = ["En hentemetode fejlede, men en anden lykkedes."]
        html = m.build_html([m.DisplayEntry(item)], "feed.xml", [source], [status])
        soup = BeautifulSoup(html, "html.parser")
        self.assertIsNone(soup.select_one("#health-link"))
        self.assertIn("1 bemærkning", soup.select_one("#sources summary").get_text(" ", strip=True))
        self.assertIn("Bemærkning", soup.select_one("#sources tbody tr").get_text(" ", strip=True))
        self.assertIn("En hentemetode fejlede, men en anden lykkedes.", html)


class NewAgencyTests(unittest.TestCase):
    def setUp(self):
        self.sources = m.load_sources_config(Path("agency_sources.json"))
        self.config = m.load_site_config(Path("agency_site_config.json"))
        self.catalogues = {s["news_catalogue"]: s for s in self.sources if "news_catalogue" in s}

    def run_catalogue(self, kind, *pages, known=None):
        from unittest.mock import patch, Mock
        def page(content):
            response = Mock()
            response.content = content.encode() if isinstance(content, str) else b""
            response.headers = {}
            response.json.return_value = content
            return response
        with patch.object(m, "fetch", side_effect=[page(p) for p in pages]) as fetch:
            result = m.collect_source(None, self.catalogues[kind], known or set(), fast=True)
        return result[0], result[1], fetch

    def test_only_danish_press_releases_not_market_data_or_future_news(self):
        def tile(path, stamp):
            link = json.dumps(dict(url=path, text="Nyt om dansk økonomi"))
            meta = json.dumps(dict(publishTime=dict(dateTime=stamp)))
            return f"""<dnb-tile link='{link}' meta-data='{meta}' text="Manchet"></dnb-tile>"""
        root = "/da/viden-og-nyheder/presse/"
        stamp = "2026-03-10T09:00:00"
        page = tile(root+"arkiv/2026/test-nyhed", stamp) + tile(root+"markedsmeddelelser/2026/stat", stamp)
        page += tile(root+"arkiv/2099/fremtid", "2099-01-02T09:00:00")
        items, st, _ = self.run_catalogue("nationalbank", page)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].published.isoformat(), "2026-03-10T08:00:00+00:00")
        self.assertEqual(m.infer_article_type(items[0], self.catalogues["nationalbank"]), "Pressemeddelelse")
        again, st, _ = self.run_catalogue("nationalbank", page, known={m.canonical_url(items[0].url)})
        self.assertFalse(again)
        self.assertTrue(m.source_crawl_ok(st))
        self.assertEqual(st.known_candidates_skipped, 1)

    def test_health_catalogue_uses_public_list_key_and_rejects_external_links(self):
        key = "12345678-0000-0000-0000-000000000001"
        data = json.dumps(dict(parentKey=key,apiPrefix="/assets-dsd/api"))
        page = f"""<dsd-newslistpage data-json='{data}'></dsd-newslistpage>"""
        path = self.catalogues["digital_health"]["article_prefixes"][0] + "titel/"
        row = dict(title="Nyt om sundhedsdata", link=path, date="2026-01-02T00:00:00", manchet="<p>Tekst</p>")
        items, st, fetch = self.run_catalogue("digital_health", page, [row, row, dict(row, link="https://example.org"+path)])
        self.assertEqual([x.description for x in items], ["Tekst"])
        self.assertEqual(fetch.call_args.args[1], "https://digitalsundheddanmark.dk/assets-dsd/api/comp/dsd/newslist?parentKey="+key)
        _, st, fetch = self.run_catalogue("digital_health", page.replace("/assets-dsd/api", "//example.org"))
        self.assertEqual(fetch.call_count, 1)
        self.assertFalse(m.source_crawl_ok(st))

    def test_institute_pagination_filters_genres_without_excluding_a_news_story_about_debate(self):
        def card(slug, title):
            return f"""<div class="node--type-news"><h3><a href="/nyheder/{slug}">{title}</a></h3>
            <time datetime="2026-03-01T10:00:00Z"></time><div class="field-intro">{slug}</div></div>"""
        pages = [card("kronik","KRONIK: Uddannelse")+card("debat","Debatindlæg: Nyt forslag")+'<a rel="next">Næste</a>',
                 card("nyhed","Ny undersøgelse skaber debat")+card("tilmeld","Invitation til konference")]
        pages[1] += card("opinion", "Verden forandrer sig")
        pages += ['<article><h1>Ny undersøgelse skaber debat</h1></article>',
                  '<article><div class="octo-slug">Kronik</div><h1>Verden forandrer sig</h1></article>']
        items, st, fetch = self.run_catalogue("human_rights", *pages)
        self.assertEqual(len(st.excluded_genres), 1)
        self.assertEqual(st.article_fetches, 2)
        self.assertEqual(m.update_source_state({}, [st])["sources"][st.name]["excluded_genres"], st.excluded_genres)
        self.assertEqual([x.description for x in items], ["nyhed"])
        self.assertTrue(fetch.call_args_list[1].args[1].endswith("?page=1"))
        self.assertEqual(st.listing_pages, 2)

    def test_new_year_keeps_original_byline_and_migrates_filters(self):
        current, previous = "Digital Sundhed Danmark", "Sundhedsdatastyrelsen"
        for stamp, count in (("2026-12-15T22:59:59Z",82), ("2026-12-15T23:00:00Z",81), ("2026-12-31T23:00:00Z",81)):
            now = datetime.fromisoformat(stamp)
            statuses = [m.SourceStatus(s["name"], s["home_url"], methods=["HTML"], self_test="pass")
                        for s in self.sources]
            shown, _, lookup, aliases = m.source_presentation(self.sources, statuses, self.config, now)
            self.assertEqual(len(shown), count)
            html = m.build_html([], "feed.xml", self.sources, statuses, ui_config=self.config, presentation_at=now)
            self.assertIn(f"({count} myndigheder)", html)
            self.assertEqual(len(BeautifulSoup(html, "html.parser").select("#sources tbody tr")), count)
            self.assertEqual(previous.casefold() in aliases, count == 81)
        self.assertEqual(aliases[previous.casefold()], current.casefold())
        self.assertNotIn(current.casefold(), aliases)
        item = m.with_item_identity(m.Item(previous, "En tidligere historie om sundhed", "https://sundhedsdatastyrelsen.dk/nyheder/test",
                                          datetime(2026, 3, 10, tzinfo=timezone.utc)))
        card = m.display_entry_payload(m.DisplayEntry(item),lookup)
        self.assertEqual(card["source"], previous)
        self.assertEqual(card["id"], item.article_id)
        self.assertIn(current.casefold(), card["sources"])


class AuthorityTransitionTests(unittest.TestCase):
    def setUp(self):
        self.sources = m.load_sources_config(Path(__file__).with_name("agency_sources.json"))
        self.config = m.load_site_config(Path(__file__).with_name("agency_site_config.json"))
        self.members = [source for source in self.sources if source["name"] in {"DMI", "Klimadatastyrelsen"}]
        self.statuses = [m.SourceStatus(source["name"], source["home_url"], listing_pages=1, methods=["HTML"], self_test="pass") for source in self.members]
        self.before = datetime.fromisoformat("2026-11-30T22:59:59+00:00")
        self.after = datetime.fromisoformat("2026-11-30T23:00:00+00:00")
        self.group = "DMI, Kort og Grunddata"

    def item(self, source, date, suffix):
        return m.Item(source, "En vigtig nyhed om klima og kort " + suffix, "https://www.dmi.dk/nyheder/" + suffix,
                      datetime.fromisoformat(date + "T00:00:00+00:00"), "Manchet.", "stable-" + suffix,
                      datetime.fromisoformat("2026-10-01T08:00:00+00:00"))

    def test_merger_uses_danish_midnight_and_keeps_crawl_sources(self):
        original = json.dumps(self.sources, sort_keys=True)
        before, _, _, aliases = m.source_presentation(self.sources, self.statuses, self.config, self.before)
        self.assertEqual(len(before), 83)
        self.assertEqual(aliases, {})
        after, _, lookup, aliases = m.source_presentation(self.sources, self.statuses, self.config, self.after)
        self.assertEqual(len(after), 82)
        self.assertEqual(sum(source["name"] == self.group for source in after), 1)
        self.assertNotIn("DMI", [source["name"] for source in after])
        self.assertNotIn("Klimadatastyrelsen", [source["name"] for source in after])
        self.assertEqual(set(lookup), {source["name"] for source in self.sources} | {self.group})
        self.assertEqual(aliases, {"dmi": self.group.casefold(), "klimadatastyrelsen": self.group.casefold()})
        self.assertEqual(json.dumps(self.sources, sort_keys=True), original)

    def test_history_ids_dates_and_shards_remain_stable(self):
        old = self.item("DMI", "2026-11-15", "old")
        new = self.item("Klimadatastyrelsen", "2026-12-01", "new")
        _, _, lookup, _ = m.source_presentation(self.members, self.statuses, self.config, self.after)
        payloads = [m.display_entry_payload(m.DisplayEntry(item), lookup) for item in [old, new]]
        self.assertEqual([p["source"] for p in payloads], ["DMI", self.group])
        for item, payload in zip([old, new], payloads):
            self.assertEqual(payload["id"], item.article_id)
            self.assertEqual(payload["published"], item.published.isoformat())
            self.assertEqual(payload["first_seen"], item.first_seen_at.isoformat())
            self.assertEqual(payload["url"], item.url)
            self.assertEqual(payload["sources"], self.group.casefold())
        entries = [m.DisplayEntry(old), m.DisplayEntry(new)]
        with TemporaryDirectory() as tmp:
            m.write_archive_shards(Path(tmp), entries, lookup)
            shard = json.loads((Path(tmp) / "archive/2026.json").read_text())
            self.assertEqual({p["id"] for p in shard["items"]}, {old.article_id, new.article_id})
            self.assertTrue(all(p["sources"] == self.group.casefold() for p in shard["items"]))
        rss = m.ET.fromstring(m.build_rss(entries, "https://example.dk/", "feed.xml", lookup, self.config))
        self.assertEqual([node.findtext("category") for node in rss.findall("channel/item")], ["DMI", self.group])
        self.assertEqual([node.findtext("link") for node in rss.findall("channel/item")], [old.url, new.url])
        self.assertFalse(rss.findall("channel/item/source"))

    def test_combined_source_count_filters_and_component_warning(self):
        old = self.item("DMI", "2026-11-15", "old")
        new = self.item("Klimadatastyrelsen", "2026-12-01", "new")
        html = m.build_html([m.DisplayEntry(old), m.DisplayEntry(new)], "feed.xml", self.members, self.statuses,
                            ui_config=self.config, presentation_at=self.after)
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(len(soup.select("#source option")), 2)
        self.assertEqual(len(soup.select(".favorite-option")), 1)
        self.assertEqual(soup.select_one("#sources tbody tr").select("td")[3].get_text(strip=True), "2")
        self.assertIn('"dmi": "dmi, kort og grunddata"', html)
        self.assertIn("JSON.parse(favRaw).map(currentSource)", html)
        self.assertIn("params.getAll('favorit').map(currentSource)", html)
        self.assertIn("sourceSelect.value = currentSource(params.get('kilde'))", html)
        self.statuses[0].self_test = "fail"
        self.statuses[0].public_warning = True
        self.statuses[0].errors = ["Liste kunne ikke hentes"]
        _, grouped_statuses, _, _ = m.source_presentation(self.members, self.statuses, self.config, self.after)
        self.assertTrue(m.source_has_public_warning(grouped_statuses[0]))
        self.assertTrue(m.source_crawl_ok(grouped_statuses[0]))
        self.assertEqual(grouped_statuses[0].errors, ["Klimadatastyrelsen: Liste kunne ikke hentes"])

    def test_duplicate_story_is_counted_once_in_merged_source_row(self):
        item = self.item("DMI", "2026-11-15", "duplicate")
        extra = self.item("Klimadatastyrelsen", "2026-11-15", "duplicate-other")
        html = m.build_html([m.DisplayEntry(item, [extra])], "feed.xml", self.members, self.statuses,
                            ui_config=self.config, presentation_at=self.after)
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(soup.select_one("#sources tbody tr").select("td")[3].get_text(strip=True), "1")

    def test_medst_official_date_beats_year_in_title_and_body(self):
        source = next(s for s in self.sources if s["name"] == "Medarbejder- og Kompetencestyrelsen")
        soup = BeautifulSoup('<h1>Cirkulære om satsregulering pr. 1. januar 2026</h1>'
                             '<li class="area-content__date"><time class="area-content__date-time" datetime="2025-12-19">19.12.2025</time></li>'
                             '<p>Gælder fra 1. januar 2026.</p>', "html.parser")
        date = m.date_from_soup(soup, source)
        self.assertEqual(date.date().isoformat(), "2025-12-19")
        self.assertLess(date, m.ARCHIVE_START)
        soup.select_one("time")["datetime"] = "2026-10-01"
        self.assertEqual(m.date_from_soup(soup, source).date().isoformat(), "2026-10-01")


class PublicationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)

    def test_dst_does_not_confuse_reference_period_and_publication_date(self):
        dst = next(x for x in m.load_sources_config(Path("agency_sources.json")) if x["name"] == "Danmarks Statistik")
        soup = BeautifulSoup("""
          <div class="release-row"><div class="rel-type-date">Nyt fra Danmarks Statistik / 8.1.2026</div>
            <a href="/nyt/51517">Ledigheden steg i november 2025</a>
            <div class="flash-text">Tallene gælder 1. november 2025.</div></div>
          <div class="release-row"><div class="rel-type-date">Nyt fra Danmarks Statistik / 8.12.2025</div>
            <a href="/nyt/12345">Prognose for 2026</a></div>""", "html.parser")
        dates = [m.listing_fields(a, "https://www.dst.dk" + a["href"], dst["start_urls"][0], dst)[2] for a in soup.select("a")]
        self.assertEqual([d.date().isoformat() for d in dates], ["2026-01-08", "2025-12-08"])

    def test_socialministeriet_current_and_previous_article_paths(self):
        source = next(s for s in m.load_sources_config(Path("sources.json")) if s["name"] == "Socialministeriet")
        for path in ["2026/november/bred-aftale-om-sociale-indsatser/", "nyhedsarkiv/2026/maj/bred-aftale-om-sociale-indsatser/"]:
            self.assertTrue(m.looks_like_article("https://sm.dk/nyheder/" + path, source))
        self.assertFalse(m.looks_like_article("https://sm.dk/nyheder/2026/", source))

    def test_common_outage_groups_only_related_partial_failures(self):
        sources = [dict(name=str(i), start_urls=[f"https://s{i}.dk/"]) for i in range(10)]
        rows = [m.SourceStatus(s["name"], s["start_urls"][0], listing_pages=int(i >= 4), public_warning=i < 6)
                for i, s in enumerate(sources)]
        rows[4].issue_since = rows[5].issue_since = self.now.isoformat()
        rows[4].errors = ["ConnectTimeoutError"]
        rows[5].unexpected_redirects = ["other.dk"]
        page = BeautifulSoup(m.build_html([], "feed.xml", sources, rows), "html.parser")
        self.assertIn("Én anden kilde", page.select_one("#sources .coverage-notice").get_text())
        self.assertEqual(len(page.select(".source-warn")), 1)
        self.assertIn("ændret adresse", page.select_one(".source-note").get_text())

    def test_partial_archive_loss_cannot_replace_live_files(self):
        from unittest.mock import patch
        import pages_pipeline as pipe
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "minister/public").mkdir(parents=True)
            older = dict(updated_at=self.now.isoformat(), total_archive_items=1000, healthy_sources=22)
            newer = dict(older, total_archive_items=200)
            with patch.object(pipe, "validate_public", side_effect=[newer, older]):
                with self.assertRaisesRegex(ValueError, "10 %"):
                    pipe.receive_live(root, root, root / "incoming", root / "site", "minister", "https://example.dk/")
            self.assertFalse((root / "site").exists())

    def test_notice_requires_time_and_distinct_slots_then_clears(self):
        from unittest.mock import patch
        import os
        state = {}
        for minutes, slot, ok, count, warn in [
            (0, "A", False, 1, False), (10, "A", False, 1, False),
            (30, "B", False, 2, False), (60, "C", False, 3, False),
            (119, "D", False, 4, False), (120, "E", False, 5, True),
            (130, "E", True, 0, False), (150, "F", False, 1, False)
        ]:
            row = m.SourceStatus("A", "https://a.dk", listing_pages=int(ok), self_test="pass" if ok else "fail")
            m.publication_policy([row], state.get("sources", {}), self.now + m.timedelta(minutes=minutes), slot)
            self.assertEqual((row.issue_slots, m.source_has_public_warning(row)), (count, warn))
            with patch.dict(os.environ, {"MINISTERIENYT_SLOT": slot}):
                state = m.update_source_state(state, [row])

    def test_partial_coverage_and_real_fallback_are_distinguished(self):
        old = {"A": {"issue_slots": 2, "issue_since": (self.now - m.timedelta(hours=3)).isoformat()}}
        for warning in (False, True):
            row = m.SourceStatus("A", "https://a.dk", listing_pages=1, article_candidates=12,
                                 self_test="warn", public_warning=warning, errors=["503 unavailable"])
            m.publication_policy([row], old, self.now, "C")
            self.assertEqual(row.public_warning, warning)
            self.assertNotIn("503", " ".join(m.public_source_notes(row)))
            self.assertEqual(row.issue_slots, 3 if warning else 0)

    def test_existing_outage_and_unexpected_redirect_are_not_hidden(self):
        old = {"A": {"consecutive_failures": 5, "last_success_at": (self.now - m.timedelta(hours=3)).isoformat()}}
        fail = m.SourceStatus("A", "https://a.dk", self_test="fail")
        redirect = m.SourceStatus("B", "https://b.dk", listing_pages=1, unexpected_redirects=["other.dk"])
        m.publication_policy([fail, redirect], old, self.now, "A")
        self.assertTrue(fail.public_warning and redirect.public_warning)

    def test_network_budget_visits_every_host(self):
        from unittest.mock import patch
        hosts = [dict(name=str(i), home_url=f"https://s{i}.dk/") for i in range(6)]
        counts = m.Counter()
        def visit(session, source, *args, **kw):
            name = source["name"]
            counts[name] += 1
            return [], m.SourceStatus(name, source["home_url"], errors=["ConnectTimeoutError"])
        with patch.object(m, "collect_source", visit), patch.object(m.time, "sleep"):
            _, rows = m.collect_fresh_items(hosts, set(), fast=True)
        self.assertEqual(len(rows), 6)
        self.assertEqual([counts[s["name"]] for s in hosts], [2, 2, 1, 1, 1, 1])

    def test_invalid_archive_or_wrong_rss_cannot_be_published(self):
        import pages_pipeline as pipe
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "archive").mkdir()
            stamp = self.now.isoformat()
            for name in pipe.PUBLIC_FILES:
                (root / name).write_text("ok", encoding="utf-8")
            (root / "index.html").write_text(f'data-updated="{stamp}"')
            pipe.write_json(root / "status.json", {"updated_at": stamp, "display_items_after_deduplication": 1})
            feed = root / "feed.xml"
            feed.write_text("<rss><channel><item><link>https://a.dk</link></item></channel></rss>")
            path = root / "archive/2026.json"
            row = {"id": "a", "title": "Test", "url": "https://a.dk"}
            for rows in ([], [row, row], [dict(row, id="")], [dict(row, url="https://b.dk")]):
                pipe.write_json(path, {"count": len(rows), "items": rows, "year": 2026})
                with self.assertRaises(ValueError):
                    pipe.validate_public(root)
            pipe.write_json(path, {"count": 1, "items": [row], "year": 2026})
            self.assertEqual(pipe.validate_public(root)["updated_at"], stamp)


class SearchAndSharingTests(unittest.TestCase):
    def test_google_file_published_unchanged_only_for_matching_token(self):
        import pages_pipeline as pipe
        with TemporaryDirectory() as work:
            repo = Path(work)
            site = repo / "site"
            site.mkdir()
            valid = repo / "google0123456789abcdef.html"
            valid.write_bytes(b"google-site-verification: google0123456789abcdef.html\r\n")
            (repo/"googlebad.html").write_bytes(valid.read_bytes())
            (repo/"googleother.html").write_text("<html>Other</html>")
            pipe.publish_google_verification(repo, site)
            self.assertEqual(list(site.iterdir()), [site / valid.name])
            self.assertEqual((site / valid.name).read_bytes(), valid.read_bytes())

    def test_sitemap_tracks_visible_pages_and_preview_urls(self):
        import pages_pipeline as pipe
        import struct
        from xml.etree import ElementTree as ET
        base = "https://example.dk/Ministerienyt/"
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "robots.txt").write_text("User-agent: *\nAllow: /\n")
            for view, suffix in gate.VIEW_PATHS.items():
                target = folder / suffix
                cfg = pipe.view_config(Path("."), view)
                m.generate_pwa_assets(target, cfg)
                html = m.build_html([], "feed.xml", [], [], site_url=base+suffix, ui_config=cfg)
                (target / "index.html").write_text(html, encoding="utf-8")
                doc = BeautifulSoup(html, "html.parser")
                self.assertIn(cfg["page_heading"], doc.title.text)
                schema = json.loads(doc.select_one('script[type="application/ld+json"]').string)
                self.assertEqual(schema["url"], base+suffix)
                self.assertEqual(schema["isPartOf"]["url"], base)
                self.assertEqual(doc.select_one('meta[property="og:image"]')["content"], base+suffix+"deling.png")
                self.assertEqual(struct.unpack(">II", (target/"deling.png").read_bytes()[16:24]), (1200,630))
            pipe.write_sitemap(folder, "https://Example.DK/Ministerienyt/")
            self.assertIn("Sitemap: " + base + "sitemap.xml", (folder / "robots.txt").read_text())
            def urls():
                return [e.text for e in ET.parse(folder / "sitemap.xml").findall(".//{*}loc")]
            self.assertEqual(urls(), [base, base+"styrelsesnyt/"])
            hidden = m.build_html([], "feed.xml", [], [], site_url=base+"styrelsesnyt/", noindex=True)
            (folder/"styrelsesnyt/index.html").write_text(hidden, encoding="utf-8")
            self.assertNotIn("application/ld+json", hidden)
            pipe.write_sitemap(folder, base)
            self.assertEqual(urls(), [base])


class EditionNineTests(unittest.TestCase):
    def test_independent_hosts_but_not_one_shared_api(self):
        rows = [m.SourceStatus(str(i), f"https://{i}.dk/",
                errors=["ConnectTimeoutError"] if i < 4 else ["HTTP 502"] if i == 4 else [],
                listing_pages=int(i>4)) for i in range(83)]
        data=m.health_payload(rows,[],{},0)
        self.assertEqual(m.network_targets(data), {"0","1","2","3"})
        for row in data["sources"][:4]:
            row["errors"]=["HTTPSConnectionPool(host='shared.dk', port=443): ConnectTimeoutError"]
        self.assertFalse(m.network_targets(data))

    def test_redirect_to_home_with_success_status(self):
        src={"home_url":"https://myndighed.dk/", "start_urls":["https://myndighed.dk/nyt/"]}
        old="https://myndighed.dk/nyt/test"
        for target in ["https://ny.dk/","https://myndighed.dk/nyt/"]:
            self.assertEqual(m.link_verdict(old,target,200,src),"redirect_to_front_or_listing")
        self.assertEqual(m.link_verdict(old,old,503,src),"inconclusive")
        self.assertEqual(m.link_verdict(old,old,410,src),"missing")

    def test_danish_year_boundary_and_fallback_sort_in_both_views(self):
        for prefix in ("","agency_"):
            sources=m.load_sources_config(Path(prefix+"sources.json"))
            source=sources[0]
            lookup={source["name"]:source}
            cfg=m.load_site_config(Path(prefix+"site_config.json"))
            def row(title, stamp, seen):
                i=m.Item(source["name"], title, "https://example.dk/"+title,datetime.fromisoformat(stamp),"Kort tekst",
                         title,datetime.fromisoformat(seen))
                return m.DisplayEntry(i)
            a=row("A","2026-12-31T23:10:00Z","2027-01-02T03:00:00Z")
            b=row("B","2027-01-01T00:00:00Z","2027-01-01T13:00:00Z")
            c=row("C","2027-01-01T12:00:00Z","2027-01-01T17:00:00Z")
            d=row("D","2026-12-31T00:00:00Z","2027-01-01T20:00:00Z")
            rows=[a,b,c,d]
            ordered=sorted(rows,key=m.display_order,reverse=True)
            self.assertEqual([x.primary.title for x in ordered],list("BCAD"))
            with TemporaryDirectory() as work:
                folder=Path(work)
                parts=m.write_archive_shards(folder,rows,lookup)
                self.assertEqual([(x['year'],x['count']) for x in parts],[(2027,3),(2026,1)])
                m.write_reader_assets(folder,rows,lookup,parts,'https://example.dk/',cfg,c.primary.published)
                reader=json.loads((folder/'reader.json').read_text())
                feed=m.ET.parse(folder/reader['feeds'][0]['path'])
                self.assertTrue(feed.findtext("channel/item/link").endswith("/B"))
                doc=BeautifulSoup(m.build_html(rows,"feed.xml",[source],[],ui_config=cfg,archive_shards=parts),"html.parser")
                self.assertEqual([x['data-id'] for x in doc.select('.card')],list('BCAD'))
                self.assertTrue(doc.select_one('[data-year="2027"]'))

    def test_verification_tag_and_invalid_token(self):
        for value,expected in [("abc_Def-0123456789",True),("",False),('x"><script>',False)]:
            config=dict(google_site_verification=value)
            doc=BeautifulSoup(m.build_html([],"feed.xml",[],[],ui_config=config),"html.parser")
            node=doc.select_one('head meta[name="google-site-verification"]')
            self.assertEqual(bool(node),expected)
            if expected:
                self.assertEqual(node['content'],value)

    def test_merged_article_in_each_source_feed_with_correct_link(self):
        stamp=datetime.fromisoformat("2026-11-30T00:00:00Z")
        a,b=[m.Item(letter,"Ny aftale om klima","https://example.dk/"+letter,stamp,"Uddrag",letter,stamp)
             for letter in ("A","B")]
        lookup={"A":{},"B":{}}
        with TemporaryDirectory() as work:
            folder=Path(work)
            m.write_reader_assets(folder,[m.DisplayEntry(a,(b,))],lookup,[],"https://example.dk/",{},stamp)
            feeds=json.loads((folder/'reader.json').read_text())['feeds']
            for row in feeds[:2]:
                feed=m.ET.parse(folder/row["path"])
                self.assertEqual(feed.findtext("channel/item/link"),"https://example.dk/"+row["name"])
            self.assertTrue(any(f["name"]=="Klima" for f in feeds))



if __name__ == "__main__":
    unittest.main()
