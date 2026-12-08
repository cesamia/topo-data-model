# Schema Harmonization — Claude Instructions

## Pipeline overview

```
references/HDM_9.2.xml ─────────────┐
                                     ↓
temp/SchemaChangeLog.xlsx → apply_changelog.py ──┐
temp/Copy of FeatureMapping...csv → import_legacy_mapping.py ──┤
                                                  ↓
                                            db/schemas.db → build.py → docs/
                                                                          ↑ deployed to GitHub Pages
```

`references/HDM_9.2.xml` (the HDM 9.2 geodatabase schema export) is the **single
source of truth** for which feature classes and subtypes exist. `build.py` reads
the XML directly — not `db/schemas.db` — to decide which `docs/fc/*.html` pages to
generate and which subtypes appear on each one. `db/schemas.db` only supplies
*supplementary* content for subtypes that already exist in the XML: extraction
guides/definitions, remarks, and legacy 10k/50k mapping info. It does **not**
decide what exists — only what's said about what exists.

There is no badge system — the site is a flat, contractor-facing view of the HDM
9.2 schema, with legacy 10k/50k mappings on a separate `legacy.html` page.

`references/` and `temp/` are both gitignored (not committed). Each person working
on this repo needs their own local copy of `HDM_9.2.xml` (and the Excel/CSV source
sheets in `temp/`) for `build.py` / `apply_changelog.py` / `import_legacy_mapping.py`
to run. Only `docs/` (the built output) and `db/schemas.db` are committed.

Always run scripts from the repo root. Normal order after any source change:
`python apply_changelog.py` (if changelog changed) → `python import_legacy_mapping.py`
(if the mapping sheet changed) → `python build.py`.

---

## Important: the `subtypes` DB table is NOT auto-synced from the XML

