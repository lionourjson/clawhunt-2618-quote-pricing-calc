"""HTTP 客户端：调用 POST /api/pricing/calculate 价格规则计算服务。

配置通过环境变量读取：
- PRICING_API_BASE_URL: 计算服务基地址（例如 https://pricing.internal）；未设置时默认通过
  httpx.ASGITransport 调用本仓库内嵌的 POST /api/pricing/calculate 接口桩。
  兼容读取 PRICING_API_URL（若传入完整路径 .../api/pricing/calculate 会自动提取基地址）。
- PRICING_API_TIMEOUT_SECONDS: HTTP 请求超时秒数，默认 10.0。
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.pricing_stub import create_pricing_stub_app

DEFAULT_TIMEOUT_SECONDS = 10.0
PRICING_CALCULATE_PATH = "/api/pricing/calculate"
INPROCESS_STUB_BASE_URL = "http://pricing-stub.internal"


class PricingClientError(RuntimeError):
    """调用价格规则计算 HTTP 服务失败时抛出的异常。"""


def _normalize_base_url(raw_url: str | None) -> str | None:
    """规范化服务基地址；为空时返回 None 表示使用本仓库内嵌接口桩。"""
    if not raw_url:
        return None
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        return None
    if cleaned.endswith(PRICING_CALCULATE_PATH):
        cleaned = cleaned[: -len(PRICING_CALCULATE_PATH)].rstrip("/")
    return cleaned or None


def get_pricing_api_base_url() -> str | None:
    """从环境变量读取价格计算服务基地址（默认返回 None，指向本仓库内嵌桩）。"""
    raw = os.getenv("PRICING_API_BASE_URL") or os.getenv("PRICING_API_URL")
    return _normalize_base_url(raw)


def get_pricing_api_timeout() -> float:
    """从环境变量读取 HTTP 超时秒数，默认 10.0 秒。"""
    raw = os.getenv("PRICING_API_TIMEOUT_SECONDS", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        timeout = float(raw)
    except ValueError as exc:
        raise PricingClientError(
            f"PRICING_API_TIMEOUT_SECONDS 必须为正数，当前值: {raw!r}"
        ) from exc
    if timeout <= 0:
        raise PricingClientError(
            f"PRICING_API_TIMEOUT_SECONDS 必须大于 0，当前值: {timeout}"
        )
    return timeout


class PricingClient:
    """通过 HTTP 调用 POST /api/pricing/calculate 的计算客户端。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        normalized = _normalize_base_url(base_url)
        self.timeout_seconds = timeout_seconds
        self.using_inprocess_stub = normalized is None and transport is None
        self.base_url = normalized or INPROCESS_STUB_BASE_URL
        self._transport = transport

    @classmethod
    def from_env(cls, *, transport: httpx.BaseTransport | None = None) -> PricingClient:
        """从环境变量构造 PricingClient 实例。"""
        return cls(
            base_url=get_pricing_api_base_url(),
            timeout_seconds=get_pricing_api_timeout(),
            transport=transport,
        )

    def calculate(self, request_payload: dict[str, Any]) -> dict[str, Any]:
        """向 POST /api/pricing/calculate 发送 HTTP 请求并返回计算结果字典。"""
        try:
            if self.using_inprocess_stub:
                with TestClient(create_pricing_stub_app(), base_url=self.base_url) as client:
                    response = client.post(
                        PRICING_CALCULATE_PATH,
                        json=request_payload,
                    )
            else:
                client_kwargs: dict[str, Any] = {
                    "base_url": self.base_url,
                    "timeout": self.timeout_seconds,
                }
                if self._transport is not None:
                    client_kwargs["transport"] = self._transport
                with httpx.Client(**client_kwargs) as client:
                    response = client.post(PRICING_CALCULATE_PATH, json=request_payload)
        except httpx.HTTPError as exc:
            raise PricingClientError(
                f"请求价格计算服务失败 ({self.base_url}{PRICING_CALCULATE_PATH}): {exc}"
            ) from exc

        if response.status_code != 200:
            raise PricingClientError(
                f"价格计算服务返回非 200 状态码: {response.status_code}, body={response.text}"
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise PricingClientError("价格计算服务返回非 JSON 响应体") from exc

        if not isinstance(data, dict):
            raise PricingClientError("价格计算服务返回的 JSON 顶层必须为对象")
        return data
