from core.errors import DomainError

from domain import fold_store, issue_store, maps


def shared_group_ids(conn, survey_ids):
    """Every crease group that carries damage on more than one map copy."""
    rows = conn.execute(
        "SELECT id FROM crease_groups WHERE survey_id=ANY(%s) AND copy_count>=2 ORDER BY id",
        (list(survey_ids),),
    ).fetchall()
    return [row["id"] for row in rows]


def survey_for_ticket(conn, survey_key, *, lock=False):
    """Resolve a survey number to its inspection and retained sample."""
    survey = fold_store.get(conn, survey_key, lock=lock)
    if survey["state"] != "clustered":
        raise DomainError(409, "The crease inspection has not finished clustering yet")
    return survey, fold_store.sample(conn, survey_key)


def _affected_copies(conn, group_ids, exclude=None):
    return [p["copy_code"] for p in conn.execute(
        "SELECT DISTINCT p.copy_code FROM crease_members m JOIN scuffed_points p ON p.id=m.point_id "
        "WHERE m.group_id=ANY(%s) AND p.copy_code<>COALESCE(%s,'') ORDER BY p.copy_code",
        (group_ids, exclude),
    )]


def _groups(conn, keys, desk_id, edition_id):
    groups = conn.execute(
        "SELECT g.id,g.survey_id,g.copy_count,s.desk_id,s.edition_id FROM crease_groups g "
        "JOIN fold_surveys s ON s.id=g.survey_id WHERE g.id=ANY(%s)", (keys,),
    ).fetchall()
    if len(groups) != len(keys):
        raise DomainError(404, "A requested wear group is missing")
    if any(x["desk_id"] != desk_id or x["edition_id"] != edition_id for x in groups):
        raise DomainError(409, "A replacement ticket cannot combine fold groups from another edition or desk")
    return groups


def _record_ticket(conn, desk_id, edition_id, operator, group_ids, copies, survey_id=None):
    ticket = conn.execute(
        "INSERT INTO replacement_issues(desk_id,edition_id,operator_id,page_count,survey_id) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING id",
        (desk_id, edition_id, operator, len(copies), survey_id),
    ).fetchone()["id"]
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO issue_groups(issue_id,group_id) VALUES (%s,%s)",
                           [(ticket, group) for group in group_ids])
        cursor.executemany("INSERT INTO replacement_copies(desk_id,edition_id,issue_id,copy_code) "
                           "VALUES (%s,%s,%s,%s)",
                           [(desk_id, edition_id, ticket, copy) for copy in copies])
    return ticket


def _retained_copies(conn, group_ids):
    return {row["copy_code"] for row in conn.execute(
        "SELECT sm.copy_code FROM survey_samples sm JOIN crease_groups g ON g.survey_id=sm.survey_id "
        "WHERE g.id=ANY(%s)", (group_ids,),
    )}


def hold(conn,desk_id,body,operator):
    """Open a ticket from explicit wear-group ids (operator path)."""
    keys = list(set(body.group_ids))
    if len(keys) != len(body.group_ids):
        raise DomainError(422, "A crease group can occur only once in a ticket")
    edition = maps.allowed(conn,desk_id,body.edition_id,lock=True)
    _groups(conn, keys, desk_id, body.edition_id)
    retained = _retained_copies(conn, keys)
    affected = [copy for copy in _affected_copies(conn, keys) if copy not in retained]
    repeated = conn.execute(
        "SELECT copy_code FROM replacement_copies WHERE desk_id=%s AND edition_id=%s AND copy_code=ANY(%s) LIMIT 1",
        (desk_id,body.edition_id,affected),
    ).fetchone()
    if repeated:
        raise DomainError(409,"A damaged original already has a replacement ticket for this edition and desk")
    if len(affected) > edition["on_hand"]:
        raise DomainError(409,"The desk cannot cover all distinct worn copies with current stock")
    ticket = _record_ticket(conn, desk_id, body.edition_id, operator, keys, affected)
    conn.execute("UPDATE desk_stock SET on_hand=on_hand-%s WHERE desk_id=%s AND edition_id=%s",
                 (len(affected),desk_id,body.edition_id))
    return issue_store.detail(conn,ticket)


def hold_for_survey(conn, desk_id, survey_key, operator):
    """Open (or return) the ticket a volunteer asks for by survey number.

    The ticket carries exactly the shared-damage originals except the one copy
    retained for the paper mill, and only those copies leave stock.  A retried
    counter request — the first answer never reached the desk — resolves to the
    ticket already opened for the survey, so stock is not deducted twice.  The
    unique survey column makes the same promise under concurrent retries.
    """
    survey, sample = survey_for_ticket(conn, survey_key, lock=True)
    if survey["desk_id"] != desk_id:
        raise DomainError(409, "This crease inspection belongs to another information desk")
    existing = conn.execute(
        "SELECT * FROM replacement_issues WHERE survey_id=%s", (survey_key,),
    ).fetchone()
    if existing:
        return issue_store.detail(conn, existing["id"])
    if sample is None:
        raise DomainError(
            409,
            "This crease inspection found no damage shared by several maps; no sample is retained and "
            "no replacement ticket can be opened from it",
        )

    edition = maps.allowed(conn, desk_id, survey["edition_id"], lock=True)
    group_ids = shared_group_ids(conn, [survey_key])
    retained = sample["copy_code"]
    affected = _affected_copies(conn, group_ids, exclude=retained)
    repeated = conn.execute(
        "SELECT copy_code FROM replacement_copies WHERE desk_id=%s AND edition_id=%s AND copy_code=ANY(%s) LIMIT 1",
        (desk_id, survey["edition_id"], affected),
    ).fetchone()
    if repeated:
        raise DomainError(409, "A damaged original already has a replacement ticket for this edition and desk")
    if len(affected) > edition["on_hand"]:
        raise DomainError(409, "The desk cannot cover all distinct worn copies with current stock")

    ticket = _record_ticket(conn, desk_id, survey["edition_id"], operator, group_ids, affected,
                            survey_id=survey_key)
    conn.execute("UPDATE desk_stock SET on_hand=on_hand-%s WHERE desk_id=%s AND edition_id=%s",
                 (len(affected), desk_id, survey["edition_id"]))
    return issue_store.detail(conn, ticket)


def dispatch(conn,key,body,actor):
    row = issue_store.get(conn,key,lock=True)
    if row["state"]=="issued":
        return issue_store.detail(conn,key)
    edition = maps.allowed(conn,row["desk_id"],row["edition_id"])
    if row["operator_id"]==actor:
        raise DomainError(409,"A separate desk supervisor must verify replacement packing")
    if body.edition_code!=edition["edition_code"] or body.actual_pages!=row["page_count"]:
        raise DomainError(409,"Packet edition and count must match this desk's held ticket")
    conn.execute("UPDATE replacement_issues SET state='issued',dispatched_by=%s WHERE id=%s",(actor,key))
    return issue_store.detail(conn,key)
