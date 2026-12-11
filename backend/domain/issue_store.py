from core.errors import DomainError


def get(conn,key,*,lock=False):
    row = conn.execute("SELECT * FROM replacement_issues WHERE id=%s"+(" FOR UPDATE" if lock else ""),(key,)).fetchone()
    if not row:
        raise DomainError(404,"Replacement issue not found")
    return row


def by_survey(conn, survey_key, *, lock=False):
    row = conn.execute(
        "SELECT * FROM replacement_issues WHERE survey_id=%s"+(" FOR UPDATE" if lock else ""),
        (survey_key,),
    ).fetchone()
    if not row:
        raise DomainError(404, "No replacement ticket exists for this crease inspection")
    return row


def retained(conn, survey_key):
    return conn.execute(
        "SELECT sm.copy_code,sm.group_id,sm.copy_count,sm.point_count,sm.max_stretch_pct,"
        "sm.span_from,sm.span_to FROM survey_samples sm WHERE sm.survey_id=%s",
        (survey_key,),
    ).fetchone()


def detail(conn,key):
    row = get(conn,key)
    result = {
        **row,
        "groups": [r["group_id"] for r in conn.execute(
            "SELECT group_id FROM issue_groups WHERE issue_id=%s ORDER BY group_id",(key,),
        )],
        "copies":[r["copy_code"] for r in conn.execute(
            "SELECT copy_code FROM replacement_copies WHERE issue_id=%s ORDER BY copy_code",(key,),
        )],
    }
    result["retained_sample"] = retained(conn, row["survey_id"]) if row["survey_id"] else None
    return result
