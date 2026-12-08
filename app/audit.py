from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import sql
from pydantic import AwareDatetime, BaseModel, BeforeValidator

from app.auth import Actor, require_role
from app.db import connect

router = APIRouter(prefix="/audit-events")
Auditor = Annotated[Actor, Depends(require_role("auditor"))]
AuditDate = Annotated[AwareDatetime, BeforeValidator(datetime.fromisoformat)]
MAX_BIGINT = 2**63 - 1


class AuditEvent(BaseModel):
    id: int
    actor_id: int
    withdrawal_id: int
    action: str
    previous_status: str | None
    new_status: str
    created_at: AwareDatetime


@router.get("", response_model=list[AuditEvent])
def list_audit_events(
    auditor: Auditor,
    actor_id: Annotated[int | None, Query(gt=0, le=MAX_BIGINT)] = None,
    start: Annotated[AuditDate | None, Query(description="Inclusive lower bound")] = None,
    end: Annotated[AuditDate | None, Query(description="Exclusive upper bound")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_BIGINT)] = 0,
):
    if start is not None and end is not None and start >= end:
        raise HTTPException(422, detail="start must be before end")

    predicates = []
    params = []
    for predicate, value in (
        (sql.SQL("actor_id = %s"), actor_id),
        (sql.SQL("created_at >= %s"), start),
        (sql.SQL("created_at < %s"), end),
    ):
        if value is not None:
            predicates.append(predicate)
            params.append(value)

    query = sql.SQL(
        "SELECT id, actor_id, withdrawal_id, action, previous_status, new_status, created_at "
        "FROM public.audit_events"
    )
    if predicates:
        query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(predicates)
    query += sql.SQL(" ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s")
    with connect() as conn:
        return conn.execute(query, (*params, limit, offset)).fetchall()
