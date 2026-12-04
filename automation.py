import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import text
from db import rows, execute, transaction, log
import analyzer
import insights
import monitor
import worker


def _channel_tz(ch) -> ZoneInfo:
    try:
        return ZoneInfo(ch.get("timezone") or "Asia/Kolkata")
    except Exception:
        return ZoneInfo("Asia/Kolkata")


def _set_status(cid: int, stage: str, human: str, next_task: str = "", decision: str | None = None):
    if decision is not None:
        execute(
            "UPDATE channels SET current_stage=:s, human_status=:h, next_task=:n, last_decision=:d WHERE id=:c",
            s=stage,
            h=human,
            n=next_task,
            d=decision,
            c=cid,
        )
    else:
        execute(
            "UPDATE channels SET current_stage=:s, human_status=:h, next_task=:n WHERE id=:c",
            s=stage,
            h=human,
            n=next_task,
            c=cid,
        )


def _parse_windows_and_days(ch) -> tuple[list[time], set[str], list[str]]:
    windows_raw = (ch.get("publishing_windows") or ch.get("window") or "18:00").split(",")
    windows = []
    window_labels = []
    for w in windows_raw:
        w = w.strip()
        try:
            tm = datetime.strptime(w, "%H:%M").time()
            windows.append(tm)
            window_labels.append(tm.strftime("%H:%M"))
        except ValueError:
            continue
    if not windows:
        default_tm = datetime.strptime("18:00", "%H:%M").time()
        windows = [default_tm]
        window_labels = ["18:00"]
    pairs = sorted(zip(windows, window_labels), key=lambda x: x[0])
    windows = [p[0] for p in pairs]
    window_labels = [p[1] for p in pairs]

    allowed_days = {
        d.strip()[:3].lower()
        for d in (ch.get("allowed_days") or "Mon,Tue,Wed,Thu,Fri,Sat,Sun").split(",")
        if d.strip()
    }
    if not allowed_days:
        allowed_days = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    return windows, allowed_days, window_labels


def _ceil_5min(dt: datetime) -> datetime:
    rem = dt.minute % 5
    add_mins = (5 - rem) if (rem or dt.second or dt.microsecond) else 0
    return dt.replace(second=0, microsecond=0) + timedelta(minutes=add_mins)


