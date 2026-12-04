import os
import tempfile
from pathlib import Path
from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

directory = tempfile.TemporaryDirectory()
os.environ["GROWTH_DATA"] = directory.name
import app, db, providers, worker, monitor, insights


@pytest.fixture(scope="module")
def client():
    with TestClient(app.app, headers={"x-channel-desk": "local"}) as c:
        yield c
    db.engine.dispose()


def action(c, name, data, channel=1):
    return c.post(
        f"/api/channels/{channel}/actions", json={"action": name, "fields": data}
    )


def test_isolation_and_versions(client):
    assert action(client, "idea", {"title": "Train at midnight"}).is_success
    assert action(client, "idea", {"title": "TRAIN AT MIDNIGHT"}).status_code == 409
    idea = client.get("/api/workspace/1").json()["ideas"][0]["id"]
    for body in ["First version", "Second version"]:
        assert action(client, "script", {"idea": idea, "body": body}).is_success
    assert (
        action(client, "script", {"idea": idea, "body": "wrong"}, 2).status_code == 404
    )
    assert len(client.get("/api/workspace/1").json()["scripts"]) == 2
    assert client.get("/api/workspace/2").json()["ideas"] == []


def test_request_protection(client):
    assert (
        client.post(
            "/api/channels/1/actions", headers={"x-channel-desk": ""}, json={}
        ).status_code
        == 403
    )
    assert client.get("/Credentials/Client_secrets_DemoChannel.json").status_code == 404
    assert client.get("/api/workspace/404").status_code == 404


def test_oauth_identity(client):
    yt = Mock()
    yt.channels.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "actual"}]
    }
    with pytest.raises(HTTPException):
        providers.verify({"id": 1}, yt, "wrong")
    assert providers.verify({"id": 1}, yt, "actual")["id"] == "actual"


def test_auth_refresh(monkeypatch):
    vault = Mock()
    vault.get_password.return_value = "{}"
    monkeypatch.setattr(providers, "keyring", vault)
    creds = Mock(valid=False)
    creds.to_json.return_value = "mock encrypted-store value"
    monkeypatch.setattr(
        providers.Credentials, "from_authorized_user_info", lambda _: creds
    )
    providers.credentials({"id": 2, "connected": 1})
    creds.refresh.assert_called_once()
    vault.set_password.assert_called_once_with(providers.VAULT, "2", creds.to_json())


def test_pause_recovery(client):
    assert action(client, "pause", {"paused": True}).is_success
    jid = db.execute(
        "INSERT INTO jobs(channel,kind,state) VALUES (1,'Generation','Queued')"
    )
    worker.tick()
    assert db.rows("SELECT state FROM jobs WHERE id=:i", i=jid)[0]["state"] == "Queued"
    db.execute("UPDATE jobs SET state='Running' WHERE id=:i", i=jid)
    worker.recover()
    assert db.rows("SELECT state FROM jobs WHERE id=:i", i=jid)[0]["state"] == "Review"


def test_media_mock_and_duplicate(client):
    ch = app.channel(1)
    idea = db.rows("SELECT id FROM ideas WHERE channel=1")[0]["id"]
    jid = db.execute(
        "INSERT INTO jobs(channel,kind,state,skill,idea) VALUES (1,'Generation','Running','mock',:i)",
        i=idea,
    )
    action(client, "pause", {"paused": False})
    job = db.rows("SELECT * FROM jobs WHERE id=:i", i=jid)[0]
    worker.generate(job, ch, {"concept": "Test clip"})
    video = db.rows("SELECT * FROM videos")[0]
    assert video["audio"] == 1 and video["width"] == 180
    with open(video["path"], "rb") as f:
        assert (
            client.post(
                "/api/channels/2/media", files={"file": ("test.mp4", f)}
            ).status_code
            == 409
        )
    assert client.get("/api/channels/2/media/" + str(video["id"])).status_code == 404


def test_wrong_channel_never_uploads(client, monkeypatch):
    v = db.rows("SELECT * FROM videos")[0]
    api = Mock()
    api.channels.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "different"}]
    }
    monkeypatch.setattr(worker, "credentials", lambda _: object())
    monkeypatch.setattr(worker, "service", lambda _: api)
    with pytest.raises(HTTPException):
        worker.upload(
            {"video": v["id"]},
            {"id": 1, "identity": "expected"},
            {"privacyStatus": "private"},
        )
    api.videos.assert_not_called()


def test_empty_analytics(client, monkeypatch):
    api = Mock()
    api.reports.return_value.query.return_value.execute.return_value = {
        "columnHeaders": [{"name": "views"}]
    }
    monkeypatch.setattr(insights, "credentials", lambda _: object())
    monkeypatch.setattr(insights, "service", lambda _: object())
    monkeypatch.setattr(insights, "verify", lambda *_: {"statistics": {}})
    monkeypatch.setattr(insights, "build", lambda *a, **k: api)
    insights.analytics({**app.channel(2), "identity": "test"}, 7)
    assert client.get("/api/workspace/2").json()["records"][0]["data"]["daily"] == []


def test_plateau_evidence(client):
    v = db.execute(
        "INSERT INTO publications(channel,youtube_id,title,published) VALUES (1,'sample','Test','2026-01-01')"
    )
    for h, n in [(24, 1250), (48, 1270)]:
        db.execute(
            "INSERT INTO snapshots(video,hours,age,views) VALUES (:v,:h,:h,:n)",
            v=v,
            h=h,
            n=n,
        )
    assert "Plateau candidate" in monitor.findings(1)[0]["comparison"]
    assert monitor.findings(2) == []


def test_automation_requires_consent_and_real_runtime(client):
    config = {
        "mode": "Fully automatic",
        "enabled": True,
        "ai_limit": 1,
        "window": "18:00",
    }
    assert action(client, "automation", config).status_code == 409
    assert not app.channel(1)["enabled"]


