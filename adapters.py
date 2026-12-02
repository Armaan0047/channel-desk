from pathlib import Path
from urllib.parse import urlsplit
from time import monotonic, sleep
import json
import os
import re
import shutil
import subprocess
import sys
import httpx


def resolve_manifest(manifest: dict, root: Path) -> dict:
    """Resolve portable python/relative wrapper paths inside a manifest without modifying the file on disk."""
    m = dict(manifest)
    if m.get("type") == "cli":
        exe = str(m.get("executable") or "")
        if exe in ("python", "python3"):
            m["executable"] = sys.executable
        elif exe and not Path(exe).is_absolute() and (root / exe).is_file():
            m["executable"] = str((root / exe).resolve())
        resolved_args = []
        for a in m.get("arguments", []):
            p = Path(str(a))
            if not p.is_absolute() and (root / p).is_file():
                resolved_args.append(str((root / p).resolve()))
            else:
                resolved_args.append(str(a))
        m["arguments"] = resolved_args
    return m


def validate(manifest):
    capacity = manifest.get("max_parallel", 1)
    if type(capacity) is not int or not 1 <= capacity <= 4:
        raise ValueError("Generator concurrency must be between one and four.")
    if manifest.get("type") == "http":
        url = urlsplit(manifest["base_url"])
        if (
            url.scheme != "http"
            or url.hostname not in ("127.0.0.1", "localhost", "::1")
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("Use a loopback HTTP adapter.")
        return
    path = Path(manifest["executable"])
    if (
        manifest.get("type") != "cli"
        or not path.is_absolute()
        or not path.is_file()
        or path.suffix.lower() != ".exe"
        or path.stem.lower() in ("cmd", "powershell", "pwsh")
        or not all(isinstance(a, str) for a in manifest.get("arguments", []))
    ):
        raise ValueError("Invalid CLI runtime.")


def inspect_skill_folder(folder_path: str) -> dict:
    """Inspect a local skill or generator folder safely without executing arbitrary commands."""
    p = Path(folder_path).expanduser().resolve()
    if not p.exists() or not p.is_dir():
        raise ValueError("Folder does not exist.")

    skill_md = p / "SKILL.md"
    skill_meta = {"has_skill_md": skill_md.is_file(), "name": "", "description": ""}
    if skill_md.is_file():
        txt = skill_md.read_text(encoding="utf-8", errors="replace")[:4000]
        m_name = re.search(r"^name:\s*(.+)$", txt, re.MULTILINE)
        m_desc = re.search(r"^description:\s*(.+)$", txt, re.MULTILINE)
        if m_name:
            skill_meta["name"] = m_name.group(1).strip().strip('"')
        if m_desc:
            skill_meta["description"] = m_desc.group(1).strip().strip('"')

    scripts = [str(f.relative_to(p)) for f in p.glob("scripts/*") if f.is_file()][:20]
    root_files = [f.name for f in p.iterdir() if f.is_file()][:30]
    exes = [str(f) for f in p.glob("*.exe")][:10]

    # Detect runtime dependencies cleanly
    node_ver = None
    try:
        r = subprocess.run(["node", "-v"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            node_ver = r.stdout.strip()
    except Exception:
        pass

    ffmpeg_ok = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path(os.getenv("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    chrome_path = next((c for c in chrome_candidates if c and Path(c).is_file()), None)

    detected_kind = "instruction_only"
    recommended_wrapper = None
    if (p / "scripts" / "studio.mjs").is_file():
        detected_kind = "roblox-studio (Node + Three.js + Kokoro)"
        recommended_wrapper = "wrappers/roblox_wrapper.py"
    elif (p / "scripts" / "toon.mjs").is_file():
        detected_kind = "toon-animation (Node + Three.js + Kokoro)"
        recommended_wrapper = "wrappers/toon_wrapper.py"
    elif any(f.endswith(".py") for f in scripts + root_files):
        detected_kind = "python_project"
    elif any(f.endswith(".mjs") or f.endswith(".js") for f in scripts + root_files):
        detected_kind = "node_project"
    elif exes:
        detected_kind = "executable"

    missing = []
    if not node_ver and "Node" in detected_kind:
        missing.append("Node.js v22+ not found on PATH")
    if not ffmpeg_ok:
        missing.append("FFmpeg/FFprobe not found on PATH")
    if not chrome_path and ("studio.mjs" in str(scripts) or "toon.mjs" in str(scripts)):
        missing.append("Chrome or Edge executable not detected")

    if "roblox" in detected_kind:
        py_ok = any(
            (Path.home() / d / "venv" / "Scripts" / "python.exe").is_file()
            for d in (".roblox-shorts", ".faceless-shorts")
        )
        if not py_ok:
            missing.append("Kokoro/Whisper Python venv (~/.roblox-shorts/venv or ~/.faceless-shorts/venv)")
    elif "toon" in detected_kind:
        py_ok = any(
            (p / "venv" / "Scripts" / "python.exe").is_file()
            for p in Path.home().glob(".toon*")
            if p.is_dir()
        )
        if not py_ok:
            missing.append("Toon Shorts Python TTS/Whisper venv")

    return {
        "folder": str(p),
        "skill_md": skill_meta,
        "detected_kind": detected_kind,
        "recommended_wrapper": recommended_wrapper,
        "scripts": scripts,
        "root_files": root_files,
        "executables": exes,
        "runtime_checks": {
            "python_venv": sys.executable,
            "node": node_ver,
            "ffmpeg_ffprobe": ffmpeg_ok,
            "browser": chrome_path,
        },
        "missing_dependencies": missing,
        "note": "SKILL.md is documentation only; Channel Desk executes only validated CLI wrappers or loopback HTTP runtimes.",
    }


def http_job(manifest, request, stopped, progress):
    base = manifest["base_url"].rstrip("/")
    with httpx.Client(base_url=base, timeout=20, trust_env=False) as client:
        client.get("health").raise_for_status()
        client.post("jobs", json=request).raise_for_status()
        path = "jobs/" + str(request["job_id"])
        start = monotonic()
        while True:
            if stopped() or monotonic() - start > 3600:
                client.delete(path).raise_for_status()
                raise ValueError("Job cancelled")
            reply = client.get(path)
            reply.raise_for_status()
            result = reply.json()
            progress(max(0, min(99, int(result.get("progress", 0)))))
            if result["status"] == "completed":
                return
            if result["status"] in ("failed", "cancelled"):
                raise ValueError("Runtime failed")
            sleep(2)