def compute_publish_slot(ch, local_now: datetime) -> dict:
    """Compute next upload publish time, using remaining today if normal windows already passed."""
    windows, allowed_days, window_labels = _parse_windows_and_days(ch)
    min_gap = max(0, int(ch.get("min_gap_hours") or 6))
    daily_limit = max(1, int(ch.get("daily_limit") or 1))
    existing_uploads = rows(
        "SELECT payload,created FROM jobs WHERE channel=:c AND kind='Upload' AND state!='Cancelled' ORDER BY id DESC LIMIT 20",
        c=ch["id"],
    )
    last_times = []
    per_day_counts: dict[str, int] = {}
    for j in existing_uploads:
        p = json.loads(j["payload"] or "{}")
        if p.get("publishAt"):
            try:
                dt = datetime.fromisoformat(p["publishAt"]).astimezone(local_now.tzinfo)
                last_times.append(dt)
                k = dt.date().isoformat()
                per_day_counts[k] = per_day_counts.get(k, 0) + 1
            except ValueError:
                pass
        elif j.get("created"):
            try:
                dt = datetime.fromisoformat(j["created"]).replace(tzinfo=ZoneInfo("UTC")).astimezone(local_now.tzinfo)
                k = dt.date().isoformat()
                per_day_counts[k] = per_day_counts.get(k, 0) + 1
            except ValueError:
                pass

    today_date = local_now.date()
    today_iso = today_date.isoformat()
    today_done = per_day_counts.get(today_iso, 0)
    today_allowed = today_date.strftime("%a").lower() in allowed_days

    if today_allowed and today_done < daily_limit:
        # 1. Prefer any remaining normal window today first
        for tm in windows:
            target = datetime.combine(today_date, tm, tzinfo=local_now.tzinfo)
            if target <= local_now + timedelta(minutes=15):
                continue
            if any(abs((target - lt).total_seconds()) < min_gap * 3600 for lt in last_times):
                continue
            return {
                "target": target,
                "is_same_day_catchup": False,
                "normal_windows": window_labels,
                "missed_windows": [],
                "summary": f"On normal schedule today at {target.strftime('%H:%M')} ({local_now.tzname() or 'local'}).",
            }

        # 2. All normal windows today already passed due to late start: fit into remaining time today without altering DB schedule
        missed = [
            tm.strftime("%H:%M")
            for tm in windows
            if datetime.combine(today_date, tm, tzinfo=local_now.tzinfo) <= local_now + timedelta(minutes=15)
        ]
        cutoff_today = datetime.combine(today_date, time(23, 50), tzinfo=local_now.tzinfo)
        cand = _ceil_5min(local_now + timedelta(minutes=20))
        while cand <= cutoff_today:
            if not any(abs((cand - lt).total_seconds()) < min_gap * 3600 for lt in last_times):
                missed_txt = ", ".join(missed) if missed else ", ".join(window_labels)
                return {
                    "target": cand,
                    "is_same_day_catchup": True,
                    "normal_windows": window_labels,
                    "missed_windows": missed,
                    "summary": (
                        f"Late-start catch-up today at {cand.strftime('%H:%M')} "
                        f"(missed {missed_txt}; returns to {', '.join(window_labels)} tomorrow)."
                    ),
                }
            cand += timedelta(minutes=5)

    # 3. Otherwise schedule on upcoming allowed days using normal decided windows
    for day_offset in range(1, 8):
        candidate_date = today_date + timedelta(days=day_offset)
        if candidate_date.strftime("%a").lower() not in allowed_days:
            continue
        if per_day_counts.get(candidate_date.isoformat(), 0) >= daily_limit:
            continue
        for tm in windows:
            target = datetime.combine(candidate_date, tm, tzinfo=local_now.tzinfo)
            if target <= local_now + timedelta(minutes=15):
                continue
            if any(abs((target - lt).total_seconds()) < min_gap * 3600 for lt in last_times):
                continue
            day_label = "tomorrow" if day_offset == 1 else target.strftime("%a %b %d")
            return {
                "target": target,
                "is_same_day_catchup": False,
                "normal_windows": window_labels,
                "missed_windows": [],
                "summary": f"Next normal slot {day_label} at {target.strftime('%H:%M')}.",
            }

    fallback = local_now + timedelta(hours=max(1, min_gap))
    return {
        "target": fallback,
        "is_same_day_catchup": False,
        "normal_windows": window_labels,
        "missed_windows": [],
        "summary": f"Next available slot at {fallback.strftime('%Y-%m-%d %H:%M')}.",
    }


def _next_publish_slot(ch, local_now: datetime) -> datetime:
    return compute_publish_slot(ch, local_now)["target"]


def describe_channel_schedule(ch, local_now: datetime | None = None) -> dict:
    tz = _channel_tz(ch)
    now = local_now or datetime.now(tz)
    plan = compute_publish_slot(ch, now)
    target = plan["target"]
    return {
        "normal_windows": plan["normal_windows"],
        "normal_windows_label": ", ".join(plan["normal_windows"]),
        "next_time_iso": target.isoformat(),
        "next_time_label": target.strftime("%H:%M %Z"),
        "next_date_label": "Today" if target.date() == now.date() else ("Tomorrow" if target.date() == now.date() + timedelta(days=1) else target.strftime("%a, %d %b")),
        "is_today": target.date() == now.date(),
        "is_same_day_catchup": plan["is_same_day_catchup"],
        "missed_windows": plan["missed_windows"],
        "summary": plan["summary"],
    }


