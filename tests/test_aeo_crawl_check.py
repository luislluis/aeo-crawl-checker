"""Offline unit tests for aeo_crawl_check.py using mocked HTTP fixtures."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

import aeo_crawl_check as checker


RICH_SSR_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Example Brand | Operator-Led eCommerce Systems</title>
  <meta name="description" content="Operator-led eCommerce automation, technical AEO, and backend integrations built on server-rendered HTML with complete JSON-LD entity graphs.">
  <link rel="canonical" href="https://example.com/">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Organization",
        "@id": "https://example.com/#org",
        "name": "Example Brand",
        "url": "https://example.com/",
        "sameAs": ["https://github.com/example", "https://www.linkedin.com/company/example"]
      },
      {
        "@type": "Person",
        "@id": "https://example.com/#founder",
        "name": "Alex Founder",
        "worksFor": {"@id": "https://example.com/#org"}
      },
      {
        "@type": "WebSite",
        "@id": "https://example.com/#website",
        "url": "https://example.com/",
        "name": "Example Brand"
      },
      {
        "@type": "Service",
        "@id": "https://example.com/#service",
        "name": "Technical AEO Audit",
        "provider": {"@id": "https://example.com/#org"}
      },
      {
        "@type": "FAQPage",
        "@id": "https://example.com/#faq",
        "mainEntity": []
      }
    ]
  }
  </script>
</head>
<body>
  <main>
    <h1>Operator-Led eCommerce Systems and Technical AEO</h1>
    <p>""" + ("Reliable server-rendered HTML gives AI search crawlers immediate access to factual claims, service scope, and structured entity graphs. " * 14) + """</p>
  </main>
</body>
</html>
"""

EMPTY_REACT_SPA_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>SPA App</title>
  <script type="module" src="/assets/index-abc123.js"></script>
</head>
<body>
  <div id="root"></div>
</body>
</html>
"""

EMPTY_NEXT_SPA_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <script src="/_next/static/chunks/main.js"></script>
</head>
<body>
  <div id="__next">   </div>
</body>
</html>
"""

GOOD_ROBOTS = """User-agent: OAI-SearchBot
Allow: /

User-agent: PerplexityBot
Allow: /

User-agent: Claude-SearchBot
Allow: /

User-agent: *
Allow: /

Sitemap: https://example.com/sitemap.xml
"""

BLOCKING_ROBOTS = """User-agent: OAI-SearchBot
Disallow: /

User-agent: PerplexityBot
Disallow: /

User-agent: *
Disallow: /
"""

GOOD_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.com/</loc></url>
  <url><loc>https://example.com/services</loc></url>
</urlset>
"""

GOOD_LLMS_TXT = """# Example Brand

> Server-rendered eCommerce automation and technical AEO.

