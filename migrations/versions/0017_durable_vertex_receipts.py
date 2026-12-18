"""Persist exact UUID/text bindings for each authorized Vertex dispatch."""

import sqlalchemy as sa
from alembic import op

revision = "0017_durable_vertex_receipts"
down_revision = "0016_vertex_evaluation_cap"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lyric_vertex_evaluation_receipts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source_kind", sa.String(32), nullable=False),
        sa.Column("subject_id", sa.Text(), nullable=False),
        sa.Column("ledger_dialect", sa.String(32), nullable=False),
        sa.Column("reserved_count_at_selection", sa.Integer(), nullable=False),
        sa.Column("artifact_uri", sa.Text(), nullable=True),
        sa.Column("artifact_sha256", sa.String(64), nullable=True),
        sa.Column("receipt_sha256", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "lyric_vertex_evaluation_receipt_bindings",
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("canonical_track_id", sa.Uuid(), nullable=False),
        sa.Column("text_sha256", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(
            ["receipt_id"], ["lyric_vertex_evaluation_receipts.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["canonical_track_id"],
            ["lyric_vertex_evaluation_reservations.canonical_track_id"],
        ),
        sa.PrimaryKeyConstraint("receipt_id", "canonical_track_id"),
    )
    op.create_index(
        "ix_vertex_receipt_binding_track",
        "lyric_vertex_evaluation_receipt_bindings",
        ["canonical_track_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_vertex_receipt_binding_track",
        table_name="lyric_vertex_evaluation_receipt_bindings",
    )
    op.drop_table("lyric_vertex_evaluation_receipt_bindings")
    op.drop_table("lyric_vertex_evaluation_receipts")
