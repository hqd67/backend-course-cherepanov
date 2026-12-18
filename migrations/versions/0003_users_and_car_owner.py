"""users and cars.owner_id

Таблица пользователей (логин без учёта регистра, хэш пароля, роль)
и автор записи cars.owner_id.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users (
            id INTEGER NOT NULL PRIMARY KEY,
            username VARCHAR(50) NOT NULL COLLATE NOCASE UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            role VARCHAR(10) NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
            created_at DATETIME NOT NULL
        )
        """
    )
    # У старых записей (из лабы 2) автора нет: owner_id = NULL, менять их может только админ
    op.execute("ALTER TABLE cars ADD COLUMN owner_id INTEGER REFERENCES users (id)")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE cars_old (
            id INTEGER NOT NULL,
            brand VARCHAR(100) NOT NULL,
            plate VARCHAR(20) NOT NULL,
            owner VARCHAR(100) NOT NULL,
            year INTEGER NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT ck_cars_year CHECK (year BETWEEN 1900 AND 2100)
        )
        """
    )
    op.execute("INSERT INTO cars_old (id, brand, plate, owner, year) SELECT id, brand, plate, owner, year FROM cars")
    op.execute("DROP TABLE cars")
    op.execute("ALTER TABLE cars_old RENAME TO cars")
    op.execute("DROP TABLE users")
