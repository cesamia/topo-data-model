"""One-off import of temp/Copy of FeatureMapping_withDataLoadingNotes - Leyte Data Loading.csv
into db/schemas.db as the authoritative source for the legacy.html mapping table.

Re-run whenever that CSV is updated, then `python build.py`.
"""
import csv
import sqlite3
from pathlib import Path

DB = "db/schemas.db"
CSV_PATH = Path("temp/Copy of FeatureMapping_withDataLoadingNotes - Leyte Data Loading.csv")

# The sheet records one shared subtype name per row, but a few legacy sources used a
# different (and in hindsight incorrect) subtype label at 10k than the HDM/50k name.
# (fcode, fcsubtype) -> actual 10k subtype label to display instead. Use "" (not None)
# for cases where the 10k source genuinely has no subtype breakdown at all — None means
# "no override, fall back to the HDM/50k subtype name", which is wrong for those.
SUBTYPE_10K_OVERRIDES = {
    ("GB055", "RunwayArea"): "AirportAirfieldArea",
    ("ZD040", "NamedLocationPoint (previously GroundSurfaceElementPoint)"): "",
}

# The CSV's FCSUBTYPE column sometimes still carries the pre-HDM working name instead
# of the subtype's current name in the HDM XML — this breaks the real-subtype match in
# build.py (is_real_xml_subtype), which silently drops the row from legacy.html.
# (fcode, raw CSV fcsubtype) -> corrected name matching the current HDM XML.
FCSUBTYPE_RENAMES = {
    ("BD060", "SeaweedPlantation"): "SeaweedArea",
}


def clean(value: str | None) -> str | None:
    v = (value or "").strip()
    if v.lower() in ("", "<none>", "no equivalent", "<no equivalent>"):
        return None
    return v


def main():
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"{CSV_PATH} not found")

    conn = sqlite3.connect(DB)
    conn.execute("DROP TABLE IF EXISTS legacy_mapping")
    conn.execute("""
        CREATE TABLE legacy_mapping (
            id             INTEGER PRIMARY KEY,
            fcode          TEXT,
            fcsubtype      TEXT,
            fcsubtype_10k  TEXT,
            fc_10k         TEXT,
            fc_50k         TEXT,
            fc_hdm         TEXT,
            hdm_action     TEXT,
            notes          TEXT,
            sort_order     INTEGER
        )
    """)

    inserted = 0
    with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            fcode = clean(row.get("FCODE"))
            fcsubtype = clean(row.get("FCSUBTYPE"))
            fcsubtype = FCSUBTYPE_RENAMES.get((fcode, fcsubtype), fcsubtype)
            conn.execute(
                "INSERT INTO legacy_mapping"
                "(fcode, fcsubtype, fcsubtype_10k, fc_10k, fc_50k, fc_hdm, hdm_action, notes, sort_order)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    fcode,
                    fcsubtype,
                    SUBTYPE_10K_OVERRIDES.get((fcode, fcsubtype)),
                    clean(row.get("10K FEATURE CLASS")),
                    clean(row.get("50K FEATURE CLASS")),
                    clean(row.get("HDM/HGDB FEATURE CLASS")),
                    clean(row.get("HDM/HGDB ACTION")),
                    clean(row.get("Manual Data Loading Notes")),
                    i,
                ),
            )
            inserted += 1

    conn.commit()
    conn.close()
    print(f"  {inserted} legacy mapping rows imported")
    print("Done. Run: python build.py")


if __name__ == "__main__":
    main()
