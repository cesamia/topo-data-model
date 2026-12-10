#!/usr/bin/env python3
"""One-off migration: reorganize db/topo.db into per-card tables keyed to feature_classes.

    feature_classes                 hub (canonical_name, kind)
      fc_subtypes                   subtype list for an FC
        fc_definitions              Definitions card        (per subtype x scale)
        fc_extraction_guides        Extraction Guide card   (per subtype x scale)
        fc_remarks                  Additional Remarks card (per subtype)
      fc_field_remarks              Fields card remarks
      fc_domains / fc_domain_rows   Domain Comparison card
      fc_changelog                  Changelog card
      fc_membership                 Lineage (10k/50k source names)

Also: drops fc_aliases (unused), moves extraction_rules rows that never had a
subtype_id into archived_extraction_rules (they were never displayed), and
turns on foreign keys + indexes. legacy_mapping / legacy_subtype_overrides are
page-level import data for legacy.html and are left alone.

Run once from the repo root: python migrate_card_tables.py
"""
import shutil
import sqlite3
import sys
from pathlib import Path
from xml.etree import ElementTree

DB = "db/topo.db"
HDM_XML = Path("references/HDM_9.2.xml")

SCHEMA = """
CREATE TABLE feature_classes_new (
    id             INTEGER PRIMARY KEY,
    canonical_name TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL DEFAULT 'legacy' CHECK (kind IN ('hdm','legacy'))
);

CREATE TABLE fc_subtypes (
    id           INTEGER PRIMARY KEY,
    fc_id        INTEGER NOT NULL REFERENCES feature_classes(id) ON DELETE CASCADE,
    fcode        TEXT,
    subtype_name TEXT NOT NULL,
    tms_action   TEXT,
    sort_order   INTEGER,
    UNIQUE (id, fc_id)
);
CREATE INDEX idx_fc_subtypes_fc ON fc_subtypes(fc_id);

CREATE TABLE fc_definitions (
    id                 INTEGER PRIMARY KEY,
    fc_id              INTEGER NOT NULL,
    subtype_id         INTEGER NOT NULL,
    scale              TEXT NOT NULL CHECK (scale IN ('10k','50k')),
    source_fc          TEXT,
    source_subtype     TEXT,
    definition         TEXT,
    capture_conditions TEXT,
    UNIQUE (subtype_id, scale),
    FOREIGN KEY (subtype_id, fc_id) REFERENCES fc_subtypes(id, fc_id) ON DELETE CASCADE
);
CREATE INDEX idx_fc_definitions_fc ON fc_definitions(fc_id);

CREATE TABLE fc_extraction_guides (
    id               INTEGER PRIMARY KEY,
    fc_id            INTEGER NOT NULL,
    subtype_id       INTEGER NOT NULL,
    scale            TEXT NOT NULL CHECK (scale IN ('10k','50k')),
    extraction_guide TEXT,
    page_ref         TEXT,
    UNIQUE (subtype_id, scale),
    FOREIGN KEY (subtype_id, fc_id) REFERENCES fc_subtypes(id, fc_id) ON DELETE CASCADE
);
CREATE INDEX idx_fc_extraction_guides_fc ON fc_extraction_guides(fc_id);

CREATE TABLE fc_remarks (
    id         INTEGER PRIMARY KEY,
    fc_id      INTEGER NOT NULL,
    subtype_id INTEGER NOT NULL UNIQUE,
    remarks    TEXT NOT NULL,
    FOREIGN KEY (subtype_id, fc_id) REFERENCES fc_subtypes(id, fc_id) ON DELETE CASCADE
);
CREATE INDEX idx_fc_remarks_fc ON fc_remarks(fc_id);

CREATE TABLE fc_field_remarks (
    id         INTEGER PRIMARY KEY,
    fc_id      INTEGER NOT NULL REFERENCES feature_classes(id) ON DELETE CASCADE,
    field_name TEXT NOT NULL,
    remarks    TEXT,
    UNIQUE (fc_id, field_name)
);

CREATE TABLE fc_domains (
    id          INTEGER PRIMARY KEY,
    fc_id       INTEGER NOT NULL REFERENCES feature_classes(id) ON DELETE CASCADE,
    field_name  TEXT,
    field_alias TEXT,
    sort_order  INTEGER
);
CREATE INDEX idx_fc_domains_fc ON fc_domains(fc_id);

CREATE TABLE fc_domain_rows (
    id          INTEGER PRIMARY KEY,
    domain_id   INTEGER NOT NULL REFERENCES fc_domains(id) ON DELETE CASCADE,
    cd_code     TEXT, cd_name TEXT,
    pd_code     TEXT, pd_name TEXT,
    harm_code   TEXT, harm_name TEXT,
    harm_status TEXT,
    remarks     TEXT,
    sort_order  INTEGER
);
CREATE INDEX idx_fc_domain_rows_domain ON fc_domain_rows(domain_id);

CREATE TABLE fc_changelog (
    id          INTEGER PRIMARY KEY,
    fc_id       INTEGER NOT NULL REFERENCES feature_classes(id) ON DELETE CASCADE,
    change_text TEXT,
    source      TEXT,
    change_date TEXT,
    version     TEXT,
    change_type TEXT,
    sort_order  INTEGER
);
CREATE INDEX idx_fc_changelog_fc ON fc_changelog(fc_id);

CREATE TABLE fc_membership_new (
    id           INTEGER PRIMARY KEY,
    fc_id        INTEGER NOT NULL REFERENCES feature_classes(id) ON DELETE CASCADE,
    scale        TEXT NOT NULL CHECK (scale IN ('10k','50k')),
    display_name TEXT NOT NULL
);
CREATE INDEX idx_fc_membership_fc ON fc_membership_new(fc_id);

-- extraction_rules rows that were never linked to a subtype (never rendered).
CREATE TABLE archived_extraction_rules (
    id INTEGER PRIMARY KEY, scale TEXT, fcode TEXT, source_fc TEXT, source_subtype TEXT,
    definition TEXT, capture_conditions TEXT, extraction_guide TEXT, page_ref TEXT
);
"""


