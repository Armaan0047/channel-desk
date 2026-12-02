from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    op.execute("ALTER TABLE channels ADD COLUMN window TEXT DEFAULT '18:00'")
    op.execute("ALTER TABLE channels ADD COLUMN ai_limit INTEGER DEFAULT 0")
    op.execute("ALTER TABLE channels ADD COLUMN kids INTEGER DEFAULT 0")
    op.execute("ALTER TABLE channels ADD COLUMN synthetic INTEGER DEFAULT 0")
    op.execute(
        "CREATE TABLE cycles(channel INTEGER REFERENCES channels,day TEXT,idea INTEGER REFERENCES ideas,state TEXT,PRIMARY KEY(channel,day))"
    )
    op.execute(
        "CREATE UNIQUE INDEX one_generation ON jobs(idea) WHERE kind='Generation' AND state NOT IN ('Review','Cancelled')"
    )
