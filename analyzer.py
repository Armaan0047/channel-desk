"""View Plateau Analyzer, Publish Timing Evidence, and Autonomous Research Helpers."""

import json
import re
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from db import rows, execute, quota_today, get_setting
from providers import credentials, service, call

IST = ZoneInfo("Asia/Kolkata")

CHANNEL_RESEARCH_TOPICS = {
    "roblox": [
        "In This Town Roblox shorts",
        "Roblox weird town rules story",
        "Roblox superpower shorts",
        "Roblox mystery horror animation shorts",
        "Roblox relatable Gen Z shorts story",
        "Roblox animated story unexpected ending",
    ],
    "toon": [
        "animated true story shorts",
        "cartoon storytelling shorts",
        "weird true history cartoon short",
        "faceless cartoon animation shorts",
    ],
}


def _parse_iso_duration_sec(raw: str) -> float | None:
    if not raw:
        return None
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", raw.strip())
    if not m:
        return None
    return float(int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + int(m[3] or 0))


def _extract_pattern_signals(title: str, description: str, duration_sec: float | None) -> dict:
    text_all = f"{title} {description}".lower()
    if "in this town" in text_all or "rule" in text_all or "illegal" in text_all or "banned" in text_all or "crime" in text_all:
        hook_archetype = "weird_town_rule"
    elif "power" in text_all or "ability" in text_all or "chosen" in text_all or "curse" in text_all or "wish" in text_all:
        hook_archetype = "superpower_twist"
    elif "mystery" in text_all or "horror" in text_all or "secret" in text_all or "never" in text_all or "scary" in text_all:
        hook_archetype = "mystery_suspense"
    elif "pov" in text_all or "school" in text_all or "crush" in text_all or "friend" in text_all or "mom" in text_all:
        hook_archetype = "relatable_pov"
    else:
        hook_archetype = "visual_story_hook"

    cues = []
    if re.search(r"\b(only|1|one|zero|never|every|always|\d+)\b", title.lower()):
        cues.append("numeric_or_absolute_constraint")
    if "?" in title or any(w in text_all for w in ("why", "secret", "truth", "wait", "until", "twist")):
        cues.append("curiosity_gap")
    if any(w in text_all for w in ("end", "twist", "realized", "happened", "escaped", "survived")):
        cues.append("payoff_promise")
    if duration_sec is not None:
        if duration_sec <= 34:
            cues.append("ultra_short_<=34s")
        elif 35 <= duration_sec <= 50:
            cues.append("sweet_spot_35_50s")
        else:
            cues.append("extended_>50s")
    return {"hook_archetype": hook_archetype, "structural_cues": cues}


def _parse_pub_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _studio_csv_lookup(cid: int) -> dict[str, dict]:
    imports = rows(
        "SELECT title,data,created FROM records WHERE channel=:c AND kind='Studio import' ORDER BY id DESC LIMIT 10",
        c=cid,
    )
    by_key: dict[str, dict] = {}
    for imp in imports:
        data = json.loads(imp["data"])
        for row in data.get("rows", []):
            norm = {str(k).strip().lower(): str(v).strip() for k, v in row.items() if k}
            vid_key = (
                norm.get("content")
                or norm.get("video")
                or norm.get("video id")
                or norm.get("video title")
                or norm.get("title")
                or ""
            ).strip()
            if not vid_key:
                continue
            metrics = {}
            for k, v in norm.items():
                if any(
                    term in k
                    for term in (
                        "stayed",
                        "swipe",
                        "swiped",
                        "impression",
                        "ctr",
                        "click-through",
                        "retention",
                        "viewed",
                    )
                ):
                    metrics[k] = v
            if metrics:
                by_key[vid_key.lower()] = {"import_title": imp["title"], "metrics": metrics}
    return by_key


