from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    op.execute(
        "CREATE TABLE publications(id INTEGER PRIMARY KEY,channel INTEGER NOT NULL REFERENCES channels,youtube_id TEXT NOT NULL,title TEXT,published TEXT NOT NULL,views INTEGER,checked TEXT,UNIQUE(channel,youtube_id))"
    )
    op.execute(
        "CREATE TABLE snapshots(video INTEGER NOT NULL REFERENCES publications ON DELETE CASCADE,hours INTEGER NOT NULL,age REAL NOT NULL,views INTEGER NOT NULL,created TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(video,hours))"
    )
