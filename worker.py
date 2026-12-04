import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo
from googleapiclient.http import MediaFileUpload
from fastapi import HTTPException
from sqlalchemy import text
from db import ROOT, PRIVATE, execute, rows, transaction, log
from providers import credentials, service, verify
import adapters
import qc_reviewer

_RESOURCE_CACHE = {"ts": 0.0, "gpu": None}
_POST_JOB_HOOK = None


def set_post_job_hook(hook) -> None:
    """Register a non-blocking callback invoked right after a worker job completes."""
    global _POST_JOB_HOOK
    _POST_JOB_HOOK = hook


def get_system_resources() -> dict:
    """Return local disk, RAM, CPU, optional GPU, and AI usage telemetry."""
    du = shutil.disk_usage(PRIVATE)
    ram_total_mb = ram_avail_mb = None
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        ms = MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            ram_total_mb = round(ms.ullTotalPhys / (1024 * 1024))
            ram_avail_mb = round(ms.ullAvailPhys / (1024 * 1024))
    except Exception:
        pass
    now_ts = time.monotonic()
    if now_ts - _RESOURCE_CACHE["ts"] > 60:
        gpu = "CPU only"
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.free,memory.total", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=2,
            )
            if r.returncode == 0 and r.stdout.strip():
                gpu = r.stdout.strip().splitlines()[0]
        except Exception:
            pass
        _RESOURCE_CACHE["ts"] = now_ts
        _RESOURCE_CACHE["gpu"] = gpu
    return {
        "cpu_count": os.cpu_count() or 1,
        "ram_total_mb": ram_total_mb,
        "ram_avail_mb": ram_avail_mb,
        "disk_free_gb": round(du.free / (1024 ** 3), 2),
        "disk_total_gb": round(du.total / (1024 ** 3), 2),
        "gpu": _RESOURCE_CACHE["gpu"],
    }

DEFAULT_QC_RULES = {
    "min_width": 720,
    "min_height": 1280,
    "aspect_ratio": "9:16",
    "min_duration": 3.0,
    "max_duration": 180.0,
    "require_audio": True,
}


def validate_video_qc(video_row: dict, skill_id: str | None = None) -> dict:
    path = Path(video_row["path"])
    rules = dict(DEFAULT_QC_RULES)
    is_mock = False
    if skill_id:
        sk = rows("SELECT manifest,qc_rules FROM skills WHERE id=:s", s=skill_id)
        if sk:
            if sk[0]["manifest"] and json.loads(sk[0]["manifest"]).get("type") == "mock":
                is_mock = True
            if sk[0]["qc_rules"]:
                try:
                    rules.update(json.loads(sk[0]["qc_rules"]))
                except ValueError:
                    pass

    checks = {
        "file_exists": path.is_file(),
        "ffprobe_ok": False,
        "video_stream": False,
        "audio_stream": False,
        "hash_valid": False,
        "resolution_ok": False,
        "aspect_ratio_ok": False,
        "duration_ok": False,
    }
    issues = []
    if not checks["file_exists"]:
        issues.append("Output MP4 file missing on disk.")
        status = "Failed"
    else:
        try:
            res = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(path),
                ],
                capture_output=True,
                timeout=60,
                check=True,
            )
            info = json.loads(res.stdout)
            checks["ffprobe_ok"] = True
            vs = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
            aus = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
            checks["video_stream"] = vs is not None
            checks["audio_stream"] = aus is not None
            with path.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            checks["hash_valid"] = digest == video_row["hash"]
            if not checks["hash_valid"]:
                issues.append("File hash changed since registration.")
            if vs:
                w = int(vs["width"])
                h = int(vs["height"])
                dur = float(info["format"]["duration"])
                if is_mock:
                    checks["resolution_ok"] = w > 0 and h > 0
                    checks["aspect_ratio_ok"] = h > w
                    checks["duration_ok"] = dur > 0
                else:
                    checks["resolution_ok"] = w >= rules["min_width"] and h >= rules["min_height"]
                    ratio = w / h if h else 0
                    checks["aspect_ratio_ok"] = 0.50 <= ratio <= 0.62 if rules["aspect_ratio"] == "9:16" else True
                    checks["duration_ok"] = rules["min_duration"] <= dur <= rules["max_duration"]
                if not checks["resolution_ok"]:
                    issues.append(f"Resolution {w}x{h} below minimum {rules['min_width']}x{rules['min_height']}.")
                if not checks["aspect_ratio_ok"]:
                    issues.append(f"Aspect ratio {w}x{h} does not match {rules['aspect_ratio']}.")
                if not checks["duration_ok"]:
                    issues.append(f"Duration {dur:.1f}s outside [{rules['min_duration']}, {rules['max_duration']}]s.")
            if rules["require_audio"] and not checks["audio_stream"]:
                issues.append("Audio stream missing.")
        except Exception as exc:
            issues.append(f"FFprobe inspection failed: {type(exc).__name__}")

        if is_mock and not issues:
            status = "TestOnly"
        elif issues:
            status = "Failed"
        else:
            status = "Passed"

    report = {"status": status, "checks": checks, "issues": issues, "rules": rules}
    execute(
        "UPDATE videos SET qc_status=:s, qc_report=:r WHERE id=:i",
        s=status,
        r=json.dumps(report),
        i=video_row["id"],
    )
    return report


