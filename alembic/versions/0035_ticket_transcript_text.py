"""Store complete ticket transcripts without a fixed character cap."""
from alembic import op
import sqlalchemy as sa

revision = "0035_ticket_transcript_text"
down_revision = "0034_open_ticket_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("community_tickets") as batch_op:
        batch_op.alter_column(
            "transcript",
            existing_type=sa.String(length=50000),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade() -> None:
    with op.batch_alter_table("community_tickets") as batch_op:
        batch_op.alter_column(
            "transcript",
            existing_type=sa.Text(),
            type_=sa.String(length=50000),
            existing_nullable=True,
        )
