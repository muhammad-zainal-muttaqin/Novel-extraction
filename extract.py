#!/usr/bin/env python3
"""
Novel Text Extractor  v2.0
===========================
General-purpose HTML-to-text extraction. Works on any novel/article HTML source.
Auto-detects content area, strips all markup, outputs pure text.

Usage:
    python extract.py                          # process raw/ -> clean/
    python extract.py -f page.html             # single file
    python extract.py -d ./input_dir           # custom input dir
    python extract.py -s ".chapter-content"    # custom CSS selector
    python extract.py --debug                  # verbose output
"""

import os
import re
import sys
from html import unescape
from pathlib import Path
from collections import defaultdict

try:
    from bs4 import BeautifulSoup, Tag, NavigableString
except ImportError:
    print("ERROR: BeautifulSoup required. Install: pip install beautifulsoup4")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
RAW_DIR   = Path(__file__).resolve().parent / "raw"
CLEAN_DIR = Path(__file__).resolve().parent / "clean"

# Known content selectors (ordered by specificity)
KNOWN_SELECTORS = [
    # kdtnovels
    ".epcontent.entry-content",
    ".entry-content.epcontent",
    # WordPress / generic CMS
    ".entry-content",
    ".post-content",
    ".post-body",
    ".article-body",
    ".article-content",
    ".story-body",
    ".story-content",
    ".chapter-content",
    ".content-body",
    ".the-content",
    # IDs
    "#article-content",
    "#story-content",
    "#chapter-content",
    "#post-content",
    "#content-body",
    "#read-area",
    "#read-content",
    "#chapter",
    # Semantic tags
    "article",
    "[role=main]",
    "main",
    # Generic fallback selectors
    ".content",
    ".article",
    ".post",
    ".story",
    ".chapter",
    ".text",
    ".novel-text",
]

STRIP_SELECTORS = [
    # Navigation
    "nav", ".nav", ".navigation", ".navbar", ".menu", ".nav-menu",
    ".pagination", ".page-nav", ".chapter-nav", ".bottomnav",
    # Header/Footer
    "header", ".header", ".site-header", "footer", ".footer",
    ".site-footer", ".footermenu", ".footercopyright", ".copyright",
    # Sidebar
    "aside", ".sidebar", ".widget-area", ".widget",
    # Comments
    ".comments", ".comment", ".comment-list", "#comments",
    ".commentx", ".kdt-wrapper", ".kdt-comment",
    # Ads
    ".ad", ".ads", ".advertisement", ".ad-container",
    ".adsbygoogle", ".adsense",
    # Credit/scanlation boxes
    ".kdt-scan-credit-box", ".scan-credit", ".credit-box",
    ".translator-credit", ".translation-credit",
    # Related posts / recommendations
    ".related", ".recommended", ".suggestions",
    ".listupd", ".bs", ".bsx",
    # Social sharing
    ".social", ".share", ".social-share",
    # SEO / metadata
    ".breadcrumb", ".breadcrumbs", ".rank-math-breadcrumb",
    # VIP / paywall
    ".vip-toggle", ".vip-lock",
    # SEO / schema
    "script", "style", "noscript", "iframe",
    "canvas", "svg",
]

STRIP_IDS = [
    "sidebar", "footer", "header", "comments", "comment",
    "respond", "reply", "navigation", "nav",
]

# ---------------------------------------------------------------------------
# Content scoring (Readability-like algorithm)
# ---------------------------------------------------------------------------

