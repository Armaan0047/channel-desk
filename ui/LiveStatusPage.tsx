import React, { useState } from "react";
import {
  Activity,
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Clock,
  PauseCircle,
  Play,
  Radio,
  RefreshCw,
} from "lucide-react";
import { Row, WorkspaceProps } from "./types";
import { fmtTime } from "./utils";

const PIPELINE_STEPS = [
  "Research",
  "Script",
  "Generate",
  "QC Gate",
  "Scheduled",
  "Done",
];

function resolveStepIndex(stage: string, cycleState: string, activeJob: Row | null, uploadDone: boolean): number {
  if (activeJob?.kind === "Upload") return 4;
  if (activeJob?.kind === "Generation") return 2;
  const s = `${stage} ${cycleState}`.toLowerCase();
  if (s.includes("qc_failed") || s.includes("review required")) return 3;
  if (s.includes("gen_failed") || s.includes("attention needed")) return 2;
  if (uploadDone || s.includes("daily cap") || s.includes("done") || s.includes("published")) return 5;
  if (s.includes("scheduled")) return 4;
  if (s.includes("quality") || s.includes("review")) return 3;
  if (s.includes("generat")) return 2;
  if (s.includes("script")) return 1;
  if (s.includes("analytics") || s.includes("research") || s.includes("strateg") || s.includes("planning")) return 0;
  return -1;
}

