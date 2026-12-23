"""Add resumable upload sessions and chunk records.

Revision ID: 0003_resumable_upload_sessions
Revises: 0002_users_and_video_ownership
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_resumable_upload_sessions"
down_revision = "0002_users_and_video_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "upload_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("video_id", sa.Uuid(), nullable=False),
        sa.Column("expected_bytes", sa.BigInteger(), nullable=False),
        sa.Column("committed_bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("progressive_checked", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("progressive_eligible", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("expected_bytes > 0", name="ck_upload_sessions_expected_positive"),
        sa.CheckConstraint(
            "committed_bytes >= 0", name="ck_upload_sessions_committed_nonnegative"
        ),
        sa.CheckConstraint("state IN ('open', 'complete', 'failed')", name="ck_upload_sessions_state"),
        sa.ForeignKeyConstraint(["video_id"], ["videos.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("video_id"),
    )
    op.create_index("ix_upload_sessions_expires_at", "upload_sessions", ["expires_at"])
    op.create_table(
        "upload_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("upload_id", sa.Uuid(), nullable=False),
        sa.Column("start_offset", sa.BigInteger(), nullable=False),
        sa.Column("byte_length", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.CheckConstraint("start_offset >= 0", name="ck_upload_chunks_offset_nonnegative"),
        sa.CheckConstraint("byte_length > 0", name="ck_upload_chunks_length_positive"),
        sa.ForeignKeyConstraint(["upload_id"], ["upload_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("upload_id", "start_offset", name="uq_upload_chunks_session_offset"),
    )


def downgrade() -> None:
    op.drop_table("upload_chunks")
    op.drop_index("ix_upload_sessions_expires_at", table_name="upload_sessions")
    op.drop_table("upload_sessions")