def test_shared_worker_serializes_and_skips_paused(client, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    first_started = threading.Event()
    release = threading.Event()
    for c in [1, 2]:
        db.execute(
            "INSERT INTO jobs(channel,kind,skill) VALUES (:c,'Generation','roblox')",
            c=c,
        )
    seen = []

    def process(job, ch, data):
        seen.append(ch["id"])
        first_started.set()
        release.wait(3)

    monkeypatch.setattr(worker, "generate", process)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(worker.tick)
        assert first_started.wait(2)
        pool.submit(worker.tick).result(timeout=1)
        assert (
            db.rows(
                "SELECT count(*) n FROM jobs WHERE kind='Generation' AND skill='roblox' AND state='Queued'"
            )[0]["n"]
            == 1
        )
        release.set()
        future.result()
    worker.tick()
    assert seen == [1, 2]


def test_private_resumable_upload_mock(client, monkeypatch):
    v = db.rows("SELECT * FROM videos")[0]
    jid = db.execute(
        "INSERT INTO jobs(channel,kind,video,state) VALUES (1,'Upload',:v,'Running')",
        v=v["id"],
    )
    api = Mock()
    api.channels.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "target"}]
    }
    api.videos.return_value.insert.return_value.next_chunk.return_value = (
        None,
        {"id": "mock-video-id"},
    )
    monkeypatch.setattr(worker, "credentials", lambda _: object())
    monkeypatch.setattr(worker, "service", lambda _: api)
    worker.upload(
        {"id": jid, "video": v["id"]},
        {**app.channel(1), "identity": "target"},
        {
            "privacyStatus": "private",
            "title": "Mock test",
            "selfDeclaredMadeForKids": False,
        },
    )
    assert (
        db.rows("SELECT remote FROM jobs WHERE id=:i", i=jid)[0]["remote"]
        == "mock-video-id"
    )
    assert (
        api.videos.return_value.insert.call_args.kwargs["body"]["status"][
            "privacyStatus"
        ]
        == "private"
    )


def test_manual_import_preserves_missing(client):
    assert action(
        client, "csv", {"title": "Studio export", "csv": "video,impressions\nSample,"}
    ).is_success
    records = client.get("/api/workspace/1").json()["records"]
    assert records[0]["data"]["rows"][0]["impressions"] == ""


def test_budget_blocks_gemini_before_network(client, monkeypatch):
    import ai_provider

    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    network = Mock(side_effect=AssertionError("No network with zero budget"))
    monkeypatch.setattr(ai_provider.genai, "Client", network)
    assert action(client, "recommend", {"prompt": "Suggest a topic"}).status_code == 409
    network.assert_not_called()


def test_daily_automation_mocked(client, monkeypatch):
    import automation

    db.execute("UPDATE channels SET enabled=1,mode='Semi-automatic' WHERE id=3")
    monkeypatch.setattr(insights, "research", lambda *_: None)
    monkeypatch.setattr(
        insights,
        "plan",
        lambda _: {
            "concept": "Mock storyboard",
            "script": "Story",
            "scenes": "Opening",
            "hook": "A surprise",
        },
    )
    ch = app.channel(3)
    dispatch = Mock()
    automation.advance(ch, dispatch)
    automation.advance(ch, dispatch)
    assert len(db.rows("SELECT id FROM ideas WHERE channel=3")) == 1
    dispatch.assert_not_called()
    db.execute("UPDATE channels SET enabled=0 WHERE id=3")


def test_plateau_analyzer_and_timing(client):
    import analyzer

    res = analyzer.analyze_plateaus(1)
    assert res["video_count"] >= 1
    sample_vid = next(v for v in res["videos"] if v["youtube_id"] == "sample")
    assert len(sample_vid["observed_facts"]) >= 1
    assert len(sample_vid["possible_explanations"]) >= 1
    assert len(sample_vid["missing_signals"]) >= 1
    assert sample_vid["studio_csv_metrics"] is not None

    timing = analyzer.publish_time_recommendations(1)
    assert timing["evidence_sufficient"] is False
    assert timing["recommended_windows"] == []


def test_skill_inspection_and_qc_gate(client, tmp_path):
    import adapters, subprocess

    # Test inspection against clean temporary skill folders (portable, no host paths required)
    for idx, script_name in enumerate(("studio.mjs", "toon.mjs")):
        sdir = tmp_path / f"skill_{idx}"
        (sdir / "scripts").mkdir(parents=True)
        (sdir / "SKILL.md").write_text("---\nname: Demo Skill\ndescription: Test generator\n---\n", encoding="utf-8")
        (sdir / "scripts" / script_name).write_text("console.log('ok');", encoding="utf-8")
        r = client.post("/api/skills/inspect", json={"folder": str(sdir)})
        assert r.status_code == 200
        body = r.json()
        assert body["skill_md"]["has_skill_md"] is True
        assert body["recommended_wrapper"] is not None

    # Create a real 1080x1920 4-second MP4 with audio using ffmpeg and validate QC Passed
    good_mp4 = Path(directory.name) / "good_short.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=1080x1920:d=4",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-shortest", "-pix_fmt", "yuv420p", str(good_mp4),
        ],
        check=True,
    )
    vid = worker.inspect_file(good_mp4, 2, "Good 9:16 Short", skill_id="roblox")
    vrow = db.rows("SELECT * FROM videos WHERE id=:i", i=vid)[0]
    assert vrow["qc_status"] == "Passed"


