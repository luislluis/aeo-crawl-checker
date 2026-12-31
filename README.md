# OpsJoy AEO Crawl Readiness Checker

A zero-dependency Python 3 CLI tool that checks whether AI search crawlers can actually read your site without executing JavaScript.

Built and open-sourced by **Luis Lluis** at [OpsJoy](https://opsjoy.co) (the home services AI automation division of [GrowthStable](https://growthstable.com)).

## Why this exists

Most modern websites look complete in Chrome while serving an empty `<div id="root"></div>` shell to non-JavaScript crawlers such as `OAI-SearchBot`, `PerplexityBot`, and `Claude-SearchBot`. If an AI search crawler cannot read your raw HTML, structured entities, or sitemap, your brand is invisible in AI answers.

`aeo_crawl_check.py` fetches any URL using real AI search crawler User-Agents, evaluates the raw HTTP response with zero JavaScript execution, and produces a **0 to 100 AEO Crawl Readiness Score** plus a prioritized fix list.

## What it checks

1. **AI Crawler HTTP Access & Parity (20 pts):** Fetches raw HTML with `OAI-SearchBot/1.0`, `PerplexityBot/1.0`, `Claude-SearchBot/1.0`, and a standard bot User-Agent. Flags WAF blocks and bot cloaking mismatches.
2. **Server-Rendered HTML / Empty SPA Shell Detection (20 pts):** Detects empty client-only mounts (`<div id="root"></div>`, `<div id="__next"></div>`, `<div id="app"></div>`, `<div id="__nuxt"></div>`) and measures raw visible word count.
3. **Core Semantic Signals (15 pts):** Verifies non-empty `<h1>`, `<meta name="description">` length, and valid absolute `<link rel="canonical">`.
4. **Structured Entity Graph / JSON-LD (20 pts):** Parses `<script type="application/ld+json">` and `@graph` entities (`Organization`, `Person`, `WebSite`, `Service`, `Product`, `LocalBusiness`, `FAQPage`) plus `sameAs` links.
5. **Crawler Permissions in `robots.txt` (15 pts):** Parses RFC 9309 User-Agent groups to verify `OAI-SearchBot`, `PerplexityBot`, and `Claude-SearchBot` are allowed.
6. **XML `sitemap.xml` Discovery (10 pts):** Verifies HTTP 200, valid XML structure, and indexed `<loc>` entries.
7. **Optional AI Discovery Files (advisory):** Checks `/llms.txt`, `/llms-full.txt`, `FAQPage`, and `sameAs` links without penalizing sites that do not publish optional files.

## Requirements

- Python 3.10+ (standard library only, zero `pip install` dependencies)

## Usage

Audit one or more URLs:

```bash
python3 aeo_crawl_check.py https://opsjoy.co
python3 aeo_crawl_check.py https://opsjoy.co https://growthstable.com
```

Output machine-readable JSON:

```bash
python3 aeo_crawl_check.py https://opsjoy.co --json
```

Use as a CI quality gate (exit code `1` if score drops below threshold):

```bash
python3 aeo_crawl_check.py https://opsjoy.co --fail-under 90
```

## Sample output

```text
========================================================================
AEO Crawl Readiness Report: https://opsjoy.co/
Score: 100/100 (Grade A) | Raw HTML: 32,025 bytes
========================================================================
Category Breakdown:
  - AI Crawler Access          20/20
  - Server-Rendered HTML       20/20
  - Semantic Signals           15/15
  - Structured Data (JSON-LD)  20/20
  - robots.txt Permissions     15/15
  - XML Sitemap                10/10

AI Crawler HTTP Checks (raw HTML, no JS):
  - OAI-SearchBot/1.0        HTTP 200 (32,025 bytes)
  - PerplexityBot/1.0        HTTP 200 (32,025 bytes)
  - Claude-SearchBot/1.0     HTTP 200 (32,025 bytes)
  - Mozilla/5.0 (compatible; OpsJoy-AEO-Crawl-Checker/1.0; +https://opsjoy.co) HTTP 200 (32,025 bytes)

HTML & Entity Signals:
  - Empty SPA Shell:         None (SSR / static HTML)
  - Visible Word Count:      1,627
  - H1 Tag:                  Grow your ServiceTitan business without burying your office team. (count=1)
  - Canonical URL:           https://opsjoy.co/
  - Meta Description:        183 chars
  - JSON-LD Graph:           nodes=11 | types=['Organization', 'PostalAddress', 'Country', 'Person', 'CollegeOrUniversity', 'Place', 'WebSite', 'WebPage', 'Service'] | sameAs=0

Discovery Files:
  - robots.txt:              HTTP 200 (OAI-SearchBot=ALLOW, PerplexityBot=ALLOW, Claude-SearchBot=ALLOW)
  - sitemap.xml:             HTTP 200 (valid=True, urls=8)
  - llms.txt:                NOT PRESENT (HTTP 404)
  - llms-full.txt:           NOT PRESENT (HTTP 404)

Prioritized Fix List:
  None. All core AEO crawl-readiness checks passed.
```

## Running the offline test suite

```bash
python3 -m unittest discover -s tests -v
```

## About the author

Created by **Luis Lluis**, founder of [GrowthStable](https://growthstable.com) (operator-led eCommerce revenue systems and technical eCommerce AEO) and [OpsJoy](https://opsjoy.co) (ServiceTitan AI automation and Home Services AEO for US contractors).

## License

MIT License. See [LICENSE](LICENSE).