def score_element(el: Tag) -> float:
    """
    Score a container element by how likely it contains the main content.
    Higher = more likely.
    """
    score = 0.0

    # Get all paragraph-like elements
    paragraphs = el.find_all(['p', 'div', 'section'], recursive=True)

    # Only count substantial paragraphs (>40 chars)
    text_paras = [p.get_text(strip=True) for p in paragraphs]
    substantial = [t for t in text_paras if len(t) > 40]

    if not substantial:
        return 0

    # Base score: number of substantial paragraphs
    score += len(substantial) * 10

    # Bonus for text density (low link density = good)
    total_text = len(' '.join(text_paras))
    total_links = el.find_all('a')
    link_text = sum(len(a.get_text(strip=True)) for a in total_links)
    if total_text > 0:
        link_density = link_text / total_text
        score *= (1 - link_density * 0.8)  # penalty for high link density

    # Bonus for comma count (proxy for natural language)
    comma_count = sum(t.count(',') + t.count('.') for t in substantial)
    score += min(comma_count, 50)

    # Penalty for very short elements
    if len(substantial) < 3:
        score *= 0.3

    # Penalty for elements far from center of document
    return score


def find_best_container(soup: BeautifulSoup) -> Tag | None:
    """Find the most likely content container using scoring."""
    candidates = []

    # Look at div/section/article elements with substantial content
    for el in soup.find_all(['div', 'section', 'article', 'main']):
        text = el.get_text(strip=True)
        if len(text) < 200:
            continue
        # Limit search to reasonably-sized containers
        if len(text) > 200000:  # too big (probably whole page)
            continue

        score = score_element(el)
        if score > 0:
            candidates.append((score, el))

    if not candidates:
        return None

    # Sort by score descending
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


# ---------------------------------------------------------------------------
# Selector-based lookup
# ---------------------------------------------------------------------------

def find_by_selector(soup: BeautifulSoup, selectors: list[str]) -> Tag | None:
    """Try each selector, return first match with substantial text."""
    for sel in selectors:
        # Handle ID selectors
        if sel.startswith('#'):
            el = soup.find(id=sel[1:])
            if el and len(el.get_text(strip=True)) > 200:
                return el
        # Handle attribute selectors like [role=main]
        elif sel.startswith('['):
            m = re.match(r'\[(\w+)=["\']?(\w+)["\']?\]', sel)
            if m:
                el = soup.find(attrs={m.group(1): m.group(2)})
                if el and len(el.get_text(strip=True)) > 200:
                    return el
        # Handle compound class selectors: .class1.class2
        elif sel.startswith('.'):
            classes = sel.lstrip('.').split('.')
            # Find element that has ALL specified classes
            for el in soup.find_all(True):
                el_classes = el.get('class', [])
                if all(c in el_classes for c in classes):
                    if len(el.get_text(strip=True)) > 200:
                        return el
        # Handle element.class selectors: div.entry-content, article
        else:
            parts = sel.split('.')
            tag = parts[0]
            classes = parts[1:] if len(parts) > 1 else []

            for el in soup.find_all(tag):
                if classes:
                    el_classes = el.get('class', [])
                    if not all(c in el_classes for c in classes):
                        continue
                if len(el.get_text(strip=True)) > 200:
                    return el

    return None


# ---------------------------------------------------------------------------
# Stripping unwanted elements
# ---------------------------------------------------------------------------

def strip_junk(soup: BeautifulSoup, debug: bool = False):
    """Remove known junk elements from soup."""
    # Strip by selectors
    for sel in STRIP_SELECTORS:
        if sel.startswith('#') and ' ' not in sel:
            el = soup.find(id=sel[1:])
            if el:
                if debug:
                    print(f"  [strip] #{sel[1:]}")
                el.decompose()
        elif sel.endswith('-') and sel.endswith(','):
            continue
        elif sel.startswith('.kdt-') or sel.startswith('#kdt-'):
            # Strip all elements with class/id matching prefix
            for el in soup.find_all(class_=lambda c: c and sel[1:].rstrip('-') in str(c)):
                el.decompose()
            for el in soup.find_all(id=lambda i: i and sel[1:].rstrip('-') in str(i)):
                el.decompose()
        elif '.' in sel or '[' in sel:
            parts = sel.split('.')
            tag = parts[0]
            cls = '.'.join(parts[1:]) if len(parts) > 1 else None

            if not tag and cls:
                for el in soup.find_all(class_=lambda c: c and cls in str(c).split()):
                    el.decompose()
            elif tag and cls:
                for el in soup.find_all(tag, class_=lambda c: c and cls in str(c).split()):
                    el.decompose()
            elif tag:
                for el in soup.find_all(tag):
                    el.decompose()

    # Strip by IDs
    for id_name in STRIP_IDS:
        el = soup.find(id=id_name)
        if el:
            el.decompose()


