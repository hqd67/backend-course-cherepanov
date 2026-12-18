"""create cars and repairs

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cars",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("brand", sa.String(100), nullable=False),
        sa.Column("plate", sa.String(20), nullable=False),
        sa.Column("owner", sa.String(100), nullable=False),
        sa.Column("year", sa.Integer, nullable=False),
        sa.CheckConstraint("year BETWEEN 1900 AND 2100", name="ck_cars_year"),
    )
    op.create_table(
        "repairs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "car_id",
            sa.Integer,
            sa.ForeignKey("cars.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("description", sa.String(1000), nullable=False),
        sa.Column("cost", sa.Numeric(12, 2), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="accepted"),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("completed_at", sa.DateTime, nullable=True),
        sa.CheckConstraint("cost >= 0", name="ck_repairs_cost"),
        sa.CheckConstraint(
            "status IN ('accepted', 'in_progress', 'done')", name="ck_repairs_status"
        ),
    )


def downgrade() -> None:
    op.drop_table("repairs")
    op.drop_table("cars")
