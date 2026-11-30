"""Store reviewed tank calibration and immutable sounding snapshots."""
import sqlalchemy as sa
from alembic import op

revision = "0009_tank_calibration"
down_revision = "0008_loading_coordinate_system"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tanks", sa.Column("calibration", sa.JSON(), nullable=True))
    op.add_column("loading_items", sa.Column("sounding_snapshot", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("loading_items", "sounding_snapshot")
    op.drop_column("tanks", "calibration")
