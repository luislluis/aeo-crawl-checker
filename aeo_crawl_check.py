#!/usr/bin/env python3
"""OpsJoy AEO Crawl Readiness Checker (zero-dependency Python 3 CLI).

Audits any website URL the way AI search crawlers read it (raw HTTP HTML with
zero JavaScript execution) using OAI-SearchBot/1.0, PerplexityBot/1.0,
Claude-SearchBot/1.0, and a standard crawler User-Agent.

Detects client-only SPA shells, validates semantic HTML and JSON-LD entity
graphs, parses robots.txt AI crawler permissions, verifies sitemap.xml, checks
llms.txt / llms-full.txt, and outputs a 0-100 AEO Crawl Readiness Score with a
prioritized fix list.

MIT License - Copyright (c) 2026 Luis Lluis / GrowthStable (https://growthstable.com)
Maintained by OpsJoy (https://opsjoy.co).
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Callable

__version__ = "1.0.0"

DEFAULT_TIMEOUT = 15

CRAWLER_USER_AGENTS: list[tuple[str, str]] = [
    ("oai_searchbot", "OAI-SearchBot/1.0"),
    ("perplexitybot", "PerplexityBot/1.0"),
    ("claude_searchbot", "Claude-SearchBot/1.0"),
    ("standard_bot", "Mozilla/5.0 (compatible; OpsJoy-AEO-Crawl-Checker/1.0; +https://opsjoy.co)"),
]

AI_ROBOTS_TOKENS = ("OAI-SearchBot", "PerplexityBot", "Claude-SearchBot")

CORE_ENTITY_TYPES = {
    "Organization",
    "LocalBusiness",
    "Person",
    "WebSite",
    "Service",
    "Product",
    "FAQPage",
}

SPA_EMPTY_SHELL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("react_vite_root", re.compile(r"<div\b[^>]*\bid\s*=\s*[\"']root[\"'][^>]*>\s*</div>", re.I | re.S)),
    ("nextjs_root", re.compile(r"<div\b[^>]*\bid\s*=\s*[\"']__next[\"'][^>]*>\s*</div>", re.I | re.S)),
    ("vue_app_root", re.compile(r"<div\b[^>]*\bid\s*=\s*[\"']app[\"'][^>]*>\s*</div>", re.I | re.S)),
    ("nuxt_root", re.compile(r"<div\b[^>]*\bid\s*=\s*[\"']__nuxt[\"'][^>]*>\s*</div>", re.I | re.S)),
]

H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)
TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
JSONLD_RE = re.compile(
    r"<script\b[^>]*\btype\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.I | re.S,
)
LINK_TAG_RE = re.compile(r"<link\b[^>]*>", re.I | re.S)
META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.I | re.S)
ATTR_RE = re.compile(
    r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'=<>`]+))"
)
STRIP_NON_VISIBLE_RE = re.compile(
    r"<(script|style|noscript|svg|template)\b[^>]*>.*?</\1>", re.I | re.S
)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
TAG_RE = re.compile(r"<[^>]+>")
WORD_RE = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9'-]*\b")


@dataclass
class HttpResponse:
    url: str
    final_url: str
    status: int | None
    body: str
    byte_count: int
    content_type: str = ""
    error: str | None = None


Fetcher = Callable[[str, str, int], HttpResponse]


def normalize_url(raw_url: str) -> str:
    """Ensure a CLI URL has a scheme and clean host."""
    val = raw_url.strip()
    if not val:
        raise ValueError("URL cannot be empty.")
    if not re.match(r"^https?://", val, re.I):
        val = "https://" + val
    parsed = urllib.parse.urlparse(val)
    if not parsed.netloc:
        raise ValueError(f"Invalid URL: {raw_url!r}")
    path = parsed.path or "/"
    return urllib.parse.urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, "")
    )


def default_http_fetch(url: str, user_agent: str, timeout: int = DEFAULT_TIMEOUT) -> HttpResponse:
    """Fetch raw HTTP response without executing JavaScript."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return HttpResponse(
                url=url,
                final_url=resp.geturl(),
                status=resp.status,
                body=raw.decode("utf-8", errors="replace"),
                byte_count=len(raw),
                content_type=resp.headers.get("Content-Type", ""),
            )
    except urllib.error.HTTPError as exc:
        raw = exc.read() if exc.fp else b""
        return HttpResponse(
            url=url,
            final_url=exc.geturl(),
            status=exc.code,
            body=raw.decode("utf-8", errors="replace"),
            byte_count=len(raw),
            content_type=exc.headers.get("Content-Type", "") if exc.headers else "",
        )
    except Exception as exc:
        return HttpResponse(
            url=url,
            final_url=url,
            status=None,
            body="",
            byte_count=0,
            error=str(exc),
        )


