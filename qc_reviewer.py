"""Multimodal Creative Quality Review & Targeted Self-Correction Engine."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from db import execute, rows, log, PRIVATE
import ai_provider

RUBRIC_CRITERIA = [
    "narration_visual_sync",
    "character_action_match",
    "props_and_environments",
    "camera_framing_zoom",
    "visual_storytelling_clarity",
    "scene_pacing_transitions",
    "character_env_consistency",
    "caption_sync_readability",
    "audio_quality_balance",
    "opening_hook_effectiveness",
    "static_or_repetitive_scenes",
    "generator_style_consistency",
]


def _extract_contact_sheet(mp4_path: Path, out_jpg: Path) -> bool:
    if out_jpg.is_file():
        return True
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(mp4_path),
                "-vf",
                "fps=1,scale=216:384,tile=6x6:padding=4:color=0x111111",
                "-frames:v",
                "1",
                "-update",
                "1",
                str(out_jpg),
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
        return out_jpg.is_file()
    except Exception:
        return False


def _audio_telemetry(mp4_path: Path) -> dict:
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "info", "-i", str(mp4_path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        txt = r.stderr or ""
        m_mean = re.search(r"mean_volume:\s*(-?[\d.]+)", txt)
        m_max = re.search(r"max_volume:\s*(-?[\d.]+)", txt)
        return {
            "mean_volume_db": float(m_mean.group(1)) if m_mean else None,
            "max_volume_db": float(m_max.group(1)) if m_max else None,
        }
    except Exception:
        return {}


def _discover_artifacts(video_row: dict, job_row: dict | None) -> tuple[Path, list[Path]]:
    mp4 = Path(video_row["path"]).resolve()
    gen_dir = mp4.parent
    candidates = [
        gen_dir / "review_sheet.jpg",
        gen_dir / "shot_sheet.jpg",
        gen_dir / "loop_seam.jpg",
        gen_dir / "generation_meta.json",
        gen_dir / "request.json",
    ]
    # Look for inner studio project dir (roblox_job_* or toon_job_*)
    has_fresh_review_sheet = (gen_dir / "review_sheet.jpg").is_file()
    for sub in gen_dir.iterdir():
        if sub.is_dir() and (sub.name.startswith("roblox_job_") or sub.name.startswith("toon_job_")):
            rel_list = [
                "script.json",
                "shots.json",
                "director_plan.json",
                "src/film.js",
                "data/timeline.json",
                "data/narration.sentences.json",
            ]
            if not has_fresh_review_sheet:
                rel_list.extend(["review/final.jpg", "review/sheet.jpg", "review/loop.jpg", "review/preview_sheet.jpg"])
            for rel in rel_list:
                p = sub / rel
                if p.is_file():
                    candidates.append(p)
    if not any(p.suffix == ".jpg" and p.is_file() for p in candidates):
        sheet = gen_dir / f"qc_sheet_{video_row['id']}.jpg"
        if _extract_contact_sheet(mp4, sheet):
            candidates.append(sheet)
    existing = [p for p in candidates if p.is_file()]
    return gen_dir, existing


def review_generated_video(video_row: dict, ch: dict, job_row: dict | None = None, attempt: int = 1) -> dict:
    """Run multimodal creative quality review on actual rendered frames & artifacts."""
    mp4 = Path(video_row["path"]).resolve()
    gen_dir, artifacts = _discover_artifacts(video_row, job_row)
    audio = _audio_telemetry(mp4)
    min_score = int(ch.get("quality_min_score") or 75)

    # Check if diagnostic_draft was used — diagnostic drafts are TestOnly and cannot pass production creative QC
    meta_file = gen_dir / "generation_meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if meta.get("director_mode") == "diagnostic_draft":
                res = {
                    "status": "Failed",
                    "score": 25,
                    "rubric": {k: {"score": 2, "evidence": "Diagnostic draft mode used"} for k in RUBRIC_CRITERIA},
                    "defects": [{"timestamp": "0:00", "scene_id": "all", "severity": "high", "issue": "Diagnostic draft fallback cannot enter production.", "fix_instruction": "Run with full AI skill director."}],
                    "correction_instructions": "Regenerate using full AI skill director.",
                    "recurring_lesson": "",
                    "artifacts_inspected": [str(a) for a in artifacts],
                }
                _persist_review(ch["id"], video_row["id"], job_row["id"] if job_row else None, attempt, res)
                return res
        except Exception:
            pass

    cli = ai_provider.find_antigravity_cli()
    jpgs = [a for a in artifacts if a.suffix.lower() in (".jpg", ".jpeg", ".png")]
    if not cli or not jpgs:
        # Honest fallback when multimodal inspection runtime or contact sheet is unavailable
        missing_msg = "Antigravity multimodal CLI unavailable" if not cli else "No visual frame sheets found to inspect"
        res = {
            "status": "Failed" if video_row.get("qc_status") == "Failed" else "Pending",
            "score": None,
            "rubric": {},
            "defects": [{"timestamp": "0:00", "scene_id": "n/a", "severity": "medium", "issue": f"Creative AI visual review skipped: {missing_msg}.", "fix_instruction": "Verify Antigravity CLI and contact sheets."}],
            "correction_instructions": "",
            "recurring_lesson": "",
            "artifacts_inspected": [str(a) for a in artifacts],
        }
        _persist_review(ch["id"], video_row["id"], job_row["id"] if job_row else None, attempt, res)
        return res

    artifact_list = "\n".join(f"- {a}" for a in artifacts[:14])
    prompt = (
        "You are a strict YouTube Shorts Creative Quality Reviewer.\n"
        "Inspect the ACTUAL generated image contact sheets and script/direction files listed below using your file/image reading tools. "
        "Do NOT invent or guess visual observations for any file you did not inspect.\n\n"
        f"Channel: {ch['name']} ({ch['niche']}, generator skill={ch['skill']})\n"
        f"Video title: {video_row['title']}\n"
        f"Video telemetry: {video_row['width']}x{video_row['height']}, {video_row['duration']:.2f}s, audio_mean_db={audio.get('mean_volume_db')}\n"
        f"Minimum passing score: {min_score}/100\n\n"
        f"Artifacts in `{gen_dir}`:\n{artifact_list}\n\n"
        "Evaluate EVERY ONE of these 12 rubric criteria (score 0-10 each, with concrete timestamped evidence from the frames & timeline/script):\n"
        "1. narration_visual_sync\n"
        "2. character_action_match\n"
        "3. props_and_environments\n"
        "4. camera_framing_zoom (check for excessive close/face zoom or clipped heads/captions)\n"
        "5. visual_storytelling_clarity\n"
        "6. scene_pacing_transitions\n"
        "7. character_env_consistency\n"
        "8. caption_sync_readability\n"
        "9. audio_quality_balance\n"
        "10. opening_hook_effectiveness\n"
        "11. static_or_repetitive_scenes\n"
        "12. generator_style_consistency\n\n"
        "Return ONLY valid JSON with exact keys:\n"
        "{\n"
        '  "overall_score": <integer 0-100>,\n'
        '  "status": "Passed" | "NeedsCorrection" | "Failed",\n'
        '  "rubric": { "<criterion>": {"score": <0-10>, "evidence": "<observed fact with timestamp>"} },\n'
        '  "defects": [ {"timestamp": "0:04", "scene_id": "S3", "severity": "high|medium|low", "issue": "...", "fix_instruction": "..."} ],\n'
        '  "correction_instructions": "<concise targeted edits for shots.json or src/film.js>",\n'
        '  "recurring_lesson": "<1-sentence rule for future videos on this channel>"\n'
        "}\n"
        f"Rule: If overall_score < {min_score} or any high-severity defect exists (e.g. excessive close-up zoom, narration mismatch, illegible captions, silent audio), status MUST be 'NeedsCorrection' (if fixable in shots.json/film.js) or 'Failed'."
    )

    cmd = [
        cli,
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--model",
        "gemini-4-hydrogen-medium",
        "--effort",
        "medium",
        "--mode",
        "accept-edits",
        "--dangerously-skip-permissions",
        "--print-timeout",
        "240s",
        "--add-dir",
        str(gen_dir),
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(gen_dir),
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=260,
        )
        envelope = json.loads((proc.stdout or "").strip())
        if envelope.get("status") != "SUCCESS":
            raise RuntimeError(envelope.get("error") or envelope.get("status") or "Review failed")
        raw = (envelope.get("response") or "").strip()
        cleaned = ai_provider._strip_json_fences(raw)
        parsed = json.loads(cleaned)
    except Exception as exc:
        res = {
            "status": "Failed",
            "score": 0,
            "rubric": {},
            "defects": [{"timestamp": "0:00", "scene_id": "review", "severity": "high", "issue": f"Creative review execution failed: {str(exc)[:180]}", "fix_instruction": "Inspect generated video manually."}],
            "correction_instructions": "",
            "recurring_lesson": "",
            "artifacts_inspected": [str(a) for a in artifacts],
        }
        _persist_review(ch["id"], video_row["id"], job_row["id"] if job_row else None, attempt, res)
        return res

    score = int(parsed.get("overall_score") or 0)
    status = parsed.get("status") or ("Passed" if score >= min_score else "NeedsCorrection")
    if score < min_score and status == "Passed":
        status = "NeedsCorrection"
    res = {
        "status": status,
        "score": score,
        "rubric": parsed.get("rubric") or {},
        "defects": parsed.get("defects") or [],
        "correction_instructions": str(parsed.get("correction_instructions") or ""),
        "recurring_lesson": str(parsed.get("recurring_lesson") or ""),
        "artifacts_inspected": [str(a) for a in artifacts],
    }
    _persist_review(ch["id"], video_row["id"], job_row["id"] if job_row else None, attempt, res)
    return res


def _persist_review(cid: int, vid: int, jid: int | None, attempt: int, res: dict) -> None:
    execute(
        """INSERT INTO creative_reviews(channel,video,job,attempt,status,score,rubric_json,issues_json,correction_instructions,artifacts_inspected)
        VALUES (:c,:v,:j,:a,:s,:sc,:r,:i,:ci,:ar)""",
        c=cid,
        v=vid,
        j=jid,
        a=attempt,
        s=res["status"],
        sc=res.get("score"),
        r=json.dumps(res.get("rubric") or {}),
        i=json.dumps(res.get("defects") or []),
        ci=res.get("correction_instructions") or "",
        ar=json.dumps(res.get("artifacts_inspected") or []),
    )
    execute(
        "UPDATE videos SET creative_status=:s, creative_score=:sc WHERE id=:v",
        s=res["status"],
        sc=res.get("score"),
        v=vid,
    )
    if res.get("recurring_lesson"):
        ch_rows = rows("SELECT strategy_memory FROM channels WHERE id=:c", c=cid)
        if ch_rows:
            mem = (ch_rows[0]["strategy_memory"] or "").strip()
            lesson = f"[QC Lesson] {res['recurring_lesson']}"
            if lesson not in mem:
                execute(
                    "UPDATE channels SET strategy_memory=:m WHERE id=:c",
                    m=(mem + "\n" + lesson).strip()[-4000:],
                    c=cid,
                )


def apply_targeted_correction(video_row: dict, ch: dict, job_row: dict, review_res: dict, attempt: int) -> Path | None:
    """Apply targeted edits to the isolated project directory and re-render, preserving original MP4."""
    mp4 = Path(video_row["path"]).resolve()
    gen_dir = mp4.parent
    meta_path = gen_dir / "generation_meta.json"
    if not meta_path.is_file():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    proj_dir = Path(meta["project_dir"]).resolve()
    if not proj_dir.is_dir():
        return None

    # Preserve original output before overwriting output.mp4
    archived = gen_dir / f"output_attempt_{attempt}.mp4"
    if mp4.is_file() and not archived.is_file():
        shutil.copy2(mp4, archived)

    cli = ai_provider.find_antigravity_cli()
    if not cli:
        return None

    is_toon = (proj_dir / "shots.json").is_file()
    sid = "toon" if is_toon else "roblox"
    srow = rows("SELECT source_dir FROM skills WHERE id=:s", s=sid)
    skill_root = Path(srow[0]["source_dir"]).resolve() if (srow and srow[0].get("source_dir")) else None
    if not skill_root or not skill_root.is_dir():
        env_var = "TOON_SKILL_DIR" if is_toon else "ROBLOX_SKILL_DIR"
        env_path = os.getenv(env_var, "").strip()
        if env_path and Path(env_path).is_dir():
            skill_root = Path(env_path).resolve()
        else:
            marker = "scripts/toon.mjs" if is_toon else "scripts/studio.mjs"
            skills_home = Path.home() / ".gemini" / "config" / "skills"
            if skills_home.is_dir():
                for sub in skills_home.iterdir():
                    if sub.is_dir() and (sub / marker).is_file():
                        skill_root = sub.resolve()
                        break
    if not skill_root or not skill_root.is_dir():
        return None
    target_file = proj_dir / ("shots.json" if is_toon else "src/film.js")
    defects_text = json.dumps(review_res.get("defects") or [], indent=2)

    prompt = (
        f"Apply targeted creative corrections to `{target_file}` inside `{proj_dir}` based on the Creative Quality Review.\n"
        f"STRICT RULE: Do NOT modify `{skill_root}` or any original generator studio. ONLY edit `{target_file}` (and `script.json` only if caption/narration timing needs adjustment).\n"
        f"Defects found:\n{defects_text}\n\n"
        f"Correction instructions:\n{review_res.get('correction_instructions')}\n\n"
        "Save the corrected file and reply DONE."
    )
    cmd = [
        cli,
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--model",
        "gemini-4-hydrogen-medium",
        "--effort",
        "medium",
        "--mode",
        "accept-edits",
        "--dangerously-skip-permissions",
        "--print-timeout",
        "240s",
        "--add-dir",
        str(proj_dir),
        "--add-dir",
        str(skill_root),
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(proj_dir),
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=260,
    )
    if proc.returncode != 0:
        return None

    if is_toon:
        toon_mjs = skill_root / "scripts" / "toon.mjs"
        for fix_try in range(2):
            r_rev = subprocess.run(["node", str(toon_mjs), "review", str(proj_dir)], cwd=str(gen_dir), capture_output=True, text=True, timeout=240)
            if r_rev.returncode == 0:
                break
            if fix_try == 0:
                err_txt = ((r_rev.stdout or "") + "\n" + (r_rev.stderr or ""))[-1500:]
                subprocess.run(
                    cmd,
                    cwd=str(proj_dir),
                    input=f"Fix these `toon.mjs review` errors in `{target_file}` and reply DONE:\n{err_txt}",
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=200,
                )
            else:
                return None
        r_ren = subprocess.run(["node", str(toon_mjs), "render", str(proj_dir)], cwd=str(gen_dir), capture_output=True, text=True, timeout=1200)
        if r_ren.returncode != 0:
            return None
        share_mp4 = sorted((proj_dir / "renders").glob("*_share.mp4"))
        any_mp4 = sorted((proj_dir / "renders").glob("*.mp4"))
        chosen = share_mp4[0] if share_mp4 else (any_mp4[0] if any_mp4 else None)
    else:
        studio_mjs = skill_root / "scripts" / "studio.mjs"
        for fix_try in range(2):
            r_aud = subprocess.run(["node", str(studio_mjs), "audit", str(proj_dir)], cwd=str(gen_dir), capture_output=True, text=True, timeout=240)
            if r_aud.returncode == 0:
                break
            if fix_try == 0:
                err_txt = ((r_aud.stdout or "") + "\n" + (r_aud.stderr or ""))[-1500:]
                subprocess.run(
                    cmd,
                    cwd=str(proj_dir),
                    input=f"Fix these `studio.mjs audit` errors in `{target_file}` (move props/trees or adjust camera `pos`/`look` to clear occlusion/crops) and reply DONE:\n{err_txt}",
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=200,
                )
            else:
                return None
        r_ren = subprocess.run(["node", str(studio_mjs), "render", str(proj_dir)], cwd=str(gen_dir), capture_output=True, text=True, timeout=1500)
        if r_ren.returncode != 0:
            return None
        renders = sorted((proj_dir / "renders").glob("*.mp4"))
        chosen = renders[0] if renders else None

    if not chosen or not chosen.is_file():
        return None
    corrected_path = gen_dir / f"output_corrected_{attempt + 1}.mp4"
    shutil.copy2(chosen, corrected_path)
    for src_name, dst_name in [("final.jpg", "review_sheet.jpg"), ("sheet.jpg", "shot_sheet.jpg")]:
        sf = proj_dir / "review" / src_name
        if sf.is_file():
            shutil.copy2(sf, gen_dir / dst_name)
    sheets = sorted((proj_dir / "renders").glob("*_sheet.jpg"))
    if sheets:
        shutil.copy2(sheets[0], gen_dir / "review_sheet.jpg")
    return corrected_path
