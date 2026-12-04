"""Collect public counters at observed ages and sync publication metadata."""

import re
from datetime import datetime, timezone
from statistics import median
from sqlalchemy import text
from db import rows, execute, transaction
from providers import credentials, service, call, verify

AGES = (1, 6, 24, 48, 72, 168)


def parse_iso_duration(iso_str):
    if not iso_str:
        return None
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", iso_str)
    if not m:
        return None
    h = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = float(m.group(3) or 0)
    return round(h * 3600 + mins * 60 + secs, 1)


def discover(ch):
    api = service(credentials(ch))
    profile = verify(ch, api, ch["identity"])
    snippet = profile.get("snippet", {})
    stats = profile.get("statistics", {})
    thumb = (
        snippet.get("thumbnails", {}).get("high", {}).get("url")
        or snippet.get("thumbnails", {}).get("medium", {}).get("url")
        or snippet.get("thumbnails", {}).get("default", {}).get("url")
        or ""
    )
    execute(
        """UPDATE channels SET youtube_title=:t, avatar_url=:a, subscriber_count=:s,
        total_views=:v, video_count=:vc WHERE id=:c""",
        t=snippet.get("title", ""),
        a=thumb,
        s=int(stats["subscriberCount"]) if "subscriberCount" in stats else None,
        v=int(stats["viewCount"]) if "viewCount" in stats else None,
        vc=int(stats["videoCount"]) if "videoCount" in stats else None,
        c=ch["id"],
    )

    pending = rows(
        "SELECT remote FROM jobs WHERE channel=:c AND remote IS NOT NULL AND (processing IS NULL OR processing='processing') LIMIT 50",
        c=ch["id"],
    )
    if pending:
        status = call(
            ch,
            "videos.list",
            api.videos().list(
                part="processingDetails,status",
                id=",".join(j["remote"] for j in pending),
            ),
        )
        for item in status.get("items", []):
            processing = item.get("processingDetails", {}).get(
                "processingStatus"
            ) or item.get("status", {}).get("uploadStatus")
            execute(
                "UPDATE jobs SET processing=:p WHERE remote=:r AND channel=:c",
                p=processing,
                r=item["id"],
                c=ch["id"],
            )

    playlist = profile["contentDetails"]["relatedPlaylists"]["uploads"]
    items = call(
        ch,
        "playlistItems.list",
        api.playlistItems().list(
            part="contentDetails", playlistId=playlist, maxResults=50
        ),
    )
    ids = [x["contentDetails"]["videoId"] for x in items.get("items", [])]
    if not ids:
        return
    result = call(
        ch,
        "videos.list",
        api.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids)),
    )
    with transaction() as conn:
        for item in result.get("items", []):
            if item["snippet"]["channelId"] != ch["identity"]:
                continue
            vstats = item.get("statistics", {})
            dur = parse_iso_duration(
                item.get("contentDetails", {}).get("duration", "")
            )
            title = item["snippet"]["title"]
            desc = item["snippet"].get("description", "")
            hook = title.split("#")[0].strip()
            conn.execute(
                text("""INSERT INTO publications(channel,youtube_id,title,published,views,likes,comments,duration_sec,description,hook_text,checked)
                VALUES (:c,:v,:t,:p,:n,:l,:cm,:d,:desc,:hook,CURRENT_TIMESTAMP)
                ON CONFLICT(channel,youtube_id) DO UPDATE SET
                    title=excluded.title,
                    views=excluded.views,
                    likes=excluded.likes,
                    comments=excluded.comments,
                    duration_sec=excluded.duration_sec,
                    description=excluded.description,
                    hook_text=excluded.hook_text,
                    checked=CURRENT_TIMESTAMP"""),
                dict(
                    c=ch["id"],
                    v=item["id"],
                    t=title,
                    p=item["snippet"]["publishedAt"],
                    n=int(vstats["viewCount"]) if "viewCount" in vstats else None,
                    l=int(vstats["likeCount"]) if "likeCount" in vstats else None,
                    cm=int(vstats["commentCount"]) if "commentCount" in vstats else None,
                    d=dur,
                    desc=desc[:2000],
                    hook=hook[:200],
                ),
            )
    collect(ch, api)
    evaluate_predictions(ch["id"])