# ---------------------------------------------------------------------------
# Text extraction from cleaned container
# ---------------------------------------------------------------------------

def extract_element_text(el: Tag) -> str:
    """Extract clean text from a container element, preserving paragraph structure."""
    parts = []

    for child in el.children:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text and len(text) > 20:
                parts.append(text)
                parts.append('')
            continue

        if not isinstance(child, Tag):
            continue

        tag = child.name

        # Skip junk
        if tag in ('script', 'style', 'canvas', 'noscript', 'iframe', 'svg'):
            continue

        # Headers
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            text = child.get_text(separator=' ', strip=True)
            if text:
                parts.append(f"[{text}]")
                parts.append('')
            continue

        # Horizontal rule
        if tag == 'hr':
            parts.append('---')
            parts.append('')
            continue

        # Paragraphs (core)
        if tag == 'p':
            text = _inline_to_text(child)
            if text:
                parts.append(text)
                parts.append('')
            continue

        # Blockquotes
        if tag in ('blockquote', 'q'):
            text = _inline_to_text(child)
            if text:
                parts.append(f'"{text}"')
                parts.append('')
            continue

        # Lists
        if tag in ('ul', 'ol'):
            for li in child.find_all('li', recursive=False):
                text = _inline_to_text(li)
                if text:
                    parts.append(f"  - {text}")
            parts.append('')
            continue

        # Pre/code blocks
        if tag == 'pre':
            text = child.get_text()
            if text.strip():
                parts.append(text)
                parts.append('')
            continue

        # Tables (minimal handling)
        if tag == 'table':
            text = child.get_text(separator=' | ', strip=True)
            if text and len(text) > 20:
                parts.append(text)
                parts.append('')
            continue

        # Div / section / article / span — recurse
        if tag in ('div', 'section', 'article', 'span', 'center'):
            text = child.get_text(separator=' ', strip=True)
            if text and len(text) > 30:
                parts.append(text)
                parts.append('')
            continue

        # Anything else with substantial text
        text = child.get_text(separator=' ', strip=True)
        if text and len(text) > 50:
            parts.append(text)
            parts.append('')

    result = '\n'.join(parts)

    # Cleanup
    result = re.sub(r'\n{3,}', '\n\n', result)
    result = re.sub(r'[ \t]+', ' ', result)
    result = unescape(result)

    return result.strip()


def _inline_to_text(el: Tag) -> str:
    """Extract text from a tag, converting inline formatting to readable text."""
    parts = []
    for child in el.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            tag = child.name
            inner = child.get_text(separator=' ', strip=True)
            if not inner:
                continue
            if tag in ('strong', 'b'):
                parts.append(inner)
            elif tag in ('em', 'i'):
                parts.append(inner)
            elif tag in ('br',):
                parts.append('\n')
            elif tag == 'a':
                parts.append(inner)
            elif tag in ('span', 'u', 's', 'del', 'ins', 'sub', 'sup', 'small', 'mark'):
                parts.append(inner)
            elif tag == 'img':
                alt = child.get('alt', '')
                if alt:
                    parts.append(f'[{alt}]')
            else:
                parts.append(inner)
    return ''.join(parts).strip()


# ---------------------------------------------------------------------------
# Last-resort fallback: brute-force text extraction
# ---------------------------------------------------------------------------