def inspect_file(path, channel, title, idea=None, skill_id=None, parent_video_id=None):
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )
    info = json.loads(result.stdout)
    stream = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if not stream or "mp4" not in info["format"]["format_name"]:
        raise HTTPException(422, "Select an MP4 file with a video stream.")
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    existing = rows("SELECT id FROM videos WHERE path=:p", p=str(path))
    if existing:
        vid = existing[0]["id"]
        execute(
            """UPDATE videos
            SET channel=:c, idea=:i, title=:t, hash=:h, duration=:d, width=:w,
                height=:height, audio=:a, size=:s, parent_video_id=COALESCE(:pv, parent_video_id),
                qc_status='Pending', creative_status='Pending'
            WHERE id=:vid""",
            c=channel,
            i=idea,
            t=title,
            h=digest,
            d=float(info["format"]["duration"]),
            w=stream["width"],
            height=stream["height"],
            a=any(s["codec_type"] == "audio" for s in info["streams"]),
            s=path.stat().st_size,
            pv=parent_video_id,
            vid=vid,
        )
    else:
        vid = execute(
            """INSERT INTO videos(channel,idea,title,path,hash,duration,width,height,audio,size,parent_video_id)
            VALUES (:c,:i,:t,:p,:h,:d,:w,:height,:a,:s,:pv)""",
            c=channel,
            i=idea,
            t=title,
            p=str(path),
            h=digest,
            d=float(info["format"]["duration"]),
            w=stream["width"],
            height=stream["height"],
            a=any(s["codec_type"] == "audio" for s in info["streams"]),
            s=path.stat().st_size,
            pv=parent_video_id,
        )
    vrow = rows("SELECT * FROM videos WHERE id=:i", i=vid)[0]
    qc = validate_video_qc(vrow, skill_id=skill_id)
    if qc["status"] == "TestOnly":
        execute("UPDATE videos SET creative_status='TestOnly' WHERE id=:i", i=vid)
    return vid


def stopped(job):
    return (
        rows("SELECT value FROM settings WHERE key='paused'")[0]["value"] == "1"
        or rows("SELECT state FROM jobs WHERE id=:i", i=job["id"])[0]["state"]
        != "Running"
    )


