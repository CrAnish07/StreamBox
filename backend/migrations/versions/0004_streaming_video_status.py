"""Allow the public streaming lifecycle state.

Revision ID: 0004_streaming_video_status
Revises: 0003_resumable_upload_sessions
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_streaming_video_status"
down_revision = "0003_resumable_upload_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_videos_status", "videos", type_="check")
    op.create_check_constraint(
        "ck_videos_status",
        "videos",
        "status IN ('uploading', 'queued', 'processing', 'streaming', 'ready', 'failed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_videos_status", "videos", type_="check")
    op.execute("UPDATE videos SET status = 'processing' WHERE status = 'streaming'")
    op.create_check_constraint(
        "ck_videos_status",
        "videos",
        "status IN ('uploading', 'queued', 'processing', 'ready', 'failed')",
    )
