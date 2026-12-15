#!/usr/bin/env python3
"""Build the static site into docs/ from references/HDM_<version>.xml (what exists)
and db/topo.db (what is said about it)."""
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
    geodatabase schema export. fcode is None when the XML gives the subtype no
    f_code default."""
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


def add_code_descriptions(conn: sqlite3.Connection, xml_domains: dict[str, dict]) -> None:
    """Turn each coded domain's options into (code, name, description) using the
    domain_code_descriptions table (the XML only has code + name). Keyed by the XML's
    domain name, so one description serves every FC that shares the domain. Warns
    about rows that no longer match a code in the XML."""
    descs = {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT domain_name, code, description FROM domain_code_descriptions")}
    used = set()
    for name, dom in xml_domains.items():
        if dom["type"] != "coded":
            continue
        dom["options"] = [(code, label, descs.get((name, code))) for code, label in dom["options"]]
        used.update((name, code) for code, _, d in dom["options"] if d)
    for domain_name, code in sorted(set(descs) - used):
        print(f"WARNING: domain_code_descriptions has {domain_name}/{code}, which is not in the XML")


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


def get_legacy_sources(conn: sqlite3.Connection) -> dict[int, dict]:
    """legacy_sources as {fc_id: {subtype_id: [source, ...]}}. subtype_id None means
    mapped to the FC as a whole. Rows with fc_id NULL (dropped from HDM) aren't
    shown on the site. Linked by FK, so there is no name matching here."""
    out: dict[int, dict] = {}
    for r in conn.execute(
        "SELECT scale, legacy_fc, legacy_subtype, legacy_condition, fc_id, subtype_id,"
        "       hdm_condition, remarks"
        "  FROM legacy_sources WHERE fc_id IS NOT NULL ORDER BY sort_order, id"
    ):
        src = dict(r)
        src["label"] = f"{src['legacy_fc']}/{src['legacy_subtype']}" if src["legacy_subtype"] and src["legacy_subtype"] != "(No subtype)" else src["legacy_fc"]
        out.setdefault(src["fc_id"], {}).setdefault(src["subtype_id"], []).append(src)
    return out


def get_fc_detail(conn: sqlite3.Connection, fc_row, xml_subtypes: list[tuple[str, str]], legacy: dict, xml_fields: list[dict]) -> dict:
    fid = fc_row["id"]

    # The XML is authoritative for which subtypes exist; the DB subtypes table
    # only supplies supplementary annotations (remarks, extraction-rule linkage)
    # when a matching row happens to exist. fcode can be NULL in the XML (e.g.
    # RouteP/RouteMarkerPoint), hence IS rather than =; sync_subtypes.py keeps
    # fc_subtypes in step.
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
        st["legacy"] = legacy.get(st["id"], []) if st["id"] else []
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
        # Sources mapped to the FC without a specific subtype
        "fc_level_legacy": legacy.get(None, []),
        "subtypes": subtypes,
        "domains": domains,
        "fields": fields,
    }


# ── Nav data ──────────────────────────────────────────────────────────────────

def write_nav_data(conn: sqlite3.Connection, hdm_names: set[str], out_dir: Path) -> None:
    """Sidebar list; search matches the HDM name and any 1:10k source FC name."""
    legacy_10k: dict[str, list[str]] = {}
    for name, legacy_fc in conn.execute(
        "SELECT DISTINCT fc.canonical_name, s.legacy_fc FROM legacy_sources s"
        "  JOIN feature_classes fc ON fc.id = s.fc_id"
        " WHERE s.scale = '10k' AND s.legacy_fc IS NOT NULL ORDER BY s.legacy_fc COLLATE NOCASE"
    ):
        legacy_10k.setdefault(name, []).append(legacy_fc)
    items = [
        {
            "name":      " ".join([name, *legacy_10k.get(name, [])]).lower(),
            "display":   name,
            "canonical": name,
            "legacy10k": legacy_10k.get(name, []),
        }
        for name in sorted(hdm_names, key=str.casefold)
    ]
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
    add_code_descriptions(conn, xml_domains)
    xml_fields_by_fc = get_xml_fields(definition, xml_domains)
    write_nav_data(conn, hdm_names, OUT_DIR)

    # index.html
    tmpl = env.get_template("index.html")
    (OUT_DIR / "index.html").write_text(
        tmpl.render(active=None, static_prefix=""),
        encoding="utf-8",
    )
    print("Built index.html")

    # fc/*.html
    detail_tmpl = env.get_template("fc_detail.html")
    fc_ids = {r["canonical_name"]: r["id"] for r in conn.execute("SELECT id, canonical_name FROM feature_classes")}
    legacy_by_fc = get_legacy_sources(conn)
    fc_details = {}
    generated_pages = set()
    for name in sorted(hdm_names):
        fc = get_fc_detail(conn, {"id": fc_ids[name], "canonical_name": name},
                           xml_subtypes_by_fc.get(name, []), legacy_by_fc.get(fc_ids[name], {}),
                           xml_fields_by_fc.get(name, []))
        fc_details[name] = fc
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

    # legacy.html — one row per XML subtype (plus FC-level sources), same data as the FC pages
    legacy_groups = []
    for name in sorted(hdm_names, key=str.casefold):
        fc = fc_details[name]
        rows = [{"fcode": st["fcode"], "subtype_name": st["subtype_name"], "sources": st["legacy"]}
                for st in fc["subtypes"]]
        if fc["fc_level_legacy"] or not rows:
            rows.append({"fcode": None, "subtype_name": None, "sources": fc["fc_level_legacy"]})
        legacy_groups.append({"hdm_fc": name, "rows": rows})
    (OUT_DIR / "legacy.html").write_text(
        env.get_template("legacy.html").render(
            legacy_groups=legacy_groups, legacy_page=True, static_prefix=""
        ),
        encoding="utf-8",
    )
    print("Built legacy.html")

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