def test_ai_config_strategist_and_daily_report(client, monkeypatch):
    import ai_provider, insights

    monkeypatch.setattr(ai_provider, "save_gemini_key", lambda k: monkeypatch.setenv("GEMINI_API_KEY", k))
    monkeypatch.setattr(ai_provider, "get_gemini_key", lambda: os.getenv("GEMINI_API_KEY", ""))

    r = client.post(
        "/api/ai/config",
        json={"provider": "gemini", "api_key": "secret-test-key-1234", "model": "test-gemini-model", "temperature": 0.6, "max_output_tokens": 2048, "daily_budget": 20},
    )
    assert r.status_code == 200
    cfg = r.json()["ai_config"]
    assert cfg["configured"] is True
    assert "secret-test-key-1234" not in str(cfg)
    assert cfg["model"] == "test-gemini-model"

    # Mock Gemini SDK response for growth_strategy & verify independent channel memory
    class FakeResp:
        text = '{"strategy_summary":"Focus on 0-2s hooks","positioning":"Weird town rules","hook_rules":["Start mid-action"],"pacing_rules":["<=50s"],"title_hashtag_rules":["Under 55 chars"],"memory_update":"Shorten hooks under 2s","next_experiments":[]}'
        candidates = [type("C", (), {"finish_reason": "STOP"})()]
        prompt_feedback = None
        usage_metadata = None

    class FakeModels:
        def generate_content(self, **kwargs):
            return FakeResp()

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()

    monkeypatch.setattr(ai_provider.genai, "Client", FakeClient)
    db.execute("UPDATE channels SET ai_limit=5 WHERE id=1")
    res = action(client, "strategist", {"task": "growth_strategy"}, channel=1)
    assert res.status_code == 200
    assert "Shorten hooks under 2s" in app.channel(1)["strategy_memory"]
    assert app.channel(2)["strategy_memory"] == ""

    # Apply idea + script
    res_idea = action(client, "apply_idea", {"title": "Clock steals minutes", "category": "Mystery", "script": "Line 1. Line 2.", "hook": "Look up!"}, channel=1)
    assert res_idea.status_code == 200

    # Scheduler & Daily report
    assert action(client, "scheduler", {"window": "19:30", "publishing_windows": "18:00,20:30", "allowed_days": "Mon,Wed,Fri", "min_gap_hours": 8, "timezone": "Asia/Kolkata", "daily_limit": 2, "max_queued": 4}, channel=1).is_success
    assert action(client, "daily_report", {"scope": "all"}, channel=1).is_success
    ws = client.get("/api/workspace/1").json()
    assert len(ws["daily_reports"]) >= 1
    assert ws["readiness"]["public_publishing_enabled"] is False

    # Running job cancellation
    jid = db.execute("INSERT INTO jobs(channel,kind,state) VALUES (1,'Generation','Running')")
    assert action(client, "cancel", {"job": jid}, channel=1).is_success
    assert db.rows("SELECT state FROM jobs WHERE id=:i", i=jid)[0]["state"] == "Cancelled"


def test_ai_empty_response_rejected_and_antigravity_adapter(client, monkeypatch):
    import ai_provider

    # Ensure Gemini rejects empty text (e.g. thinking token exhaustion) instead of reporting ok=True
    class EmptyResp:
        text = ""
        prompt_feedback = None
        candidates = [type("C", (), {"finish_reason": "MAX_TOKENS"})()]
        usage_metadata = type(
            "U",
            (),
            {"prompt_token_count": 10, "candidates_token_count": 0, "thoughts_token_count": 512, "total_token_count": 522},
        )()

    class FakeModels:
        def generate_content(self, **kwargs):
            return EmptyResp()

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()

    monkeypatch.setattr(ai_provider.genai, "Client", FakeClient)
    with pytest.raises(RuntimeError, match="empty text"):
        ai_provider.Gemini("test-model", "test-key", None).generate("Hello")

    # Verify AntigravityProvider parses official JSON envelope cleanly
    monkeypatch.setattr(ai_provider, "find_antigravity_cli", lambda: "C:\\fake\\agy.exe")
    monkeypatch.setattr(
        ai_provider.subprocess,
        "run",
        lambda *a, **k: type(
            "R",
            (),
            {
                "returncode": 0,
                "stdout": '{"status":"SUCCESS","response":"{\\"ok\\":true}","duration_seconds":1.2,"usage":{"output_tokens":5}}',
                "stderr": "",
            },
        )(),
    )
    txt, usage = ai_provider.AntigravityProvider("gemini-4-hydrogen-medium").generate("Return JSON", structured=True)
    assert txt == '{"ok":true}'
    assert usage["provider"] == "antigravity"


def test_toon_wrapper_no_silent_fallback_in_production(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent / "wrappers"))
    import toon_wrapper

    monkeypatch.setattr(
        toon_wrapper, "invoke_agy_authoring", lambda *a, **k: (False, "Timed out")
    )
    proj_dir = tmp_path / "toon_proj"
    proj_dir.mkdir()
    with pytest.raises(RuntimeError, match="Toon AI director failed"):
        toon_wrapper.run_agentic_pipeline(
            proj_dir, {"concept": "Test story", "script": "Line 1. Line 2."}, tmp_path
        )


def test_creative_qc_blocks_upload_and_preserves_originals(client, tmp_path, monkeypatch):
    import json
    import db
    import worker
    import qc_reviewer

    mp4 = tmp_path / "output.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 1024)
    sheet = tmp_path / "review_sheet.jpg"
    sheet.write_bytes(b"\xff\xd8\xff\xd9")
    proj = tmp_path / "toon_job_99"
    proj.mkdir()
    (proj / "shots.json").write_text('{"shots":[]}', encoding="utf-8")
    (tmp_path / "generation_meta.json").write_text(
        json.dumps({"director_mode": "agent_skill", "project_dir": str(proj)}),
        encoding="utf-8",
    )

    vid = db.execute(
        """INSERT INTO videos(channel,title,path,hash,qc_status,duration,width,height,audio,size)
        VALUES (1,'Strict QC Test Clip',:p,'hash_qc_1','Passed',32.0,1080,1920,1,2000000)""",
        p=str(mp4),
    )
    vrow = db.rows("SELECT * FROM videos WHERE id=:v", v=vid)[0]
    ch = app.channel(1)

    monkeypatch.setattr(qc_reviewer.ai_provider, "find_antigravity_cli", lambda: "C:\\fake\\agy.exe")
    monkeypatch.setattr(qc_reviewer, "_audio_telemetry", lambda *a, **k: {"mean_volume_db": -16.0})
    fake_review_json = json.dumps(
        {
            "overall_score": 52,
            "status": "NeedsCorrection",
            "rubric": {"narration_visual_sync": 4, "camera_framing_zoom": 3},
            "defects": [
                {
                    "timestamp": "0:06",
                    "scene_id": "S2",
                    "severity": "high",
                    "issue": "Camera stays zoomed on face too long",
                    "fix_instruction": "Widen S2 framing to mid shot",
                }
            ],
            "correction_instructions": "Change S2 frame from face to mid",
            "recurring_lesson": "Avoid back-to-back face close-ups.",
        }
    )
    monkeypatch.setattr(
        qc_reviewer.subprocess,
        "run",
        lambda *a, **k: type(
            "R",
            (),
            {
                "returncode": 0,
                "stdout": json.dumps({"status": "SUCCESS", "response": fake_review_json}),
                "stderr": "",
            },
        )(),
    )

    res = qc_reviewer.review_generated_video(vrow, ch, None, attempt=1)
    assert res["status"] == "NeedsCorrection"
    assert res["score"] == 52
    updated_v = db.rows("SELECT * FROM videos WHERE id=:v", v=vid)[0]
    assert updated_v["creative_status"] == "NeedsCorrection"
    assert updated_v["creative_score"] == 52
    assert len(db.rows("SELECT * FROM creative_reviews WHERE video=:v", v=vid)) == 1
    assert "Avoid back-to-back face close-ups." in app.channel(1)["strategy_memory"]

    # NeedsCorrection must block Upload action
    db.execute("UPDATE channels SET connected=1, identity='UC1' WHERE id=1")
    up = action(
        client,
        "upload",
        {"video": vid, "title": "Blocked Video", "privacyStatus": "private"},
        channel=1,
    )
    assert up.status_code == 409

    # TestOnly diagnostic clips cannot be scheduled or public
    mp4_draft = tmp_path / "draft_output.mp4"
    mp4_draft.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)
    vid2 = db.execute(
        """INSERT INTO videos(channel,title,path,hash,qc_status,creative_status,duration,width,height,audio,size)
        VALUES (1,'Diagnostic Draft Clip',:p,'hash_qc_2','TestOnly','TestOnly',12.0,1080,1920,1,500000)""",
        p=str(mp4_draft),
    )
    up2 = action(
        client,
        "upload",
        {"video": vid2, "title": "Draft", "privacyStatus": "public"},
        channel=1,
    )
    assert up2.status_code == 409

    # Targeted correction archives original attempt before calling CLI
    monkeypatch.setattr(qc_reviewer.ai_provider, "find_antigravity_cli", lambda: None)
    assert qc_reviewer.apply_targeted_correction(updated_v, ch, {}, res, attempt=1) is None
    assert (tmp_path / "output_attempt_1.mp4").is_file()


