"""Channel Desk -> Animation Shorts Read-Only Integration Wrapper.

Invokes the configured animation studio workflow via Antigravity inside an
isolated output_directory without modifying any files in the source project.

Private prompt templates, voice settings, and QA thresholds live in
`private/prompts/toon.json` (gitignored) or `TOON_PROMPTS_FILE`; generic
defaults are used when absent.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def _find_skill_root(explicit: str = "") -> Path:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir():
            return p
    env_dir = os.getenv("TOON_SKILL_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    skills_home = Path.home() / ".gemini" / "config" / "skills"
    if skills_home.is_dir():
        for sub in skills_home.iterdir():
            if sub.is_dir() and (sub / "scripts" / "toon.mjs").is_file():
                return sub.resolve()
    return (skills_home / "toon-animation").resolve()


SKILL_ROOT = _find_skill_root()
TOON_MJS = SKILL_ROOT / "scripts" / "toon.mjs"
ENGINE_DIR = SKILL_ROOT / "engine"
AGY_CLI = Path(os.getenv("ANTIGRAVITY_CLI", Path.home() / ".gemini" / "bin" / "agy.exe"))

_WRAPPER_DIR = Path(__file__).resolve().parent
if str(_WRAPPER_DIR) not in sys.path:
    sys.path.insert(0, str(_WRAPPER_DIR))

from _prompt_loader import load_prompt_config, render_template

DEFAULT_PROMPT_CONFIG = {
    "skill_docs": {},
    "author_prompt_template": (
        "Direct an animated short inside `{proj_dir}` using the read-only skill at `{skill_root}`.\n"
        "Read `{skill_md}` for schema and rendering requirements.\n"
        "STRICT RULE: Do NOT modify any file inside `{skill_root}` or the source studio workspace. ONLY write `{script_json}` and `{shots_json}`.\n"
        "Do NOT run `toon.mjs voice`, `review`, or `render` yourself — the wrapper runs them after you finish.\n\n"
        "Concept: {concept}\n"
        "Script/Story notes: {script}\n"
        "Environment/Scene hints: {scenes}\n"
        "Channel lessons to apply: {quality_lessons}\n\n"
        "Reply DONE once both JSON files are saved."
    ),
    "fix_prompt_template": (
        "Fix the issues in `{shots_json}` or `{script_json}` for this animated short.\n"
        "{sheet_note}Issues reported by toon.mjs review:\n- {issues_list}\n"
        "Do NOT run toon.mjs CLI commands yourself; update the JSON file and reply DONE."
    ),
    "diagnostic_draft": {
        "narrator": {"voice": "default", "speed": 1.0},
        "lead": 0.05,
        "loop": False,
        "line_gap": 0.2,
        "music_style": "neutral",
        "default_lines": [
            "{concept_line}",
            "Here is what happened next.",
            "Everyone noticed the unexpected change.",
        ],
        "rooms": ["scene_a", "scene_b"],
        "frames": ["mid", "wide"],
        "moves": ["still", "left", "right"],
        "moods": ["neutral", "happy", "surprised"],
    },
    "validation": {
        "min_lines": 3,
        "require_loop_em_dash": False,
        "require_last_gap_zero": False,
        "require_loop_flag": False,
        "min_shots": 3,
        "min_rooms": 1,
        "min_cast": 1,
        "max_tight_ratio": 1.0,
        "min_wide_mid_shots": 0,
        "min_fx_cues": 0,
    },
}


def get_prompt_config() -> dict:
    return load_prompt_config("toon", "TOON_PROMPTS_FILE", DEFAULT_PROMPT_CONFIG)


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


def validate_toon_plan(proj_dir: Path) -> list[str]:
    """Validate that script.json and shots.json meet configured animation standards."""
    cfg = get_prompt_config()
    rules = cfg.get("validation") or {}
    issues = []
    sc_path = proj_dir / "script.json"
    sh_path = proj_dir / "shots.json"
    if not sc_path.is_file() or not sh_path.is_file():
        return ["Missing script.json or shots.json."]
    try:
        sc = json.loads(sc_path.read_text(encoding="utf-8"))
        sh = json.loads(sh_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid JSON in script.json or shots.json: {exc}"]

    lines = sc.get("lines") or []
    min_lines = int(rules.get("min_lines", 3))
    if len(lines) < min_lines:
        issues.append(f"Too few narration lines ({len(lines)}; require >= {min_lines}).")
    last_text = (lines[-1].get("text") or "").strip() if lines else ""
    if rules.get("require_loop_em_dash") and not last_text.endswith(("—", "-", "–")):
        issues.append("Last line must end mid-sentence with an em-dash '—' for seamless loop.")
    if rules.get("require_last_gap_zero") and lines and lines[-1].get("gap", 0) != 0:
        issues.append("Last line must have gap: 0 for seamless loop.")

    shots = sh.get("shots") or []
    if rules.get("require_loop_flag") and not sh.get("loop"):
        issues.append("shots.json must set loop: true.")
    min_shots = int(rules.get("min_shots", 3))
    if len(shots) < min_shots:
        issues.append(f"Too few shots ({len(shots)}; require >= {min_shots}).")
    rooms = sh.get("rooms") or {}
    min_rooms = int(rules.get("min_rooms", 1))
    if len(rooms) < min_rooms:
        issues.append(f"Must configure >= {min_rooms} rooms in shots.json 'rooms' (found {len(rooms)}).")
    cast = sh.get("cast") or {}
    min_cast = int(rules.get("min_cast", 1))
    if len(cast) < min_cast:
        issues.append(f"Must define >= {min_cast} characters in shots.json 'cast' (found {len(cast)}).")

    max_tight_ratio = float(rules.get("max_tight_ratio", 1.0))
    tight_count = sum(1 for s in shots if s.get("frame") in ("close", "face"))
    if shots and max_tight_ratio < 1.0 and tight_count / len(shots) > max_tight_ratio:
        issues.append(
            f"Excessive tight framing: {tight_count}/{len(shots)} shots use close/face; vary shot framing."
        )
    min_wide_mid = int(rules.get("min_wide_mid_shots", 0))
    mid_wide = sum(1 for s in shots if s.get("frame") in ("mid", "wide", "low", "high", "insert"))
    if min_wide_mid > 0 and mid_wide < min_wide_mid:
        issues.append(f"Insufficient medium/wide/insert variety ({mid_wide} shots).")
    min_fx = int(rules.get("min_fx_cues", 0))
    fx_count = sum(len(s.get("fx") or []) for s in shots)
    if min_fx > 0 and fx_count < min_fx:
        issues.append(f"Insufficient visual FX cues ({fx_count}; require >= {min_fx}).")
    return issues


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
        return False, f"Antigravity skill authoring timed out after {timeout_sec}s."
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
    """Author via configured animation skill, then run voice & review with up to 2 fix passes."""
    cfg = get_prompt_config()
    write_progress(out_dir, 15, "Authoring Toon script.json & shots.json via original skill")
    skill_docs = {k: SKILL_ROOT / rel for k, rel in (cfg.get("skill_docs") or {}).items()}
    author_prompt = render_template(
        cfg["author_prompt_template"],
        {
            "proj_dir": proj_dir,
            "skill_root": SKILL_ROOT,
            "skill_md": SKILL_ROOT / "SKILL.md",
            **skill_docs,
            "script_json": proj_dir / "script.json",
            "shots_json": proj_dir / "shots.json",
            "concept": req.get("concept"),
            "script": req.get("script"),
            "scenes": req.get("scenes"),
            "quality_lessons": req.get("quality_lessons", ""),
        },
    )
    ok, msg = invoke_agy_authoring(proj_dir, author_prompt, timeout_sec=420)
    if not ok:
        raise RuntimeError(f"Toon AI director failed: {msg}")

    max_fix = int(req.get("max_director_retries", 2))
    for attempt in range(max_fix + 1):
        plan_issues = validate_toon_plan(proj_dir)
        voice_ok = False
        review_out = ""
        review_issues = []

        if not plan_issues:
            write_progress(out_dir, 30, f"Generating Kokoro voice & Whisper timings (attempt {attempt + 1})")
            rv = run_cli(["node", str(TOON_MJS), "voice", str(proj_dir)], out_dir, timeout=240)
            if rv.returncode != 0:
                plan_issues.append(f"toon.mjs voice failed: {(rv.stderr or rv.stdout)[-300:]}")
            else:
                voice_ok = True
                write_progress(out_dir, 45, f"Running toon.mjs review & loop check (attempt {attempt + 1})")
                rr = run_cli(["node", str(TOON_MJS), "review", str(proj_dir)], out_dir, timeout=240)
                review_out = (rr.stdout or "") + "\n" + (rr.stderr or "")
                if rr.returncode != 0:
                    review_issues.append(f"toon.mjs review exited {rr.returncode}: {review_out[-400:]}")
                for line in review_out.splitlines():
                    if re.match(r"^(ERROR|CHECK|WARN)\b", line.strip()) or "JUMPS" in line or "TOO LATE" in line:
                        review_issues.append(line.strip())

        all_issues = plan_issues + review_issues
        if not all_issues and voice_ok:
            return

        if attempt >= max_fix:
            raise RuntimeError("Toon shot plan failed validation/review: " + "; ".join(all_issues[:8]))

        write_progress(out_dir, 48, f"Fixing Toon shot plan issues (retry {attempt + 1})")
        sheet_path = proj_dir / "review" / "sheet.jpg"
        sheet_note = f"Check `{sheet_path}` if visual frame checks failed.\n" if sheet_path.is_file() else ""
        fix_prompt = render_template(
            cfg["fix_prompt_template"],
            {
                "proj_dir": proj_dir,
                "shots_json": proj_dir / "shots.json",
                "script_json": proj_dir / "script.json",
                **skill_docs,
                "sheet_note": sheet_note,
                "issues_list": "\n- ".join(all_issues[:15]),
            },
        )
        fok, fmsg = invoke_agy_authoring(proj_dir, fix_prompt, timeout_sec=380)
        if not fok:
            raise RuntimeError(f"Toon fix pass failed: {fmsg}")


def build_diagnostic_draft(proj_dir: Path, concept: str, script_text: str, job_id: int) -> None:
    """Explicit diagnostic-only fallback (never eligible for automatic publishing)."""
    cfg = get_prompt_config()
    diag = cfg.get("diagnostic_draft") or {}
    rules = cfg.get("validation") or {}
    rooms = diag.get("rooms") or ["scene_a"]
    moves = diag.get("moves") or ["still"]
    moods = diag.get("moods") or ["neutral"]
    line_gap = float(diag.get("line_gap", 0.2))
    raw_lines = [ln.strip() for ln in re.split(r"(?<=[.!?])\s+|\n+", (script_text or "").strip()) if ln.strip()]
    if len(raw_lines) < 5:
        tpl_lines = diag.get("default_lines") or [f"{concept.rstrip('.')}."]
        raw_lines = [ln.replace("{concept_line}", f"{concept.rstrip('.')}.") for ln in tpl_lines]
    lines = []
    require_dash = bool(rules.get("require_loop_em_dash"))
    for i, txt in enumerate(raw_lines):
        last = i == len(raw_lines) - 1
        if last and require_dash and not txt.endswith(("—", "-", "–")):
            txt = txt.rstrip(".!?") + "—"
        lines.append({"text": txt, "gap": 0.0 if (last and rules.get("require_last_gap_zero")) else line_gap, "dramatized": True})
    (proj_dir / "script.json").write_text(
        json.dumps(
            {
                "title": concept,
                "narrator": dict(diag.get("narrator") or {"voice": "default", "speed": 1.0}),
                "lead": float(diag.get("lead", 0.05)),
                "facts": [],
                "sources": ["Diagnostic draft"],
                "lines": lines,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    shots = [
        {
            "id": f"D{i + 1}",
            "line": i,
            "room": rooms[(i + job_id) % len(rooms)],
            "spot": "main",
            "frame": "mid" if i else "low",
            "move": moves[i % len(moves)],
            "cast": [{"who": "hero", "at": [0, 0], "mood": moods[i % len(moods)], "talk": True}],
        }
        for i in range(max(1, len(lines) - 1))
    ]
    (proj_dir / "shots.json").write_text(
        json.dumps(
            {
                "loop": bool(diag.get("loop", False)),
                "music": {"style": diag.get("music_style", "neutral")},
                "rooms": {},
                "cast": {"hero": {"who": "man"}},
                "shots": shots,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def main() -> int:
    global SKILL_ROOT, TOON_MJS, ENGINE_DIR
    if len(sys.argv) < 2:
        print("Usage: toon_wrapper.py <request.json>", file=sys.stderr)
        return 2
    req_path = Path(sys.argv[1]).resolve()
    req = json.loads(req_path.read_text(encoding="utf-8"))
    if req.get("skill_dir"):
        SKILL_ROOT = _find_skill_root(str(req["skill_dir"]))
        TOON_MJS = SKILL_ROOT / "scripts" / "toon.mjs"
        ENGINE_DIR = SKILL_ROOT / "engine"
    out_dir = Path(req["output_directory"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    job_id = int(req.get("job_id", 1))
    concept = str(req.get("concept") or "Cartoon Story").strip()
    script_text = str(req.get("script") or "").strip()
    diagnostic_draft = bool(req.get("diagnostic_draft", False))

    if not TOON_MJS.is_file():
        print(f"Toon generator CLI not found at {TOON_MJS}", file=sys.stderr)
        return 3

    write_progress(out_dir, 10, "Scaffolding isolated Toon project")
    proj_dir = out_dir / f"toon_job_{job_id}"
    if proj_dir.exists():
        shutil.rmtree(proj_dir, ignore_errors=True)
    shutil.copytree(ENGINE_DIR, proj_dir)
    for sub in ("renders", "review", "data"):
        (proj_dir / sub).mkdir(exist_ok=True)

    director_mode = "agent_skill"
    if diagnostic_draft:
        director_mode = "diagnostic_draft"
        build_diagnostic_draft(proj_dir, concept, script_text, job_id)
        rv = run_cli(["node", str(TOON_MJS), "voice", str(proj_dir)], out_dir)
        if rv.returncode != 0:
            print(rv.stderr or rv.stdout, file=sys.stderr)
            return rv.returncode or 1
        rr = run_cli(["node", str(TOON_MJS), "review", str(proj_dir)], out_dir)
        if rr.returncode != 0:
            print(rr.stderr or rr.stdout, file=sys.stderr)
            return rr.returncode or 2
    else:
        run_agentic_pipeline(proj_dir, req, out_dir)

    write_progress(out_dir, 65, "Rendering Toon Shorts MP4")
    render_cmd = ["node", str(TOON_MJS), "render", str(proj_dir)]
    if req.get("draft"):
        render_cmd.append("--draft")
    r_ren = run_cli(render_cmd, out_dir, timeout=1200)
    if r_ren.returncode != 0:
        print(r_ren.stderr or r_ren.stdout, file=sys.stderr)
        return r_ren.returncode or 1

    share_mp4 = sorted((proj_dir / "renders").glob("*_share.mp4"))
    any_mp4 = sorted((proj_dir / "renders").glob("*.mp4"))
    chosen = share_mp4[0] if share_mp4 else (any_mp4[0] if any_mp4 else None)
    if not chosen:
        print("No rendered MP4 produced by Toon generator", file=sys.stderr)
        return 4

    write_progress(out_dir, 95, "Finalizing output.mp4")
    shutil.copy2(chosen, out_dir / "output.mp4")
    for src_name, dst_name in [("final.jpg", "review_sheet.jpg"), ("sheet.jpg", "shot_sheet.jpg"), ("loop.jpg", "loop_seam.jpg")]:
        src_f = proj_dir / "review" / src_name
        if src_f.is_file():
            shutil.copy2(src_f, out_dir / dst_name)
    (out_dir / "generation_meta.json").write_text(
        json.dumps({"director_mode": director_mode, "project_dir": str(proj_dir)}),
        encoding="utf-8",
    )
    write_progress(out_dir, 99, "Completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