def analyze_plateaus(cid: int) -> dict:
    pubs = rows("SELECT * FROM publications WHERE channel=:c ORDER BY published DESC", c=cid)
    snaps_raw = rows(
        """SELECT s.* FROM snapshots s JOIN publications p ON p.id=s.video
        WHERE p.channel=:c ORDER BY s.hours ASC""",
        c=cid,
    )
    snaps_by_vid: dict[int, list[dict]] = {}
    for s in snaps_raw:
        snaps_by_vid.setdefault(s["video"], []).append(s)

    retention_reports = {}
    for r in rows(
        "SELECT data,created FROM records WHERE channel=:c AND kind='Report' AND title='Audience retention' ORDER BY id DESC",
        c=cid,
    ):
        d = json.loads(r["data"])
        vid = d.get("video")
        if vid and vid not in retention_reports:
            retention_reports[vid] = d.get("rows", [])

    traffic_rec = rows(
        "SELECT data FROM records WHERE channel=:c AND kind='Report' AND title='Traffic sources' ORDER BY id DESC LIMIT 1",
        c=cid,
    )
    traffic_summary = json.loads(traffic_rec[0]["data"]).get("rows", []) if traffic_rec else []

    ideas = {
        i["title"].lower(): i
        for i in rows("SELECT title,category,stage FROM ideas WHERE channel=:c", c=cid)
    }
    csv_lookup = _studio_csv_lookup(cid)

    now = datetime.now(timezone.utc)
    analyzed = []

    for p in pubs:
        views = p["views"] if p["views"] is not None else 0
        pub_dt = _parse_pub_dt(p["published"])
        age_hours = max(0.5, (now - pub_dt).total_seconds() / 3600) if pub_dt else None
        pub_ist = pub_dt.astimezone(IST) if pub_dt else None
        velocity = round(views / age_hours, 1) if age_hours else None

        vid_snaps = snaps_by_vid.get(p["id"], [])
        snap_growth_pct = None
        snap_plateau = False
        if len(vid_snaps) >= 2:
            prev, curr = vid_snaps[-2], vid_snaps[-1]
            if prev["views"] > 0:
                snap_growth_pct = round((curr["views"] - prev["views"]) / prev["views"] * 100, 1)
            if (
                curr["hours"] - prev["hours"] >= 24
                and 1000 <= prev["views"] <= 1650
                and prev["views"] <= curr["views"] <= prev["views"] * 1.05
            ):
                snap_plateau = True

        likes = p["likes"] or 0
        comments = p["comments"] or 0
        shares = p["shares"] or 0
        engagement_pct = round((likes + comments + shares) / views * 100, 2) if views > 0 else None
        sub_conv_per_1k = (
            round(p["subs_gained"] / views * 1000, 2)
            if (views > 0 and p["subs_gained"] is not None)
            else None
        )

        # Match Studio CSV if imported
        csv_match = csv_lookup.get((p["youtube_id"] or "").lower()) or csv_lookup.get(
            (p["title"] or "").lower()
        )
        if not csv_match and p["title"]:
            prefix = p["title"][:28].lower()
            for k, v in csv_lookup.items():
                if prefix and prefix in k:
                    csv_match = v
                    break

        ret_rows = retention_reports.get(p["youtube_id"], [])
        early_retention = None
        end_retention = None
        if ret_rows:
            early = [r.get("audienceWatchRatio") for r in ret_rows if (r.get("elapsedVideoTimeRatio") or 0) <= 0.15]
            late = [r.get("audienceWatchRatio") for r in ret_rows if (r.get("elapsedVideoTimeRatio") or 0) >= 0.85]
            if early:
                early_retention = round(sum(x for x in early if x is not None) / len(early) * 100, 1)
            if late:
                end_retention = round(sum(x for x in late if x is not None) / len(late) * 100, 1)

        matched_idea = ideas.get((p["title"] or "").lower())
        category = p["category"] or (matched_idea["category"] if matched_idea else "") or (
            "In This Town" if "in this town" in (p["title"] or "").lower() else "General"
        )

        analyzed.append(
            {
                "id": p["id"],
                "youtube_id": p["youtube_id"],
                "title": p["title"],
                "hook_text": p["hook_text"] or p["title"],
                "category": category,
                "published": p["published"],
                "publish_hour_ist": pub_ist.strftime("%H:%M IST") if pub_ist else None,
                "publish_weekday": pub_ist.strftime("%a") if pub_ist else None,
                "age_hours": round(age_hours, 1) if age_hours is not None else None,
                "duration_sec": p["duration_sec"],
                "views": views,
                "view_velocity_hr": velocity,
                "avg_view_duration": p["avg_view_duration"],
                "avg_view_pct": p["avg_view_pct"],
                "engaged_views": p["engaged_views"],
                "watch_minutes": p["watch_minutes"],
                "likes": p["likes"],
                "comments": p["comments"],
                "shares": p["shares"],
                "subs_gained": p["subs_gained"],
                "engagement_pct": engagement_pct,
                "sub_conv_per_1k": sub_conv_per_1k,
                "early_retention_pct": early_retention,
                "end_retention_pct": end_retention,
                "has_retention_curve": bool(ret_rows),
                "studio_csv_metrics": csv_match["metrics"] if csv_match else None,
                "snapshots": vid_snaps,
                "snap_growth_pct": snap_growth_pct,
                "snap_plateau": snap_plateau,
            }
        )

    # Compare peers in age bands (<24h, 24-72h, 72-168h, >168h)
    def band(h):
        if h is None:
            return "unknown"
        if h < 24:
            return "<24h"
        if h < 72:
            return "24-72h"
        if h < 168:
            return "72-168h"
        return ">168h"

    all_views = [x["views"] for x in analyzed if x["views"] is not None]
    channel_median = median(all_views) if all_views else 0

    plateau_items = []
    winners = []
    for item in analyzed:
        b = band(item["age_hours"])
        peers = [x["views"] for x in analyzed if x["youtube_id"] != item["youtube_id"] and band(x["age_hours"]) == b]
        peer_med = median(peers) if len(peers) >= 2 else channel_median
        item["age_band"] = b
        item["peer_median_views"] = round(peer_med, 1) if peer_med else None
        item["peer_ratio"] = round(item["views"] / peer_med, 2) if peer_med else None

        in_plateau_zone = 900 <= item["views"] <= 1650 and (item["age_hours"] or 0) >= 18
        stalled_velocity = item["view_velocity_hr"] is not None and item["view_velocity_hr"] < 25 and (item["age_hours"] or 0) >= 24

        if item["snap_plateau"] or (in_plateau_zone and stalled_velocity):
            item["diagnosis_status"] = "Plateau observed (~1.0k–1.6k)"
            plateau_items.append(item)
        elif item["peer_ratio"] is not None and item["peer_ratio"] >= 1.75 and item["views"] >= 1500:
            item["diagnosis_status"] = "Outperforming peers"
            winners.append(item)
        elif (item["age_hours"] or 0) < 18:
            item["diagnosis_status"] = "Early distribution (<18h)"
        elif item["peer_ratio"] is not None and item["peer_ratio"] <= 0.6:
            item["diagnosis_status"] = "Underperforming vs peers"
        else:
            item["diagnosis_status"] = "Baseline"

        facts = [
            f"Views: {item['views']:,} at age {item['age_hours']}h ({item['view_velocity_hr']} views/hr avg)"
        ]
        if item["duration_sec"] is not None:
            facts.append(f"Duration: {item['duration_sec']}s")
        if item["avg_view_pct"] is not None:
            facts.append(
                f"Avg % viewed: {item['avg_view_pct']:.1f}% (AVD {item['avg_view_duration']:.1f}s)"
                if item["avg_view_duration"] is not None
                else f"Avg % viewed: {item['avg_view_pct']:.1f}%"
            )
        else:
            facts.append("Per-video APV/AVD not yet synced for this video (run Sync Analytics).")
        if item["engagement_pct"] is not None:
            facts.append(f"Engagement rate: {item['engagement_pct']}% ({item['likes'] or 0} likes, {item['comments'] or 0} comments)")
        if item["sub_conv_per_1k"] is not None:
            facts.append(f"Subscriber conversion: {item['sub_conv_per_1k']} subs / 1k views")
        if item["has_retention_curve"]:
            facts.append(f"Retention curve pulled: early ~{item['early_retention_pct']}%, late ~{item['end_retention_pct']}%")
        if item["studio_csv_metrics"]:
            facts.append("Studio CSV metrics: " + ", ".join(f"{k}={v}" for k, v in item["studio_csv_metrics"].items()))

        explanations = []
        missing = []
        if not item["has_retention_curve"]:
            missing.append("Audience retention curve not pulled yet (use Targeted Report -> Audience retention).")
        if not item["studio_csv_metrics"]:
            missing.append("Stayed-to-watch / Swiped-away % is unavailable in YouTube Analytics API; import Studio CSV to verify hook swipe-away.")
        if item["avg_view_pct"] is not None and item["duration_sec"] is not None:
            if item["duration_sec"] > 60 and item["avg_view_pct"] < 75:
                explanations.append(
                    f"Possible explanation (not proven): Long Short ({item['duration_sec']}s) with {item['avg_view_pct']:.1f}% APV may lose retention before payoff; Shorts over 60s often require >75–85% APV to graduate past initial feed seed pools."
                )
            elif item["avg_view_pct"] < 65:
                explanations.append(
                    f"Possible explanation: APV of {item['avg_view_pct']:.1f}% suggests mid-video drop-off or slow opening hook."
                )
        if in_plateau_zone:
            explanations.append(
                "Observed leveling near 1,200–1,400 views reflects typical initial Shorts test-batch exhaustion when post-seed retention/swipe metrics do not clear the next expansion threshold — it is NOT a fixed platform cap or shadowban."
            )
        if item["engagement_pct"] is not None and item["engagement_pct"] < 2.0 and item["views"] >= 500:
            explanations.append(
                f"Low interaction density ({item['engagement_pct']}%): adding a curiosity comment prompt or payoff debate could raise engagement signals."
            )
        if not explanations:
            explanations.append("Continue monitoring snapshots and pull retention + Studio CSV swipe-away data before changing structure.")

        item["observed_facts"] = facts
        item["possible_explanations"] = explanations
        item["missing_signals"] = missing

    # Build actionable measurable experiments
    experiments = []
    if plateau_items:
        sample = plateau_items[0]
        experiments.append(
            {
                "hypothesis": "Tightening the first 2.5 seconds and trimming overall duration under 48s will increase APV and push distribution past the ~1,300-view test batch.",
                "measure": "Compare 24h & 48h views and APV against channel median",
                "youtube_id": sample["youtube_id"],
                "hours": 24,
                "expected_views": max(2000, int((channel_median or 1400) * 1.6)),
            }
        )
        experiments.append(
            {
                "hypothesis": "Replacing trailing hashtags/ellipses in titles with a curiosity-gap question under 55 chars will improve initial feed engagement.",
                "measure": "Views at 48h and engagement rate (%)",
                "youtube_id": sample["youtube_id"],
                "hours": 48,
                "expected_views": 2500,
            }
        )

    best = sorted(analyzed, key=lambda x: x["views"], reverse=True)[:5]
    worst = sorted([x for x in analyzed if (x["age_hours"] or 0) >= 24], key=lambda x: x["views"])[:5]

    return {
        "video_count": len(analyzed),
        "channel_median_views": round(channel_median, 1) if channel_median else None,
        "plateau_count": len(plateau_items),
        "outperforming_count": len(winners),
        "traffic_sources_available": bool(traffic_summary),
        "videos": analyzed,
        "best_shorts": best,
        "worst_shorts": worst,
        "proposed_experiments": experiments,
        "note": "Observed facts are separated from hypotheses. YouTube Shorts test batches commonly pause around 1k–1.5k views when seed signals plateau; this is not a hardcoded cap or shadowban.",
    }


