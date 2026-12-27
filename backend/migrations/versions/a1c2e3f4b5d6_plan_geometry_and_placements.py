"""plan geometry, sensor heights and placement details

Revision ID: a1c2e3f4b5d6
Revises: f08459324040
Create Date: 2026-12-19

Existing data is preserved:
- device / placement positions were stored in the old 1000 x 549.1 drawing units; they are converted
  to normalised 0..1 coordinates of the plan width/height.
- position_height_cm is converted to position_height_m (cm / 100); the cm column is then dropped.
"""
from alembic import op
import sqlalchemy as sa


revision = "a1c2e3f4b5d6"
down_revision = "f08459324040"
branch_labels = None
depends_on = None

OLD_W, OLD_H = 1000.0, 549.1


def upgrade() -> None:
    with op.batch_alter_table("rooms") as b:
        b.add_column(sa.Column("polygon", sa.JSON(), nullable=True))
        b.add_column(sa.Column("area_m2_manual", sa.Float(), nullable=True))
        b.add_column(sa.Column("ceiling_height_m", sa.Float(), nullable=True))

    with op.batch_alter_table("devices") as b:
        b.add_column(sa.Column("position_height_m", sa.Float(), nullable=True))
    op.execute("UPDATE devices SET position_height_m = position_height_cm / 100.0 WHERE position_height_cm IS NOT NULL")
    op.execute(f"UPDATE devices SET position_x = position_x / {OLD_W}, position_y = position_y / {OLD_H} "
               "WHERE position_x IS NOT NULL AND position_y IS NOT NULL")
    with op.batch_alter_table("devices") as b:
        b.drop_column("position_height_cm")

    with op.batch_alter_table("placements") as b:
        b.add_column(sa.Column("height_m", sa.Float(), nullable=True))
        b.add_column(sa.Column("is_exterior", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("room_manual", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("location_description", sa.Text(), nullable=True))
    op.execute(f"UPDATE placements SET position_x = position_x / {OLD_W}, position_y = position_y / {OLD_H} "
               "WHERE position_x IS NOT NULL AND position_y IS NOT NULL")


def downgrade() -> None:
    raise NotImplementedError("Downgrade is not supported: restore from a backup instead (see docs/backup.md).")
