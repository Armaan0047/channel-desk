from alembic import op
from pathlib import Path

revision = "001"
down_revision = None


def upgrade():
    for statement in Path(__file__).with_name("schema.sql").read_text().split(";"):
        if statement.strip():
            op.execute(statement)
