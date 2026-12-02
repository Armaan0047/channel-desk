# Connecting External Video Generators

Channel Desk treats external generator studios as **read-only** and executes every render inside an isolated `private/generation/<job_id>/` workspace using manifests and wrappers.

- **Environment / Database Resolution**: Set `ROBLOX_SKILL_DIR` and `TOON_SKILL_DIR` in your local `.env` file (see `.env.example`), or bind each folder path using **Settings → Skill Manager** (`source_dir` is stored locally in `private/desk.db`).
- **Concurrency Isolation**: Channel skills specify `max_parallel` (default `1`) in [skills/roblox.json](skills/roblox.json) and [skills/toon.json](skills/toon.json) so multiple channels sharing a generator serialize renders cleanly while keeping ideas, scripts, and upload queues independent.

## Wrapper Workflow

1. `worker.py` writes `private/generation/<job_id>/request.json` containing `job_id`, `channel_id`, `channel_name`, `skill_id`, `skill_dir`, `concept`, `script`, `scenes`, `duration_target`, `aspect_ratio`, `quality_lessons`, and `output_directory`.
2. **[wrappers/roblox_wrapper.py](wrappers/roblox_wrapper.py)** copies the studio template into `output_directory/roblox_job_<job_id>`, invokes the AI skill director for `script.json` and `src/film.js`, runs `voice`, `audit`, and `render`, and copies the output MP4 to `output_directory/output.mp4`.
3. **[wrappers/toon_wrapper.py](wrappers/toon_wrapper.py)** copies the toon engine into `output_directory/toon_job_<job_id>`, invokes the AI skill director for `script.json` and `shots.json`, runs `voice`, `review`, and `render`, and copies the output MP4 to `output_directory/output.mp4`.
4. Production runs enforce native skill authoring with bounded review/audit retry loops and never silently substitute low-quality fallback renders (`diagnostic_draft=True` is isolated as `TestOnly` and blocked from publishing).
5. `worker.py` validates every rendered clip with FFprobe + [qc_reviewer.py](qc_reviewer.py) before marking it eligible for scheduling or upload.
