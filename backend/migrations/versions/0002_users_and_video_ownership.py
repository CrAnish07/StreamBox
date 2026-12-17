"""Add invite-only user accounts and video ownership.

Revision ID: 0002_users_and_video_ownership
Revises: 0001_video_and_job_records
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_users_and_video_ownership"
down_revision = "0001_video_and_job_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.add_column("videos", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_videos_owner_id_users", "videos", "users", ["owner_id"], ["id"]
    )
    op.create_index("ix_videos_owner_id", "videos", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_videos_owner_id", table_name="videos")
    op.drop_constraint("fk_videos_owner_id_users", "videos", type_="foreignkey")
    op.drop_column("videos", "owner_id")
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
