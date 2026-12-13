# ClawHunt #2618 - Programmatic Quote Pricing Calculation & Persistence

FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16 implementation for calling `POST /api/pricing/calculate` (with 5 fictional pricing rules), verifying integer-fen arithmetic consistency (`PRICING_INCONSISTENT`), and persisting immutable calculation snapshots in `sai_quote_calc`.

## Run Locally

```bash
export DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/clawhunt_2618_test
alembic upgrade head
python -m pytest -v
```

## Test Output

```text
3 passed in 0.90s
```
