"""device provisioning, pairing, firmware releases and remote update state

Revision ID: c3d4e5f6a7b8
Revises: b2d3f4a5c6e7
Create Date: 2026-12-21

Additive only. Existing devices keep their id, readings, placements and history. Their profile defaults
to esp32-dht22-gpio4, and their update state stays empty until the device is migrated (see docs/provisioning.md).
"""
import sqlalchemy as sa
from alembic import op

revision = "c3d4e5f6a7b8"
down_revision = "b2d3f4a5c6e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("devices") as b:
        b.add_column(sa.Column("profile_id", sa.String(32), nullable=False, server_default="esp32-dht22-gpio4"))
        b.add_column(sa.Column("target_firmware_version", sa.String(32), nullable=True))
        b.add_column(sa.Column("update_state", sa.String(16), nullable=True))
        b.add_column(sa.Column("update_state_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("update_detail", sa.String(120), nullable=True))
        b.add_column(sa.Column("rotation_requested", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("device_credentials") as b:
        b.add_column(sa.Column("pending", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "device_pairings",
        sa.Column("pairing_id", sa.String(64), primary_key=True),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("profile_id", sa.String(32), nullable=False),
        sa.Column("firmware_version", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("claimed_device_id", sa.String(64), nullable=True),
        sa.Column("claimed_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "firmware_releases",
        sa.Column("profile_id", sa.String(32), primary_key=True),
        sa.Column("version", sa.String(32), primary_key=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("file_name", sa.String(160), nullable=False),
        sa.Column("factory_file_name", sa.String(160), nullable=True),
        sa.Column("factory_sha256", sa.String(64), nullable=True),
        sa.Column("changelog", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=False),
        sa.Column("withdrawn", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    raise NotImplementedError("Downgrade is not supported: restore from a backup instead (see docs/backup.md).")