def brute_force_extract(html: str) -> str | None:
    """Strip all tags, try to recover paragraphs. Quality may vary."""
    # Remove script/style
    html = re.sub(r'<(script|style|noscript)[^>]*>.*?</\1>', '', html, flags=re.DOTALL | re.IGNORECASE)
    # Replace block tags with newlines
    html = re.sub(r'</?(?:p|div|h[1-6]|section|article|li|br|tr|blockquote|pre)[^>]*>', '\n', html, flags=re.IGNORECASE)
    # Strip remaining tags
    html = re.sub(r'<[^>]+>', '', html)
    # Decode entities
    html = unescape(html)

    lines = []
    for line in html.splitlines():
        line = line.strip()
        if line and len(line) > 3:
            lines.append(line)

    if len(lines) < 3:
        return None

    # Deduplicate consecutive identical lines
    result = []
    prev = None
    for line in lines:
        if line != prev:
            result.append(line)
        prev = line

    # Heuristic: if most lines are very short, it's probably not novel content
    short = sum(1 for l in result if len(l) < 20)
    if short > len(result) * 0.6:
        return None

    return '\n\n'.join(result)


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def extract_from_html(html: str, user_selector: str | None = None, debug: bool = False) -> str | None:
    """
    Main extraction pipeline.
    Returns clean text or None if extraction failed.
    """
    # Quick check: is there even text content?
    if len(html) < 100:
        return None

    soup = BeautifulSoup(html, 'html.parser')

    # Step 1: Remove all junk
    strip_junk(soup, debug)

    # Step 2: Find content container
    container = None

    if user_selector:
        # User-specified selector
        if debug:
            print(f"  Trying user selector: {user_selector}")
        parts = user_selector.split('.')
        tag = parts[0] if parts[0] else None
        classes = parts[1:] if len(parts) > 1 else []

        if tag and classes:
            container = soup.find(tag, class_=lambda c: c and all(cls in str(c).split() for cls in classes))
        elif tag:
            container = soup.find(tag)
        elif classes:
            container = soup.find(class_=lambda c: c and all(cls in str(c).split() for cls in classes))

    if not container:
        # Try known selectors
        if debug:
            print("  Trying known selectors...")
        container = find_by_selector(soup, KNOWN_SELECTORS)
        if container and debug:
            print(f"  Found via selector: {container.name}")

    if not container:
        # Try scoring algorithm
        if debug:
            print("  Trying Readability-style scoring...")
        container = find_best_container(soup)
        if container and debug:
            print(f"  Found via scoring: <{container.name}> "
                  f"(~{len(container.get_text(strip=True))} chars)")

    # Step 3: Extract text from container
    if container:
        text = extract_element_text(container)
        if text and len(text) > 100:
            return text

    # Step 4: Brute-force fallback
    if debug:
        print("  Trying brute-force fallback...")
    text = brute_force_extract(html)
    if text:
        return text

    return None


# ---------------------------------------------------------------------------
# File processing
# ---------------------------------------------------------------------------

def process_file(raw_path: Path, clean_path: Path, user_selector: str | None = None,
                 debug: bool = False) -> dict:
    """Process a single file through the extraction pipeline."""
    try:
        html = raw_path.read_text(encoding='utf-8', errors='replace')
    except Exception as e:
        return {"status": "ERROR", "reason": f"Read failed: {e}"}

    original_size = len(html)

    text = extract_from_html(html, user_selector=user_selector, debug=debug)

    if not text or len(text) < 50:
        return {"status": "SKIP", "reason": "No content extracted"}

    # Write output
    clean_path.parent.mkdir(parents=True, exist_ok=True)
    clean_path.write_text(text + '\n', encoding='utf-8')

    reduction = int((1 - len(text) / original_size) * 100) if original_size > 0 else 0
    return {
        "status": "OK",
        "raw_bytes": original_size,
        "clean_bytes": len(text),
        "reduction_pct": reduction,
        "out_lines": text.count('\n') + 1,
    }


