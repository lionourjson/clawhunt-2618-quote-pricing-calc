"""FastAPI app exposing pricing stub and quote calculation endpoints."""

import uuid
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.pricing_stub import calculate_pricing_stub
from app.service import PricingInconsistentError, calculate_and_persist_quote, list_quote_calcs

app = FastAPI(title="ClawHunt #2618 Quote Pricing Calc API", version="0.1.0")


class LineItemInput(BaseModel):
    product_code: str
    quantity: int = Field(..., ge=1)
    unit: str
    term_months: int | None = Field(default=1, ge=1)
    start_date: str


class CalculateRequest(BaseModel):
    site_id: uuid.UUID
    member_tier: str = "standard"
    line_items: list[LineItemInput] = Field(..., min_length=1)


class QuoteCalcTriggerRequest(BaseModel):
    org_id: uuid.UUID
    site_id: uuid.UUID
    operator_id: uuid.UUID
    member_tier: str = "standard"
    line_items: list[LineItemInput] = Field(..., min_length=1)


@app.post("/api/pricing/calculate")
def pricing_calculate_stub(payload: CalculateRequest) -> dict[str, Any]:
    """Pricing calculation stub endpoint simulating S5-DOC quote pricing engine."""
    return calculate_pricing_stub(payload.model_dump(mode="json"))


@app.post("/api/sai/quotes/{task_id}/calculate")
def trigger_quote_calculation(
    task_id: uuid.UUID,
    payload: QuoteCalcTriggerRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Calculate quote pricing, verify consistency, and persist a new sai_quote_calc record."""
    req_data = {
        "site_id": str(payload.site_id),
        "member_tier": payload.member_tier,
        "line_items": [item.model_dump(mode="json") for item in payload.line_items],
    }
    try:
        rec = calculate_and_persist_quote(
            db,
            org_id=payload.org_id,
            site_id=payload.site_id,
            task_id=task_id,
            operator_id=payload.operator_id,
            request_payload=req_data,
        )
    except PricingInconsistentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error_code": exc.code, "message": str(exc)},
        ) from exc

    return {
        "calc_id": str(rec.id),
        "task_id": str(rec.task_id),
        "rule_version": rec.rule_version,
        "checksum": rec.checksum,
        "result": rec.result_json,
        "review_ready": True,
    }


@app.get("/api/sai/quotes/{task_id}/calculations")
def get_quote_calculations(task_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return all calculation snapshots for a quote task."""
    rows = list_quote_calcs(db, task_id=task_id)
    return {
        "task_id": str(task_id),
        "count": len(rows),
        "items": [
            {
                "id": str(r.id),
                "rule_version": r.rule_version,
                "checksum": r.checksum,
                "result_json": r.result_json,
            }
            for r in rows
        ],
    }
