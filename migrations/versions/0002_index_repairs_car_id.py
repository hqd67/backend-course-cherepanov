"""index on repairs.car_id

Самый частый запрос: список ремонтов одного автомобиля
(GET /api/cars/{id}/repairs), то есть WHERE car_id = ?.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_repairs_car_id", "repairs", ["car_id"])


def downgrade() -> None:
    op.drop_index("ix_repairs_car_id", table_name="repairs")
