import json
import os
from pathlib import Path
from contextlib import contextmanager
from sqlalchemy import create_engine, event, text

ROOT = Path(__file__).resolve().parent
PRIVATE = Path(os.getenv("GROWTH_DATA", ROOT / "private")).resolve()
PRIVATE.mkdir(exist_ok=True, parents=True)
engine = create_engine(
    "sqlite:///" + (PRIVATE / "desk.db").as_posix(), connect_args={"timeout": 30}
)


@event.listens_for(engine, "connect")
def configure(conn, _):
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")


@contextmanager
def transaction():
    with engine.begin() as conn:
        yield conn


def rows(sql, **params):
    with engine.connect() as conn:
        return [dict(x) for x in conn.execute(text(sql), params).mappings()]


def execute(sql, **params):
    with transaction() as conn:
        return conn.execute(text(sql), params).lastrowid


def log(channel, message):
    execute(
        "INSERT INTO activity(channel,message) VALUES (:c,:m)", c=channel, m=message
    )


def get_setting(key, default=None):
    found = rows("SELECT value FROM settings WHERE key=:k", k=key)
    return found[0]["value"] if found else default


def set_setting(key, value):
    execute(
        "INSERT INTO settings(key,value) VALUES (:k,:v) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        k=key,
        v=str(value),
    )


def quota_today(channel=None):
    if channel is None:
        r = rows(
            "SELECT COALESCE(SUM(units),0) AS total FROM usage WHERE method!='gemini.request' AND date(created,'+330 minutes')=date('now','+330 minutes')"
        )
    else:
        r = rows(
            "SELECT COALESCE(SUM(units),0) AS total FROM usage WHERE channel=:c AND method!='gemini.request' AND date(created,'+330 minutes')=date('now','+330 minutes')",
            c=channel,
        )
    return int(r[0]["total"]) if r else 0


def init():
    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
