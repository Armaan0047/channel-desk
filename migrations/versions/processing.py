from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute("ALTER TABLE jobs ADD COLUMN processing TEXT")
