"""Allow custom aliases and link expiry."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0003_alias_and_expiry"
down_revision = "0002_seven_character_codes"
branch_labels = None
depends_on = None

# MySQL's default name for the foreign key created in 0001.
FOREIGN_KEY = "click_analytics_ibfk_1"


def resize_short_code(old: int, new: int) -> None:
    # MySQL will not change a column while a foreign key uses it.
    op.drop_constraint(FOREIGN_KEY, "click_analytics", type_="foreignkey")
    for table in ("urls", "click_analytics"):
        op.alter_column(
            table,
            "short_code",
            existing_type=sa.String(old, collation="ascii_bin"),
            type_=sa.String(new, collation="ascii_bin"),
            existing_nullable=False,
        )
    op.create_foreign_key(FOREIGN_KEY, "click_analytics", "urls", ["short_code"], ["short_code"])


def upgrade() -> None:
    op.add_column("urls", sa.Column("expires_at", DATETIME(fsp=6), nullable=True))
    resize_short_code(11, 30)


def downgrade() -> None:
    # Check first: MySQL cannot roll back a half-finished schema change.
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM urls WHERE CHAR_LENGTH(short_code) > 11")):
        raise RuntimeError("Aliases longer than 11 characters exist. Cannot downgrade.")
    resize_short_code(30, 11)
    op.drop_column("urls", "expires_at")
