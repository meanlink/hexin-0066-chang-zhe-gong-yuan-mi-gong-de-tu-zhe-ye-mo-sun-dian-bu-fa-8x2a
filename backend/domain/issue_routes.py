from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import fold_store, issue_store, supplement
from domain.contracts import DispatchInput, IssueInput

router=APIRouter(tags=["Edition-specific replacement pages"])


def _open(conn, body, user_id, desk_id=None):
    if body.survey_id is not None:
        survey = fold_store.get(conn, body.survey_id)
        if desk_id is not None and survey["desk_id"] != desk_id:
            raise DomainError(409, "This crease inspection belongs to another information desk")
        if body.edition_id is not None and body.edition_id != survey["edition_id"]:
            raise DomainError(409, "The survey was recorded for a different map edition")
        if body.group_ids:
            shared = set(supplement.shared_group_ids(conn, [body.survey_id]))
            if set(body.group_ids) != shared:
                raise DomainError(
                    422,
                    "A ticket opened from a survey number must cover exactly that survey's shared wear groups",
                )
        return supplement.hold_for_survey(conn, survey["desk_id"], body.survey_id, user_id)
    if body.edition_id is None or not body.group_ids:
        raise DomainError(422, "Provide survey_id, or edition_id together with group_ids")
    return supplement.hold(conn, desk_id, body, user_id)


@router.post("/desks/{desk_id}/replacement-tickets",status_code=201)
def hold(desk_id:int,body:IssueInput,user=Depends(allow("operator"))):
    """Open a replacement ticket for the originals a volunteer brings.

    With `survey_id` the ticket holds exactly the shared-damage originals other
    than the copy retained for the paper mill; a retried request returns the
    ticket already opened for that survey instead of deducting stock twice.
    """
    with transaction() as conn:
        return _open(conn, body, user["id"], desk_id)


@router.post("/desks/{desk_id}/fold-surveys/{survey_id}/replacement-tickets",status_code=201)
def hold_sample_at_desk(desk_id:int,survey_id:int,user=Depends(allow("operator"))):
    """Same as opening with `survey_id`, with the desk in the path."""
    with transaction() as conn:
        return _open(conn, IssueInput(survey_id=survey_id), user["id"], desk_id)


@router.post("/fold-surveys/{survey_id}/replacement-tickets",status_code=201)
def hold_sample(survey_id:int,user=Depends(allow("operator"))):
    """Open the ticket from a survey number; the desk comes from the survey."""
    with transaction() as conn:
        return _open(conn, IssueInput(survey_id=survey_id), user["id"])


@router.post("/desks/{desk_id}/surveys/{survey_id}/replacement-tickets",status_code=201)
def hold_sample_route(desk_id:int,survey_id:int,user=Depends(allow("operator"))):
    """Alias matching the survey route shape `POST /desks/{id}/surveys`."""
    with transaction() as conn:
        return _open(conn, IssueInput(survey_id=survey_id), user["id"], desk_id)


@router.get("/replacement-tickets/{key}")
def ticket(key:int,_user=Depends(allow())):
    with transaction() as conn:
        return issue_store.detail(conn,key)


@router.get("/fold-surveys/{key}/replacement-ticket")
def survey_ticket(key:int,_user=Depends(allow())):
    with transaction() as conn:
        return issue_store.detail(conn, issue_store.by_survey(conn,key)["id"])


@router.post("/replacement-tickets/{key}/dispatch")
def send(key:int,body:DispatchInput,user=Depends(allow("admin"))):
    with transaction() as conn:
        return supplement.dispatch(conn,key,body,user["id"])
