"""Apply authoritative 10k -> HDM membership corrections to db/topo.db.

  1. Ensures new HDM FCs referenced by the corrections exist as rows
  2. Re-points 10k fc_membership rows at the correct HDM FC (CORRECTIONS_10K)
  3. Removes old stubs once nothing points at them

HDM membership itself is authoritative from references/HDM_<version>.xml (read by
build.py). There is no changelog any more.
"""
import sqlite3

DB   = "db/topo.db"

# ── Authoritative 10k → HDM corrections ──────────────────────────────────────
# display_name (as it appears in 10k sidebar) → target canonical HDM FC name
CORRECTIONS_10K = {
    "Alley_L":          "RoadL",          # primary mapping (stairways→TrailL is secondary)
    "ComplexOutline_A": "PolbndA",         # CORRECTED from old alias (was BndvoidA)
    "Fort_L":           "FortL",           # maps to new HDM FC FortL (FortA was deleted)
    "Road_A":           "RoadA",           # stub → new HDM FC
    "RoadCasement_L":   "RoadCasementL",   # stub → new HDM FC (user confirmed no underscore)
    "Swamp_A":          "SwampA",          # was wrongly treated as dropped
    "Trans_L":          "BarrierL",        # stub → BarrierL
    "Trees_P":          "TreesP",          # stub → TreesP
    "Wellspr_P":        "WellsprP",        # wrong alias (was RigwellP)
}

# ── New HDM FCs referenced by the 10k corrections — ensure a row exists ─
NEW_HDM_FC_NAMES = ["RoadA", "RoadCasementL", "FortL"]

# ── Old stubs to remove once their 10k entries are re-pointed ────────────────
REMOVE_STUBS = ["Road_A", "RoadCasement_L"]

# ── Helpers ───────────────────────────────────────────────────────────────────

def get_fc_id(conn, name):
    r = conn.execute(
        "SELECT id FROM feature_classes WHERE canonical_name=?", (name,)
    ).fetchone()
    return r[0] if r else None


def ensure_fc(conn, name):
    fid = get_fc_id(conn, name)
    if fid is None:
        cur = conn.execute(
            "INSERT INTO feature_classes(canonical_name, kind) VALUES(?, 'hdm')",
            (name,),
        )
        fid = cur.lastrowid
        print(f"  Created FC: {name}")
    return fid


# ── 1. Ensure new HDM FC rows exist ──────────────────────────────────────────

def add_hdm_fcs(conn):
    for name in NEW_HDM_FC_NAMES:
        ensure_fc(conn, name)
    conn.commit()


# ── 2. Fix 10k memberships ────────────────────────────────────────────────────

def fix_10k_memberships(conn):
    for display_name, target in CORRECTIONS_10K.items():
        target_fid = get_fc_id(conn, target)
        if target_fid is None:
            print(f"  WARN: target '{target}' not in DB — skipping {display_name}")
            continue
        r = conn.execute(
            "UPDATE fc_membership SET fc_id=? WHERE scale='10k' AND display_name=?",
            (target_fid, display_name),
        )
        if r.rowcount:
            print(f"  {display_name:30s} -> {target}")
        else:
            print(f"  WARN: no 10k row for '{display_name}'")
    conn.commit()


# ── 3. Remove orphaned stubs ──────────────────────────────────────────────────

def remove_stubs(conn):
    for name in REMOVE_STUBS:
        fid = get_fc_id(conn, name)
        if fid is None:
            continue
        # Only delete if no memberships left
        remaining = conn.execute(
            "SELECT COUNT(*) FROM fc_membership WHERE fc_id=?", (fid,)
        ).fetchone()[0]
        if remaining == 0:
            conn.execute("DELETE FROM feature_classes WHERE id=?", (fid,))
            print(f"  Deleted orphaned stub: {name}")
        else:
            print(f"  Kept {name} (still has {remaining} membership row(s))")
    conn.commit()


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA foreign_keys=ON")

    print("=== 1. Adding new HDM FCs ===")
    add_hdm_fcs(conn)

    print("\n=== 2. Fixing 10k memberships ===")
    fix_10k_memberships(conn)

    print("\n=== 3. Removing orphaned stubs ===")
    remove_stubs(conn)

    print("\n=== Summary ===")
    for scale in ("10k", "50k"):
        n = conn.execute("SELECT COUNT(*) FROM fc_membership WHERE scale=?", (scale,)).fetchone()[0]
        print(f"  fc_membership [{scale}]: {n}")
    print(f"  feature_classes    : {conn.execute('SELECT COUNT(*) FROM feature_classes').fetchone()[0]}")

    conn.close()
    print("\nDone. Run: python build.py")
