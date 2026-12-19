"""报价金额计算服务：HTTP 客户端调用、一致性校验、结果固化与 PRICING_INCONSISTENT 留痕。"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CALC_STATUS_INCONSISTENT, CALC_STATUS_VALID, SaiQuoteCalc
from app.pricing_client import PricingClient

logger = logging.getLogger("app.pricing")


class PricingInconsistentError(ValueError):
    """价格计算结果未通过整型分类型或算术一致性校验时抛出的异常。"""

    code = "PRICING_INCONSISTENT"

    def __init__(self, message: str, *, calc_id: uuid.UUID | None = None) -> None:
        super().__init__(message)
        self.calc_id = calc_id


def _ensure_int_fen(result: dict[str, Any]) -> None:
    for key in ("subtotal_sum_fen", "discount_fen", "tax_fen", "total_fen"):
        val = result.get(key)
        if not isinstance(val, int) or isinstance(val, bool):
            raise PricingInconsistentError(
                f"Field {key} must be an integer in fen, got {type(val).__name__}"
            )
    for line in result.get("lines", []):
        for key in ("unit_price_fen", "subtotal_fen", "standard_discount_fen"):
            val = line.get(key)
            if not isinstance(val, int) or isinstance(val, bool):
                raise PricingInconsistentError(
                    f"Line field {key} must be an integer in fen"
                )


def verify_pricing_consistency(result: dict[str, Any]) -> None:
    """校验所有金额字段为整型分且满足 sum(subtotal_fen) - discount_fen + tax_fen == total_fen。"""
    _ensure_int_fen(result)
    line_sum = sum(line["subtotal_fen"] for line in result["lines"])
    expected_total = line_sum - result["discount_fen"] + result["tax_fen"]
    if expected_total != result["total_fen"] or line_sum != result["subtotal_sum_fen"]:
        raise PricingInconsistentError(
            f"PRICING_INCONSISTENT: line_sum={line_sum}, discount={result['discount_fen']}, "
            f"tax={result['tax_fen']}, total={result['total_fen']}"
        )


def compute_checksum(request_json: dict[str, Any], result_json: dict[str, Any]) -> str:
    """计算请求与结果的确定性 SHA-256 校验和。"""
    blob = json.dumps(
        {"request": request_json, "result": result_json},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def calculate_and_persist_quote(
    db: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    task_id: uuid.UUID,
    operator_id: uuid.UUID,
    request_payload: dict[str, Any],
    pricing_client: PricingClient | None = None,
) -> SaiQuoteCalc:
    """通过 HTTP 客户端调用价格计算接口、执行一致性校验并持久化快照。

    若校验失败（PRICING_INCONSISTENT）：
    1. 落库一条 status='PRICING_INCONSISTENT'、review_ready=False 的审计记录；
    2. 输出包含 task_id、rule_version、request_json、result_json 的结构化 JSON 日志；
    3. 抛出 PricingInconsistentError 拒绝该次报价，不进入复核且不被有效报价查询读取。
    """
    client = pricing_client or PricingClient.from_env()
    result = client.calculate(request_payload)
    rule_version = str(result.get("rule_version") or "unknown")
    calc_time = datetime.now(timezone.utc)
    checksum = compute_checksum(request_payload, result)

    try:
        verify_pricing_consistency(result)
    except PricingInconsistentError as exc:
        rejected_record = SaiQuoteCalc(
            org_id=org_id,
            site_id=site_id,
            task_id=task_id,
            request_json=request_payload,
            result_json=result,
            rule_version=rule_version,
            calculated_at=calc_time,
            checksum=checksum,
            status=CALC_STATUS_INCONSISTENT,
            error_code=exc.code,
            error_message=str(exc)[:512],
            review_ready=False,
            created_by=operator_id,
        )
        db.add(rejected_record)
        db.commit()
        db.refresh(rejected_record)

        log_payload = {
            "event": CALC_STATUS_INCONSISTENT,
            "error_code": exc.code,
            "calc_id": str(rejected_record.id),
            "task_id": str(task_id),
            "org_id": str(org_id),
            "site_id": str(site_id),
            "rule_version": rule_version,
            "review_ready": False,
            "message": str(exc),
            "request_json": request_payload,
            "result_json": result,
        }
        logger.warning(json.dumps(log_payload, ensure_ascii=False, sort_keys=True))

        exc.calc_id = rejected_record.id
        raise

    record = SaiQuoteCalc(
        org_id=org_id,
        site_id=site_id,
        task_id=task_id,
        request_json=request_payload,
        result_json=result,
        rule_version=rule_version,
        calculated_at=calc_time,
        checksum=checksum,
        status=CALC_STATUS_VALID,
        error_code=None,
        error_message=None,
        review_ready=True,
        created_by=operator_id,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_quote_calcs(db: Session, *, task_id: uuid.UUID) -> list[SaiQuoteCalc]:
    """按时间顺序返回指定任务的有效报价计算快照（自动过滤 PRICING_INCONSISTENT 与软删除记录）。"""
    return list(
        db.scalars(
            select(SaiQuoteCalc)
            .where(
                SaiQuoteCalc.task_id == task_id,
                SaiQuoteCalc.status == CALC_STATUS_VALID,
                SaiQuoteCalc.review_ready.is_(True),
                SaiQuoteCalc.deleted_at.is_(None),
            )
            .order_by(SaiQuoteCalc.calculated_at.asc(), SaiQuoteCalc.created_at.asc())
        )
    )


def list_inconsistent_quote_calcs(db: Session, *, task_id: uuid.UUID) -> list[SaiQuoteCalc]:
    """按时间顺序返回指定任务的 PRICING_INCONSISTENT 拒绝留痕记录（仅用于审计排查，不作为有效报价）。"""
    return list(
        db.scalars(
            select(SaiQuoteCalc)
            .where(
                SaiQuoteCalc.task_id == task_id,
                SaiQuoteCalc.status == CALC_STATUS_INCONSISTENT,
                SaiQuoteCalc.deleted_at.is_(None),
            )
            .order_by(SaiQuoteCalc.calculated_at.asc(), SaiQuoteCalc.created_at.asc())
        )
    )
