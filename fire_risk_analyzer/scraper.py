"""
Web scraping and image download.

Exported public API:
    fetch_map_image(save_path) -> bool
"""

import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .config import (
    BASE_URL,
    MAP_PAGE_URL,
    MAP_PAGE_URL_EN,
    REQUEST_HEADERS,
    REQUEST_TIMEOUT,
)


def fetch_map_image(save_path: str) -> bool:
    """
    Scrape the Civil Protection website and download today's fire risk map.

    Tries the Greek-language page first, then the English mirror.
    Returns True on success, False on any unrecoverable failure.
    """
    for page_url in (MAP_PAGE_URL, MAP_PAGE_URL_EN):
        image_url = _find_image_url(page_url)
        if image_url:
            return _download_image(image_url, save_path)

    print("[ERROR] Could not locate the map image URL on any known page.")
    return False


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _find_image_url(page_url: str) -> str | None:
    """
    Fetch a page and return the absolute URL of the fire risk map image,
    or None if no suitable image is found.

    Three strategies are tried in order so the scraper degrades gracefully
    as the site layout evolves:
      1. <img src="..."> tags whose URL matches fire-map keywords.
      2. <a href="..."> anchors pointing directly to a .jpg / .png.
      3. Regex scan of the raw HTML for any matching absolute image URL.
    """
    print(f"[INFO] Fetching page: {page_url}")
    try:
        resp = requests.get(page_url, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f"[WARN] Could not load {page_url}: {exc}")
        return None

    soup = BeautifulSoup(resp.text, "html.parser")

    # Strategy 1 — <img> tags
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if _looks_like_map(src):
            return urljoin(BASE_URL, src)

    # Strategy 2 — <a> href links to image files
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        if _looks_like_map(href):
            return urljoin(BASE_URL, href)

    # Strategy 3 — raw HTML regex (catches dynamically injected URLs)
    pattern = (
        r'https?://[^\s"\'<>]+'
        r'(?:'
            # filenames containing a fire/map keyword
            r'(?:xartis|fire|pyrkagi|kindy|danger|map)[^\s"\'<>]*'
            r'|'
            # OR Drupal-style upload path: /sites/default/files/YYYY-MM/<digits>
            r'/sites/default/files/\d{4}-\d{2}/\d{4,8}'
        r')'
        r'\.(?:jpg|jpeg|png)'
    )
    matches = re.findall(pattern, resp.text, re.IGNORECASE)
    if matches:
        return matches[0]

    print(f"[WARN] No map image found on {page_url}.")
    return None


def _looks_like_map(url: str) -> bool:
    """Return True if the URL plausibly points to the daily fire risk map."""
    lower = url.lower()
    has_ext = lower.endswith((".jpg", ".jpeg", ".png"))
    if not has_ext:
        return False

    keywords = ("xartis", "fire", "pyrkagi", "kindy", "danger", "map", "daily")
    if any(kw in lower for kw in keywords):
        return True

    # The Greek Civil Protection site uploads the daily map under
    #   /sites/default/files/YYYY-MM/<YYMMDD>.jpg
    # which contains none of the keywords above — match it explicitly.
    return bool(
        re.search(r"/sites/default/files/\d{4}-\d{2}/\d{4,8}\.(?:jpg|jpeg|png)$", lower)
    )


def _download_image(image_url: str, save_path: str) -> bool:
    """Stream-download image_url and write the bytes to save_path."""
    print(f"[INFO] Downloading: {image_url}")
    try:
        resp = requests.get(
            image_url,
            headers=REQUEST_HEADERS,
            timeout=REQUEST_TIMEOUT,
            stream=True,
        )
        resp.raise_for_status()

        with open(save_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=8_192):
                fh.write(chunk)

        import os
        size_kb = os.path.getsize(save_path) / 1_024
        print(f"[INFO] Saved to '{save_path}' ({size_kb:.1f} KB).")
        return True

    except requests.RequestException as exc:
        print(f"[ERROR] Download failed: {exc}")
    except OSError as exc:
        print(f"[ERROR] Could not write to disk: {exc}")
    return False


# ---------------------------------------------------------------------------
# Archive of past daily maps
# ---------------------------------------------------------------------------

ARCHIVE_PAGE_URL = "https://civilprotection.gov.gr/arxeio-imerision-xartwn"
_DATE_RE = re.compile(r"για\s+(\d{2})/(\d{2})/(\d{4})")
_JPG_RE  = re.compile(r"/sites/default/files/\d{4}-\d{2}/\d{4,8}\.jpg")


def list_archive(page: int = 0) -> list[dict]:
    """
    Return a list of {date, image_url} dicts for one page of the archive.

    Pages are 0-indexed (matches the site's `?page=` parameter); each page
    holds 16 maps. The site currently has ~345 pages of history.
    """
    url = ARCHIVE_PAGE_URL if page <= 0 else f"{ARCHIVE_PAGE_URL}?page={int(page)}"
    try:
        resp = requests.get(url, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f"[WARN] Archive fetch failed ({url}): {exc}")
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    items: list[dict] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not _JPG_RE.search(href):
            continue
        text = a.get_text(" ", strip=True)
        m = _DATE_RE.search(text)
        if not m:
            continue
        dd, mm, yyyy = m.groups()
        iso = f"{yyyy}-{mm}-{dd}"
        if iso in seen:
            continue
        seen.add(iso)
        items.append({"date": iso, "image_url": urljoin(BASE_URL, href)})
    return items


def total_archive_pages() -> int:
    """Best-effort: read the highest ?page=N value linked from page 0."""
    try:
        resp = requests.get(
            ARCHIVE_PAGE_URL, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT
        )
        resp.raise_for_status()
    except requests.RequestException:
        return 0
    nums = [int(m) for m in re.findall(r"page=(\d+)", resp.text)]
    return (max(nums) + 1) if nums else 1


def download_archived_map(image_url: str, save_path: str) -> bool:
    """Download a specific archived map URL to ``save_path``."""
    return _download_image(image_url, save_path)