def evaluate_predictions(cid):
    import json

    experiments = rows(
        "SELECT id,data FROM records WHERE channel=:c AND kind='Experiment'",
        c=cid,
    )
    for record in experiments:
        data = json.loads(record["data"])
        if data.get("expected_views") is None and data.get("target_apv_pct") is None:
            continue
        vid_id = data.get("youtube_id")
        if not vid_id and data.get("idea_id"):
            linked = rows(
                """SELECT j.remote FROM jobs j JOIN videos v ON v.id=j.video
                WHERE j.channel=:c AND v.idea=:i AND j.kind='Upload' AND j.remote IS NOT NULL ORDER BY j.id DESC LIMIT 1""",
                c=cid,
                i=data["idea_id"],
            )
            if linked:
                vid_id = linked[0]["remote"]
                data["youtube_id"] = vid_id
                execute("UPDATE records SET data=:d WHERE id=:i", d=json.dumps(data), i=record["id"])
        if not vid_id:
            continue

        pub_rows = rows(
            "SELECT * FROM publications WHERE channel=:c AND youtube_id=:v LIMIT 1",
            c=cid,
            v=vid_id,
        )
        pub = pub_rows[0] if pub_rows else None
        # Attach pre-publish creative & heuristic engagement scores when available
        score_rows = rows(
            """SELECT v.creative_score, v.engagement_score FROM videos v
            JOIN jobs j ON j.video=v.id
            WHERE j.channel=:c AND j.kind='Upload' AND j.remote=:v ORDER BY j.id DESC LIMIT 1""",
            c=cid,
            v=vid_id,
        )
        if score_rows:
            data["creative_score"] = score_rows[0].get("creative_score")
            data["predicted_engagement_score"] = score_rows[0].get("engagement_score")

        observations = rows(
            """SELECT s.views,s.age FROM snapshots s JOIN publications p ON p.id=s.video
            WHERE p.channel=:c AND p.youtube_id=:v AND s.hours=:h""",
            c=cid,
            v=vid_id,
            h=data.get("hours", 24),
        )
        observed_views = observations[0]["views"] if observations else (pub.get("views") if pub else None)
        obs_age = observations[0]["age"] if observations else None
        if observed_views is None and not (pub and pub.get("avg_view_pct") is not None):
            continue

        expected = data.get("expected_views")
        target_apv = data.get("target_apv_pct")
        actual_apv = pub.get("avg_view_pct") if pub else None
        if observed_views is not None and expected is not None:
            data["observed_views"] = observed_views
            data["prediction_error"] = observed_views - expected
        if obs_age is not None:
            data["observation_age_hours"] = round(obs_age, 2)
        if pub:
            if actual_apv is not None:
                data["observed_apv_pct"] = actual_apv
            if pub.get("engaged_views") is not None:
                data["observed_engaged_views"] = pub.get("engaged_views")
            if pub.get("shares") is not None:
                data["observed_shares"] = pub.get("shares")
            if pub.get("comments") is not None:
                data["observed_comments"] = pub.get("comments")

        status = data.get("status", "Pending")
        if status in ("", "Pending"):
            if target_apv is not None and actual_apv is not None:
                views_ok = (observed_views >= expected * 0.9) if (expected and observed_views is not None) else True
                if actual_apv >= target_apv and views_ok:
                    status = "Worked"
                elif actual_apv < target_apv - 12 or (expected and observed_views is not None and observed_views <= expected * 0.6):
                    status = "Did Not Work"
                else:
                    status = "Inconclusive"
            elif observations and expected is not None:
                actual = observations[0]
                if actual["views"] >= expected * 0.9:
                    status = "Worked"
                elif actual["views"] <= expected * 0.6:
                    status = "Did Not Work"
                else:
                    status = "Inconclusive"
            data["status"] = status

        execute(
            "UPDATE records SET data=:d WHERE id=:i",
            d=json.dumps(data),
            i=record["id"],
        )


def collect(ch, api=None):
    now = datetime.now(timezone.utc)
    due = []
    known = {
        (r["video"], r["hours"])
        for r in rows(
            "SELECT s.video,s.hours FROM snapshots s JOIN publications p ON p.id=s.video WHERE p.channel=:c",
            c=ch["id"],
        )
    }
    for v in rows("SELECT * FROM publications WHERE channel=:c", c=ch["id"]):
        pub_dt = datetime.fromisoformat(v["published"])
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        age = (now - pub_dt).total_seconds() / 3600
        for hour in AGES:
            if hour <= age < hour + 1 and (v["id"], hour) not in known:
                due.append((v, hour, age))
    if not due:
        return
    if api is None:
        api = service(credentials(ch))
    for start in range(0, len(due), 50):
        batch = due[start : start + 50]
        result = call(
            ch,
            "videos.list",
            api.videos().list(
                part="statistics", id=",".join(v["youtube_id"] for v, h, a in batch)
            ),
        )
        stats = {r["id"]: r.get("statistics", {}) for r in result.get("items", [])}
        for v, h, a in batch:
            views = stats.get(v["youtube_id"], {}).get("viewCount")
            if views is not None:
                execute(
                    "INSERT OR IGNORE INTO snapshots(video,hours,age,views) VALUES (:v,:h,:a,:n)",
                    v=v["id"],
                    h=h,
                    a=a,
                    n=views,
                )


