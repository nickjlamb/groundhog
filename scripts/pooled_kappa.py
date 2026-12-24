"""Pooled Cohen's kappa across annotation batches, from the agreement workbooks' "All items" sheets.
Prints kappas and item counts only. Batch 3's workbook is looked for under GROUNDHOG_PRIVATE.

    GROUNDHOG_PRIVATE=~/groundhog-private python scripts/pooled_kappa.py
"""
import os, sys
from pathlib import Path
from openpyxl import load_workbook
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agreement import kappa  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
books = [ROOT / "annotation/batch1-agreement.xlsx", ROOT / "annotation/batch2-agreement.xlsx"]
priv = os.environ.get("GROUNDHOG_PRIVATE")
if priv:
    found = sorted(Path(priv).expanduser().rglob("batch3-agreement.xlsx"))
    books += found[:1]
    print("batch 3 workbook found" if found else "batch 3 workbook NOT found under GROUNDHOG_PRIVATE")

COLS = {"verdict": "Verdict (gold / KD)", "not available": "Not available (gold / KD)",
        "sources disagree": "Sources disagree (gold / KD)"}

def pairs(path, col):
    ws = load_workbook(path, read_only=True, data_only=True)["All items"]
    rows = list(ws.iter_rows(values_only=True))
    i = list(rows[0]).index(col)
    out = []
    for r in rows[1:]:
        v = r[i]
        if isinstance(v, str) and " / " in v:
            a, b = (x.strip().lower() for x in v.split(" / ", 1))
            if not a or not b or a in ("none", "either", "—") or b in ("none", "—"):
                continue          # as agreement.py: undefined, blank or "either" pairs are left out
            if col.startswith("Not available"):
                a, b = a != "no", b != "no"   # agreement.py compares not-available as yes/no
            out.append((a, b))
    return out

for name, col in COLS.items():
    per = [pairs(b, col) for b in books]
    allp = [p for ps in per for p in ps]
    k = kappa(allp)
    print(f"{name}: per batch n = {[len(p) for p in per]}, kappas = {[None if kappa(p) is None else round(kappa(p), 2) for p in per]}; "
          f"pooled n = {len(allp)}, agree = {sum(a == b for a, b in allp)}, kappa = {None if k is None else round(k, 2)}")