`build.py` reads subtypes live from the XML's `<Subtypes>` block per feature class
— that part is always correct and automatic. But the `subtypes` table in
`db/schemas.db` (which stores `remarks`, `tms_action`, and is the join key for
`extraction_rules.subtype_id`) is a **separate, manually maintained table** that
was bulk-synced to match the XML once (see git history: "Overhaul subtypes DB
table to match the XML exactly"). There is currently **no script** that re-syncs
it automatically.

**If `references/HDM_9.2.xml` is replaced with a newer schema export that adds,
renames, or removes subtypes**, the `subtypes` table will drift out of sync:
- New subtypes in the XML will still render fine (build.py falls back to
  XML-only data with `id=None`), but they won't be able to show a definition,
  extraction guide, or remarks until a matching row is added to `subtypes`.
- Renamed subtypes will silently lose their `extraction_rules` link (the old
  row stays under the old name, matched by nothing).
- Removed subtypes will leave an orphaned row in `subtypes` (harmless — it's
  just never read — but dead weight).

When this happens, the fix is the same manual process used originally: diff the
XML's `(fcode, subtype_name)` pairs per FC against the `subtypes` table, insert/
relink rows, and remap any affected `extraction_rules.subtype_id` values. **Do
not skip this if you replace the XML with one that changed subtypes** — ask
whoever updates `references/HDM_9.2.xml` whether subtypes changed before
assuming `db/schemas.db` is still accurate.

`extraction_rules` is matched to subtypes by `subtype_id` (an explicit FK), not
by fuzzy `(fcode, name)` text matching — that was the old approach and it caused
real cross-contamination bugs when multiple FCs shared an fcode (e.g. the
void-area family, the well family). Never revert to text-based matching.

---

## Change checklists

### New HDM feature class, field, or subtype change
Replace `references/HDM_9.2.xml` with the updated schema export, then:
1. Check whether subtypes changed for any FC (see warning above) — if so,
   manually sync the `subtypes` table and relink any affected
   `extraction_rules.subtype_id` values.
2. Run `python build.py`
3. Verify: compare rendered subtypes per page against the XML (no mismatches
   expected — this was fully verified once; don't let it silently regress).
4. Commit: `docs/` + `db/schemas.db` if changed (`references/HDM_9.2.xml` is
   gitignored — share the updated file with collaborators out-of-band)

### New changelog entries from Excel
1. Run `python apply_changelog.py` (re-imports all entries from `temp/SchemaChangeLog.xlsx`)
2. Run `python build.py`
3. Commit: `apply_changelog.py` + `db/schemas.db` + `docs/`

### 10k/50k membership fix (wrong mapping target)
1. `apply_changelog.py` — add or update entry in `CORRECTIONS_10K`
2. Run `python apply_changelog.py`
3. Run `python build.py`
4. Commit: `apply_changelog.py` + `db/schemas.db` + `docs/`

### Legacy mapping sheet updated (`temp/Copy of FeatureMapping...csv`)
1. Run `python import_legacy_mapping.py` (drops and reimports the whole
   `legacy_mapping` table from the CSV — wipes any one-off manual corrections
   made directly in that table, e.g. `fcsubtype_10k` overrides; reapply those
   in the script's `SUBTYPE_10K_OVERRIDES` dict if needed)
2. Run `python build.py`
3. Commit: `import_legacy_mapping.py` + `db/schemas.db` + `docs/`

### Extraction guide / definition text fix
Edit `db/schemas.db`'s `extraction_rules` table directly (definition,
capture_conditions, extraction_guide columns, matched by `subtype_id`). There's
no script for this — it's reviewed and corrected by hand. Then:
1. Run `python build.py`
2. Commit: `db/schemas.db` + `docs/`

### Template / layout change
1. Edit relevant file in `templates/`
2. Run `python build.py`
3. Commit: `templates/` + `docs/`

### CSS change
1. Edit `static/style.css`
2. Run `python build.py` (copies CSS to `docs/static/style.css`)
3. Commit: `static/style.css` + `docs/static/style.css`

### Nav data / sidebar search change
1. Edit `templates/base.html` (JS) and/or `build.py` (`write_nav_data`,
   `get_sidebar_items`). The sidebar search already matches both the HDM name
   and legacy 1:10k display names (via `fc_membership`) — if extending search,
   keep that behavior.
2. Run `python build.py`
3. Commit: `templates/base.html` + `build.py` + `docs/`

---

## Key files

| File | Purpose |
|------|---------|
| `references/HDM_9.2.xml` | Authoritative HDM 9.2 schema export — defines which FCs AND subtypes exist (gitignored) |
| `apply_changelog.py` | Imports changelog entries, fixes 10k memberships, imports extraction rule source CSVs |
| `import_legacy_mapping.py` | Rebuilds `legacy_mapping` table from the feature-mapping CSV (source for `legacy.html`) |
| `build.py` | Generates all HTML from the XML + `db/schemas.db` into `docs/` |
| `templates/base.html` | Shared layout + sidebar JS (search matches HDM name + legacy 10k names) |
| `templates/fc_detail.html` | FC detail page — Definitions card (was "Subtypes"), Extraction Guide card (was "Extraction Rules"), Additional Remarks card (currently hidden via `show_remarks_card` flag), Domain Comparison, Changelog |
| `templates/legacy.html` | Legacy 10k/50k mapping page, grouped by real HDM FC, cross-validated against the XML |
| `templates/index.html` | Landing page template |
| `static/style.css` | Source CSS (copied to `docs/static/` on build) |
| `docs/static/nav-data.js` | Generated sidebar data — do not edit manually |
| `db/schemas.db` | SQLite DB — see table list below |

### `db/schemas.db` tables
| Table | Purpose |
|-------|---------|
| `feature_classes` | One row per FC (HDM or legacy-only stub); `canonical_name` is the join key everywhere |
| `subtypes` | Supplementary data for XML subtypes (remarks, tms_action) — **manually synced to the XML, not automatic** (see warning above) |
| `extraction_rules` | Definitions/capture conditions/extraction guides per scale, linked via `subtype_id` FK |
| `legacy_mapping` | Flat import of the feature-mapping CSV — source for `legacy.html`; includes `fcsubtype_10k` override column for cases where the 10k data used a different subtype label than HDM/50k |
| `fc_membership` | 10k/50k display names linked to a canonical FC — used for sidebar search hints and `fc_aliases` |
| `fc_aliases`, `changelog`, `domains`, `domain_rows` | Supporting data, mostly untouched this round |

## Known pending work
- **Fields and Domains**: still placeholder buttons linking to `wip.html`. The
  XML has a top-level `<Domains>` block (310 domain definitions: ~300
  CodedValueDomain + 10 RangeDomain) and per-subtype field defaults — not yet
  wired into the site. Needs a design decision (new card vs. separate page)
  before implementing.

## After any change — always end with
```
git add .
git commit -m "..."
git push
```
