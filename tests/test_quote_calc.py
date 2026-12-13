"""Tests for programmatic quote pricing calculation, consistency, immutability, and integer fen."""

import os
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import get_session_factory
from app.main import app
from app.pricing_stub import calculate_pricing_stub
from app.service import PricingInconsistentError, calculate_and_persist_quote, list_quote_calcs

ORG_ID = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
SITE_ID = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
OP_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")


@pytest.fixture(autouse=True)
def setup_db():
    assert os.getenv("DATABASE_URL"), "DATABASE_URL must be set"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    session_factory = get_session_factory()
    with session_factory() as db:
        db.execute(text("TRUNCATE TABLE sai_quote_calc"))
        db.commit()


TEN_CASES = [
    ("standard", [{"product_code": "WS-OPEN", "quantity": 5, "unit": "工位每月", "term_months": 12, "start_date": "2026-12-15"}]),
    ("gold", [{"product_code": "WS-OPEN", "quantity": 10, "unit": "工位每月", "term_months": 6, "start_date": "2026-12-20"}]),
    ("standard", [{"product_code": "PO-IND", "quantity": 1, "unit": "间每月", "term_months": 12, "start_date": "2027-01-01"}]),
    ("diamond", [{"product_code": "PO-IND", "quantity": 2, "unit": "间每月", "term_months": 24, "start_date": "2027-01-01"}]),
    ("standard", [{"product_code": "MR-HOUR", "quantity": 20, "unit": "小时", "term_months": 1, "start_date": "2026-12-18"}]),
    ("silver", [{"product_code": "MR-HOUR", "quantity": 8, "unit": "小时", "term_months": 1, "start_date": "2026-12-19"}]),
    ("standard", [{"product_code": "REG-ADDR", "quantity": 1, "unit": "次", "term_months": 12, "start_date": "2026-12-15"}]),
    ("gold", [{"product_code": "SVC-PACK", "quantity": 1, "unit": "次", "term_months": 1, "start_date": "2026-12-15"}]),
    (
        "diamond",
        [
            {"product_code": "WS-OPEN", "quantity": 6, "unit": "工位每月", "term_months": 12, "start_date": "2027-01-01"},
            {"product_code": "REG-ADDR", "quantity": 1, "unit": "次", "term_months": 12, "start_date": "2027-01-01"},
        ],
    ),
    (
        "silver",
        [
            {"product_code": "PO-IND", "quantity": 1, "unit": "间每月", "term_months": 6, "start_date": "2027-01-01"},
            {"product_code": "MR-HOUR", "quantity": 10, "unit": "小时", "term_months": 1, "start_date": "2027-01-01"},
            {"product_code": "SVC-PACK", "quantity": 1, "unit": "次", "term_months": 1, "start_date": "2027-01-01"},
        ],
    ),
]


def test_ten_cases_match_stub_and_all_amounts_are_integers():
    client = TestClient(app)
    session_factory = get_session_factory()

    for idx, (tier, items) in enumerate(TEN_CASES):
        task_id = uuid.uuid4()
        stub_res = client.post(
            "/api/pricing/calculate",
            json={"site_id": str(SITE_ID), "member_tier": tier, "line_items": items},
        )
        assert stub_res.status_code == 200
        expected = stub_res.json()

        api_res = client.post(
            f"/api/sai/quotes/{task_id}/calculate",
            json={
                "org_id": str(ORG_ID),
                "site_id": str(SITE_ID),
                "operator_id": str(OP_ID),
                "member_tier": tier,
                "line_items": items,
            },
        )
        assert api_res.status_code == 200, f"Case {idx} failed"
        body = api_res.json()
        assert body["result"] == expected
        assert body["review_ready"] is True

        with session_factory() as db:
            rows = list_quote_calcs(db, task_id=task_id)
            assert len(rows) == 1
            rj = rows[0].result_json
            for key in ("subtotal_sum_fen", "discount_fen", "tax_fen", "total_fen"):
                assert isinstance(rj[key], int) and not isinstance(rj[key], bool)
            for line in rj["lines"]:
                for key in ("unit_price_fen", "subtotal_fen", "standard_discount_fen"):
                    assert isinstance(line[key], int) and not isinstance(line[key], bool)


def test_inconsistent_pricing_raises_and_does_not_persist():
    session_factory = get_session_factory()
    task_id = uuid.uuid4()
    req = {
        "site_id": str(SITE_ID),
        "member_tier": "standard",
        "line_items": [{"product_code": "WS-OPEN", "quantity": 2, "unit": "工位每月", "term_months": 1, "start_date": "2026-12-15"}],
    }

    def broken_stub(payload):
        res = calculate_pricing_stub(payload)
        res["total_fen"] += 100  # deliberate inconsistency
        return res

    with session_factory() as db:
        with pytest.raises(PricingInconsistentError) as exc_info:
            calculate_and_persist_quote(
                db,
                org_id=ORG_ID,
                site_id=SITE_ID,
                task_id=task_id,
                operator_id=OP_ID,
                request_payload=req,
                pricing_fn=broken_stub,
            )
        assert exc_info.value.code == "PRICING_INCONSISTENT"
        assert list_quote_calcs(db, task_id=task_id) == []


def test_modifying_quantity_creates_new_calc_record_preserving_old():
    client = TestClient(app)
    session_factory = get_session_factory()
    task_id = uuid.uuid4()

    r1 = client.post(
        f"/api/sai/quotes/{task_id}/calculate",
        json={
            "org_id": str(ORG_ID),
            "site_id": str(SITE_ID),
            "operator_id": str(OP_ID),
            "member_tier": "standard",
            "line_items": [{"product_code": "WS-OPEN", "quantity": 3, "unit": "工位每月", "term_months": 12, "start_date": "2026-12-15"}],
        },
    )
    assert r1.status_code == 200

    r2 = client.post(
        f"/api/sai/quotes/{task_id}/calculate",
        json={
            "org_id": str(ORG_ID),
            "site_id": str(SITE_ID),
            "operator_id": str(OP_ID),
            "member_tier": "standard",
            "line_items": [{"product_code": "WS-OPEN", "quantity": 5, "unit": "工位每月", "term_months": 12, "start_date": "2026-12-15"}],
        },
    )
    assert r2.status_code == 200
    assert r1.json()["calc_id"] != r2.json()["calc_id"]

    with session_factory() as db:
        rows = list_quote_calcs(db, task_id=task_id)
        assert len(rows) == 2
        assert rows[0].result_json["total_fen"] != rows[1].result_json["total_fen"]
