"""One-off import of temp/Copy of FeatureMapping_withDataLoadingNotes - Leyte Data Loading.csv
into db/schemas.db as the authoritative source for the legacy.html mapping table.

Re-run whenever that CSV is updated, then `python build.py`.
"""
import csv
import sqlite3
from pathlib import Path

DB = "db/schemas.db"
CSV_PATH = Path("temp/Copy of FeatureMapping_withDataLoadingNotes - Leyte Data Loading.csv")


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
            id          INTEGER PRIMARY KEY,
            fcode       TEXT,
            fcsubtype   TEXT,
            fc_10k      TEXT,
            fc_50k      TEXT,
            fc_hdm      TEXT,
            hdm_action  TEXT,
            notes       TEXT,
            sort_order  INTEGER
        )
    """)

    inserted = 0
    with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            conn.execute(
                "INSERT INTO legacy_mapping"
                "(fcode, fcsubtype, fc_10k, fc_50k, fc_hdm, hdm_action, notes, sort_order)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (
                    clean(row.get("FCODE")),
                    clean(row.get("FCSUBTYPE")),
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
