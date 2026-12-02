from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    channel_cols = [
        "youtube_title TEXT DEFAULT ''",
        "avatar_url TEXT DEFAULT ''",
        "subscriber_count INTEGER",
        "total_views INTEGER",
        "video_count INTEGER",
        "health_json TEXT DEFAULT '{}'",
        "timezone TEXT DEFAULT 'Asia/Kolkata'",
        "allowed_days TEXT DEFAULT 'Mon,Tue,Wed,Thu,Fri,Sat,Sun'",
        "publishing_windows TEXT DEFAULT '18:00'",
        "min_gap_hours INTEGER DEFAULT 6",
        "max_queued INTEGER DEFAULT 5",
        "auto_research INTEGER DEFAULT 1",
        "auto_generate INTEGER DEFAULT 1",
        "competitors_json TEXT DEFAULT '[]'",
        "strategy_memory TEXT DEFAULT ''",
    ]
    for col in channel_cols:
        op.execute(f"ALTER TABLE channels ADD COLUMN {col}")

    op.execute("UPDATE channels SET duration='35–50' WHERE duration LIKE '35%50'")

    pub_cols = [
        "description TEXT DEFAULT ''",
        "duration_sec REAL",
        "likes INTEGER",
        "comments INTEGER",
        "shares INTEGER",
        "watch_minutes REAL",
        "avg_view_duration REAL",
        "avg_view_pct REAL",
        "engaged_views INTEGER",
        "subs_gained INTEGER",
        "category TEXT DEFAULT ''",
        "hook_text TEXT DEFAULT ''",
        "analytics_updated TEXT",
    ]
    for col in pub_cols:
        op.execute(f"ALTER TABLE publications ADD COLUMN {col}")

    op.execute("ALTER TABLE videos ADD COLUMN qc_status TEXT DEFAULT 'Pending'")
    op.execute("ALTER TABLE videos ADD COLUMN qc_report TEXT DEFAULT '{}'")

    op.execute("ALTER TABLE skills ADD COLUMN qc_rules TEXT DEFAULT '{}'")
    op.execute("ALTER TABLE skills ADD COLUMN source_dir TEXT DEFAULT ''")
    op.execute("ALTER TABLE skills ADD COLUMN runtime_info TEXT DEFAULT '{}'")

    default_settings = [
        ("sync_interval_minutes", "45"),
        ("quota_daily_limit", "8000"),
        ("ai_provider", "gemini"),
        ("ai_model", ""),
        ("ai_temperature", "0.7"),
        ("ai_max_tokens", "4096"),
        ("ai_daily_budget", "50"),
        ("auto_sync_enabled", "1"),
    ]
    for k, v in default_settings:
        op.execute(
            f"INSERT OR IGNORE INTO settings(key, value) VALUES ('{k}', '{v}')"
        )

    op.execute(
        """CREATE TABLE IF NOT EXISTS daily_reports(
            id INTEGER PRIMARY KEY,
            channel INTEGER REFERENCES channels,
            report_date TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            data TEXT NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_daily_reports ON daily_reports(channel, report_date)"
    )
