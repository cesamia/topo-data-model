"""One-off import of temp/Copy of FeatureMapping_withDataLoadingNotes - Leyte Data Loading.csv
into db/topo.db as the authoritative source for the legacy.html mapping table.

Re-run whenever that CSV is updated, then `python build.py`.
"""
import csv
import sqlite3
from pathlib import Path

DB = "db/topo.db"
CSV_PATH = Path("temp/Copy of FeatureMapping_withDataLoadingNotes - Leyte Data Loading.csv")

# Known mismatches between this CSV and the current HDM XML are kept in the
# legacy_subtype_overrides DB table (not here) so fixing the next one is "add a row",
# not "edit this script". See CLAUDE.md for the table's columns and how to use it.


def clean(value: str | None) -> str | None:
    v = (value or "").strip()
    if v.lower() in ("", "<none>", "no equivalent", "<no equivalent>"):
        return None
    return v


def main():
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"{CSV_PATH} not found")

    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA foreign_keys=ON")
    overrides = {
        (r[0], r[1]): (r[2], r[3])
        for r in conn.execute(
            "SELECT fcode, csv_fcsubtype, corrected_fcsubtype, subtype_10k_label"
            " FROM legacy_subtype_overrides"
        ).fetchall()
    }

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
            corrected_fcsubtype, subtype_10k_label = overrides.get((fcode, fcsubtype), (None, None))
            if corrected_fcsubtype is not None:
                fcsubtype = corrected_fcsubtype
            conn.execute(
                "INSERT INTO legacy_mapping"
                "(fcode, fcsubtype, fcsubtype_10k, fc_10k, fc_50k, fc_hdm, hdm_action, notes, sort_order)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    fcode,
                    fcsubtype,
                    subtype_10k_label,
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
