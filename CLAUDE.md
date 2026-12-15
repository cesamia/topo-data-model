# Schema Harmonization — Claude Instructions

## Pipeline overview

```
references/HDM_<version>.xml ──┐   (what exists: FCs, subtypes, fields, domains)
                               ├──→ build.py ──→ docs/  (deployed to GitHub Pages)
db/topo.db ────────────────────┘   (what is said about it: definitions, guides,
                                    remarks, legacy sources — all hand-edited)
```

`references/HDM_<version>.xml` (the HDM geodatabase schema export) is the **single
source of truth** for which feature classes and subtypes exist. `build.py` reads
the XML directly — not `db/topo.db` — to decide which `docs/fc/*.html` pages to
generate and which subtypes appear on each one. `db/topo.db` only supplies
*supplementary* content for subtypes that already exist in the XML: extraction
guides/definitions, remarks, and legacy 10k/50k mapping info. It does **not**
decide what exists — only what's said about what exists.

There is no badge system — the site is a flat, contractor-facing view of the HDM
schema, with legacy 10k/50k mappings on a separate `legacy.html` page.

`references/` (the HDM XML) **is committed**, so a fresh clone can run `build.py`
straight away. Keep only the current `HDM_<version>.xml` in `references/`.

Always run scripts from the repo root: `python sync_subtypes.py` (when the XML
changes) → `python build.py`.

---

## Important: `fc_subtypes` must be kept in sync with the XML

`build.py` reads subtypes live from the XML's `<Subtypes>` block, so the *list* of
subtypes on each page is always right. But the Definitions / Extraction Guide /
Remarks cards hang off `fc_subtypes` rows (joined by FC + fcode + name), so when the
XML and `fc_subtypes` disagree, that content **silently stops showing**.

`sync_subtypes.py` handles this:
- `python sync_subtypes.py` — report only (exit 1 on drift). `build.py` also runs this
  check and prints a WARNING when there is drift.
- `python sync_subtypes.py --fix` — fixes fcode changes and renames *in place* (same
  `subtype_id`, so definitions/guides stay linked), and inserts rows for new subtypes
  (they then need a definition/guide written by hand). Never deletes.
- `python sync_subtypes.py --fix --prune` — also deletes subtypes that are gone from the
  XML. This cascades to their definitions/guides/remarks, so read the report first.

Run it whenever `references/HDM_<version>.xml` changes. Renames are only detected when
unambiguous (same name + different fcode, or same fcode + different name); anything
else shows as REMOVED + NEW, which needs a human decision about which old content
belongs to which new subtype.

The card tables are matched to subtypes by `subtype_id` (an explicit FK), not
by fuzzy `(fcode, name)` text matching — that was the old approach and it caused
real cross-contamination bugs when multiple FCs shared an fcode (e.g. the
void-area family, the well family). Never revert to text-based matching.

---

## Change checklists

### New HDM feature class, field, or subtype change
Add the new export as `references/HDM_<version>.xml` (build.py uses the newest version found and shows it in the sidebar), then:
1. Run `python sync_subtypes.py` (see section above). If it reports drift, run
   `--fix` (and `--prune` after reading the report), then write definitions/guides
   for any NEW subtypes.
