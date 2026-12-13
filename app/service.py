"""Pricing calculation client, consistency validator, and sai_quote_calc persistence."""

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SaiQuoteCalc
from app.pricing_stub import calculate_pricing_stub


class PricingInconsistentError(ValueError):
    """Raised when pricing result fails arithmetic or integer-fen consistency checks."""

    code = "PRICING_INCONSISTENT"


def _ensure_int_fen(result: dict[str, Any]) -> None:
    for key in ("subtotal_sum_fen", "discount_fen", "tax_fen", "total_fen"):
        val = result.get(key)
        if not isinstance(val, int) or isinstance(val, bool):
            raise PricingInconsistentError(f"Field {key} must be an integer in fen, got {type(val).__name__}")
    for line in result.get("lines", []):
        for key in ("unit_price_fen", "subtotal_fen", "standard_discount_fen"):
            val = line.get(key)
            if not isinstance(val, int) or isinstance(val, bool):
                raise PricingInconsistentError(f"Line field {key} must be an integer in fen")


def verify_pricing_consistency(result: dict[str, Any]) -> None:
    """Verify integer-fen types and exact arithmetic: sum(subtotals) - discount + tax == total."""
    _ensure_int_fen(result)
    line_sum = sum(line["subtotal_fen"] for line in result["lines"])
    expected_total = line_sum - result["discount_fen"] + result["tax_fen"]
    if expected_total != result["total_fen"] or line_sum != result["subtotal_sum_fen"]:
        raise PricingInconsistentError(
            f"PRICING_INCONSISTENT: line_sum={line_sum}, discount={result['discount_fen']}, "
            f"tax={result['tax_fen']}, total={result['total_fen']}"
        )


def compute_checksum(request_json: dict[str, Any], result_json: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 checksum for persisted pricing snapshot."""
    blob = json.dumps({"request": request_json, "result": result_json}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def calculate_and_persist_quote(
    db: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    task_id: uuid.UUID,
    operator_id: uuid.UUID,
    request_payload: dict[str, Any],
    pricing_fn: Callable[[dict[str, Any]], dict[str, Any]] = calculate_pricing_stub,
) -> SaiQuoteCalc:
    """Call pricing service, validate consistency, and persist a new sai_quote_calc snapshot."""
    result = pricing_fn(request_payload)
    verify_pricing_consistency(result)

    record = SaiQuoteCalc(
        org_id=org_id,
        site_id=site_id,
        task_id=task_id,
        request_json=request_payload,
        result_json=result,
        rule_version=str(result["rule_version"]),
        calculated_at=datetime.now(timezone.utc),
        checksum=compute_checksum(request_payload, result),
        created_by=operator_id,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def list_quote_calcs(db: Session, *, task_id: uuid.UUID) -> list[SaiQuoteCalc]:
    """List all persisted pricing calculation records for a quote task in chronological order."""
    return list(
        db.scalars(
            select(SaiQuoteCalc)
            .where(SaiQuoteCalc.task_id == task_id, SaiQuoteCalc.deleted_at.is_(None))
            .order_by(SaiQuoteCalc.calculated_at.asc(), SaiQuoteCalc.created_at.asc())
        )
    )
