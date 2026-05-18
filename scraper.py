"""
Japanese SME Website Ugliness Scraper

Discovers Japanese company websites, takes screenshots,
scores them on UI/UX ugliness heuristics, and outputs a CSV report.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class HeuristicResult:
    name: str
    triggered: bool
    weight: int
    detail: str = ""


@dataclass
class SiteReport:
    url: str
    final_url: str = ""
    title: str = ""
    screenshot_path: str = ""
    ugliness_score: int = 0
    max_score: int = 0
    flags: list[str] = field(default_factory=list)
    error: str = ""


# ---------------------------------------------------------------------------
# URL discovery via Google search
# ---------------------------------------------------------------------------

SEARCH_QUERIES = [
    '"{domain}" 会社概要',
    '"{domain}" 株式会社',
    '"{domain}" 有限会社',
    '"{domain}" 企業',
]

INDUSTRY_KEYWORDS = [
    "建設会社",        # construction
    "水道工事",        # plumbing / water works
    "製造業",          # manufacturing
    "運送会社",        # logistics
    "印刷会社",        # printing
    "電気工事",        # electrical work
    "塗装会社",        # painting
    "清掃会社",        # cleaning
    "設備工事",        # facility construction
    "自動車整備",      # auto maintenance
    "農業法人",        # agricultural corp
    "食品加工",        # food processing
    "金属加工",        # metalworking
    "土木工事",        # civil engineering
    "解体工事",        # demolition
    "不動産",          # real estate
    "リフォーム",      # renovation
    "造園",            # landscaping
    "測量",            # surveying
    "鋼構造物",        # steel structures
    "板金加工",        # sheet metal work
    "左官工事",        # plastering
    "看板製作",        # sign making
    "畳店",            # tatami shop
    "石材店",          # stone masonry
    "ガラス店",        # glass shop
    "瓦工事",          # roof tile work
    "井戸掘削",        # well drilling
    "養殖業",          # aquaculture
    "漬物製造",        # pickle manufacturing
    "味噌醸造",        # miso brewing
    "醤油醸造",        # soy sauce brewing
    "豆腐製造",        # tofu manufacturing
    "製麺所",          # noodle factory
    "鍛冶屋",          # blacksmith
    "木工所",          # woodworking shop
    "縫製工場",        # sewing factory
    "染物店",          # dyeing shop
    "畜産業",          # livestock farming
    "園芸店",          # garden shop
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def search_with_playwright(browser_context, query: str, num_results: int = 10) -> list[str]:
    """
    Search Google using Playwright (real browser) to bypass bot detection.
    """
    urls = []
    encoded = urllib.parse.quote_plus(query)
    search_url = f"https://www.google.co.jp/search?q={encoded}&num={num_results}&hl=ja"

    page = browser_context.new_page()
    try:
        page.goto(search_url, wait_until="domcontentloaded", timeout=20000)
        time.sleep(2)

        anchors = page.query_selector_all("a")
        for a in anchors:
            href = a.get_attribute("href") or ""
            if href.startswith("/url?q="):
                real_url = href.split("/url?q=")[1].split("&")[0]
                real_url = urllib.parse.unquote(real_url)
                if is_valid_target(real_url):
                    urls.append(real_url)
            elif href.startswith("http") and is_valid_target(href):
                parsed = urllib.parse.urlparse(href)
                if "google" not in parsed.netloc:
                    urls.append(href)

            if len(urls) >= num_results:
                break
    except Exception as e:
        print(f"  [!] Search error for '{query}': {e}", flush=True)
    finally:
        page.close()

    return urls


def is_valid_target(url: str) -> bool:
    """Filter to keep only Japanese company-ish domains."""
    parsed = urllib.parse.urlparse(url)
    domain = parsed.netloc.lower()

    skip_domains = [
        "google.", "youtube.", "wikipedia.", "facebook.", "twitter.",
        "instagram.", "amazon.", "rakuten.", "yahoo.", "linkedin.",
        "github.", "stackoverflow.", "reddit.", "tiktok.",
    ]
    if any(skip in domain for skip in skip_domains):
        return False

    jp_signals = [".co.jp", ".or.jp", ".ne.jp", ".jp"]
    return any(sig in domain for sig in jp_signals)


def discover_urls(industries: list[str] | None = None,
                  max_per_query: int = 10,
                  delay: float = 3.0,
                  target_count: int = 100) -> list[str]:
    """
    Run Google searches across industries to discover Japanese SME URLs.
    Uses Playwright to render searches like a real browser.
    Stops once target_count unique URLs are collected.
    """
    from playwright.sync_api import sync_playwright

    if industries is None:
        industries = INDUSTRY_KEYWORDS

    seen = set()
    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 900},
            locale="ja-JP",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )

        for keyword in industries:
            if len(results) >= target_count:
                print(f"[*] Reached target of {target_count} URLs, stopping search.", flush=True)
                break

            query = f"{keyword} 株式会社 site:co.jp"
            print(f"[*] Searching ({len(results)}/{target_count}): {query}", flush=True)
            urls = search_with_playwright(context, query, num_results=max_per_query)

            for url in urls:
                normalized = normalize_url(url)
                if normalized not in seen:
                    seen.add(normalized)
                    results.append(url)
                    print(f"    Found: {url}", flush=True)

            time.sleep(delay)

        browser.close()

    print(f"\n[*] Discovered {len(results)} unique URLs\n", flush=True)
    return results


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}".lower()


# ---------------------------------------------------------------------------
# Screenshot capture (Playwright)
# ---------------------------------------------------------------------------

def capture_screenshots(urls: list[str], output_dir: str,
                        viewport_width: int = 1280,
                        viewport_height: int = 900,
                        timeout_ms: int = 30000) -> dict[str, str]:
    """
    Take full-page screenshots of each URL using Playwright.
    Returns dict mapping URL -> screenshot file path.
    Also saves a viewport-only screenshot for quick browsing.
    """
    from playwright.sync_api import sync_playwright

    screenshots_dir = Path(output_dir) / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)

    results = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": viewport_width, "height": viewport_height},
            locale="ja-JP",
            ignore_https_errors=True,
        )

        for i, url in enumerate(urls, 1):
            print(f"[{i}/{len(urls)}] Screenshotting: {url}", flush=True)
            page = context.new_page()

            try:
                page.goto(url, wait_until="networkidle", timeout=timeout_ms)
                time.sleep(1)

                slug = _url_to_slug(url)
                filepath = screenshots_dir / f"{slug}.png"

                page.screenshot(path=str(filepath), full_page=True)
                results[url] = str(filepath)
                print(f"    Saved: {filepath}", flush=True)

            except Exception as e:
                print(f"    [!] Failed: {e}", flush=True)
                results[url] = ""

            finally:
                page.close()

        browser.close()

    return results


def _url_to_slug(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    domain = parsed.netloc.replace(".", "_").replace(":", "_")
    path_hash = hashlib.md5(url.encode()).hexdigest()[:8]
    return f"{domain}_{path_hash}"


# ---------------------------------------------------------------------------
# Ugliness heuristic scoring
# ---------------------------------------------------------------------------

def fetch_html(url: str, timeout: int = 15) -> str | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.text
    except Exception:
        return None


def analyze_ugliness(url: str, html: str) -> tuple[int, int, list[str]]:
    """
    Run heuristic checks on HTML and return (score, max_possible, flags).
    Higher score = uglier.
    """
    soup = BeautifulSoup(html, "lxml")
    checks = [
        _check_table_layout(soup),
        _check_no_viewport(soup),
        _check_inline_styles(soup),
        _check_deprecated_tags(soup),
        _check_flash(soup),
        _check_fixed_width(html),
        _check_no_css_framework(html),
        _check_animated_gifs(soup),
        _check_marquee_blink(soup),
        _check_font_tags(soup),
        _check_excessive_images(soup),
        _check_nested_tables(soup),
        _check_frames(soup),
        _check_missing_https(url),
        _check_clashing_colors(soup),
        _check_too_many_fonts(html),
        _check_no_favicon(soup),
        _check_center_tags(soup),
        _check_spacer_gifs(soup),
        _check_old_doctype(html),
    ]

    score = sum(c.weight for c in checks if c.triggered)
    max_score = sum(c.weight for c in checks)
    flags = [f"{c.name}: {c.detail}" for c in checks if c.triggered]

    return score, max_score, flags


def _check_table_layout(soup: BeautifulSoup) -> HeuristicResult:
    tables = soup.find_all("table")
    layout_tables = [
        t for t in tables
        if not t.find_parent("table") and len(t.find_all("td")) > 4
    ]
    return HeuristicResult(
        "table_layout", len(layout_tables) >= 2, 15,
        f"{len(layout_tables)} likely layout tables"
    )


def _check_no_viewport(soup: BeautifulSoup) -> HeuristicResult:
    vp = soup.find("meta", attrs={"name": "viewport"})
    return HeuristicResult(
        "no_viewport", vp is None, 12,
        "No viewport meta tag (not mobile-friendly)"
    )


def _check_inline_styles(soup: BeautifulSoup) -> HeuristicResult:
    styled = soup.find_all(attrs={"style": True})
    count = len(styled)
    return HeuristicResult(
        "excessive_inline_styles", count > 20, 10,
        f"{count} elements with inline styles"
    )


def _check_deprecated_tags(soup: BeautifulSoup) -> HeuristicResult:
    deprecated = ["font", "center", "marquee", "blink", "u", "strike", "big", "tt"]
    found = []
    for tag in deprecated:
        if soup.find(tag):
            found.append(tag)
    return HeuristicResult(
        "deprecated_html_tags", len(found) > 0, 10,
        f"Found: {', '.join(found)}"
    )


def _check_flash(soup: BeautifulSoup) -> HeuristicResult:
    embeds = soup.find_all("embed", attrs={"type": re.compile(r"flash", re.I)})
    objects = soup.find_all("object", attrs={"type": re.compile(r"flash", re.I)})
    swf_refs = soup.find_all(src=re.compile(r"\.swf", re.I))
    total = len(embeds) + len(objects) + len(swf_refs)
    return HeuristicResult(
        "flash_content", total > 0, 15,
        f"{total} Flash embeds/references"
    )


def _check_fixed_width(html: str) -> HeuristicResult:
    patterns = [
        r'width\s*:\s*\d{3,4}px',
        r'width\s*=\s*["\']?\d{3,4}["\']?',
    ]
    matches = sum(len(re.findall(p, html, re.I)) for p in patterns)
    return HeuristicResult(
        "fixed_width_layout", matches > 3, 8,
        f"{matches} fixed-width declarations"
    )


def _check_no_css_framework(html: str) -> HeuristicResult:
    frameworks = ["bootstrap", "tailwind", "bulma", "foundation",
                  "materialize", "semantic-ui", "uikit"]
    html_lower = html.lower()
    found = any(fw in html_lower for fw in frameworks)
    return HeuristicResult(
        "no_css_framework", not found, 5,
        "No modern CSS framework detected"
    )


def _check_animated_gifs(soup: BeautifulSoup) -> HeuristicResult:
    gifs = soup.find_all("img", src=re.compile(r"\.gif", re.I))
    return HeuristicResult(
        "animated_gifs", len(gifs) > 3, 7,
        f"{len(gifs)} GIF images"
    )


def _check_marquee_blink(soup: BeautifulSoup) -> HeuristicResult:
    marquees = soup.find_all("marquee")
    blinks = soup.find_all("blink")
    total = len(marquees) + len(blinks)
    return HeuristicResult(
        "marquee_blink", total > 0, 12,
        f"{total} marquee/blink elements"
    )


def _check_font_tags(soup: BeautifulSoup) -> HeuristicResult:
    fonts = soup.find_all("font")
    return HeuristicResult(
        "font_tags", len(fonts) > 3, 8,
        f"{len(fonts)} <font> tags"
    )


def _check_excessive_images(soup: BeautifulSoup) -> HeuristicResult:
    imgs = soup.find_all("img")
    return HeuristicResult(
        "excessive_images", len(imgs) > 50, 5,
        f"{len(imgs)} images on page"
    )


def _check_nested_tables(soup: BeautifulSoup) -> HeuristicResult:
    nested = 0
    for table in soup.find_all("table"):
        if table.find("table"):
            nested += 1
    return HeuristicResult(
        "nested_tables", nested > 0, 10,
        f"{nested} nested table structures"
    )


def _check_frames(soup: BeautifulSoup) -> HeuristicResult:
    frames = soup.find_all("frame") + soup.find_all("frameset")
    return HeuristicResult(
        "frames", len(frames) > 0, 15,
        f"{len(frames)} frame/frameset elements"
    )


def _check_missing_https(url: str) -> HeuristicResult:
    return HeuristicResult(
        "no_https", url.startswith("http://"), 5,
        "Site does not use HTTPS"
    )


def _check_clashing_colors(soup: BeautifulSoup) -> HeuristicResult:
    bg_colors = re.findall(
        r'background(?:-color)?\s*:\s*([^;}"]+)',
        str(soup), re.I
    )
    text_colors = re.findall(
        r'(?<!background-)color\s*:\s*([^;}"]+)',
        str(soup), re.I
    )
    bright_pattern = re.compile(
        r'(red|lime|magenta|cyan|yellow|#ff0|#f0f|#0ff)', re.I
    )
    bright_count = sum(
        1 for c in bg_colors + text_colors if bright_pattern.search(c)
    )
    return HeuristicResult(
        "clashing_colors", bright_count > 3, 8,
        f"{bright_count} bright/clashing color values"
    )


def _check_too_many_fonts(html: str) -> HeuristicResult:
    font_families = re.findall(r'font-family\s*:\s*([^;}"]+)', html, re.I)
    unique_families = set()
    for ff in font_families:
        for f in ff.split(","):
            cleaned = f.strip().strip("'\"").lower()
            if cleaned:
                unique_families.add(cleaned)
    return HeuristicResult(
        "too_many_fonts", len(unique_families) > 6, 6,
        f"{len(unique_families)} different font families"
    )


def _check_no_favicon(soup: BeautifulSoup) -> HeuristicResult:
    icon = soup.find("link", rel=re.compile(r"icon", re.I))
    return HeuristicResult(
        "no_favicon", icon is None, 3,
        "No favicon link found"
    )


def _check_center_tags(soup: BeautifulSoup) -> HeuristicResult:
    centers = soup.find_all("center")
    return HeuristicResult(
        "center_tags", len(centers) > 3, 6,
        f"{len(centers)} <center> tags"
    )


def _check_spacer_gifs(soup: BeautifulSoup) -> HeuristicResult:
    spacers = soup.find_all("img", src=re.compile(r"spacer", re.I))
    spacers += soup.find_all("img", attrs={"width": "1", "height": "1"})
    return HeuristicResult(
        "spacer_gifs", len(spacers) > 0, 8,
        f"{len(spacers)} spacer/1x1 images"
    )


def _check_old_doctype(html: str) -> HeuristicResult:
    first_500 = html[:500].lower()
    old_doctypes = ["xhtml", "transitional", "frameset", "html 4", "html 3"]
    found = any(dt in first_500 for dt in old_doctypes)
    return HeuristicResult(
        "old_doctype", found, 7,
        "Uses old HTML doctype (XHTML/HTML4/transitional)"
    )


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def generate_report(reports: list[SiteReport], output_dir: str) -> str:
    """Write CSV report and return its path."""
    out_path = Path(output_dir) / "report.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "URL", "Final URL", "Title", "Ugliness Score",
            "Max Score", "Score %", "Screenshot", "Flags", "Error"
        ])

        sorted_reports = sorted(reports, key=lambda r: r.ugliness_score, reverse=True)

        for r in sorted_reports:
            pct = (r.ugliness_score / r.max_score * 100) if r.max_score > 0 else 0
            writer.writerow([
                r.url,
                r.final_url,
                r.title,
                r.ugliness_score,
                r.max_score,
                f"{pct:.0f}%",
                r.screenshot_path,
                " | ".join(r.flags),
                r.error,
            ])

    print(f"\n[*] Report saved to: {out_path}")
    return str(out_path)


def generate_summary(reports: list[SiteReport]) -> None:
    """Print a summary table to console."""
    sorted_reports = sorted(reports, key=lambda r: r.ugliness_score, reverse=True)

    print("\n" + "=" * 80)
    print("  UGLINESS RANKING")
    print("=" * 80)

    for i, r in enumerate(sorted_reports, 1):
        if r.error:
            status = f"  ERROR: {r.error}"
        else:
            pct = (r.ugliness_score / r.max_score * 100) if r.max_score > 0 else 0
            bar_len = int(pct / 5)
            bar = "█" * bar_len + "░" * (20 - bar_len)
            status = f"  [{bar}] {r.ugliness_score}/{r.max_score} ({pct:.0f}%)"

        title = (r.title[:40] + "...") if len(r.title) > 40 else r.title
        print(f"\n  #{i}  {r.url}")
        print(f"       {title}")
        print(status)
        if r.flags:
            for flag in r.flags[:5]:
                print(f"       - {flag}")
            if len(r.flags) > 5:
                print(f"       ... and {len(r.flags) - 5} more flags")

    print("\n" + "=" * 80)


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run_pipeline(urls: list[str] | None = None,
                 industries: list[str] | None = None,
                 output_dir: str = "output",
                 max_per_query: int = 10,
                 search_delay: float = 4.0,
                 skip_screenshots: bool = False,
                 target_count: int = 100) -> list[SiteReport]:
    """
    Full pipeline: discover -> screenshot -> analyze -> report.
    """
    # Step 1: Get URLs
    if urls:
        print(f"[*] Using {len(urls)} provided URLs", flush=True)
        all_urls = urls
    else:
        print("[*] Discovering URLs via Google search...", flush=True)
        all_urls = discover_urls(industries, max_per_query, search_delay,
                                 target_count=target_count)

    if not all_urls:
        print("[!] No URLs found. Try providing URLs manually with --urls.", flush=True)
        return []

    # Step 2: Screenshots
    screenshot_map: dict[str, str] = {}
    if not skip_screenshots:
        print(f"\n[*] Taking screenshots of {len(all_urls)} sites...", flush=True)
        screenshot_map = capture_screenshots(all_urls, output_dir)
    else:
        print("[*] Skipping screenshots (--no-screenshots)", flush=True)

    # Step 3: Analyze
    print(f"\n[*] Analyzing {len(all_urls)} sites for ugliness heuristics...", flush=True)
    reports: list[SiteReport] = []

    for i, url in enumerate(all_urls, 1):
        print(f"[{i}/{len(all_urls)}] Analyzing: {url}", flush=True)
        report = SiteReport(url=url)
        report.screenshot_path = screenshot_map.get(url, "")

        html = fetch_html(url)
        if html is None:
            report.error = "Failed to fetch HTML"
            reports.append(report)
            continue

        soup = BeautifulSoup(html, "lxml")
        title_tag = soup.find("title")
        report.title = title_tag.get_text(strip=True) if title_tag else "(no title)"

        score, max_score, flags = analyze_ugliness(url, html)
        report.ugliness_score = score
        report.max_score = max_score
        report.flags = flags

        reports.append(report)
        time.sleep(0.5)

    # Step 4: Report
    generate_summary(reports)
    generate_report(reports, output_dir)

    return reports


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Find and score ugly Japanese company websites"
    )
    parser.add_argument(
        "--urls", nargs="+",
        help="Specific URLs to analyze (skip discovery)"
    )
    parser.add_argument(
        "--url-file",
        help="Path to a text file with one URL per line"
    )
    parser.add_argument(
        "--industries", nargs="+",
        help="Japanese industry keywords to search (default: built-in list)"
    )
    parser.add_argument(
        "--max-per-query", type=int, default=10,
        help="Max results per search query (default: 10)"
    )
    parser.add_argument(
        "--search-delay", type=float, default=4.0,
        help="Delay between Google searches in seconds (default: 4.0)"
    )
    parser.add_argument(
        "--output", default="output",
        help="Output directory for screenshots and report (default: output)"
    )
    parser.add_argument(
        "--no-screenshots", action="store_true",
        help="Skip taking screenshots (analysis only)"
    )
    parser.add_argument(
        "--target", type=int, default=100,
        help="Target number of URLs to collect (default: 100)"
    )

    args = parser.parse_args()

    urls = args.urls or []
    if args.url_file:
        with open(args.url_file) as f:
            urls.extend(line.strip() for line in f if line.strip() and not line.startswith("#"))

    run_pipeline(
        urls=urls if urls else None,
        industries=args.industries,
        output_dir=args.output,
        max_per_query=args.max_per_query,
        search_delay=args.search_delay,
        skip_screenshots=args.no_screenshots,
        target_count=args.target,
    )


if __name__ == "__main__":
    main()
