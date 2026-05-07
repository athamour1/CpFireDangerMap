"""
Central configuration: URLs, file paths, region coordinates, and colour palette.
All other modules import from here so calibration happens in one place.
"""

import json
from pathlib import Path

# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

BASE_URL        = "https://civilprotection.gov.gr"
MAP_PAGE_URL    = "https://civilprotection.gov.gr/xartis"
MAP_PAGE_URL_EN = "https://civilprotection.gov.gr/en/xartis"

REQUEST_TIMEOUT = 30  # seconds
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

# ---------------------------------------------------------------------------
# File paths  (relative to the working directory / Docker WORKDIR)
# ---------------------------------------------------------------------------

OUTPUT_DIR       = "output"
LOCAL_IMAGE_NAME = "daily_map.jpg"
OUTPUT_JSON_NAME = "fire_risk_forecast.json"

# ---------------------------------------------------------------------------
# Region Coordinates
# ---------------------------------------------------------------------------
#
# Coordinates live in `region_coordinates.json` next to this file so they can
# be edited / version-controlled without touching Python source.
#
# Each entry is { "x": column, "y": row } in pixels, with the origin (0, 0)
# at the top-left corner of the downloaded map image (same convention as
# MS Paint, GIMP, and OpenCV).
#
# HOW TO RECALIBRATE
# ------------------
#   1. Open output/daily_map.jpg in any image viewer that shows pixel
#      coordinates on hover (GIMP, MS Paint, online tools, etc.).
#   2. Hover over a region centre and read the (X, Y) values.
#   3. Update region_coordinates.json — no code changes required.
#
#   Or use this interactive helper (run from the repo root):
#
#       python3 -c "
#       import cv2
#       img = cv2.imread('output/daily_map.jpg')
#       cv2.imshow('Click to print coords', img)
#       cv2.setMouseCallback(
#           'Click to print coords',
#           lambda e,x,y,f,p: print(f'({x}, {y})') if e == 1 else None)
#       cv2.waitKey(0)"

_COORDS_FILE = Path(__file__).with_name("region_coordinates.json")


def _load_region_coordinates() -> dict[str, tuple[int, int]]:
    """Load region (x, y) pixel centres from the sibling JSON file."""
    with _COORDS_FILE.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    raw = data.get("REGION_COORDINATES", data)
    return {name: (int(pt["x"]), int(pt["y"])) for name, pt in raw.items()}


REGION_COORDINATES: dict[str, tuple[int, int]] = _load_region_coordinates()

# ---------------------------------------------------------------------------
# Risk Colour Palette
# ---------------------------------------------------------------------------
# Reference RGB values for each official danger category.
# These represent the "ideal" map colours before JPEG compression.
# Nearest-colour matching (Euclidean distance) tolerates minor deviations.

RISK_COLORS: dict[int, dict] = {
    1: {"name": "Low",       "rgb": (165, 255, 163)},  # Light green (ΧΑΜΗΛΗ)
    2: {"name": "Medium",    "rgb": (115, 178, 255)},  # Light blue   (ΜΕΣΗ)
    3: {"name": "High",      "rgb": (255, 255,   0)},  # Yellow       (ΥΨΗΛΗ)
    4: {"name": "Very High", "rgb": (255, 128,   0)},  # Orange       (ΠΟΛΥ ΥΨΗΛΗ)
    5: {"name": "Alert",     "rgb": (255,   0,   0)},  # Red          (ΣΥΝΑΓΕΡΜΟΥ)
}

# Pixels whose closest palette entry exceeds this Euclidean distance are
# reported as None ("Unknown") instead of a potentially wrong level.
# Full RGB diagonal ≈ 441; 110 absorbs JPEG artefacts on small islands
# (whose colours desaturate near borders) without over-matching.
COLOR_MATCH_THRESHOLD = 110
