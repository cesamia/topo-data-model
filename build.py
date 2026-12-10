#!/usr/bin/env python3
"""Build static site from db/topo.db → docs/"""
import json
import re
import shutil
import sqlite3
from pathlib import Path
from xml.etree import ElementTree
from jinja2 import Environment, FileSystemLoader

from sync_subtypes import diff_subtypes, format_report, has_drift

DB_FILE = "db/topo.db"


def find_hdm_xml() -> tuple[Path, str]:
    """Newest references/HDM_<version>.xml (e.g. HDM_9.3.xml) and its version string."""
    found = []
    for p in Path("references").glob("HDM_*.xml"):
        m = re.fullmatch(r"HDM_(\d+(?:\.\d+)*)\.xml", p.name)
        if m:
            found.append((tuple(int(x) for x in m.group(1).split(".")), m.group(1), p))
    if not found:
        raise FileNotFoundError("No references/HDM_<version>.xml found (e.g. HDM_9.3.xml)")
    _, version, path = max(found)
    return path, version


HDM_XML, HDM_VERSION = find_hdm_xml()
OUT_DIR = Path("docs")
STATIC_DIR = Path("static")


def get_sidebar_items(conn: sqlite3.Connection, hdm_names: set[str]) -> list[dict]:
    items = [
        {
            "canonical_name": name,
            "display_name": name,
            "scale": "hdm",
        }
        for name in sorted(hdm_names, key=str.casefold)
    ]
    for scale in ("10k", "50k"):
        rows = conn.execute(
            """
            SELECT fc.canonical_name, m.display_name
              FROM fc_membership m
              JOIN feature_classes fc ON fc.id = m.fc_id
             WHERE m.scale = ?
             ORDER BY m.display_name COLLATE NOCASE
            """,
            (scale,),
        ).fetchall()
        for r in rows:
            items.append(
                {
                    "canonical_name": r["canonical_name"],
                    "display_name":   r["display_name"],
                    "scale":          scale,
                }
            )
    return items


def get_extraction_rule(conn, scale, subtype_id):
    """One scale's Definitions + Extraction Guide rows for a subtype, merged into
    one dict. Keyed by subtype_id (not fcode/name text, which can collide when
    multiple HDM FCs share an fcode). None if the subtype has no rule at this scale."""
    if subtype_id is None:
        return None
    r = conn.execute(
        "SELECT d.definition, d.capture_conditions,"
        "       g.extraction_guide, g.page_ref"
        "  FROM fc_definitions d"
        "  LEFT JOIN fc_extraction_guides g"
        "         ON g.subtype_id = d.subtype_id AND g.scale = d.scale"
        " WHERE d.scale=? AND d.subtype_id=?",
        (scale, subtype_id),
    ).fetchone()
    return dict(r) if r else None


def get_xml_subtypes(hdm_root) -> dict[str, list[tuple[str, str]]]:
    """Authoritative (fcode, subtype_name) pairs per HDM FC, straight from the
    geodatabase schema export — not the subtypes DB table, which still carries
    historical/harmonization-era entries that never made it into (or were later
    dropped from) the actual HDM schema."""
    result: dict[str, list[tuple[str, str]]] = {}
    for element in hdm_root.iter("DataElement"):
        if element.find("ShapeType") is None:
            continue
        name = element.findtext("Name")
        pairs = []
        subtypes_el = element.find("Subtypes")
        if subtypes_el is not None:
            for st in subtypes_el.findall("Subtype"):
                subtype_name = st.findtext("SubtypeName")
                fcode = None
                field_infos = st.find("FieldInfos")
                if field_infos is not None:
                    for fi in field_infos.findall("SubtypeFieldInfo"):
                        if fi.findtext("FieldName") == "f_code":
                            fcode = fi.findtext("DefaultValue")
                pairs.append((fcode, subtype_name))
        result[name] = pairs
    return result


