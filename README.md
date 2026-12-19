# ClawHunt #2618 - 报价金额程序化计算：价格规则表计算对接与结果固化

基于 FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16 的报价金额程序化计算服务，提供：

1. **HTTP 价格计算客户端（`app/pricing_client.py`）**：通过 HTTP `POST /api/pricing/calculate` 调用价格规则计算服务，服务基地址与超时时间从环境变量读取，未配置外部地址时默认通过 ASGI HTTP 传输调用本仓库内嵌接口桩。
2. **价格规则计算接口桩（`app/pricing_stub.py`）**：内置 5 条虚构价格规则（`WS-OPEN`、`PO-IND`、`MR-HOUR`、`REG-ADDR`、`SVC-PACK`），提供 `POST /api/pricing/calculate` 路由，所有金额均为整型分。
3. **一致性校验与 `PRICING_INCONSISTENT` 留痕（`app/service.py`）**：校验所有金额字段为整型分且满足 `sum(subtotal_fen) - discount_fen + tax_fen == total_fen`。不一致时拒绝本次报价（API 返回 `422` 且 `review_ready=false`），同时落库一条 `status='PRICING_INCONSISTENT'`、`review_ready=false` 的审计记录并输出 JSON 结构化日志；有效报价查询自动过滤异常记录，确保不进入复核、不被当作有效报价读取。
4. **不可变计算快照（`sai_quote_calc`）**：每次有效计算追加一条含 `request_json`、`result_json`、`rule_version`、`calculated_at`、`checksum` 的记录，修改数量等参数重算时保留历史快照。

## 环境变量配置

| 变量名 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `DATABASE_URL` | 是 | 无 | PostgreSQL 16 连接串，例如 `postgresql+psycopg://postgres:postgres@127.0.0.1:5432/clawhunt_2618_test` |
| `PRICING_API_BASE_URL` | 否 | 空（走内嵌桩） | 价格规则计算服务基地址（如 `https://pricing-service.internal`）；未设置时默认通过 ASGI HTTP 传输调用本仓库 `POST /api/pricing/calculate` 桩（兼容 `PRICING_API_URL`） |
| `PRICING_API_TIMEOUT_SECONDS` | 否 | `10.0` | HTTP 客户端请求超时秒数（正浮点数） |

## 对接点说明（S5-DOC 价格规则计算接口）

本模块依赖 S5-DOC 工单提供的价格规则表计算接口，本仓库通过 `app/pricing_client.py`（`PricingClient`）以标准 HTTP 请求对接，并在 `app/pricing_stub.py` 提供同契约的接口桩。

- **接口路径**：`POST /api/pricing/calculate`
- **客户端实现**：`app/pricing_client.py` 中的 `PricingClient.calculate()`
- **接口桩位置**：`app/pricing_stub.py` 中的 `pricing_stub_router`（挂载在主应用 `app/main.py` 及独立桩应用 `create_pricing_stub_app()`）
- **内置 5 条虚构规则**：
  - `WS-OPEN`（`RULE-WS-01`，`v2026.12`，单价 `150000` 分，折扣 `500` bp）
  - `PO-IND`（`RULE-PO-02`，`v2026.12`，单价 `420000` 分，折扣 `800` bp）
  - `MR-HOUR`（`RULE-MR-03`，`v2026.12`，单价 `30000` 分，折扣 `0` bp）
  - `REG-ADDR`（`RULE-REG-04`，`v2026.12`，单价 `80000` 分，折扣 `0` bp）
  - `SVC-PACK`（`RULE-SVC-05`，`v2026.12`，单价 `250000` 分，折扣 `1000` bp）

### 请求字段（`POST /api/pricing/calculate`）

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `site_id` | UUID 字符串 | 是 | 站点 ID |
| `member_tier` | string | 否 | 会员等级（`standard` / `silver` / `gold` / `diamond`，默认 `standard`） |
| `line_items` | array | 是 | 报价明细行列表（至少 1 项） |
| `line_items[].product_code` | string | 是 | 产品编码 |
| `line_items[].quantity` | int (`>=1`) | 是 | 数量 |
| `line_items[].unit` | string | 是 | 计价单位 |
| `line_items[].term_months` | int (`>=1`) | 否 | 租期月数（默认 `1`） |
| `line_items[].start_date` | string | 是 | 起始日期（`YYYY-MM-DD`） |

