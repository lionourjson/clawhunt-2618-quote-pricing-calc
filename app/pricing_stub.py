"""价格规则计算接口桩（内置 5 条虚构规则，模拟 S5-DOC POST /api/pricing/calculate）。"""

from dataclasses import dataclass
from typing import Any
import uuid

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel, Field


@dataclass(frozen=True)
class FictionalPriceRule:
    """以整型分为单位的虚构价格规则。"""

    rule_id: str
    rule_version: str
    product_code: str
    unit_price_fen: int
    discount_rate_bp: int  # 基点（例如 500 表示 5%）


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


class LineItemInput(BaseModel):
    """报价明细行输入模型。"""

    product_code: str
    quantity: int = Field(..., ge=1)
    unit: str
    term_months: int | None = Field(default=1, ge=1)
    start_date: str


class CalculateRequest(BaseModel):
    """POST /api/pricing/calculate 请求体模型。"""

    site_id: uuid.UUID
    member_tier: str = "standard"
    line_items: list[LineItemInput] = Field(..., min_length=1)


def calculate_pricing_stub(request_payload: dict[str, Any]) -> dict[str, Any]:
    """模拟 S5-DOC 价格规则计算逻辑，返回整型分明细与汇总。"""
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
    tax_fen = (taxable * 600) // 10000  # 6% 增值税（整型分）
    total_fen = taxable + tax_fen

    return {
        "rule_version": "v2026.12",
        "lines": calc_lines,
        "subtotal_sum_fen": sum_subtotal,
        "discount_fen": total_discount,
        "tax_fen": tax_fen,
        "total_fen": total_fen,
    }


pricing_stub_router = APIRouter()


@pricing_stub_router.post("/api/pricing/calculate")
def pricing_calculate_stub_endpoint(payload: CalculateRequest) -> dict[str, Any]:
    """价格规则计算接口桩路由（POST /api/pricing/calculate）。"""
    return calculate_pricing_stub(payload.model_dump(mode="json"))


def create_pricing_stub_app() -> FastAPI:
    """构造仅挂载价格规则计算接口桩的独立 FastAPI 应用，供客户端默认 ASGI 传输使用。"""
    stub_app = FastAPI(title="Pricing Stub App", version="0.1.0")
    stub_app.include_router(pricing_stub_router)
    return stub_app
