from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    channel_cols = [
        "autopilot_active INTEGER DEFAULT 0",
        "max_correction_attempts INTEGER DEFAULT 2",
        "quality_min_score INTEGER DEFAULT 75",
        "current_stage TEXT DEFAULT 'Idle'",
        "next_task TEXT DEFAULT ''",
        "last_decision TEXT DEFAULT ''",
        "human_status TEXT DEFAULT 'Idle — waiting for Autopilot'",
    ]
    for col in channel_cols:
        op.execute(f"ALTER TABLE channels ADD COLUMN {col}")

    video_cols = [
        "creative_status TEXT DEFAULT 'Pending'",
        "creative_score INTEGER",
        "parent_video_id INTEGER",
    ]
    for col in video_cols:
        op.execute(f"ALTER TABLE videos ADD COLUMN {col}")

    op.execute(
        """CREATE TABLE IF NOT EXISTS creative_reviews(
            id INTEGER PRIMARY KEY,
            channel INTEGER NOT NULL REFERENCES channels,
            video INTEGER REFERENCES videos,
            job INTEGER REFERENCES jobs,
            attempt INTEGER DEFAULT 1,
            status TEXT NOT NULL,
            score INTEGER,
            rubric_json TEXT NOT NULL,
            issues_json TEXT NOT NULL,
            correction_instructions TEXT DEFAULT '',
            artifacts_inspected TEXT DEFAULT '[]',
            created TEXT DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_creative_reviews ON creative_reviews(channel, video, id)"
    )

    op.execute(
        "INSERT OR IGNORE INTO settings(key, value) VALUES ('ai_fallback_provider', 'gemini')"
    )
    op.execute(
        "INSERT OR IGNORE INTO settings(key, value) VALUES ('max_correction_attempts', '2')"
    )