export function LiveStatusPage({
  ch,
  data,
  query,
  busy,
  onSelectChannel,
  onGo,
  onPost,
}: WorkspaceProps) {
  const [channelFilter, setChannelFilter] = useState<number | "all">("all");
  const live: Row = data.live_monitor || {};
  const runningNow: Row | null = live.running_now || null;
  const queuedJobs: Row[] = live.queued_jobs || [];
  const channelsLive: Row[] = live.channels || [];
  const scheduledVideos: Row[] = live.scheduled_videos || [];
  const cleanEvents: Row[] = live.clean_events || [];

  const activeAutopilotCount = channelsLive.filter((c) => c.autopilot_active).length;

  const filteredChannels = channelsLive.filter((c) => {
    if (channelFilter !== "all" && c.id !== channelFilter) return false;
    if (!query.trim()) return true;
    const q = query.toLowerCase();
    return `${c.name} ${c.current_stage} ${c.human_status} ${c.cycle_idea_title} ${c.schedule_plan?.summary || ""}`
      .toLowerCase()
      .includes(q);
  });

  const filteredEvents = cleanEvents.filter((ev) => {
    if (channelFilter !== "all" && ev.channel_id && ev.channel_id !== channelFilter) return false;
    if (!query.trim()) return true;
    const q = query.toLowerCase();
    return `${ev.channel_name} ${ev.title} ${ev.detail}`.toLowerCase().includes(q);
  });

  const filteredScheduled = scheduledVideos.filter((sv) => {
    if (channelFilter !== "all" && sv.channel_id !== channelFilter) return false;
    if (!query.trim()) return true;
    const q = query.toLowerCase();
    return `${sv.channel_name} ${sv.title} ${sv.schedule_date_label} ${sv.schedule_time_label} ${sv.status_label}`
      .toLowerCase()
      .includes(q);
  });

  return (
    <>
      {/* Hero Banner: What is happening right now */}
      <section className={runningNow ? "channel-card-active" : ""}>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">
              {runningNow ? "LIVE RIGHT NOW" : activeAutopilotCount > 0 ? "AUTOPILOT STANDING BY" : "AUTOPILOT PAUSED"}
            </div>
            <h2 style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span className={`live-dot ${runningNow ? "live-dot-active" : activeAutopilotCount > 0 ? "live-dot-ready" : ""}`} />
              {runningNow
                ? `${runningNow.channel_name} — ${runningNow.kind}: ${runningNow.title}`
                : data.paused
                  ? "Job queue is paused (Safety Stop)"
                  : activeAutopilotCount > 0
                    ? `Autopilot active across ${activeAutopilotCount}/${channelsLive.length} channels`
                    : "Autopilot is currently turned off"}
            </h2>
          </div>
          <div className="actions">
            {activeAutopilotCount === 0 ? (
              <button
                disabled={busy}
                className="primary"
                onClick={() => onPost("autopilot_all", { enabled: true })}
              >
                <Play size={13} /> Start Autopilot (All)
              </button>
            ) : (
              <button disabled={busy} onClick={() => onPost("autopilot_all", { enabled: false })}>
                <PauseCircle size={13} /> Pause All
              </button>
            )}
            <button disabled={busy} onClick={() => onPost("autopilot_run_now", {})}>
              <RefreshCw size={13} /> Check &amp; Run {ch.name}
            </button>
          </div>
        </div>

        {runningNow ? (
          <div className="mini-card" style={{ marginTop: 6 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <span style={{ fontWeight: 600 }}>
                {runningNow.stage_text || (runningNow.kind === "Upload" ? "Uploading & scheduling on YouTube" : "Producing video assets")}
              </span>
              <span className="pill pill-ok">{runningNow.progress}% complete</span>
            </div>
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${Math.max(4, Math.min(100, runningNow.progress || 0))}%` }} />
            </div>
            {queuedJobs.length > 0 && (
              <small className="muted-note">
                Up next in queue: {queuedJobs.map((q) => `${q.channel_name} (${q.kind})`).slice(0, 3).join(" · ")}
              </small>
            )}
          </div>
        ) : (
          <div className="pill-row">
            <span className={`pill ${data.paused ? "pill-warn" : "pill-ok"}`}>
              Queue: {data.paused ? "Paused" : "Ready"}
            </span>
            <span className="pill">
              Queued waiting jobs: {queuedJobs.length}
            </span>
            <span className="pill">
              Daily late-start catch-up: Enabled automatically
            </span>
          </div>
        )}
      </section>

      {/* Filter Bar */}
      <div className="pill-row" style={{ marginBottom: 14 }}>
        <button
          className={channelFilter === "all" ? "primary" : ""}
          onClick={() => setChannelFilter("all")}
        >
          All channels ({channelsLive.length})
        </button>
        {channelsLive.map((c) => (
          <button
            key={c.id}
            className={channelFilter === c.id ? "primary" : ""}
            onClick={() => {
              setChannelFilter(c.id);
              onSelectChannel(c.id);
            }}
          >
            {c.name}
          </button>
        ))}
      </div>

      {/* Per-channel Live Cards & Today's Schedule */}
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">CHANNEL-BY-CHANNEL MONITOR</div>
            <h2>Live workflow &amp; today&apos;s schedule</h2>
          </div>
          <button onClick={() => onGo("Autopilot")}>Advanced Controls</button>
        </div>

        <div className="channel-grid">
          {filteredChannels.map((item) => {
            const stepIdx = resolveStepIndex(
              item.current_stage,
              item.cycle_state,
              item.active_job,
              Boolean(item.latest_upload_done),
            );
            const plan = item.schedule_plan || {};
            const uploads: Row[] = item.today_uploads || [];
            const job: Row | null = item.active_job || null;
            const failed =
              item.cycle_state?.includes("Failed") ||
              item.current_stage === "Attention Needed" ||
              item.current_stage === "Review Required";

            return (
              <section
                key={item.id}
                className={job?.state === "Running" ? "channel-card-active" : ""}
                style={{ margin: 0, display: "grid", gap: 12, alignContent: "start" }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 16 }}>{item.name}</div>
                    <small className="muted-note">
                      {item.mode} · {item.done_today}/{item.daily_limit} done today
                    </small>
                  </div>
                  <span
                    className={`pill ${
                      failed
                        ? "pill-err"
                        : job?.state === "Running"
                          ? "pill-ok"
                          : item.autopilot_active
                            ? "pill-ok"
                            : "pill-warn"
                    }`}
                  >
                    {job?.state === "Running"
                      ? `Running (${job.progress}%)`
                      : item.autopilot_active
                        ? item.current_stage || "Active"
                        : "Paused"}
                  </span>
                </div>

                {/* Clean 6-step visual pipeline */}
                <div className="step-strip">
                  {PIPELINE_STEPS.map((label, idx) => {
                    const isCompleted = idx < stepIdx || (stepIdx === 5 && idx === 5);
                    const cls =
                      isCompleted
                        ? "step-chip step-done"
                        : idx === stepIdx
                          ? "step-chip step-current"
                          : "step-chip";
                    return (
                      <span key={label} className={cls}>
                        {label}
                      </span>
                    );
                  })}
                </div>

                {/* Plain-English status */}
                <div className="mini-card">
                  <small className="muted-note">
                    {item.cycle_idea_title ? `Current topic: ${item.cycle_idea_title}` : "Current status"}
                  </small>
                  <div style={{ fontSize: 13, lineHeight: 1.45 }}>
                    {item.human_status || "Waiting for next cycle."}
                  </div>
                  {job && job.state === "Running" && (
                    <>
                      <div className="progress-track" style={{ marginTop: 4 }}>
                        <div className="progress-fill" style={{ width: `${Math.max(5, job.progress || 0)}%` }} />
                      </div>
                      <small className="muted-note">{job.stage_text || `${job.kind} in progress`}</small>
                    </>
                  )}
                </div>

                {/* Today's schedule + Late-Start Catch-up clarity */}
                <div className="mini-card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                    <small className="muted-note">
                      <CalendarClock size={12} /> Normal daily time: <b>{plan.normal_windows_label || "18:00"}</b>
                    </small>
                    {plan.is_same_day_catchup && (
                      <span className="pill pill-warn">Catch-up today</span>
                    )}
                  </div>
                  <div style={{ fontSize: 13 }}>
                    {plan.is_same_day_catchup
                      ? plan.summary
                      : `${plan.next_date_label || "Next"} slot: ${plan.next_time_label || "—"}`}
                  </div>
                  {uploads.length > 0 && (
                    <div style={{ display: "grid", gap: 4, marginTop: 4 }}>
                      {uploads.map((u) => (
                        <small key={u.id} style={{ color: "var(--text)" }}>
                          <CheckCircle2 size={11} /> Today {u.publish_at_label}: {u.title} ({u.state})
                        </small>
                      ))}
                    </div>
                  )}
                </div>
              </section>
            );
          })}
        </div>
      </section>

      {/* Scheduled Videos Schedule Board */}
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">PUBLISH SCHEDULE · WHICH VIDEO · WHICH CHANNEL · WHAT TIME</div>
            <h2>Scheduled videos timeline ({filteredScheduled.filter((s) => s.is_upcoming).length} upcoming)</h2>
          </div>
          <button onClick={() => onGo("Videos")}>Open Videos</button>
        </div>

        {filteredScheduled.length > 0 ? (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Channel</th>
                  <th>Video Title</th>
                  <th>Scheduled Date &amp; Time</th>
                  <th>Window</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {filteredScheduled.map((sv) => (
                  <tr key={sv.id}>
                    <td>
                      <b>{sv.channel_name}</b>
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{sv.title}</div>
                      {sv.creative_score != null && (
                        <small className="muted-note">Creative QC: {sv.creative_score}/100</small>
                      )}
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>
                        {sv.schedule_date_label} · {sv.schedule_time_label}
                      </div>
                      {sv.countdown_label && (
                        <small className="muted-note">{sv.countdown_label}</small>
                      )}
                    </td>
                    <td>
                      {sv.is_catchup ? (
                        <span className="pill pill-warn" title={`Normal daily window: ${sv.normal_window}`}>
                          Catch-up today (normal {sv.normal_window})
                        </span>
                      ) : (
                        <span className="pill">Normal ({sv.normal_window})</span>
                      )}
                    </td>
                    <td>
                      <span
                        className={`pill ${
                          sv.state === "Done"
                            ? "pill-ok"
                            : sv.state === "Review"
                              ? "pill-err"
                              : "pill-warn"
                        }`}
                      >
                        {sv.status_label}
                      </span>
                      {sv.youtube_id && (
                        <div>
                          <a
                            href={`https://studio.youtube.com/video/${sv.youtube_id}/edit`}
                            target="_blank"
                            rel="noreferrer"
                            style={{ fontSize: 11.5 }}
                          >
                            Open in YT Studio
                          </a>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted-note">No scheduled or uploaded videos yet for this filter.</p>
        )}
      </section>

      {/* Clean Human-Readable Updates (No Cluttered Logs) */}
      <section>
        <div className="sectionhead">
          <div>
            <div className="eyebrow">CLEAN PROGRESS FEED</div>
            <h2>What happened &amp; what&apos;s queued</h2>
          </div>
          <small className="muted-note">Only clear milestones — noisy background logs hidden</small>
        </div>

        <div className="checklist">
          {filteredEvents.map((ev) => (
            <div key={ev.id} className="mini-card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span
                    className={`pill ${
                      ev.tone === "done"
                        ? "pill-ok"
                        : ev.tone === "warn"
                          ? "pill-err"
                          : ev.tone === "active"
                            ? "pill-ok"
                            : "pill-warn"
                    }`}
                  >
                    {ev.tone === "done" ? (
                      <CheckCircle2 size={11} />
                    ) : ev.tone === "warn" ? (
                      <AlertTriangle size={11} />
                    ) : ev.tone === "active" ? (
                      <Radio size={11} />
                    ) : (
                      <Clock size={11} />
                    )}
                    {ev.channel_name}
                  </span>
                  <span style={{ fontWeight: 600, fontSize: 13.5 }}>{ev.title}</span>
                </div>
                <small className="muted-note">{fmtTime(ev.created, ch.timezone || "Asia/Kolkata")}</small>
              </div>
              {ev.detail && <small className="muted-note">{ev.detail}</small>}
            </div>
          ))}
          {!filteredEvents.length && (
            <div className="mini-card">
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <Activity size={14} />
                <span>No milestones yet today. Start Autopilot or click &ldquo;Check &amp; Run&rdquo; above.</span>
              </div>
            </div>
          )}
        </div>
      </section>
    </>
  );
}