FIELD_TYPE_LABELS = {
    "esriFieldTypeOID": "OID",
    "esriFieldTypeGeometry": "Geometry",
    "esriFieldTypeInteger": "Integer",
    "esriFieldTypeSmallInteger": "Short",
    "esriFieldTypeDouble": "Double",
    "esriFieldTypeSingle": "Float",
    "esriFieldTypeString": "Text",
    "esriFieldTypeDate": "Date",
    "esriFieldTypeGlobalID": "GlobalID",
    "esriFieldTypeGUID": "GUID",
}
SKIP_FIELDS = {
    "OBJECTID", "SHAPE", "SHAPE_LENGTH", "SHAPE_AREA",
    "GLOBALID", "FCSUBTYPE", "F_CODE",
}


def get_xml_domains(hdm_root) -> dict[str, dict]:
    """All domain definitions (CodedValueDomain / RangeDomain) keyed by name,
    straight from the geodatabase schema export's top-level <Domains> block."""
    result: dict[str, dict] = {}
    domains_el = hdm_root.find("Domains")
    if domains_el is None:
        return result
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    for d in domains_el.findall("Domain"):
        dtype = d.get(xsi, "")
        name = d.findtext("DomainName")
        if "CodedValue" in dtype:
            values = [
                (cv.findtext("Code"), cv.findtext("Name"))
                for cv in d.findall("./CodedValues/CodedValue")
            ]
            result[name] = {"type": "coded", "options": values}
        elif "RangeDomain" in dtype:
            result[name] = {
                "type": "range",
                "min": d.findtext("MinValue"),
                "max": d.findtext("MaxValue"),
            }
    return result


def get_xml_fields(hdm_root, xml_domains: dict[str, dict]) -> dict[str, list[dict]]:
    """Per-FC field list (name, alias, type, domain) straight from the XML.
    Domain assignment lives on each subtype's FieldInfos (it's consistent
    across subtypes of the same FC — only the default value differs), so we
    take it from the first subtype that mentions the field; FCs with no
    subtypes fall back to a Domain element directly on the Field itself."""
    result: dict[str, list[dict]] = {}
    for element in hdm_root.iter("DataElement"):
        if element.find("ShapeType") is None:
            continue
        name = element.findtext("Name")

        domain_by_field: dict[str, str] = {}
        subtypes_el = element.find("Subtypes")
        if subtypes_el is not None:
            for st in subtypes_el.findall("Subtype"):
                field_infos = st.find("FieldInfos")
                if field_infos is None:
                    continue
                for fi in field_infos.findall("SubtypeFieldInfo"):
                    fname = fi.findtext("FieldName")
                    dname = fi.findtext("DomainName")
                    if dname and fname not in domain_by_field:
                        domain_by_field[fname] = dname

        fields = []
        field_array = element.find("Fields/FieldArray")
        if field_array is not None:
            for f in field_array.findall("Field"):
                fname = f.findtext("Name")
                if fname.upper() in SKIP_FIELDS:
                    continue
                dom_el = f.find("Domain")
                dname = domain_by_field.get(fname) or (
                    dom_el.findtext("DomainName") if dom_el is not None else None
                )
                fields.append({
                    "name": fname,
                    "alias": f.findtext("AliasName") or fname,
                    "type": FIELD_TYPE_LABELS.get(f.findtext("Type"), f.findtext("Type")),
                    "domain": xml_domains.get(dname) if dname else None,
                    "domain_name": dname,
                })
        result[name] = fields
    return result


def _subtype_matches(legacy_subtype, subtype_name) -> bool:
    """Same matching rule legacy.html uses: exact (case-insensitive) name, or the
    name with a trailing ' (annotation)' stripped."""
    raw = (legacy_subtype or "").strip().lower()
    if not raw:
        return False
    target = (subtype_name or "").strip().lower()
    return raw == target or re.sub(r"\s+\(.*?\)\s*$", "", raw) == target