2. Run `python build.py`
3. Verify: compare rendered subtypes per page against the XML (no mismatches
   expected — this was fully verified once; don't let it silently regress).
4. Commit: `references/HDM_<version>.xml` + `docs/` + `db/topo.db` if changed
   (delete the old XML from `references/` so only the current one is committed)

### Legacy mapping change (add/fix where a 10k or 50k feature went)
Edit `legacy_sources` in `db/topo.db` directly — it is the source of truth (it was
migrated once from the Leyte data-loading CSV; there is no import script any more).
One row per legacy source → HDM target (see table notes below). It feeds the
Legacy column on FC pages, `legacy.html` and the sidebar's 10k-name search.
1. Run `python build.py`
2. Commit: `db/topo.db` + `docs/`

### Extraction guide / definition text fix
Edit `db/topo.db` directly: `fc_definitions` (definition, capture_conditions)
and `fc_extraction_guides` (extraction_guide, page_ref), matched by `subtype_id`
+ `scale`. There's
no script for this — it's reviewed and corrected by hand. Then:
1. Run `python build.py`
2. Commit: `db/topo.db` + `docs/`

### Domain code description (Fields card)
Insert/edit a row in `domain_code_descriptions` (`domain_name`, `code`, `description`);
codes without one show "No description yet." Then:
1. Run `python build.py` (check for WARNING lines about unmatched codes)
2. Commit: `db/topo.db` + `docs/`

### Template / layout change
1. Edit relevant file in `templates/`
2. Run `python build.py`
3. Commit: `templates/` + `docs/`

### CSS change
1. Edit `static/style.css`
2. Run `python build.py` (copies CSS to `docs/static/style.css`)
3. Commit: `static/style.css` + `docs/static/style.css`

### Nav data / sidebar search change
1. Edit `templates/base.html` (JS) and/or `build.py` (`write_nav_data`). The
   sidebar search matches both the HDM name and 1:10k source FC names (from
   `legacy_sources`) — if extending search, keep that behavior.
2. Run `python build.py`
3. Commit: `templates/base.html` + `build.py` + `docs/`

---

## Key files

| File | Purpose |
|------|---------|
| `references/HDM_<version>.xml` | Authoritative HDM schema export (newest `HDM_<version>.xml` wins; currently 9.3) — defines which FCs AND subtypes exist |
| `sync_subtypes.py` | Diffs the XML's subtypes against `fc_subtypes`; `--fix` repairs renames/fcode changes/new rows without breaking definition links |
| `build.py` | Generates all HTML from the XML + `db/topo.db` into `docs/` |
| `templates/base.html` | Shared layout + sidebar JS (search matches HDM name + legacy 10k names) |
| `templates/fc_detail.html` | FC detail page — Definitions card (was "Subtypes"), Extraction Guide card (was "Extraction Rules"), Additional Remarks card (currently hidden via `show_remarks_card` flag), Domain Comparison |
| `templates/legacy.html` | Legacy 10k/50k mapping page: one row per XML subtype, from `legacy_sources` |
| `templates/_legacy.html` | Macros rendering a legacy source (+ conditions, remarks), shared by the FC page and `legacy.html` |
| `templates/index.html` | Landing page template |
| `static/style.css` | Source CSS (copied to `docs/static/` on build) |
| `docs/static/nav-data.js` | Generated sidebar data — do not edit manually |
| `db/topo.db` | SQLite DB — see table list below |

### `db/topo.db` tables
Everything FC-specific hangs off `feature_classes` via an `fc_id` FK
(`ON DELETE CASCADE`; scripts must run `PRAGMA foreign_keys=ON`), and there is
one `fc_*` table per card on the FC detail page.

| Table | Card / purpose |
|-------|----------------|
| `feature_classes` | Hub. One row per HDM FC in the XML; `canonical_name` is unique |
| `fc_subtypes` | Subtype list per FC (`fcode`, `subtype_name`, `tms_action`) — **manually synced to the XML** (see warning above). |
| `fc_definitions` | **Definitions** card — per `(subtype_id, scale)`: `definition`, `capture_conditions`. The card's **Legacy column is not stored here** — it comes from `legacy_sources` (same rows as `legacy.html`) |
| `fc_extraction_guides` | **Extraction Guide** card — per `(subtype_id, scale)`: `extraction_guide`, `page_ref` |
| `fc_remarks` | **Additional Remarks** card (currently hidden) — per subtype |
| `fc_field_remarks` | **Fields** card — per-field remarks (field list itself comes from the XML) |
| `fc_domains`, `fc_domain_rows` | **Domain Comparison** card |
| `domain_code_descriptions` | **Fields card** — description shown under a domain dropdown when a code is chosen. Per `(domain_name, code)`, both exactly as in the XML (`<DomainName>`, `<Code>`); one row serves every FC sharing the domain. The XML only has code + name, so these are written by hand. `build.py` warns about rows whose code is no longer in the XML |
| `legacy_sources` | **Legacy mapping** — one row per legacy source feeding an HDM target (see below) |
| `archived_extraction_rules` | 24 old extraction rules that were never linked to a subtype (never displayed). Kept for reference; link to a subtype and move into `fc_definitions`/`fc_extraction_guides` if they should show |

### `legacy_sources` columns
Mappings are often not 1:1, so each row records one legacy source and exactly how
it lands in HDM.

**Which source wins:** the legacy 10k/50k models are messy, so for the *legacy side*
(which legacy FC/subtype, which records, how they were picked out) the
`loading_notes` — the record of the actual Leyte data loading — are authoritative;
structured columns should agree with them. For the *HDM side* (which FC/subtype
exists and is the target) the XML is authoritative — e.g. RockFormationPoint goes to
LandfrmP because that's where the XML has it, even though the sheet said LandfrmL.
Don't add mappings that the loading record doesn't support.


| Column | Meaning |
|--------|---------|
| `scale` | `10k` or `50k` |
| `legacy_fc`, `legacy_subtype` | The legacy FC (e.g. `Pavement_A`) and subtype; subtype NULL = the whole FC / no subtype. `legacy_fc` NULL = **remark only** (no legacy source; the subtype still reads "No equivalent"), e.g. DangerA/SeaweedArea — never invent a source just to hold a remark |
| `legacy_condition` | Shown as written. How to pick the features out of `legacy_fc` when it holds more than this, e.g. `WHERE BFC = 129 (Airport Terminal)` (write SQL-style keywords like WHERE in capitals), `mixed in with other named features`, `golf courses only` |
| `fc_id`, `subtype_id` | HDM target, as FKs (never text). `subtype_id` NULL = FC-level (shown as "(Subtype not specified)"); `fc_id` NULL = **dropped from HDM** (kept for the record, not shown on the site) |
| `hdm_condition` | Attribute the features get in HDM when there's no subtype of their own, e.g. `MCC = 21 (Concrete)` (Pavement_A → GroundA), `TUC = Alley` (Alley_L → RoadL) |
| `remarks` | **Shown on the site** — the contractor-facing "why" for non-obvious mappings (e.g. AirportAirfield_A → RunwayA, not AerofacA). Always write **"legacy 1:10k" / "legacy 1:50k"**, never bare "1:10k"/"1:50k", so the old data models aren't confused with HDM map scales |
| *(no-source subtypes)* | A subtype with no legacy 1:10k source gets a remark-only row (`legacy_fc` NULL) reading exactly **"Not in legacy 1:10k; new for 1:10k collection."** The site always shows it on the first line of the subtype's remarks (see `remarks` macro in `templates/_legacy.html`). Exceptions are flagged case by case, e.g. BuildL: "For re-consultation with Cartography Division." |
| `fcode`, `hdm_action`, `loading_notes` | Internal record from the Leyte data-loading sheet (record counts etc.); not shown |

Several rows can point at one subtype (e.g. Ground_A and Pavement_A → GroundA), and one
legacy FC can feed several targets (e.g. GeoNames_P). Deleting a subtype via
`sync_subtypes.py --prune` cascades to its legacy sources.

## Known pending work
- **TODO — "add to 1:10k feature extraction" hint never shows**: in
  `templates/fc_detail.html` (`needs_10k`), the hint only appears when a subtype has
  no legacy source at all *and* its `tms_action` starts with Add/Edit/Check and
  mentions 10k. No subtype meets both, so it's effectively dead. Decide on a rule
  (e.g. any subtype with no legacy 1:10k source) — owner will revisit.
- **TODO — legacy 1:10k sources with no subtype**: these `legacy_sources` rows show a
  feature class with no subtype line: ComplexOutline_A, GeoNames_P, Bridge_L, Ford_L,
  Trail_L, LakePond_L, RoadCasement_L (`legacy_subtype` is NULL). Owner will check the
  old 1:10k data model to see whether each really has no subtype or one should be
  filled in. Building_P/Building_A were already filled in (BuildingPoint/BuildingArea).
- **`fc_remarks` may be overhauled** once the legacy mappings are signed off: the owner
  plans to show remarks from `legacy_sources.remarks` (Legacy mappings page) on the FC
  pages too, so they can be read in both places. Until then `fc_remarks` / the hidden
  Additional Remarks card stays as is; don't invest in cleaning it up.
- **Fields / Domains**: the Fields card (fields + coded-value/range domains) is
  built from the XML. Still open: `fc_field_remarks` is empty (Remarks column
  always "—"), and the DB-backed Domain Comparison card only exists for BuildA/BFC.

## After any change — always end with
```
git add .
git commit -m "..."
git push
```