def test_autopilot_controls_and_self_improvement_threshold(client):
    import db
    import monitor
    from datetime import datetime, timedelta, timezone

    # Autopilot isolated per channel and blocked if not connected / budget 0 (test on clean Channel 3)
    db.execute("UPDATE channels SET connected=0, enabled=0, autopilot_active=0, ai_limit=0 WHERE id=3")
    r_fail = action(client, "autopilot_toggle", {"enabled": True}, channel=3)
    assert r_fail.status_code == 409

    db.execute("UPDATE channels SET connected=1, identity='UC_AUTO3', ai_limit=10 WHERE id=3")
    r_ok = action(client, "autopilot_toggle", {"enabled": True}, channel=3)
    assert r_ok.status_code == 200
    assert app.channel(3)["autopilot_active"] == 1
    assert app.channel(2)["autopilot_active"] == 0

    assert action(client, "autopilot_all", {"enabled": False}, channel=3).is_success
    assert app.channel(3)["autopilot_active"] == 0

    # Emergency stop pauses job queue
    assert action(client, "pause", {"paused": True}, channel=3).is_success
    assert db.get_setting("paused") == "1"

    # Self-improvement requires >=3 mature (>=24h) videos (isolated Channel 3 has 0)
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for idx in range(2):
        db.execute(
            """INSERT INTO publications(channel,youtube_id,title,published,views,duration_sec,avg_view_pct,comments)
            VALUES (3,:yid,:t,:p,1300,60,55.0,0)""",
            yid=f"YT_MATURE_{idx}",
            t=f"Old vid {idx}",
            p=old_ts,
        )
    res_few = monitor.evaluate_and_learn(3)
    assert res_few["updated"] is False
    assert "need >= 3" in res_few["reason"]

    # Add 3 short uploads with higher APV & 0 comments -> triggers self-learning update
    for idx in range(2, 5):
        db.execute(
            """INSERT INTO publications(channel,youtube_id,title,published,views,duration_sec,avg_view_pct,comments)
            VALUES (3,:yid,:t,:p,4200,38,74.0,0)""",
            yid=f"YT_MATURE_{idx}",
            t=f"Short vid {idx}",
            p=old_ts,
        )
    res_enough = monitor.evaluate_and_learn(3)
    assert res_enough["updated"] is True
    assert "[Self-Learning]" in app.channel(3)["strategy_memory"]


def test_autonomous_e2e_dry_run_cycle(client, tmp_path, monkeypatch):
    import json
    import db
    import automation
    import worker

    db.execute("DELETE FROM cycles WHERE channel=2")
    db.execute(
        "UPDATE channels SET connected=1, identity='UC_DRY_2', ai_limit=10, enabled=1, autopilot_active=1, public=0, mode='Semi-automatic', skill='roblox' WHERE id=2"
    )
    db.set_setting("paused", "0")

    dispatched = []

    def fake_dispatch(action_name, fields):
        dispatched.append((action_name, fields))
        return {"ok": True}

    monkeypatch.setattr(automation.monitor, "discover", lambda ch: None)
    monkeypatch.setattr(automation.monitor, "evaluate_and_learn", lambda cid: {"updated": False})
    monkeypatch.setattr(automation.analyzer, "run_autonomous_research", lambda ch: None)
    monkeypatch.setattr(
        automation.insights,
        "run_strategist_action",
        lambda ch, task: {
            "ok": True,
            "result": {
                "selected_concept": {
                    "concept": "In This Town, Your Shadow Chooses Your Job",
                    "category": "Town Rules",
                    "opening_hook": "If your shadow points left, you work underground.",
                    "script": "Line one. Line two.",
                    "scenes": "Main street",
                    "publishing_metadata": {"title": "Shadow Town Rule", "description": "desc", "tags": ["roblox"]},
                }
            },
        },
    )

    # First tick (Semi-automatic, public=0): researches, plans strategy, creates Scripted idea & stops safely
    automation.advance(app.channel(2), fake_dispatch)
    ch2 = app.channel(2)
    assert ch2["current_stage"] == "Scripted"
    assert "Awaiting user approval" in ch2["next_task"]
    assert not any(a[0] == "upload" for a in dispatched)

    # Dry-run Fully-automatic scheduling step with passing vs failing Creative QC
    mp4 = tmp_path / "dry_run.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)
    idea_id = db.rows("SELECT id FROM ideas WHERE channel=2 ORDER BY id DESC LIMIT 1")[0]["id"]
    vid = db.execute(
        "INSERT INTO videos(channel,idea,title,path,hash,qc_status,creative_status,creative_score,duration,width,height,audio,size) VALUES (2,:i,'Dry Run Video',:p,'hash_dry','Passed','Passed',85,35.0,1080,1920,1,100000)",
        i=idea_id,
        p=str(mp4),
    )
    db.execute("UPDATE channels SET public=1, mode='Fully automatic' WHERE id=2")
    db.execute("UPDATE cycles SET state='Generating' WHERE channel=2")
    monkeypatch.setattr(worker, "validate_video_qc", lambda v, skill_id=None: {"status": "Passed"})

    automation.advance(app.channel(2), fake_dispatch)
    upload_calls = [f for name, f in dispatched if name == "upload"]
    assert len(upload_calls) == 1
    assert upload_calls[0]["privacyStatus"] == "private"
    assert "+05:30" in upload_calls[0]["publishAt"]
    assert app.channel(2)["current_stage"] == "Scheduled"

    # Reset safely
    db.execute("UPDATE channels SET public=0, enabled=0, autopilot_active=0 WHERE id=2")
    db.set_setting("paused", "1")