def _parse_attrs(tag_html: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in ATTR_RE.finditer(tag_html):
        key = match.group(1).lower()
        val = match.group(2) if match.group(2) is not None else (
            match.group(3) if match.group(3) is not None else (match.group(4) or "")
        )
        attrs[key] = html_lib.unescape(val.strip())
    return attrs


def _clean_text(fragment: str) -> str:
    text = TAG_RE.sub(" ", fragment)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def extract_visible_word_count(html_doc: str) -> int:
    """Estimate visible word count from raw HTML (without JavaScript execution)."""
    cleaned = HTML_COMMENT_RE.sub(" ", html_doc)
    cleaned = STRIP_NON_VISIBLE_RE.sub(" ", cleaned)
    cleaned = TAG_RE.sub(" ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return len(WORD_RE.findall(cleaned))


def _collect_jsonld_details(obj: Any, types: list[str], same_as: list[str], nodes: list[dict[str, Any]]) -> None:
    if isinstance(obj, list):
        for item in obj:
            _collect_jsonld_details(item, types, same_as, nodes)
        return
    if not isinstance(obj, dict):
        return

    if "@graph" in obj and isinstance(obj["@graph"], list):
        for node in obj["@graph"]:
            _collect_jsonld_details(node, types, same_as, nodes)
        return

    if "@type" in obj:
        nodes.append(obj)
        raw_t = obj["@type"]
        if isinstance(raw_t, list):
            for t in raw_t:
                if isinstance(t, str):
                    types.append(t)
        elif isinstance(raw_t, str):
            types.append(raw_t)

    sa = obj.get("sameAs")
    if isinstance(sa, str) and sa.strip():
        same_as.append(sa.strip())
    elif isinstance(sa, list):
        for item in sa:
            if isinstance(item, str) and item.strip():
                same_as.append(item.strip())

    # Recurse into nested dicts/lists (excluding @graph already handled)
    for k, v in obj.items():
        if k in ("@context", "@graph", "@type", "sameAs"):
            continue
        if isinstance(v, (dict, list)):
            _collect_jsonld_details(v, types, same_as, nodes)


def analyze_html(html_doc: str) -> dict[str, Any]:
    """Extract SPA, semantic, metadata, and JSON-LD signals from raw HTML."""
    empty_shells = [
        name for name, rx in SPA_EMPTY_SHELL_PATTERNS if rx.search(html_doc)
    ]

    h1_list = [t for t in (_clean_text(m) for m in H1_RE.findall(html_doc)) if t]
    title_matches = [_clean_text(m) for m in TITLE_RE.findall(html_doc)]
    title = title_matches[0] if title_matches else ""

    canonical = ""
    for tag in LINK_TAG_RE.findall(html_doc):
        attrs = _parse_attrs(tag)
        rel_tokens = attrs.get("rel", "").lower().split()
        if "canonical" in rel_tokens and attrs.get("href"):
            canonical = attrs["href"]
            break

    meta_description = ""
    for tag in META_TAG_RE.findall(html_doc):
        attrs = _parse_attrs(tag)
        if attrs.get("name", "").lower() == "description" and attrs.get("content") is not None:
            meta_description = attrs["content"]
            break

    word_count = extract_visible_word_count(html_doc)

    jsonld_blocks = JSONLD_RE.findall(html_doc)
    entity_types: list[str] = []
    same_as_links: list[str] = []
    nodes: list[dict[str, Any]] = []
    jsonld_errors: list[str] = []
    has_graph = False

    for idx, block in enumerate(jsonld_blocks):
        try:
            parsed = json.loads(block.strip())
        except json.JSONDecodeError as exc:
            jsonld_errors.append(f"block_{idx}: {exc}")
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("@graph"), list):
            has_graph = True
        _collect_jsonld_details(parsed, entity_types, same_as_links, nodes)

    unique_types = list(dict.fromkeys(entity_types))
    unique_same_as = list(dict.fromkeys(same_as_links))

    # Empty SPA shell detected if empty mount exists OR extremely thin HTML with JS bundles
    has_js_script = bool(re.search(r"<script\b[^>]*\bsrc\s*=", html_doc, re.I))
    likely_client_spa = bool(empty_shells) or (word_count < 30 and has_js_script and not h1_list)

    return {
        "title": title,
        "h1_count": len(h1_list),
        "h1_first": h1_list[0][:140] if h1_list else "",
        "visible_word_count": word_count,
        "canonical": canonical,
        "canonical_valid": bool(re.match(r"^https?://", canonical, re.I)),
        "meta_description": meta_description,
        "meta_description_length": len(meta_description),
        "empty_spa_shells": empty_shells,
        "likely_client_spa": likely_client_spa,
        "jsonld": {
            "block_count": len(jsonld_blocks),
            "has_graph": has_graph,
            "node_count": len(nodes),
            "entity_types": unique_types,
            "has_organization": any(t in ("Organization", "LocalBusiness") for t in unique_types),
            "has_person": "Person" in unique_types,
            "has_website": "WebSite" in unique_types,
            "has_service_or_product": any(t in ("Service", "Product") for t in unique_types),
            "has_faqpage": "FAQPage" in unique_types,
            "same_as": unique_same_as,
            "same_as_count": len(unique_same_as),
            "parse_errors": jsonld_errors,
        },
    }


def parse_robots_txt(text: str, path: str = "/") -> dict[str, Any]:
    """Parse robots.txt groups and determine allow/disallow status for key AI bots."""
    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    sitemaps: list[str] = []

    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    seen_rule_in_group = False

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = [p.strip() for p in line.split(":", 1)]
        key = field.lower()

        if key == "sitemap" and value:
            sitemaps.append(value)
        elif key == "user-agent":
            if seen_rule_in_group and current_agents:
                groups.append((current_agents, current_rules))
                current_agents = []
                current_rules = []
                seen_rule_in_group = False
            current_agents.append(value.lower())
        elif key in ("allow", "disallow") and current_agents:
            seen_rule_in_group = True
            current_rules.append((key, value))

    if current_agents:
        groups.append((current_agents, current_rules))

    def _is_allowed(bot_name: str) -> bool:
        target = bot_name.lower()
        exact_rules: list[tuple[str, str]] = []
        wildcard_rules: list[tuple[str, str]] = []

        for agents, rules in groups:
            if target in agents:
                exact_rules.extend(rules)
            elif "*" in agents:
                wildcard_rules.extend(rules)

        active_rules = exact_rules if exact_rules else wildcard_rules
        if not active_rules:
            return True

        best_len = -1
        best_action = "allow"
        for action, rule_path in active_rules:
            if rule_path == "":
                # Empty Disallow means allow all
                if action == "disallow" and best_len < 0:
                    best_action = "allow"
                continue
            if path.startswith(rule_path):
                rule_len = len(rule_path)
                if rule_len > best_len or (rule_len == best_len and action == "allow"):
                    best_len = rule_len
                    best_action = action
        return best_action == "allow"

    bot_permissions = {bot: _is_allowed(bot) for bot in AI_ROBOTS_TOKENS}
    return {
        "ai_bots": bot_permissions,
        "sitemaps": list(dict.fromkeys(sitemaps)),
    }


def parse_sitemap_xml(xml_text: str) -> dict[str, Any]:
    """Validate sitemap XML and count <loc> entries."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return {"valid_xml": False, "url_count": 0, "is_index": False, "error": str(exc)}

    root_tag = root.tag.split("}")[-1].lower()
    is_index = root_tag == "sitemapindex"
    locs = [
        elem.text.strip()
        for elem in root.iter()
        if elem.tag.split("}")[-1].lower() == "loc" and elem.text and elem.text.strip()
    ]
    return {
        "valid_xml": root_tag in ("urlset", "sitemapindex"),
        "url_count": len(dict.fromkeys(locs)),
        "is_index": is_index,
        "error": None if root_tag in ("urlset", "sitemapindex") else f"Unexpected root tag <{root_tag}>",
    }


def _check_llms_response(resp: HttpResponse) -> dict[str, Any]:
    looks_html = bool(re.search(r"<!doctype\s+html|<html\b", resp.body[:300], re.I))
    present = resp.status == 200 and not looks_html and resp.byte_count > 20
    return {
        "url": resp.url,
        "http_status": resp.status,
        "byte_count": resp.byte_count,
        "present": present,
    }


def score_audit(
    crawler_results: dict[str, dict[str, Any]],
    html_analysis: dict[str, Any],
    robots_info: dict[str, Any],
    sitemap_info: dict[str, Any],
    llms_info: dict[str, Any],
) -> tuple[int, dict[str, dict[str, int]], list[dict[str, str]], list[str]]:
    """Calculate transparent 0-100 AEO Crawl Readiness Score + prioritized fixes."""
    breakdown: dict[str, dict[str, int]] = {}
    fixes: list[dict[str, str]] = []
    optional_enhancements: list[str] = []

    # 1. AI Crawler HTTP Access & Parity (20 pts: 5 pts per bot)
    bot_points = 0
    ok_bytes: list[int] = []
    for bot_key, ua in CRAWLER_USER_AGENTS:
        res = crawler_results.get(bot_key, {})
        if res.get("http_status") == 200 and not res.get("error"):
            bot_points += 5
            ok_bytes.append(int(res.get("byte_count", 0)))
        else:
            fixes.append(
                {
                    "priority": "P0",
                    "area": "crawler_access",
                    "issue": f"{ua} received HTTP {res.get('http_status')} ({res.get('error') or 'blocked or error'}).",
                    "fix": f"Allow {ua} through CDN/WAF rules so it receives HTTP 200 with full HTML.",
                }
            )
    if ok_bytes and max(ok_bytes) > 0 and min(ok_bytes) < max(ok_bytes) * 0.8:
        bot_points = max(0, bot_points - 5)
        fixes.append(
            {
                "priority": "P1",
                "area": "crawler_parity",
                "issue": f"HTML size differs across crawlers (min={min(ok_bytes)}B, max={max(ok_bytes)}B).",
                "fix": "Serve identical server-rendered HTML to OAI-SearchBot, PerplexityBot, Claude-SearchBot, and standard crawlers.",
            }
        )
    breakdown["ai_crawler_access"] = {"score": bot_points, "max": 20}

    # 2. Server-Rendered HTML / No Empty SPA Shell (20 pts)
    words = html_analysis["visible_word_count"]
    if html_analysis["likely_client_spa"]:
        ssr_points = 0
        shells = ", ".join(html_analysis["empty_spa_shells"]) or "thin client-side JS shell"
        fixes.append(
            {
                "priority": "P0",
                "area": "ssr_html",
                "issue": f"Client-only SPA shell detected ({shells}; only {words} raw visible words).",
                "fix": "Enable SSR or static prerendering so AI crawlers receive complete HTML without executing JavaScript.",
            }
        )
    elif words >= 150:
        ssr_points = 20
    elif words >= 50:
        ssr_points = 12
        fixes.append(
            {
                "priority": "P1",
                "area": "ssr_html",
                "issue": f"Thin raw HTML content ({words} visible words).",
                "fix": "Render core value proposition, services, proof, and answers directly in server-side HTML (target 300+ words).",
            }
        )
    else:
        ssr_points = 4
        fixes.append(
            {
                "priority": "P0",
                "area": "ssr_html",
                "issue": f"Very thin raw HTML ({words} visible words).",
                "fix": "Render substantive page copy server-side so non-JS crawlers can index your offering.",
            }
        )
    breakdown["server_rendered_html"] = {"score": ssr_points, "max": 20}

    # 3. Core Semantic Signals: H1, Meta Description, Canonical (15 pts)
    semantic_points = 0
    if html_analysis["h1_count"] >= 1:
        semantic_points += 5
    else:
        fixes.append(
            {
                "priority": "P1",
                "area": "semantic_h1",
                "issue": "Missing non-empty <h1> tag in raw HTML.",
                "fix": "Add a single clear <h1> describing the primary topic or offering in server-rendered HTML.",
            }
        )

    desc_len = html_analysis["meta_description_length"]
    if 50 <= desc_len <= 260:
        semantic_points += 5
    elif desc_len > 0:
        semantic_points += 3
        fixes.append(
            {
                "priority": "P2",
                "area": "meta_description",
                "issue": f"Meta description length is {desc_len} chars (recommended 50 to 260 chars).",
                "fix": "Tighten or expand <meta name=\"description\"> to 120 to 200 characters with a direct summary.",
            }
        )
    else:
        fixes.append(
            {
                "priority": "P1",
                "area": "meta_description",
                "issue": "Missing <meta name=\"description\"> tag.",
                "fix": "Add a factual 120 to 200 character meta description in the HTML <head>.",
            }
        )

    if html_analysis["canonical_valid"]:
        semantic_points += 5
    else:
        fixes.append(
            {
                "priority": "P1",
                "area": "canonical",
                "issue": "Missing or non-absolute <link rel=\"canonical\"> tag.",
                "fix": "Add an absolute https:// canonical link tag matching the preferred page URL.",
            }
        )
    breakdown["semantic_signals"] = {"score": semantic_points, "max": 15}

    # 4. Structured Entity Graph / JSON-LD (20 pts)
    ld = html_analysis["jsonld"]
    schema_points = 0
    if ld["block_count"] > 0 and not ld["parse_errors"] and ld["node_count"] > 0:
        schema_points += 5
        core_hits = sum(
            [
                1 if ld["has_organization"] else 0,
                1 if ld["has_person"] else 0,
                1 if ld["has_website"] else 0,
                1 if ld["has_service_or_product"] else 0,
                1 if ld["has_faqpage"] else 0,
            ]
        )
        # 3 or more distinct core entity types earn full 15/15 entity coverage points
        schema_points += min(15, core_hits * 5)
        if core_hits < 3:
            fixes.append(
                {
                    "priority": "P1",
                    "area": "jsonld_entities",
                    "issue": f"JSON-LD only covers {core_hits} core entity categories ({ld['entity_types']}).",
                    "fix": "Publish a linked JSON-LD @graph connecting Organization, Person (founder), WebSite, and Service/Product entities.",
                }
            )
    elif ld["parse_errors"]:
        fixes.append(
            {
                "priority": "P0",
                "area": "jsonld_syntax",
                "issue": f"Invalid JSON-LD syntax: {ld['parse_errors'][0]}",
                "fix": "Fix malformed JSON inside <script type=\"application/ld+json\"> blocks.",
            }
        )
    else:
        fixes.append(
            {
                "priority": "P1",
                "area": "jsonld_missing",
                "issue": "No JSON-LD structured data found in raw HTML.",
                "fix": "Add an inline JSON-LD @graph defining Organization, Person, WebSite, and Service/Product entities.",
            }
        )
    breakdown["structured_data_jsonld"] = {"score": schema_points, "max": 20}

    # 5. robots.txt AI Crawler Permissions (15 pts)
    robots_points = 0
    if robots_info["http_status"] == 200:
        robots_points += 3
        for bot in AI_ROBOTS_TOKENS:
            if robots_info["ai_bots"].get(bot, True):
                robots_points += 4
            else:
                fixes.append(
                    {
                        "priority": "P0",
                        "area": "robots_txt",
                        "issue": f"robots.txt disallows {bot} for this path.",
                        "fix": f"Add 'User-agent: {bot}' with 'Allow: /' in /robots.txt.",
                    }
                )
    else:
        fixes.append(
            {
                "priority": "P1",
                "area": "robots_txt",
                "issue": f"/robots.txt returned HTTP {robots_info['http_status']}.",
                "fix": "Serve a valid /robots.txt (HTTP 200) explicitly allowing AI search bots and referencing sitemap.xml.",
            }
        )
    breakdown["robots_txt_permissions"] = {"score": robots_points, "max": 15}

    # 6. XML Sitemap Discovery (10 pts)
    if sitemap_info["http_status"] == 200 and sitemap_info["valid_xml"] and sitemap_info["url_count"] > 0:
        sitemap_points = 10
    else:
        sitemap_points = 0
        fixes.append(
            {
                "priority": "P1",
                "area": "sitemap_xml",
                "issue": f"sitemap.xml missing or invalid (HTTP {sitemap_info['http_status']}, urls={sitemap_info['url_count']}).",
                "fix": "Publish a valid XML /sitemap.xml listing all canonical indexable URLs and declare it in robots.txt.",
            }
        )
    breakdown["sitemap_xml"] = {"score": sitemap_points, "max": 10}

    # Optional / Advanced AEO Enhancements (advisory, non-penalizing)
    if not llms_info["llms_txt"]["present"]:
        optional_enhancements.append(
            "Optional: publish /llms.txt with a concise plain-text directory of your flagship pages."
        )
    if not llms_info["llms_full_txt"]["present"]:
        optional_enhancements.append(
            "Optional: publish /llms-full.txt with a consolidated machine-readable brand and services reference."
        )
    if not ld["has_faqpage"]:
        optional_enhancements.append(
            "Optional: add FAQPage JSON-LD on key buyer-question pages where visible Q&A content exists."
        )
    if ld["same_as_count"] == 0:
        optional_enhancements.append(
            "Optional: add sameAs URLs (LinkedIn, GitHub, Crunchbase, verified profiles) to Organization and Person JSON-LD."
        )

    total_score = sum(part["score"] for part in breakdown.values())
    priority_rank = {"P0": 0, "P1": 1, "P2": 2}
    fixes.sort(key=lambda item: priority_rank.get(item["priority"], 9))
    return total_score, breakdown, fixes, optional_enhancements


def audit_url(
    raw_url: str,
    timeout: int = DEFAULT_TIMEOUT,
    fetcher: Fetcher = default_http_fetch,
) -> dict[str, Any]:
    """Run a complete AEO crawl-readiness audit for a single URL."""
    target_url = normalize_url(raw_url)
    parsed = urllib.parse.urlparse(target_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path or "/"

    crawler_results: dict[str, dict[str, Any]] = {}
    primary_html = ""
    primary_bytes = 0

    for bot_key, ua in CRAWLER_USER_AGENTS:
        resp = fetcher(target_url, ua, timeout)
        crawler_results[bot_key] = {
            "user_agent": ua,
            "http_status": resp.status,
            "final_url": resp.final_url,
            "byte_count": resp.byte_count,
            "error": resp.error,
        }
        if not primary_html and resp.status == 200 and resp.body:
            primary_html = resp.body
            primary_bytes = resp.byte_count

    html_analysis = analyze_html(primary_html)

    # robots.txt
    robots_url = f"{origin}/robots.txt"
    robots_resp = fetcher(robots_url, CRAWLER_USER_AGENTS[0][1], timeout)
    if robots_resp.status == 200:
        parsed_robots = parse_robots_txt(robots_resp.body, path=path)
        robots_info = {
            "url": robots_url,
            "http_status": robots_resp.status,
            "ai_bots": parsed_robots["ai_bots"],
            "sitemaps": parsed_robots["sitemaps"],
        }
    else:
        robots_info = {
            "url": robots_url,
            "http_status": robots_resp.status,
            "ai_bots": {bot: False for bot in AI_ROBOTS_TOKENS},
            "sitemaps": [],
        }

    # sitemap.xml (prefer sitemap declared in robots.txt on same host, else /sitemap.xml)
    sitemap_url = f"{origin}/sitemap.xml"
    for declared in robots_info["sitemaps"]:
        if urllib.parse.urlparse(declared).netloc.lower() == parsed.netloc.lower():
            sitemap_url = declared
            break

    sm_resp = fetcher(sitemap_url, CRAWLER_USER_AGENTS[0][1], timeout)
    if sm_resp.status == 200:
        sm_parsed = parse_sitemap_xml(sm_resp.body)
        sitemap_info = {
            "url": sitemap_url,
            "http_status": sm_resp.status,
            **sm_parsed,
        }
    else:
        sitemap_info = {
            "url": sitemap_url,
            "http_status": sm_resp.status,
            "valid_xml": False,
            "url_count": 0,
            "is_index": False,
            "error": sm_resp.error or f"HTTP {sm_resp.status}",
        }

    # llms.txt & llms-full.txt
    llms_txt_resp = fetcher(f"{origin}/llms.txt", CRAWLER_USER_AGENTS[0][1], timeout)
    llms_full_resp = fetcher(f"{origin}/llms-full.txt", CRAWLER_USER_AGENTS[0][1], timeout)
    llms_info = {
        "llms_txt": _check_llms_response(llms_txt_resp),
        "llms_full_txt": _check_llms_response(llms_full_resp),
    }

    score, breakdown, fixes, optional_enhancements = score_audit(
        crawler_results=crawler_results,
        html_analysis=html_analysis,
        robots_info=robots_info,
        sitemap_info=sitemap_info,
        llms_info=llms_info,
    )

    if score >= 90:
        grade = "A"
    elif score >= 80:
        grade = "B"
    elif score >= 65:
        grade = "C"
    elif score >= 50:
        grade = "D"
    else:
        grade = "F"

    return {
        "url": target_url,
        "origin": origin,
        "score": score,
        "grade": grade,
        "raw_html_bytes": primary_bytes,
        "breakdown": breakdown,
        "crawlers": crawler_results,
        "html": html_analysis,
        "robots_txt": robots_info,
        "sitemap_xml": sitemap_info,
        "llms": llms_info,
        "prioritized_fixes": fixes,
        "optional_enhancements": optional_enhancements,
    }


def print_human_report(reports: list[dict[str, Any]]) -> None:
    """Render a readable terminal report for each audited URL."""
    for rep in reports:
        h = rep["html"]
        ld = h["jsonld"]
        rb = rep["robots_txt"]
        sm = rep["sitemap_xml"]
        ll = rep["llms"]

        print("=" * 72)
        print(f"AEO Crawl Readiness Report: {rep['url']}")
        print(f"Score: {rep['score']}/100 (Grade {rep['grade']}) | Raw HTML: {rep['raw_html_bytes']:,} bytes")
        print("=" * 72)

        print("Category Breakdown:")
        labels = {
            "ai_crawler_access": "AI Crawler Access",
            "server_rendered_html": "Server-Rendered HTML",
            "semantic_signals": "Semantic Signals",
            "structured_data_jsonld": "Structured Data (JSON-LD)",
            "robots_txt_permissions": "robots.txt Permissions",
            "sitemap_xml": "XML Sitemap",
        }
        for area, pts in rep["breakdown"].items():
            label = labels.get(area, area.replace("_", " ").title())
            print(f"  - {label:<26} {pts['score']:>2}/{pts['max']}")

        print("\nAI Crawler HTTP Checks (raw HTML, no JS):")
        for _, cr in rep["crawlers"].items():
            print(
                f"  - {cr['user_agent']:<24} HTTP {cr['http_status']} ({cr['byte_count']:,} bytes)"
            )

        print("\nHTML & Entity Signals:")
        spa_status = "DETECTED (" + ", ".join(h["empty_spa_shells"]) + ")" if h["likely_client_spa"] else "None (SSR / static HTML)"
        print(f"  - Empty SPA Shell:         {spa_status}")
        print(f"  - Visible Word Count:      {h['visible_word_count']:,}")
        print(f"  - H1 Tag:                  {h['h1_first'] or 'MISSING'} (count={h['h1_count']})")
        print(f"  - Canonical URL:           {h['canonical'] or 'MISSING'}")
        print(f"  - Meta Description:        {h['meta_description_length']} chars")
        print(
            f"  - JSON-LD Graph:           nodes={ld['node_count']} | types={ld['entity_types']} | sameAs={ld['same_as_count']}"
        )

        print("\nDiscovery Files:")
        bot_flags = ", ".join(
            f"{b}={'ALLOW' if ok else 'BLOCK'}" for b, ok in rb["ai_bots"].items()
        )
        print(f"  - robots.txt:              HTTP {rb['http_status']} ({bot_flags})")
        print(
            f"  - sitemap.xml:             HTTP {sm['http_status']} (valid={sm['valid_xml']}, urls={sm['url_count']})"
        )
        print(
            f"  - llms.txt:                {'PRESENT' if ll['llms_txt']['present'] else 'NOT PRESENT'} (HTTP {ll['llms_txt']['http_status']})"
        )
        print(
            f"  - llms-full.txt:           {'PRESENT' if ll['llms_full_txt']['present'] else 'NOT PRESENT'} (HTTP {ll['llms_full_txt']['http_status']})"
        )

        print("\nPrioritized Fix List:")
        if not rep["prioritized_fixes"]:
            print("  None. All core AEO crawl-readiness checks passed.")
        else:
            for idx, fix in enumerate(rep["prioritized_fixes"], start=1):
                print(f"  {idx}. [{fix['priority']}] {fix['issue']}")
                print(f"     Fix: {fix['fix']}")

        if rep["optional_enhancements"]:
            print("\nOptional Enhancements (non-scoring):")
            for tip in rep["optional_enhancements"]:
                print(f"  - {tip}")
        print()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="aeo_crawl_check.py",
        description="Zero-dependency CLI to score AI search crawl readiness (0-100) for any website URL.",
    )
    parser.add_argument(
        "urls",
        nargs="+",
        help="One or more website URLs to audit (e.g. https://opsjoy.co https://growthstable.com).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP request timeout in seconds (default {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--fail-under",
        type=int,
        default=0,
        help="Exit with status 1 if any audited URL scores below this threshold (0 to 100).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    reports: list[dict[str, Any]] = []
    for raw_url in args.urls:
        try:
            reports.append(audit_url(raw_url, timeout=args.timeout))
        except Exception as exc:
            print(f"Error auditing {raw_url}: {exc}", file=sys.stderr)
            return 2

    if args.json:
        payload: Any = reports[0] if len(reports) == 1 else {"results": reports}
        print(json.dumps(payload, indent=2))
    else:
        print_human_report(reports)

    if args.fail_under > 0 and any(r["score"] < args.fail_under for r in reports):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
