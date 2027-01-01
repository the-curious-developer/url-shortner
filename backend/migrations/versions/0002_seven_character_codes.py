"""Start generated short codes at seven characters."""

from alembic import op

revision = "0002_seven_character_codes"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 62**6 is the first ID with seven Base62 characters, so new codes cannot
    # clash with routes such as /docs. Never move the counter backwards.
    op.execute(f"UPDATE id_ranges SET next_id = GREATEST(next_id, {62**6}) WHERE id = 1")


def downgrade() -> None:
    # Lowering the counter could hand out codes that are already in use.
    pass
