# Novel Text Extractor

General-purpose HTML-to-text extraction tool. Strips all markup, ads, nav, comments — outputs pure novel/article text.

## Files

| File | Description |
|------|-------------|
| `extract.py` | CLI tool — batch process HTML files from a directory |
| `index.html` | Web UI — paste HTML in browser, get clean text instantly |

## Usage

### Web UI (`index.html`)
Open in any browser. Zero setup. Paste HTML or drag-and-drop a file.

Optionally host: `python -m http.server` or upload to any static host (GitHub Pages, Netlify).

### CLI (`extract.py`)
```bash
python extract.py                    # process raw/ → clean/
python extract.py -f chapter.html    # single file
python extract.py -d ./pages         # custom directory
python extract.py -s ".content"      # custom CSS selector
python extract.py --debug            # verbose output
```

## How It Works

3 strategies, tried in order:

1. **Known selectors** — matches common content patterns (`.entry-content`, `article`, `main`, etc.)
2. **Readability scoring** — finds the element with highest paragraph density
3. **Brute force** — strips all tags, recovers paragraphs

## Requirements (CLI only)

- Python 3.10+
- `beautifulsoup4` (`pip install beautifulsoup4`)
