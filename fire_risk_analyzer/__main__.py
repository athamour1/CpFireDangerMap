"""
Entry point: python -m fire_risk_analyzer

Orchestrates scraping → analysis → JSON output.
"""

import json
import os
from datetime import date

from .analyzer import analyze_map
from .config import (
    LOCAL_IMAGE_NAME,
    OUTPUT_DIR,
    OUTPUT_JSON_NAME,
    RISK_COLORS,
)
from .scraper import fetch_map_image


def save_results(region_risks: dict[str, int | None], output_path: str) -> None:
    """Write risk levels to a structured JSON file."""
    payload = {
        "date":    date.today().isoformat(),
        "regions": region_risks,
    }
    try:
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print(f"\n[INFO] Results saved to '{output_path}'.")
    except OSError as exc:
        print(f"[ERROR] Could not write JSON: {exc}")


def main() -> None:
    print("=" * 58)
    print("  Greek Daily Fire Risk Map Analyzer")
    print("=" * 58)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    image_path = os.path.join(OUTPUT_DIR, LOCAL_IMAGE_NAME)
    json_path  = os.path.join(OUTPUT_DIR, OUTPUT_JSON_NAME)

    # --- Step 1: Download today's map ---
    if not fetch_map_image(image_path):
        print(
            "\n[ERROR] Map retrieval failed. Check your internet connection\n"
            "or download the image manually and place it at:\n"
            f"  {image_path}"
        )
        return

    # --- Step 2: Analyse pixel colours ---
    print()
    try:
        region_risks = analyze_map(image_path)
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}")
        return

    # --- Step 3: Persist results ---
    save_results(region_risks, json_path)

    # --- Step 4: Human-readable summary ---
    print("\nSummary")
    print("-" * 42)
    for region, level in region_risks.items():
        if level is not None:
            label = RISK_COLORS[level]["name"]
            bar   = "█" * level
        else:
            label = "Unknown"
            bar   = "?"
        print(f"  {region:<22}  Level {level or '?'}  {bar:<5}  {label}")
    print()


if __name__ == "__main__":
    main()