def test_upload_snippet_seo_enrichment():
    import worker

    snip_r = worker._build_upload_snippet(
        {"name": "Channel One", "skill": "roblox"},
        {"title": "Test Roblox Story", "description": "Short hook.", "tags": ["custom mystery"], "categoryId": "24"},
    )
    assert snip_r["categoryId"] == "20"
    assert snip_r["defaultLanguage"] == "en"
    assert snip_r["defaultAudioLanguage"] == "en"
    assert "roblox animation" in [t.lower() for t in snip_r["tags"]]
    assert "channel one" in [t.lower() for t in snip_r["tags"]]
    assert "Roblox animated storytelling" in snip_r["description"]

    snip_t = worker._build_upload_snippet(
        {"name": "Channel Three", "skill": "toon"},
        {"title": "Test Toon Story", "description": "Weird true story.", "tags": []},
    )
    assert snip_t["categoryId"] == "1"
    assert "3d cartoon shorts" in [t.lower() for t in snip_t["tags"]]


def test_wrapper_external_prompts_and_generic_fallback(tmp_path, monkeypatch):
    import json
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent / "wrappers"))
    import roblox_wrapper
    import toon_wrapper

    missing_r = tmp_path / "missing_roblox.json"
    missing_t = tmp_path / "missing_toon.json"
    monkeypatch.setenv("ROBLOX_PROMPTS_FILE", str(missing_r))
    monkeypatch.setenv("TOON_PROMPTS_FILE", str(missing_t))

    r_default = roblox_wrapper.get_prompt_config()
    t_default = toon_wrapper.get_prompt_config()
    assert "{concept}" in r_default["author_prompt_template"]
    assert t_default["diagnostic_draft"]["narrator"]["voice"] == "default"

    custom_r = tmp_path / "custom_roblox.json"
    custom_r.write_text(
        json.dumps({"default_duration_target": "30-40", "author_prompt_template": "Custom {concept}"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ROBLOX_PROMPTS_FILE", str(custom_r))
    r_loaded = roblox_wrapper.get_prompt_config()
    assert r_loaded["default_duration_target"] == "30-40"
    assert r_loaded["author_prompt_template"] == "Custom {concept}"

    proj = tmp_path / "toon_diag"
    proj.mkdir()
    toon_wrapper.build_diagnostic_draft(proj, "Sample Topic", "First line. Second line.", job_id=1)
    sc = json.loads((proj / "script.json").read_text(encoding="utf-8"))
    assert sc["narrator"]["voice"] == "default"


def test_same_day_late_start_catchup_and_tomorrow_reset(client):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import db
    import automation

    tz = ZoneInfo("Asia/Kolkata")
    db.execute("DELETE FROM jobs WHERE channel=2")
    db.execute(
        "UPDATE channels SET publishing_windows='18:00', daily_limit=1, min_gap_hours=6, timezone='Asia/Kolkata', allowed_days='Mon,Tue,Wed,Thu,Fri,Sat,Sun' WHERE id=2"
    )
    ch2 = app.channel(2)

    # Late start at 19:05 on same day -> catches up within remaining hours today without altering DB schedule
    late_now = datetime(2026, 12, 4, 19, 5, tzinfo=tz)
    slot = automation.compute_publish_slot(ch2, late_now)
    assert slot["is_same_day_catchup"] is True
    assert slot["target"].date() == late_now.date()
    assert slot["target"] > late_now
    assert slot["target"].hour <= 23 and (slot["target"].hour < 23 or slot["target"].minute <= 50)
    # Normal decided schedule stays intact in DB
    assert app.channel(2)["publishing_windows"] == "18:00"

    # Once today's catch-up upload exists, tomorrow automatically returns to normal 18:00 window
    vid_catch = db.execute(
        "INSERT INTO videos(channel,title,path,hash,qc_status,creative_status,creative_score,duration,width,height,audio,size) VALUES (2,'Catchup Vid','/tmp/c.mp4','hash_catchup_test','Passed','Passed',88,40.0,1080,1920,1,100000)"
    )
    db.execute(
        "INSERT INTO jobs(channel,kind,video,payload) VALUES (2,'Upload',:v,:p)",
        v=vid_catch,
        p='{"publishAt": "' + slot["target"].isoformat() + '"}',
    )
    next_slot = automation.compute_publish_slot(app.channel(2), late_now)
    assert next_slot["is_same_day_catchup"] is False
    assert next_slot["target"].date().isoformat() == "2026-12-05"
    assert next_slot["target"].strftime("%H:%M") == "18:00"

    # Too close to midnight (23:45) with zero uploads today -> advances safely to tomorrow normal 18:00
    db.execute("DELETE FROM jobs WHERE channel=2")
    midnight_now = datetime(2026, 12, 4, 23, 45, tzinfo=tz)
    late_edge = automation.compute_publish_slot(app.channel(2), midnight_now)
    assert late_edge["is_same_day_catchup"] is False
    assert late_edge["target"].date().isoformat() == "2026-12-05"
    assert late_edge["target"].strftime("%H:%M") == "18:00"


def test_live_monitor_workspace_payload(client):
    import db

    db.log(1, "Analytics requested")
    db.log(1, "Publication sync unavailable")
    db.log(1, "Catch-up schedule: moved today's upload to 19:30 (normal 18:00 tomorrow)")
    res = client.get("/api/workspace/1").json()
    lm = res["live_monitor"]
    assert "channels" in lm and len(lm["channels"]) >= 1
    assert "clean_events" in lm
    titles = [e["title"] for e in lm["clean_events"]]
    assert not any("Analytics requested" in t for t in titles)
    assert not any("Publication sync unavailable" in t for t in titles)
    assert any("Catch-up schedule" in t for t in titles)


def test_inspect_file_reuses_existing_path_and_qc_recovery(client, tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    import db
    import worker
    import automation

    mp4 = tmp_path / "retry_output.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)
    fake_probe = type(
        "P",
        (),
        {
            "stdout": '{"streams":[{"codec_type":"video","width":1080,"height":1920},{"codec_type":"audio"}],"format":{"format_name":"mp4","duration":"42.0"}}'
        },
    )()
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **k: fake_probe)

    vid1 = worker.inspect_file(mp4, 1, "Retry Clip v1", idea=None, skill_id="roblox")
    vid2 = worker.inspect_file(mp4, 1, "Retry Clip v2", idea=None, skill_id="roblox")
    assert vid1 == vid2
    assert db.rows("SELECT title FROM videos WHERE id=:v", v=vid1)[0]["title"] == "Retry Clip v2"

    # Verify scheduled_videos appears cleanly in live_monitor
    tz = ZoneInfo("Asia/Kolkata")
    pub_dt = (datetime.now(tz) + timedelta(hours=2)).replace(second=0, microsecond=0)
    db.execute("UPDATE videos SET creative_status='Passed', creative_score=89 WHERE id=:v", v=vid1)
    db.execute(
        "INSERT INTO jobs(channel,kind,video,state,remote,payload) VALUES (1,'Upload',:v,'Done','YT_SCHED_1',:p)",
        v=vid1,
        p='{"title": "Retry Clip Final", "publishAt": "' + pub_dt.isoformat() + '"}',
    )
    res = client.get("/api/workspace/1").json()
    sched = res["live_monitor"]["scheduled_videos"]
    assert any(s["title"] == "Retry Clip Final" and s["is_upcoming"] is True and s["creative_score"] == 89 for s in sched)










def test_breakout_research_and_pattern_signals(client, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone
    import db
    import app
    import analyzer

    now = datetime.now(timezone.utc)

    class _Exec:
        def __init__(self, payload):
            self._payload = payload

        def execute(self):
            return self._payload

    class _FakeYT:
        def search(self):
            class _S:
                def list(self, **kwargs):
                    return _Exec({"items": [{"id": {"videoId": "COMP_TOP"}}, {"id": {"videoId": "COMP_NORM"}}]})
            return _S()

        def channels(self):
            class _C:
                def list(self, **kwargs):
                    return _Exec({"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU_CREATOR"}}}]})
            return _C()

        def playlistItems(self):
            class _P:
                def list(self, **kwargs):
                    return _Exec(
                        {
                            "items": [
                                {"contentDetails": {"videoId": "PEER_1"}},
                                {"contentDetails": {"videoId": "PEER_2"}},
                                {"contentDetails": {"videoId": "PEER_3"}},
                            ]
                        }
                    )
            return _P()

        def videos(self):
            class _V:
                def list(self, **kwargs):
                    ids = kwargs.get("id", "").split(",")
                    catalog = {
                        "COMP_TOP": {
                            "id": "COMP_TOP",
                            "snippet": {
                                "channelId": "UC_COMP1",
                                "channelTitle": "TownLore",
                                "title": "In This Town You Can Only Lie Once?",
                                "description": "Weird rule mystery with twist",
                                "publishedAt": (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "tags": ["roblox", "shorts"],
                            },
                            "contentDetails": {"duration": "PT41S"},
                            "statistics": {"viewCount": "120000", "likeCount": "5400", "commentCount": "220"},
                        },
                        "COMP_NORM": {
                            "id": "COMP_NORM",
                            "snippet": {
                                "channelId": "UC_COMP1",
                                "channelTitle": "TownLore",
                                "title": "Normal rule video",
                                "description": "",
                                "publishedAt": (now - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "tags": [],
                            },
                            "contentDetails": {"duration": "PT45S"},
                            "statistics": {"viewCount": "20000", "likeCount": "600", "commentCount": "10"},
                        },
                        "PEER_1": {
                            "id": "PEER_1",
                            "snippet": {"channelId": "UC_COMP1", "channelTitle": "TownLore", "title": "Peer 1", "description": "", "publishedAt": (now - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")},
                            "contentDetails": {"duration": "PT40S"},
                            "statistics": {"viewCount": "18000", "likeCount": "400", "commentCount": "8"},
                        },
                        "PEER_2": {
                            "id": "PEER_2",
                            "snippet": {"channelId": "UC_COMP1", "channelTitle": "TownLore", "title": "Peer 2", "description": "", "publishedAt": (now - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")},
                            "contentDetails": {"duration": "PT42S"},
                            "statistics": {"viewCount": "22000", "likeCount": "500", "commentCount": "12"},
                        },
                        "PEER_3": {
                            "id": "PEER_3",
                            "snippet": {"channelId": "UC_COMP1", "channelTitle": "TownLore", "title": "Peer 3", "description": "", "publishedAt": (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")},
                            "contentDetails": {"duration": "PT39S"},
                            "statistics": {"viewCount": "21000", "likeCount": "510", "commentCount": "15"},
                        },
                    }
                    return _Exec({"items": [catalog[i] for i in ids if i in catalog]})
            return _V()

    monkeypatch.setattr(analyzer, "credentials", lambda ch: object())
    monkeypatch.setattr(analyzer, "service", lambda creds: _FakeYT())
    monkeypatch.setattr(analyzer, "call", lambda ch, m, req: req.execute())

    res = analyzer.run_autonomous_research(app.channel(1), custom_query="In This Town Roblox shorts")
    assert res["saved"] == 2
    assert len(res["breakouts"]) == 1
    assert res["breakouts"][0]["video_id"] == "COMP_TOP"
    assert res["breakouts"][0]["multiple"] >= 5.0
    assert res["breakouts"][0]["hook_archetype"] == "weird_town_rule"
    rec = db.rows("SELECT data, source FROM records WHERE channel=1 AND kind='Research' ORDER BY id DESC LIMIT 2")
    top_rec = next(json.loads(r["data"]) for r in rec if json.loads(r["data"])["video_id"] == "COMP_TOP")
    assert top_rec["duration_sec"] == 41.0
    assert "curiosity_gap" in top_rec["structural_cues"]


def test_evidence_concept_ranking_penalizes_repeats():
    import insights

    concepts = [
        {
            "concept": "In This Town You Can Only Blink 5 Times A Day",
            "archetype": "weird_town_rule",
            "evaluation": {k: 9 for k in insights.CONCEPT_CRITERIA_WEIGHTS},
        },
        {
            "concept": "Every Lie Turns Your Shadow Bright Neon Red",
            "archetype": "superpower_twist",
            "evaluation": {
                "immediate_curiosity": 9,
                "relatability": 8,
                "visual_storytelling": 9,
                "emotional_stakes": 8,
                "originality": 9,
                "shareability": 8,
                "unexpected_payoff": 9,
                "competitor_evidence": 8,
                "channel_evidence": 9,
                "generator_compatibility": 9,
            },
        },
    ]
    ranked = insights.evaluate_concept_candidates(
        concepts,
        avoid_titles=["In This Town, You Can Only Blink 5 Times A Day..."],
    )
    assert ranked[0]["concept"] == "Every Lie Turns Your Shadow Bright Neon Red"
    assert ranked[1]["novelty_overlap"] >= 0.5
    assert ranked[0]["adjusted_score"] > ranked[1]["adjusted_score"]


def test_separate_creative_vs_heuristic_engagement_and_calibration(client, tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone
    import db
    import app
    import qc_reviewer
    import monitor

    mp4 = tmp_path / "dual_qc.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)
    vid = db.execute(
        """INSERT INTO videos(channel,title,path,hash,duration,width,height,audio,size,qc_status)
        VALUES (1,'Dual Review Test',:p,'hash_dual_qc',40.0,1080,1920,1,512,'Passed')""",
        p=str(mp4),
    )

    sheet = tmp_path / "review_sheet.jpg"
    sheet.write_bytes(b"fakejpg")
    monkeypatch.setattr(qc_reviewer.ai_provider, "find_antigravity_cli", lambda: "agy.exe")
    monkeypatch.setattr(qc_reviewer, "_discover_artifacts", lambda vrow, jrow=None: (tmp_path, [sheet]))
    monkeypatch.setattr(qc_reviewer, "_audio_telemetry", lambda p: {"mean_volume_db": -16.0})
    ai_json = {
        "overall_score": 88,
        "status": "Passed",
        "rubric": {"narration_visual_sync": {"score": 9, "evidence": "Synced"}},
        "defects": [],
        "correction_instructions": "",
        "recurring_lesson": "Keep midground unobstructed.",
        "engagement_potential": {
            "score": 61,
            "rubric": {"first_second_hook": {"score": 5, "evidence": "Slow start at 0-3s"}},
            "retention_risks": ["0:03-0:07 static exposition pause"],
            "improvement_note": "Show rule consequence in frame one before narration explains it.",
        },
    }
    fake_proc = type(
        "P",
        (),
        {"stdout": json.dumps({"status": "SUCCESS", "response": json.dumps(ai_json)})},
    )()
    monkeypatch.setattr(qc_reviewer.subprocess, "run", lambda *a, **k: fake_proc)

    res = qc_reviewer.review_generated_video(
        db.rows("SELECT * FROM videos WHERE id=:v", v=vid)[0],
        app.channel(1),
        None,
        attempt=1,
    )
    # Technically passed at 88/100 even though heuristic engagement is 61/100
    assert res["status"] == "Passed"
    assert res["score"] == 88
    assert res["engagement_score"] == 61
    vrow = db.rows("SELECT creative_status, creative_score, engagement_score FROM videos WHERE id=:v", v=vid)[0]
    assert vrow["creative_status"] == "Passed"
    assert vrow["creative_score"] == 88
    assert vrow["engagement_score"] == 61
    mem = app.channel(1)["strategy_memory"]
    assert "[QC Lesson] Keep midground unobstructed." in mem
    assert "[Retention Lesson] Show rule consequence in frame one" in mem

    # Verify monitor calibration correlates engagement_score vs APV across >=3 mature uploads
    db.execute("UPDATE channels SET daily_limit=10 WHERE id=1")
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for idx, (escore, apv) in enumerate([(85, 79.0), (80, 76.0), (58, 52.0)]):
        v_i = db.execute(
            "INSERT INTO videos(channel,title,path,hash,duration,width,height,audio,size,qc_status,creative_status,creative_score,engagement_score) VALUES (1,:t,:p,:h,40,1080,1920,1,100,'Passed','Passed',85,:es)",
            t=f"Calib {idx}",
            p=str(tmp_path / f"cal_{idx}.mp4"),
            h=f"hash_cal_{idx}",
            es=escore,
        )
        db.execute(
            "INSERT INTO jobs(channel,kind,video,state,remote,payload) VALUES (1,'Upload',:v,'Done',:r,'{}')",
            v=v_i,
            r=f"YT_CAL_{idx}",
        )
        db.execute(
            "INSERT INTO publications(channel,youtube_id,title,published,views,duration_sec,avg_view_pct,comments) VALUES (1,:r,:t,:p,1500,40,:apv,0)",
            r=f"YT_CAL_{idx}",
            t=f"Calib {idx}",
            p=old_ts,
            apv=apv,
        )
    learn = monitor.evaluate_and_learn(1)
    assert learn["updated"] is True
    assert learn["heuristic_calibration"]["predictive"] is True
    mem_after = app.channel(1)["strategy_memory"]
    assert "Engagement heuristic calibration" in mem_after
    assert "prioritize end-hook comment prompts" not in mem_after


def test_upload_completion_advances_cycle_to_done_and_unblocks_next(client, tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    import db
    import app
    import worker
    import automation

    db.execute(
        "UPDATE channels SET connected=1, identity='UC_ADV', enabled=1, autopilot_active=1, public=1, mode='Fully automatic', daily_limit=20, skill='roblox', current_stage='Scheduled' WHERE id=1"
    )
    db.execute("DELETE FROM jobs WHERE channel=1 AND state IN ('Queued','Running')")
    idea1 = db.execute("INSERT INTO ideas(channel,title,stage) VALUES (1,'Done Upload Idea','APPROVED')")
    mp4 = tmp_path / "done_upload.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"done_upload_unique_" * 30)
    import hashlib
    h = hashlib.sha256(mp4.read_bytes()).hexdigest()
    vid = db.execute(
        "INSERT INTO videos(channel,idea,title,path,hash,qc_status,creative_status,creative_score,duration,width,height,audio,size) VALUES (1,:i,'Done Vid',:p,:h,'Passed','Passed',90,40.0,1080,1920,1,512)",
        i=idea1,
        p=str(mp4),
        h=h,
    )
    tz = ZoneInfo("Asia/Kolkata")
    day = datetime.now(tz).date().isoformat()
    db.execute("DELETE FROM cycles WHERE channel=1")
    db.execute("INSERT INTO cycles(channel,day,idea,state) VALUES (1,:d,:i,'QC_Failed')", d=day, i=idea1)
    db.execute("INSERT INTO cycles(channel,day,idea,state) VALUES (1,:d,:i,'Scheduled')", d=f"{day}#2", i=idea1)
    db.set_setting("paused", "0")
    pub_at = (datetime.now(tz) + timedelta(hours=2)).replace(second=0, microsecond=0).isoformat()
    jid = db.execute(
        "INSERT INTO jobs(channel,kind,skill,video,idea,state,progress,payload) VALUES (1,'Upload','roblox',:v,:i,'Running',0,:p)",
        v=vid,
        i=idea1,
        p=f'{{"video": {vid}, "title": "Done Vid", "publishAt": "{pub_at}", "privacyStatus": "private"}}',
    )

    class _Req:
        def next_chunk(self, num_retries=3):
            return None, {"id": "YT_DONE_99"}

    class _YT:
        def videos(self):
            class _V:
                def insert(self, **kw):
                    return _Req()
            return _V()

    monkeypatch.setattr(worker, "credentials", lambda ch: object())
    monkeypatch.setattr(worker, "service", lambda creds: _YT())
    monkeypatch.setattr(worker, "verify", lambda ch, yt, ident: None)
    monkeypatch.setattr(worker, "validate_video_qc", lambda v, skill_id=None: {"status": "Passed"})

    worker.upload(
        db.rows("SELECT * FROM jobs WHERE id=:j", j=jid)[0],
        app.channel(1),
        {"video": vid, "title": "Done Vid", "publishAt": pub_at, "privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True},
    )
    db.execute("UPDATE jobs SET state='Done', progress=100, remote='YT_DONE_99' WHERE id=:j", j=jid)

    # Channel & cycle must immediately advance to Done rather than remaining stuck on Scheduled
    assert app.channel(1)["current_stage"] == "Done"
    assert db.rows("SELECT state FROM cycles WHERE channel=1 AND day=:d", d=f"{day}#2")[0]["state"] == "Done"
    live_ch = next(c for c in client.get("/api/workspace/1").json()["live_monitor"]["channels"] if c["id"] == 1)
    assert live_ch["current_stage"] == "Done"
    assert live_ch["cycle_state"] == "Done"
    assert live_ch["latest_upload_done"] is True


def test_publish_anyway_schedules_failed_or_low_score_video(client, tmp_path, monkeypatch):
    import hashlib
    import json
    import db
    import app
    import worker

    db.execute(
        "UPDATE channels SET connected=1, identity='UC_OV', enabled=1, public=1, mode='Fully automatic', daily_limit=10, skill='roblox', publishing_windows='20:00' WHERE id=2"
    )
    db.execute("DELETE FROM jobs WHERE channel=2")
    db.execute("DELETE FROM cycles WHERE channel=2")
    idea_id = db.execute("INSERT INTO ideas(channel,title,category,stage) VALUES (2,'In This Town, Your Shadow Leaves You','Mystery Rule','QUALITY_CHECK')")
    db.execute("INSERT INTO scripts(idea,body,scenes,hooks) VALUES (:i,'In this town your shadow leaves if you lie. Nobody walks outside at noon.','[]','Your shadow walks away if you lie.')", i=idea_id)
    mp4 = tmp_path / "failed_override.mp4"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"override_unique_" * 30)
    h = hashlib.sha256(mp4.read_bytes()).hexdigest()
    vid = db.execute(
        """INSERT INTO videos(channel,idea,title,path,hash,qc_status,creative_status,creative_score,duration,width,height,audio,size)
        VALUES (2,:i,'In This Town, Your Shadow Leaves You (v3)',:p,:h,'Passed','Failed',0,37.5,1080,1920,1,1024)""",
        i=idea_id,
        p=str(mp4),
        h=h,
    )

    res = client.post(
        "/api/channels/2/actions",
        headers={"x-channel-desk": "local"},
        json={"action": "publish_anyway", "fields": {"video": vid}},
    )
    assert res.status_code == 200
    jobs = db.rows("SELECT * FROM jobs WHERE channel=2 AND kind='Upload' ORDER BY id DESC LIMIT 1")
    assert len(jobs) == 1
    payload = json.loads(jobs[0]["payload"])
    assert payload["manual_override"] is True
    assert payload["privacyStatus"] == "private"
    assert "+05:30" in payload["publishAt"]
    assert "#roblox" in payload["title"].lower()
    assert "Your shadow walks away if you lie." in payload["description"]
    assert len(payload["tags"]) >= 3

    class _Req:
        def next_chunk(self, num_retries=3):
            return None, {"id": "YT_OVERRIDE_77"}

    class _YT:
        def videos(self):
            class _V:
                def insert(self, **kw):
                    return _Req()
            return _V()

    db.set_setting("paused", "0")
    db.execute("UPDATE jobs SET state='Running' WHERE id=:j", j=jobs[0]["id"])
    monkeypatch.setattr(worker, "credentials", lambda ch: object())
    monkeypatch.setattr(worker, "service", lambda creds: _YT())
    monkeypatch.setattr(worker, "verify", lambda ch, yt, ident: None)
    monkeypatch.setattr(worker, "validate_video_qc", lambda v, skill_id=None: {"status": "Passed"})

    worker.upload(db.rows("SELECT * FROM jobs WHERE id=:j", j=jobs[0]["id"])[0], app.channel(2), payload)
    assert db.rows("SELECT remote FROM jobs WHERE id=:j", j=jobs[0]["id"])[0]["remote"] == "YT_OVERRIDE_77"
    assert app.channel(2)["current_stage"] == "Done"
