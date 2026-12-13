"""Pricing calculation stub with 5 fictional rules (S5-DOC quote pricing stub)."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FictionalPriceRule:
    """Fictional pricing rule in integer fen."""

    rule_id: str
    rule_version: str
    product_code: str
    unit_price_fen: int
    discount_rate_bp: int  # basis points (e.g. 500 = 5%)


RULES: dict[str, FictionalPriceRule] = {
    "WS-OPEN": FictionalPriceRule("RULE-WS-01", "v2026.12", "WS-OPEN", 150000, 500),
    "PO-IND": FictionalPriceRule("RULE-PO-02", "v2026.12", "PO-IND", 420000, 800),
    "MR-HOUR": FictionalPriceRule("RULE-MR-03", "v2026.12", "MR-HOUR", 30000, 0),
    "REG-ADDR": FictionalPriceRule("RULE-REG-04", "v2026.12", "REG-ADDR", 80000, 0),
    "SVC-PACK": FictionalPriceRule("RULE-SVC-05", "v2026.12", "SVC-PACK", 250000, 1000),
}

TIER_DISCOUNT_BP: dict[str, int] = {
    "standard": 0,
    "silver": 300,
    "gold": 500,
    "diamond": 1000,
}


def calculate_pricing_stub(request_payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate POST /api/pricing/calculate returning integer-fen breakdown."""
    tier = request_payload.get("member_tier", "standard")
    tier_bp = TIER_DISCOUNT_BP.get(tier, 0)
    calc_lines: list[dict[str, Any]] = []
    sum_subtotal = 0
    total_discount = 0

    for item in request_payload["line_items"]:
        code = item["product_code"]
        rule = RULES[code]
        qty = int(item["quantity"])
        months = int(item.get("term_months") or 1)
        unit_price_fen = rule.unit_price_fen
        subtotal_fen = unit_price_fen * qty * months
        line_bp = max(rule.discount_rate_bp, tier_bp)
        line_discount_fen = (subtotal_fen * line_bp) // 10000

        calc_lines.append(
            {
                "product_code": code,
                "quantity": qty,
                "term_months": months,
                "unit_price_fen": unit_price_fen,
                "subtotal_fen": subtotal_fen,
                "rule_id": rule.rule_id,
                "rule_version": rule.rule_version,
                "standard_discount_fen": line_discount_fen,
            }
        )
        sum_subtotal += subtotal_fen
        total_discount += line_discount_fen

    taxable = sum_subtotal - total_discount
    tax_fen = (taxable * 600) // 10000  # 6% VAT in integer fen
    total_fen = taxable + tax_fen

    return {
        "rule_version": "v2026.12",
        "lines": calc_lines,
        "subtotal_sum_fen": sum_subtotal,
        "discount_fen": total_discount,
        "tax_fen": tax_fen,
        "total_fen": total_fen,
    }
