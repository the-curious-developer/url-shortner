"""Record when a link was created, to list a user's links newest first."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision = "0004_link_created_at"
down_revision = "0003_alias_and_expiry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Links that already exist get the time of this migration.
    op.add_column(
        "urls",
        sa.Column(
            "created_at",
            DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        ),
    )
    op.create_index("ix_urls_user_id_created_at", "urls", ["user_id", "created_at", "short_code"])


def downgrade() -> None:
    op.drop_index("ix_urls_user_id_created_at", "urls")
    op.drop_column("urls", "created_at")
