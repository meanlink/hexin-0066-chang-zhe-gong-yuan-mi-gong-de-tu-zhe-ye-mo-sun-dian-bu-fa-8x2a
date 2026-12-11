from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import fold_store, maps, surveys
from domain.contracts import SurveyInput

router=APIRouter(tags=["Information desks and crease surveys"])


@router.get("/desks")
def desks(_user=Depends(allow())):
    with transaction() as conn:
        return maps.desk_list(conn)


@router.post("/desks/{desk_id}/surveys",status_code=202)
def survey(desk_id:int,body:SurveyInput,_user=Depends(allow("operator"))):
    with transaction() as conn:
        return surveys.record(conn,desk_id,body)


@router.get("/fold-surveys/{key}")
def readings(key:int,_user=Depends(allow())):
    with transaction() as conn:
        return fold_store.detail(conn,key)


@router.get("/fold-surveys/{key}/sample")
def retained_sample(key:int,_user=Depends(allow())):
    """The one physical copy this survey retains for the paper mill (or null)."""
    with transaction() as conn:
        fold_store.get(conn,key)
        return {"survey_id": key, "sample": fold_store.sample(conn,key)}
