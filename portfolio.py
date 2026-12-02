import json
from db import rows


def overview(days):
    channels = rows(
        """SELECT id,name,youtube_title,avatar_url,subscriber_count,total_views,video_count,
        connected,mode,enabled,public,skill,health_json FROM channels ORDER BY id"""
    )
    for ch in channels:
        snapshots = rows(
            "SELECT data FROM records WHERE channel=:c AND kind='Analytics' AND json_extract(data,'$.days')=:d ORDER BY id DESC LIMIT 1",
            c=ch["id"],
            d=days,
        )
        if not snapshots:
            snapshots = rows(
                "SELECT data FROM records WHERE channel=:c AND kind='Analytics' ORDER BY id DESC LIMIT 1",
                c=ch["id"],
            )
        report = json.loads(snapshots[0]["data"]) if snapshots else {}
        series = report.get("daily", [])
        stats = report.get("statistics", {})
        ch["subscribers"] = (
            ch["subscriber_count"]
            if ch["subscriber_count"] is not None
            else stats.get("subscriberCount")
        )
        ch["views"] = sum(r.get("views", 0) for r in series) if series else None
        ch["watch_hours"] = (
            round(sum(r.get("estimatedMinutesWatched", 0) for r in series) / 60, 1)
            if series
            else None
        )
        ch["net_subs"] = (
            sum(
                r.get("subscribersGained", 0) - r.get("subscribersLost", 0)
                for r in series
            )
            if series
            else None
        )
        ch["health"] = json.loads(ch.pop("health_json") or "{}")
        ch["status"] = "Connected" if ch.pop("connected") else "Disconnected"
    if channels and all(c["views"] is not None for c in channels):
        channels.append(
            {
                "name": "All channels",
                "status": "Combined",
                "views": sum(c["views"] for c in channels),
                "watch_hours": round(sum(c["watch_hours"] for c in channels), 1),
                "subscribers": sum(int(c["subscribers"]) for c in channels)
                if all(c["subscribers"] is not None for c in channels)
                else None,
                "net_subs": sum(c["net_subs"] for c in channels)
                if all(c["net_subs"] is not None for c in channels)
                else None,
            }
        )
    return channels
