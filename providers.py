import logging
import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import keyring
from fastapi import HTTPException
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from db import ROOT, execute, rows, log

logging.getLogger("google_auth_oauthlib.flow").disabled = True
SCOPES = [
    "https://www.googleapis.com/auth/" + s
    for s in ("youtube.readonly", "yt-analytics.readonly", "youtube.upload")
]
VAULT = "Local YouTube Growth Desk/" + str(ROOT)
QUOTA_COSTS = {
    "search.list": 100,
    "videos.insert": 1600,
    "channels.list": 1,
    "playlistItems.list": 1,
    "videos.list": 1,
    "analytics.query": 1,
}
pending = set()
lock = threading.Lock()


def clients():
    found = []
    for path in (ROOT / "Credentials").glob("*.json"):
        try:
            if "installed" in json.loads(path.read_text(encoding="utf-8-sig")):
                found.append(path.name)
        except (ValueError, OSError):
            continue
    return sorted(found)


def credentials(ch):
    raw = keyring.get_password(VAULT, str(ch["id"]))
    if not raw or not ch["connected"]:
        raise HTTPException(409, "Connect this channel first.")
    cred = Credentials.from_authorized_user_info(json.loads(raw))
    if not cred.valid:
        cred.refresh(Request())
        keyring.set_password(VAULT, str(ch["id"]), cred.to_json())
    return cred


def service(cred):
    return build("youtube", "v3", credentials=cred, cache_discovery=False)


def analytics_service(cred):
    return build("youtubeAnalytics", "v2", credentials=cred, cache_discovery=False)


def call(ch, method, request):
    cost = QUOTA_COSTS.get(method, 1)
    execute(
        "INSERT INTO usage(channel,method,units) VALUES (:c,:m,:u)",
        c=ch["id"],
        m=method,
        u=cost,
    )
    for attempt in range(3):
        try:
            return request.execute()
        except HttpError as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status in (429, 500, 502, 503) and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise
        except (OSError, TimeoutError, ConnectionError):
            if attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise


def verify(ch, yt, expected):
    items = call(
        ch,
        "channels.list",
        yt.channels().list(part="id,snippet,statistics,contentDetails", mine=True),
    ).get("items", [])
    if len(items) != 1 or items[0]["id"] != expected:
        raise HTTPException(
            409,
            "Google authorized a different channel. Check the channel ID and reconnect.",
        )
    return items[0]


def check_health(ch, test_refresh=False):
    health = {
        "data_api": "unknown",
        "analytics_api": "unknown",
        "publishing_auth": "unknown",
        "last_checked": datetime.now(timezone.utc).isoformat(),
        "error": "",
    }
    try:
        cred = credentials(ch)
        if test_refresh and cred.refresh_token:
            cred.refresh(Request())
            keyring.set_password(VAULT, str(ch["id"]), cred.to_json())
        scopes = set(getattr(cred, "scopes", None) or [])
        has_upload = "https://www.googleapis.com/auth/youtube.upload" in scopes or not scopes
        health["publishing_auth"] = (
            "ok" if (has_upload and bool(cred.refresh_token or cred.valid)) else "missing_scope"
        )
        yt = service(cred)
        profile = verify(ch, yt, ch["identity"])
        health["data_api"] = "ok"
        snippet = profile.get("snippet", {})
        stats = profile.get("statistics", {})
        thumb = (
            snippet.get("thumbnails", {}).get("high", {}).get("url")
            or snippet.get("thumbnails", {}).get("medium", {}).get("url")
            or snippet.get("thumbnails", {}).get("default", {}).get("url")
            or ""
        )
        try:
            ya = analytics_service(cred)
            end = date.today() - timedelta(days=1)
            start = end - timedelta(days=6)
            call(
                ch,
                "analytics.query",
                ya.reports().query(
                    ids="channel==MINE",
                    startDate=str(start),
                    endDate=str(end),
                    metrics="views",
                ),
            )
            health["analytics_api"] = "ok"
        except Exception as ae:
            health["analytics_api"] = "error"
            health["error"] = f"Analytics API: {type(ae).__name__}"
        execute(
            """UPDATE channels SET youtube_title=:t, avatar_url=:a, subscriber_count=:s,
            total_views=:v, video_count=:vc, health_json=:h WHERE id=:c""",
            t=snippet.get("title", ""),
            a=thumb,
            s=int(stats["subscriberCount"]) if "subscriberCount" in stats else None,
            v=int(stats["viewCount"]) if "viewCount" in stats else None,
            vc=int(stats["videoCount"]) if "videoCount" in stats else None,
            h=json.dumps(health),
            c=ch["id"],
        )
    except HTTPException as exc:
        health["data_api"] = "error"
        health["error"] = exc.detail
        execute("UPDATE channels SET health_json=:h WHERE id=:c", h=json.dumps(health), c=ch["id"])
    except Exception as exc:
        health["data_api"] = "error"
        health["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
        execute("UPDATE channels SET health_json=:h WHERE id=:c", h=json.dumps(health), c=ch["id"])
    return health


def connect(ch, filename, expected, monetary=False):
    if filename not in clients() or not re.fullmatch(r"UC[\w-]{22}", expected):
        raise HTTPException(
            422, "Select a desktop client and enter the channel ID from YouTube Studio."
        )
    if ch["identity"] and expected != ch["identity"]:
        raise HTTPException(
            409, "This workspace profile is bound to a different identity."
        )
    with lock:
        if ch["id"] in pending:
            raise HTTPException(409, "Authorization already in progress.")
        pending.add(ch["id"])

    def authorize():
        try:
            scopes = SCOPES + (
                ["https://www.googleapis.com/auth/yt-analytics-monetary.readonly"]
                if monetary
                else []
            )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(ROOT / "Credentials" / filename), scopes
            )
            cred = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                authorization_prompt_message=None,
                timeout_seconds=180,
                prompt="consent",
                success_message="Return to Channel Desk to check your connection.",
            )
            verify(ch, service(cred), expected)
            execute(
                "UPDATE channels SET credential=:f,identity=:i,connected=0 WHERE id=:c",
                f=filename,
                i=expected,
                c=ch["id"],
            )
            keyring.set_password(VAULT, str(ch["id"]), cred.to_json())
            execute("UPDATE channels SET connected=1 WHERE id=:c", c=ch["id"])
            updated = rows("SELECT * FROM channels WHERE id=:c", c=ch["id"])[0]
            check_health(updated)
            log(ch["id"], "Channel identity verified and connected")
        except Exception:
            log(
                ch["id"],
                "Authorization failed. Check Google consent, client configuration and channel ID.",
            )
        finally:
            with lock:
                pending.discard(ch["id"])

    threading.Thread(target=authorize, daemon=True).start()
