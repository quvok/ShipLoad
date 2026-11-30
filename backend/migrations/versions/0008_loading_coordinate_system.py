"""Record the coordinate convention used by a saved loading condition."""
import sqlalchemy as sa
from alembic import op

revision = "0008_loading_coordinate_system"
down_revision = "0007_candidate_decision_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("loading_conditions", sa.Column("coordinate_convention", sa.JSON(), nullable=True))


def downgrade() -> None:
    raise RuntimeError("Saved loading coordinate conventions are part of the calculation inputs.")