def findings(cid):
    points = rows(
        """SELECT p.title,p.youtube_id,s.* FROM snapshots s JOIN publications p ON p.id=s.video
        WHERE p.channel=:c ORDER BY s.hours""",
        c=cid,
    )
    result = []
    for point in points:
        peers = [
            x["views"]
            for x in points
            if x["hours"] == point["hours"] and x["video"] != point["video"]
        ]
        previous = [
            x
            for x in points
            if x["video"] == point["video"] and x["hours"] < point["hours"]
        ]
        note = "Collecting baseline"
        if len(peers) >= 3 and median(peers) > 0:
            ratio = point["views"] / median(peers)
            note = f"{ratio:.2f}× same-age channel median"
            if ratio >= 2:
                note = "Breakout candidate · " + note
            elif ratio <= 0.5:
                note = "Underperforming at comparable age · " + note
        if previous:
            last = previous[-1]
            if (
                point["hours"] - last["hours"] >= 24
                and 1200 <= last["views"] <= 1400
                and last["views"] <= point["views"] <= last["views"] * 1.05
            ):
                note = "Plateau candidate · ≤5% growth over at least 24 hours"
        result.append(
            dict(
                youtube_id=point["youtube_id"],
                title=point["title"],
                hours=point["hours"],
                views=point["views"],
                comparison=note,
            )
        )
    return result[::-1]


def evaluate_and_learn(cid):
    """Evaluate published performance at >=24h and update channel-isolated learning only with >=3 mature uploads."""
    import json
    import analyzer

    evaluate_predictions(cid)
    analysis = analyzer.analyze_plateaus(cid)
    mature = [v for v in analysis.get("videos", []) if (v.get("age_hours") or 0) >= 24]
    if len(mature) < 3:
        return {
            "updated": False,
            "reason": f"Only {len(mature)} upload(s) >= 24h old; need >= 3 mature uploads before adjusting channel strategy.",
        }

    with_apv = [v for v in mature if v.get("avg_view_pct") is not None and v.get("duration_sec") is not None]
    short_apv = [v["avg_view_pct"] for v in with_apv if v["duration_sec"] <= 52]
    long_apv = [v["avg_view_pct"] for v in with_apv if v["duration_sec"] > 52]
    observations = []
    if short_apv and long_apv:
        s_med, l_med = round(median(short_apv), 1), round(median(long_apv), 1)
        if s_med > l_med + 5:
            observations.append(
                f"<=52s Shorts show higher median APV ({s_med}% vs {l_med}% on >52s)."
            )
    if analysis.get("plateau_count", 0) >= 2:
        zero_comments = sum(1 for v in mature if (v.get("comments") or 0) == 0)
        if zero_comments >= len(mature) // 2:
            observations.append(
                f"{zero_comments}/{len(mature)} mature uploads have 0 comments; deliver a relatable ironic twist payoff to spark discussion rather than abrupt 'Comment X or Y' cliffhangers."
            )

    # Correlate heuristic engagement_score vs actual APV where at least 3 scored mature videos exist
    scored_pairs = rows(
        """SELECT v.engagement_score, p.avg_view_pct, p.views
        FROM videos v
        JOIN jobs j ON j.video=v.id
        JOIN publications p ON p.channel=j.channel AND p.youtube_id=j.remote
        WHERE v.channel=:c AND v.engagement_score IS NOT NULL AND p.avg_view_pct IS NOT NULL""",
        c=cid,
    )
    heuristic_calibration = None
    if len(scored_pairs) >= 3:
        hi = [r["avg_view_pct"] for r in scored_pairs if r["engagement_score"] >= 75]
        lo = [r["avg_view_pct"] for r in scored_pairs if r["engagement_score"] < 75]
        if hi and lo:
            hi_avg = round(sum(hi) / len(hi), 1)
            lo_avg = round(sum(lo) / len(lo), 1)
            predictive = hi_avg > lo_avg + 3
            heuristic_calibration = {
                "sample_size": len(scored_pairs),
                "high_score_avg_apv": hi_avg,
                "lower_score_avg_apv": lo_avg,
                "predictive": predictive,
            }
            observations.append(
                f"Engagement heuristic calibration (n={len(scored_pairs)}): score>=75 avg APV {hi_avg}% vs <75 avg {lo_avg}% ({'predictive' if predictive else 'weak signal'})."
            )

    if not observations:
        return {"updated": False, "reason": "No statistically consistent pattern change detected yet."}

    ch = rows("SELECT strategy_memory FROM channels WHERE id=:c", c=cid)
    if ch:
        existing_lines = [
            ln.strip()
            for ln in (ch[0]["strategy_memory"] or "").splitlines()
            if ln.strip() and not ln.strip().startswith("[Self-Learning]")
        ]
        note = "[Self-Learning] " + " ".join(observations)
        existing_lines.append(note)
        updated_mem = "\n".join(existing_lines[-24:])[-3800:]
        if updated_mem != (ch[0]["strategy_memory"] or "").strip():
            execute(
                "UPDATE channels SET strategy_memory=:m WHERE id=:c",
                m=updated_mem,
                c=cid,
            )
            execute(
                "INSERT INTO records(channel,kind,title,data) VALUES (:c,'Learning','Performance-based strategy refinement',:d)",
                c=cid,
                d=json.dumps(
                    {
                        "observations": observations,
                        "mature_videos": len(mature),
                        "heuristic_calibration": heuristic_calibration,
                    }
                ),
            )
    return {
        "updated": True,
        "observations": observations,
        "mature_videos": len(mature),
        "heuristic_calibration": heuristic_calibration,
    }