def publish_time_recommendations(cid: int) -> dict:
    pubs = rows("SELECT views,published,avg_view_pct FROM publications WHERE channel=:c", c=cid)
    buckets: dict[int, list[dict]] = {}
    for p in pubs:
        dt = _parse_pub_dt(p["published"])
        if not dt or p["views"] is None:
            continue
        ist = dt.astimezone(IST)
        buckets.setdefault(ist.hour, []).append({"views": p["views"], "apv": p["avg_view_pct"]})

    total = sum(len(v) for v in buckets.values())
    if total < 5 or len(buckets) < 2:
        return {
            "evidence_sufficient": False,
            "sample_size": total,
            "recommended_windows": [],
            "reason": f"Only {total} synced uploads across {len(buckets)} hour bucket(s). Collect at least 5 uploads across multiple hours before recommending optimal Asia/Kolkata windows.",
            "hourly_breakdown": [
                {
                    "hour_ist": f"{h:02d}:00",
                    "uploads": len(items),
                    "median_views": round(median(x["views"] for x in items)),
                }
                for h, items in sorted(buckets.items())
            ],
        }

    ranked = []
    for h, items in buckets.items():
        ranked.append(
            {
                "hour_ist": f"{h:02d}:00",
                "uploads": len(items),
                "median_views": round(median(x["views"] for x in items)),
                "avg_views": round(sum(x["views"] for x in items) / len(items)),
            }
        )
    ranked.sort(key=lambda x: (x["median_views"], x["uploads"]), reverse=True)
    return {
        "evidence_sufficient": True,
        "sample_size": total,
        "recommended_windows": [r["hour_ist"] for r in ranked[:3]],
        "reason": f"Based on {total} synced uploads on this channel (Asia/Kolkata upload time).",
        "hourly_breakdown": sorted(ranked, key=lambda x: x["hour_ist"]),
    }


