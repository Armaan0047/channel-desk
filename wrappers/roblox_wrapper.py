"""Channel Desk -> 3D Studio Read-Only Integration Wrapper.

Invokes the configured 3D studio workflow via Antigravity inside an isolated
output_directory without modifying any files in the source skill.

Private prompt templates and narration presets live in `private/prompts/roblox.json`
(gitignored) or `ROBLOX_PROMPTS_FILE`; generic examples are used when absent.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

_WRAPPER_DIR = Path(__file__).resolve().parent
if str(_WRAPPER_DIR) not in sys.path:
    sys.path.insert(0, str(_WRAPPER_DIR))

from _prompt_loader import load_prompt_config, render_template

DEFAULT_PROMPT_CONFIG = {
    "author_prompt_template": (
        "Direct a short-form 3D video inside `{proj_dir}` using the read-only skill at `{skill_root}`.\n"
        "Read `{skill_md}` and inspect `{film_js}`.\n"
        "STRICT RULE: DO NOT modify any file inside `{skill_root}` — ONLY edit `{script_json}` and `{film_js}`.\n"
        "Do NOT run `studio.mjs voice`, `audit`, or `render` yourself — the wrapper runs them after you save.\n\n"
        "Concept: {concept}\n"
        "Script/Notes: {script}\n"
        "Scenes hint: {scenes}\n"
        "Target duration: {duration_target} seconds.\n"
        "Channel lessons to apply: {quality_lessons}\n\n"
        "Reply DONE when both files are saved."
    ),
    "fix_prompt_template": (
        "Fix `{film_js}` or `{script_json}` to resolve these validation issues:\n- {issues_list}\n"
        "Do NOT run studio.mjs yourself; ONLY save the corrected files and reply DONE."
    ),
    "default_duration_target": "45-60",
    "diagnostic_draft": {
        "bgm_vol": 0.2,
        "voice": {"voice": "default", "speed": 1.0},
        "sfx": [],
    },
}


def get_prompt_config() -> dict:
    return load_prompt_config("roblox", "ROBLOX_PROMPTS_FILE", DEFAULT_PROMPT_CONFIG)


def _find_skill_root(explicit: str = "") -> Path:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir():
            return p
    env_dir = os.getenv("ROBLOX_SKILL_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    skills_home = Path.home() / ".gemini" / "config" / "skills"
    if skills_home.is_dir():
        for sub in skills_home.iterdir():
            if sub.is_dir() and (sub / "scripts" / "studio.mjs").is_file():
                return sub.resolve()
    return (skills_home / "roblox-studio").resolve()


SKILL_ROOT = _find_skill_root()
STUDIO_MJS = SKILL_ROOT / "scripts" / "studio.mjs"
TEMPLATE_DIR = SKILL_ROOT / "template"
AGY_CLI = Path(os.getenv("ANTIGRAVITY_CLI", Path.home() / ".gemini" / "bin" / "agy.exe"))


def write_progress(out_dir: Path, pct: int, stage: str) -> None:
    try:
        (out_dir / "progress.json").write_text(
            json.dumps({"progress": max(0, min(99, pct)), "stage": stage}),
            encoding="utf-8",
        )
    except OSError:
        pass


def run_cli(cmd: list[str], cwd: Path, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def invoke_agy_authoring(proj_dir: Path, prompt: str, timeout_sec: int = 420) -> tuple[bool, str]:
    if not AGY_CLI.is_file():
        return False, "Official Antigravity CLI (agy.exe) not found."
    cmd = [
        str(AGY_CLI),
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
        f"{timeout_sec}s",
        "--add-dir",
        str(proj_dir),
        "--add-dir",
        str(SKILL_ROOT),
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(proj_dir),
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec + 25,
        )
    except subprocess.TimeoutExpired:
        return False, f"Antigravity Roblox authoring timed out after {timeout_sec}s."
    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 and not raw:
        return False, (proc.stderr or "Antigravity CLI failed")[:300]
    try:
        env = json.loads(raw)
        if env.get("status") != "SUCCESS":
            return False, f"Antigravity status {env.get('status')}: {env.get('error', '')}"
    except Exception:
        pass
    return True, "OK"


def run_agentic_pipeline(proj_dir: Path, req: dict, out_dir: Path) -> None:
    cfg = get_prompt_config()
    write_progress(out_dir, 15, "Authoring Roblox script.json & film.js via original skill")
    skill_docs = {k: SKILL_ROOT / rel for k, rel in (cfg.get("skill_docs") or {}).items()}
    prompt = render_template(
        cfg["author_prompt_template"],
        {
            "proj_dir": proj_dir,
            "skill_root": SKILL_ROOT,
            "skill_md": SKILL_ROOT / "SKILL.md",
            **skill_docs,
            "film_js": proj_dir / "src" / "film.js",
            "script_json": proj_dir / "script.json",
            "director_plan_json": proj_dir / "director_plan.json",
            "concept": req.get("concept"),
            "script": req.get("script"),
            "scenes": req.get("scenes"),
            "duration_target": req.get("duration_target", cfg.get("default_duration_target", "45-60")),
            "quality_lessons": req.get("quality_lessons", ""),
        },
    )
    ok, msg = invoke_agy_authoring(proj_dir, prompt, timeout_sec=360)
    if not ok:
        raise RuntimeError(f"Roblox AI director failed: {msg}")

    max_fix = int(req.get("max_director_retries", 2))
    for attempt in range(max_fix + 1):
        write_progress(out_dir, 30, f"Generating Kokoro voice & Whisper timeline (attempt {attempt + 1})")
        rv = run_cli(["node", str(STUDIO_MJS), "voice", str(proj_dir)], out_dir, timeout=240)
        issues = []
        if rv.returncode != 0:
            issues.append(f"studio.mjs voice failed: {(rv.stderr or rv.stdout)[-400:]}")
        else:
            write_progress(out_dir, 45, f"Running 3D geometry & framing audit (attempt {attempt + 1})")
            ra = run_cli(["node", str(STUDIO_MJS), "audit", str(proj_dir)], out_dir, timeout=240)
            if ra.returncode != 0:
                issues.append(f"studio.mjs audit failed: {(ra.stdout or ra.stderr)[-500:]}")

        if not issues:
            # Generate preview sheet for creative inspection
            run_cli(["node", str(STUDIO_MJS), "preview", str(proj_dir), "--every", "3.0"], out_dir, timeout=240)
            return

        if attempt >= max_fix:
            raise RuntimeError("Roblox audit/voice failed: " + "; ".join(issues))

        write_progress(out_dir, 48, f"Fixing Roblox audit errors (retry {attempt + 1})")
        fix_prompt = render_template(
            cfg["fix_prompt_template"],
            {
                "proj_dir": proj_dir,
                "skill_root": SKILL_ROOT,
                "skill_md": SKILL_ROOT / "SKILL.md",
                **skill_docs,
                "film_js": proj_dir / "src" / "film.js",
                "script_json": proj_dir / "script.json",
                "director_plan_json": proj_dir / "director_plan.json",
                "issues_list": "\n- ".join(issues),
            },
        )
        fok, fmsg = invoke_agy_authoring(proj_dir, fix_prompt, timeout_sec=240)
        if not fok:
            raise RuntimeError(f"Roblox fix pass failed: {fmsg}")


def build_diagnostic_draft(proj_dir: Path, concept: str, script_text: str) -> None:
    """Explicit diagnostic-only draft builder (never eligible for automatic publishing)."""
    cfg = get_prompt_config()
    diag = cfg.get("diagnostic_draft") or {}
    voice_cfg = dict(diag.get("voice") or {"voice": "default", "speed": 1.0})
    raw_lines = [ln.strip() for ln in re.split(r"(?<=[.!?])\s+|\n+", (script_text or "").strip()) if ln.strip()]
    if not raw_lines:
        raw_lines = [f"In this town, {concept.rstrip('.')}.", "Everything changed at midnight."]
    beats = [{"id": f"B{i+1:02d}", "v": "N", "emotion": "hook" if i == 0 else "explain", "gap": 0.14, "text": t} for i, t in enumerate(raw_lines[:10])]
    (proj_dir / "script.json").write_text(
        json.dumps(
            {
                "title": concept,
                "engine": "kokoro",
                "bgm_vol": diag.get("bgm_vol", 0.2),
                "voices": {"N": voice_cfg},
                "sfx": diag.get("sfx") or [],
                "ambience": [],
                "lines": beats,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def main() -> int:
    global SKILL_ROOT, STUDIO_MJS, TEMPLATE_DIR
    if len(sys.argv) < 2:
        print("Usage: roblox_wrapper.py <request.json>", file=sys.stderr)
        return 2
    req_path = Path(sys.argv[1]).resolve()
    req = json.loads(req_path.read_text(encoding="utf-8"))
    if req.get("skill_dir"):
        SKILL_ROOT = _find_skill_root(str(req["skill_dir"]))
        STUDIO_MJS = SKILL_ROOT / "scripts" / "studio.mjs"
        TEMPLATE_DIR = SKILL_ROOT / "template"
    out_dir = Path(req["output_directory"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    job_id = int(req.get("job_id", 1))
    concept = str(req.get("concept") or "In This Town").strip()
    script_text = str(req.get("script") or "").strip()
    diagnostic_draft = bool(req.get("diagnostic_draft", False))

    if not STUDIO_MJS.is_file():
        print(f"Roblox generator CLI not found at {STUDIO_MJS}", file=sys.stderr)
        return 3

    write_progress(out_dir, 10, "Scaffolding isolated Roblox project")
    proj_dir = out_dir / f"roblox_job_{job_id}"
    if proj_dir.exists():
        shutil.rmtree(proj_dir, ignore_errors=True)
    shutil.copytree(TEMPLATE_DIR, proj_dir)
    (proj_dir / "data").mkdir(exist_ok=True)
    (proj_dir / "renders").mkdir(exist_ok=True)
    (proj_dir / "review").mkdir(exist_ok=True)

    director_mode = "agent_skill"
    if diagnostic_draft:
        director_mode = "diagnostic_draft"
        build_diagnostic_draft(proj_dir, concept, script_text)
        rv = run_cli(["node", str(STUDIO_MJS), "voice", str(proj_dir)], out_dir)
        if rv.returncode != 0:
            print(rv.stderr or rv.stdout, file=sys.stderr)
            return rv.returncode or 1
        ra = run_cli(["node", str(STUDIO_MJS), "audit", str(proj_dir)], out_dir)
        if ra.returncode != 0:
            print(ra.stderr or ra.stdout, file=sys.stderr)
            return ra.returncode or 2
    else:
        run_agentic_pipeline(proj_dir, req, out_dir)

    write_progress(out_dir, 60, "Rendering Roblox Shorts MP4")
    render_cmd = ["node", str(STUDIO_MJS), "render", str(proj_dir)]
    if req.get("draft"):
        render_cmd.append("--draft")
    r_render = run_cli(render_cmd, out_dir, timeout=1500)
    if r_render.returncode != 0:
        print(r_render.stderr or r_render.stdout, file=sys.stderr)
        return r_render.returncode or 1

    rendered_files = sorted((proj_dir / "renders").glob("*.mp4"))
    if not rendered_files:
        print("No rendered MP4 produced by Roblox generator", file=sys.stderr)
        return 4

    write_progress(out_dir, 95, "Finalizing output.mp4")
    shutil.copy2(rendered_files[0], out_dir / "output.mp4")
    sheets = sorted((proj_dir / "renders").glob("*_sheet.jpg"))
    if sheets:
        shutil.copy2(sheets[0], out_dir / "review_sheet.jpg")
    (out_dir / "generation_meta.json").write_text(
        json.dumps({"director_mode": director_mode, "project_dir": str(proj_dir)}),
        encoding="utf-8",
    )
    write_progress(out_dir, 99, "Completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
