"""
Gentle calibrator: only nudges coordinates that are clearly off-region.

For each REGION_COORDINATES entry:
  - If the point is already on a coloured (non-white, non-grey) pixel,
    it is left alone — even if it sits on an unusual hue.
  - Otherwise, snap to the *nearest* coloured pixel within MAX_SNAP_DISTANCE.
    The snap moves only the minimum amount needed to land inside a region.

This NEVER collapses two regions to a shared anchor; each entry stays as
close as possible to its original coordinate.

Usage (from repo root):
    docker run --rm \\
      -v "$(pwd)/output:/app/output" \\
      -v "$(pwd)/fire_risk_analyzer:/app/fire_risk_analyzer:rw" \\
      cp-fire-danger-map python -m fire_risk_analyzer.calibrate
"""

import json
from pathlib import Path

import cv2
import numpy as np

from .config import LOCAL_IMAGE_NAME, OUTPUT_DIR

PACKAGE_DIR  = Path(__file__).resolve().parent
COORDS_FILE  = PACKAGE_DIR / "region_coordinates.json"

# Maximum nudge distance. Larger than this and we leave the point alone
# (so we do not silently jump to a neighbouring prefecture).
MAX_SNAP_DISTANCE = 30


def _coloured_mask(img: np.ndarray) -> np.ndarray:
    """
    Boolean mask of pixels that look like a region fill colour
    (any of green / blue / yellow / orange / red — i.e. NOT white sea,
    NOT grey neighbouring countries, NOT black borders or labels).
    """
    b, g, r = (img[:, :, 0].astype(int),
               img[:, :, 1].astype(int),
               img[:, :, 2].astype(int))

    not_white = ~((r >= 235) & (g >= 235) & (b >= 235))
    not_dark  = (r + g + b) > 180  # excludes near-black border lines / labels
    chroma    = np.maximum.reduce([r, g, b]) - np.minimum.reduce([r, g, b])
    chromatic = chroma >= 15  # excludes greys (neighbouring-country fill)

    return (not_white & not_dark & chromatic).astype(np.uint8)


def main() -> None:
    img_path = Path(OUTPUT_DIR) / LOCAL_IMAGE_NAME
    img = cv2.imread(str(img_path))
    if img is None:
        raise SystemExit(f"Cannot read {img_path}. Run the analyzer first.")

    h, w = img.shape[:2]
    print(f"[calibrate] Image: {w} x {h}")

    mask = _coloured_mask(img)

    # Distance transform on inverse mask: for every non-coloured pixel,
    # how far to the nearest coloured pixel, and which one it is.
    inv = 1 - mask
    dist, labels = cv2.distanceTransformWithLabels(
        inv, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )

    # Build label -> a coloured pixel coord (for snapping target).
    label_to_xy: dict[int, tuple[int, int]] = {}
    ys_c, xs_c = np.where(mask == 1)
    for y, x in zip(ys_c, xs_c):
        lbl = int(labels[y, x])
        if lbl not in label_to_xy:
            label_to_xy[lbl] = (int(x), int(y))

    with COORDS_FILE.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    coords = data["REGION_COORDINATES"]
    on_region = nudged = skipped = 0

    for name, pt in coords.items():
        x, y = pt["x"], pt["y"]
        xc = min(max(x, 0), w - 1)
        yc = min(max(y, 0), h - 1)

        if mask[yc, xc] == 1:
            on_region += 1
            continue

        d = float(dist[yc, xc])
        if d > MAX_SNAP_DISTANCE:
            print(
                f"  {name:<22} ({x:4d},{y:4d}) — nearest region "
                f"{d:5.1f}px away (> {MAX_SNAP_DISTANCE}); LEFT ALONE"
            )
            skipped += 1
            continue

        lbl = int(labels[yc, xc])
        target = label_to_xy.get(lbl)
        if target is None:
            skipped += 1
            continue

        new_x, new_y = target
        print(
            f"  {name:<22} ({x:4d},{y:4d}) → ({new_x:4d},{new_y:4d})  d={d:4.1f}px"
        )
        pt["x"], pt["y"] = new_x, new_y
        nudged += 1

    with COORDS_FILE.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)

    print(
        f"\n[calibrate] on_region={on_region}  nudged={nudged}  "
        f"left_alone={skipped}"
    )
    print(f"[calibrate] Wrote {COORDS_FILE}")


if __name__ == "__main__":
    main()
