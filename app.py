import asyncio
import json
import os
import re
import shutil
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from googleapiclient.errors import HttpError
from db import ROOT, PRIVATE, init, rows, execute, log, get_setting, set_setting, quota_today
import providers
import insights
import worker
import monitor
import automation
import adapters
import reports
import portfolio
import analyzer
import ai_provider
import qc_reviewer

load_dotenv(ROOT / ".env")
STAGES = "IDEA RESEARCHED SCRIPTED APPROVED GENERATING GENERATED QUALITY_CHECK READY SCHEDULED PUBLISHED ANALYZED".split()


def _discover_skill_dir(marker_rel: str, env_var: str) -> Path | None:
    env_val = os.getenv(env_var, "").strip()
    if env_val:
        ep = Path(env_val).expanduser().resolve()
        if ep.is_dir():
            return ep
    skills_home = Path.home() / ".gemini" / "config" / "skills"
    if skills_home.is_dir():
        for sub in skills_home.iterdir():
            if sub.is_dir() and (sub / marker_rel).is_file():
                return sub
    return None


def _bootstrap_local_manifests():
    """Load existing local skills/*.json manifests if present and valid."""
    for skill_id in ("roblox", "toon"):
        manifest_path = ROOT / "skills" / f"{skill_id}.json"
        if not manifest_path.is_file():
            continue
        row = rows("SELECT manifest FROM skills WHERE id=:s", s=skill_id)
        if not row:
            continue
        try:
            manifest = adapters.resolve_manifest(
                json.loads(manifest_path.read_text(encoding="utf-8-sig")), ROOT
            )
            adapters.validate(manifest)
            if not row[0]["manifest"]:
                execute(
                    "UPDATE skills SET manifest=:m WHERE id=:s",
                    m=json.dumps(manifest),
                    s=skill_id,
                )
        except Exception:
            pass

    # Record runtime inspection info for configured generators if present
    default_dirs = {
        "roblox": _discover_skill_dir("scripts/studio.mjs", "ROBLOX_SKILL_DIR"),
        "toon": _discover_skill_dir("scripts/toon.mjs", "TOON_SKILL_DIR"),
    }
    for sid, sdir in default_dirs.items():
        if sdir and sdir.is_dir():
            try:
                info = adapters.inspect_skill_folder(str(sdir))
                execute(
                    "UPDATE skills SET source_dir=:d, runtime_info=:r WHERE id=:s",
                    d=str(sdir),
                    r=json.dumps(info),
                    s=sid,
                )
            except Exception:
                pass


def _automation_readiness(ch: dict) -> dict:
    health = json.loads(ch.get("health_json") or "{}")
    ai_cfg = ai_provider.get_ai_config()
    skill_row = rows("SELECT * FROM skills WHERE id=:s", s=ch["skill"])
    skill_ok = bool(
        skill_row
        and skill_row[0]["manifest"]
        and ch["skill"] != "mock"
    )
    checks = {
        "channel_connected": bool(ch["connected"]),
        "data_api_ok": health.get("data_api") == "ok",
        "analytics_api_ok": health.get("analytics_api") == "ok",
        "publishing_auth_ok": health.get("publishing_auth") == "ok",
        "ai_configured": bool(ai_cfg["configured"]),
        "ai_budget_positive": int(ch.get("ai_limit") or 0) > 0,
        "real_generator_configured": skill_ok,
        "public_publishing_enabled": bool(ch["public"]),
    }
    checks["fully_automatic_ready"] = all(checks.values())
    return checks


@asynccontextmanager
async def lifespan(app):
    init()
    _bootstrap_local_manifests()
    worker.recover()
    scheduler = BackgroundScheduler()
    scheduler.add_job(worker.tick, "interval", seconds=3, max_instances=4)

    def expire():
        execute(
            "DELETE FROM records WHERE kind IN ('Research','Analytics','Report') AND created < datetime('now','-29 days')"
        )
        execute("DELETE FROM publications WHERE checked < datetime('now','-29 days')")
        execute("DELETE FROM snapshots WHERE created < datetime('now','-29 days')")

    expire()
    scheduler.add_job(expire, "interval", hours=1)

    last_sync_ts = {"t": 0.0}

    def observe_tick():
        if get_setting("auto_sync_enabled", "1") != "1":
            return
        interval_min = max(5, int(get_setting("sync_interval_minutes", "45") or 45))
        now_ts = datetime.now(timezone.utc).timestamp()
        if now_ts - last_sync_ts["t"] < interval_min * 60:
            return
        quota_limit = int(get_setting("quota_daily_limit", "8000") or 8000)
        if quota_today() >= quota_limit * 0.85:
            return
        last_sync_ts["t"] = now_ts
        for ch in rows("SELECT * FROM channels WHERE connected=1"):
            try:
                monitor.discover(ch)
            except Exception:
                log(
                    ch["id"],
                    "Publication sync unavailable. Check API quota and connection.",
                )

    scheduler.add_job(observe_tick, "interval", minutes=5, max_instances=1)

    def daily_report_job():
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
        if not rows(
            "SELECT id FROM daily_reports WHERE channel IS NULL AND report_date=:d",
            d=today,
        ):
            try:
                insights.generate_daily_report(None)
            except Exception:
                pass

    scheduler.add_job(daily_report_job, "interval", hours=4, max_instances=1)

    def automate():
        for ch in rows("SELECT * FROM channels WHERE enabled=1 AND connected=1"):
            try:
                automation.advance(
                    ch, lambda name, d: action(ch["id"], Action(action=name, fields=d))
                )
            except Exception:
                execute("UPDATE channels SET enabled=0 WHERE id=:c", c=ch["id"])
                log(
                    ch["id"],
                    "Automation paused after failure. Review configuration and cycle history.",
                )

    scheduler.add_job(automate, "interval", minutes=5, max_instances=1)

    def _on_worker_job_done(finished_job: dict) -> None:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return

        def _advance_after_job():
            try:
                ordered = sorted(
                    rows("SELECT * FROM channels WHERE enabled=1 AND connected=1 ORDER BY id"),
                    key=lambda item: 0 if item["id"] == finished_job.get("channel") else item["id"],
                )
                for citem in ordered:
                    try:
                        automation.advance(
                            citem,
                            lambda name, d, ch_id=citem["id"]: action(ch_id, Action(action=name, fields=d)),
                        )
                    except Exception:
                        pass
            except Exception:
                pass

        threading.Thread(target=_advance_after_job, daemon=True).start()

    worker.set_post_job_hook(_on_worker_job_done)
    scheduler.start()
    yield
    worker.set_post_job_hook(None)
    scheduler.shutdown()