## Key Pages
- https://example.com/
- https://example.com/services
"""


def make_mock_fetcher(routes: dict[str, checker.HttpResponse]) -> checker.Fetcher:
    def _fetch(url: str, user_agent: str, timeout: int) -> checker.HttpResponse:
        key_with_ua = f"{user_agent}|{url}"
        if key_with_ua in routes:
            return routes[key_with_ua]
        if url in routes:
            return routes[url]
        return checker.HttpResponse(
            url=url, final_url=url, status=404, body="Not Found", byte_count=9
        )

    return _fetch


class TestAEOCrawlCheck(unittest.TestCase):
    def test_perfect_ssr_site_scores_100(self) -> None:
        routes = {
            "https://example.com/": checker.HttpResponse(
                url="https://example.com/",
                final_url="https://example.com/",
                status=200,
                body=RICH_SSR_HTML,
                byte_count=len(RICH_SSR_HTML.encode("utf-8")),
            ),
            "https://example.com/robots.txt": checker.HttpResponse(
                url="https://example.com/robots.txt",
                final_url="https://example.com/robots.txt",
                status=200,
                body=GOOD_ROBOTS,
                byte_count=len(GOOD_ROBOTS.encode("utf-8")),
            ),
            "https://example.com/sitemap.xml": checker.HttpResponse(
                url="https://example.com/sitemap.xml",
                final_url="https://example.com/sitemap.xml",
                status=200,
                body=GOOD_SITEMAP,
                byte_count=len(GOOD_SITEMAP.encode("utf-8")),
            ),
            "https://example.com/llms.txt": checker.HttpResponse(
                url="https://example.com/llms.txt",
                final_url="https://example.com/llms.txt",
                status=200,
                body=GOOD_LLMS_TXT,
                byte_count=len(GOOD_LLMS_TXT.encode("utf-8")),
            ),
            "https://example.com/llms-full.txt": checker.HttpResponse(
                url="https://example.com/llms-full.txt",
                final_url="https://example.com/llms-full.txt",
                status=200,
                body=GOOD_LLMS_TXT,
                byte_count=len(GOOD_LLMS_TXT.encode("utf-8")),
            ),
        }
        report = checker.audit_url("https://example.com", fetcher=make_mock_fetcher(routes))
        self.assertEqual(report["score"], 100)
        self.assertEqual(report["grade"], "A")
        self.assertEqual(report["prioritized_fixes"], [])
        self.assertEqual(report["optional_enhancements"], [])
        self.assertTrue(report["html"]["jsonld"]["has_faqpage"])
        self.assertEqual(report["html"]["jsonld"]["same_as_count"], 2)
        self.assertTrue(report["llms"]["llms_txt"]["present"])
        self.assertTrue(report["llms"]["llms_full_txt"]["present"])

    def test_empty_react_spa_shell_detected_and_penalized(self) -> None:
        routes = {
            "https://spa.example/": checker.HttpResponse(
                url="https://spa.example/",
                final_url="https://spa.example/",
                status=200,
                body=EMPTY_REACT_SPA_HTML,
                byte_count=len(EMPTY_REACT_SPA_HTML.encode("utf-8")),
            ),
            "https://spa.example/robots.txt": checker.HttpResponse(
                url="https://spa.example/robots.txt",
                final_url="https://spa.example/robots.txt",
                status=200,
                body=BLOCKING_ROBOTS,
                byte_count=len(BLOCKING_ROBOTS.encode("utf-8")),
            ),
        }
        report = checker.audit_url("https://spa.example", fetcher=make_mock_fetcher(routes))
        self.assertTrue(report["html"]["likely_client_spa"])
        self.assertIn("react_vite_root", report["html"]["empty_spa_shells"])
        self.assertLessEqual(report["score"], 30)
        self.assertEqual(report["grade"], "F")
        p0_areas = {f["area"] for f in report["prioritized_fixes"] if f["priority"] == "P0"}
        self.assertIn("ssr_html", p0_areas)
        self.assertIn("robots_txt", p0_areas)

    def test_empty_next_shell_detection(self) -> None:
        analysis = checker.analyze_html(EMPTY_NEXT_SPA_HTML)
        self.assertTrue(analysis["likely_client_spa"])
        self.assertIn("nextjs_root", analysis["empty_spa_shells"])
        self.assertEqual(analysis["h1_count"], 0)

    def test_robots_txt_group_precedence(self) -> None:
        txt = """User-agent: *
Disallow: /

User-agent: OAI-SearchBot
Allow: /
"""
        parsed = checker.parse_robots_txt(txt)
        self.assertTrue(parsed["ai_bots"]["OAI-SearchBot"])
        self.assertFalse(parsed["ai_bots"]["PerplexityBot"])
        self.assertFalse(parsed["ai_bots"]["Claude-SearchBot"])

    def test_invalid_sitemap_xml_handled_cleanly(self) -> None:
        parsed = checker.parse_sitemap_xml("<html><body>Not XML sitemap</body></html>")
        self.assertFalse(parsed["valid_xml"])
        self.assertEqual(parsed["url_count"], 0)

    def test_soft_404_html_llms_txt_not_counted_as_present(self) -> None:
        resp = checker.HttpResponse(
            url="https://example.com/llms.txt",
            final_url="https://example.com/llms.txt",
            status=200,
            body="<!doctype html><html><body>404 Page</body></html>",
            byte_count=49,
        )
        checked = checker._check_llms_response(resp)
        self.assertFalse(checked["present"])

    def test_cli_json_and_fail_under(self) -> None:
        routes = {
            "https://spa.example/": checker.HttpResponse(
                url="https://spa.example/",
                final_url="https://spa.example/",
                status=200,
                body=EMPTY_REACT_SPA_HTML,
                byte_count=len(EMPTY_REACT_SPA_HTML.encode("utf-8")),
            ),
        }
        buf = io.StringIO()
        with mock.patch.object(checker, "default_http_fetch", side_effect=make_mock_fetcher(routes)):
            with redirect_stdout(buf):
                rc = checker.main(["https://spa.example", "--json", "--fail-under", "80"])
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["url"], "https://spa.example/")
        self.assertLess(data["score"], 80)


if __name__ == "__main__":
    unittest.main()