### 返回字段（`POST /api/pricing/calculate`）

所有金额字段均须为**整型分（int）**，否则触发 `PRICING_INCONSISTENT` 拒绝：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rule_version` | string | 生效价格规则版本号（如 `v2026.12`） |
| `subtotal_sum_fen` | int | 明细行小计之和（分） |
| `discount_fen` | int | 总折扣金额（分） |
| `tax_fen` | int | 税额（分） |
| `total_fen` | int | 应付总金额（分），须严格满足 `subtotal_sum_fen - discount_fen + tax_fen == total_fen` |
| `lines` | array | 逐行计算明细 |
| `lines[].product_code` | string | 产品编码 |
| `lines[].quantity` | int | 数量 |
| `lines[].term_months` | int | 租期月数 |
| `lines[].unit_price_fen` | int | 单价（分） |
| `lines[].subtotal_fen` | int | 行小计（分） |
| `lines[].rule_id` | string | 命中的规则 ID |
| `lines[].rule_version` | string | 命中的规则版本号 |
| `lines[].standard_discount_fen` | int | 行标准折扣（分） |

### 切换到真实 S5-DOC 接口的方法

无需修改任何业务代码，只需通过环境变量指定真实计算服务地址与超时时间即可：

```bash
export PRICING_API_BASE_URL=https://pricing-service.internal
export PRICING_API_TIMEOUT_SECONDS=10
```

设置 `PRICING_API_BASE_URL` 后，`PricingClient.from_env()` 会自动通过真实网络 HTTP 连接向 `{PRICING_API_BASE_URL}/api/pricing/calculate` 发送 `POST` 请求；清空或取消该环境变量时自动回退至本仓库内嵌接口桩。

## 一致性校验与 `PRICING_INCONSISTENT` 留痕

当价格计算返回结果存在非整型分字段或算术校验失败时：

1. **数据库审计留痕**：在 `sai_quote_calc` 表写入一条记录，其中 `status='PRICING_INCONSISTENT'`、`error_code='PRICING_INCONSISTENT'`、`error_message` 记录详细差异、`review_ready=false`，完整保留 `task_id`、`rule_version`、`request_json`、`result_json` 与 `checksum`。
2. **结构化日志留痕**：通过 `app.pricing` logger 输出 JSON 格式 `WARNING` 日志，包含 `event`、`calc_id`、`task_id`、`org_id`、`site_id`、`rule_version`、`review_ready=false`、`message`、`request_json`、`result_json`。
3. **拒绝并隔离复核**：`POST /api/sai/quotes/{task_id}/calculate` 返回 HTTP `422`（`detail.error_code='PRICING_INCONSISTENT'`、`detail.review_ready=false`）；有效报价读取接口（`GET /api/sai/quotes/{task_id}/calculations` 及 `list_quote_calcs()`）仅查询 `status='VALID'` 且 `review_ready=true` 的记录，确保异常记录不会进入复核，也不会被当作有效报价读取。

## 本地运行与测试

```bash
pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/rework_2618
python -m alembic upgrade head
python -m pytest -v
```

启动 API 服务：

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 测试输出（PostgreSQL 16）

数据库版本：`PostgreSQL 16.10`

```text
$ alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 20261213_0001, create sai_quote_calc table
INFO  [alembic.runtime.migration] Running upgrade 20261213_0001 -> 20261219_0002, add status and error audit columns to sai_quote_calc

$ python -m pytest -v
collected 5 items

tests/test_quote_calc.py::test_ten_cases_match_stub_and_all_amounts_are_integers PASSED [ 20%]
tests/test_quote_calc.py::test_pricing_client_reads_env_and_calls_post_pricing_calculate PASSED [ 40%]
tests/test_quote_calc.py::test_inconsistent_pricing_records_audit_logs_and_blocks_review PASSED [ 60%]
tests/test_quote_calc.py::test_inconsistent_pricing_service_raises_and_persists_audit PASSED [ 80%]
tests/test_quote_calc.py::test_modifying_quantity_creates_new_calc_record_preserving_old PASSED [100%]

5 passed
```
