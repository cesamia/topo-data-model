#!/usr/bin/env python3
"""Check (and optionally fix) drift between the HDM XML and the fc_subtypes table.

The XML is the source of truth for which subtypes exist. fc_subtypes is what the
Definitions / Extraction Guide / Remarks cards hang off (via subtype_id), so when the
two disagree, content silently stops showing. This compares them per feature class:

  ok        (fcode, name) matches in both
  fcode     same name, different fcode            -> UPDATE fcode (keeps id, keeps links)
  renamed   same fcode, different name            -> UPDATE name  (keeps id, keeps links)
  new       in the XML, no fc_subtypes row        -> INSERT (no definition/guide yet)
  removed   fc_subtypes row, not in the XML       -> reported; only deleted with --prune,
                                                     because that also deletes its
                                                     definitions/guides/remarks/legacy sources

Usage (repo root):
    python sync_subtypes.py            report only; exit 1 if there is drift
    python sync_subtypes.py --fix      apply fcode/rename/new fixes (never deletes)
    python sync_subtypes.py --fix --prune   also delete removed subtypes (and their content)

build.py runs the report part automatically and prints a warning on drift.
"""
import sqlite3
import sys

DB = "db/topo.db"


def _key(fcode, name):
    return ((fcode or None), (name or "").strip().lower())


def diff_subtypes(conn, xml_subtypes_by_fc: dict) -> dict:
    """Compare XML subtypes with fc_subtypes. Returns lists of drift items; nothing is changed."""
    fc_ids = {r[1]: r[0] for r in conn.execute("SELECT id, canonical_name FROM feature_classes")}
    rows_by_fc: dict[int, list] = {}
    for r in conn.execute("SELECT id, fc_id, fcode, subtype_name FROM fc_subtypes"):
        rows_by_fc.setdefault(r[1], []).append({"id": r[0], "fcode": r[2], "name": r[3]})

    out = {"fcode": [], "renamed": [], "new": [], "removed": [], "missing_fc": []}
    for fc, xml_pairs in xml_subtypes_by_fc.items():
        fid = fc_ids.get(fc)
        if fid is None:
            out["missing_fc"].append(fc)
            for fcode, name in xml_pairs:
                out["new"].append({"fc": fc, "fc_id": None, "fcode": fcode, "name": name})
            continue
        db_rows = list(rows_by_fc.get(fid, []))
        xml_left = list(xml_pairs)

        # 1. exact matches
        for fcode, name in list(xml_left):
            hit = next((r for r in db_rows if _key(r["fcode"], r["name"]) == _key(fcode, name)), None)
            if hit:
                db_rows.remove(hit)
                xml_left.remove((fcode, name))

        # 2. same name, different fcode  /  same fcode, different name (only when unambiguous)
        for fcode, name in list(xml_left):
            same_name = [r for r in db_rows if _key(None, r["name"]) == _key(None, name)]
            if len(same_name) == 1:
                r = same_name[0]
                out["fcode"].append({"fc": fc, "id": r["id"], "name": r["name"],
                                     "old": r["fcode"], "new": fcode})
                db_rows.remove(r)
                xml_left.remove((fcode, name))
        for fcode, name in list(xml_left):
            if not fcode:
                continue
            same_code = [r for r in db_rows if r["fcode"] == fcode]
            if len(same_code) == 1:
                r = same_code[0]
                out["renamed"].append({"fc": fc, "id": r["id"], "fcode": fcode,
                                       "old": r["name"], "new": name})
                db_rows.remove(r)
                xml_left.remove((fcode, name))

        for fcode, name in xml_left:
            out["new"].append({"fc": fc, "fc_id": fid, "fcode": fcode, "name": name})
        for r in db_rows:
            out["removed"].append({"fc": fc, "id": r["id"], "fcode": r["fcode"], "name": r["name"]})
    return out


def _content_counts(conn, subtype_id) -> str:
    n = lambda t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE subtype_id=?", (subtype_id,)).fetchone()[0]
    return f"{n('fc_definitions')} definition, {n('fc_extraction_guides')} guide, {n('fc_remarks')} remark row(s)"


def has_drift(d: dict) -> bool:
    return any(d[k] for k in ("fcode", "renamed", "new", "removed", "missing_fc"))


def format_report(conn, d: dict) -> str:
    if not has_drift(d):
        return "fc_subtypes matches the XML: no drift."
    lines = []
    for fc in d["missing_fc"]:
        lines.append(f"  MISSING FC  {fc}: in the XML but not in feature_classes")
    for x in d["fcode"]:
        lines.append(f"  FCODE       {x['fc']}/{x['name']}: {x['old']} -> {x['new']}  (fixable)")
    for x in d["renamed"]:
        lines.append(f"  RENAMED     {x['fc']} [{x['fcode']}]: {x['old']} -> {x['new']}  (fixable)")
    for x in d["new"]:
        lines.append(f"  NEW         {x['fc']}/{x['name']} [{x['fcode']}]: no row yet (fixable; needs a definition/guide)")
    for x in d["removed"]:
        lines.append(f"  REMOVED     {x['fc']}/{x['name']} [{x['fcode']}]: not in the XML "
                     f"(has {_content_counts(conn, x['id'])}; --prune to delete)")
    return "\n".join(lines)


def apply_fixes(conn, d: dict, prune: bool = False) -> None:
    for fc in d["missing_fc"]:
        conn.execute("INSERT INTO feature_classes(canonical_name) VALUES(?)", (fc,))
    ids = {r[1]: r[0] for r in conn.execute("SELECT id, canonical_name FROM feature_classes")}
    for x in d["fcode"]:
        conn.execute("UPDATE fc_subtypes SET fcode=? WHERE id=?", (x["new"], x["id"]))
    for x in d["renamed"]:
        conn.execute("UPDATE fc_subtypes SET subtype_name=? WHERE id=?", (x["new"], x["id"]))
    for x in d["new"]:
        conn.execute("INSERT INTO fc_subtypes(fc_id, fcode, subtype_name) VALUES(?,?,?)",
                     (x["fc_id"] or ids[x["fc"]], x["fcode"], x["name"]))
    if prune:
        for x in d["removed"]:
            conn.execute("DELETE FROM fc_subtypes WHERE id=?", (x["id"],))  # cascades to card tables + legacy_sources
    conn.commit()


def main(argv):
    import build  # lazy: avoids a circular import, since build.py imports this module
    from xml.etree import ElementTree

    fix, prune = "--fix" in argv, "--prune" in argv
    root = ElementTree.parse(build.HDM_XML).getroot().find("WorkspaceDefinition")
    xml_subtypes = build.get_xml_subtypes(root)

    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA foreign_keys=ON")
    d = diff_subtypes(conn, xml_subtypes)
    print(f"Comparing {build.HDM_XML.name} with fc_subtypes")
    print(format_report(conn, d))
    if not has_drift(d):
        return 0
    if not fix:
        print("\nRun with --fix to apply the fixable items (never deletes).")
        return 1
    apply_fixes(conn, d, prune=prune)
    left = diff_subtypes(conn, xml_subtypes)
    print("\nApplied." + ("" if prune or not left["removed"] else
                          f" {len(left['removed'])} removed subtype(s) kept (use --prune to delete)."))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
