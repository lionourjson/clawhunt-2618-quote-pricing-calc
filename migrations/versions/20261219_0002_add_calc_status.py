"""add status and error audit columns to sai_quote_calc

Revision ID: 20261219_0002
Revises: 20261213_0001
Create Date: 2026-12-19
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261219_0002"
down_revision: Union[str, Sequence[str], None] = "20261213_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sai_quote_calc",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="VALID"),
    )
    op.add_column(
        "sai_quote_calc",
        sa.Column("error_code", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "sai_quote_calc",
        sa.Column("error_message", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "sai_quote_calc",
        sa.Column("review_ready", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_sai_quote_calc_status", "sai_quote_calc", ["status"])


def downgrade() -> None:
    op.drop_index("ix_sai_quote_calc_status", table_name="sai_quote_calc")
    op.drop_column("sai_quote_calc", "review_ready")
    op.drop_column("sai_quote_calc", "error_message")
    op.drop_column("sai_quote_calc", "error_code")
    op.drop_column("sai_quote_calc", "status")