def _kill_process_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def generate(job, ch, data):
    skill_row = rows("SELECT manifest, source_dir FROM skills WHERE id=:s", s=job["skill"])[0]
    manifest = adapters.resolve_manifest(json.loads(skill_row["manifest"]), ROOT)
    directory = PRIVATE / "generation" / str(job["id"])
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "output.mp4"
    progress_file = directory / "progress.json"

    if manifest["type"] == "mock":
        args = [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=darkblue:s=180x320:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    else:
        res_info = get_system_resources()
        if res_info["disk_free_gb"] < 2.0:
            raise RuntimeError(f"Insufficient disk space ({res_info['disk_free_gb']} GB free; need >= 2 GB).")
        lesson_lines = [
            ln.strip()
            for ln in (ch.get("strategy_memory") or "").splitlines()
            if any(tag in ln for tag in ("[QC Lesson]", "[Retention Lesson]", "[Self-Learning]"))
        ]
        # Keep the most recent concise channel-isolated lessons plus per-script director instructions
        dedup_lessons = list(dict.fromkeys(lesson_lines))[-8:]
        gen_instr = str(data.get("generation_instructions") or "").strip()
        if gen_instr:
            dedup_lessons.append(f"[Director Instructions] {gen_instr}")
        lessons = "\n".join(dedup_lessons)[-2000:]
        request = {
            **data,
            "job_id": job["id"],
            "channel_id": ch["id"],
            "channel_name": ch["name"],
            "skill_id": job["skill"],
            "skill_dir": skill_row.get("source_dir") or "",
            "output_directory": str(directory),
            "quality_lessons": lessons,
        }
        if manifest["type"] == "http":
            adapters.http_job(
                manifest,
                request,
                lambda: stopped(job),
                lambda p: execute(
                    "UPDATE jobs SET progress=:p WHERE id=:i", p=p, i=job["id"]
                ),
            )
            inspect_file(path, ch["id"], data["concept"], job["idea"], skill_id=job["skill"])
            execute("UPDATE ideas SET stage='GENERATED' WHERE id=:i", i=job["idea"])
            return
        input_path = directory / "request.json"
        input_path.write_text(json.dumps(request, indent=2), encoding="utf8")
        args = [manifest["executable"], *manifest.get("arguments", []), str(input_path)]

    with subprocess.Popen(
        args,
        cwd=directory,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        start = time.monotonic()
        while process.poll() is None:
            if stopped(job) or time.monotonic() - start > 3600:
                _kill_process_tree(process)
                raise RuntimeError("Generation interrupted")
            if progress_file.is_file():
                try:
                    pf = json.loads(progress_file.read_text(encoding="utf-8"))
                    execute(
                        "UPDATE jobs SET progress=:p, processing=:s WHERE id=:i",
                        p=max(0, min(99, int(pf.get("progress", 0)))),
                        s=str(pf.get("stage", ""))[:120],
                        i=job["id"],
                    )
                except Exception:
                    pass
            time.sleep(0.5)
        if process.returncode:
            err = (process.stderr.read() if process.stderr else "")[-400:]
            raise RuntimeError(f"Generator failed: {err}".strip())

    is_diag = bool(data.get("diagnostic_draft", False))
    eff_skill = "mock" if (manifest["type"] == "mock" or is_diag) else job["skill"]
    vid = inspect_file(path, ch["id"], data["concept"], job["idea"], skill_id=eff_skill)

    # Creative AI Quality Review & Self-Correction Loop (for real production videos)
    if manifest["type"] != "mock" and not is_diag and not data.get("skip_creative_review"):
        execute(
            "UPDATE channels SET current_stage='Quality Review', human_status=:hs WHERE id=:c",
            hs=f"Reviewing {ch['name']} scene framing and narration synchronization.",
            c=ch["id"],
        )
        vrow = rows("SELECT * FROM videos WHERE id=:i", i=vid)[0]
        review = qc_reviewer.review_generated_video(vrow, ch, job, attempt=1)
        best_vid, best_score, best_review = vid, int(review.get("score") or 0), review
        max_corr = max(0, int(ch.get("max_correction_attempts") or 2))
        attempt = 1
        while review["status"] in ("NeedsCorrection", "Failed") and review.get("correction_instructions") and attempt <= max_corr:
            if stopped(job):
                break
            execute(
                "UPDATE jobs SET processing=:p WHERE id=:i",
                p=f"Creative correction attempt {attempt}/{max_corr}",
                i=job["id"],
            )
            execute(
                "UPDATE channels SET human_status=:hs WHERE id=:c",
                hs=f"Improving {ch['name']} scenes based on creative quality review (attempt {attempt}).",
                c=ch["id"],
            )
            corrected_mp4 = qc_reviewer.apply_targeted_correction(vrow, ch, job, review, attempt)
            if not corrected_mp4:
                log(ch["id"], f"Creative correction attempt {attempt} could not re-render video #{vid}")
                break
            vid = inspect_file(
                corrected_mp4,
                ch["id"],
                f"{data['concept']} (v{attempt + 1})",
                job["idea"],
                skill_id=eff_skill,
                parent_video_id=vrow["id"],
            )
            vrow = rows("SELECT * FROM videos WHERE id=:i", i=vid)[0]
            attempt += 1
            review = qc_reviewer.review_generated_video(vrow, ch, job, attempt=attempt)
            cur_score = int(review.get("score") or 0)
            if review["status"] == "Passed" or (best_review["status"] != "Passed" and cur_score >= best_score):
                best_vid, best_score, best_review = vid, cur_score, review

        if best_review["status"] == "Passed":
            vid, review = best_vid, best_review
        elif review["status"] != "Passed" and review["status"] != "Pending":
            hold_vid = best_vid if best_score > int(review.get("score") or 0) else vid
            hold_review = best_review if hold_vid == best_vid else review
            if job.get("idea"):
                execute("UPDATE ideas SET stage='QUALITY_CHECK' WHERE id=:i", i=job["idea"])
            execute(
                "UPDATE channels SET human_status=:hs WHERE id=:c",
                hs=f"{ch['name']} video held for manual review (Creative QC: {hold_review['status']}, score {hold_review.get('score')}).",
                c=ch["id"],
            )
            log(ch["id"], f"Creative quality check held video #{hold_vid} ({hold_review['status']}, {hold_review.get('score')}/100)")
            return

    if job.get("idea"):
        execute("UPDATE ideas SET stage='READY' WHERE id=:i", i=job["idea"])
    execute(
        "UPDATE channels SET human_status=:hs WHERE id=:c",
        hs=f"Video quality approved for {ch['name']}. Ready for scheduling.",
        c=ch["id"],
    )


CHANNEL_SEO_DEFAULTS = {
    "roblox": {
        "categoryId": "20",
        "tags": [
            "roblox",
            "roblox animation",
            "roblox shorts",
            "roblox story",
            "roblox storytelling",
            "in this town roblox",
            "3d roblox animation",
            "roblox stories shorts",
            "shorts",
        ],
        "desc_footer": "New 3D Roblox animated storytelling Shorts every day — original worlds, strange town rules, and fast twists. #roblox #robloxanimation #robloxstory #shorts",
    },
    "toon": {
        "categoryId": "1",
        "tags": [
            "3d cartoon shorts",
            "animated true stories",
            "toon animation",
            "cartoon storytelling",
            "3d animation shorts",
            "animated story",
            "weird true stories",
            "shorts",
        ],
        "desc_footer": "Original 3D cartoon animation Shorts — strange true stories, paradox twists, and fast visual storytelling. #shorts #animation #3dcartoon #truestory",
    },
}


def _build_upload_snippet(ch, data):
    skill = ch.get("skill") or ""
    seo = CHANNEL_SEO_DEFAULTS.get(skill, {})
    merged_tags = []
    seen = set()
    total_len = 0
    brand_tag = (ch.get("name") or "").strip().lower()
    raw_candidates = list(data.get("tags") or []) + ([brand_tag] if brand_tag else []) + list(seo.get("tags") or [])
    for t in raw_candidates:
        clean = str(t or "").strip()
        low = clean.lower()
        if not clean or low in seen:
            continue
        if total_len + len(clean) + (2 if merged_tags else 0) > 460:
            break
        seen.add(low)
        merged_tags.append(clean)
        total_len += len(clean) + (2 if len(merged_tags) > 1 else 0)

    desc = str(data.get("description") or "").strip()
    footer = seo.get("desc_footer", "")
    if footer and (not desc or (skill and skill not in desc.lower())):
        desc = (desc + ("\n\n" if desc else "") + footer).strip()

    default_cat = seo.get("categoryId", "24")
    cat = str(data.get("categoryId") or default_cat)
    if cat == "24" and default_cat != "24":
        cat = default_cat

    return {
        "title": str(data["title"])[:100],
        "description": desc[:5000],
        "tags": merged_tags,
        "categoryId": cat,
        "defaultLanguage": "en",
        "defaultAudioLanguage": "en",
    }


def upload(job, ch, data):
    video = rows(
        "SELECT * FROM videos WHERE id=:v AND channel=:c", v=job["video"], c=ch["id"]
    )[0]
    is_mock_video = bool(
        video.get("qc_status") == "TestOnly"
        or video.get("creative_status") == "TestOnly"
        or (
            video.get("idea")
            and rows("SELECT id FROM jobs WHERE skill='mock' AND idea=:i", i=video["idea"])
        )
    )
    is_diag_meta = False
    meta_path = Path(video["path"]).resolve().parent / "generation_meta.json"
    if meta_path.is_file():
        try:
            gm = json.loads(meta_path.read_text(encoding="utf-8"))
            is_diag_meta = gm.get("director_mode") in ("diagnostic_draft", "fallback", "deterministic_fallback")
        except Exception:
            pass
    if (data["privacyStatus"] != "private" or d_has_publish(data)) and (is_mock_video or is_diag_meta):
        raise ValueError("Mock, diagnostic, or fallback output is never eligible for publishing.")
    manual_override = bool(data.get("manual_override"))
    if not manual_override:
        if not is_mock_video and (data["privacyStatus"] != "private" or d_has_publish(data)):
            if video.get("creative_status") != "Passed":
                raise ValueError(f"Creative quality review must pass before publishing (status={video.get('creative_status')}).")
            min_score = int(ch.get("quality_min_score") or 80)
            if video.get("creative_score") is not None and int(video["creative_score"]) < min_score:
                raise ValueError(f"Creative quality score {video.get('creative_score')} below minimum {min_score}.")
        elif video.get("creative_status") in ("Failed", "NeedsCorrection"):
            raise ValueError("Creative quality review failed. Hold video for manual review.")
    dup_job = rows(
        """SELECT j.id FROM jobs j JOIN videos v ON v.id=j.video
        WHERE j.channel=:c AND j.kind='Upload' AND j.id!=:jid
        AND (j.video=:vid OR v.hash=:h) AND (j.remote IS NOT NULL OR j.state IN ('Running','Done'))""",
        c=ch["id"], jid=job.get("id", -1), vid=video["id"], h=video["hash"],
    )
    if dup_job:
        raise ValueError("Duplicate upload prevented: video already uploaded or in progress.")
    with open(video["path"], "rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != video["hash"]:
            raise ValueError("File changed")
    yt = service(credentials(ch))
    verify(ch, yt, ch["identity"])
    qc = validate_video_qc(video, skill_id="mock" if is_mock_video else None)
    if qc["status"] == "Failed" and not manual_override:
        raise ValueError("Quality validation failed: " + "; ".join(qc["issues"]))
    if qc["status"] == "TestOnly" and (data["privacyStatus"] != "private" or d_has_publish(data)):
        raise ValueError("Test-only clips cannot be published publicly or scheduled.")
    if (data["privacyStatus"] != "private" or d_has_publish(data)) and not ch["public"]:
        raise ValueError("Publishing permission required")
    status = {
        k: data[k]
        for k in (
            "privacyStatus",
            "selfDeclaredMadeForKids",
            "containsSyntheticMedia",
            "publishAt",
        )
        if k in data
    }
    if status.get("publishAt") and datetime.fromisoformat(
        status["publishAt"]
    ) <= datetime.now(timezone.utc):
        raise ValueError("Publish time has passed")
    if not video["audio"] or video["duration"] <= 0:
        raise ValueError("Quality validation failed")
    request = yt.videos().insert(
        part="snippet,status",
        body={
            "snippet": _build_upload_snippet(ch, data),
            "status": status,
        },
        media_body=MediaFileUpload(
            video["path"],
            mimetype="video/mp4",
            resumable=True,
            chunksize=8 * 1024 * 1024,
        ),
    )
    response = None
    execute(
        "INSERT INTO usage(channel,method,units) VALUES (:c,'videos.insert',1600)",
        c=ch["id"],
    )
    while response is None:
        if stopped(job):
            raise RuntimeError("Interrupted upload")
        progress, response = request.next_chunk(num_retries=3)
        if progress:
            execute(
                "UPDATE jobs SET progress=:p WHERE id=:i",
                p=int(progress.progress() * 100),
                i=job["id"],
            )
    execute("UPDATE jobs SET remote=:r WHERE id=:i", r=response["id"], i=job["id"])
    if video["idea"]:
        execute(
            "UPDATE ideas SET stage=:s WHERE id=:i",
            s="SCHEDULED" if data.get("publishAt") else "PUBLISHED",
            i=video["idea"],
        )
        execute(
            "UPDATE cycles SET state='Done' WHERE channel=:c AND idea=:i AND state IN ('Generating','Scheduled')",
            c=ch["id"],
            i=video["idea"],
        )
    else:
        execute(
            "UPDATE cycles SET state='Done' WHERE channel=:c AND day IN (SELECT day FROM cycles WHERE channel=:c AND state='Scheduled' ORDER BY day DESC LIMIT 1)",
            c=ch["id"],
        )
    pub_phrase = "published live on YouTube"
    if data.get("publishAt"):
        try:
            tz = ZoneInfo(ch.get("timezone") or "Asia/Kolkata")
            dt = datetime.fromisoformat(str(data["publishAt"])).astimezone(tz)
            pub_phrase = f"uploaded & scheduled for {dt.strftime('%Y-%m-%d %H:%M %Z')}"
        except Exception:
            pub_phrase = f"uploaded & scheduled ({data['publishAt']})"
    execute(
        "UPDATE channels SET current_stage='Done', human_status=:hs, next_task='Advance next cycle or monitor analytics', last_decision=:ld WHERE id=:c",
        hs=f"Done — {pub_phrase} (YouTube ID: {response['id']}).",
        ld=f"Uploaded video #{video['id']} ({response['id']})",
        c=ch["id"],
    )


def d_has_publish(data):
    return bool(data.get("publishAt"))


def recover():
    execute(
        "UPDATE jobs SET state='Review',error='Interrupted during execution. Inspect outputs before retrying.' WHERE state='Running'"
    )


dispatch_lock = Lock()


def tick():
    with dispatch_lock, transaction() as conn:
        job = (
            conn.execute(
                text("""SELECT q.* FROM jobs q LEFT JOIN skills s ON q.skill=s.id
          WHERE q.state='Queued' AND (SELECT value FROM settings WHERE key='paused')='0'
          AND (q.kind!='Generation' OR
            (SELECT COUNT(*) FROM jobs r WHERE r.skill=q.skill AND r.state='Running') <
            COALESCE(json_extract(s.manifest,'$.max_parallel'),1))
          AND (q.kind!='Upload' OR NOT EXISTS
            (SELECT 1 FROM jobs r WHERE r.channel=q.channel AND r.kind='Upload' AND r.state='Running'))
          ORDER BY q.id LIMIT 1""")
            )
            .mappings()
            .first()
        )
        if not job:
            return
        if (
            conn.execute(
                text("UPDATE jobs SET state='Running' WHERE id=:i AND state='Queued'"),
                {"i": job["id"]},
            ).rowcount
            != 1
        ):
            return
    try:
        ch = rows("SELECT * FROM channels WHERE id=:c", c=job["channel"])[0]
        (generate if job["kind"] == "Generation" else upload)(
            job, ch, json.loads(job["payload"])
        )
        execute(
            "UPDATE jobs SET state='Done',progress=100,updated=CURRENT_TIMESTAMP WHERE id=:i",
            i=job["id"],
        )
        log(ch["id"], job["kind"] + " completed")
        if _POST_JOB_HOOK:
            try:
                _POST_JOB_HOOK(dict(job))
            except Exception:
                pass
    except Exception as exc:
        cur = rows("SELECT state FROM jobs WHERE id=:i", i=job["id"])
        if cur and cur[0]["state"] == "Cancelled":
            log(job["channel"], job["kind"] + " cancelled")
            return
        message = (
            exc.detail
            if isinstance(exc, HTTPException)
            else str(exc)[:220] or "Check authorization, runtime, media and remote status."
        )
        execute(
            "UPDATE jobs SET state='Review',error=:e WHERE id=:i",
            i=job["id"],
            e=message,
        )
        log(job["channel"], job["kind"] + " needs review")
