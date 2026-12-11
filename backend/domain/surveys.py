from datetime import date, datetime

from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue

from domain import crease_optics, fold_store, maps

TASK = "cluster_fold_scuffs"
SHARED_COPIES = 2


def json_safe(value):
    """Make database rows safe for the jobs.result jsonb payload."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def _choose_sample(groups):
    """Pick the single physical sample the paper mill receives for a survey.

    Only a wound recorded on at least two different map copies is shared damage;
    a lone copy's wound never counts, however many readings it carries.  Of the
    shared wounds the mill studies the one touching the most maps, falling back
    to the one closest to tearing (largest stretch) and then the widest span.
    One copy from that wound is retained, preferring that copy's most stretched
    reading.
    """
    shared = [
        (label, records) for label, records in groups.items()
        if len({point["copy_code"] for point, _ in records}) >= SHARED_COPIES
    ]
    if not shared:
        return None

    def ranking(item):
        label, records = item
        copies = {point["copy_code"] for point, _ in records}
        positions = [point["along_mm"] for point, _ in records]
        stretch = max(point["stretch_pct"] for point, _ in records)
        return len(copies), stretch, max(positions) - min(positions), -label

    label, records = max(shared, key=ranking)
    copies = {point["copy_code"] for point, _ in records}
    positions = [point["along_mm"] for point, _ in records]
    sample_point = min(
        records,
        key=lambda item: (-item[0]["stretch_pct"], item[0]["copy_code"], item[0]["id"]),
    )[0]
    return {
        "cluster_no": label,
        "copy_code": sample_point["copy_code"],
        "copy_count": len(copies),
        "point_count": len(records),
        "max_stretch_pct": max(point["stretch_pct"] for point, _ in records),
        "span_from": min(positions),
        "span_to": max(positions),
    }


def _persist_groups(conn, key, groups):
    inserted = {}
    for n, records in groups.items():
        positions = [p["along_mm"] for p, _ in records]
        copies = {p["copy_code"] for p, _ in records}
        group = conn.execute(
            "INSERT INTO crease_groups(survey_id,cluster_no,span_from,span_to,copy_count) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (key, n, min(positions), max(positions), len(copies)),
        ).fetchone()
        inserted[n] = group["id"]
        with conn.cursor() as cursor:
            cursor.executemany("INSERT INTO crease_members(survey_id,group_id,point_id,reachability) "
                               "VALUES (%s,%s,%s,%s)",
                               [(key, group["id"], p["id"], dist) for p, dist in records])
    return inserted


def _cluster(conn, key):
    groups, noise = crease_optics.clusters(fold_store.points(conn, key))
    conn.execute("UPDATE scuffed_points SET is_noise=(id=ANY(%s)) WHERE survey_id=%s", (noise, key))
    inserted = _persist_groups(conn, key, groups)
    choice = _choose_sample(groups)
    if choice is not None:
        conn.execute(
            "INSERT INTO survey_samples(survey_id,group_id,copy_code,copy_count,point_count,"
            "max_stretch_pct,span_from,span_to) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (key, inserted[choice["cluster_no"]], choice["copy_code"], choice["copy_count"],
             choice["point_count"], choice["max_stretch_pct"], choice["span_from"], choice["span_to"]),
        )
    conn.execute("UPDATE fold_surveys SET noise_count=%s,state='clustered' WHERE id=%s",
                 (len(noise), key))
    return fold_store.detail(conn, key)


def record(conn, desk_id, body):
    edition = maps.allowed(conn, desk_id, body.edition_id)
    if body.fold_no > edition["fold_count"] or any(p.along_mm > edition["fold_length_mm"] for p in body.points):
        raise DomainError(422, "Wear points must be on a crease of the named edition")
    job = enqueue(conn, TASK, {})
    row = conn.execute("INSERT INTO fold_surveys(desk_id,edition_id,job_id,folio_log,fold_no) "
                       "VALUES (%s,%s,%s,%s,%s) RETURNING *",
                       (desk_id, body.edition_id, job["id"], body.folio_log, body.fold_no)).fetchone()
    conn.execute("UPDATE jobs SET payload=jsonb_build_object('survey_id',%s::bigint) WHERE id=%s",
                 (row["id"], job["id"]))
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO scuffed_points(survey_id,copy_code,along_mm,offset_mm,stretch_pct) "
                           "VALUES (%s,%s,%s,%s,%s)",
                           [(row["id"], p.copy_code, p.along_mm, p.offset_mm, p.stretch_pct)
                            for p in body.points])
    # Cluster in the submission transaction.  The volunteer can look the sample
    # up by survey number immediately; the queued job is marked done in the same
    # commit, so the background worker never sees an unclustered survey.
    detail = _cluster(conn, row["id"])
    conn.execute("UPDATE jobs SET status='succeeded',result=%s,completed_at=now() WHERE id=%s",
                 (Jsonb(json_safe(detail)), job["id"]))
    return detail


def execute(conn, key):
    """Worker fallback: a survey already clustered inline is returned unchanged."""
    survey = fold_store.get(conn, key)
    if survey["state"] == "clustered":
        return json_safe(fold_store.detail(conn, key))
    return json_safe(_cluster(conn, key))