def main():
    if not HDM_XML.exists():
        sys.exit(f"{HDM_XML} not found (needed to set feature_classes.kind)")
    hdm = ElementTree.parse(HDM_XML).getroot().find("WorkspaceDefinition")
    hdm_names = {
        e.findtext("Name") for e in hdm.iter("DataElement") if e.find("ShapeType") is not None
    }

    backup = Path(DB).with_suffix(".db.bak")
    shutil.copy(DB, backup)
    print(f"Backup: {backup}")

    c = sqlite3.connect(DB)
    c.execute("PRAGMA foreign_keys=OFF")
    c.executescript(SCHEMA)

    # hub ----------------------------------------------------------------
    for i, name in c.execute("SELECT id, canonical_name FROM feature_classes").fetchall():
        c.execute(
            "INSERT INTO feature_classes_new(id, canonical_name, kind) VALUES(?,?,?)",
            (i, name, "hdm" if name in hdm_names else "legacy"),
        )

    # subtypes -----------------------------------------------------------
    c.execute(
        "INSERT INTO fc_subtypes(id, fc_id, fcode, subtype_name, tms_action, sort_order)"
        " SELECT id, fc_id, fcode, subtype_name, tms_action, sort_order FROM subtypes"
    )
    c.execute(
        "INSERT INTO fc_remarks(fc_id, subtype_id, remarks)"
        " SELECT fc_id, id, remarks FROM subtypes"
        " WHERE remarks IS NOT NULL AND TRIM(remarks) NOT IN ('', 'nan')"
    )

    # extraction rules -> definitions + guides (one row each per linked rule) ----
    dupes = c.execute(
        "SELECT subtype_id, scale, COUNT(*) FROM extraction_rules"
        " WHERE subtype_id IS NOT NULL GROUP BY 1,2 HAVING COUNT(*)>1"
    ).fetchall()
    if dupes:
        c.close()
        sys.exit(f"Duplicate (subtype_id, scale) rules, resolve first: {dupes}")
    c.execute(
        "INSERT INTO fc_definitions(fc_id, subtype_id, scale, source_fc, source_subtype,"
        " definition, capture_conditions)"
        " SELECT s.fc_id, r.subtype_id, r.scale, r.source_fc, r.source_subtype,"
        " r.definition, r.capture_conditions"
        " FROM extraction_rules r JOIN subtypes s ON s.id = r.subtype_id"
    )
    c.execute(
        "INSERT INTO fc_extraction_guides(fc_id, subtype_id, scale, extraction_guide, page_ref)"
        " SELECT s.fc_id, r.subtype_id, r.scale, r.extraction_guide, r.page_ref"
        " FROM extraction_rules r JOIN subtypes s ON s.id = r.subtype_id"
    )
    c.execute(
        "INSERT INTO archived_extraction_rules(id, scale, fcode, source_fc, source_subtype,"
        " definition, capture_conditions, extraction_guide, page_ref)"
        " SELECT id, scale, fcode, source_fc, source_subtype, definition,"
        " capture_conditions, extraction_guide, page_ref"
        " FROM extraction_rules WHERE subtype_id IS NULL"
    )

    # straight copies ------------------------------------------------------
    c.execute(
        "INSERT INTO fc_field_remarks(fc_id, field_name, remarks)"
        " SELECT fc_id, field_name, remarks FROM field_remarks"
    )
    c.execute(
        "INSERT INTO fc_domains(id, fc_id, field_name, field_alias, sort_order)"
        " SELECT id, fc_id, field_name, field_alias, sort_order FROM domains"
    )
    c.execute(
        "INSERT INTO fc_domain_rows(id, domain_id, cd_code, cd_name, pd_code, pd_name,"
        " harm_code, harm_name, harm_status, remarks, sort_order)"
        " SELECT id, domain_id, cd_code, cd_name, pd_code, pd_name, harm_code, harm_name,"
        " harm_status, remarks, sort_order FROM domain_rows"
    )
    c.execute(
        "INSERT INTO fc_changelog(id, fc_id, change_text, source, change_date, version,"
        " change_type, sort_order)"
        " SELECT id, fc_id, change_text, source, change_date, version, change_type, sort_order"
        " FROM changelog"
    )
    c.execute(
        "INSERT INTO fc_membership_new(id, fc_id, scale, display_name)"
        " SELECT id, fc_id, scale, display_name FROM fc_membership"
    )

    # swap in the new tables, drop the old ----------------------------------
    for old in ("extraction_rules", "subtypes", "field_remarks", "domain_rows", "domains",
                "changelog", "fc_aliases", "fc_membership", "feature_classes"):
        c.execute(f"DROP TABLE {old}")
    c.execute("ALTER TABLE feature_classes_new RENAME TO feature_classes")
    c.execute("ALTER TABLE fc_membership_new RENAME TO fc_membership")
    c.commit()

    bad = c.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        print("FOREIGN KEY VIOLATIONS:", bad[:10])
        c.close()
        sys.exit(1)
    c.execute("VACUUM")
    for t in ("feature_classes", "fc_subtypes", "fc_definitions", "fc_extraction_guides",
              "fc_remarks", "fc_field_remarks", "fc_domains", "fc_domain_rows",
              "fc_changelog", "fc_membership", "archived_extraction_rules",
              "legacy_mapping", "legacy_subtype_overrides"):
        print(f"  {t:28s} {c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}")
    c.close()
    print("Done. Run: python build.py")


if __name__ == "__main__":
    main()
