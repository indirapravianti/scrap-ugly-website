# Japanese SME Ugly Website Scraper

Discovers Japanese company websites, takes screenshots, scores them on UI/UX ugliness heuristics, and outputs a ranked CSV report with saved screenshots.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Usage

### Auto-discover websites via Google search (uses built-in industry keywords)

```bash
python scraper.py
```

### Provide specific URLs to analyze

```bash
python scraper.py --urls https://example.co.jp https://another.co.jp
```

### Load URLs from a file (one URL per line)

```bash
python scraper.py --url-file urls.txt
```

### Customize search

```bash
# Search specific industries
python scraper.py --industries "建設会社" "水道工事" "印刷会社"

# More results per query
python scraper.py --max-per-query 20

# Longer delay between searches (to avoid rate limiting)
python scraper.py --search-delay 6

# Custom output directory
python scraper.py --output my_results

# Skip screenshots (heuristic analysis only)
python scraper.py --no-screenshots
```

## Output

- `output/report.csv` — Ranked list with ugliness scores, flags, and screenshot paths
- `output/screenshots/` — Full-page PNG screenshots of each site

## Ugliness Heuristics (20 checks)

| Check | Weight | What it detects |
|-------|--------|-----------------|
| Table layout | 15 | `<table>` used for page structure |
| Flash content | 15 | `.swf` embeds |
| Frames | 15 | `<frame>` / `<frameset>` |
| No viewport | 12 | Not mobile-friendly |
| Marquee/blink | 12 | Scrolling/blinking text |
| Inline styles | 10 | 20+ elements with `style=` |
| Deprecated tags | 10 | `<font>`, `<center>`, `<blink>`, etc. |
| Nested tables | 10 | Tables inside tables |
| Fixed width | 8 | Hardcoded pixel widths |
| Font tags | 8 | `<font>` for styling |
| Clashing colors | 8 | Bright red/lime/magenta/cyan in CSS |
| Spacer GIFs | 8 | 1x1 transparent images for spacing |
| Old doctype | 7 | XHTML / HTML 4 / Transitional |
| Animated GIFs | 7 | Many `.gif` images |
| Too many fonts | 6 | 6+ different font families |
| Center tags | 6 | `<center>` for alignment |
| No CSS framework | 5 | No Bootstrap/Tailwind/etc. |
| Excessive images | 5 | 50+ images on one page |
| No HTTPS | 5 | HTTP only |
| No favicon | 3 | Missing favicon |