def find_input_files(path: Path) -> list[Path]:
    """Find HTML/text files in given path."""
    if path.is_file():
        return [path]

    exts = {'.html', '.htm', '.txt', '.xhtml', '.shtml'}
    files = []
    for f in sorted(path.iterdir()):
        if f.is_file() and (f.suffix.lower() in exts or not f.suffix):
            files.append(f)
    return files


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Extract clean novel/article text from HTML files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python extract.py                              # raw/ -> clean/
  python extract.py -f chapter.html              # single file
  python extract.py -d ./pages                   # custom directory
  python extract.py -s ".chapter-content"        # custom CSS selector
  python extract.py -s "article" --debug         # with debug output
  python extract.py -f chapter.html -o out.txt   # single file, named output
        """,
    )

    # Input
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-f", "--file", help="Process a single file")
    group.add_argument("-d", "--dir", help="Input directory (default: raw/)")
    parser.add_argument("-o", "--output", help="Output path (single file mode)")

    # Options
    parser.add_argument("-s", "--selector", help="CSS selector for content area")
    parser.add_argument("--debug", action="store_true", help="Verbose extraction debug")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")

    args = parser.parse_args()

    # Determine input/output
    if args.file:
        input_path = Path(args.file)
        if not input_path.exists():
            print(f"[ERROR] File not found: {input_path}")
            sys.exit(1)
        input_files = [input_path]
        custom_output = args.output is not None
    elif args.dir:
        input_path = Path(args.dir)
        if not input_path.is_dir():
            print(f"[ERROR] Directory not found: {input_path}")
            sys.exit(1)
        input_files = find_input_files(input_path)
        custom_output = False
    else:
        input_path = RAW_DIR
        input_files = find_input_files(RAW_DIR)
        custom_output = False

    if not input_files:
        print(f"[ERROR] No files found in {input_path}")
        sys.exit(1)

    print("=" * 50)
    print("  Novel Text Extractor  v2.0  (general purpose)")
    print("=" * 50)
    print()

    if args.selector:
        print(f"  Selector: {args.selector}")
    if args.debug:
        print(f"  Debug mode: ON")
    print()

    total_raw = 0
    total_clean = 0
    ok_count = 0
    skip_count = 0

    for fpath in input_files:
        if custom_output and len(input_files) == 1:
            clean_path = Path(args.output)
        else:
            clean_dir = CLEAN_DIR if not args.dir else (Path(args.dir).parent / "clean")
            if args.dir:
                clean_dir = Path(args.dir).parent / "clean"
            clean_path = clean_dir / fpath.name

        result = process_file(fpath, clean_path, user_selector=args.selector,
                              debug=args.debug)

        name = fpath.stem[:20] + fpath.suffix

        if result["status"] == "OK":
            total_raw += result["raw_bytes"]
            total_clean += result["clean_bytes"]
            ok_count += 1

            bar_len = 20
            pct = result["reduction_pct"]
            filled = int(pct / 100 * bar_len)
            bar = '#' * filled + '-' * (bar_len - filled)

            print(f"  [OK] {name:<25} {result['raw_bytes']:>8,} -> {result['clean_bytes']:>8,}  [{bar}] {pct:>2d}%")
        else:
            skip_count += 1
            reason = result.get("reason", "?")
            print(f"  [--] {name:<25} {reason}")

    print()
    print(f"  Summary: {ok_count} OK, {skip_count} SKIP")

    if ok_count:
        overall_pct = int((1 - total_clean / total_raw) * 100)
        print(f"  Total:   {total_raw:>10,} -> {total_clean:>10,}  ({overall_pct}% reduction)")
        print(f"  Output:  {CLEAN_DIR.resolve()}")
    print()

    # Preview first result
    if ok_count and not custom_output:
        first_clean = CLEAN_DIR / input_files[0].name
        if not first_clean.exists() and ok_count > 0:
            # Find any clean file
            for f in CLEAN_DIR.iterdir():
                first_clean = f
                break

        if first_clean and first_clean.exists():
            preview = first_clean.read_text(encoding='utf-8').splitlines()[:10]
            print(f"  Preview ({first_clean.name}):")
            print("  " + "-" * 46)
            for line in preview:
                if line:
                    cleaned = line.encode('ascii', errors='replace').decode('ascii')
                    print(f"    {cleaned[:100]}")
                else:
                    print()
            print("  " + "-" * 46)
            print()


if __name__ == "__main__":
    main()
