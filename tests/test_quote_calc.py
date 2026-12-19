"""报价金额程序化计算、HTTP 客户端调用、一致性校验留痕、不可变快照与整型分测试。"""

import json
import logging
import os
import subprocess
import sys
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import get_session_factory
from app.main import app, get_pricing_client
from app.models import CALC_STATUS_INCONSISTENT, CALC_STATUS_VALID
from app.pricing_client import PricingClient, PricingClientError
from app.pricing_stub import calculate_pricing_stub
from app.service import (
    PricingInconsistentError,
    calculate_and_persist_quote,
    list_inconsistent_quote_calcs,
    list_quote_calcs,
)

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
    yield
    app.dependency_overrides.clear()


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


def test_ten_cases_match_stub_and_all_amounts_are_integers(monkeypatch):
    monkeypatch.delenv("PRICING_API_BASE_URL", raising=False)
    monkeypatch.delenv("PRICING_API_URL", raising=False)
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
        assert body["status"] == CALC_STATUS_VALID
        assert body["review_ready"] is True

        with session_factory() as db:
            rows = list_quote_calcs(db, task_id=task_id)
            assert len(rows) == 1
            assert rows[0].status == CALC_STATUS_VALID
            assert rows[0].review_ready is True
            rj = rows[0].result_json
            for key in ("subtotal_sum_fen", "discount_fen", "tax_fen", "total_fen"):
                assert isinstance(rj[key], int) and not isinstance(rj[key], bool)
            for line in rj["lines"]:
                for key in ("unit_price_fen", "subtotal_fen", "standard_discount_fen"):
                    assert isinstance(line[key], int) and not isinstance(line[key], bool)


def test_pricing_client_reads_env_and_calls_post_pricing_calculate(monkeypatch):
    monkeypatch.setenv("PRICING_API_BASE_URL", "https://pricing-service.example.internal")
    monkeypatch.setenv("PRICING_API_TIMEOUT_SECONDS", "4.5")

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=calculate_pricing_stub(captured["body"]))

    pricing_client = PricingClient.from_env(transport=httpx.MockTransport(handler))
    assert pricing_client.base_url == "https://pricing-service.example.internal"
    assert pricing_client.timeout_seconds == 4.5
    assert pricing_client.using_inprocess_stub is False

    req_payload = {
        "site_id": str(SITE_ID),
        "member_tier": "gold",
        "line_items": [
            {"product_code": "WS-OPEN", "quantity": 4, "unit": "工位每月", "term_months": 6, "start_date": "2026-12-20"}
        ],
    }
    session_factory = get_session_factory()
    task_id = uuid.uuid4()
    with session_factory() as db:
        rec = calculate_and_persist_quote(
            db,
            org_id=ORG_ID,
            site_id=SITE_ID,
            task_id=task_id,
            operator_id=OP_ID,
            request_payload=req_payload,
            pricing_client=pricing_client,
        )

    assert captured["method"] == "POST"
    assert captured["url"] == "https://pricing-service.example.internal/api/pricing/calculate"
    assert captured["body"] == req_payload
    assert rec.status == CALC_STATUS_VALID
    assert rec.result_json == calculate_pricing_stub(req_payload)

    # 非 200 响应应抛出 PricingClientError
    err_client = PricingClient(
        base_url="https://pricing-service.example.internal",
        timeout_seconds=2.0,
        transport=httpx.MockTransport(lambda req: httpx.Response(503, text="upstream down")),
    )
    with pytest.raises(PricingClientError):
        err_client.calculate(req_payload)


