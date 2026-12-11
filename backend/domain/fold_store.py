from core.errors import DomainError


def get(conn, key, *, lock=False):
    row = conn.execute("SELECT * FROM fold_surveys WHERE id=%s" + (" FOR UPDATE" if lock else ""),
                       (key,)).fetchone()
    if not row:
        raise DomainError(404, "Crease inspection not found")
    return row


def points(conn, key):
    return conn.execute("SELECT * FROM scuffed_points WHERE survey_id=%s ORDER BY id", (key,)).fetchall()


def group_list(conn, key):
    return conn.execute(
        "SELECT g.*, "
        "COALESCE(st.max_stretch_pct,0) AS max_stretch_pct, "
        "COALESCE(st.copy_codes,'{}') AS copy_codes "
        "FROM crease_groups g "
        "LEFT JOIN LATERAL ("
        "  SELECT max(p.stretch_pct) AS max_stretch_pct, "
        "         array_agg(DISTINCT p.copy_code ORDER BY p.copy_code) AS copy_codes "
        "  FROM crease_members m JOIN scuffed_points p ON p.id=m.point_id WHERE m.group_id=g.id"
        ") st ON true "
        "WHERE g.survey_id=%s ORDER BY g.cluster_no",
        (key,),
    ).fetchall()


def sample(conn, key):
    return conn.execute(
        "SELECT * FROM survey_samples WHERE survey_id=%s", (key,),
    ).fetchone()


def sample_by_group(conn, group_id):
    return conn.execute(
        "SELECT * FROM survey_samples WHERE group_id=%s", (group_id,),
    ).fetchone()


def detail(conn, key):
    groups = group_list(conn, key)
    shared = []
    for group in groups:
        group["shared"] = group["copy_count"] >= 2
        if group["shared"]:
            shared.append(group)
    # The mill studies one sample per survey and still wants both facts: which
    # wound reaches the most maps and which is closest to tearing.
    shared.sort(key=lambda g: (-g["copy_count"], -g["max_stretch_pct"], g["cluster_no"]))
    tear_risk = max(shared, key=lambda g: (g["max_stretch_pct"], g["copy_count"]))["id"] if shared else None
    for group in shared:
        group["near_tearing"] = group["id"] == tear_risk
    return {
        **get(conn, key),
        "groups": groups,
        "points": points(conn, key),
        "shared_group_ids": [g["id"] for g in shared],
        "shared_wounds": shared,
        "tear_risk_group_id": tear_risk,
        "sample": sample(conn, key),
    }
