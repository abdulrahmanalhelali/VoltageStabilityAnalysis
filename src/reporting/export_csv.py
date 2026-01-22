import os
import csv

def ensure_dir(path):
    os.makedirs(path, exist_ok=True)

def write_dicts(path, rows):
    if not rows:
        return
    keys = sorted(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
