"""Create users, URL mappings, click events and the ID allocator."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("name", sa.String(255)),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("hashed_password", sa.String(1024), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_superuser", sa.Boolean(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP(6)")),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False,
                  server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)")),
        mysql_charset="utf8mb4",
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table(
        "urls",
        sa.Column("short_code", sa.String(11, collation="ascii_bin"), primary_key=True),
        sa.Column("long_url", sa.Text(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        mysql_charset="utf8mb4",
    )
    op.create_index("ix_urls_user_id", "urls", ["user_id"])
    op.create_table(
        "click_analytics",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("short_code", sa.String(11, collation="ascii_bin"),
                  sa.ForeignKey("urls.short_code"), nullable=False),
        sa.Column("clicked_at", DATETIME(fsp=6), nullable=False),
        sa.Column("country", sa.String(2)),
        sa.Column("device_type", sa.String(64)),
        sa.Column("referrer", sa.Text()),
        mysql_charset="utf8mb4",
    )
    op.create_index("ix_click_analytics_short_code", "click_analytics", ["short_code"])
    op.create_table(
        "id_ranges",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("next_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_id_ranges_singleton"),
        sa.CheckConstraint("next_id > 0", name="ck_id_ranges_positive"),
    )
    op.execute("INSERT INTO id_ranges (id, next_id) VALUES (1, 1)")


def downgrade() -> None:
    op.drop_table("id_ranges")
    op.drop_table("click_analytics")
    op.drop_table("urls")
    op.drop_table("users")