def legacy_sources_for_subtype(legacy_rows: list[dict], subtype_name: str) -> list[dict]:
    """Legacy 10k/50k source labels for one HDM subtype, straight from legacy_mapping
    (the authoritative sheet). Mirrors how legacy.html renders each row; duplicates
    collapse so an FC mapped from several rows doesn't repeat a label."""
    out, seen = [], set()
    for r in legacy_rows:
        if not _subtype_matches(r.get("fcsubtype"), subtype_name):
            continue
        fc10 = r.get("fc_10k")
        sub10 = r["fcsubtype_10k"] if r.get("fcsubtype_10k") is not None else r.get("fcsubtype")
        label10 = None
        if fc10:
            label10 = fc10 if (not sub10 or fc10.startswith("(")) else f"{fc10}/{sub10}"
        fc50 = r.get("fc_50k")
        label50 = f"{fc50}/{r['fcsubtype']}" if fc50 and r.get("fcsubtype") else fc50
        key = (label10, label50)
        if key in seen:
            continue
        seen.add(key)
        out.append({"label_10k": label10, "label_50k": label50})
    return out


def get_fc_detail(conn: sqlite3.Connection, fc_row, xml_subtypes: list[tuple[str, str]], legacy_rows: list[dict], xml_fields: list[dict]) -> dict:
    fid = fc_row["id"]

    # Lineage from fc_membership
    sources_10k = [r[0] for r in conn.execute(
        "SELECT display_name FROM fc_membership WHERE fc_id=? AND scale='10k'", (fid,)
    ).fetchall()]
    sources_50k = [r[0] for r in conn.execute(
        "SELECT display_name FROM fc_membership WHERE fc_id=? AND scale='50k'", (fid,)
    ).fetchall()]

    # For FCs with no subtypes at all, fall back to legacy_mapping (same source
    # as legacy.html) since fc_membership doesn't always have a matching row.
    if not sources_10k:
        sources_10k = [r["fc_10k"] for r in legacy_rows if r.get("fc_10k") and not r.get("fcsubtype")]
    if not sources_50k:
        sources_50k = [r["fc_50k"] for r in legacy_rows if r.get("fc_50k") and not r.get("fcsubtype")]

    # The XML is authoritative for which subtypes exist; the DB subtypes table
    # only supplies supplementary annotations (remarks, extraction-rule linkage)
    # when a matching row happens to exist.
    subtypes = []
    for fcode, subtype_name in xml_subtypes:
        db_row = conn.execute(
            "SELECT s.id, r.remarks, s.tms_action FROM fc_subtypes s"
            " LEFT JOIN fc_remarks r ON r.subtype_id = s.id"
            " WHERE s.fc_id=? AND s.fcode IS ? AND LOWER(s.subtype_name)=LOWER(?)",
            (fid, fcode, subtype_name),
        ).fetchone()
        subtypes.append({
            "id": db_row["id"] if db_row else None,
            "fcode": fcode,
            "subtype_name": subtype_name,
            "remarks": db_row["remarks"] if db_row else None,
            "tms_action": db_row["tms_action"] if db_row else None,
        })

    for st in subtypes:
        st["legacy"] = legacy_sources_for_subtype(legacy_rows, st["subtype_name"])
        st["rule_10k"] = get_extraction_rule(conn, "10k", st["id"])
        st["rule_50k"] = get_extraction_rule(conn, "50k", st["id"])

    field_remarks = {
        r["field_name"].lower(): r["remarks"] for r in conn.execute(
            "SELECT field_name, remarks FROM fc_field_remarks WHERE fc_id=?", (fid,)
        ).fetchall()
    }
    fields = [dict(f, remarks=field_remarks.get(f["name"].lower())) for f in xml_fields]

    domains_raw = conn.execute(
        "SELECT id, field_name, field_alias FROM fc_domains WHERE fc_id=? ORDER BY sort_order", (fid,)
    ).fetchall()
    domains = []
    for dom in domains_raw:
        dr = [dict(r) for r in conn.execute(
            "SELECT cd_code, cd_name, pd_code, pd_name, harm_code, harm_name, harm_status, remarks"
            " FROM fc_domain_rows WHERE domain_id=? ORDER BY sort_order", (dom["id"],)
        ).fetchall()]
        domains.append({"field_name": dom["field_name"], "field_alias": dom["field_alias"], "rows": dr})

    return {
        "canonical_name": fc_row["canonical_name"],
        "sources_10k": sources_10k,
        "sources_50k": sources_50k,
        "subtypes": subtypes,
        "domains": domains,
        "fields": fields,
    }


