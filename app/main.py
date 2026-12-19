"""FastAPI 应用：暴露价格规则计算接口桩与报价计算固化接口。"""

import uuid
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.pricing_client import PricingClient, PricingClientError
from app.pricing_stub import LineItemInput, pricing_stub_router
from app.service import (
    PricingInconsistentError,
    calculate_and_persist_quote,
    list_quote_calcs,
)

app = FastAPI(title="ClawHunt #2618 Quote Pricing Calc API", version="0.2.0")
app.include_router(pricing_stub_router)


class QuoteCalcTriggerRequest(BaseModel):
    """触发报价计算接口的请求体模型。"""

    org_id: uuid.UUID
    site_id: uuid.UUID
    operator_id: uuid.UUID
    member_tier: str = "standard"
    line_items: list[LineItemInput] = Field(..., min_length=1)


def get_pricing_client() -> PricingClient:
    """FastAPI 依赖：按环境变量创建价格规则计算 HTTP 客户端。"""
    return PricingClient.from_env()


@app.post("/api/sai/quotes/{task_id}/calculate")
def trigger_quote_calculation(
    task_id: uuid.UUID,
    payload: QuoteCalcTriggerRequest,
    db: Session = Depends(get_db),
    pricing_client: PricingClient = Depends(get_pricing_client),
) -> dict[str, Any]:
    """通过 HTTP 客户端调用价格计算接口、校验一致性并固化快照。"""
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
            pricing_client=pricing_client,
        )
    except PricingInconsistentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error_code": exc.code,
                "calc_id": str(exc.calc_id) if exc.calc_id else None,
                "review_ready": False,
                "message": str(exc),
            },
        ) from exc
    except PricingClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"error_code": "PRICING_UPSTREAM_ERROR", "message": str(exc)},
        ) from exc

    return {
        "calc_id": str(rec.id),
        "task_id": str(rec.task_id),
        "status": rec.status,
        "rule_version": rec.rule_version,
        "checksum": rec.checksum,
        "result": rec.result_json,
        "review_ready": rec.review_ready,
    }


@app.get("/api/sai/quotes/{task_id}/calculations")
def get_quote_calculations(task_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    """返回指定任务的全部有效报价计算快照（不含 PRICING_INCONSISTENT 拒绝记录）。"""
    rows = list_quote_calcs(db, task_id=task_id)
    return {
        "task_id": str(task_id),
        "count": len(rows),
        "items": [
            {
                "id": str(r.id),
                "status": r.status,
                "rule_version": r.rule_version,
                "checksum": r.checksum,
                "review_ready": r.review_ready,
                "result_json": r.result_json,
            }
            for r in rows
        ],
    }