def test_inconsistent_pricing_records_audit_logs_and_blocks_review(caplog):
    session_factory = get_session_factory()
    task_id = uuid.uuid4()
    line_items = [
        {"product_code": "WS-OPEN", "quantity": 2, "unit": "工位每月", "term_months": 1, "start_date": "2026-12-15"}
    ]

    def broken_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/pricing/calculate"
        payload = json.loads(request.content.decode("utf-8"))
        res = calculate_pricing_stub(payload)
        res["total_fen"] += 100  # 故意篡改总价 100 分制造不一致
        return httpx.Response(200, json=res)

    broken_client = PricingClient(
        base_url="https://pricing-service.example.internal",
        timeout_seconds=5.0,
        transport=httpx.MockTransport(broken_handler),
    )
    app.dependency_overrides[get_pricing_client] = lambda: broken_client

    client = TestClient(app)
    with caplog.at_level(logging.WARNING, logger="app.pricing"):
        resp = client.post(
            f"/api/sai/quotes/{task_id}/calculate",
            json={
                "org_id": str(ORG_ID),
                "site_id": str(SITE_ID),
                "operator_id": str(OP_ID),
                "member_tier": "standard",
                "line_items": line_items,
            },
        )

    # 1. 接口返回 422 拒绝，明确不进入复核
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["error_code"] == "PRICING_INCONSISTENT"
    assert detail["review_ready"] is False
    assert detail["calc_id"] is not None

    # 2. 有效报价查询接口与服务层均返回空，不被当作有效报价读取
    valid_api_resp = client.get(f"/api/sai/quotes/{task_id}/calculations")
    assert valid_api_resp.status_code == 200
    assert valid_api_resp.json()["count"] == 0
    assert valid_api_resp.json()["items"] == []

    with session_factory() as db:
        assert list_quote_calcs(db, task_id=task_id) == []

        # 3. 数据库留下 PRICING_INCONSISTENT 审计记录，含 task_id、rule_version、request_json、result_json
        audit_rows = list_inconsistent_quote_calcs(db, task_id=task_id)
        assert len(audit_rows) == 1
        audit = audit_rows[0]
        assert str(audit.id) == detail["calc_id"]
        assert audit.task_id == task_id
        assert audit.status == CALC_STATUS_INCONSISTENT
        assert audit.error_code == "PRICING_INCONSISTENT"
        assert audit.review_ready is False
        assert audit.rule_version == "v2026.12"
        assert audit.request_json["line_items"] == line_items
        assert audit.result_json["total_fen"] == (
            audit.result_json["subtotal_sum_fen"]
            - audit.result_json["discount_fen"]
            + audit.result_json["tax_fen"]
            + 100
        )

    # 4. 结构化日志同步留痕
    warning_records = [r for r in caplog.records if r.name == "app.pricing"]
    assert len(warning_records) == 1
    log_data = json.loads(warning_records[0].getMessage())
    assert log_data["event"] == "PRICING_INCONSISTENT"
    assert log_data["error_code"] == "PRICING_INCONSISTENT"
    assert log_data["task_id"] == str(task_id)
    assert log_data["calc_id"] == detail["calc_id"]
    assert log_data["rule_version"] == "v2026.12"
    assert log_data["review_ready"] is False
    assert log_data["request_json"]["line_items"] == line_items
    assert log_data["result_json"]["total_fen"] == audit.result_json["total_fen"]


def test_inconsistent_pricing_service_raises_and_persists_audit():
    session_factory = get_session_factory()
    task_id = uuid.uuid4()
    req = {
        "site_id": str(SITE_ID),
        "member_tier": "standard",
        "line_items": [{"product_code": "WS-OPEN", "quantity": 2, "unit": "工位每月", "term_months": 1, "start_date": "2026-12-15"}],
    }

    def broken_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        res = calculate_pricing_stub(payload)
        res["total_fen"] += 100
        return httpx.Response(200, json=res)

    broken_client = PricingClient(
        base_url="https://pricing-service.example.internal",
        transport=httpx.MockTransport(broken_handler),
    )

    with session_factory() as db:
        with pytest.raises(PricingInconsistentError) as exc_info:
            calculate_and_persist_quote(
                db,
                org_id=ORG_ID,
                site_id=SITE_ID,
                task_id=task_id,
                operator_id=OP_ID,
                request_payload=req,
                pricing_client=broken_client,
            )
        assert exc_info.value.code == "PRICING_INCONSISTENT"
        assert exc_info.value.calc_id is not None
        assert list_quote_calcs(db, task_id=task_id) == []
        inconsistent_rows = list_inconsistent_quote_calcs(db, task_id=task_id)
        assert len(inconsistent_rows) == 1
        assert inconsistent_rows[0].status == CALC_STATUS_INCONSISTENT
        assert inconsistent_rows[0].review_ready is False


def test_modifying_quantity_creates_new_calc_record_preserving_old(monkeypatch):
    monkeypatch.delenv("PRICING_API_BASE_URL", raising=False)
    monkeypatch.delenv("PRICING_API_URL", raising=False)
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