# ── Nav data ──────────────────────────────────────────────────────────────────

def write_nav_data(sidebar_items: list[dict], out_dir: Path) -> None:
    legacy_10k_by_hdm: dict[str, list[str]] = {}
    for item in sidebar_items:
        if item["scale"] == "10k":
            legacy_10k_by_hdm.setdefault(item["canonical_name"], []).append(item["display_name"])

    items = []
    for item in sidebar_items:
        if item["scale"] != "hdm":
            continue
        legacy_10k = legacy_10k_by_hdm.get(item["canonical_name"], [])
        items.append({
            "name":      " ".join([item["display_name"], *legacy_10k]).lower(),
            "display":   item["display_name"],
            "canonical": item["canonical_name"],
            "legacy10k": legacy_10k,
        })
    js = "const NAV_DATA = " + json.dumps(items, ensure_ascii=False) + ";\n"
    (out_dir / "static" / "nav-data.js").write_text(js, encoding="utf-8")
    print("Built static/nav-data.js")


# ── Build ─────────────────────────────────────────────────────────────────────

def main():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")

    env = Environment(loader=FileSystemLoader("templates"), autoescape=True)
    env.globals["hdm_version"] = HDM_VERSION

    (OUT_DIR / "fc").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "static").mkdir(parents=True, exist_ok=True)

    definition = ElementTree.parse(HDM_XML).getroot().find("WorkspaceDefinition")
    hdm_names = {
        element.findtext("Name")
        for element in definition.iter("DataElement")
        if element.find("ShapeType") is not None
    }
    xml_subtypes_by_fc = get_xml_subtypes(definition)
    drift = diff_subtypes(conn, xml_subtypes_by_fc)
    if has_drift(drift):
        print("WARNING: fc_subtypes is out of sync with the XML (some definitions/guides may not show):")
        print(format_report(conn, drift))
        print("  -> run: python sync_subtypes.py --fix\n")
    xml_domains = get_xml_domains(definition)
    xml_fields_by_fc = get_xml_fields(definition, xml_domains)
    sidebar_items = get_sidebar_items(conn, hdm_names)
    write_nav_data(sidebar_items, OUT_DIR)

    def scale_count(scale):
        return conn.execute(
            "SELECT COUNT(*) FROM fc_membership WHERE scale=?", (scale,)
        ).fetchone()[0]

    counts = {
        "hdm": len(hdm_names),
        "src_10k": scale_count("10k"),
        "src_50k": scale_count("50k"),
    }

    # index.html
    tmpl = env.get_template("index.html")
    (OUT_DIR / "index.html").write_text(
        tmpl.render(counts=counts, active=None, static_prefix=""),
        encoding="utf-8",
    )
    print("Built index.html")

    def parse_hdm_targets(fc_hdm):
        """fc_hdm may be '-' (dropped from HDM), a single name, or several
        names with bracketed annotations (e.g. 'LandmrkA [Subtypes 4,5,8]').
        Only returns names that still exist in the current HDM schema."""
        if not fc_hdm or fc_hdm == "-":
            return []
        cleaned = re.sub(r"\[.*?\]", "", fc_hdm)
        return [t for t in cleaned.split() if t in hdm_names]

    xml_names_by_fc = {
        fc: {(name or "").strip().lower() for _, name in pairs}
        for fc, pairs in xml_subtypes_by_fc.items()
    }

    def is_real_xml_subtype(target, fcsubtype):
        """Keep legacy rows whose subtype name matches a subtype that actually
        exists in the HDM XML for the target FC — the mapping sheet carries
        some outdated/renamed/stub entries that never made it in. Rows with no
        subtype claimed at all (FC-level only mapping) always pass through.

        A trailing "(...)" is only an annotation to strip (e.g. "NamedLocationPoint
        (previously GroundSurfaceElementPoint)") when it's set off by a space —
        some real HDM subtype names have the parenthetical glued directly onto the
        name itself (e.g. "ContourLine(Land)"), so try the raw name first."""
        raw = (fcsubtype or "").strip().lower()
        if not raw:
            return True
        xml_names = xml_names_by_fc.get(target, set())
        if raw in xml_names:
            return True
        stripped = re.sub(r"\s+\(.*?\)\s*$", "", raw)
        return stripped in xml_names

    legacy_by_hdm: dict[str, list[dict]] = {}
    for r in conn.execute(
        "SELECT fcode, fcsubtype, fcsubtype_10k, fc_10k, fc_50k, fc_hdm, hdm_action, notes"
        " FROM legacy_mapping ORDER BY sort_order"
    ):
        row = dict(r)
        for target in parse_hdm_targets(row["fc_hdm"]):
            if is_real_xml_subtype(target, row["fcsubtype"]):
                legacy_by_hdm.setdefault(target, []).append(row)

    legacy_groups = [
        {"hdm_fc": name, "rows": legacy_by_hdm.get(name, [])}
        for name in sorted(hdm_names, key=str.casefold)
    ]
    (OUT_DIR / "legacy.html").write_text(
        env.get_template("legacy.html").render(
            legacy_groups=legacy_groups, legacy_page=True, static_prefix=""
        ),
        encoding="utf-8",
    )

    # fc/*.html
    detail_tmpl = env.get_template("fc_detail.html")
    all_fcs = conn.execute(
        "SELECT id, canonical_name FROM feature_classes ORDER BY canonical_name"
    ).fetchall()
    rows_by_name = {row["canonical_name"]: row for row in all_fcs}
    page_names = hdm_names
    generated_pages = set()
    for name in sorted(page_names):
        fc_row = rows_by_name.get(name, {"id": None, "canonical_name": name})
        fc = get_fc_detail(conn, fc_row, xml_subtypes_by_fc.get(name, []), legacy_by_hdm.get(name, []), xml_fields_by_fc.get(name, []))
        safe = fc["canonical_name"].replace("/", "_")
        html = detail_tmpl.render(
            fc=fc,
            active=fc["canonical_name"],
            static_prefix="../",
        )
        page = OUT_DIR / "fc" / f"{safe}.html"
        page.write_text(re.sub(r"^[ \t]+$", "", html, flags=re.MULTILINE), encoding="utf-8")
        generated_pages.add(page)
        print(f"  Built fc/{safe}.html")

    # wip.html
    wip_tmpl = env.get_template("wip.html")
    (OUT_DIR / "wip.html").write_text(
        wip_tmpl.render(active=None, static_prefix=""),
        encoding="utf-8",
    )
    print("Built wip.html")

    # static assets
    shutil.copy(STATIC_DIR / "style.css",    OUT_DIR / "static" / "style.css")
    shutil.copy(STATIC_DIR / "favicon.svg",  OUT_DIR / "static" / "favicon.svg")

    for page in (OUT_DIR / "fc").glob("*.html"):
        if page not in generated_pages:
            page.unlink()

    conn.close()
    print(f"\nDone - site in {OUT_DIR}/")
    print("GitHub Pages: Settings -> Pages -> Deploy from branch -> main -> /docs")


if __name__ == "__main__":
    main()
