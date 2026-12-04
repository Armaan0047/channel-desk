from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute("ALTER TABLE creative_reviews ADD COLUMN engagement_score INTEGER")
    op.execute(
        "ALTER TABLE creative_reviews ADD COLUMN engagement_rubric_json TEXT DEFAULT '{}'"
    )
    op.execute("ALTER TABLE videos ADD COLUMN engagement_score INTEGER")
    op.execute("ALTER TABLE scripts ADD COLUMN generation_instructions TEXT DEFAULT ''")
