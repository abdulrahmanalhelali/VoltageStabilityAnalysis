"""
CSV export utilities for analysis results.

Functions for ensuring output directories exist and writing result dictionaries
to CSV files with stable field ordering.
"""

import csv
from pathlib import Path

def ensure_dir(folder: str) -> None:
    Path(folder).mkdir(parents=True, exist_ok=True)

def write_dicts(path: str, rows: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    if not rows:
        p.write_text("", encoding="utf-8")
        return

    # union of keys, stable order
    fieldnames = []
    seen = set()
    for r in rows:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                fieldnames.append(k)

    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})
