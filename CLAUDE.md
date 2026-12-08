# Schema Harmonization — Claude Instructions

## Pipeline overview

```
references/HDM_9.2.xml ─────────────┐
                                     ↓
temp/SchemaChangeLog.xlsx → apply_changelog.py → db/schemas.db → build.py → docs/
                                                                              ↑ deployed to GitHub Pages
```

`references/HDM_9.2.xml` (the HDM 9.2 geodatabase schema export) is authoritative for
**which feature classes exist in HDM** — `build.py` reads it directly to build the
sidebar and decide which `docs/fc/*.html` pages to generate/delete. `db/schemas.db`
holds everything else (legacy 10k/50k mappings, subtypes, domains, changelog,
extraction rules). There is no badge system — the site is a flat, contractor-facing
view of the HDM 9.2 schema, with legacy 10k/50k mappings on a separate `legacy.html` page.

`references/` is gitignored (not committed) — each person working on this repo needs
their own local copy of `HDM_9.2.xml` (and any other files in `references/`) for
`build.py` to run.

Always run scripts from the repo root: `python apply_changelog.py` then `python build.py`.

---

## Change checklists

### New HDM feature class, field, or subtype change
HDM content comes straight from `references/HDM_9.2.xml` — replace that file with the
updated schema export, then:
1. Run `python build.py`
2. Commit: `docs/` (`references/HDM_9.2.xml` is gitignored — share the updated file
   with collaborators out-of-band)

### New changelog entries from Excel
1. Run `python apply_changelog.py` (re-imports all entries from `temp/SchemaChangeLog.xlsx`)
2. Run `python build.py`
3. Commit: `apply_changelog.py` + `db/schemas.db` + `docs/`

### 10k/50k membership fix (wrong mapping target)
1. `apply_changelog.py` — add or update entry in `CORRECTIONS_10K`
2. Run `python apply_changelog.py`
3. Run `python build.py`
4. Commit: `apply_changelog.py` + `db/schemas.db` + `docs/`

### Template / layout change
1. Edit relevant file in `templates/`
2. Run `python build.py`
3. Commit: `templates/` + `docs/`

### CSS change
1. Edit `static/style.css`
2. Run `python build.py` (copies CSS to `docs/static/style.css`)
3. Commit: `static/style.css` + `docs/static/style.css`

### Nav data change (sidebar structure / JS logic)
1. Edit `templates/base.html` (JS) and/or `build.py` (`write_nav_data`, `get_sidebar_items`)
2. Run `python build.py`
3. Commit: `templates/base.html` + `build.py` + `docs/`

---

## Key files

| File | Purpose |
|------|---------|
| `references/HDM_9.2.xml` | Authoritative HDM 9.2 geodatabase schema export — defines which FCs exist |
| `apply_changelog.py` | Imports changelog entries, fixes 10k/50k memberships, imports extraction rules |
| `build.py` | Generates all HTML from `references/HDM_9.2.xml` + `db/schemas.db` into `docs/` |
| `templates/base.html` | Shared layout + sidebar JS |
| `templates/fc_detail.html` | FC detail page template |
| `templates/legacy.html` | Legacy 10k/50k mapping lookup page |
| `templates/index.html` | Landing page template |
| `static/style.css` | Source CSS (copied to `docs/static/` on build) |
| `docs/static/nav-data.js` | Generated sidebar data — do not edit manually |
| `db/schemas.db` | SQLite database — legacy mappings, subtypes, domains, changelog, extraction rules |

## After any change — always end with
```
git add .
git commit -m "..."
git push
```