def run_autonomous_research(ch: dict, custom_query: str | None = None) -> dict:
    yt = service(credentials(ch))
    competitors = json.loads(ch.get("competitors_json") or "[]")
    queries = []
    if custom_query:
        queries.append(custom_query.strip())
    else:
        queries.extend(competitors)
        skill_key = "toon" if ch["skill"] == "toon" else "roblox"
        # Use up to 2 rotating search queries per autonomous run to protect Data API quota (100 units/search)
        limit_q = 2 if quota_today() < int(get_setting("quota_daily_limit", "8000") or 8000) * 0.7 else 0
        pool = CHANNEL_RESEARCH_TOPICS.get(skill_key, [ch["niche"]])
        if limit_q and pool:
            seen_q = {
                r["q"]
                for r in rows(
                    "SELECT DISTINCT json_extract(data,'$.query') AS q FROM records WHERE channel=:c AND kind='Research' AND created>datetime('now','-48 hours')",
                    c=ch["id"],
                )
                if r.get("q")
            }
            fresh = [t for t in pool if t not in seen_q]
            queries.extend((fresh + pool)[:limit_q])

    if not queries:
        raise HTTPException(422, "Add a search keyword, competitor @handle, or competitor list first.")

    saved_count = 0
    breakouts = []
    sources_used = []
    now = datetime.now(timezone.utc)

    for q in queries:
        cached = rows(
            """SELECT id FROM records WHERE channel=:c AND kind='Research'
            AND json_extract(data,'$.query')=:q AND created>datetime('now','-1 hour') LIMIT 1""",
            c=ch["id"],
            q=q,
        )
        if cached:
            sources_used.append({"query": q, "cached": True})
            continue

        handle = re.fullmatch(r"(?:https://(?:www\.)?youtube\.com/)?(@[\w.-]+)/*", q)
        chan_id_match = re.fullmatch(r"UC[\w-]{22}", q)
        if handle or chan_id_match:
            params = (
                {"part": "contentDetails,snippet,statistics", "forHandle": handle[1]}
                if handle
                else {"part": "contentDetails,snippet,statistics", "id": q}
            )
            result = call(ch, "channels.list", yt.channels().list(**params))
            if not result.get("items"):
                sources_used.append({"query": q, "error": "Channel not found"})
                continue
            playlist = result["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
            pl_res = call(
                ch,
                "playlistItems.list",
                yt.playlistItems().list(part="contentDetails", playlistId=playlist, maxResults=25),
            )
            ids = [v["contentDetails"]["videoId"] for v in pl_res.get("items", [])]
        else:
            if quota_today() + 101 > int(get_setting("quota_daily_limit", "8000") or 8000):
                sources_used.append({"query": q, "skipped": "Daily YouTube quota limit guard"})
                continue
            published_after = (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
            s_res = call(
                ch,
                "search.list",
                yt.search().list(
                    part="id",
                    q=q,
                    type="video",
                    order="viewCount",
                    videoDuration="short",
                    publishedAfter=published_after,
                    maxResults=15,
                ),
            )
            ids = [v["id"]["videoId"] for v in s_res.get("items", []) if v.get("id", {}).get("videoId")]

        if not ids:
            sources_used.append({"query": q, "videos": 0})
            continue

        items = call(
            ch,
            "videos.list",
            yt.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids[:25])),
        ).get("items", [])

        def age_days(v):
            dt = _parse_pub_dt(v["snippet"]["publishedAt"]) or now
            return max(0.05, (now - dt).total_seconds() / 86400)

        # Fetch true channel peer baselines for top discovered creators (3 units per channel)
        peer_pool_by_channel: dict[str, list[dict]] = {}
        for p in items:
            peer_pool_by_channel.setdefault(p["snippet"]["channelId"], []).append(p)
        if not (handle or chan_id_match):
            ranked_creators = sorted(
                items,
                key=lambda x: int(x.get("statistics", {}).get("viewCount", 0)) / (age_days(x) * 24),
                reverse=True,
            )
            checked_creators: set[str] = set()
            for top_v in ranked_creators:
                creator_cid = top_v["snippet"]["channelId"]
                if creator_cid in checked_creators or len(checked_creators) >= 3:
                    continue
                if quota_today() + 5 > int(get_setting("quota_daily_limit", "8000") or 8000):
                    break
                checked_creators.add(creator_cid)
                try:
                    ch_res = call(
                        ch,
                        "channels.list",
                        yt.channels().list(part="contentDetails,statistics", id=creator_cid),
                    )
                    ch_items = ch_res.get("items") or []
                    if not ch_items:
                        continue
                    uploads_pl = ch_items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
                    pl_peer = call(
                        ch,
                        "playlistItems.list",
                        yt.playlistItems().list(part="contentDetails", playlistId=uploads_pl, maxResults=15),
                    )
                    peer_ids = [
                        x["contentDetails"]["videoId"]
                        for x in pl_peer.get("items", [])
                        if x.get("contentDetails", {}).get("videoId")
                    ]
                    if peer_ids:
                        peer_videos = call(
                            ch,
                            "videos.list",
                            yt.videos().list(part="snippet,statistics,contentDetails", id=",".join(peer_ids[:15])),
                        ).get("items", [])
                        existing_ids = {x["id"] for x in peer_pool_by_channel.get(creator_cid, [])}
                        for pv in peer_videos:
                            if pv["id"] not in existing_ids:
                                peer_pool_by_channel.setdefault(creator_cid, []).append(pv)
                                existing_ids.add(pv["id"])
                except Exception:
                    continue

        for v in items:
            days = age_days(v)
            creator_cid = v["snippet"]["channelId"]
            pool = peer_pool_by_channel.get(creator_cid, items)
            peers = [
                int(p["statistics"]["viewCount"])
                for p in pool
                if p["id"] != v["id"]
                and p["snippet"]["channelId"] == creator_cid
                and max(0.5, days / 3.0) <= age_days(p) <= max(7.0, days * 3.0)
                and "viewCount" in p.get("statistics", {})
            ]
            if len(peers) < 3:
                peers = [
                    int(p["statistics"]["viewCount"])
                    for p in pool
                    if p["id"] != v["id"]
                    and p["snippet"]["channelId"] == creator_cid
                    and "viewCount" in p.get("statistics", {})
                ]
            stats = v.get("statistics", {})
            vc = int(stats["viewCount"]) if "viewCount" in stats else 0
            likes = int(stats["likeCount"]) if "likeCount" in stats else 0
            comments = int(stats["commentCount"]) if "commentCount" in stats else 0
            dur_sec = _parse_iso_duration_sec(v["contentDetails"].get("duration", ""))
            desc = (v["snippet"].get("description") or "")[:240]
            signals = _extract_pattern_signals(v["snippet"]["title"], desc, dur_sec)
            comparison = {}
            is_breakout = False
            if len(peers) >= 3 and median(peers) > 0 and "viewCount" in stats:
                mult = round(vc / median(peers), 2)
                comparison = {
                    "same_channel_comparable_videos": len(peers),
                    "peer_median_views": round(median(peers)),
                    "multiple_of_peer_median": mult,
                }
                if mult >= 2.0:
                    is_breakout = True
                    comparison["breakout"] = True

            payload = {
                "query": q,
                "video_id": v["id"],
                "channel_id": creator_cid,
                "channel_url": f"https://www.youtube.com/channel/{creator_cid}",
                "creator": v["snippet"]["channelTitle"],
                "published": v["snippet"]["publishedAt"],
                "age_days": round(days, 2),
                "retrieved_at": now.isoformat(),
                "duration": v["contentDetails"]["duration"],
                "duration_sec": dur_sec,
                "description_snippet": desc,
                "views_per_hour": round(vc / (days * 24), 1),
                "like_pct": round(likes / vc * 100, 2) if vc > 0 else None,
                "comment_pct": round(comments / vc * 100, 2) if vc > 0 else None,
                "engagement_pct": round((likes + comments) / vc * 100, 2) if vc > 0 else None,
                "tags": (v["snippet"].get("tags") or [])[:8],
                **signals,
                **stats,
                **comparison,
            }
            execute(
                "INSERT INTO records(channel,kind,title,data,source) VALUES (:c,'Research',:t,:d,:s)",
                c=ch["id"],
                t=v["snippet"]["title"],
                d=json.dumps(payload),
                s="https://www.youtube.com/watch?v=" + v["id"],
            )
            saved_count += 1
            if is_breakout:
                breakouts.append(
                    {
                        "title": v["snippet"]["title"],
                        "creator": v["snippet"]["channelTitle"],
                        "source_url": "https://www.youtube.com/watch?v=" + v["id"],
                        "views": vc,
                        "multiple": comparison["multiple_of_peer_median"],
                        "hook_archetype": signals["hook_archetype"],
                        "video_id": v["id"],
                    }
                )
        sources_used.append({"query": q, "videos": len(items)})

    return {"saved": saved_count, "breakouts": breakouts, "sources": sources_used}
