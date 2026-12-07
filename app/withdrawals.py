from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from psycopg import Connection
from psycopg.rows import DictRow
from pydantic import BaseModel, ConfigDict, Field

from app.auth import Actor, require_role
from app.db import connect

router = APIRouter(prefix="/withdrawals")
MAX_BIGINT = 2**63 - 1
WithdrawalId = Annotated[int, Path(gt=0, le=MAX_BIGINT)]
Decision = Literal["approved", "rejected"]
Client = Annotated[Actor, Depends(require_role("client"))]
Operator = Annotated[Actor, Depends(require_role("operator"))]
Reader = Annotated[Actor, Depends(require_role("client", "operator"))]


class WithdrawalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_cents: Annotated[int, Field(strict=True, gt=0, le=MAX_BIGINT)]


class WithdrawalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision


class Withdrawal(BaseModel):
    id: int
    owner_id: int
    amount_cents: int
    status: Literal["pending", "approved", "rejected"]
    created_at: datetime


def _audit(
    conn: Connection[DictRow], actor_id: int, withdrawal_id: int,
    action: str, previous_status: str | None, new_status: str,
) -> None:
    conn.execute(
        "INSERT INTO public.audit_events "
        "(actor_id, withdrawal_id, action, previous_status, new_status) "
        "VALUES (%s, %s, %s, %s, %s)",
        (actor_id, withdrawal_id, action, previous_status, new_status),
    )


@router.post("", status_code=201, response_model=Withdrawal)
def create_withdrawal(body: WithdrawalCreate, actor: Client):
    with connect() as conn:
        withdrawal = conn.execute(
            "INSERT INTO public.withdrawals (owner_id, amount_cents, status) "
            "VALUES (%s, %s, 'pending') RETURNING *", (actor.id, body.amount_cents),
        ).fetchone()
        _audit(conn, actor.id, withdrawal["id"], "created", None, "pending")
    return withdrawal


@router.get("", response_model=list[Withdrawal])
def list_withdrawals(actor: Operator, status: Literal["pending"]):
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM public.withdrawals WHERE status = %s ORDER BY id", (status,),
        ).fetchall()


@router.get("/{id}", response_model=Withdrawal)
def get_withdrawal(id: WithdrawalId, actor: Reader):
    with connect() as conn:
        if actor.role == "client":
            withdrawal = conn.execute(
                "SELECT * FROM public.withdrawals WHERE id = %s AND owner_id = %s", (id, actor.id),
            ).fetchone()
        else:
            withdrawal = conn.execute(
                "SELECT * FROM public.withdrawals WHERE id = %s", (id,),
            ).fetchone()
    if withdrawal is None:
        raise HTTPException(404, detail="Withdrawal not found")
    return withdrawal


@router.post("/{id}/decision", response_model=Withdrawal)
def decide_withdrawal(id: WithdrawalId, body: WithdrawalDecision, actor: Operator):
    with connect() as conn:
        withdrawal = conn.execute(
            "UPDATE public.withdrawals SET status = %s "
            "WHERE id = %s AND status = 'pending' RETURNING *", (body.decision, id),
        ).fetchone()
        if withdrawal is None:
            exists = conn.execute("SELECT 1 FROM public.withdrawals WHERE id = %s", (id,)).fetchone()
            if exists is None:
                raise HTTPException(404, detail="Withdrawal not found")
            raise HTTPException(409, detail="Withdrawal already decided")
        _audit(conn, actor.id, id, body.decision, "pending", body.decision)
    return withdrawal