app = FastAPI(title="Channel Desk", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def guard(request, call_next):
    if (
        request.method not in ("GET", "HEAD")
        and request.headers.get("x-channel-desk") != "local"
    ):
        return JSONResponse({"detail": "Use the local application."}, 403)
    try:
        return await call_next(request)
    except IntegrityError:
        return JSONResponse(
            {"detail": "This record already exists or conflicts with another channel."},
            409,
        )
    except HttpError as exc:
        return JSONResponse(
            {
                "detail": "Google rejected the request. Check quota, permissions and API availability."
            },
            429 if exc.resp.status == 429 else 502,
        )
    except Exception:
        return JSONResponse(
            {
                "detail": "Operation failed. Check the local configuration and supplied data."
            },
            500,
        )


def channel(cid):
    found = rows("SELECT * FROM channels WHERE id=:c", c=cid)
    if not found:
        raise HTTPException(404, "Channel does not exist.")
    return found[0]


class Action(BaseModel):
    action: str
    fields: dict = Field(default_factory=dict)


def required(data, key):
    value = str(data.get(key, "")).strip()
    if not value:
        raise HTTPException(422, "Enter " + key + ".")
    return value


def _build_live_monitor() -> dict:
    all_channels = rows("SELECT * FROM channels ORDER BY id")
    ch_names = {c["id"]: c["name"] for c in all_channels}
    all_jobs = rows(
        "SELECT id,channel,kind,skill,video,idea,state,progress,processing,error,remote,payload,created,updated "
        "FROM jobs ORDER BY id DESC LIMIT 120"
    )

    def _job_summary(j: dict) -> dict:
        p = {}
        try:
            p = json.loads(j.get("payload") or "{}")
        except Exception:
            pass
        return {
            "id": j["id"],
            "channel_id": j["channel"],
            "channel_name": ch_names.get(j["channel"], f"Channel {j['channel']}"),
            "kind": j["kind"],
            "skill": j.get("skill") or "",
            "state": j["state"],
            "progress": int(j.get("progress") or 0),
            "stage_text": str(j.get("processing") or "").strip(),
            "title": str(p.get("concept") or p.get("title") or j.get("remote") or f"{j['kind']} #{j['id']}"),
            "publish_at": p.get("publishAt") or "",
            "remote": str(j.get("remote") or ""),
            "error": str(j.get("error") or ""),
            "created": j.get("created") or "",
            "updated": j.get("updated") or "",
        }

    job_items = [_job_summary(j) for j in all_jobs]
    running_now = next((j for j in job_items if j["state"] == "Running"), None)
    queued_jobs = [j for j in job_items if j["state"] == "Queued"][:10]

    channels_live = []
    for c in all_channels:
        tz = automation._channel_tz(c)
        local_now = datetime.now(tz)
        today_iso = local_now.date().isoformat()
        cycles_today = rows(
            "SELECT cy.state, cy.day, cy.idea, i.title AS idea_title "
            "FROM cycles cy LEFT JOIN ideas i ON i.id=cy.idea "
            "WHERE cy.channel=:c AND cy.day LIKE :dp ORDER BY cy.day DESC",
            c=c["id"],
            dp=f"{today_iso}%",
        )
        done_today = sum(1 for cy in cycles_today if cy["state"] in ("Scheduled", "Done"))
        latest_cycle = cycles_today[0] if cycles_today else None
        ch_jobs = [j for j in job_items if j["channel_id"] == c["id"]]
        ch_active_job = next((j for j in ch_jobs if j["state"] == "Running"), None) or next(
            (j for j in ch_jobs if j["state"] == "Queued"), None
        )
        today_uploads = []
        for uj in ch_jobs:
            if uj["kind"] != "Upload" or uj["state"] == "Cancelled":
                continue
            pub_iso = uj["publish_at"]
            pub_label = ""
            is_for_today = False
            if pub_iso:
                try:
                    dt = datetime.fromisoformat(pub_iso).astimezone(tz)
                    pub_label = dt.strftime("%H:%M %Z")
                    is_for_today = dt.date() == local_now.date()
                except ValueError:
                    pass
            elif uj["created"]:
                try:
                    dt = datetime.fromisoformat(uj["created"]).replace(tzinfo=timezone.utc).astimezone(tz)
                    pub_label = dt.strftime("%H:%M %Z")
                    is_for_today = dt.date() == local_now.date()
                except ValueError:
                    pass
            if is_for_today:
                today_uploads.append(
                    {
                        "id": uj["id"],
                        "title": uj["title"],
                        "state": uj["state"],
                        "publish_at": pub_iso,
                        "publish_at_label": pub_label,
                        "remote": uj.get("remote") or "",
                    }
                )
        latest_upload = next(
            (j for j in ch_jobs if j["kind"] == "Upload" and j["state"] != "Cancelled"),
            None,
        )
        cycle_st = latest_cycle["state"] if latest_cycle else "Idle"
        cur_st = c.get("current_stage") or "Idle"
        latest_up_done = bool(
            latest_upload
            and latest_upload["state"] == "Done"
            and not ch_active_job
            and (cycle_st in ("Scheduled", "Done") or cur_st in ("Scheduled", "Done", "Daily Cap Reached"))
        )
        stage_display = cur_st
        if stage_display == "Scheduled" and latest_up_done:
            stage_display = "Done"
        elif stage_display in ("Ready", "Planning") and cycle_st in ("QC_Failed", "Gen_Failed") and not ch_active_job:
            stage_display = "Attention Needed"
        latest_vids = rows(
            "SELECT id,title,qc_status,creative_status,creative_score,created FROM videos WHERE channel=:c ORDER BY id DESC LIMIT 1",
            c=c["id"],
        )
        lv = latest_vids[0] if latest_vids else None
        channels_live.append(
            {
                "id": c["id"],
                "name": c["name"],
                "skill": c["skill"],
                "connected": bool(c["connected"]),
                "enabled": bool(c["enabled"]),
                "autopilot_active": bool(c.get("autopilot_active") or c["enabled"]),
                "mode": c["mode"],
                "public": bool(c["public"]),
                "timezone": c.get("timezone") or "Asia/Kolkata",
                "daily_limit": max(1, int(c.get("daily_limit") or 1)),
                "done_today": done_today,
                "current_stage": stage_display,
                "human_status": c.get("human_status") or "",
                "next_task": c.get("next_task") or "",
                "last_decision": c.get("last_decision") or "",
                "cycle_state": "Done" if (latest_cycle and latest_cycle["state"] == "Scheduled" and latest_up_done) else (latest_cycle["state"] if latest_cycle else "Idle"),
                "latest_upload_done": latest_up_done,
                "cycle_idea_title": (latest_cycle.get("idea_title") or "") if latest_cycle else "",
                "active_job": ch_active_job,
                "today_uploads": today_uploads,
                "latest_video": {
                    "id": lv["id"],
                    "title": lv["title"],
                    "qc_status": lv["qc_status"],
                    "creative_status": lv.get("creative_status"),
                    "creative_score": lv.get("creative_score"),
                }
                if lv
                else None,
                "schedule_plan": automation.describe_channel_schedule(c, local_now),
            }
        )

    noisy_phrases = (
        " requested",
        "Publication sync unavailable",
        "Global workspace settings updated",
        "AI provider configuration updated",
    )
    clean_events = []
    seen_keys = set()

    for j in job_items[:30]:
        if j["state"] == "Cancelled":
            continue
        if j["kind"] == "Generation":
            if j["state"] == "Running":
                title_msg = f"Generating video: {j['title']} ({j['progress']}%)"
                detail = j["stage_text"] or "Rendering video & voiceover"
                tone = "active"
            elif j["state"] == "Done":
                title_msg = f"Video ready: {j['title']}"
                detail = "Rendered and inspected for quality"
                tone = "done"
            elif j["state"] == "Review":
                title_msg = f"Video generation paused: {j['title']}"
                detail = j["error"][:140] or "Needs review"
                tone = "warn"
            else:
                title_msg = f"Queued for generation: {j['title']}"
                detail = f"Skill: {j['skill']}"
                tone = "schedule"
        else:
            pub_note = ""
            if j["publish_at"]:
                try:
                    dt = datetime.fromisoformat(j["publish_at"])
                    pub_note = f" for {dt.strftime('%d %b %H:%M')}"
                except ValueError:
                    pass
            if j["state"] == "Done":
                title_msg = f"Uploaded & scheduled{pub_note}: {j['title']}"
                detail = "Safe private upload completed"
                tone = "done"
            elif j["state"] == "Running":
                title_msg = f"Uploading video{pub_note}: {j['title']}"
                detail = "Sending video to YouTube Studio"
                tone = "active"
            elif j["state"] == "Review":
                title_msg = f"Upload paused: {j['title']}"
                detail = j["error"][:140] or "Needs attention"
                tone = "warn"
            else:
                title_msg = f"Scheduled upload queued{pub_note}: {j['title']}"
                detail = "Waiting for upload worker"
                tone = "schedule"
        ts = j["updated"] or j["created"]
        key = (j["channel_id"], title_msg)
        if key not in seen_keys:
            seen_keys.add(key)
            clean_events.append(
                {
                    "id": f"job-{j['id']}",
                    "channel_id": j["channel_id"],
                    "channel_name": j["channel_name"],
                    "title": title_msg,
                    "detail": detail,
                    "tone": tone,
                    "created": ts,
                }
            )

    raw_act = rows("SELECT * FROM activity ORDER BY id DESC LIMIT 80")
    for a in raw_act:
        msg = str(a.get("message") or "").strip()
        if not msg or any(n in msg for n in noisy_phrases):
            continue
        if msg in ("Generation completed", "Upload completed"):
            continue
        cid_a = a.get("channel")
        cname = ch_names.get(cid_a, "All Channels") if cid_a else "Workspace"
        lower = msg.lower()
        tone = (
            "warn"
            if any(w in lower for w in ("fail", "held", "error", "paused", "review", "halted"))
            else ("schedule" if "catch-up" in lower or "scheduled" in lower else "done")
        )
        key = (cid_a, msg)
        if key not in seen_keys:
            seen_keys.add(key)
            clean_events.append(
                {
                    "id": f"act-{a['id']}",
                    "channel_id": cid_a,
                    "channel_name": cname,
                    "title": msg,
                    "detail": "",
                    "tone": tone,
                    "created": a.get("created") or "",
                }
            )

    clean_events.sort(key=lambda x: str(x.get("created") or ""), reverse=True)

    ch_map = {c["id"]: c for c in all_channels}
    vid_scores = {v["id"]: v.get("creative_score") for v in rows("SELECT id, creative_score FROM videos")}
    upload_rows = rows(
        "SELECT id,channel,video,state,remote,error,payload,created FROM jobs "
        "WHERE kind='Upload' AND state!='Cancelled' ORDER BY id DESC LIMIT 40"
    )
    scheduled_videos = []
    for uj in upload_rows:
        p = {}
        try:
            p = json.loads(uj.get("payload") or "{}")
        except Exception:
            pass
        c_obj = ch_map.get(uj["channel"])
        if not c_obj:
            continue
        tz = automation._channel_tz(c_obj)
        now_local = datetime.now(tz)
        normal_wins = automation._parse_windows_and_days(c_obj)[2]
        pub_iso = str(p.get("publishAt") or "").strip()
        date_label = "—"
        time_label = "Immediate / Unscheduled"
        countdown_label = ""
        is_upcoming = False
        is_catchup = False
        sort_key_ts = str(uj.get("created") or "")
        if pub_iso:
            try:
                dt_local = datetime.fromisoformat(pub_iso).astimezone(tz)
                is_upcoming = dt_local > now_local
                if dt_local.date() == now_local.date():
                    date_label = f"Today ({dt_local.strftime('%d %b')})"
                elif dt_local.date() == now_local.date() + timedelta(days=1):
                    date_label = f"Tomorrow ({dt_local.strftime('%d %b')})"
                else:
                    date_label = dt_local.strftime("%a, %d %b")
                time_label = dt_local.strftime("%H:%M %Z")
                if is_upcoming:
                    mins = max(1, int((dt_local - now_local).total_seconds() // 60))
                    countdown_label = f"In {mins // 60}h {mins % 60}m" if mins >= 60 else f"In {mins}m"
                else:
                    countdown_label = "Publish time passed"
                is_catchup = dt_local.strftime("%H:%M") not in normal_wins
                sort_key_ts = dt_local.isoformat()
            except ValueError:
                pass
        st = uj["state"]
        if st == "Done" and uj.get("remote"):
            status_label = "Scheduled on YouTube" if is_upcoming else "Published on YouTube"
        elif st == "Running":
            status_label = "Uploading now"
        elif st == "Queued":
            status_label = "Queued to upload"
        elif st == "Review":
            status_label = "Upload paused (Review)"
        else:
            status_label = st
        scheduled_videos.append(
            {
                "id": uj["id"],
                "channel_id": uj["channel"],
                "channel_name": c_obj["name"],
                "video_id": uj.get("video"),
                "title": str(p.get("title") or f"Upload #{uj['id']}"),
                "creative_score": vid_scores.get(uj.get("video")),
                "publish_at_iso": pub_iso,
                "schedule_date_label": date_label,
                "schedule_time_label": time_label,
                "countdown_label": countdown_label,
                "normal_window": ", ".join(normal_wins),
                "is_upcoming": is_upcoming,
                "is_catchup": is_catchup,
                "status_label": status_label,
                "state": st,
                "youtube_id": uj.get("remote") or "",
                "error": str(uj.get("error") or ""),
                "_sort": sort_key_ts,
            }
        )
    scheduled_videos.sort(
        key=lambda x: (0 if x["is_upcoming"] else 1, x["_sort"] if x["is_upcoming"] else ""),
    )
    upcoming = [s for s in scheduled_videos if s["is_upcoming"]]
    past = sorted([s for s in scheduled_videos if not s["is_upcoming"]], key=lambda x: x["_sort"], reverse=True)
    scheduled_videos = [{k: v for k, v in row.items() if k != "_sort"} for row in (upcoming + past)[:25]]

    return {
        "running_now": running_now,
        "queued_jobs": queued_jobs,
        "queued_count": (1 if running_now else 0) + len([j for j in job_items if j["state"] == "Queued"]),
        "channels": channels_live,
        "scheduled_videos": scheduled_videos,
        "clean_events": clean_events[:35],
    }


@app.get("/api/workspace/{cid}")
def workspace(cid: int, days: int = 28):
    ch = channel(cid)
    return {
        "portfolio": portfolio.overview(days),
        "published": rows(
            """SELECT youtube_id,title,published,views,likes,comments,shares,duration_sec,
            watch_minutes,avg_view_duration,avg_view_pct,engaged_views,subs_gained,category
            FROM publications WHERE channel=:c ORDER BY published DESC""",
            c=cid,
        ),
        "findings": monitor.findings(cid),
        "plateau": analyzer.analyze_plateaus(cid),
        "timing": analyzer.publish_time_recommendations(cid),
        "channels": rows("SELECT * FROM channels ORDER BY id"),
        "clients": providers.clients(),
        "skills": rows(
            "SELECT id,name,manifest,manifest IS NOT NULL AS configured,qc_rules,source_dir,runtime_info FROM skills"
        ),
        "ideas": rows("SELECT * FROM ideas WHERE channel=:c ORDER BY id DESC", c=cid),
        "scripts": rows(
            "SELECT s.*,i.title FROM scripts s JOIN ideas i ON i.id=s.idea WHERE i.channel=:c ORDER BY s.id DESC",
            c=cid,
        ),
        "videos": rows(
            "SELECT id,idea,title,duration,width,height,audio,size,qc_status,qc_report,creative_status,creative_score,parent_video_id,created FROM videos WHERE channel=:c ORDER BY id DESC",
            c=cid,
        ),
        "creative_reviews": [
            {
                **r,
                "rubric": json.loads(r["rubric_json"] or "{}"),
                "issues": json.loads(r["issues_json"] or "[]"),
                "artifacts": json.loads(r["artifacts_inspected"] or "[]"),
            }
            for r in rows(
                "SELECT * FROM creative_reviews WHERE channel=:c ORDER BY id DESC LIMIT 40",
                c=cid,
            )
        ],
        "jobs": rows(
            "SELECT id,kind,skill,video,idea,state,progress,error,remote,processing,payload,created FROM jobs WHERE channel=:c ORDER BY id DESC",
            c=cid,
        ),
        "records": [
            {**r, "data": json.loads(r["data"])}
            for r in rows(
                "SELECT * FROM records WHERE channel=:c ORDER BY id DESC", c=cid
            )
        ],
        "daily_reports": [
            {**r, "data": json.loads(r["data"])}
            for r in rows(
                "SELECT * FROM daily_reports WHERE channel IS NULL OR channel=:c ORDER BY id DESC LIMIT 30",
                c=cid,
            )
        ],
        "activity": rows(
            "SELECT * FROM activity WHERE channel=:c OR channel IS NULL ORDER BY id DESC LIMIT 200",
            c=cid,
        ),
        "usage": rows(
            "SELECT method,SUM(units) units FROM usage WHERE channel=:c GROUP BY method",
            c=cid,
        ),
        "ai_config": ai_provider.get_ai_config(),
        "readiness": _automation_readiness(ch),
        "resources": worker.get_system_resources(),
        "live_monitor": _build_live_monitor(),
        "settings": {
            "sync_interval_minutes": int(get_setting("sync_interval_minutes", "45") or 45),
            "quota_daily_limit": int(get_setting("quota_daily_limit", "8000") or 8000),
            "auto_sync_enabled": get_setting("auto_sync_enabled", "1") == "1",
            "quota_today": quota_today(),
        },
        "paused": get_setting("paused", "0") == "1",
    }


@app.post("/api/ai/config")
def save_ai_config(payload: dict):
    if "provider" in payload and payload["provider"] in ai_provider.SUPPORTED_PROVIDERS:
        set_setting("ai_provider", str(payload["provider"]).strip())
    if "fallback_provider" in payload:
        set_setting("ai_fallback_provider", str(payload["fallback_provider"] or "none").strip())
    if "api_key" in payload and payload["api_key"] is not None:
        key_val = str(payload["api_key"]).strip()
        if key_val:
            ai_provider.save_gemini_key(key_val)
    if payload.get("clear_key"):
        ai_provider.save_gemini_key("")
    if "openai_api_key" in payload and payload["openai_api_key"] is not None:
        okey = str(payload["openai_api_key"]).strip()
        if okey:
            ai_provider.save_openai_key(okey)
    if "model" in payload:
        set_setting("ai_model", str(payload["model"]).strip())
    if "antigravity_model" in payload:
        set_setting("antigravity_model", str(payload["antigravity_model"]).strip())
    if "antigravity_effort" in payload:
        set_setting("antigravity_effort", str(payload["antigravity_effort"]).strip())
    if "openai_base_url" in payload:
        set_setting("openai_base_url", str(payload["openai_base_url"]).strip())
    if "openai_model" in payload:
        set_setting("openai_model", str(payload["openai_model"]).strip())
    if "ollama_base_url" in payload:
        set_setting("ollama_base_url", str(payload["ollama_base_url"]).strip())
    if "ollama_model" in payload:
        set_setting("ollama_model", str(payload["ollama_model"]).strip())
    if "temperature" in payload:
        temp = max(0.0, min(2.0, float(payload["temperature"])))
        set_setting("ai_temperature", str(temp))
    if "max_output_tokens" in payload:
        mt = max(512, min(65536, int(payload["max_output_tokens"])))
        set_setting("ai_max_tokens", str(mt))
    if "daily_budget" in payload:
        dbudget = max(0, min(2000, int(payload["daily_budget"])))
        set_setting("ai_daily_budget", str(dbudget))
    log(None, "AI provider configuration updated")
    return {"ok": True, "ai_config": ai_provider.get_ai_config()}


@app.get("/api/ai/models")
def get_ai_models(provider: str | None = None):
    cfg = ai_provider.get_ai_config()
    target = (provider or cfg["provider"]).strip()
    try:
        return {"provider": target, "models": ai_provider.list_provider_models(target)}
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Failed to retrieve {target} models: {str(exc)[:180]}")


@app.post("/api/ai/test")
def test_ai(payload: dict | None = None):
    payload = payload or {}
    cfg = ai_provider.get_ai_config()
    pname = str(payload.get("provider") or cfg["provider"]).strip()
    try:
        overrides = {
            k: payload[k]
            for k in ("model", "api_key", "base_url", "effort")
            if payload.get(k)
        }
        return ai_provider.test_provider_connection(pname, **overrides)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:
        log(None, f"AI error ({pname}): " + str(exc)[:160])
        raise HTTPException(502, f"{pname} connectivity test failed: {str(exc)[:200]}")


@app.post("/api/channels/{cid}/benchmark")
def benchmark_channel_ai(cid: int):
    ch = channel(cid)
    results = insights.benchmark_providers(ch)
    insights.save(ch, "Benchmark", f"AI Provider Benchmark · {ch['name']}", {"results": results})
    return {"ok": True, "results": results}


@app.post("/api/settings")
def update_global_settings(payload: dict):
    if "sync_interval_minutes" in payload:
        set_setting("sync_interval_minutes", max(5, min(1440, int(payload["sync_interval_minutes"]))))
    if "quota_daily_limit" in payload:
        set_setting("quota_daily_limit", max(100, min(100000, int(payload["quota_daily_limit"]))))
    if "auto_sync_enabled" in payload:
        set_setting("auto_sync_enabled", "1" if payload["auto_sync_enabled"] else "0")
    log(None, "Global workspace settings updated")
    return {"ok": True}


@app.post("/api/skills/inspect")
def inspect_skill(payload: dict):
    folder = str(payload.get("folder", "")).strip()
    if not folder:
        raise HTTPException(422, "Provide a local folder path.")
    try:
        return adapters.inspect_skill_folder(folder)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def action_dispatch(cid: int, name: str, fields: dict):
    return action(cid, Action(action=name, fields=fields))


@app.post("/api/channels/{cid}/actions")
def action(cid: int, request: Action):
    ch = channel(cid)
    d = request.fields
    action = request.action
    if action == "channel":
        execute(
            "INSERT INTO channels(name,niche,skill) VALUES (:n,:a,:s)",
            n=required(d, "name"),
            a=required(d, "niche"),
            s=required(d, "skill"),
        )
    elif action == "health_check":
        providers.check_health(ch, test_refresh=bool(d.get("test_refresh")))
    elif action == "profile":
        execute(
            "UPDATE channels SET niche=:n,strategy=:s,duration=:d,skill=:k,daily_limit=:l,public=:p WHERE id=:c",
            c=cid,
            n=required(d, "niche"),
            s=d.get("strategy", ""),
            d=required(d, "duration"),
            k=required(d, "skill"),
            l=max(1, int(d["daily_limit"])),
            p=int(d.get("public") is True),
        )
    elif action == "scheduler":
        windows = str(d.get("publishing_windows") or d.get("window") or ch["publishing_windows"] or ch["window"] or "18:00").strip()
        win_list = [w.strip() for w in windows.split(",") if w.strip()]
        if not win_list:
            raise HTTPException(422, "Enter publishing_windows.")
        for w in win_list:
            datetime.strptime(w, "%H:%M")
        win = str(d.get("window") or win_list[0]).strip()
        datetime.strptime(win, "%H:%M")
        execute(
            """UPDATE channels SET window=:w, publishing_windows=:pw, allowed_days=:ad,
            min_gap_hours=:mg, timezone=:tz, daily_limit=:dl, max_queued=:mq,
            auto_research=:ar, auto_generate=:ag WHERE id=:c""",
            w=win,
            pw=windows,
            ad=str(d.get("allowed_days") or "Mon,Tue,Wed,Thu,Fri,Sat,Sun"),
            mg=max(0, min(72, int(d.get("min_gap_hours", 6)))),
            tz=str(d.get("timezone") or "Asia/Kolkata"),
            dl=max(1, min(10, int(d.get("daily_limit", ch["daily_limit"])))),
            mq=max(1, min(25, int(d.get("max_queued", 5)))),
            ar=int(bool(d.get("auto_research", True))),
            ag=int(bool(d.get("auto_generate", True))),
            c=cid,
        )
    elif action == "competitors":
        raw_list = d.get("competitors", [])
        if isinstance(raw_list, str):
            raw_list = [x.strip() for x in re.split(r"[\n,]+", raw_list) if x.strip()]
        execute(
            "UPDATE channels SET competitors_json=:j WHERE id=:c",
            j=json.dumps(list(dict.fromkeys(raw_list))[:25]),
            c=cid,
        )
    elif action == "automation":
        mode = required(d, "mode")
        if mode not in ("Manual", "Semi-automatic", "Fully automatic"):
            raise HTTPException(422, "Unknown automation mode.")
        limit = int(d.get("ai_limit", 0))
        window = required(d, "window")
        datetime.strptime(window, "%H:%M")
        if not 0 <= limit <= 100:
            raise HTTPException(
                422, "Set a daily Gemini request budget between 0 and 100."
            )
        enabled = bool(d.get("enabled")) and mode != "Manual"
        if enabled and (not ch["connected"] or not limit):
            raise HTTPException(
                409, "Connect the channel and configure a positive Gemini budget first."
            )
        if (
            mode == "Fully automatic"
            and enabled
            and (
                not ch["public"]
                or ch["skill"] == "mock"
                or not rows(
                    "SELECT id FROM skills WHERE id=:s AND manifest IS NOT NULL",
                    s=ch["skill"],
                )
                or not ai_provider.get_ai_config()["configured"]
            )
        ):
            raise HTTPException(
                409,
                "Configure an AI provider, real generator, and authorize public publishing first.",
            )
        execute(
            "UPDATE channels SET mode=:m,enabled=:e,window=:w,ai_limit=:l,kids=:k,synthetic=:s WHERE id=:c",
            m=mode,
            e=int(enabled),
            w=window,
            l=limit,
            k=int(bool(d.get("kids"))),
            s=int(bool(d.get("synthetic"))),
            c=cid,
        )
    elif action == "connect":
        providers.connect(
            ch,
            required(d, "credential"),
            required(d, "identity"),
            d.get("monetary") is True,
        )
    elif action == "disconnect":
        if cid in providers.pending:
            raise HTTPException(409, "Finish authorization first.")
        if providers.keyring.get_password(providers.VAULT, str(cid)):
            providers.keyring.delete_password(providers.VAULT, str(cid))
        execute("UPDATE channels SET connected=0,enabled=0 WHERE id=:c", c=cid)
        execute("DELETE FROM publications WHERE channel=:c", c=cid)
        execute(
            "DELETE FROM records WHERE channel=:c AND kind IN ('Research','Analytics','Report')",
            c=cid,
        )
    elif action == "decision":
        rec = rows(
            "SELECT id FROM records WHERE id=:i AND kind='Recommendation' AND channel=:c",
            i=d["record"],
            c=cid,
        )
        if not rec:
            raise HTTPException(404, "Recommendation not found.")
        if d["decision"] == "Accept":
            execute(
                "INSERT INTO ideas(channel,title) VALUES (:c,:t)",
                c=cid,
                t=required(d, "concept"),
            )
        elif d["decision"] != "Reject":
            raise HTTPException(422, "Choose Accept or Reject.")
        execute(
            "UPDATE records SET kind=:k WHERE id=:i",
            k=d["decision"] + "ed recommendation",
            i=d["record"],
        )
    elif action == "report":
        reports.pull(
            ch,
            required(d, "report"),
            min(365, max(1, int(d.get("days", 28)))),
            d.get("video", ""),
            start_date=d.get("start_date") or None,
            end_date=d.get("end_date") or None,
        )
    elif action == "csv":
        reports.import_csv(ch, required(d, "title"), required(d, "csv"))
    elif action == "analytics":
        insights.analytics(
            ch,
            min(365, max(1, int(d.get("days", 28)))),
            start_date=d.get("start_date") or None,
            end_date=d.get("end_date") or None,
        )
        monitor.discover(ch)
    elif action == "research":
        if d.get("autonomous"):
            analyzer.run_autonomous_research(ch)
        else:
            insights.research(ch, required(d, "query"))
    elif action == "recommend":
        insights.recommend(ch, required(d, "prompt"))
    elif action == "strategist":
        insights.run_strategist_action(
            ch,
            required(d, "task"),
            str(d.get("note") or ""),
            provider_override=d.get("provider") or None,
        )
    elif action == "apply_idea":
        title = required(d, "title")
        existing = rows(
            "SELECT id FROM ideas WHERE channel=:c AND title=:t", c=cid, t=title
        )
        if existing:
            idea_id = existing[0]["id"]
        else:
            idea_id = execute(
                "INSERT INTO ideas(channel,title,category,stage) VALUES (:c,:t,:k,:st)",
                c=cid,
                t=title,
                k=d.get("category") or "",
                st="SCRIPTED" if d.get("script") else "IDEA",
            )
        if d.get("script"):
            execute(
                "INSERT INTO scripts(idea,body,scenes,hooks) VALUES (:i,:b,:s,:h)",
                i=idea_id,
                b=str(d["script"]),
                s=str(d.get("scenes") or ""),
                h=str(d.get("hook") or ""),
            )
        exp = d.get("experiment")
        if isinstance(exp, dict) and exp.get("hypothesis") and exp.get("measure"):
            insights.save(
                ch,
                "Experiment",
                str(exp["hypothesis"]),
                {
                    "measure": str(exp["measure"]),
                    "expected_views": exp.get("expected_views"),
                    "hours": exp.get("hours", 24),
                    "status": "Pending",
                    "idea_id": idea_id,
                },
            )
    elif action == "daily_report":
        scope = d.get("scope", "all")
        insights.generate_daily_report(None if scope == "all" else cid)
    elif action == "experiment":
        details = {
            "measure": required(d, "measure"),
            "outcome": d.get("outcome", ""),
            "status": d.get("status", "Pending"),
        }
        if d.get("youtube_id"):
            if not rows(
                "SELECT id FROM publications WHERE channel=:c AND youtube_id=:v",
                c=cid,
                v=d["youtube_id"],
            ):
                raise HTTPException(
                    422, "Select a synced publication from this channel."
                )
            try:
                expected = int(d["expected"])
                hours = int(d["hours"])
            except (ValueError, TypeError, KeyError):
                raise HTTPException(422, "Enter expected views and an observation age.")
            if expected < 0 or hours not in monitor.AGES:
                raise HTTPException(422, "Invalid prediction or observation age.")
            details.update(
                youtube_id=d["youtube_id"], expected_views=expected, hours=hours
            )
        insights.save(
            ch,
            "Experiment",
            required(d, "hypothesis"),
            details,
        )
    elif action == "idea":
        execute(
            "INSERT INTO ideas(channel,title,planned,category) VALUES (:c,:t,:p,:k)",
            c=cid,
            t=required(d, "title"),
            p=d.get("planned"),
            k=d.get("category"),
        )
    elif action == "media_edit":
        vid = int(d["video"])
        if not rows("SELECT id FROM videos WHERE channel=:c AND id=:v", c=cid, v=vid):
            raise HTTPException(404, "Video not found.")
        idea = d.get("idea") or None
        if idea and not rows(
            "SELECT id FROM ideas WHERE channel=:c AND id=:i", c=cid, i=idea
        ):
            raise HTTPException(404, "Idea not found.")
        execute(
            "UPDATE videos SET title=:t,idea=:i WHERE id=:v",
            t=required(d, "title"),
            i=idea,
            v=vid,
        )
    elif action == "qc_check":
        vid = int(d["video"])
        vrow = rows("SELECT * FROM videos WHERE channel=:c AND id=:v", c=cid, v=vid)
        if not vrow:
            raise HTTPException(404, "Video not found.")
        worker.validate_video_qc(vrow[0], skill_id=ch["skill"])
    elif action == "qc_rules":
        skill_id = required(d, "skill")
        rules = {
            "min_width": int(d.get("min_width", 720)),
            "min_height": int(d.get("min_height", 1280)),
            "aspect_ratio": str(d.get("aspect_ratio", "9:16")),
            "min_duration": float(d.get("min_duration", 3.0)),
            "max_duration": float(d.get("max_duration", 180.0)),
            "require_audio": bool(d.get("require_audio", True)),
        }
        execute("UPDATE skills SET qc_rules=:r WHERE id=:s", r=json.dumps(rules), s=skill_id)
    elif action in ("script", "stage", "generate"):
        idea = rows(
            "SELECT * FROM ideas WHERE id=:i AND channel=:c", i=int(d["idea"]), c=cid
        )
        if not idea:
            raise HTTPException(404, "Idea not found.")
        idea = idea[0]
        if action == "stage":
            if d["stage"] not in STAGES:
                raise HTTPException(422, "Unknown stage.")
            execute("UPDATE ideas SET stage=:s WHERE id=:i", s=d["stage"], i=idea["id"])
        elif action == "script":
            execute(
                "INSERT INTO scripts(idea,body,scenes,hooks,generation_instructions) VALUES (:i,:b,:s,:h,:g)",
                i=idea["id"],
                b=required(d, "body"),
                s=d.get("scenes", ""),
                h=d.get("hooks", ""),
                g=d.get("generation_instructions", ""),
            )
            execute("UPDATE ideas SET stage='SCRIPTED' WHERE id=:i", i=idea["id"])
        else:
            skill = d.get("skill") or ch["skill"]
            if idea["stage"] != "APPROVED" or not rows(
                "SELECT id FROM skills WHERE id=:s AND manifest IS NOT NULL", s=skill
            ):
                raise HTTPException(
                    409, "Approve the idea and configure its generator first."
                )
            scripts = rows(
                "SELECT * FROM scripts WHERE idea=:i ORDER BY id DESC LIMIT 1",
                i=idea["id"],
            )
            if not scripts:
                raise HTTPException(409, "Save a script first.")
            execute(
                "INSERT INTO jobs(channel,kind,skill,idea,payload) VALUES (:c,'Generation',:s,:i,:p)",
                c=cid,
                s=skill,
                i=idea["id"],
                p=json.dumps(
                    {
                        "concept": idea["title"],
                        "script": scripts[0]["body"],
                        "scenes": scripts[0]["scenes"],
                        "hook": scripts[0].get("hooks") or "",
                        "generation_instructions": scripts[0].get("generation_instructions") or "",
                        "duration_target": ch["duration"],
                        "aspect_ratio": "9:16",
                        "draft": bool(d.get("draft", False)),
                        "diagnostic_draft": bool(d.get("diagnostic_draft", False)),
                        "use_agent_director": bool(
                            d.get(
                                "use_agent_director",
                                True,
                            )
                        ),
                    }
                ),
            )
            execute("UPDATE ideas SET stage='GENERATING' WHERE id=:i", i=idea["id"])
    elif action == "creative_review":
        vid = int(d["video"])
        vrow = rows("SELECT * FROM videos WHERE channel=:c AND id=:v", c=cid, v=vid)
        if not vrow:
            raise HTTPException(404, "Video not found.")
        res_qc = qc_reviewer.review_generated_video(vrow[0], ch, None, attempt=1)
        min_score = int(ch.get("quality_min_score") or 80)
        if res_qc.get("status") == "Passed" and (res_qc.get("score") is None or int(res_qc["score"]) >= min_score):
            if vrow[0].get("idea"):
                execute("UPDATE ideas SET stage='READY' WHERE id=:i", i=vrow[0]["idea"])
                execute(
                    "UPDATE cycles SET state='Generating' WHERE channel=:c AND idea=:i AND state IN ('Gen_Failed','QC_Failed')",
                    c=cid,
                    i=vrow[0]["idea"],
                )
    elif action == "quality_settings":
        execute(
            "UPDATE channels SET max_correction_attempts=:mc, quality_min_score=:ms WHERE id=:c",
            mc=max(0, min(5, int(d.get("max_correction_attempts", 2)))),
            ms=max(40, min(95, int(d.get("quality_min_score", 75)))),
            c=cid,
        )
    elif action == "autopilot_toggle":
        en = bool(d.get("enabled"))
        if en:
            if not ch["connected"] or int(ch.get("ai_limit") or 0) <= 0:
                raise HTTPException(
                    409, "Connect the channel and set a positive AI budget before starting Autopilot."
                )
            if not ai_provider.get_ai_config()["configured"]:
                raise HTTPException(409, "Configure Antigravity or another AI provider in Settings first.")
            target_mode = d.get("mode") or (
                "Fully automatic"
                if ch["public"] and ch["skill"] != "mock"
                else ("Semi-automatic" if ch["mode"] == "Manual" else ch["mode"])
            )
            execute(
                "UPDATE channels SET enabled=1, autopilot_active=1, mode=:m, current_stage='Ready', human_status=:hs WHERE id=:c",
                m=target_mode,
                hs=f"Autopilot active ({target_mode}) — preparing next cycle.",
                c=cid,
            )
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                threading.Thread(
                    target=lambda: automation.advance(channel(cid), lambda n, f: action_dispatch(cid, n, f), allow_recovery=True),
                    daemon=True,
                ).start()
        else:
            execute(
                "UPDATE channels SET enabled=0, autopilot_active=0, current_stage='Paused', human_status='Autopilot paused by user.' WHERE id=:c",
                c=cid,
            )
    elif action == "autopilot_all":
        en = bool(d.get("enabled"))
        if not en:
            execute(
                "UPDATE channels SET enabled=0, autopilot_active=0, current_stage='Paused', human_status='Autopilot paused by user.'"
            )
        else:
            if not ai_provider.get_ai_config()["configured"]:
                raise HTTPException(409, "Configure Antigravity or another AI provider in Settings first.")
            for item in rows("SELECT * FROM channels ORDER BY id"):
                if not item["connected"]:
                    continue
                if int(item.get("ai_limit") or 0) <= 0:
                    execute("UPDATE channels SET ai_limit=15 WHERE id=:c", c=item["id"])
                target_mode = "Fully automatic" if (item["public"] and item["skill"] != "mock") else "Semi-automatic"
                execute(
                    "UPDATE channels SET enabled=1, autopilot_active=1, mode=:m, current_stage='Ready', human_status=:hs WHERE id=:c",
                    m=target_mode,
                    hs=f"Autopilot active ({target_mode}) — preparing next cycle.",
                    c=item["id"],
                )
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                def _kick_all():
                    for citem in rows("SELECT * FROM channels WHERE enabled=1 AND connected=1 ORDER BY id"):
                        threading.Thread(
                            target=lambda item=citem: automation.advance(
                                item, lambda n, f, ch_id=item["id"]: action_dispatch(ch_id, n, f), allow_recovery=True
                            ),
                            daemon=True,
                        ).start()

                threading.Thread(target=_kick_all, daemon=True).start()
    elif action == "autopilot_run_now":
        if not ch["connected"]:
            raise HTTPException(409, "Connect the channel first.")
        execute(
            "UPDATE channels SET enabled=1, autopilot_active=1 WHERE id=:c",
            c=cid,
        )
        fresh_ch = channel(cid)

        def _run_once():
            try:
                automation.advance(
                    fresh_ch, lambda name, fields: action_dispatch(cid, name, fields), allow_recovery=True
                )
            except Exception as exc:
                execute(
                    "UPDATE channels SET current_stage='Attention Needed', human_status=:hs WHERE id=:c",
                    hs=f"Autopilot cycle error: {str(exc)[:180]}",
                    c=cid,
                )
                log(cid, "Autopilot cycle paused: " + str(exc)[:160])

        threading.Thread(target=_run_once, daemon=True).start()
    elif action == "upload":
        v = rows(
            "SELECT * FROM videos WHERE id=:v AND channel=:c", v=int(d["video"]), c=cid
        )
        if not v or not ch["connected"]:
            raise HTTPException(409, "Select a library video and connect its channel.")
        if v[0].get("creative_status") in ("Failed", "NeedsCorrection"):
            raise HTTPException(409, "Video failed creative quality review. Hold for manual review.")
        is_diag_meta = False
        mp = Path(v[0]["path"]).resolve().parent / "generation_meta.json"
        if mp.is_file():
            try:
                is_diag_meta = json.loads(mp.read_text(encoding="utf-8")).get("director_mode") in (
                    "diagnostic_draft", "fallback", "deterministic_fallback"
                )
            except Exception:
                pass
        is_test_clip = v[0].get("qc_status") == "TestOnly" or v[0].get("creative_status") == "TestOnly" or is_diag_meta
        if is_test_clip and (d.get("privacyStatus") != "private" or d.get("publishAt")):
            raise HTTPException(409, "Diagnostic, fallback, or mock clips cannot be scheduled or published publicly.")
        if not is_test_clip and (d.get("privacyStatus") != "private" or d.get("publishAt")):
            if v[0].get("creative_status") != "Passed":
                raise HTTPException(409, "Unreviewed video cannot be scheduled or published. Run Creative QC first.")
            min_score = int(ch.get("quality_min_score") or 80)
            if v[0].get("creative_score") is not None and int(v[0]["creative_score"]) < min_score:
                raise HTTPException(409, f"Creative QC score {v[0]['creative_score']} below threshold {min_score}.")
        dup = rows(
            """SELECT j.id FROM jobs j JOIN videos vd ON vd.id=j.video
            WHERE j.channel=:c AND j.kind='Upload' AND (j.video=:vid OR vd.hash=:h)
            AND (j.remote IS NOT NULL OR j.state!='Cancelled')""",
            c=cid, vid=v[0]["id"], h=v[0]["hash"],
        )
        if dup:
            raise HTTPException(409, "Duplicate upload prevented: this video is already queued or published.")
        qc = worker.validate_video_qc(v[0], skill_id="mock" if is_test_clip else None)
        if qc["status"] == "Failed":
            raise HTTPException(409, "Video failed quality control: " + "; ".join(qc["issues"]))
        if len(required(d, "title")) > 100 or d.get("privacyStatus") not in (
            "private",
            "unlisted",
            "public",
        ):
            raise HTTPException(422, "Check title length and privacy.")
        if (d["privacyStatus"] != "private" or d.get("publishAt")) and not ch["public"]:
            raise HTTPException(409, "Enable publishing in channel settings first.")
        if d.get("publishAt"):
            dt = datetime.fromisoformat(d["publishAt"])
            if (
                not dt.tzinfo
                or dt <= datetime.now(timezone.utc)
                or d["privacyStatus"] != "private"
            ):
                raise HTTPException(
                    422, "Schedule a future time with private visibility."
                )
        else:
            d.pop("publishAt", None)
        today = datetime.now(ZoneInfo(ch.get("timezone") or "Asia/Kolkata")).date()
        count = sum(
            datetime.fromisoformat(r["created"])
            .replace(tzinfo=timezone.utc)
            .astimezone(ZoneInfo(ch.get("timezone") or "Asia/Kolkata"))
            .date()
            == today
            for r in rows(
                "SELECT created FROM jobs WHERE channel=:c AND kind='Upload' AND state!='Cancelled'",
                c=cid,
            )
        )
        if count >= ch["daily_limit"]:
            raise HTTPException(409, "Daily upload limit reached.")
        execute(
            "INSERT INTO jobs(channel,kind,video,payload) VALUES (:c,'Upload',:v,:p)",
            c=cid,
            v=v[0]["id"],
            p=json.dumps(d),
        )
    elif action == "publish_anyway":
        v = rows("SELECT * FROM videos WHERE id=:v AND channel=:c", v=int(d["video"]), c=cid)
        if not v or not ch["connected"]:
            raise HTTPException(409, "Select a library video and connect its channel.")
        video_row = v[0]
        if not ch["public"]:
            raise HTTPException(409, "Enable public/scheduled publishing in channel settings first.")
        mp = Path(video_row["path"]).resolve().parent / "generation_meta.json"
        is_diag_meta = False
        if mp.is_file():
            try:
                is_diag_meta = json.loads(mp.read_text(encoding="utf-8")).get("director_mode") in (
                    "diagnostic_draft", "fallback", "deterministic_fallback"
                )
            except Exception:
                pass
        if video_row.get("qc_status") == "TestOnly" or video_row.get("creative_status") == "TestOnly" or is_diag_meta:
            raise HTTPException(409, "Diagnostic, fallback, or mock clips cannot be published.")
        if not Path(video_row["path"]).is_file() or not video_row.get("audio") or float(video_row.get("duration") or 0) <= 0:
            raise HTTPException(409, "Video file is missing, silent, or invalid and cannot be published.")
        dup = rows(
            """SELECT j.id FROM jobs j JOIN videos vd ON vd.id=j.video
            WHERE j.channel=:c AND j.kind='Upload' AND (j.video=:vid OR vd.hash=:h)
            AND (j.remote IS NOT NULL OR j.state!='Cancelled')""",
            c=cid, vid=video_row["id"], h=video_row["hash"],
        )
        if dup:
            raise HTTPException(409, "Duplicate upload prevented: this video is already queued or published.")
        today = datetime.now(ZoneInfo(ch.get("timezone") or "Asia/Kolkata")).date()
        count = sum(
            datetime.fromisoformat(r["created"])
            .replace(tzinfo=timezone.utc)
            .astimezone(ZoneInfo(ch.get("timezone") or "Asia/Kolkata"))
            .date()
            == today
            for r in rows("SELECT created FROM jobs WHERE channel=:c AND kind='Upload' AND state!='Cancelled'", c=cid)
        )
        if count >= ch["daily_limit"]:
            raise HTTPException(409, "Daily upload limit reached.")

        base_title = re.sub(r"\s*\(v\d+\)\s*$", "", video_row["title"], flags=re.IGNORECASE).strip()
        meta: dict = {}
        idea_row = None
        script_row = None
        if video_row.get("idea"):
            found_idea = rows("SELECT * FROM ideas WHERE id=:i AND channel=:c", i=video_row["idea"], c=cid)
            if found_idea:
                idea_row = found_idea[0]
                base_title = idea_row["title"].strip() or base_title
            found_script = rows("SELECT * FROM scripts WHERE idea=:i ORDER BY id DESC LIMIT 1", i=video_row["idea"])
            if found_script:
                script_row = found_script[0]
        for pm in rows("SELECT title,data FROM records WHERE channel=:c AND kind='PublishingMeta' ORDER BY id DESC LIMIT 20", c=cid):
            if pm["title"].strip().lower() == base_title.lower() or base_title.lower() in pm["title"].strip().lower():
                try:
                    meta = json.loads(pm["data"] or "{}")
                    break
                except Exception:
                    pass

        is_toon = ch["skill"] == "toon"
        raw_title = str(meta.get("title") or base_title).strip()
        if "#" not in raw_title and len(raw_title) <= 82:
            raw_title = f"{raw_title} {'#animation #shorts' if is_toon else '#roblox #shorts'}"
        raw_title = raw_title[:100]

        desc = str(meta.get("description") or "").strip()
        if not desc:
            hook_line = str((script_row or {}).get("hooks") or "").strip()
            body_txt = str((script_row or {}).get("body") or "").strip()
            lead = hook_line or (body_txt.split(".")[0].strip() + "." if body_txt else base_title)
            tag_line = "#animation #3dcartoon #shorts #truestory" if is_toon else "#roblox #robloxanimation #robloxstory #shorts"
            desc = f"{lead}\n\n{tag_line}"

        derived_tags = list(meta.get("tags") or [])
        if not derived_tags:
            words = [w.lower() for w in re.findall(r"[A-Za-z0-9']+", base_title) if len(w) > 2]
            cat_words = [c.strip().lower() for c in str((idea_row or {}).get("category") or "").split("/") if c.strip()]
            derived_tags = [base_title.lower()] + cat_words + words[:6]

        tz = automation._channel_tz(ch)
        slot = automation.compute_publish_slot(ch, datetime.now(tz))
        target = slot["target"]
        upload_payload = {
            "video": video_row["id"],
            "title": raw_title,
            "description": desc,
            "tags": derived_tags,
            "categoryId": str(meta.get("categoryId") or ("1" if is_toon else "20")),
            "privacyStatus": "private",
            "publishAt": target.isoformat(),
            "selfDeclaredMadeForKids": bool(ch["kids"]),
            "containsSyntheticMedia": bool(ch["synthetic"]),
            "manual_override": True,
        }
        execute(
            "INSERT INTO jobs(channel,kind,video,idea,payload) VALUES (:c,'Upload',:v,:i,:p)",
            c=cid,
            v=video_row["id"],
            i=video_row.get("idea"),
            p=json.dumps(upload_payload),
        )
        if video_row.get("idea"):
            execute(
                "UPDATE cycles SET state='Scheduled' WHERE channel=:c AND idea=:i AND state IN ('QC_Failed','Gen_Failed')",
                c=cid,
                i=video_row["idea"],
            )
        execute(
            "UPDATE channels SET current_stage='Scheduled', human_status=:hs, next_task='Uploading manual override to YouTube', last_decision=:ld WHERE id=:c",
            hs=f"Publish Anyway queued #{video_row['id']} — scheduling for {target.strftime('%Y-%m-%d %H:%M IST')}.",
            ld=f"Publish Anyway (#{video_row['id']}) at {target.strftime('%H:%M IST')}",
            c=cid,
        )
        log(cid, f"Publish Anyway: scheduled #{video_row['id']} for {target.strftime('%Y-%m-%d %H:%M IST')}")
    elif action == "pause":
        execute(
            "UPDATE settings SET value=:v WHERE key='paused'",
            v="1" if d.get("paused") else "0",
        )
    elif action == "retry":
        result = rows(
            "SELECT * FROM jobs WHERE id=:i AND channel=:c AND state='Review' AND kind='Generation'",
            i=d["job"],
            c=cid,
        )
        if not result:
            raise HTTPException(409, "Only failed generation jobs can be retried.")
        execute(
            "UPDATE jobs SET state='Queued',error=NULL,progress=0 WHERE id=:i",
            i=d["job"],
        )
        if result[0].get("idea"):
            execute(
                "UPDATE cycles SET state='Generating' WHERE channel=:c AND idea=:i AND state IN ('Gen_Failed','QC_Failed')",
                c=cid,
                i=result[0]["idea"],
            )
    elif action == "cancel":
        execute(
            "UPDATE jobs SET state='Cancelled' WHERE id=:i AND channel=:c AND state IN ('Queued','Running')",
            i=d["job"],
            c=cid,
        )
    elif action == "manifest":
        skill_id = d.get("skill") or ch["skill"]
        if d.get("manifest"):
            manifest = d["manifest"] if isinstance(d["manifest"], dict) else json.loads(d["manifest"])
        else:
            path = ROOT / "skills" / (skill_id + ".json")
            if skill_id == "mock" or not path.is_file():
                raise HTTPException(
                    409, "Place a runtime manifest in the skills folder first."
                )
            manifest = json.loads(path.read_text(encoding="utf-8-sig"))
        manifest = adapters.resolve_manifest(manifest, ROOT)
        try:
            adapters.validate(manifest)
        except (ValueError, KeyError):
            raise HTTPException(422, "Invalid runtime manifest.")
        execute(
            "UPDATE skills SET manifest=:m, source_dir=COALESCE(:sd, source_dir) WHERE id=:s",
            m=json.dumps(manifest),
            sd=d.get("source_dir"),
            s=skill_id,
        )
        if d.get("source_dir"):
            try:
                info = adapters.inspect_skill_folder(d["source_dir"])
                execute("UPDATE skills SET runtime_info=:r WHERE id=:s", r=json.dumps(info), s=skill_id)
            except Exception:
                pass
    else:
        raise HTTPException(404, "Unknown action.")
    log(cid, action.capitalize() + " requested")
    return {"ok": True}


@app.post("/api/credentials")
def import_client(file: UploadFile):
    raw = file.file.read(131073)
    if len(raw) > 131072:
        raise HTTPException(422, "Client file is too large.")
    try:
        client = json.loads(raw)["installed"]
        if (
            client["auth_uri"] != "https://accounts.google.com/o/oauth2/auth"
            or client["token_uri"] != "https://oauth2.googleapis.com/token"
            or not client["client_id"]
            or not client["client_secret"]
        ):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "Select a Google desktop OAuth client JSON file.")
    folder = ROOT / "Credentials"
    folder.mkdir(exist_ok=True)
    for name in providers.clients():
        if (
            json.loads((folder / name).read_text(encoding="utf-8-sig"))["installed"][
                "client_id"
            ]
            == client["client_id"]
        ):
            raise HTTPException(409, "This desktop client is already available.")
    with (folder / ("desktop-" + uuid4().hex[:12] + ".json")).open("xb") as dest:
        dest.write(raw)
    log(None, "Desktop credential imported")
    return {"ok": True}


@app.post("/api/channels/{cid}/media")
def import_media(cid: int, file: UploadFile):
    ch = channel(cid)
    directory = PRIVATE / "media"
    directory.mkdir(exist_ok=True)
    path = directory / (uuid4().hex + ".mp4")
    try:
        with path.open("xb") as dst:
            shutil.copyfileobj(file.file, dst)
        worker.inspect_file(path, cid, Path(file.filename or "Video").stem, skill_id=ch["skill"])
    except Exception:
        path.unlink(missing_ok=True)
        raise
    log(cid, "Video imported")
    return {"ok": True}


@app.get("/api/channels/{cid}/media/{vid}")
def preview(cid: int, vid: int):
    item = rows("SELECT path FROM videos WHERE id=:i AND channel=:c", i=vid, c=cid)
    if not item:
        raise HTTPException(404, "Video not found.")
    return FileResponse(item[0]["path"], media_type="video/mp4")


@app.get("/api/events")
async def events(request: Request):
    async def stream():
        previous = None
        while not await request.is_disconnected():
            signature = rows(
                "SELECT (SELECT max(id) FROM activity) AS a,"
                "(SELECT sum(progress) FROM jobs) AS p,"
                "(SELECT group_concat(state) FROM jobs) AS s,"
                "COALESCE((SELECT group_concat(current_stage || ':' || COALESCE(human_status,'')) FROM channels),'') AS c,"
                "COALESCE((SELECT group_concat(state) FROM cycles),'') AS cy"
            )
            if signature != previous:
                yield "data: refresh\n\n"
                previous = signature
            await asyncio.sleep(2)

    return StreamingResponse(stream(), media_type="text/event-stream")


if (ROOT / "dist").exists():
    app.mount("/", StaticFiles(directory=ROOT / "dist", html=True), name="dashboard")
