"""Add invite-only watch rooms, membership, playback state, and chat."""

from alembic import op
import sqlalchemy as sa

revision = "0005_watch_rooms"
down_revision = "0004_streaming_video_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "watch_rooms",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("video_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("invite_token", sa.String(64), nullable=False),
        sa.Column("member_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_open", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("playback_position", sa.Float(), nullable=False, server_default="0"),
        sa.Column("is_playing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("playback_updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("member_count <= 4", name="ck_watch_rooms_member_count"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["video_id"], ["videos.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_watch_rooms_video_id", "watch_rooms", ["video_id"])
    op.create_index("ix_watch_rooms_owner_id", "watch_rooms", ["owner_id"])
    op.create_index("ix_watch_rooms_invite_token", "watch_rooms", ["invite_token"], unique=True)
    op.create_table(
        "watch_room_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["room_id"], ["watch_rooms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("room_id", "user_id", name="uq_watch_room_member"),
    )
    op.create_index("ix_watch_room_members_room_id", "watch_room_members", ["room_id"])
    op.create_index("ix_watch_room_members_user_id", "watch_room_members", ["user_id"])
    op.create_table(
        "watch_room_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.String(1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["room_id"], ["watch_rooms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_watch_room_messages_room_id", "watch_room_messages", ["room_id"])


def downgrade() -> None:
    op.drop_index("ix_watch_room_messages_room_id", table_name="watch_room_messages")
    op.drop_table("watch_room_messages")
    op.drop_index("ix_watch_room_members_user_id", table_name="watch_room_members")
    op.drop_index("ix_watch_room_members_room_id", table_name="watch_room_members")
    op.drop_table("watch_room_members")
    op.drop_index("ix_watch_rooms_invite_token", table_name="watch_rooms")
    op.drop_index("ix_watch_rooms_owner_id", table_name="watch_rooms")
    op.drop_index("ix_watch_rooms_video_id", table_name="watch_rooms")
    op.drop_table("watch_rooms")
