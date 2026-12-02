"""On-demand targeted Analytics reports and Studio CSV imports."""

from datetime import date, timedelta
import csv
import io
from fastapi import HTTPException
from providers import analytics_service, call, credentials
from db import execute, rows

REPORTS = {
    "Engaged views": ("day", "engagedViews"),
    "Traffic sources": ("insightTrafficSourceType", "views,estimatedMinutesWatched"),
    "Geography": ("country", "views,estimatedMinutesWatched"),
    "Demographics": ("ageGroup,gender", "viewerPercentage"),
    "Content format": ("creatorContentType", "views,estimatedMinutesWatched"),
    "Audience retention": (
        "elapsedVideoTimeRatio",
        "audienceWatchRatio,relativeRetentionPerformance",
    ),
    "Revenue": ("day", "estimatedRevenue"),
}


def _save_report(ch, kind, title, data, source):
    import json

    return execute(
        "INSERT INTO records(channel,kind,title,data,source) VALUES (:c,:k,:t,:d,:s)",
        c=ch["id"],
        k=kind,
        t=title,
        d=json.dumps(data),
        s=source,
    )


def pull(ch, name, days, video="", start_date=None, end_date=None):
    if name not in REPORTS:
        raise HTTPException(422, "Unknown report.")
    dim, metrics = REPORTS[name]
    end = date.fromisoformat(end_date) if end_date else (date.today() - timedelta(days=1))
    start = (
        date.fromisoformat(start_date)
        if start_date
        else (end - timedelta(days=max(1, days) - 1))
    )
    params = dict(
        ids="channel==MINE",
        startDate=str(start),
        endDate=str(end),
        dimensions=dim,
        metrics=metrics,
    )
    if name == "Audience retention":
        if not rows(
            "SELECT id FROM publications WHERE channel=:c AND youtube_id=:v",
            c=ch["id"],
            v=video,
        ):
            raise HTTPException(
                422, "Enter a synced video ID belonging to this channel."
            )
        params["filters"] = "video==" + video
    ya = analytics_service(credentials(ch))
    result = call(ch, "analytics.query", ya.reports().query(**params))
    headers = [x["name"] for x in result.get("columnHeaders", [])]
    return _save_report(
        ch,
        "Report",
        name,
        {
            "period": [params["startDate"], params["endDate"]],
            "video": video,
            "rows": [dict(zip(headers, r)) for r in result.get("rows", [])],
        },
        "https://studio.youtube.com/channel/" + (ch["identity"] or "") + "/analytics",
    )


def import_csv(ch, title, raw):
    if len(raw) > 2_000_000:
        raise HTTPException(422, "Limit an import to two megabytes.")
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames or len(reader.fieldnames) < 2:
        raise HTTPException(422, "Include a CSV header and at least two columns.")
    data = list(reader)
    if not data or len(data) > 5000 or any(None in row for row in data):
        raise HTTPException(422, "Include 1–5000 rows matching the CSV header.")
    return _save_report(
        ch,
        "Studio import",
        title,
        {"rows": data, "columns": list(reader.fieldnames)},
        "Manual YouTube Studio export",
    )
