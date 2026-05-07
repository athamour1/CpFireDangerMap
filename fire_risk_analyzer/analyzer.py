"""
Pixel colour extraction and fire-risk-level mapping via OpenCV.

Exported public API:
    analyze_map(image_path) -> dict[str, int | None]
"""

import cv2
import numpy as np

from .config import (
    COLOR_MATCH_THRESHOLD,
    REGION_COORDINATES,
    RISK_COLORS,
)


# ---------------------------------------------------------------------------
# Colour extraction
# ---------------------------------------------------------------------------

def get_pixel_color(
    image: np.ndarray,
    x: int,
    y: int,
    sample_radius: int = 3,
    max_search_radius: int = 60,
) -> tuple[int, int, int]:
    """
    Return the median RGB colour in a (2*radius+1)² neighbourhood of (x, y),
    ignoring near-white pixels (sea, whitespace) and near-neutral greys
    (anti-aliased borders, neighbouring countries, label boxes).

    If no region-coloured pixels are found, the search radius expands
    progressively up to ``max_search_radius``. This makes the analysis
    tolerant to coordinates that are a few dozen pixels off the visual
    centre of a region.
    """
    h, w = image.shape[:2]

    # A pixel is "near-white" if R, G, B are all >= this threshold.
    WHITE_CUTOFF = 235
    # A pixel is "neutral grey/black" if max - min channel difference is small.
    # Real region colours (green/blue/yellow/orange/red) all have noticeable
    # chroma. 15 keeps slightly-desaturated greens at small island borders.
    CHROMA_CUTOFF = 15

    radius = sample_radius
    last_median: tuple[int, int, int] = (255, 255, 255)

    while radius <= max_search_radius:
        x1, x2 = max(0, x - radius), min(w, x + radius + 1)
        y1, y2 = max(0, y - radius), min(h, y + radius + 1)

        patch = image[y1:y2, x1:x2].reshape(-1, 3).astype(np.int16)  # BGR

        # Drop near-white pixels.
        not_white = ~np.all(patch >= WHITE_CUTOFF, axis=1)
        # Drop low-chroma pixels (greys, blacks, anti-aliased borders).
        chroma = patch.max(axis=1) - patch.min(axis=1)
        coloured = patch[not_white & (chroma >= CHROMA_CUTOFF)]

        if len(coloured) >= max(5, patch.shape[0] // 10):
            median_bgr = np.median(coloured, axis=0).astype(int)
            b, g, r = int(median_bgr[0]), int(median_bgr[1]), int(median_bgr[2])
            return r, g, b

        # Track overall median in case no chromatic pixels are ever found.
        median_bgr = np.median(patch, axis=0).astype(int)
        last_median = (
            int(median_bgr[2]),  # R
            int(median_bgr[1]),  # G
            int(median_bgr[0]),  # B
        )
        radius += sample_radius  # widen search

    return last_median


def rgb_to_hex(r: int, g: int, b: int) -> str:
    """Return a CSS-style hex colour string, e.g. '#FF8C00'."""
    return f"#{r:02X}{g:02X}{b:02X}"


# ---------------------------------------------------------------------------
# Risk-level mapping  (nearest colour, Euclidean distance)
# ---------------------------------------------------------------------------

def _rgb_distance(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    """Straight-line distance between two points in RGB colour space."""
    return float(np.sqrt(sum((a - b) ** 2 for a, b in zip(c1, c2))))


def _hue_classify(r: int, g: int, b: int) -> tuple[int | None, str]:
    """
    Fallback classifier based on colour *direction* rather than absolute
    distance. Tiny islands suffer heavy JPEG desaturation (e.g. RGB ≈
    100,120,100 instead of pure 165,255,163), making Euclidean matches
    unreliable. This routine accepts any pixel that is clearly biased
    toward a palette colour.

    Returns (None, "Unknown") if the colour does not fall convincingly
    into any category.
    """
    # Near-grey (no chroma) → Unknown
    if max(r, g, b) - min(r, g, b) < 12:
        return None, "Unknown"

    # Red dominant + low blue + low green → Alert (5)
    if r > max(g, b) + 30 and g < 130 and b < 130:
        return 5, "Alert"
    # Yellow: high R + high G + low B
    if r > 180 and g > 180 and b < 130:
        return 3, "High"
    # Orange: high R + mid G + low B
    if r > 180 and 90 < g < 200 and b < 120:
        return 4, "Very High"
    # Blue dominant
    if b > max(r, g) + 20:
        return 2, "Medium"
    # Green dominant (covers heavily-desaturated island greens)
    if g > r + 8 and g > b + 8:
        return 1, "Low"
    return None, "Unknown"


def color_to_risk_level(r: int, g: int, b: int) -> tuple[int | None, str]:
    """
    Map an RGB colour to the closest fire-risk category (1–5).

    Primary path: Euclidean distance to the palette. If the closest match
    is too far away (JPEG-desaturated tiny islands), fall back to a
    colour-direction classifier so we still recover the correct category.
    """
    best_level: int | None = None
    best_name  = "Unknown"
    best_dist  = float("inf")

    for level, info in RISK_COLORS.items():
        dist = _rgb_distance((r, g, b), info["rgb"])
        if dist < best_dist:
            best_dist  = dist
            best_level = level
            best_name  = info["name"]

    if best_dist <= COLOR_MATCH_THRESHOLD:
        return best_level, best_name

    # Fallback: hue-direction classifier.
    fallback_level, fallback_name = _hue_classify(r, g, b)
    if fallback_level is not None:
        return fallback_level, fallback_name

    print(
        f"[WARN] RGB({r},{g},{b}) — nearest palette entry is "
        f"Level {best_level} ({best_name}), distance {best_dist:.1f} "
        f"> threshold {COLOR_MATCH_THRESHOLD}, no hue match. Reporting as Unknown."
    )
    return None, "Unknown"


# ---------------------------------------------------------------------------
# Main analysis pipeline
# ---------------------------------------------------------------------------

def analyze_map(image_path: str) -> dict[str, int | None]:
    """
    Load the fire risk map and determine the danger level for every region
    defined in REGION_COORDINATES.

    Returns:
        { "RegionName": risk_level_int_or_None, ... }

    Raises:
        FileNotFoundError: if the image cannot be opened by OpenCV.
    """
    image = cv2.imread(image_path)
    if image is None:
        raise FileNotFoundError(
            f"cv2.imread() could not open '{image_path}'. "
            "Verify the file was downloaded successfully and is a valid image."
        )

    h, w = image.shape[:2]
    print(f"[INFO] Image loaded: {w} × {h} pixels.\n")
    print(f"  {'Region':<22}  {'Pixel RGB':<18}  {'Hex':<9}  Risk")
    print("  " + "-" * 60)

    results: dict[str, int | None] = {}

    for region, (x, y) in REGION_COORDINATES.items():
        if x >= w or y >= h:
            print(
                f"  {region:<22}  [SKIP] coordinate ({x},{y}) is outside "
                f"image bounds ({w}×{h})"
            )
            results[region] = None
            continue

        r, g, b       = get_pixel_color(image, x, y)
        level, name   = color_to_risk_level(r, g, b)
        hex_color     = rgb_to_hex(r, g, b)
        level_display = str(level) if level is not None else "?"

        print(
            f"  {region:<22}  RGB({r:3},{g:3},{b:3})   "
            f"{hex_color}   {level_display} ({name})"
        )
        results[region] = level

    return results