def advance(ch, dispatch, allow_recovery: bool = False):
    tz = _channel_tz(ch)
    local = datetime.now(tz)
    day = local.date().isoformat()
    # Reconcile any Scheduled cycle whose Upload job already finished ('Done') so channels never stall at Publish/Scheduled
    finished_uploads = rows(
        """SELECT cy.day, j.remote FROM cycles cy
        JOIN videos v ON v.idea=cy.idea AND v.channel=cy.channel
        JOIN jobs j ON j.video=v.id AND j.channel=cy.channel
        WHERE cy.channel=:c AND cy.state='Scheduled' AND j.kind='Upload' AND j.state='Done' AND j.remote IS NOT NULL""",
        c=ch["id"],
    )
    for fu in finished_uploads:
        execute(
            "UPDATE cycles SET state='Done' WHERE channel=:c AND day=:d",
            c=ch["id"],
            d=fu["day"],
        )
    if finished_uploads and ch.get("current_stage") == "Scheduled":
        active_up = rows(
            "SELECT id FROM jobs WHERE channel=:c AND kind='Upload' AND state IN ('Queued','Running') LIMIT 1",
            c=ch["id"],
        )
        if not active_up:
            execute(
                "UPDATE channels SET current_stage='Done', next_task='Advance next cycle or monitor analytics' WHERE id=:c",
                c=ch["id"],
            )
            ch = rows("SELECT * FROM channels WHERE id=:c", c=ch["id"])[0]

    found = rows(
        "SELECT * FROM cycles WHERE channel=:c AND state IN ('Planning','Scripted','Generating') ORDER BY day LIMIT 1",
        c=ch["id"],
    )

    def active():
        state = rows(
            "SELECT enabled,mode,(SELECT value FROM settings WHERE key='paused') AS paused FROM channels WHERE id=:c",
            c=ch["id"],
        )[0]
        return (
            state["enabled"] and state["paused"] == "0" and state["mode"] == ch["mode"]
        )

    if not active():
        return
    if not found:
        # Auto-recover any failed cycle today if its job was retried OR its latest video now passes QC
        failed_today = rows(
            "SELECT * FROM cycles WHERE channel=:c AND day LIKE :dp AND state IN ('Gen_Failed','QC_Failed') ORDER BY day DESC LIMIT 1",
            c=ch["id"],
            dp=f"{day}%",
        )
        if failed_today:
            fc = failed_today[0]
            min_score = int(ch.get("quality_min_score") or 80)
            active_retry = rows(
                "SELECT id FROM jobs WHERE channel=:c AND idea=:i AND kind='Generation' AND state IN ('Queued','Running')",
                c=ch["id"],
                i=fc["idea"],
            )
            passed_vid = rows(
                "SELECT id, creative_score FROM videos WHERE channel=:c AND idea=:i AND qc_status='Passed' AND creative_status='Passed' ORDER BY id DESC LIMIT 1",
                c=ch["id"],
                i=fc["idea"],
            )
            if active_retry or (
                passed_vid
                and (passed_vid[0]["creative_score"] is None or int(passed_vid[0]["creative_score"]) >= min_score)
            ):
                execute(
                    "UPDATE cycles SET state='Generating' WHERE channel=:c AND day=:d",
                    c=ch["id"],
                    d=fc["day"],
                )
                found = rows("SELECT * FROM cycles WHERE channel=:c AND day=:d LIMIT 1", c=ch["id"], d=fc["day"])

    if not found:
        daily_limit = max(1, int(ch.get("daily_limit") or 1))
        done_today = rows(
            "SELECT COUNT(*) AS n FROM cycles WHERE channel=:c AND day LIKE :dp AND state IN ('Scheduled','Done')",
            c=ch["id"],
            dp=f"{day}%",
        )[0]["n"]
        if done_today >= daily_limit:
            _set_status(
                ch["id"],
                "Daily Cap Reached",
                f"{ch['name']} completed {done_today}/{daily_limit} daily cycle(s) today. Holding remaining backlog.",
                "Wait for next scheduled publishing day",
            )
            return

        max_queued = int(ch.get("max_queued") or 5)
        queued_count = rows(
            "SELECT COUNT(*) AS n FROM jobs WHERE channel=:c AND state IN ('Queued','Running')",
            c=ch["id"],
        )[0]["n"]
        if queued_count >= max_queued:
            _set_status(ch["id"], "Waiting", f"Queue full ({queued_count}/{max_queued}); waiting to advance.", "Monitor queue")
            return

        existing_today = rows(
            "SELECT day, state, idea FROM cycles WHERE channel=:c AND day LIKE :dp ORDER BY day",
            c=ch["id"],
            dp=f"{day}%",
        )
        # Do not auto-spawn another cycle in idle background ticks if the latest cycle today failed (avoid error loops)
        if existing_today and existing_today[-1]["state"] in ("Gen_Failed", "QC_Failed") and not allow_recovery:
            if ch.get("current_stage") in ("Ready", "Planning"):
                _set_status(
                    ch["id"],
                    "Attention Needed",
                    f"Latest cycle today stopped ({existing_today[-1]['state']}). Click Check & Run or Start Autopilot to launch a fresh cycle.",
                    "Retry or inspect latest video",
                )
            return
        slot_key = day if not any(r["day"] == day for r in existing_today) else f"{day}#{len(existing_today) + 1}"
        with transaction() as conn:
            if (
                conn.execute(
                    text(
                        "INSERT OR IGNORE INTO cycles(channel,day,state) VALUES (:c,:d,'Planning')"
                    ),
                    {"c": ch["id"], "d": slot_key},
                ).rowcount
                != 1
            ):
                return

        _set_status(ch["id"], "Analytics", f"Syncing {ch['name']} analytics and recent video performance.", "Autonomous research")
        try:
            insights.analytics(ch, 28)
            monitor.discover(ch)
            monitor.evaluate_and_learn(ch["id"])
        except Exception:
            pass

        if ch.get("auto_research", 1):
            _set_status(ch["id"], "Researching", f"Researching recent {ch['niche']} trends for {ch['name']}.", "AI Strategy & Concept Selection")
            try:
                analyzer.run_autonomous_research(ch)
            except Exception:
                pass
        if not active():
            return

        _set_status(ch["id"], "Strategizing", f"Analyzing retention and selecting next original concept for {ch['name']}.", "Write script")
        try:
            cycle_res = insights.run_strategist_action(ch, "full_strategy_cycle")
            sel = (cycle_res.get("result") or {}).get("selected_concept") or {}
            if not sel.get("concept") or not sel.get("script"):
                raise ValueError("Incomplete full_strategy_cycle output")
            plan = {
                "concept": str(sel["concept"]),
                "script": str(sel["script"]),
                "scenes": sel["scenes"] if isinstance(sel.get("scenes"), str) else json.dumps(sel.get("scenes") or ""),
                "hook": str(sel.get("opening_hook") or ""),
                "generation_instructions": str(sel.get("generation_instructions") or ""),
                "category": str(sel.get("category") or ch["niche"]),
                "metadata": sel.get("publishing_metadata") or {},
                "experiment": sel.get("experiment"),
            }
        except Exception:
            # Backward-compatible fallback to insights.plan (e.g. mocked test_daily_automation_mocked)
            plan = insights.plan(ch)

        # Prevent cross-channel duplicate concepts when channels share a generator
        existing_cross = rows("SELECT id FROM ideas WHERE title=:t", t=plan["concept"])
        concept_title = plan["concept"]
        if existing_cross:
            concept_title = f"{plan['concept']} ({ch['name']})"

        with transaction() as conn:
            idea = conn.execute(
                text(
                    "INSERT INTO ideas(channel,title,category,stage) VALUES (:c,:t,:cat,'SCRIPTED')"
                ),
                {"c": ch["id"], "t": concept_title, "cat": plan.get("category") or ""},
            ).lastrowid
            conn.execute(
                text(
                    "INSERT INTO scripts(idea,body,scenes,hooks,generation_instructions) VALUES (:i,:s,:p,:h,:g)"
                ),
                {
                    "i": idea,
                    "s": plan["script"],
                    "p": plan["scenes"],
                    "h": plan["hook"],
                    "g": plan.get("generation_instructions") or "",
                },
            )
            conn.execute(
                text(
                    "UPDATE cycles SET idea=:i,state='Scripted' WHERE channel=:c AND day=:d"
                ),
                {"i": idea, "c": ch["id"], "d": slot_key},
            )
        if plan.get("metadata"):
            insights.save(ch, "PublishingMeta", concept_title, plan["metadata"])
        exp = plan.get("experiment")
        if isinstance(exp, dict) and exp.get("hypothesis") and exp.get("measure"):
            insights.save(
                ch,
                "Experiment",
                str(exp["hypothesis"]),
                {
                    "experiment_slot": exp.get("experiment_slot"),
                    "variable_tested": str(exp.get("variable_tested") or ""),
                    "measure": str(exp["measure"]),
                    "target_apv_pct": exp.get("target_apv_pct", 75),
                    "target_duration_sec": exp.get("target_duration_sec"),
                    "expected_views": exp.get("expected_views"),
                    "hours": exp.get("hours", 48),
                    "status": "Pending",
                    "idea_id": idea,
                },
            )
        _set_status(
            ch["id"],
            "Scripted",
            f"Selected a new concept based on audience retention: {concept_title}.",
            "Generate video" if ch["mode"] == "Fully automatic" else "Awaiting user approval",
            decision=f"Selected '{concept_title}'",
        )
        if ch["mode"] != "Fully automatic" or not ch["public"] or ch["skill"] == "mock":
            return
        found = rows("SELECT * FROM cycles WHERE channel=:c AND day=:d LIMIT 1", c=ch["id"], d=slot_key)
        if not found:
            return

    cycle = found[0]
    if ch["mode"] != "Fully automatic" or not ch["public"] or ch["skill"] == "mock":
        return
    if not ch.get("auto_generate", 1) and cycle["state"] == "Scripted":
        return

    if cycle["state"] == "Scripted":
        _set_status(ch["id"], "Generating", f"Generating full-quality video for {ch['name']} using {ch['skill']}.", "Technical & Creative QC")
        dispatch("stage", {"idea": cycle["idea"], "stage": "APPROVED"})
        dispatch("generate", {"idea": cycle["idea"]})
        state = "Generating"
    elif cycle["state"] == "Generating":
        gen_jobs = rows(
            "SELECT id,state,error FROM jobs WHERE channel=:c AND idea=:i AND kind='Generation' ORDER BY id DESC LIMIT 1",
            c=ch["id"],
            i=cycle["idea"],
        )
        if gen_jobs and gen_jobs[0]["state"] in ("Queued", "Running"):
            return
        if gen_jobs and gen_jobs[0]["state"] in ("Review", "Cancelled"):
            execute(
                "UPDATE cycles SET state='Gen_Failed' WHERE channel=:c AND day=:d",
                c=ch["id"],
                d=cycle["day"],
            )
            _set_status(
                ch["id"],
                "Attention Needed",
                f"Generation #{gen_jobs[0]['id']} halted ({gen_jobs[0]['state']}): {(gen_jobs[0]['error'] or '')[:120]}",
                "Inspect generation error",
            )
            return
        video = rows(
            "SELECT * FROM videos WHERE channel=:c AND idea=:i ORDER BY id DESC LIMIT 1",
            c=ch["id"],
            i=cycle["idea"],
        )
        if not video:
            return
        v = video[0]
        qc = worker.validate_video_qc(v, skill_id=ch["skill"])
        min_score = int(ch.get("quality_min_score") or 80)
        creative_ok = v.get("creative_status") == "Passed" and (
            v.get("creative_score") is None or int(v["creative_score"]) >= min_score
        )
        if qc["status"] != "Passed" or not creative_ok:
            log(ch["id"], "Autopilot held video: failed technical or creative quality review")
            execute(
                "UPDATE cycles SET state='QC_Failed' WHERE channel=:c AND day=:d",
                c=ch["id"],
                d=cycle["day"],
            )
            _set_status(
                ch["id"],
                "Review Required",
                f"Video #{v['id']} held for manual review (Tech QC: {qc['status']}, Creative QC: {v.get('creative_status')}, Score: {v.get('creative_score')}).",
                "Manual review",
            )
            return

        # Load generated publishing metadata if saved
        meta_rows = rows(
            "SELECT data FROM records WHERE channel=:c AND kind='PublishingMeta' ORDER BY id DESC LIMIT 1",
            c=ch["id"],
        )
        meta = json.loads(meta_rows[0]["data"]) if meta_rows else {}
        slot = compute_publish_slot(ch, local)
        target = slot["target"]
        dispatch(
            "upload",
            {
                "video": v["id"],
                "title": str(meta.get("title") or v["title"])[:100],
                "description": str(meta.get("description") or ""),
                "tags": meta.get("tags") or [],
                "categoryId": str(meta.get("categoryId") or ("1" if ch["skill"] == "toon" else "20")),
                "privacyStatus": "private",
                "publishAt": target.isoformat(),
                "selfDeclaredMadeForKids": bool(ch["kids"]),
                "containsSyntheticMedia": bool(ch["synthetic"]),
            },
        )
        state = "Scheduled"
        if slot["is_same_day_catchup"]:
            missed_str = ", ".join(slot["missed_windows"] or slot["normal_windows"])
            normal_str = ", ".join(slot["normal_windows"])
            status_msg = (
                f"Late-start catch-up: normal {missed_str} slot passed, so today's upload is "
                f"scheduled for {target.strftime('%H:%M IST')} (returns to {normal_str} tomorrow)."
            )
            decision_msg = f"Catch-up scheduled #{v['id']} for {target.strftime('%H:%M IST')} today"
            log(ch["id"], f"Catch-up schedule: moved today's upload to {target.strftime('%H:%M')} (normal {normal_str} tomorrow)")
        else:
            status_msg = f"Video quality approved. Scheduled for {target.strftime('%Y-%m-%d %H:%M IST')}."
            decision_msg = f"Scheduled video #{v['id']} for {target.strftime('%H:%M IST')}"
        _set_status(
            ch["id"],
            "Scheduled",
            status_msg,
            "Track post-publish analytics",
            decision=decision_msg,
        )
    else:
        return
    execute(
        "UPDATE cycles SET state=:s WHERE channel=:c AND day=:d",
        s=state,
        c=ch["id"],
        d=cycle["day"],
    )
