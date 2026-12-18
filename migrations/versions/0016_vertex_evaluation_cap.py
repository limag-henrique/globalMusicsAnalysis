"""Add a shared, unique-recording reservation ledger for Vertex evaluations."""

import sqlalchemy as sa
from alembic import op

revision = "0016_vertex_evaluation_cap"
down_revision = "0015_gemini_batch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lyric_vertex_evaluation_reservations",
        sa.Column("canonical_track_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source_kind", sa.String(32), nullable=False),
        sa.ForeignKeyConstraint(["canonical_track_id"], ["canonical_tracks.id"]),
        sa.PrimaryKeyConstraint("canonical_track_id"),
    )
    op.execute(
        sa.text(
            """
            INSERT INTO lyric_vertex_evaluation_reservations (canonical_track_id, source_kind)
            SELECT canonical_track_id, MIN(source_kind)
            FROM (
                SELECT canonical_track_id, 'legacy_batch' AS source_kind
                FROM lyric_classification_batch_items
                UNION ALL
                SELECT canonical_track_id, 'legacy_online' AS source_kind
                FROM lyric_classification_snapshots
                WHERE execution_mode <> 'local'
            ) AS prior_evaluations
            GROUP BY canonical_track_id
            ON CONFLICT (canonical_track_id) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_table("lyric_vertex_evaluation_reservations")
